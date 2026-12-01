"""Webhook endpoints for drift and document events."""

import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from core import secretbox
from billing.service import enforce_limit
from core.auth import Context, context
from core.config import settings
from core.models import WebhookDelivery, WebhookEndpoint, utcnow
from core.netguard import UnsafeURL, assert_public_url
from drift import webhooks

router = APIRouter()


class WebhookCreate(BaseModel):
    url: str = Field(max_length=2048)
    events: List[str] = Field(default_factory=lambda: ["drift.detected"])
    description: str = Field(default="", max_length=500)

    @field_validator("events")
    @classmethod
    def _events(cls, v: List[str]) -> List[str]:
        unknown = set(v) - set(webhooks.EVENT_TYPES) - {"*"}
        if unknown or not v:
            raise ValueError(f"events must be from {', '.join(webhooks.EVENT_TYPES)} or '*'")
        return sorted(set(v))


def _view(ep: WebhookEndpoint) -> dict:
    return {"id": str(ep.id), "url": ep.url, "events": ep.events, "description": ep.description,
            "is_active": ep.is_active, "created_at": ep.created_at.isoformat() if ep.created_at else None,
            "last_success_at": ep.last_success_at.isoformat() if ep.last_success_at else None,
            "last_failure_at": ep.last_failure_at.isoformat() if ep.last_failure_at else None,
            "consecutive_failures": ep.consecutive_failures or 0}


async def _get(ctx: Context, webhook_id: uuid.UUID) -> WebhookEndpoint:
    ep = (await ctx.db.execute(select(WebhookEndpoint).where(
        WebhookEndpoint.tenant_id == ctx.tenant_id, WebhookEndpoint.id == webhook_id))).scalar_one_or_none()
    if ep is None:
        raise HTTPException(status_code=404, detail="Webhook not found.")
    return ep


@router.post("/webhooks", status_code=201)
async def create_webhook(body: WebhookCreate, ctx: Context = Depends(context("webhooks"))):
    await enforce_limit(ctx.db, ctx.tenant_id, "webhooks")
    try:
        if not webhooks._skip_dns_check:
            await assert_public_url(body.url, allow_http=settings.WEBHOOK_ALLOW_HTTP)
    except UnsafeURL as e:
        raise HTTPException(status_code=422, detail=f"Webhook URL rejected: {e}")
    secret = webhooks.new_secret()
    ep = WebhookEndpoint(tenant_id=ctx.tenant_id, url=body.url, events=body.events, description=body.description,
                         secret_encrypted=secretbox.encrypt(secret))
    ctx.db.add(ep)
    await ctx.db.commit()
    return {**_view(ep), "secret": secret,
            "note": "Verify the Probative-Signature header with this secret. It is shown only once."}


@router.get("/webhooks")
async def list_webhooks(ctx: Context = Depends(context("webhooks"))):
    rows = (await ctx.db.execute(select(WebhookEndpoint).where(WebhookEndpoint.tenant_id == ctx.tenant_id)
                                 .order_by(WebhookEndpoint.created_at))).scalars()
    return {"webhooks": [_view(e) for e in rows]}


@router.delete("/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: uuid.UUID, ctx: Context = Depends(context("webhooks"))):
    ep = await _get(ctx, webhook_id)
    await ctx.db.delete(ep)
    await ctx.db.commit()
    return {"deleted": str(webhook_id)}


@router.post("/webhooks/{webhook_id}/test")
async def test_webhook(webhook_id: uuid.UUID, ctx: Context = Depends(context("webhooks"))):
    """Send a signed 'ping' event now and report the receiver's response."""
    ep = await _get(ctx, webhook_id)
    delivery_id = str(uuid.uuid4())
    payload = {"type": "ping", "id": delivery_id, "created_at": utcnow().isoformat() + "Z", "data": {}}
    ok, status, error = await webhooks.send(ep, "ping", delivery_id, payload)
    return {"delivered": ok, "response_status": status, "error": error or None}


@router.get("/webhooks/{webhook_id}/deliveries")
async def list_deliveries(webhook_id: uuid.UUID, ctx: Context = Depends(context("webhooks"))):
    await _get(ctx, webhook_id)
    rows = (await ctx.db.execute(select(WebhookDelivery).where(WebhookDelivery.endpoint_id == webhook_id)
                                 .order_by(WebhookDelivery.created_at.desc()).limit(100))).scalars()
    return {"deliveries": [{"id": str(d.id), "event_type": d.event_type, "event_id": d.event_id,
                            "status": d.status, "attempts": d.attempts, "response_status": d.response_status,
                            "last_error": d.last_error, "created_at": d.created_at.isoformat()} for d in rows]}
