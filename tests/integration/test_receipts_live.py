"""Verified answers and signed receipts against PostgreSQL."""

import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from receipts.signing import canonical_json
from tests.integration.conftest import requires_db
from tests.integration.helpers import ADMIN, create_tenant, put_doc

pytestmark = requires_db

AML = """# AML Policy

## 5.1 Suspicious activity reports
The MLRO files a suspicious activity report with the Financial Intelligence Unit within 30 days of the initial detection of the suspicious activity.

## 6 Record keeping
Customer due diligence records are retained for five years after the end of the business relationship.
"""


def _ask(client, headers, query, **extra):
    r = client.post("/v1/ask", headers=headers, json={"query": query, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_answer_carries_verification_and_offline_verifiable_receipt(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "aml", "AML Policy", AML)
    body = _ask(live, key, "When must a suspicious activity report be filed?")
    assert body["verification"]["status"] == "verified"
    assert body["verification"]["claims_supported"] == body["verification"]["claims_total"] >= 1
    receipt = body["receipt"]
    assert receipt["id"].startswith("rcpt_")
    assert receipt["payload"]["citations"][0]["external_id"] == "aml"

    # Offline: verify with nothing but the published public key.
    jwk = next(k for k in live.get("/v1/receipts/public-keys").json()["keys"] if k["kid"] == receipt["key_id"])
    public = Ed25519PublicKey.from_public_bytes(base64.b64decode(jwk["public_key_base64"]))
    public.verify(base64.b64decode(receipt["signature"]), canonical_json(receipt["payload"]))

    # Online: signature, hashes and currency.
    check = live.post("/v1/receipts/verify", headers=key, json={
        **{k: receipt[k] for k in ("payload", "signature", "key_id")},
        "query": "When must a suspicious activity report be filed?", "answer": body["answer"]}).json()
    assert check["signature_valid"] and check["hashes_match"] == {"query": True, "answer": True}
    assert check["currency"] == {"checked": True, "current": True, "stale_citations": []}

    forged = {**receipt["payload"], "verification": {**receipt["payload"]["verification"], "status": "partial"}}
    bad = live.post("/v1/receipts/verify", headers=key,
                    json={"payload": forged, "signature": receipt["signature"]}).json()
    assert bad["signature_valid"] is False and bad["currency"]["checked"] is False


def test_currency_tracks_the_cited_passage_not_the_whole_document(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "aml", "AML Policy", AML)
    receipt = _ask(live, key, "When must a suspicious activity report be filed?")["receipt"]
    signed = {k: receipt[k] for k in ("payload", "signature", "key_id")}

    # Edit an unrelated section: the cited passage is unchanged, so the receipt stays current.
    put_doc(live, key, "aml", "AML Policy", AML.replace("five years", "seven years"))
    assert live.post("/v1/receipts/verify", headers=key, json=signed).json()["currency"]["current"] is True

    # Edit the cited passage itself: now it is stale.
    put_doc(live, key, "aml", "AML Policy", AML.replace("within 30 days", "within 20 days"))
    currency = live.post("/v1/receipts/verify", headers=key, json=signed).json()["currency"]
    assert currency["current"] is False and currency["stale_citations"][0]["external_id"] == "aml"


def test_receipt_snapshot_survives_document_change(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "aml", "AML Policy", AML)
    rid = _ask(live, key, "When must a suspicious activity report be filed?")["receipt"]["id"]
    put_doc(live, key, "aml", "AML Policy", AML.replace("within 30 days", "within 20 days"))
    detail = live.get(f"/v1/receipts/{rid}", headers=key).json()
    assert "within 30 days" in detail["citations"][0]["content_at_answer_time"]
    assert detail["query"] is None and detail["answer"] is None          # content not retained by default
    assert "text" not in detail["claims"][0]


def test_abstentions_get_receipts_and_receipt_access_is_scoped(live):
    _, key = create_tenant(live, "kestrel")
    _, other = create_tenant(live, "other-co")
    put_doc(live, key, "aml", "AML Policy", AML)
    body = _ask(live, key, "What is the parental leave policy?")
    assert body["abstained"] and body["verification"]["status"] == "abstained"
    rid = body["receipt"]["id"]
    assert body["receipt"]["payload"]["citations"] == []
    assert live.get(f"/v1/receipts/{rid}", headers=other).status_code == 404     # other tenant
    listed = live.get("/v1/receipts?verification_status=abstained", headers=key).json()["receipts"]
    assert [r["id"] for r in listed] == [rid]

    token = live.post("/v1/auth/user-tokens", headers=key, json={"subject": "u1"}).json()["token"]
    user = {"Authorization": f"Bearer {token}"}
    own = _ask(live, user, "When must a suspicious activity report be filed?")["receipt"]["id"]
    assert live.get(f"/v1/receipts/{own}", headers=user).status_code == 200      # own receipt
    assert live.get(f"/v1/receipts/{rid}", headers=user).status_code == 404      # someone else's
    assert live.get("/v1/receipts", headers=user).status_code == 403


def test_tenants_can_opt_in_to_retaining_content(live):
    r = live.post("/v1/admin/tenants", headers=ADMIN,
                  json={"slug": "retainer", "name": "Retainer", "retain_content": True})
    key = {"X-API-Key": r.json()["api_key"]["api_key"]}
    put_doc(live, key, "aml", "AML Policy", AML)
    rid = _ask(live, key, "When must a suspicious activity report be filed?")["receipt"]["id"]
    detail = live.get(f"/v1/receipts/{rid}", headers=key).json()
    assert detail["query"] == "When must a suspicious activity report be filed?" and "30 days" in detail["answer"]


def test_annotate_mode_keeps_and_labels(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "aml", "AML Policy", AML)
    body = _ask(live, key, "When must a suspicious activity report be filed?", verification="annotate")
    assert body["verification"]["mode"] == "annotate"
