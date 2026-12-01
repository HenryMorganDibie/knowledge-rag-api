"""
Platform scheduler: one tick runs due connector syncs, retries webhook
deliveries and anchors receipts. Trigger it from cron
(POST /v1/admin/scheduler/tick) or set SCHEDULER_ENABLED for an in-process loop.
"""

import asyncio
from datetime import timedelta

from sqlalchemy import or_, select

from core.config import settings
from core.database import database_configured, tenant_session
from core.logger import get_logger
from core.models import ConnectorConfig, utcnow

logger = get_logger(__name__)


async def due_connectors(limit: int):
    async with tenant_session(None, bypass_rls=True) as db:
        now = utcnow()
        rows = (await db.execute(select(ConnectorConfig).where(
            ConnectorConfig.is_active.is_(True), ConnectorConfig.sync_interval_minutes.is_not(None),
            or_(ConnectorConfig.last_status.is_(None), ConnectorConfig.last_status != "running"),
        ))).scalars().all()
        due = [c for c in rows if c.last_sync_at is None
               or c.last_sync_at + timedelta(minutes=c.sync_interval_minutes) <= now]
        due.sort(key=lambda c: c.last_sync_at or now - timedelta(days=3650))
        return [(c.tenant_id, c.id) for c in due[:limit]]


async def tick() -> dict:
    from drift.webhooks import dispatch_pending
    from ingestion import sync

    report = {"syncs": [], "webhooks": None, "anchoring": None}
    for tenant_id, connector_id in await due_connectors(settings.SCHEDULER_MAX_SYNCS_PER_TICK):
        async with tenant_session(tenant_id) as db:
            cfg = await db.get(ConnectorConfig, connector_id)
            cfg.last_status = "running"
            job = await sync.start_connector_job(db, tenant_id, cfg)
        await sync.run_connector_sync(job.id, tenant_id, connector_id)
        report["syncs"].append({"connector_id": str(connector_id), "job_id": str(job.id)})
    report["webhooks"] = await dispatch_pending(None)
    from billing.service import report_all_pending
    report["usage"] = await report_all_pending()
    try:
        from anchoring.service import anchor_pending
        report["anchoring"] = await anchor_pending()
    except ImportError:
        pass
    return report


async def run_forever() -> None:
    while True:
        await asyncio.sleep(settings.SCHEDULER_INTERVAL_SECONDS)
        if not database_configured():
            continue
        try:
            await tick()
        except Exception:  # noqa: BLE001 - the loop must survive any single failure
            logger.exception("Scheduler tick failed")
