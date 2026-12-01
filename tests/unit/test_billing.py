"""Stripe signature verification, form encoding, plan mapping and usage periods."""

import hashlib
import hmac
from datetime import datetime
from types import SimpleNamespace

from billing import stripe
from billing.plans import PLANS, calendar_period, usage_period


def sig(payload: bytes, secret: str, ts: int) -> str:
    return f"t={ts},v1=" + hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()


def test_signature_accepts_valid_and_rejects_tampered_old_or_wrong_secret():
    body, now = b'{"id":"evt_1"}', 1_800_000_000
    assert stripe.verify_signature(body, sig(body, "whsec", now), "whsec", now=now)
    assert stripe.verify_signature(body, "t=1,v1=00," + sig(body, "whsec", now).split(",")[1].replace("t=", ""),
                                   "whsec", now=now) is False
    assert not stripe.verify_signature(body + b" ", sig(body, "whsec", now), "whsec", now=now)
    assert not stripe.verify_signature(body, sig(body, "other", now), "whsec", now=now)
    assert not stripe.verify_signature(body, sig(body, "whsec", now - 3600), "whsec", now=now)
    assert not stripe.verify_signature(body, sig(body, "whsec", now), "", now=now)
    multi = sig(body, "old", now) + ",v1=" + sig(body, "whsec", now).split("v1=")[1]
    assert stripe.verify_signature(body, multi, "whsec", now=now)


def test_flatten_matches_stripe_encoding():
    pairs = dict(stripe.flatten({"mode": "subscription", "line_items": [{"price": "p1", "quantity": 1}, {"price": "p2"}],
                                 "metadata": {"tenant_id": "t"}, "skip": None, "flag": True}))
    assert pairs == {"mode": "subscription", "line_items[0][price]": "p1", "line_items[0][quantity]": "1",
                     "line_items[1][price]": "p2", "metadata[tenant_id]": "t", "flag": "true"}


def test_plan_for_prices(monkeypatch):
    from core.config import settings
    monkeypatch.setattr(settings, "STRIPE_PRICE_TEAM", "price_t")
    monkeypatch.setattr(settings, "STRIPE_PRICE_BUSINESS_OVERAGE", "price_bm")
    assert stripe.plan_for_prices(["price_t"]) == "team"
    assert stripe.plan_for_prices(["x", "price_bm"]) == "business"
    assert stripe.plan_for_prices(["x"]) is None


def test_periods():
    assert calendar_period(datetime(2026, 12, 15, 9)) == (datetime(2026, 12, 1), datetime(2027, 1, 1))
    t = SimpleNamespace(current_period_start=datetime(2026, 11, 20), current_period_end=datetime(2026, 12, 20))
    assert usage_period(t, datetime(2026, 12, 1)) == (datetime(2026, 11, 20), datetime(2026, 12, 20))
    assert usage_period(t, datetime(2026, 12, 25)) == (datetime(2026, 12, 1), datetime(2027, 1, 1))


def test_catalogue_prices():
    assert (PLANS["team"].monthly_price_usd, PLANS["team"].included_answers, PLANS["team"].overage_usd) == (299, 10_000, 0.02)
    assert (PLANS["business"].monthly_price_usd, PLANS["business"].overage_usd) == (1_500, 0.01)
    assert PLANS["developer"].overage_usd is None
