"""
Drift detection.

Runs inside the publish transaction of every document revision or
withdrawal (registered as a pipeline publish hook). It:

1. records a DriftEvent describing which passages were removed or added;
2. finds every receipt citing a passage that no longer exists (by content
   hash, so an edit elsewhere in the document does not count) and marks the
   citation and the receipt stale;
3. writes webhook deliveries to the outbox in the same transaction, so a
   notification is sent if and only if the change was committed.
"""

import uuid
from typing import List, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import (AnswerReceipt, DocumentRevision, DocumentSource, DriftEvent, ReceiptCitation,
                         WebhookDelivery, WebhookEndpoint, utcnow)
from ingestion.pipeline import PassageChange, register_publish_hook

EXCERPT = 280


def _passages(items: dict) -> List[dict]:
    return [{"content_hash": h, "section_path": v.get("section_path", ""),
             "excerpt": v["content"][:EXCERPT] + ("..." if len(v["content"]) > EXCERPT else "")}
            for h, v in items.items()]


async def _revision_number(db: AsyncSession, revision_id: Optional[uuid.UUID]) -> Optional[int]:
    if revision_id is None:
        return None
    return (await db.execute(select(DocumentRevision.revision_number)
                             .where(DocumentRevision.id == revision_id))).scalar_one_or_none()


def event_payload(event: DriftEvent, affected: List[str]) -> dict:
    return {
        "id": str(event.id),
        "kind": event.kind,
        "detected_at": event.detected_at.isoformat() + "Z",
        "document": {"source_id": str(event.source_id), "external_id": event.external_id,
                     "title": event.document_title},
        "previous_revision": event.previous_revision_number,
        "new_revision": event.new_revision_number,
        "passages_removed": event.passages_removed,
        "passages_added": event.passages_added,
        "receipts_affected": event.receipts_affected,
        "affected_receipt_ids": affected[:500],
        "removed_passages": event.removed_passages,
        "added_passages": event.added_passages,
        "status": event.status,
    }


async def enqueue(db: AsyncSession, tenant_id: uuid.UUID, event_type: str, event_id: str, data: dict) -> int:
    endpoints = (await db.execute(select(WebhookEndpoint).where(
        WebhookEndpoint.tenant_id == tenant_id, WebhookEndpoint.is_active.is_(True)))).scalars().all()
    count = 0
    for ep in endpoints:
        if event_type in (ep.events or []) or "*" in (ep.events or []):
            db.add(WebhookDelivery(tenant_id=tenant_id, endpoint_id=ep.id, event_type=event_type, event_id=event_id,
                                   payload={"type": event_type, "id": event_id, "created_at": utcnow().isoformat() + "Z",
                                            "data": data}))
            count += 1
    return count


async def record_change(db: AsyncSession, tenant_id: uuid.UUID, change: PassageChange) -> Optional[dict]:
    if not change.removed and not change.added and not change.deleted_document:
        return None
    source = await db.get(DocumentSource, change.source_id)
    now = utcnow()
    event = DriftEvent(
        id=uuid.uuid4(), tenant_id=tenant_id, kind="withdrawn" if change.deleted_document else "revised",
        source_id=change.source_id, external_id=source.external_id if source else None,
        document_title=source.title if source else None,
        previous_revision_id=change.previous_revision_id,
        previous_revision_number=await _revision_number(db, change.previous_revision_id),
        new_revision_id=change.new_revision_id, new_revision_number=await _revision_number(db, change.new_revision_id),
        detected_at=now, passages_removed=len(change.removed), passages_added=len(change.added),
        removed_passages=_passages(change.removed), added_passages=_passages(change.added),
    )
    db.add(event)
    await db.flush()

    affected: List[str] = []
    if change.removed or change.deleted_document:
        stmt = (update(ReceiptCitation)
                .where(ReceiptCitation.tenant_id == tenant_id, ReceiptCitation.source_id == change.source_id,
                       ReceiptCitation.stale_at.is_(None))
                .values(stale_at=now, drift_event_id=event.id)
                .returning(ReceiptCitation.receipt_id))
        if not change.deleted_document:
            stmt = stmt.where(ReceiptCitation.content_hash.in_(list(change.removed)))
        affected = sorted({r for (r,) in (await db.execute(stmt)).all()})
    if affected:
        title = event.document_title or event.external_id or "a document"
        reason = (f"'{title}' was withdrawn" if change.deleted_document else
                  f"'{title}' revision {event.new_revision_number} changed or removed a cited passage")
        await db.execute(update(AnswerReceipt)
                         .where(AnswerReceipt.tenant_id == tenant_id, AnswerReceipt.id.in_(affected),
                                AnswerReceipt.validity == "current")
                         .values(validity="stale", stale_at=now, stale_reason=reason))
    event.receipts_affected = len(affected)

    data = event_payload(event, affected)
    queued = await enqueue(db, tenant_id, "document.withdrawn" if change.deleted_document else "document.revised",
                           str(event.id), data)
    if affected:
        queued += await enqueue(db, tenant_id, "drift.detected", str(event.id), data)
    return {"drift_event_id": str(event.id), "receipts_affected": len(affected), "webhooks_queued": queued}


register_publish_hook(record_change)
