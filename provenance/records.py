"""
Structured records: rows from a system of record (a CRM, a policy register,
a product catalogue, a fee schedule) ingested as evidence without first
being turned into documents by the customer.

Each record becomes one document `<source key>:<record id>`. Its fields are
kept as structured metadata, so a citation can say which fields of which
record supported a claim, not merely which document.
"""

import html
import json
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import DocumentSource, Source
from core.text import normalise, tokenize
from ingestion.pipeline import delete_document, ingest_document
from storage.s3_client import compute_fingerprint

MAX_RECORDS_PER_CALL = 500


def _label(name: str) -> str:
    return re.sub(r"[_\-]+", " ", name).strip().capitalize()


def _value_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(_value_text(v) for v in value)
    return str(value)


def record_html(title: str, fields: Dict[str, Any]) -> str:
    """One paragraph per field, so each field is quotable as a sentence of its own."""
    parts = [f"<h1>{html.escape(title)}</h1>"]
    for name, value in fields.items():
        text = _value_text(value).strip()
        if text:
            # The record title rides along on every field, so each sentence stands alone as evidence.
            parts.append(f"<p>{html.escape(_label(name))} ({html.escape(title)}): {html.escape(text)}.</p>")
    return "\n".join(parts)


def matched_fields(fields: Optional[Dict[str, Any]], texts: Iterable[str]) -> List[str]:
    """
    The record fields a cited claim relies on. A field matches when its value
    appears in the claim (numbers and short values exactly, longer values by
    term overlap of at least 60 percent).
    """
    if not fields:
        return []
    claim = normalise(" ".join(texts))
    claim_terms = set(tokenize(claim))
    out = []
    for name, value in fields.items():
        text = normalise(_value_text(value))
        if not text:
            continue
        terms = set(tokenize(text))
        if len(terms) <= 2 or re.fullmatch(r"[\d.,%$€£\s-]+", text):
            if re.search(r"(?<![\w.])" + re.escape(text) + r"(?![\w])", claim):
                out.append(name)
        elif terms and len(terms & claim_terms) / len(terms) >= 0.6:
            out.append(name)
    return out


async def ingest_records(db: AsyncSession, tenant_id: uuid.UUID, source: Source, records: List[dict], *,
                         mode: str = "upsert", upstream_version: Optional[str] = None) -> dict:
    """Upsert records as documents attributed to `source`; mode 'replace' withdraws records not in the batch."""
    if len(records) > MAX_RECORDS_PER_CALL:
        raise ValueError(f"at most {MAX_RECORDS_PER_CALL} records per call")
    results, seen = [], set()
    for rec in records:
        record_id = str(rec["id"])
        external_id = f"{source.key}:{record_id}"
        seen.add(external_id)
        fields = dict(rec.get("fields") or {})
        title = rec.get("title") or f"{source.name} {record_id}"
        canonical = json.dumps({"id": record_id, "title": title, "fields": fields}, sort_keys=True,
                               separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
        url = rec.get("url") or source.url
        result = await ingest_document(
            db=db, tenant_id=tenant_id, source_type="records", external_id=external_id, title=title,
            html_content=record_html(title, fields), raw_bytes=canonical, url=url, category_path=None,
            acl_groups=rec.get("acl_groups") if rec.get("acl_groups") is not None else list(source.acl_groups or []),
            fingerprint=compute_fingerprint(canonical),
            metadata={"record": {"source_key": source.key, "record_id": record_id, "fields": fields}},
            raw_filename="record.json", registry_source_id=source.id,
            provenance={"method": "structured_records", "upstream_url": url,
                        "upstream_version": rec.get("version") or upstream_version, "record_id": record_id,
                        "transforms": ["record-to-fields"]},
            effective_from=rec.get("effective_from"), effective_to=rec.get("effective_to"),
            supersedes=rec.get("supersedes") or [],
            locator_base={"type": "record", "source": source.key, "record_id": record_id},
        )
        results.append({"id": record_id, "action": result["action"], "revision": result.get("revision"),
                        "source_id": result["source_id"], "drift": result.get("drift", [])})

    withdrawn = []
    if mode == "replace":
        stale = (await db.execute(select(DocumentSource.id, DocumentSource.external_id).where(
            DocumentSource.tenant_id == tenant_id, DocumentSource.registry_source_id == source.id,
            DocumentSource.is_active.is_(True)))).all()
        for row in stale:
            if row.external_id not in seen:
                outcome = await delete_document(db, tenant_id, row.id)
                withdrawn.append({"external_id": row.external_id, "drift": (outcome or {}).get("drift", [])})
    return {
        "source": source.key, "mode": mode, "received": len(records),
        "ingested": sum(1 for r in results if r["action"] == "ingested"),
        "unchanged": sum(1 for r in results if r["action"] == "skipped"),
        "withdrawn": len(withdrawn), "records": results, "withdrawn_records": withdrawn,
    }
