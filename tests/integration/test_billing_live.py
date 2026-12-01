"""Plans, metering, limits and Stripe billing (Stripe mocked)."""

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

import httpx
import pytest

from billing import stripe
from core.config import settings
from tests.integration.conftest import fetch, requires_db, run
from tests.integration.helpers import ADMIN, create_tenant, put_doc

pytestmark = requires_db

DOC = "# Retention\n\nCustomer files are kept for six years after the account closes.\n"


@pytest.fixture
def billing(live, monkeypatch):
    calls = []

    def handler(request: httpx.Request):
        form = dict(parse_qsl(request.content.decode())) if request.content else {}
        calls.append((request.method, request.url.path, form, request.headers.get("idempotency-key")))
        if request.url.path == "/v1/checkout/sessions":
            return httpx.Response(200, json={"id": "cs_1", "url": "https://checkout.stripe.com/c/cs_1"})
        if request.url.path == "/v1/billing_portal/sessions":
            return httpx.Response(200, json={"url": "https://billing.stripe.com/p/1"})
        if request.url.path == "/v1/billing/meter_events":
            return httpx.Response(200, json={"identifier": form.get("identifier")})
        return httpx.Response(404, json={"error": {"message": "unexpected"}})

    monkeypatch.setattr(stripe, "_transport", httpx.MockTransport(handler))
    for k, v in {"STRIPE_SECRET_KEY": "sk_test_x", "STRIPE_WEBHOOK_SECRET": "whsec_test",
                 "STRIPE_PRICE_TEAM": "price_team", "STRIPE_PRICE_TEAM_OVERAGE": "price_team_meter",
                 "STRIPE_PRICE_BUSINESS": "price_biz", "STRIPE_PRICE_BUSINESS_OVERAGE": "price_biz_meter",
                 "BILLING_ENFORCE_LIMITS": True}.items():
        monkeypatch.setattr(settings, k, v)
    return calls


def signed(client, event: dict, secret="whsec_test"):
    body = json.dumps(event).encode()
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return client.post("/v1/billing/webhook", content=body, headers={"Stripe-Signature": f"t={ts},v1={sig}",
                                                                      "Content-Type": "application/json"})


def test_public_catalogue(live):
    plans = {p["key"]: p for p in live.get("/v1/plans").json()["plans"]}
    assert plans["developer"]["monthly_price_usd"] == 0 and plans["developer"]["included_answers"] == 1000
    assert plans["team"]["monthly_price_usd"] == 299 and plans["team"]["overage_usd"] == 0.02
    assert plans["business"]["monthly_price_usd"] == 1500 and plans["business"]["included_answers"] == 100_000
    assert plans["enterprise"]["self_serve"] is False


def test_only_verified_answers_are_metered_and_developer_is_hard_capped(live, billing, monkeypatch):
    tid, key = create_tenant(live, "wren")
    put_doc(live, key, "ret", "Retention", DOC)
    assert live.post("/v1/ask", headers=key, json={"query": "How long are customer files kept?"}).json()["abstained"] is False
    assert live.post("/v1/ask", headers=key, json={"query": "What is the cafeteria menu on Fridays?"}).json()["abstained"]
    usage = live.get("/v1/billing", headers=key).json()["usage"]
    assert usage["verified_answers"] == 1 and usage["included"] == 1000 and usage["hard_cap"] is True

    from billing import plans
    monkeypatch.setitem(plans.PLANS, "developer", plans.PLANS["developer"].__class__(
        **{**plans.PLANS["developer"].public(), "included_answers": 1}))
    blocked = live.post("/v1/ask", headers=key, json={"query": "How long are customer files kept?"})
    assert blocked.status_code == 402 and "Upgrade" in blocked.json()["detail"]
    # Developer workspaces have no Stripe customer, so nothing was reported.
    assert not [c for c in billing if c[1] == "/v1/billing/meter_events"]


def test_plan_limits_on_connectors_webhooks_and_members(live, billing):
    tid, key = create_tenant(live, "finch")
    r = live.post("/v1/webhooks", headers=key, json={"url": "https://hooks.example.com/p"})
    assert r.status_code == 402 and "Developer" in r.json()["detail"]

    rss = {"type": "rss", "name": "Feed", "config": {"feed_urls": ["https://news.example.com/feed.xml"]}, "secrets": {}}
    first = live.post("/v1/connectors", headers=key, json=rss)
    assert first.status_code == 201, first.text
    second = live.post("/v1/connectors", headers=key, json={**rss, "name": "Feed 2"})
    assert second.status_code == 402 and "allows 1 connectors" in second.json()["detail"]

    live.patch(f"/v1/admin/tenants/{tid}", headers=ADMIN, json={"plan": "team"})
    assert live.get("/v1/billing", headers=key).json()["plan"]["key"] == "team"
    assert live.post("/v1/connectors", headers=key, json={**rss, "name": "Feed 2"}).status_code == 201
    assert live.post("/v1/webhooks", headers=key, json={"url": "https://hooks.example.com/p"}).status_code in (201, 422)
    limits = live.get("/v1/billing", headers=key).json()["limits"]
    assert limits["connectors"] == {"used": 2, "limit": 5}


def test_checkout_webhooks_and_usage_reporting(live, billing):
    tid, key = create_tenant(live, "lark")
    put_doc(live, key, "ret", "Retention", DOC)

    co = live.post("/v1/billing/checkout", headers=key, json={"plan": "team"})
    assert co.status_code == 200 and co.json()["url"].startswith("https://checkout.stripe.com/")
    form = next(c for c in billing if c[1] == "/v1/checkout/sessions")[2]
    assert form["line_items[0][price]"] == "price_team" and form["line_items[0][quantity]"] == "1"
    assert form["line_items[1][price]"] == "price_team_meter" and "line_items[1][quantity]" not in form
    assert form["client_reference_id"] == tid and form["subscription_data[metadata][tenant_id]"] == tid

    assert live.post("/v1/billing/portal", headers=key).status_code == 409   # no customer yet
    assert signed(live, {"id": "evt_bad", "type": "checkout.session.completed", "data": {"object": {}}},
                  secret="wrong").status_code == 400

    done = signed(live, {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": {
        "client_reference_id": tid, "customer": "cus_1", "subscription": "sub_1", "payment_status": "paid",
        "metadata": {"tenant_id": tid, "plan": "team"}}}})
    assert done.json()["tenant"] == tid
    now = int(time.time())
    signed(live, {"id": "evt_2", "type": "customer.subscription.updated", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "active", "metadata": {"tenant_id": tid},
        "items": {"data": [{"price": {"id": "price_team"}, "current_period_start": now - 86400,
                            "current_period_end": now + 29 * 86400},
                           {"price": {"id": "price_team_meter"}}]}}}})
    overview = live.get("/v1/billing", headers=key).json()
    assert overview["plan"]["key"] == "team" and overview["subscription"]["status"] == "active"
    assert overview["usage"]["hard_cap"] is False

    ans = live.post("/v1/ask", headers=key, json={"query": "How long are customer files kept?"}).json()
    meter = [c for c in billing if c[1] == "/v1/billing/meter_events"]
    assert len(meter) == 1 and meter[0][2]["identifier"] == ans["receipt"]["id"]
    assert meter[0][2]["payload[stripe_customer_id]"] == "cus_1" and meter[0][2]["payload[value]"] == "1"
    reported = run(fetch("SELECT reported_at FROM usage_events", as_app=False))
    assert reported[0][0] is not None

    assert live.post("/v1/billing/portal", headers=key).json()["url"].startswith("https://billing.stripe.com/")
    assert live.post("/v1/billing/checkout", headers=key, json={"plan": "business"}).status_code == 409

    signed(live, {"id": "evt_3", "type": "customer.subscription.deleted", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "canceled", "metadata": {"tenant_id": tid}, "items": {"data": []}}}})
    assert live.get("/v1/billing", headers=key).json()["plan"]["key"] == "developer"


def test_billing_needs_the_billing_scope(live, billing):
    _, key = create_tenant(live, "robin")
    limited = live.post("/v1/keys", headers=key, json={"name": "bot", "scopes": ["query"]}).json()["api_key"]
    assert live.get("/v1/billing", headers={"X-API-Key": limited}).status_code == 403
