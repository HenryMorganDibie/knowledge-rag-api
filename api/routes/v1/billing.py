"""
Billing (v1): plans, usage this period, Stripe Checkout and customer portal,
and the Stripe webhook that keeps each workspace's plan in sync.
"""

import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from billing import stripe
from billing.plans import PAID_SELF_SERVE, PLANS, plan_for, usage_period
from billing.service import answers_used, apply_subscription
from core.auth import Context, context
from core.config import settings
from core.database import tenant_session
from core.logger import get_logger
from core.models import ConnectorConfig, Membership, Tenant, User, utcnow

logger = get_logger(__name__)
router = APIRouter()
public_router = APIRouter()


class CheckoutIn(BaseModel):
    plan: Literal["team", "business"]


def _iso(dt):
    return dt.replace(microsecond=0).isoformat() + "Z" if dt else None


@public_router.get("/plans")
async def plans():
    """The public plan catalogue (prices in USD). Only verified answers are billed; abstentions are free."""
    return {"currency": "usd", "billed_unit": "verified answer", "plans": [p.public() for p in PLANS.values()]}


@router.get("/billing")
async def billing_overview(ctx: Context = Depends(context("billing"))):
    tenant = await ctx.db.get(Tenant, ctx.tenant_id)
    plan = plan_for(tenant.plan)
    now = utcnow()
    start, end = usage_period(tenant, now)
    used = await answers_used(ctx.db, tenant, now)
    included = plan.included_answers
    overage = max(0, used - included) if included is not None else 0
    connectors = (await ctx.db.execute(select(func.count()).select_from(ConnectorConfig).where(
        ConnectorConfig.tenant_id == ctx.tenant_id, ConnectorConfig.is_active.is_(True)))).scalar_one()
    members = (await ctx.db.execute(select(func.count()).select_from(Membership).where(
        Membership.tenant_id == ctx.tenant_id))).scalar_one()
    return {
        "plan": plan.public(),
        "subscription": {"status": tenant.subscription_status, "has_customer": bool(tenant.stripe_customer_id),
                         "current_period_end": _iso(tenant.current_period_end)},
        "period": {"start": _iso(start), "end": _iso(end)},
        "usage": {"verified_answers": used, "included": included,
                  "remaining": None if included is None else max(0, included - used),
                  "overage_answers": overage if plan.overage_usd is not None else 0,
                  "estimated_overage_usd": round(overage * (plan.overage_usd or 0), 2),
                  "hard_cap": plan.overage_usd is None and included is not None},
        "limits": {"connectors": {"used": connectors, "limit": plan.connectors},
                   "members": {"used": members, "limit": plan.members}},
        "checkout_available": stripe.configured(),
        "plans": [p.public() for p in PLANS.values()],
    }


@router.post("/billing/checkout")
async def checkout(body: CheckoutIn, ctx: Context = Depends(context("billing"))):
    """Start a Stripe Checkout session for a self-serve plan; returns the URL to redirect to."""
    if not stripe.configured():
        raise HTTPException(503, "Online checkout is not configured on this deployment yet. Contact sales.")
    tenant = await ctx.db.get(Tenant, ctx.tenant_id)
    if tenant.plan == body.plan and tenant.subscription_status in ("active", "trialing"):
        raise HTTPException(409, f"This workspace is already on the {PLANS[body.plan].name} plan.")
    if tenant.stripe_subscription_id and tenant.subscription_status in ("active", "trialing", "past_due"):
        raise HTTPException(409, "This workspace already has a subscription; change plans in the billing portal.")
    email = None
    if ctx.principal.user_id:
        user = await ctx.db.get(User, ctx.principal.user_id)
        email = user.email if user else None
    app = settings.APP_URL.rstrip("/")
    try:
        session = await stripe.create_checkout_session(
            tenant_id=str(tenant.id), plan=body.plan, customer_id=tenant.stripe_customer_id, email=email,
            success_url=f"{app}/#billing?checkout=success", cancel_url=f"{app}/#billing?checkout=cancelled")
    except stripe.StripeError as e:
        raise HTTPException(502 if e.status != 503 else 503, f"Stripe: {e}")
    return {"url": session["url"], "id": session["id"]}


@router.post("/billing/portal")
async def portal(ctx: Context = Depends(context("billing"))):
    """Open the Stripe customer portal (invoices, payment method, plan changes, cancellation)."""
    tenant = await ctx.db.get(Tenant, ctx.tenant_id)
    if not tenant.stripe_customer_id:
        raise HTTPException(409, "This workspace has no billing account yet. Choose a plan first.")
    try:
        session = await stripe.create_portal_session(tenant.stripe_customer_id, f"{settings.APP_URL.rstrip('/')}/#billing")
    except stripe.StripeError as e:
        raise HTTPException(502 if e.status != 503 else 503, f"Stripe: {e}")
    return {"url": session["url"]}


@public_router.post("/billing/webhook", include_in_schema=False)
async def stripe_webhook(request: Request):
    """Stripe events, authenticated by the Stripe-Signature header."""
    payload = await request.body()
    if not stripe.verify_signature(payload, request.headers.get("stripe-signature", ""), settings.STRIPE_WEBHOOK_SECRET):
        raise HTTPException(400, "Invalid Stripe signature.")
    event = json.loads(payload)
    kind, obj = event.get("type"), (event.get("data") or {}).get("object") or {}
    async with tenant_session(None, bypass_rls=True) as db:
        tenant = None
        if kind == "checkout.session.completed":
            tid = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("tenant_id")
            try:
                tenant = await db.get(Tenant, uuid.UUID(tid)) if tid else None
            except ValueError:
                tenant = None
            if tenant is not None:
                tenant.stripe_customer_id = obj.get("customer") or tenant.stripe_customer_id
                tenant.stripe_subscription_id = obj.get("subscription") or tenant.stripe_subscription_id
                plan = (obj.get("metadata") or {}).get("plan")
                if plan in PAID_SELF_SERVE and obj.get("payment_status") in ("paid", "no_payment_required"):
                    tenant.plan, tenant.subscription_status = plan, "active"
        elif kind in ("customer.subscription.created", "customer.subscription.updated"):
            tenant = await apply_subscription(db, obj)
        elif kind == "customer.subscription.deleted":
            tenant = await apply_subscription(db, obj, deleted=True)
        elif kind == "invoice.payment_failed" and obj.get("customer"):
            tenant = (await db.execute(select(Tenant).where(Tenant.stripe_customer_id == obj["customer"]))).scalars().first()
            if tenant is not None:
                tenant.subscription_status = "past_due"
        await db.commit()
    logger.info(f"Stripe {kind} {event.get('id')} -> tenant {tenant.id if tenant else None}")
    return {"received": True, "tenant": str(tenant.id) if tenant else None}
