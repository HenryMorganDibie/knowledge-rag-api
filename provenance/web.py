"""
Live web sources: public pages (a regulator's guidance page, a vendor's
status or pricing page, a statute on a government site) fetched through the
outbound guard, snapshotted as a revision with an HTTP provenance envelope,
and refreshed on demand or when a question needs them and the copy is older
than the source's TTL.

A fetched page is evidence only once it has been snapshotted: every receipt
points at an immutable revision, never at whatever the URL serves later.
"""

import asyncio
import uuid
from datetime import timedelta
from typing import List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import get_logger
from core.models import DocumentSource, Source, utcnow
from ingestion.connectors.base import ConnectorError, ConnectorHTTP
from ingestion.parsers import UnsupportedDocument, detect_format, parse_document
from ingestion.pipeline import delete_document, ingest_document
from storage.s3_client import compute_fingerprint

logger = get_logger(__name__)

MAX_URLS = 25
DEFAULT_TTL_SECONDS = 24 * 3600
USER_AGENT = "ProbativeBot/1.0 (+https://probative.vercel.app; provenance snapshot)"

# Tests inject an httpx.MockTransport.
_transport: Optional[httpx.AsyncBaseTransport] = None


def ttl(source: Source) -> timedelta:
    return timedelta(seconds=int((source.config or {}).get("ttl_seconds") or DEFAULT_TTL_SECONDS))


def is_due(source: Source) -> bool:
    return source.last_refreshed_at is None or utcnow() - source.last_refreshed_at >= ttl(source)


async def refresh_web_source(db: AsyncSession, tenant_id: uuid.UUID, source: Source) -> dict:
    cfg = source.config or {}
    urls: List[str] = list(cfg.get("urls") or [])[:MAX_URLS]
    http = ConnectorHTTP(cfg.get("allowed_hosts") or None, transport=_transport, timeout=20.0,
                         follow_redirects=True, headers={"User-Agent": USER_AGENT})
    results, errors, seen = [], [], set()
    try:
        for url in urls:
            external_id = f"{source.key}:{url}"
            seen.add(external_id)
            try:
                resp = await http.get(url)
                ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                fmt = detect_format(url.rsplit("/", 1)[-1], ctype) if ctype != "text/html" else "html"
                parsed = parse_document(resp.content, fmt, filename=url.rsplit("/", 1)[-1])
            except (ConnectorError, UnsupportedDocument) as e:
                errors.append({"url": url, "error": str(e)})
                continue
            version = resp.headers.get("etag") or resp.headers.get("last-modified")
            result = await ingest_document(
                db=db, tenant_id=tenant_id, source_type="web", external_id=external_id,
                title=parsed.title or url, html_content=parsed.html, raw_bytes=resp.content, url=str(resp.url),
                category_path=None, acl_groups=list(source.acl_groups or []),
                fingerprint=compute_fingerprint(resp.content), raw_filename=f"snapshot.{fmt}",
                registry_source_id=source.id,
                provenance={"method": "web_fetch", "upstream_url": str(resp.url), "requested_url": url,
                            "upstream_version": version, "http_status": resp.status_code, "content_type": ctype,
                            "transforms": [f"parse-{fmt}"]},
                locator_base={"type": "url", "url": str(resp.url)},
            )
            results.append({"url": url, "action": result["action"], "revision": result.get("revision"),
                            "source_id": result["source_id"]})
    finally:
        await http.aclose()

    withdrawn = []
    stale = (await db.execute(select(DocumentSource.id, DocumentSource.external_id).where(
        DocumentSource.tenant_id == tenant_id, DocumentSource.registry_source_id == source.id,
        DocumentSource.is_active.is_(True)))).all()
    for row in stale:
        if row.external_id not in seen:
            await delete_document(db, tenant_id, row.id)
            withdrawn.append(row.external_id)

    source.last_refreshed_at = utcnow()
    source.last_refresh_error = "; ".join(f"{e['url']}: {e['error']}" for e in errors)[:2000] or None
    await db.commit()
    return {"source": source.key, "fetched": len(results), "errors": errors, "pages": results,
            "withdrawn": withdrawn}


async def refresh_due(db: AsyncSession, tenant_id: uuid.UUID, keys: Optional[List[str]] = None,
                      budget_seconds: float = 8.0) -> List[dict]:
    """
    Refresh live web sources whose snapshot is older than their TTL, within a
    time budget. A source that cannot be refreshed in time is answered from its
    last snapshot, and the response says so.
    """
    q = select(Source).where(Source.tenant_id == tenant_id, Source.kind == "web", Source.is_active.is_(True))
    if keys:
        q = q.where(Source.key.in_(keys))
    due = [s for s in (await db.execute(q)).scalars().all() if (s.config or {}).get("live") and is_due(s)]
    notes = []
    for s in due:
        try:
            outcome = await asyncio.wait_for(refresh_web_source(db, tenant_id, s), timeout=budget_seconds)
            notes.append({"source": s.key, "refreshed": True, "fetched": outcome["fetched"],
                          "errors": len(outcome["errors"])})
        except asyncio.TimeoutError:
            await db.rollback()
            notes.append({"source": s.key, "refreshed": False, "reason": "refresh exceeded the time budget; "
                                                                          "answered from the last snapshot"})
        except Exception as e:   # never fail a question because a page is down
            await db.rollback()
            logger.warning(f"live refresh of {s.key} failed: {e}")
            notes.append({"source": s.key, "refreshed": False, "reason": type(e).__name__})
    return notes
