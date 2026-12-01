"""
Reconciliation: deciding what counts as evidence when retrieved passages disagree.

Precedence, applied in order until one rule separates the two passages:

  1. supersedes      a document that explicitly supersedes the other wins
  2. authority       the source with the higher authority (0 to 100) wins
  3. effective_date  the later effective_from wins
  4. recency         the passage retrieved from upstream at least a day later wins

Documents explicitly superseded by another document that is in effect are
excluded even when no contradiction is detected, because the publisher has
said they no longer apply.

Modes:
  auto    losing passages are removed before an answer is composed (default)
  report  nothing is removed; conflicts and their resolutions are reported
  off     no reconciliation

The outcome is deterministic and explainable, and a digest of it is signed
into the receipt, so an auditor can see which evidence was set aside and why.
"""

import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from analysis.contradictions import find_contradictions

MODES = ("auto", "report", "off")
RECENCY_MIN_GAP = timedelta(days=1)


async def superseding_documents(db: AsyncSession, tenant_id: uuid.UUID, external_ids: List[str],
                                as_of: datetime) -> Dict[str, dict]:
    """Map each superseded external_id to the in-effect document that supersedes it."""
    if not external_ids:
        return {}
    rows = (await db.execute(text("""
        SELECT external_id, title, supersedes FROM document_sources
        WHERE tenant_id = :tenant_id AND is_active AND supersedes IS NOT NULL
          AND supersedes::jsonb ?| :ids
          AND (effective_from IS NULL OR effective_from <= :as_of)
          AND (effective_to IS NULL OR effective_to > :as_of)
    """), {"tenant_id": str(tenant_id), "ids": list(set(external_ids)), "as_of": as_of})).mappings().all()
    out: Dict[str, dict] = {}
    for r in rows:
        for old in r["supersedes"] or []:
            if old in external_ids and old != r["external_id"]:
                out.setdefault(old, {"external_id": r["external_id"], "document_title": r["title"]})
    return out


def _src(chunk: dict) -> dict:
    return chunk.get("source") or {}


def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.rstrip("Z"))
    except ValueError:
        return None


def resolve(a: dict, b: dict) -> Tuple[Optional[str], Optional[str], str]:
    """Returns (winner 'a' | 'b' | None, rule, reason) for two conflicting passages."""
    sa, sb = _src(a), _src(b)
    if b.get("external_id") and b["external_id"] in (sa.get("supersedes") or []):
        return "a", "supersedes", f"'{a.get('document_title')}' explicitly supersedes '{b.get('document_title')}'."
    if a.get("external_id") and a["external_id"] in (sb.get("supersedes") or []):
        return "b", "supersedes", f"'{b.get('document_title')}' explicitly supersedes '{a.get('document_title')}'."
    auth_a, auth_b = sa.get("authority", 50), sb.get("authority", 50)
    if auth_a != auth_b:
        w = "a" if auth_a > auth_b else "b"
        hi, lo = (sa, sb) if w == "a" else (sb, sa)
        return w, "authority", (f"Source '{hi.get('key') or 'unattributed'}' (authority {hi.get('authority', 50)}) "
                                f"outranks '{lo.get('key') or 'unattributed'}' (authority {lo.get('authority', 50)}).")
    ea, eb = _parse_ts(sa.get("effective_from")), _parse_ts(sb.get("effective_from"))
    if ea and eb and ea != eb:
        w = "a" if ea > eb else "b"
        return w, "effective_date", f"The {'first' if w == 'a' else 'second'} passage took effect later " \
                                    f"({max(ea, eb).date().isoformat()} vs {min(ea, eb).date().isoformat()})."
    ra, rb = _parse_ts(sa.get("retrieved_at")), _parse_ts(sb.get("retrieved_at"))
    if ra and rb and abs(ra - rb) >= RECENCY_MIN_GAP:
        w = "a" if ra > rb else "b"
        return w, "recency", f"The {'first' if w == 'a' else 'second'} passage was retrieved from its source " \
                             f"more recently ({max(ra, rb).date().isoformat()} vs {min(ra, rb).date().isoformat()})."
    return None, None, "Equal precedence: both passages are kept and the disagreement is reported."


def _side(chunk: dict, sentence: str) -> dict:
    s = _src(chunk)
    return {"chunk_id": chunk["chunk_id"], "content_hash": chunk.get("content_hash"),
            "external_id": chunk.get("external_id"), "document_title": chunk.get("document_title"),
            "source_key": s.get("key"), "authority": s.get("authority", 50), "sentence": sentence}


def reconcile(chunks: List[dict], mode: str = "auto", superseded: Optional[Dict[str, dict]] = None
              ) -> Tuple[List[dict], dict]:
    """Returns (passages to use as evidence, reconciliation report)."""
    mode = (mode or "auto").lower()
    if mode not in MODES:
        raise ValueError(f"reconcile mode must be one of {MODES}")
    report = {"mode": mode, "conflicts": [], "excluded": [], "unresolved": 0}
    if mode == "off" or not chunks:
        return chunks, report

    excluded: Dict[str, dict] = {}
    for c in chunks:
        by = (superseded or {}).get(c.get("external_id") or "")
        if by:
            excluded[c["chunk_id"]] = {
                "chunk_id": c["chunk_id"], "content_hash": c.get("content_hash"), "source_id": c.get("source_id"),
                "external_id": c.get("external_id"), "document_title": c.get("document_title"),
                "rule": "supersedes", "reason": f"Superseded by '{by['document_title']}' ({by['external_id']})."}

    remaining = [c for c in chunks if c["chunk_id"] not in excluded]
    by_id = {c["chunk_id"]: c for c in remaining}
    for f in find_contradictions(remaining):
        a, b = by_id[f["a"]["chunk_id"]], by_id[f["b"]["chunk_id"]]
        winner, rule, reason = resolve(a, b)
        report["conflicts"].append({
            "kind": f["kind"], "unit": f["unit"], "values": list(f["values"]), "explanation": f["explanation"],
            "a": _side(a, f["a"]["sentence"]), "b": _side(b, f["b"]["sentence"]),
            "resolution": {"winner": winner, "rule": rule, "reason": reason},
        })
        if winner is None:
            report["unresolved"] += 1
            continue
        loser = b if winner == "a" else a
        won = a if winner == "a" else b
        excluded.setdefault(loser["chunk_id"], {
            "chunk_id": loser["chunk_id"], "content_hash": loser.get("content_hash"),
            "source_id": loser.get("source_id"), "external_id": loser.get("external_id"),
            "document_title": loser.get("document_title"), "rule": rule,
            "reason": reason, "in_favour_of": won.get("content_hash")})

    report["excluded"] = list(excluded.values())
    if mode == "report":
        return chunks, report
    return [c for c in chunks if c["chunk_id"] not in excluded], report


def receipt_digest(report: dict) -> dict:
    """The part of a reconciliation report that is signed into a receipt: hashes and rules, no text."""
    return {
        "mode": report["mode"],
        "excluded": sorted(({"content_hash": e["content_hash"], "source_id": e["source_id"], "rule": e["rule"]}
                            for e in report.get("excluded", [])), key=lambda e: (e["content_hash"] or "")),
        "conflicts": [{"kind": c["kind"], "a": c["a"]["content_hash"], "b": c["b"]["content_hash"],
                       "winner": c["resolution"]["winner"], "rule": c["resolution"]["rule"]}
                      for c in report.get("conflicts", [])],
        "unresolved": report.get("unresolved", 0),
    }
