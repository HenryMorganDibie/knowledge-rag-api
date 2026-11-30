"""
Connector sync runner.

A sync streams documents from the connector into the pipeline (unchanged
ones are skipped by fingerprint), then, if it completed and the connector is
configured to, withdraws documents that no longer exist at the source. Each
withdrawal goes through drift detection, so answers that cited a deleted
policy become stale. Errors are recorded on the job and the connector, never
returned raw.
"""

import uuid
from typing import Optional

import httpx
from sqlalchemy import select

from core import secretbox
from core.database import tenant_session
from core.logger import get_logger
from core.models import ConnectorConfig, DocumentSource, IngestionJob, utcnow
from ingestion.connectors.base import ConnectorError
from ingestion.connectors.registry import get_connector_class
from ingestion.pipeline import delete_document, ingest_document

logger = get_logger(__name__)

# Tests inject an httpx.MockTransport for connector HTTP.
_transport: Optional[httpx.AsyncBaseTransport] = None


def build_connector(cfg: ConnectorConfig):
    cls = get_connector_class(cfg.type)
    return cls(dict(cfg.config or {}), secretbox.decrypt(cfg.secrets_encrypted), transport=_transport)


async def run_connector_sync(job_id: uuid.UUID, tenant_id: uuid.UUID, connector_id: uuid.UUID) -> None:
    scanned = changed = skipped = chunks = withdrawn = 0
    status, error = "completed", None
    async with tenant_session(tenant_id) as db:
        cfg = await db.get(ConnectorConfig, connector_id)
        job = await db.get(IngestionJob, job_id)
        job.status = "running"
        await db.commit()
        connector = None
        seen = set()
        try:
            connector = build_connector(cfg)
            async for doc in connector.documents():
                scanned += 1
                seen.add(doc.external_id)
                result = await ingest_document(
                    db=db, tenant_id=tenant_id, source_type=cfg.type, external_id=doc.external_id, title=doc.title,
                    html_content=doc.html, raw_bytes=doc.raw_bytes, url=doc.url, category_path=doc.category_path,
                    acl_groups=doc.acl_groups if doc.acl_groups is not None else list(cfg.acl_groups or []),
                    fingerprint=doc.fingerprint, job_id=job_id, metadata=doc.metadata, connector_id=cfg.id,
                    raw_filename=doc.raw_filename,
                )
                if result["action"] == "skipped":
                    skipped += 1
                else:
                    changed += 1
                    chunks += result["chunks"]
            if cfg.withdraw_missing:
                missing = (await db.execute(select(DocumentSource.id).where(
                    DocumentSource.tenant_id == tenant_id, DocumentSource.connector_id == cfg.id,
                    DocumentSource.is_active.is_(True), DocumentSource.external_id.not_in(seen or {""})))).scalars().all()
                for source_id in missing:
                    await delete_document(db, tenant_id, source_id)
                    withdrawn += 1
        except ConnectorError as e:
            await db.rollback()
            status, error = "failed", str(e)[:500]
        except Exception as e:  # noqa: BLE001 - recorded, details stay in server logs
            await db.rollback()
            status, error = "failed", f"{type(e).__name__} after {scanned} documents; see server logs."
            logger.exception(f"Connector sync failed job_id={job_id}")
        finally:
            if connector is not None:
                await connector.aclose()
        job = await db.get(IngestionJob, job_id)
        cfg = await db.get(ConnectorConfig, connector_id)
        job.status, job.error_detail = status, error
        job.documents_scanned, job.documents_changed, job.documents_skipped = scanned, changed, skipped
        job.chunks_created, job.completed_at = chunks, utcnow()
        cfg.last_sync_at, cfg.last_job_id, cfg.last_status, cfg.last_error = utcnow(), job_id, status, error
        await db.commit()
    logger.info(f"Connector sync {status}: scanned={scanned} changed={changed} withdrawn={withdrawn}")
    if changed or withdrawn:
        from drift.webhooks import dispatch_pending
        await dispatch_pending(tenant_id)


async def start_connector_job(db, tenant_id: uuid.UUID, cfg: ConnectorConfig) -> IngestionJob:
    job = IngestionJob(tenant_id=tenant_id, source_type=cfg.type, connector_id=cfg.id, status="pending")
    db.add(job)
    await db.commit()
    return job
