"""
Webhook delivery from the outbox.

Each request is signed:  Probative-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>
Receivers should recompute the HMAC over the raw body and reject timestamps
older than five minutes. Failed deliveries retry with exponential backoff
(1, 2, 4 ... minutes) up to WEBHOOK_MAX_ATTEMPTS; redirects are never followed.
"""

import hashlib
import hmac
import json
import secrets
import time
from datetime import timedelta
from typing import Optional

import httpx
from sqlalchemy import select

from core import secretbox
from core.config import settings
from core.database import tenant_session
from core.logger import get_logger
from core.models import WebhookDelivery, WebhookEndpoint, utcnow
from core.netguard import UnsafeURL, assert_public_url

logger = get_logger(__name__)
EVENT_TYPES = ("drift.detected", "document.revised", "document.withdrawn", "ping")

# Tests inject an httpx.MockTransport here.
_transport: Optional[httpx.AsyncBaseTransport] = None
_skip_dns_check = False


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def signature_header(secret: str, body: bytes, timestamp: Optional[int] = None) -> str:
    t = int(timestamp if timestamp is not None else time.time())
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def verify_signature_header(secret: str, body: bytes, header: str, tolerance: int = 300) -> bool:
    """Reference implementation for receivers (also used in tests)."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs(time.time() - t) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts.get("v1", ""))


async def send(endpoint: WebhookEndpoint, event_type: str, delivery_id: str, payload: dict) -> tuple[bool, Optional[int], str]:
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    try:
        if not _skip_dns_check:
            await assert_public_url(endpoint.url, allow_http=settings.WEBHOOK_ALLOW_HTTP)
    except UnsafeURL as e:
        return False, None, f"refused: {e}"
    headers = {
        "content-type": "application/json", "user-agent": "Probative-Webhooks/1",
        "probative-event": event_type, "probative-delivery": delivery_id,
        "probative-signature": signature_header(secretbox.decrypt(endpoint.secret_encrypted), body),
    }
    try:
        async with httpx.AsyncClient(timeout=settings.WEBHOOK_TIMEOUT_SECONDS, follow_redirects=False,
                                     transport=_transport) as client:
            resp = await client.post(endpoint.url, content=body, headers=headers)
    except httpx.HTTPError as e:
        return False, None, f"{type(e).__name__}"
    ok = 200 <= resp.status_code < 300
    return ok, resp.status_code, "" if ok else f"HTTP {resp.status_code}"


async def dispatch_pending(tenant_id=None, limit: int = 100) -> dict:
    """Send due deliveries. tenant_id=None sweeps every tenant (scheduler)."""
    sent = failed = 0
    async with tenant_session(tenant_id, bypass_rls=tenant_id is None) as db:
        now = utcnow()
        stmt = (select(WebhookDelivery, WebhookEndpoint)
                .join(WebhookEndpoint, WebhookEndpoint.id == WebhookDelivery.endpoint_id)
                .where(WebhookDelivery.status == "pending", WebhookDelivery.next_attempt_at <= now)
                .order_by(WebhookDelivery.created_at).limit(limit))
        if tenant_id is not None:
            stmt = stmt.where(WebhookDelivery.tenant_id == tenant_id)
        rows = (await db.execute(stmt)).all()
        for delivery, endpoint in rows:
            ok, status, error = await send(endpoint, delivery.event_type, str(delivery.id), delivery.payload)
            delivery.attempts += 1
            delivery.response_status = status
            if ok:
                delivery.status, delivery.delivered_at, delivery.last_error = "delivered", utcnow(), None
                endpoint.last_success_at, endpoint.consecutive_failures = utcnow(), 0
                sent += 1
            else:
                delivery.last_error = error[:500]
                endpoint.last_failure_at = utcnow()
                endpoint.consecutive_failures = (endpoint.consecutive_failures or 0) + 1
                if delivery.attempts >= settings.WEBHOOK_MAX_ATTEMPTS or error.startswith("refused"):
                    delivery.status = "failed"
                else:
                    delivery.next_attempt_at = utcnow() + timedelta(minutes=2 ** (delivery.attempts - 1))
                failed += 1
        await db.commit()
    if sent or failed:
        logger.info(f"Webhook dispatch: {sent} delivered, {failed} failed")
    return {"delivered": sent, "failed": failed}
