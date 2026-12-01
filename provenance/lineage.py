"""
Lineage: the full chain behind a cited passage, from the answer back to the
upstream system it came from.

  receipt -> citation (snapshot + hash) -> chunk locator -> revision
  (provenance envelope) -> document (validity, supersedes) -> registry source
  (kind, authority, jurisdiction, licence)
"""

import uuid
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import AnswerReceipt, DocumentChunk, DocumentRevision, DocumentSource, ReceiptCitation, Source


def _iso(dt) -> Optional[str]:
    return dt.replace(microsecond=0).isoformat() + "Z" if dt else None


def source_view(s: Optional[Source]) -> Optional[dict]:
    if s is None:
        return None
    return {"key": s.key, "name": s.name, "kind": s.kind, "authority": s.authority,
            "authority_label": s.authority_label, "publisher": s.publisher, "jurisdiction": s.jurisdiction,
            "licence": s.licence, "url": s.url, "is_active": s.is_active,
            "last_refreshed_at": _iso(s.last_refreshed_at)}


def document_view(d: DocumentSource) -> dict:
    return {"source_id": str(d.id), "external_id": d.external_id, "title": d.title, "url": d.url,
            "source_type": d.source_type, "is_active": d.is_active, "effective_from": _iso(d.effective_from),
            "effective_to": _iso(d.effective_to), "supersedes": list(d.supersedes or [])}


def revision_view(r: Optional[DocumentRevision]) -> Optional[dict]:
    if r is None:
        return None
    return {"revision_id": str(r.id), "revision_number": r.revision_number, "ingested_at": _iso(r.ingested_at),
            "content_fingerprint": r.content_fingerprint, "change_summary": r.change_summary,
            "provenance": r.provenance or {}}


async def _registry(db: AsyncSession, doc: Optional[DocumentSource]) -> Optional[Source]:
    if doc is None or doc.registry_source_id is None:
        return None
    return await db.get(Source, doc.registry_source_id)


async def receipt_lineage(db: AsyncSession, tenant_id: uuid.UUID, receipt_id: str) -> Optional[dict]:
    receipt = (await db.execute(select(AnswerReceipt).where(
        AnswerReceipt.tenant_id == tenant_id, AnswerReceipt.id == receipt_id))).scalar_one_or_none()
    if receipt is None:
        return None
    citations = (await db.execute(select(ReceiptCitation).where(
        ReceiptCitation.tenant_id == tenant_id, ReceiptCitation.receipt_id == receipt_id)
        .order_by(ReceiptCitation.citation_index))).scalars().all()
    chain = []
    for c in citations:
        doc = await db.get(DocumentSource, c.source_id)
        rev = await db.get(DocumentRevision, c.revision_id)
        live = (await db.execute(select(DocumentChunk.id).where(
            DocumentChunk.tenant_id == tenant_id, DocumentChunk.source_id == c.source_id,
            DocumentChunk.content_hash == c.content_hash).limit(1))).scalar_one_or_none()
        registry = await _registry(db, doc)
        chain.append({
            "index": c.citation_index,
            "passage": {"content_hash": c.content_hash, "content_at_answer_time": c.content,
                        "locator": c.locator, "section_path": c.section_path, "page": c.page,
                        "record": (c.provenance or {}).get("record")},
            "status": "stale" if c.stale_at else ("current" if live and doc is not None and doc.is_active
                                                  else "not-in-current-revision"),
            "revision": revision_view(rev),
            "document": document_view(doc) if doc else {"source_id": str(c.source_id), "external_id": c.external_id},
            "registry_source": source_view(registry) or ((c.provenance or {}).get("source")),
        })
    return {"receipt_id": receipt.id, "issued_at": receipt.payload.get("issued_at"),
            "payload_version": receipt.payload.get("v"), "validity": receipt.validity,
            "as_of": receipt.payload.get("as_of"), "reconciliation": receipt.payload.get("reconciliation"),
            "citations": chain}


async def evidence(db: AsyncSession, tenant_id: uuid.UUID, chunk_id: uuid.UUID) -> Optional[dict]:
    chunk = (await db.execute(select(DocumentChunk).where(
        DocumentChunk.tenant_id == tenant_id, DocumentChunk.id == chunk_id))).scalar_one_or_none()
    if chunk is None:
        return None
    doc = await db.get(DocumentSource, chunk.source_id)
    rev = await db.get(DocumentRevision, chunk.revision_id)
    meta = chunk.metadata_ or {}
    return {"chunk_id": str(chunk.id), "content": chunk.content, "content_hash": chunk.content_hash,
            "section_path": chunk.section_path, "locator": meta.get("locator"),
            "acl_groups": chunk.acl_groups or [], "revision": revision_view(rev), "document": document_view(doc),
            "record": (doc.metadata_ or {}).get("record") if doc else None,
            "registry_source": source_view(await _registry(db, doc))}
