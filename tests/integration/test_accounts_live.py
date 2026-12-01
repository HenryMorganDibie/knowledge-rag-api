"""Self-serve sign-up, email sign-in, sessions, workspace switching and team members."""

import json

import httpx
import pytest

from core import email as email_mod
from core.config import settings
from tests.integration.conftest import requires_db
from tests.integration.helpers import create_tenant

pytestmark = requires_db


def token_from(link: str) -> str:
    return link.split("token=", 1)[1]


def bearer(body) -> dict:
    return {"Authorization": f"Bearer {body['session']['token']}"}


def signup(client, email="ada@example.com", workspace="Acme Compliance"):
    r = client.post("/v1/signup", json={"email": email, "name": "Ada", "workspace": workspace})
    assert r.status_code == 200, r.text
    v = client.post("/v1/auth/verify", json={"token": token_from(r.json()["dev_link"])})
    assert v.status_code == 200, v.text
    return v.json()


def test_signup_creates_workspace_owner_and_first_key(live):
    body = signup(live)
    assert body["created_workspace"] and body["workspace"]["role"] == "owner"
    assert body["workspace"]["plan"] == "developer" and body["workspace"]["name"] == "Acme Compliance"
    assert body["api_key"]["api_key"].startswith("prb_")
    assert "billing" in body["scopes"] and "members" in body["scopes"]

    # The session works across the console API; the API key works for servers.
    s = live.get("/v1/auth/session", headers=bearer(body)).json()
    assert s["user"]["email"] == "ada@example.com" and s["workspace"]["role"] == "owner"
    key = {"X-API-Key": body["api_key"]["api_key"]}
    r = live.post("/v1/documents", headers=bearer(body), json={"external_id": "p", "title": "Policy",
                                                             "content": "# Policy\n\nWe close files after 30 days."})
    assert r.status_code == 201
    assert live.post("/v1/ask", headers=key, json={"query": "When do we close files?"}).json()["abstained"] is False


def test_links_are_single_use_and_do_not_reveal_accounts(live):
    first = live.post("/v1/signup", json={"email": "bob@example.com", "workspace": "Bob Ltd"}).json()
    t = token_from(first["dev_link"])
    assert live.post("/v1/auth/verify", json={"token": t}).status_code == 200
    assert live.post("/v1/auth/verify", json={"token": t}).status_code == 400
    assert live.post("/v1/auth/verify", json={"token": "x" * 43}).status_code == 400

    unknown = live.post("/v1/auth/magic-link", json={"email": "nobody@example.com"}).json()
    assert unknown["sent"] is True and "dev_link" not in unknown

    # Signing up again with the same email sends a sign-in link, not a second workspace.
    again = live.post("/v1/signup", json={"email": "BOB@example.com", "workspace": "Other"}).json()
    login = live.post("/v1/auth/verify", json={"token": token_from(again["dev_link"])}).json()
    assert "created_workspace" not in login and len(login["workspaces"]) == 1

    assert live.post("/v1/signup", json={"email": "not-an-email", "workspace": "X1"}).status_code == 422


def test_invitations_roles_and_removal(live):
    owner = signup(live, "owner@example.com", "Heron Bank")
    r = live.post("/v1/members/invite", headers=bearer(owner), json={"email": "mia@example.com", "role": "member"})
    assert r.status_code == 201, r.text
    pending = live.get("/v1/members", headers=bearer(owner)).json()["pending_invitations"]
    assert pending[0]["email"] == "mia@example.com"

    mia = live.post("/v1/auth/verify", json={"token": token_from(r.json()["dev_link"])}).json()
    assert mia["workspace"]["name"] == "Heron Bank" and mia["workspace"]["role"] == "member"
    assert "billing" not in mia["scopes"] and "keys" not in mia["scopes"]
    assert live.get("/v1/keys", headers=bearer(mia)).status_code == 403
    assert live.get("/v1/members", headers=bearer(mia)).status_code == 403

    mia_id = mia["user"]["id"]
    owner_id = owner["user"]["id"]
    assert live.patch(f"/v1/members/{mia_id}", headers=bearer(owner), json={"role": "admin"}).json()["role"] == "admin"
    # Role changes apply to existing sessions at once.
    assert live.get("/v1/keys", headers=bearer(mia)).status_code == 200
    # An admin cannot demote the owner; the last owner cannot be removed.
    assert live.patch(f"/v1/members/{owner_id}", headers=bearer(mia), json={"role": "member"}).status_code == 403
    assert live.delete(f"/v1/members/{owner_id}", headers=bearer(owner)).status_code == 409

    assert live.delete(f"/v1/members/{mia_id}", headers=bearer(owner)).status_code == 200
    assert live.get("/v1/auth/session", headers=bearer(mia)).status_code == 401


def test_switching_between_workspaces(live):
    a = signup(live, "sam@example.com", "First Co")
    other = signup(live, "lee@example.com", "Second Co")
    inv = live.post("/v1/members/invite", headers=bearer(other), json={"email": "sam@example.com"}).json()
    joined = live.post("/v1/auth/verify", json={"token": token_from(inv["dev_link"])}).json()
    assert {w["name"] for w in joined["workspaces"]} == {"First Co", "Second Co"}

    switched = live.post("/v1/auth/switch", headers=bearer(a),
                         json={"workspace_id": other["workspace"]["id"]}).json()
    assert switched["workspace"]["name"] == "Second Co" and switched["workspace"]["role"] == "member"
    _, stranger_key = create_tenant(live, "stranger")
    stranger = live.get("/v1/me", headers=stranger_key).json()["workspace"]["id"]
    assert live.post("/v1/auth/switch", headers=bearer(a), json={"workspace_id": stranger}).status_code == 404

    # Each session only sees its own workspace's data.
    live.post("/v1/documents", headers=bearer(a), json={"external_id": "x", "title": "First doc", "content": "Alpha."})
    assert live.get("/v1/documents", headers=bearer(switched)).json()["documents"] == []


def test_resend_delivery_and_production_without_provider(live, monkeypatch):
    sent = []

    def handler(request: httpx.Request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "em_1"})

    monkeypatch.setattr(email_mod, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test")
    r = live.post("/v1/signup", json={"email": "eve@example.com", "workspace": "Eve Inc"}).json()
    assert r == {"sent": True, "expires_in_minutes": settings.LOGIN_TOKEN_TTL_MINUTES}
    assert sent[0]["to"] == ["eve@example.com"] and "#verify?token=" in sent[0]["text"]
    assert sent[0]["subject"] == "Confirm your Probative workspace"

    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", "x" * 48)
    assert live.post("/v1/signup", json={"email": "fay@example.com", "workspace": "Fay"}).status_code == 503
