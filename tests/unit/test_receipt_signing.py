"""Receipt signatures: canonical form, tamper detection, key rotation."""

import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from core.config import settings
from receipts import signing

PAYLOAD = {"v": "probative.receipt.v1", "receipt_id": "rcpt_x", "citations": [{"index": 1, "content_hash": "ab"}],
           "verification": {"status": "verified"}, "note": "café"}


def test_canonical_json_is_order_independent():
    reordered = dict(reversed(list(PAYLOAD.items())))
    assert signing.canonical_json(PAYLOAD) == signing.canonical_json(reordered)
    assert "café".encode() in signing.canonical_json(PAYLOAD)


def test_sign_verify_and_tamper():
    sig, kid = signing.sign(PAYLOAD)
    assert signing.verify_signature(PAYLOAD, sig) == (True, kid)
    tampered = {**PAYLOAD, "verification": {"status": "partial"}}
    assert signing.verify_signature(tampered, sig) == (False, None)
    assert signing.verify_signature(PAYLOAD, "not-base64!!") == (False, None)
    assert signing.verify_signature(PAYLOAD, sig, key_id="unknown") == (False, None)


def test_rotation_keeps_old_receipts_verifiable(monkeypatch):
    old_seed = base64.b64encode(b"\x01" * 32).decode()
    monkeypatch.setattr(settings, "RECEIPT_SIGNING_KEY", old_seed)
    sig, old_kid = signing.sign(PAYLOAD)
    old_public = Ed25519PrivateKey.from_private_bytes(b"\x01" * 32).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    monkeypatch.setattr(settings, "RECEIPT_SIGNING_KEY", base64.b64encode(b"\x02" * 32).decode())
    assert signing.verify_signature(PAYLOAD, sig) == (False, None)       # new key alone rejects it
    monkeypatch.setattr(settings, "RECEIPT_PREVIOUS_PUBLIC_KEYS", base64.b64encode(old_public).decode())
    assert signing.verify_signature(PAYLOAD, sig) == (True, old_kid)
    statuses = {k["kid"]: k["status"] for k in signing.public_key_set()["keys"]}
    assert statuses[old_kid] == "retired" and list(statuses.values()).count("current") == 1


def test_public_key_endpoint_is_unauthenticated(client):
    body = client.get("/v1/receipts/public-keys").json()
    assert body["keys"][0]["crv"] == "Ed25519" and body["payload_version"] == "probative.receipt.v1"


def test_production_never_signs_with_a_key_derived_from_the_default_secret(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", "change-me-in-production")
    monkeypatch.setattr(settings, "RECEIPT_SIGNING_KEY", "")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    derived = signing.signing_key().key_id
    monkeypatch.setattr(settings, "APP_ENV", "production")
    assert signing.signing_key().key_id != derived           # attacker-computable key is never used
    sig, kid = signing.sign(PAYLOAD)
    assert signing.verify_signature(PAYLOAD, sig) == (True, kid)
