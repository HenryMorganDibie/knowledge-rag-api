"""
Minimal Stripe client over its REST API (form-encoded), so billing adds no
SDK dependency: Checkout for subscriptions, the customer portal, billing
meter events for usage, and webhook signature verification.
"""

import hashlib
import hmac
import time
from urllib.parse import urlencode
from typing import Any, Dict, List, Optional, Tuple

import httpx

from core.config import settings

API = "https://api.stripe.com"
SIGNATURE_TOLERANCE_SECONDS = 300

# Tests inject an httpx.MockTransport.
_transport: Optional[httpx.AsyncBaseTransport] = None


class StripeError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def configured() -> bool:
    return bool(settings.STRIPE_SECRET_KEY)


def flatten(data: Dict[str, Any], prefix: str = "") -> List[Tuple[str, str]]:
    """Encode nested dicts and lists the way Stripe expects: a[b][0][c]=v."""
    out: List[Tuple[str, str]] = []
    for k, v in data.items():
        key = f"{prefix}[{k}]" if prefix else str(k)
        if v is None:
            continue
        if isinstance(v, dict):
            out.extend(flatten(v, key))
        elif isinstance(v, (list, tuple)):
            for i, item in enumerate(v):
                if isinstance(item, dict):
                    out.extend(flatten(item, f"{key}[{i}]"))
                else:
                    out.append((f"{key}[{i}]", str(item)))
        elif isinstance(v, bool):
            out.append((key, "true" if v else "false"))
        else:
            out.append((key, str(v)))
    return out


async def request(method: str, path: str, data: Optional[Dict[str, Any]] = None,
                  idempotency_key: Optional[str] = None) -> dict:
    if not configured():
        raise StripeError(503, "Stripe is not configured (STRIPE_SECRET_KEY).")
    headers = {"Authorization": f"Bearer {settings.STRIPE_SECRET_KEY}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    pairs = flatten(data or {})
    content = None
    if method != "GET":
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        content = urlencode(pairs)
    async with httpx.AsyncClient(base_url=API, timeout=20.0, transport=_transport) as client:
        resp = await client.request(method, path, content=content, params=pairs if method == "GET" else None,
                                    headers=headers)
    body = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        raise StripeError(resp.status_code, (body.get("error") or {}).get("message") or f"HTTP {resp.status_code}")
    return body


def price_ids(plan: str) -> Tuple[str, str]:
    base = {"team": settings.STRIPE_PRICE_TEAM, "business": settings.STRIPE_PRICE_BUSINESS}.get(plan, "")
    metered = {"team": settings.STRIPE_PRICE_TEAM_OVERAGE,
               "business": settings.STRIPE_PRICE_BUSINESS_OVERAGE}.get(plan, "")
    return base, metered


def plan_for_prices(prices: List[str]) -> Optional[str]:
    for plan in ("business", "team"):
        base, metered = price_ids(plan)
        if (base and base in prices) or (metered and metered in prices):
            return plan
    return None


async def create_checkout_session(*, tenant_id: str, plan: str, customer_id: Optional[str], email: Optional[str],
                                  success_url: str, cancel_url: str) -> dict:
    base, metered = price_ids(plan)
    if not base:
        raise StripeError(503, f"No Stripe price is configured for the {plan} plan.")
    items: List[dict] = [{"price": base, "quantity": 1}]
    if metered:
        items.append({"price": metered})       # metered prices take no quantity
    data = {
        "mode": "subscription", "line_items": items, "success_url": success_url, "cancel_url": cancel_url,
        "client_reference_id": tenant_id, "allow_promotion_codes": True,
        "metadata": {"tenant_id": tenant_id, "plan": plan},
        "subscription_data": {"metadata": {"tenant_id": tenant_id, "plan": plan}},
    }
    if customer_id:
        data["customer"] = customer_id
    elif email:
        data["customer_email"] = email
    return await request("POST", "/v1/checkout/sessions", data)


async def create_portal_session(customer_id: str, return_url: str) -> dict:
    return await request("POST", "/v1/billing_portal/sessions", {"customer": customer_id, "return_url": return_url})


async def meter_event(customer_id: str, identifier: str, value: int, timestamp: int) -> dict:
    """Report usage. `identifier` makes the event idempotent on Stripe's side (we use the receipt ID)."""
    return await request("POST", "/v1/billing/meter_events", {
        "event_name": settings.STRIPE_METER_EVENT_NAME, "identifier": identifier, "timestamp": timestamp,
        "payload": {"stripe_customer_id": customer_id, "value": value}})


def verify_signature(payload: bytes, header: str, secret: str, now: Optional[int] = None) -> bool:
    """Stripe-Signature: t=<unix>,v1=<hex hmac of '<t>.<payload>'>[,v1=...]."""
    if not secret or not header:
        return False
    parts: Dict[str, List[str]] = {}
    for item in header.split(","):
        k, _, v = item.strip().partition("=")
        parts.setdefault(k, []).append(v)
    try:
        ts = int(parts.get("t", ["0"])[0])
    except ValueError:
        return False
    if abs((now or int(time.time())) - ts) > SIGNATURE_TOLERANCE_SECONDS:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))
