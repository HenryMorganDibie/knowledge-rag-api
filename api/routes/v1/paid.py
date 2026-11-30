"""
Paid knowledge endpoints (x402) and the public anchor log.

Publishers (a regulator's guidance library, a law firm's public know-how, a
standards body) list a collection; any agent can then buy single verified,
receipted answers with USDC, no account or API key needed.
"""

import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from anchoring.service import anchor_view, receipt_proof
from api.routes.v1.receipts import _load
from api.routes.v1.schemas import QueryRequest, validate_groups
from anchoring.solana import b58decode
from core.auth import Context, Principal, context
from core.database import get_db, tenant_session
from core.models import PaidListing, PaymentRecord, ReceiptAnchor
from core.security import rate_limit
from orchestrator.answer_engine import answer
from payments import x402
from receipts.service import issue_receipt

router = APIRouter()
public_router = APIRouter()


# --------------------------------------------------------------------------- anchors

@router.get("/receipts/{receipt_id}/anchor")
async def get_receipt_anchor(receipt_id: str, ctx: Context = Depends(context("query"))):
    """Merkle proof linking this receipt to an anchored root (and its Solana transaction, if published)."""
    receipt, _ = await _load(ctx, receipt_id)
    proof = await receipt_proof(ctx.db, receipt)
    if proof is None:
        return {"receipt_id": receipt.id, "anchored": False,
                "note": "Not anchored yet; receipts are batched by the scheduler."}
    return {"anchored": True, **proof}


@public_router.get("/anchors")
async def list_anchors(limit: int = 20, db=Depends(get_db)):
    """Public log of anchored Merkle roots. Contains hashes only."""
    rows = (await db.execute(select(ReceiptAnchor).order_by(ReceiptAnchor.created_at.desc())
                             .limit(max(1, min(limit, 100))))).scalars()
    return {"anchors": [anchor_view(a) for a in rows]}


@public_router.get("/anchors/{anchor_id}")
async def get_anchor(anchor_id: uuid.UUID, db=Depends(get_db)):
    anchor = await db.get(ReceiptAnchor, anchor_id)
    if anchor is None:
        raise HTTPException(status_code=404, detail="Anchor not found.")
    return anchor_view(anchor)


# --------------------------------------------------------------------------- listings (publisher side)

class ListingCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    price_usdc: str = Field(description='Price per answer, e.g. "0.05".')
    pay_to: str = Field(description="Solana address that receives payment.")
    network: str = Field(default="solana-devnet", pattern="^(solana|solana-devnet)$")
    acl_groups: List[str] = Field(default_factory=list, max_length=20,
                                  description="Groups a paying agent may see. Empty = public documents only.")

    @field_validator("pay_to")
    @classmethod
    def _address(cls, v: str) -> str:
        try:
            if len(b58decode(v)) != 32:
                raise ValueError
        except ValueError:
            raise ValueError("pay_to must be a base58 Solana address")
        return v

    @field_validator("acl_groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v) or []


def _listing_view(listing: PaidListing, public: bool = False) -> dict:
    out = {"slug": listing.slug, "title": listing.title, "description": listing.description,
           "price_usdc": x402.atomic_to_usdc(listing.price_atomic), "network": listing.network,
           "asset": listing.asset, "endpoint": f"/v1/paid/{listing.slug}/ask"}
    if not public:
        out.update({"id": str(listing.id), "pay_to": listing.pay_to, "acl_groups": listing.acl_groups,
                    "is_active": listing.is_active})
    return out


@router.post("/listings", status_code=201)
async def create_listing(body: ListingCreate, ctx: Context = Depends(context("billing"))):
    try:
        price = x402.usdc_to_atomic(body.price_usdc)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    listing = PaidListing(tenant_id=ctx.tenant_id, slug=body.slug, title=body.title, description=body.description,
                          price_atomic=price, asset=x402.USDC[body.network], network=body.network,
                          pay_to=body.pay_to, acl_groups=body.acl_groups)
    ctx.db.add(listing)
    try:
        await ctx.db.commit()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Listing slug already taken.")
    return _listing_view(listing)


@router.get("/listings")
async def my_listings(ctx: Context = Depends(context("billing"))):
    rows = (await ctx.db.execute(select(PaidListing).where(PaidListing.tenant_id == ctx.tenant_id))).scalars()
    return {"listings": [_listing_view(r) for r in rows]}


@router.delete("/listings/{slug}")
async def deactivate_listing(slug: str, ctx: Context = Depends(context("billing"))):
    listing = (await ctx.db.execute(select(PaidListing).where(
        PaidListing.tenant_id == ctx.tenant_id, PaidListing.slug == slug))).scalar_one_or_none()
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found.")
    listing.is_active = False
    await ctx.db.commit()
    return _listing_view(listing)


@router.get("/payments")
async def payment_ledger(ctx: Context = Depends(context("billing"))):
    rows = (await ctx.db.execute(select(PaymentRecord).where(PaymentRecord.tenant_id == ctx.tenant_id)
                                 .order_by(PaymentRecord.created_at.desc()).limit(200))).scalars()
    return {"payments": [{"id": str(p.id), "listing_id": str(p.listing_id), "payer": p.payer,
                          "amount_usdc": x402.atomic_to_usdc(p.amount_atomic), "network": p.network,
                          "tx_signature": p.tx_signature, "receipt_id": p.receipt_id,
                          "created_at": p.created_at.isoformat()} for p in rows]}


# --------------------------------------------------------------------------- buyer side (public)

@public_router.get("/paid")
async def paid_catalogue(db=Depends(get_db)):
    rows = (await db.execute(select(PaidListing).where(PaidListing.is_active.is_(True))
                             .order_by(PaidListing.created_at))).scalars()
    return {"x402Version": x402.X402_VERSION, "listings": [_listing_view(r, public=True) for r in rows]}


@public_router.post("/paid/{slug}/ask", dependencies=[Depends(rate_limit("query", "RATE_LIMIT_QUERY_PER_MINUTE"))])
async def paid_ask(slug: str, body: QueryRequest, request: Request, db=Depends(get_db)):
    listing = (await db.execute(select(PaidListing).where(PaidListing.slug == slug,
                                                          PaidListing.is_active.is_(True)))).scalar_one_or_none()
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found.")
    reqs = x402.requirements(listing, str(request.url))
    header = request.headers.get("x-payment")
    if not header:
        return JSONResponse(status_code=402, content=x402.payment_required_body(reqs, "X-PAYMENT header is required"))
    try:
        payment = x402.decode_payment_header(header)
        payer = await x402.verify(payment, reqs)
    except x402.PaymentError as e:
        return JSONResponse(status_code=e.status, content=x402.payment_required_body(reqs, str(e)))

    principal = Principal(tenant_id=listing.tenant_id, kind="paid", scopes=frozenset({"query"}),
                          subject=f"x402:{payer}", token_groups=tuple(listing.acl_groups or []))
    groups = principal.resolve_groups(body.acl_groups)
    async with tenant_session(listing.tenant_id) as tdb:
        result = await answer(tdb, body.query, acl_groups=groups, top_k=body.top_k, tenant_id=listing.tenant_id)
        if result["abstained"]:
            # Pay only for answers: the verified payment is never settled, so nothing is charged.
            receipt = await issue_receipt(tdb, principal, body.query, result, groups)
            result.pop("context", None)
            return {**result, "receipt": receipt, "payment": {"charged": False, "payer": payer,
                                                              "reason": "no verified answer"}}
        try:
            settlement = await x402.settle(payment, reqs)
        except x402.PaymentError as e:
            # No settlement, no answer.
            return JSONResponse(status_code=e.status, content=x402.payment_required_body(reqs, str(e)))
        receipt = await issue_receipt(tdb, principal, body.query, result, groups)
        tdb.add(PaymentRecord(tenant_id=listing.tenant_id, listing_id=listing.id, payer=payer,
                              amount_atomic=listing.price_atomic, network=listing.network,
                              tx_signature=settlement.get("transaction"), receipt_id=receipt["id"]))
        await tdb.commit()
    result.pop("context", None)
    result["receipt"] = receipt
    result["payment"] = {"charged": True, "payer": payer, "amount_usdc": x402.atomic_to_usdc(listing.price_atomic),
                         "network": listing.network, "transaction": settlement.get("transaction")}
    return JSONResponse(content=result, headers={"X-PAYMENT-RESPONSE": x402.payment_response_header(settlement)})
