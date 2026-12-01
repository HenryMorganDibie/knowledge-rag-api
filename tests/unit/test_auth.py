"""Credentials: API key format, user tokens, group resolution."""

import time
import uuid

import jwt
import pytest
from fastapi import HTTPException

from core import auth
from core.auth import Principal, generate_api_key, mint_user_token
from core.config import settings

TENANT = uuid.uuid4()


def test_api_keys_are_random_prefixed_and_hashed():
    k1, p1, h1 = generate_api_key()
    k2, p2, _ = generate_api_key()
    assert k1.startswith(f"prb_{p1}_") and k1 != k2 and p1 != p2
    assert h1 == auth.hash_secret(k1) and k1 not in h1
    assert auth._parse_api_key(k1) == p1
    assert auth._parse_api_key("prb_onlyprefix") is None
    assert auth._parse_api_key("wrt_legacy1_secret") == "legacy1"      # pre-rename keys keep working


def test_user_token_round_trip_and_tamper_detection():
    token, exp = mint_user_token(TENANT, "user-1", ["kyc-team"], 600)
    p = auth._user_token_principal(token)
    assert (p.tenant_id, p.subject, p.token_groups, p.scopes) == (TENANT, "user-1", ("kyc-team",), frozenset({"query"}))
    assert exp > time.time()

    claims = jwt.decode(token, options={"verify_signature": False})
    claims["grp"] = ["board"]
    forged = jwt.encode(claims, "guessed-secret", algorithm="HS256")
    with pytest.raises(HTTPException) as e:
        auth._user_token_principal(forged)
    assert e.value.status_code == 401


def test_expired_user_token_rejected():
    token, _ = mint_user_token(TENANT, "u", [], 60)
    claims = jwt.decode(token, options={"verify_signature": False})
    claims["exp"] = int(time.time()) - 5
    expired = jwt.encode(claims, auth._derive_key(b"user-token"), algorithm="HS256")
    with pytest.raises(HTTPException) as e:
        auth._user_token_principal(expired)
    assert "expired" in e.value.detail


def test_production_refuses_tokens_with_default_secret(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", "change-me-in-production")
    with pytest.raises(HTTPException) as e:
        mint_user_token(TENANT, "u", [], 60)
    assert e.value.status_code == 503


@pytest.mark.parametrize("kind,requested,expected", [
    ("api_key", ["hr"], ["hr"]),
    ("platform_admin", None, []),
    ("anonymous", ["hr"], []),
    ("user_token", ["board"], ["kyc"]),
])
def test_group_resolution_fails_closed(kind, requested, expected):
    p = Principal(tenant_id=TENANT, kind=kind, scopes=frozenset({"query"}), token_groups=("kyc",))
    assert p.resolve_groups(requested) == expected


def test_subject_reference_is_pseudonymous_and_tenant_salted():
    a = Principal(tenant_id=TENANT, kind="user_token", scopes=frozenset(), subject="alice@example.com")
    b = Principal(tenant_id=uuid.uuid4(), kind="user_token", scopes=frozenset(), subject="alice@example.com")
    assert "alice" not in a.subject_ref and a.subject_ref != b.subject_ref
