"""Usage metering, plan limits and Stripe subscription state."""

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from billing import stripe
from billing.plans import LEGACY_PLANS, PAID_SELF_SERVE, plan_for, usage_period
from core.config import settings
from core.database import tenant_session
from core.logger import get_logger
from core.models import ConnectorConfig, Membership, Tenant, UsageEvent, utcnow

logger = get_logger(__name__)


async def answers_used(db: AsyncSession, tenant: Tenant, now: Optional[datetime] = None) -> int:
    start, end = usage_period(tenant, now or utcnow())
    return (await db.execute(select(func.coalesce(func.sum(UsageEvent.quantity), 0)).where(
        UsageEvent.tenant_id == tenant.id, UsageEvent.created_at >= start, UsageEvent.created_at < end))).scalar_one()


async def check_answer_quota(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Hard-capped plans stop at their allowance with 402; paid plans continue and bill overage."""
    if not settings.BILLING_ENFORCE_LIMITS:
        return
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        return
    plan = plan_for(tenant.plan)
    if plan.included_answers is None or plan.overage_usd is not None:
        return
    used = await answers_used(db, tenant)
    if used >= plan.included_answers:
        _, end = usage_period(tenant, utcnow())
        raise HTTPException(status_code=402, detail=(
            f"The {plan.name} plan includes {plan.included_answers:,} verified answers per month and this workspace "
            f"has used them. Upgrade under Billing to continue; the allowance resets on {end.date().isoformat()}. "
            "Abstentions are never counted."))


async def record_answer(db: AsyncSession, tenant_id: uuid.UUID, receipt_id: str) -> None:
    db.add(UsageEvent(tenant_id=tenant_id, receipt_id=receipt_id, kind="verified_answer", quantity=1))
    await db.commit()


async def enforce_limit(db: AsyncSession, tenant_id: uuid.UUID, resource: str) -> None:
    """Refuse to create a connector, member or feature the plan does not include."""
    if not settings.BILLING_ENFORCE_LIMITS:
        return
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        return
    plan = plan_for(tenant.plan)
    if resource in plan.features:
        if not plan.features[resource]:
            raise HTTPException(402, f"{resource.replace('_', ' ').capitalize()} are not included in the {plan.name} "
                                     "plan. Upgrade under Billing.")
        return
    limit = {"connectors": plan.connectors, "members": plan.members}[resource]
    if limit is None:
        return
    if resource == "connectors":
        used = (await db.execute(select(func.count()).select_from(ConnectorConfig).where(
            ConnectorConfig.tenant_id == tenant_id, ConnectorConfig.is_active.is_(True)))).scalar_one()
    else:
        used = (await db.execute(select(func.count()).select_from(Membership).where(
            Membership.tenant_id == tenant_id))).scalar_one()
    if used >= limit:
        raise HTTPException(402, f"The {plan.name} plan allows {limit} {resource}. Upgrade under Billing for more.")


async def report_usage(tenant_id: uuid.UUID, limit: int = 500) -> dict:
    """Send unreported usage of a subscribed tenant to Stripe as meter events (idempotent by receipt ID)."""
    sent = failed = 0
    async with tenant_session(tenant_id) as db:
        tenant = await db.get(Tenant, tenant_id)
        if not (stripe.configured() and tenant and tenant.stripe_customer_id and
                tenant.plan in PAID_SELF_SERVE):
            return {"sent": 0, "failed": 0}
        rows = (await db.execute(select(UsageEvent).where(
            UsageEvent.tenant_id == tenant_id, UsageEvent.reported_at.is_(None)).order_by(UsageEvent.created_at)
            .limit(limit))).scalars().all()
        for ev in rows:
            try:
                await stripe.meter_event(tenant.stripe_customer_id, ev.receipt_id, ev.quantity,
                                         int(ev.created_at.replace(tzinfo=timezone.utc).timestamp()))
                ev.reported_at, ev.report_error = utcnow(), None
                sent += 1
            except stripe.StripeError as e:
                ev.report_error = str(e)[:500]
                failed += 1
                if e.status >= 500 or e.status == 429:
                    break
        await db.commit()
    return {"sent": sent, "failed": failed}


async def report_all_pending() -> dict:
    """Scheduler sweep: retry usage that could not be reported inline."""
    if not stripe.configured():
        return {"skipped": "stripe not configured"}
    async with tenant_session(None, bypass_rls=True) as db:
        tenant_ids = (await db.execute(select(UsageEvent.tenant_id).where(UsageEvent.reported_at.is_(None))
                                       .distinct().limit(200))).scalars().all()
    totals = {"sent": 0, "failed": 0}
    for tid in tenant_ids:
        r = await report_usage(tid)
        totals["sent"] += r["sent"]
        totals["failed"] += r["failed"]
    return totals


def _ts(v) -> Optional[datetime]:
    return datetime.fromtimestamp(int(v), timezone.utc).replace(tzinfo=None) if v else None


async def apply_subscription(db: AsyncSession, sub: dict, deleted: bool = False) -> Optional[Tenant]:
    """Mirror a Stripe subscription onto its tenant: plan, status and current period."""
    tenant_id = (sub.get("metadata") or {}).get("tenant_id")
    tenant = None
    if tenant_id:
        try:
            tenant = await db.get(Tenant, uuid.UUID(tenant_id))
        except ValueError:
            tenant = None
    if tenant is None and sub.get("customer"):
        tenant = (await db.execute(select(Tenant).where(Tenant.stripe_customer_id == sub["customer"]))).scalars().first()
    if tenant is None:
        logger.warning(f"Stripe subscription {sub.get('id')} matches no tenant")
        return None
    items = (sub.get("items") or {}).get("data") or []
    status = "canceled" if deleted else sub.get("status")
    tenant.stripe_customer_id = sub.get("customer") or tenant.stripe_customer_id
    tenant.stripe_subscription_id = sub.get("id")
    tenant.subscription_status = status
    # Newer API versions carry the period on each item rather than the subscription.
    start = sub.get("current_period_start") or (items[0].get("current_period_start") if items else None)
    end = sub.get("current_period_end") or (items[0].get("current_period_end") if items else None)
    tenant.current_period_start, tenant.current_period_end = _ts(start), _ts(end)
    if status in ("active", "trialing", "past_due"):
        plan = stripe.plan_for_prices([(i.get("price") or {}).get("id") for i in items]) or \
            (sub.get("metadata") or {}).get("plan")
        if plan in PAID_SELF_SERVE:
            tenant.plan = plan
    elif status in ("canceled", "unpaid", "incomplete_expired") and tenant.plan in PAID_SELF_SERVE + tuple(LEGACY_PLANS):
        tenant.plan = "developer"
    return tenant
