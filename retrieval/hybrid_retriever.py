"""
Hybrid retrieval engine.

Pipeline:
1. Vector search — cosine similarity via pgvector HNSW index
2. BM25 full-text search — PostgreSQL tsvector / tsquery
3. Reciprocal Rank Fusion (RRF) — merge ranked lists
4. Tenant + ACL filtering in SQL: chunks of other tenants, withdrawn
   documents and chunks the caller may not see are never returned
5. Cross-encoder reranking — sentence-transformers for final ordering
6. Return top-K with diagnostics metadata
"""

from typing import List, Optional
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.logger import get_logger
from ingestion.processors.embedder import embed_query

logger = get_logger(__name__)

_reranker = None


def _get_reranker():
    # Imported lazily: sentence-transformers pulls in torch, which is only
    # needed when reranking is enabled.
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder
        _reranker = CrossEncoder(settings.RERANKER_MODEL)
    return _reranker


def _acl_clause(acl_groups: Optional[List[str]], column: str = "c.acl_groups") -> tuple[str, dict]:
    """
    Build the ACL predicate for chunk queries. Fails CLOSED.

    - Groups supplied: chunks that are public (empty ACL) or share a group.
    - No groups (None or empty): public chunks only. A caller that supplies
      no identity never sees restricted content.
    """
    if not acl_groups:
        return f"AND {column}::jsonb = '[]'::jsonb", {}
    return (
        f"AND ({column}::jsonb = '[]'::jsonb OR {column}::jsonb ?| :acl_groups)",
        {"acl_groups": list(acl_groups)},
    )


# Columns shared by both retrieval legs. Joins give citations a real document
# title, URL and revision (the chunk alone only knows its section path).
_SELECT = """
    c.id::text AS chunk_id,
    c.source_id::text AS source_id,
    c.revision_id::text AS revision_id,
    c.content, c.content_hash, c.section_path, c.heading, c.chunk_type, c.acl_groups, c.metadata,
    s.title AS document_title, s.url AS document_url, s.external_id, s.source_type,
    s.effective_from, s.effective_to, s.supersedes, s.metadata AS document_metadata,
    r.revision_number, r.provenance, r.ingested_at,
    src.key AS source_key, src.name AS source_name, src.kind AS source_kind, src.authority,
    src.authority_label, src.jurisdiction, src.licence
"""
# Documents outside their effective window at `as_of` are not evidence. Unattributed documents rank at the
# default authority (50).
_FROM = """
    FROM document_chunks c
    JOIN document_sources s ON s.id = c.source_id
    JOIN document_revisions r ON r.id = c.revision_id
    LEFT JOIN sources src ON src.id = s.registry_source_id
    WHERE c.tenant_id = :tenant_id AND s.is_active
      AND (s.effective_from IS NULL OR s.effective_from <= :as_of)
      AND (s.effective_to IS NULL OR s.effective_to > :as_of)
"""


def _source_clause(source_keys: Optional[List[str]]) -> tuple[str, dict]:
    if not source_keys:
        return "", {}
    return "AND src.key = ANY(:source_keys)", {"source_keys": list(source_keys)}


@dataclass
class RetrievedChunk:
    chunk_id: str
    source_id: str
    content: str
    section_path: str
    heading: str
    chunk_type: str
    acl_groups: list
    vector_score: Optional[float] = None
    bm25_rank: Optional[int] = None
    rrf_score: float = 0.0
    rerank_score: Optional[float] = None
    metadata: dict = field(default_factory=dict)
    revision_id: Optional[str] = None
    revision_number: Optional[int] = None
    content_hash: Optional[str] = None
    document_title: Optional[str] = None
    document_url: Optional[str] = None
    external_id: Optional[str] = None
    source_type: Optional[str] = None
    extra: dict = field(default_factory=dict)


_EXTRA = ("effective_from", "effective_to", "supersedes", "document_metadata", "provenance", "ingested_at",
          "source_key", "source_name", "source_kind", "authority", "authority_label", "jurisdiction", "licence")


def _iso(v):
    return v.replace(microsecond=0).isoformat() + "Z" if v is not None else None


def _from_row(row, **scores) -> "RetrievedChunk":
    return RetrievedChunk(
        chunk_id=row["chunk_id"], source_id=row["source_id"], content=row["content"],
        section_path=row["section_path"] or "", heading=row["heading"] or "", chunk_type=row["chunk_type"],
        acl_groups=row["acl_groups"] or [], metadata=row["metadata"] or {},
        revision_id=row["revision_id"], revision_number=row["revision_number"], content_hash=row["content_hash"],
        document_title=row["document_title"], document_url=row["document_url"], external_id=row["external_id"],
        source_type=row["source_type"], extra={k: row[k] for k in _EXTRA if k in row}, **scores,
    )


async def retrieve(
    db: AsyncSession,
    query: str,
    acl_groups: Optional[List[str]] = None,
    top_k: int = None,
    vector_top_k: int = None,
    bm25_top_k: int = None,
    diagnostics: bool = False,
    tenant_id=None,
    source_keys: Optional[List[str]] = None,
    as_of=None,
) -> dict:
    """
    Main retrieval entry point.
    Returns top-K reranked chunks with optional diagnostics.
    tenant_id is required: retrieval never runs unscoped.
    """
    if tenant_id is None:
        raise ValueError("retrieve() requires tenant_id")
    top_k = top_k or settings.RETRIEVAL_FINAL_TOP_K
    vector_top_k = vector_top_k or settings.RETRIEVAL_VECTOR_TOP_K
    bm25_top_k = bm25_top_k or settings.RETRIEVAL_BM25_TOP_K

    from core.models import utcnow
    scope = {"source_keys": source_keys, "as_of": as_of or utcnow()}

    # 1. Embed query
    query_embedding = await embed_query(query)

    # 2. Vector search
    vector_hits = await _vector_search(db, query_embedding, vector_top_k, acl_groups, tenant_id, **scope)

    # 3. BM25 full-text search
    bm25_hits = await _bm25_search(db, query, bm25_top_k, acl_groups, tenant_id, **scope)

    # 4. RRF merge
    merged = _reciprocal_rank_fusion(vector_hits, bm25_hits)

    # 5. Rerank top candidates
    candidates = merged[:top_k * 3]  # rerank a larger pool
    reranked = _rerank(query, candidates) if settings.RERANKER_ENABLED else candidates

    final_chunks = reranked[:top_k]

    result = {
        "query": query,
        "chunks": [_chunk_to_dict(c) for c in final_chunks],
        "total_retrieved": len(merged),
    }

    if diagnostics:
        result["diagnostics"] = {
            "vector_hits": len(vector_hits),
            "bm25_hits": len(bm25_hits),
            "after_rrf": len(merged),
            "after_rerank": len(reranked),
            "rerank_applied": settings.RERANKER_ENABLED,
            "acl_filter_applied": True,
            "acl_public_only": not acl_groups,
            "top_rrf_scores": [
                {"chunk_id": c.chunk_id, "rrf_score": round(c.rrf_score, 4)}
                for c in merged[:10]
            ],
        }

    return result


async def _vector_search(
    db: AsyncSession,
    embedding: List[float],
    top_k: int,
    acl_groups: Optional[List[str]],
    tenant_id,
    source_keys: Optional[List[str]] = None,
    as_of=None,
) -> List[RetrievedChunk]:
    """Cosine similarity search via pgvector HNSW index, scoped to one tenant."""
    embedding_str = "[" + ",".join(str(v) for v in embedding) + "]"
    acl_clause, acl_params = _acl_clause(acl_groups)
    src_clause, src_params = _source_clause(source_keys)
    params: dict = {"embedding": embedding_str, "top_k": top_k, "tenant_id": str(tenant_id), "as_of": as_of,
                    **acl_params, **src_params}
    sql = text(f"""
        SELECT {_SELECT}, 1 - (c.embedding <=> CAST(:embedding AS vector)) AS vector_score
        {_FROM} {acl_clause} {src_clause}
        ORDER BY c.embedding <=> CAST(:embedding AS vector)
        LIMIT :top_k
    """)
    rows = (await db.execute(sql, params)).mappings().all()
    return [_from_row(row, vector_score=float(row["vector_score"])) for row in rows]


async def _bm25_search(
    db: AsyncSession,
    query: str,
    top_k: int,
    acl_groups: Optional[List[str]],
    tenant_id,
    source_keys: Optional[List[str]] = None,
    as_of=None,
) -> List[RetrievedChunk]:
    """Full-text search using PostgreSQL tsvector + ts_rank (BM25-style ranking, not true BM25)."""
    acl_clause, acl_params = _acl_clause(acl_groups)
    src_clause, src_params = _source_clause(source_keys)
    params: dict = {"query": query, "top_k": top_k, "tenant_id": str(tenant_id), "as_of": as_of,
                    **acl_params, **src_params}
    sql = text(f"""
        SELECT {_SELECT},
            ts_rank(to_tsvector('english', c.content), plainto_tsquery('english', :query)) AS bm25_score
        {_FROM}
          AND to_tsvector('english', c.content) @@ plainto_tsquery('english', :query)
          {acl_clause} {src_clause}
        ORDER BY bm25_score DESC
        LIMIT :top_k
    """)
    rows = (await db.execute(sql, params)).mappings().all()
    return [_from_row(row) for row in rows]


def _reciprocal_rank_fusion(
    vector_hits: List[RetrievedChunk],
    bm25_hits: List[RetrievedChunk],
    k: int = 60,
) -> List[RetrievedChunk]:
    """
    Merge two ranked lists using Reciprocal Rank Fusion.
    RRF score = sum of 1/(k + rank) across lists.
    """
    scores: dict[str, float] = {}
    chunk_map: dict[str, RetrievedChunk] = {}

    for rank, chunk in enumerate(vector_hits, 1):
        scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0) + 1 / (k + rank)
        chunk_map[chunk.chunk_id] = chunk

    for rank, chunk in enumerate(bm25_hits, 1):
        scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0) + 1 / (k + rank)
        if chunk.chunk_id not in chunk_map:
            chunk_map[chunk.chunk_id] = chunk
        chunk_map[chunk.chunk_id].bm25_rank = rank

    for chunk_id, score in scores.items():
        chunk_map[chunk_id].rrf_score = score

    return sorted(chunk_map.values(), key=lambda c: c.rrf_score, reverse=True)


def _rerank(query: str, chunks: List[RetrievedChunk]) -> List[RetrievedChunk]:
    """Cross-encoder reranking for final precision boost."""
    if not chunks:
        return chunks
    reranker = _get_reranker()
    pairs = [(query, c.content) for c in chunks]
    scores = reranker.predict(pairs)
    for chunk, score in zip(chunks, scores):
        chunk.rerank_score = float(score)
    return sorted(chunks, key=lambda c: c.rerank_score, reverse=True)


def _chunk_to_dict(chunk: RetrievedChunk) -> dict:
    return {
        "chunk_id": chunk.chunk_id,
        "source_id": chunk.source_id,
        "content": chunk.content,
        "section_path": chunk.section_path,
        "heading": chunk.heading,
        "chunk_type": chunk.chunk_type,
        "vector_score": chunk.vector_score,
        "rrf_score": round(chunk.rrf_score, 4),
        "rerank_score": round(chunk.rerank_score, 4) if chunk.rerank_score is not None else None,
        "revision_id": chunk.revision_id,
        "revision_number": chunk.revision_number,
        "content_hash": chunk.content_hash,
        "document_title": chunk.document_title,
        "document_url": chunk.document_url,
        "external_id": chunk.external_id,
        "page": (chunk.metadata or {}).get("page"),
        "locator": (chunk.metadata or {}).get("locator"),
        "source": _source_view(chunk),
    }


def _source_view(chunk: RetrievedChunk) -> dict:
    """The provenance chain of one passage: registry source, document validity, revision envelope."""
    x = chunk.extra or {}
    prov = x.get("provenance") or {}
    authority = x.get("authority")
    return {
        "key": x.get("source_key"),
        "name": x.get("source_name"),
        "kind": x.get("source_kind") or ("connector" if chunk.source_type not in ("api", "upload", None) else "documents"),
        "authority": 50 if authority is None else authority,
        "authority_label": x.get("authority_label"),
        "jurisdiction": x.get("jurisdiction"),
        "licence": x.get("licence"),
        "source_type": chunk.source_type,
        "effective_from": _iso(x.get("effective_from")),
        "effective_to": _iso(x.get("effective_to")),
        "supersedes": list(x.get("supersedes") or []),
        "retrieved_at": prov.get("retrieved_at") or _iso(x.get("ingested_at")),
        "method": prov.get("method"),
        "upstream_url": prov.get("upstream_url"),
        "upstream_version": prov.get("upstream_version"),
        "record": (x.get("document_metadata") or {}).get("record"),
    }
