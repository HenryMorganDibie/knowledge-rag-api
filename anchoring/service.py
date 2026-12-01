"""
Anchoring service.

anchor_pending() takes every receipt not yet anchored (across tenants),
orders them deterministically, builds a Merkle tree over their leaf hashes,
records the root, and, if a Solana keypair is configured, writes
"probative:v1:<root>:<count>" to Solana in a memo transaction.

To verify a receipt independently: recompute its leaf hash from the signed
payload, fold the Merkle proof up to the root, and check that root appears
in the memo of the published transaction.
"""

from typing import List, Optional

import httpx
from sqlalchemy import select, update

from anchoring import solana
from core.config import settings
from core.database import tenant_session
from core.logger import get_logger
from core.models import AnswerReceipt, ReceiptAnchor, utcnow
from receipts import merkle

logger = get_logger(__name__)
_transport: Optional[httpx.AsyncBaseTransport] = None   # tests inject a mock RPC


def memo_for(root: str, count: int) -> str:
    return f"probative:v1:{root}:{count}"


async def anchor_pending() -> dict:
    from datetime import timedelta

    async with tenant_session(None, bypass_rls=True) as db:
        cutoff = utcnow() - timedelta(seconds=settings.ANCHOR_MIN_AGE_SECONDS)
        rows = (await db.execute(
            select(AnswerReceipt.id, AnswerReceipt.leaf_hash, AnswerReceipt.issued_at)
            .where(AnswerReceipt.anchor_id.is_(None), AnswerReceipt.issued_at <= cutoff)
            .order_by(AnswerReceipt.issued_at, AnswerReceipt.id).limit(settings.ANCHOR_BATCH_MAX))).all()
        if not rows:
            return {"anchored": 0}
        leaves = [r.leaf_hash for r in rows]
        root = merkle.merkle_root(leaves)
        network = settings.SOLANA_NETWORK if settings.ANCHORING_ENABLED and settings.SOLANA_ANCHOR_KEYPAIR else "none"
        anchor = ReceiptAnchor(merkle_root=root, leaf_count=len(rows), first_issued_at=rows[0].issued_at,
                               last_issued_at=rows[-1].issued_at, network=network, memo=memo_for(root, len(rows)))
        db.add(anchor)
        await db.flush()
        for index, r in enumerate(rows):
            await db.execute(update(AnswerReceipt).where(AnswerReceipt.id == r.id)
                             .values(anchor_id=anchor.id, anchor_index=index))
        await db.commit()

        if network != "none":
            try:
                key = solana.load_keypair(settings.SOLANA_ANCHOR_KEYPAIR)
                rpc = solana.SolanaRPC(settings.SOLANA_RPC_URL, transport=_transport)
                anchor.tx_signature = await solana.submit_memo(rpc, key, anchor.memo)
                anchor.status = "submitted"
            except (solana.SolanaError, ValueError) as e:
                anchor.status, anchor.error = "failed", str(e)[:500]
                logger.warning(f"Anchoring submission failed: {e}")
            await db.commit()
        return {"anchored": len(rows), "anchor_id": str(anchor.id), "merkle_root": root, "status": anchor.status,
                "network": network, "tx_signature": anchor.tx_signature}


async def refresh_status(anchor: ReceiptAnchor) -> None:
    if anchor.status != "submitted" or not anchor.tx_signature:
        return
    try:
        status = await solana.SolanaRPC(settings.SOLANA_RPC_URL, transport=_transport).status(anchor.tx_signature)
    except solana.SolanaError:
        return
    if status and status.get("confirmationStatus") in ("confirmed", "finalized") and not status.get("err"):
        anchor.status = "confirmed"


def anchor_view(anchor: ReceiptAnchor) -> dict:
    return {
        "id": str(anchor.id), "merkle_root": anchor.merkle_root, "leaf_count": anchor.leaf_count,
        "created_at": anchor.created_at.isoformat() + "Z", "network": anchor.network, "status": anchor.status,
        "memo": anchor.memo, "tx_signature": anchor.tx_signature,
        "explorer_url": solana.explorer_url(anchor.tx_signature, anchor.network) if anchor.tx_signature else None,
        "error": anchor.error,
    }


async def receipt_proof(db, receipt: AnswerReceipt) -> Optional[dict]:
    if receipt.anchor_id is None:
        return None
    anchor = await db.get(ReceiptAnchor, receipt.anchor_id)
    async with tenant_session(None, bypass_rls=True) as platform:
        leaves: List[str] = [h for (h,) in (await platform.execute(
            select(AnswerReceipt.leaf_hash).where(AnswerReceipt.anchor_id == anchor.id)
            .order_by(AnswerReceipt.anchor_index))).all()]
        await refresh_status(anchor)
        if anchor.status == "confirmed":
            await platform.execute(update(ReceiptAnchor).where(ReceiptAnchor.id == anchor.id).values(status="confirmed"))
            await platform.commit()
    proof = merkle.merkle_proof(leaves, receipt.anchor_index)
    return {"receipt_id": receipt.id, "leaf_hash": receipt.leaf_hash, "leaf_index": receipt.anchor_index,
            "proof": proof, "anchor": anchor_view(anchor),
            "verified_locally": merkle.verify_proof(receipt.leaf_hash, proof, anchor.merkle_root)}
