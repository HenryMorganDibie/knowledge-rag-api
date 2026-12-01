"""
Issuing and checking answer receipts.

A receipt binds: the question (SHA-256), the answer (SHA-256), the
verification outcome, the caller (kind, pseudonymous subject, ACL groups)
and every cited passage (document, revision, chunk, content hash). The
payload is signed with Ed25519 and stored with a snapshot of each cited
passage, so an auditor can later see exactly what the source said when the
answer was given, even after the document has changed.
"""

import base64
import secrets
import uuid
from datetime import timezone
from typing import Dict, List, Optional

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import Principal
from core.models import AnswerReceipt, DocumentChunk, DocumentSource, ReceiptCitation, Tenant, utcnow
from core.text import normalise, sha256_hex
from provenance.reconcile import receipt_digest
from receipts.signing import PAYLOAD_VERSION, leaf_hash, sign


def new_receipt_id() -> str:
    return "rcpt_" + base64.b32encode(secrets.token_bytes(16)).decode().lower().rstrip("=")


def _iso(dt) -> str:
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_payload(*, receipt_id: str, tenant_id: uuid.UUID, issued_at, query: str, answer_text: str,
                  verification: dict, model: Optional[str], principal: Principal, groups: List[str],
                  citations: List[dict], reconciliation: Optional[dict] = None,
                  as_of: Optional[str] = None) -> dict:
    return {
        "v": PAYLOAD_VERSION,
        "receipt_id": receipt_id,
        "tenant_id": str(tenant_id),
        "issued_at": _iso(issued_at),
        "query_sha256": sha256_hex(normalise(query)),
        "answer_sha256": sha256_hex(normalise(answer_text)),
        "verification": {
            "status": verification["status"], "mode": verification["mode"], "verifier": verification["verifier"],
            "claims_total": verification["claims_total"], "claims_supported": verification["claims_supported"],
        },
        "model": model,
        "principal": {"kind": principal.kind, "subject_ref": principal.subject_ref, "acl_groups": sorted(groups)},
        "citations": [{
            "index": c["index"], "source_id": c["source_id"], "external_id": c.get("external_id"),
            "revision_id": c["revision_id"], "revision_number": c.get("revision_number"),
            "chunk_id": c["chunk_id"], "content_hash": c["content_hash"],
            **_citation_provenance(c),
        } for c in citations],
        "as_of": as_of,
        "reconciliation": receipt_digest(reconciliation) if reconciliation else None,
    }


def _citation_provenance(c: dict) -> dict:
    src = c.get("source") or {}
    loc = {k: v for k, v in (c.get("locator") or {}).items() if k in ("type", "page", "section", "url", "record_id",
                                                                       "fields", "source", "chunk_index")}
    return {"source": {"key": src.get("key"), "kind": src.get("kind"), "authority": src.get("authority"),
                       "method": src.get("method"), "retrieved_at": src.get("retrieved_at"),
                       "upstream_version": src.get("upstream_version"),
                       "effective_from": src.get("effective_from"), "effective_to": src.get("effective_to")},
            "locator": loc or None}


async def issue_receipt(db: AsyncSession, principal: Principal, query: str, result: dict, groups: List[str]) -> dict:
    tenant = await db.get(Tenant, principal.tenant_id)
    retain = bool(tenant and tenant.retain_content)
    now = utcnow()
    issued_at = now.replace(microsecond=(now.microsecond // 1000) * 1000)
    receipt_id = new_receipt_id()
    verification = result["verification"]
    citations = result["citations"]
    payload = build_payload(
        receipt_id=receipt_id, tenant_id=principal.tenant_id, issued_at=issued_at, query=query,
        answer_text=result["answer"] if not result["abstained"] else "", verification=verification,
        model=result.get("model"), principal=principal, groups=groups, citations=citations,
        reconciliation=result.get("reconciliation"), as_of=result.get("as_of"),
    )
    signature, key_id = sign(payload)
    claims = [{k: v for k, v in c.items() if retain or k not in ("text", "raw")} for c in verification["claims"]]
    db.add(AnswerReceipt(
        id=receipt_id, tenant_id=principal.tenant_id, issued_at=issued_at,
        verification_status=verification["status"], validity="current",
        query_sha256=payload["query_sha256"], answer_sha256=payload["answer_sha256"],
        query_text=query if retain else None, answer_text=result["answer"] if retain else None,
        model=result.get("model"), verifier=verification["verifier"], principal_kind=principal.kind,
        subject_ref=principal.subject_ref, acl_groups=sorted(groups), claims=claims, payload=payload,
        signature=signature, key_id=key_id, leaf_hash=leaf_hash(payload),
    ))
    await db.flush()   # parent row first: citations reference it
    context = {c["chunk_id"]: c for c in result.get("context", [])}
    for c in citations:
        db.add(ReceiptCitation(
            tenant_id=principal.tenant_id, receipt_id=receipt_id, citation_index=c["index"],
            source_id=uuid.UUID(c["source_id"]), external_id=c.get("external_id"),
            revision_id=uuid.UUID(c["revision_id"]), revision_number=c.get("revision_number"),
            chunk_id=c["chunk_id"], content_hash=c["content_hash"], document_title=c.get("document_title"),
            section_path=c.get("section_path"), page=c.get("page"),
            content=context.get(c["chunk_id"], {}).get("content") or c.get("excerpt") or "",
            source_key=(c.get("source") or {}).get("key"), locator=c.get("locator"),
            provenance={"source": c.get("source"), "record": c.get("record")},
        ))
    await db.commit()
    return {"id": receipt_id, "issued_at": payload["issued_at"], "key_id": key_id, "signature": signature,
            "payload": payload}


async def stale_citations(db: AsyncSession, tenant_id: uuid.UUID, citations: List[dict]) -> List[dict]:
    """
    Which cited passages are no longer in the current published revision of
    their (still active) document. A revised document whose cited passage is
    unchanged does not make the answer stale.
    """
    if not citations:
        return []
    pairs = {(uuid.UUID(c["source_id"]), c["content_hash"]) for c in citations}
    live = set((await db.execute(
        select(DocumentChunk.source_id, DocumentChunk.content_hash)
        .join(DocumentSource, DocumentSource.id == DocumentChunk.source_id)
        .where(DocumentChunk.tenant_id == tenant_id, DocumentSource.is_active.is_(True),
               tuple_(DocumentChunk.source_id, DocumentChunk.content_hash).in_(list(pairs)))
    )).all())
    return [c for c in citations if (uuid.UUID(c["source_id"]), c["content_hash"]) not in live]


def receipt_view(r: AnswerReceipt, citations: List[ReceiptCitation], *, include_snapshots: bool = True) -> Dict:
    return {
        "id": r.id,
        "issued_at": r.payload.get("issued_at"),
        "verification_status": r.verification_status,
        "validity": r.validity,
        "stale_at": _iso(r.stale_at) if r.stale_at else None,
        "stale_reason": r.stale_reason,
        "model": r.model,
        "verifier": r.verifier,
        "query": r.query_text,
        "answer": r.answer_text,
        "claims": r.claims,
        "anchor_id": str(r.anchor_id) if r.anchor_id else None,
        "receipt": {"payload": r.payload, "signature": r.signature, "key_id": r.key_id},
        "citations": [{
            "index": c.citation_index, "document_title": c.document_title, "external_id": c.external_id,
            "source_id": str(c.source_id), "revision_number": c.revision_number, "section_path": c.section_path,
            "page": c.page, "content_hash": c.content_hash, "stale": c.stale_at is not None,
            "source_key": c.source_key, "locator": c.locator,
            **({"content_at_answer_time": c.content} if include_snapshots else {}),
        } for c in sorted(citations, key=lambda x: x.citation_index)],
    }
