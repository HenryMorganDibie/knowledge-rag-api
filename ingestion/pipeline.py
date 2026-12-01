"""
Core ingestion pipeline.

Key guarantees:
- Tenant scoping: every row written carries the caller's tenant_id.
- Fingerprint-based change detection: unchanged docs are skipped entirely.
- Atomic publishing: new chunks are inserted and old chunks deleted in a
  single transaction, so stale chunks are never visible during re-ingestion.
- Passage-level change capture: the content hashes of the outgoing and
  incoming chunks are compared inside the same transaction. This is what lets
  drift detection say "the passage this answer cited no longer exists", not
  merely "the document changed".
- Raw files and chunk artifacts are stored in object storage before commit
  (when storage is enabled).
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.logger import get_logger
from core.models import DocumentChunk, DocumentRevision, DocumentSource, utcnow
from core.text import content_hash
from ingestion.processors.chunker import Chunk, StructureAwareChunker
from ingestion.processors.embedder import embed_texts
from ingestion.processors.image_describer import describe_image_from_url
from storage.s3_client import upload_chunk_artifact, upload_raw_document

logger = get_logger(__name__)
chunker = StructureAwareChunker()


@dataclass
class PassageChange:
    """What changed between the previous and the new published revision of one document."""
    source_id: uuid.UUID
    previous_revision_id: Optional[uuid.UUID]
    new_revision_id: Optional[uuid.UUID]
    removed: Dict[str, dict] = field(default_factory=dict)   # content_hash -> {content, section_path}
    added: Dict[str, dict] = field(default_factory=dict)
    unchanged_hashes: List[str] = field(default_factory=list)
    deleted_document: bool = False


# Hook run inside the publish transaction (drift detection registers here).
PublishHook = Callable[[AsyncSession, uuid.UUID, PassageChange], Awaitable[Optional[dict]]]
_publish_hooks: List[PublishHook] = []


def register_publish_hook(hook: PublishHook) -> None:
    if hook not in _publish_hooks:
        _publish_hooks.append(hook)


async def _run_hooks(db: AsyncSession, tenant_id: uuid.UUID, change: PassageChange) -> List[dict]:
    results = []
    for hook in _publish_hooks:
        outcome = await hook(db, tenant_id, change)
        if outcome:
            results.append(outcome)
    return results


async def _current_passages(db: AsyncSession, source_id: uuid.UUID) -> Dict[str, dict]:
    rows = (await db.execute(
        select(DocumentChunk.content_hash, DocumentChunk.content, DocumentChunk.section_path, DocumentChunk.revision_id)
        .where(DocumentChunk.source_id == source_id)
    )).all()
    return {
        (r.content_hash or content_hash(r.content)): {"content": r.content, "section_path": r.section_path or "",
                                                      "revision_id": r.revision_id}
        for r in rows
    }


_DEFAULT_METHODS = {"upload": "upload", "api": "api_push", "records": "structured_records", "web": "web_fetch",
                    "feed": "feed_fetch"}


def build_provenance(given: Optional[dict], *, source_type: str, url: Optional[str], fingerprint: str,
                     retrieved_at, raw_filename: Optional[str], connector_id: Optional[uuid.UUID]) -> dict:
    """
    The provenance envelope recorded on every revision: how the content
    arrived, from where, which upstream version, and what was done to it.
    Callers add what only they know (an ETag, a record system's version).
    """
    env = {
        "method": _DEFAULT_METHODS.get(source_type, "connector"),
        "source_type": source_type,
        "retrieved_at": retrieved_at.replace(microsecond=0).isoformat() + "Z",
        "upstream_url": url,
        "upstream_version": None,
        "raw_sha256": fingerprint,
        "raw_filename": raw_filename,
        "connector_id": str(connector_id) if connector_id else None,
        "transforms": [],
    }
    env.update({k: v for k, v in (given or {}).items() if v is not None})
    env["transforms"] = list(env.get("transforms") or []) + ["html-normalise", "structure-aware-chunking"]
    return env


def locate(chunk: Chunk, base: Optional[dict], url: Optional[str]) -> dict:
    """Where inside the source this passage sits: a page, a record's fields, or a section of a URL."""
    meta = chunk.metadata or {}
    loc = dict(base or {})
    if meta.get("page") is not None:
        loc.setdefault("type", "page")
        loc["page"] = meta["page"]
    if chunk.section_path:
        loc["section"] = chunk.section_path
    if url and "url" not in loc:
        loc["url"] = url
    loc.setdefault("type", "section")
    loc["chunk_index"] = chunk.chunk_index
    return loc


async def ingest_document(
    db: AsyncSession,
    source_type: str,
    external_id: str,
    title: str,
    html_content: str,
    raw_bytes: bytes,
    url: Optional[str],
    category_path: Optional[str],
    acl_groups: List[str],
    fingerprint: str,
    job_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
    metadata: Optional[dict] = None,
    connector_id: Optional[uuid.UUID] = None,
    raw_filename: Optional[str] = None,
    registry_source_id: Optional[uuid.UUID] = None,
    provenance: Optional[dict] = None,
    effective_from=None,
    effective_to=None,
    supersedes: Optional[List[str]] = None,
    locator_base: Optional[dict] = None,
) -> dict:
    """
    Ingest (or skip) one document for one tenant and publish it atomically.
    Returns a summary with the action taken, revision, chunk count and any
    drift outcomes produced by publish hooks.
    """
    if tenant_id is None:
        from core.models import DEFAULT_TENANT_ID
        tenant_id = DEFAULT_TENANT_ID

    # 1. Look up existing source record (scoped to the tenant)
    source = (await db.execute(
        select(DocumentSource).where(DocumentSource.tenant_id == tenant_id,
                                     DocumentSource.external_id == external_id)
    )).scalar_one_or_none()

    temporal = {"effective_from": effective_from, "effective_to": effective_to,
                "supersedes": sorted(set(supersedes or []))}

    # 2. Fingerprint check: skip if unchanged (validity metadata can still change without a new revision)
    if source and source.is_active and source.content_fingerprint == fingerprint:
        logger.info(f"Skipping unchanged document: {external_id}")
        updates = {k: v for k, v in temporal.items() if (getattr(source, k) or None) != (v or None)}
        if registry_source_id and source.registry_source_id != registry_source_id:
            updates["registry_source_id"] = registry_source_id
        if updates:
            for k, v in updates.items():
                setattr(source, k, v)
            await db.commit()
        return {"action": "skipped", "external_id": external_id, "source_id": str(source.id), "chunks": 0}

    now = utcnow()
    meta = dict(metadata or {})
    if category_path:
        meta.setdefault("category_path", category_path)

    # 3. Upsert DocumentSource
    if source is None:
        source = DocumentSource(
            tenant_id=tenant_id, external_id=external_id, source_type=source_type, title=title, url=url,
            acl_groups=acl_groups, content_fingerprint=fingerprint, last_ingested_at=now, is_active=True,
            connector_id=connector_id, metadata_=meta, registry_source_id=registry_source_id, **temporal,
        )
        db.add(source)
        await db.flush()
        revision_number = 1
        previous_revision_id = None
    else:
        source.title = title
        source.url = url
        source.acl_groups = acl_groups
        source.content_fingerprint = fingerprint
        source.last_ingested_at = now
        source.is_active = True
        source.metadata_ = {**(source.metadata_ or {}), **meta}
        if connector_id:
            source.connector_id = connector_id
        if registry_source_id:
            source.registry_source_id = registry_source_id
        for k, v in temporal.items():
            setattr(source, k, v)
        last_rev = (await db.execute(
            select(DocumentRevision).where(DocumentRevision.source_id == source.id)
            .order_by(DocumentRevision.revision_number.desc()).limit(1)
        )).scalars().first()
        revision_number = (last_rev.revision_number + 1) if last_rev else 1
        previous_revision_id = last_rev.id if last_rev else None

    # 4. Upload raw file
    s3_raw_key = await asyncio.to_thread(
        upload_raw_document, raw_bytes, source_type, external_id,
        raw_filename or f"content_rev{revision_number}.html", revision_number, str(tenant_id),
    )

    # 5. Create revision record
    revision = DocumentRevision(
        tenant_id=tenant_id, source_id=source.id, revision_number=revision_number,
        content_fingerprint=fingerprint, s3_raw_key=s3_raw_key, ingested_at=now,
        provenance=build_provenance(provenance, source_type=source_type, url=url, fingerprint=fingerprint,
                                    retrieved_at=now, raw_filename=raw_filename, connector_id=connector_id),
    )
    db.add(revision)
    await db.flush()

    # 6. Chunk the document
    chunks: List[Chunk] = chunker.chunk_html(html_content, base_title=title)
    logger.info(f"Chunked '{title}' into {len(chunks)} chunks")

    # 7. Enrich image_description chunks with vision model descriptions
    if settings.OPENAI_API_KEY:
        for chunk in chunks:
            if chunk.chunk_type == "image_description" and chunk.metadata.get("img_src"):
                description = await describe_image_from_url(chunk.metadata["img_src"])
                if description:
                    chunk.content = description

    # 8. Embed all chunks in batch (before the transaction's write phase)
    embeddings = await embed_texts([c.content for c in chunks])

    # 9. Capture outgoing passages, then ATOMIC PUBLISH: delete old, insert new.
    previous = await _current_passages(db, source.id)
    await db.execute(delete(DocumentChunk).where(DocumentChunk.source_id == source.id))

    incoming: Dict[str, dict] = {}
    for chunk, embedding in zip(chunks, embeddings):
        digest = content_hash(chunk.content)
        chunk.metadata = {**(chunk.metadata or {}), "locator": locate(chunk, locator_base, url)}
        artifact_key = await asyncio.to_thread(upload_chunk_artifact, {
            "tenant_id": str(tenant_id), "source_id": str(source.id), "revision_id": str(revision.id),
            "chunk_index": chunk.chunk_index, "content": chunk.content, "content_hash": digest,
            "section_path": chunk.section_path, "heading": chunk.heading, "chunk_type": chunk.chunk_type,
            "metadata": chunk.metadata,
        }, str(source.id), chunk.chunk_index, str(revision.id), str(tenant_id))
        db.add(DocumentChunk(
            tenant_id=tenant_id, source_id=source.id, revision_id=revision.id, chunk_index=chunk.chunk_index,
            content=chunk.content, content_hash=digest, section_path=chunk.section_path, heading=chunk.heading,
            chunk_type=chunk.chunk_type, token_count=chunk.token_count, embedding=embedding,
            s3_artifact_key=artifact_key, acl_groups=acl_groups, metadata_=chunk.metadata,
        ))
        incoming.setdefault(digest, {"content": chunk.content, "section_path": chunk.section_path or ""})

    revision.chunk_count = len(chunks)
    change = PassageChange(
        source_id=source.id, previous_revision_id=previous_revision_id, new_revision_id=revision.id,
        removed={h: v for h, v in previous.items() if h not in incoming},
        added={h: v for h, v in incoming.items() if h not in previous},
        unchanged_hashes=[h for h in incoming if h in previous],
    )
    revision.change_summary = (
        "Initial revision." if previous_revision_id is None else
        f"{len(change.removed)} passage(s) removed or edited, {len(change.added)} added, "
        f"{len(change.unchanged_hashes)} unchanged."
    )
    await db.flush()
    hook_results = await _run_hooks(db, tenant_id, change) if previous_revision_id else []
    await db.commit()

    logger.info(f"Published {len(chunks)} chunks for '{title}' (rev {revision_number})")
    return {
        "action": "ingested",
        "external_id": external_id,
        "source_id": str(source.id),
        "revision": revision_number,
        "revision_id": str(revision.id),
        "chunks": len(chunks),
        "change_summary": revision.change_summary,
        "drift": hook_results,
    }


async def delete_document(db: AsyncSession, tenant_id: uuid.UUID, source_id: uuid.UUID) -> Optional[dict]:
    """Withdraw a document: its chunks leave retrieval at once and every receipt citing it goes stale."""
    source = (await db.execute(
        select(DocumentSource).where(DocumentSource.tenant_id == tenant_id, DocumentSource.id == source_id)
    )).scalar_one_or_none()
    if source is None:
        return None
    previous = await _current_passages(db, source.id)
    await db.execute(delete(DocumentChunk).where(DocumentChunk.source_id == source.id))
    source.is_active = False
    source.content_fingerprint = None
    last_rev_id = next((v["revision_id"] for v in previous.values()), None)
    change = PassageChange(source_id=source.id, previous_revision_id=last_rev_id, new_revision_id=None,
                           removed={h: {k: v[k] for k in ("content", "section_path")} for h, v in previous.items()},
                           deleted_document=True)
    hook_results = await _run_hooks(db, tenant_id, change)
    await db.commit()
    return {"source_id": str(source.id), "chunks_removed": len(previous), "drift": hook_results}
