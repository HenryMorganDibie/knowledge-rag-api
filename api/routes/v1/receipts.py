"""
Answer receipts: read, list, verify, and the public keys that verify them.

Verification has two independent parts:
  signature  was this receipt issued by Probative, unmodified? (offline-checkable)
  currency   do the cited passages still exist in the current revisions of
             their documents? (needs the tenant's live data)
"""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from core.auth import Context, context
from core.models import AnswerReceipt, ReceiptCitation
from core.text import normalise, sha256_hex
from receipts.service import receipt_view, stale_citations
from receipts.signing import public_key_set, verify_signature

router = APIRouter()
public_router = APIRouter()


@public_router.get("/receipts/public-keys")
async def receipt_public_keys():
    """Ed25519 public keys (JWKS-style) for verifying receipts offline. No authentication."""
    return public_key_set()


async def _load(ctx: Context, receipt_id: str):
    receipt = (await ctx.db.execute(select(AnswerReceipt).where(
        AnswerReceipt.tenant_id == ctx.tenant_id, AnswerReceipt.id == receipt_id))).scalar_one_or_none()
    if receipt is None:
        raise HTTPException(status_code=404, detail="Receipt not found.")
    p = ctx.principal
    if not p.has("receipts") and not (p.subject_ref and p.subject_ref == receipt.subject_ref):
        # End users may read their own receipts; everything else needs the receipts scope.
        raise HTTPException(status_code=404, detail="Receipt not found.")
    citations = (await ctx.db.execute(select(ReceiptCitation).where(
        ReceiptCitation.receipt_id == receipt.id))).scalars().all()
    return receipt, citations


@router.get("/receipts")
async def list_receipts(
    validity: Optional[str] = Query(None, pattern="^(current|stale)$"),
    verification_status: Optional[str] = Query(None, pattern="^(verified|partial|abstained)$"),
    since: Optional[datetime] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: Context = Depends(context("receipts")),
):
    stmt = select(AnswerReceipt).where(AnswerReceipt.tenant_id == ctx.tenant_id)
    if validity:
        stmt = stmt.where(AnswerReceipt.validity == validity)
    if verification_status:
        stmt = stmt.where(AnswerReceipt.verification_status == verification_status)
    if since:
        stmt = stmt.where(AnswerReceipt.issued_at >= since.replace(tzinfo=None))
    rows = (await ctx.db.execute(stmt.order_by(AnswerReceipt.issued_at.desc()).limit(limit).offset(offset))).scalars()
    return {"receipts": [{
        "id": r.id, "issued_at": r.payload.get("issued_at"), "verification_status": r.verification_status,
        "validity": r.validity, "stale_reason": r.stale_reason, "citations": len(r.payload.get("citations", [])),
        "query": r.query_text,
    } for r in rows], "limit": limit, "offset": offset}


@router.get("/receipts/{receipt_id}")
async def get_receipt(receipt_id: str, ctx: Context = Depends(context("query"))):
    """A receipt with its signed payload, claim verdicts and a snapshot of every cited passage."""
    receipt, citations = await _load(ctx, receipt_id)
    return receipt_view(receipt, citations)


class VerifyRequest(BaseModel):
    payload: dict
    signature: str = Field(max_length=200)
    key_id: Optional[str] = Field(default=None, max_length=32)
    query: Optional[str] = Field(default=None, max_length=1000, description="Optional: check it matches query_sha256.")
    answer: Optional[str] = Field(default=None, max_length=20_000, description="Optional: check answer_sha256.")


@router.post("/receipts/verify")
async def verify_receipt(body: VerifyRequest, ctx: Context = Depends(context("query"))):
    valid, kid = verify_signature(body.payload, body.signature, body.key_id)
    hashes = {
        "query": None if body.query is None else sha256_hex(normalise(body.query)) == body.payload.get("query_sha256"),
        "answer": None if body.answer is None else sha256_hex(normalise(body.answer)) == body.payload.get("answer_sha256"),
    }
    currency = {"checked": False, "current": None, "stale_citations": []}
    if valid and body.payload.get("tenant_id") == str(ctx.tenant_id):
        stale = await stale_citations(ctx.db, ctx.tenant_id, body.payload.get("citations", []))
        currency = {"checked": True, "current": not stale,
                    "stale_citations": [{"index": c["index"], "external_id": c.get("external_id"),
                                         "revision_number": c.get("revision_number")} for c in stale]}
    return {"signature_valid": valid, "key_id": kid, "hashes_match": hashes, "currency": currency,
            "receipt_id": body.payload.get("receipt_id")}
