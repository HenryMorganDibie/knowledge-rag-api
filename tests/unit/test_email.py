"""Email provider selection and the SendByte request contract (HTTP mocked)."""

import json

import httpx
import pytest

from core import email
from core.config import settings


def _keys(monkeypatch, sendbyte="", resend="", choice="auto"):
    monkeypatch.setattr(settings, "SENDBYTE_API_KEY", sendbyte)
    monkeypatch.setattr(settings, "RESEND_API_KEY", resend)
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", choice)


def test_provider_selection(monkeypatch):
    _keys(monkeypatch)
    assert email.provider() == "log"
    _keys(monkeypatch, sendbyte="sk_test_x", resend="re_x")
    assert email.provider() == "sendbyte"
    _keys(monkeypatch, resend="re_x")
    assert email.provider() == "resend"
    _keys(monkeypatch, sendbyte="sk_test_x", resend="re_x", choice="resend")
    assert email.provider() == "resend"


@pytest.mark.asyncio
async def test_sendbyte_request_and_retry(monkeypatch):
    _keys(monkeypatch, sendbyte="sk_test_abc")
    monkeypatch.setattr(settings, "EMAIL_FROM", "Probative <auth@example.com>")
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"id": "em_123"})

    monkeypatch.setattr(email, "_transport", httpx.MockTransport(handler))
    sent = await email.send_email("ada@example.com", "Your link", "<p>x</p>", "x")
    assert sent.provider == "sendbyte" and sent.id == "em_123"
    req = calls[-1]
    assert str(req.url) == "https://api.sendbyte.africa/v1/emails"
    assert req.headers["authorization"] == "Bearer sk_test_abc"
    body = json.loads(req.content)
    assert body["from"] == "Probative <auth@example.com>" and body["to"] == "ada@example.com"
    assert body["subject"] == "Your link" and body["html"] == "<p>x</p>" and body["text"] == "x"
    first = json.loads(calls[0].content)
    assert first["idempotency_key"] == body["idempotency_key"]   # same key across the retry


@pytest.mark.asyncio
async def test_sendbyte_error_raises(monkeypatch):
    _keys(monkeypatch, sendbyte="sk_live_abc")
    monkeypatch.setattr(email, "_transport", httpx.MockTransport(
        lambda r: httpx.Response(422, json={"error": {"code": "domain_not_verified", "message": "verify it"}})))
    with pytest.raises(RuntimeError):
        await email.send_email("ada@example.com", "s", "h", "t")


@pytest.mark.asyncio
async def test_production_without_provider(monkeypatch):
    _keys(monkeypatch)
    monkeypatch.setattr(settings, "APP_ENV", "production")
    with pytest.raises(email.EmailNotConfigured):
        await email.send_email("a@b.co", "s", "h", "t")
