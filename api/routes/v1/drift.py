"""Drift events, the drift report, contradictions and coverage gaps."""

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from analysis.contradictions import find_contradictions
from analysis.gaps import coverage_gaps
from api.routes.v1.query import _query_limit
from core.auth import Context, context
from core.models import AnswerReceipt, DocumentChunk, DocumentSource, DriftEvent, ReceiptCitation, utcnow
from drift.service import event_payload
from retrieval.hybrid_retriever import retrieve

router = APIRouter()


def _naive(dt: Optional[datetime]) -> Optional[datetime]:
    return dt.replace(tzinfo=None) if dt else None


@router.get("/drift/events")
async def list_drift_events(
    status: Optional[str] = Query(None, pattern="^(open|acknowledged)$"),
    affecting_answers: bool = Query(False, description="Only events that made at least one receipt stale."),
    since: Optional[datetime] = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    ctx: Context = Depends(context("drift")),
):
    stmt = select(DriftEvent).where(DriftEvent.tenant_id == ctx.tenant_id)
    if status:
        stmt = stmt.where(DriftEvent.status == status)
    if affecting_answers:
        stmt = stmt.where(DriftEvent.receipts_affected > 0)
    if since:
        stmt = stmt.where(DriftEvent.detected_at >= _naive(since))
    rows = (await ctx.db.execute(stmt.order_by(DriftEvent.detected_at.desc()).limit(limit).offset(offset))).scalars()
    return {"events": [event_payload(e, []) for e in rows], "limit": limit, "offset": offset}


@router.get("/drift/events/{event_id}")
async def get_drift_event(event_id: uuid.UUID, ctx: Context = Depends(context("drift"))):
    event = (await ctx.db.execute(select(DriftEvent).where(
        DriftEvent.tenant_id == ctx.tenant_id, DriftEvent.id == event_id))).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail="Drift event not found.")
    rows = (await ctx.db.execute(
        select(AnswerReceipt.id, AnswerReceipt.payload, AnswerReceipt.query_text, ReceiptCitation.content)
        .join(ReceiptCitation, ReceiptCitation.receipt_id == AnswerReceipt.id)
        .where(ReceiptCitation.drift_event_id == event.id).order_by(AnswerReceipt.issued_at.desc()))).all()
    affected = [{"receipt_id": r.id, "issued_at": r.payload.get("issued_at"), "query": r.query_text,
                 "cited_passage_at_answer_time": r.content} for r in rows]
    out = event_payload(event, [a["receipt_id"] for a in affected])
    out["affected_receipts"] = affected
    out["note"] = event.note
    return out


class Acknowledge(BaseModel):
    note: Optional[str] = Field(default=None, max_length=2000)


@router.post("/drift/events/{event_id}/acknowledge")
async def acknowledge_drift_event(event_id: uuid.UUID, body: Acknowledge, ctx: Context = Depends(context("drift"))):
    event = (await ctx.db.execute(select(DriftEvent).where(
        DriftEvent.tenant_id == ctx.tenant_id, DriftEvent.id == event_id))).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail="Drift event not found.")
    event.status, event.acknowledged_at, event.note = "acknowledged", utcnow(), body.note
    await ctx.db.commit()
    return event_payload(event, [])


@router.get("/drift/report")
async def drift_report(since: Optional[datetime] = None, ctx: Context = Depends(context("drift"))):
    """Totals and the documents whose changes invalidated the most answers."""
    t = ctx.tenant_id
    since = _naive(since)
    ev_filter = [DriftEvent.tenant_id == t] + ([DriftEvent.detected_at >= since] if since else [])
    rc_filter = [AnswerReceipt.tenant_id == t] + ([AnswerReceipt.issued_at >= since] if since else [])
    events, affected = (await ctx.db.execute(
        select(func.count(), func.coalesce(func.sum(DriftEvent.receipts_affected), 0)).where(*ev_filter))).one()
    validity = dict((await ctx.db.execute(
        select(AnswerReceipt.validity, func.count()).where(*rc_filter).group_by(AnswerReceipt.validity))).all())
    top = (await ctx.db.execute(
        select(DriftEvent.source_id, func.max(DriftEvent.document_title), func.max(DriftEvent.external_id),
               func.count(), func.sum(DriftEvent.receipts_affected))
        .where(*ev_filter).group_by(DriftEvent.source_id)
        .order_by(func.sum(DriftEvent.receipts_affected).desc()).limit(10))).all()
    open_events = (await ctx.db.execute(select(func.count()).where(
        *ev_filter, DriftEvent.status == "open", DriftEvent.receipts_affected > 0))).scalar()
    return {
        "since": since.isoformat() if since else None,
        "drift_events": events,
        "receipts_invalidated": int(affected),
        "open_events_affecting_answers": open_events,
        "receipts_by_validity": {"current": validity.get("current", 0), "stale": validity.get("stale", 0)},
        "documents": [{"source_id": str(s), "title": title, "external_id": ext, "revisions": n,
                       "receipts_invalidated": int(a or 0)} for s, title, ext, n, a in top],
    }


class ContradictionRequest(BaseModel):
    topic: Optional[str] = Field(default=None, max_length=500,
                                 description="Restrict to passages about a topic. Empty = scan the whole library.")
    acl_groups: Optional[list[str]] = Field(default=None, max_length=50)
    limit: int = Field(default=25, ge=1, le=100)


SCAN_CAP = 1500   # passages examined in a whole-library scan


@router.post("/analysis/contradictions", dependencies=[_query_limit])
async def contradictions(body: ContradictionRequest, ctx: Context = Depends(context("drift"))):
    """Statements in different documents that disagree (numbers, deadlines, negation)."""
    groups = ctx.principal.resolve_groups(body.acl_groups)
    if body.topic:
        found = await retrieve(db=ctx.db, query=body.topic, acl_groups=groups, top_k=20, tenant_id=ctx.tenant_id)
        chunks = found["chunks"]
    else:
        rows = (await ctx.db.execute(
            select(DocumentChunk.id, DocumentChunk.source_id, DocumentChunk.content, DocumentChunk.chunk_type,
                   DocumentChunk.section_path, DocumentChunk.heading, DocumentChunk.acl_groups, DocumentSource.title)
            .join(DocumentSource, DocumentSource.id == DocumentChunk.source_id)
            .where(DocumentChunk.tenant_id == ctx.tenant_id, DocumentSource.is_active.is_(True),
                   DocumentChunk.content.op("~")(r"\d"))
            .limit(SCAN_CAP))).all()
        # Same fail-closed ACL rule as retrieval, applied in Python for the scan.
        allowed = set(groups)
        chunks = [{"chunk_id": str(r.id), "source_id": str(r.source_id), "content": r.content,
                   "chunk_type": r.chunk_type, "section_path": r.section_path, "heading": r.heading,
                   "document_title": r.title}
                  for r in rows if not (r.acl_groups or []) or allowed & set(r.acl_groups or [])]
    return {"topic": body.topic, "passages_examined": len(chunks),
            "contradictions": find_contradictions(chunks, limit=body.limit)}


@router.get("/analysis/gaps")
async def gaps(since: Optional[datetime] = None, limit: int = Query(25, ge=1, le=100),
               ctx: Context = Depends(context("drift"))):
    """Questions the knowledge base could not answer, partially supported answers, and negative feedback."""
    return await coverage_gaps(ctx.db, ctx.tenant_id, _naive(since), limit)
