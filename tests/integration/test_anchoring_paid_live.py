"""Anchoring receipts (with a mock Solana RPC) and x402 paid answers (with a mock facilitator)."""

import base64
import json
import os
import sys
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from anchoring import service as anchoring, solana
from payments import x402
from tests.integration.conftest import requires_db
from tests.integration.helpers import ADMIN, create_tenant, put_doc

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk" / "python"))
from probative.verify import receipt_leaf_hash, verify_merkle_proof  # noqa: E402

pytestmark = requires_db
POLICY = "# AML Policy\n\n## SAR filing\nThe MLRO files a suspicious activity report within 30 days of initial detection."
QUESTIONS = ["When must a SAR be filed?", "Who files suspicious activity reports?", "What is the SAR deadline?"]


def test_receipts_anchor_with_verifiable_merkle_proofs(live):
    _, key = create_tenant(live, "kestrel")
    _, other = create_tenant(live, "other")
    put_doc(live, key, "aml", "AML Policy", POLICY)
    put_doc(live, other, "aml", "AML Policy", POLICY)
    receipts = [live.post("/v1/ask", headers=key, json={"query": q}).json()["receipt"] for q in QUESTIONS]
    receipts.append(live.post("/v1/ask", headers=other, json={"query": QUESTIONS[0]}).json()["receipt"])
    assert live.get(f"/v1/receipts/{receipts[0]['id']}/anchor", headers=key).json()["anchored"] is False

    report = live.post("/v1/admin/scheduler/tick", headers=ADMIN).json()["anchoring"]
    assert report["anchored"] == 4 and report["network"] == "none"       # no keypair: root recorded, not on-chain

    for r in receipts[:3]:
        proof = live.get(f"/v1/receipts/{r['id']}/anchor", headers=key).json()
        assert proof["anchored"] and proof["verified_locally"]
        leaf = receipt_leaf_hash(r["payload"])                # recomputed by the client from the signed payload
        assert leaf == proof["leaf_hash"]
        assert verify_merkle_proof(leaf, proof["proof"], proof["anchor"]["merkle_root"])
    public = live.get(f"/v1/anchors/{proof['anchor']['id']}").json()     # no credential needed
    assert public["merkle_root"] == proof["anchor"]["merkle_root"] and public["leaf_count"] == 4
    assert live.post("/v1/admin/scheduler/tick", headers=ADMIN).json()["anchoring"] == {"anchored": 0}


def test_anchor_root_is_written_to_solana(live_settings, request, monkeypatch):
    seed = os.urandom(32)
    pub = solana.public_key(Ed25519PrivateKey.from_private_bytes(seed))
    monkeypatch.setattr(live_settings, "ANCHORING_ENABLED", True)
    monkeypatch.setattr(live_settings, "SOLANA_ANCHOR_KEYPAIR", json.dumps(list(seed + pub)))
    sent = []

    def rpc(req):
        body = json.loads(req.content)
        if body["method"] == "getLatestBlockhash":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1,
                                             "result": {"value": {"blockhash": solana.b58encode(os.urandom(32))}}})
        if body["method"] == "sendTransaction":
            raw = base64.b64decode(body["params"][0])
            sent.append(raw)
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": solana.b58encode(raw[1:65])})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1,
                                         "result": {"value": [{"confirmationStatus": "finalized", "err": None}]}})

    monkeypatch.setattr(anchoring, "_transport", httpx.MockTransport(rpc))
    live = request.getfixturevalue("client")
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "aml", "AML Policy", POLICY)
    rid = live.post("/v1/ask", headers=key, json={"query": QUESTIONS[0]}).json()["receipt"]["id"]
    report = live.post("/v1/admin/scheduler/tick", headers=ADMIN).json()["anchoring"]
    assert report["status"] == "submitted" and report["network"] == "solana-devnet"
    assert f"probative:v1:{report['merkle_root']}:1".encode() in sent[0]
    proof = live.get(f"/v1/receipts/{rid}/anchor", headers=key).json()
    assert proof["anchor"]["status"] == "confirmed"
    assert proof["anchor"]["explorer_url"].endswith("?cluster=devnet")


PAYER = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
PAY_TO = solana.b58encode(os.urandom(32))


@pytest.fixture
def facilitator(live_settings, monkeypatch):
    state = {"valid": True, "settle": True, "calls": []}
    monkeypatch.setattr(live_settings, "X402_FACILITATOR_URL", "https://facilitator.example")

    def handler(req):
        body = json.loads(req.content)
        state["calls"].append((req.url.path, body))
        if req.url.path == "/verify":
            return httpx.Response(200, json={"isValid": state["valid"], "payer": PAYER,
                                             "invalidReason": None if state["valid"] else "insufficient_funds"})
        return httpx.Response(200, json={"success": state["settle"], "transaction": "5txSig", "network": "solana-devnet",
                                         "payer": PAYER, "errorReason": None if state["settle"] else "expired"})

    monkeypatch.setattr(x402, "_transport", httpx.MockTransport(handler))
    return state


def payment_header(network="solana-devnet"):
    payload = {"x402Version": 1, "scheme": "exact", "network": network, "payload": {"transaction": "base64tx"}}
    return {"X-PAYMENT": base64.b64encode(json.dumps(payload).encode()).decode()}


def setup_listing(client):
    _, key = create_tenant(client, "regulator")
    put_doc(client, key, "aml", "AML Guidance", POLICY)
    put_doc(client, key, "internal", "Internal Enforcement Notes",
            "# Notes\n\n## SAR backlog\nThe SAR backlog is 412 reports this quarter.", groups=["staff"])
    r = client.post("/v1/listings", headers=key, json={
        "slug": "aml-guidance", "title": "AML Guidance", "price_usdc": "0.05", "pay_to": PAY_TO})
    assert r.status_code == 201, r.text
    return key


def test_x402_quote_pay_answer_and_ledger(live, facilitator):
    key = setup_listing(live)
    catalogue = live.get("/v1/paid").json()["listings"]
    assert catalogue == [{"slug": "aml-guidance", "title": "AML Guidance", "description": "", "price_usdc": "0.05",
                          "network": "solana-devnet", "asset": x402.USDC["solana-devnet"],
                          "endpoint": "/v1/paid/aml-guidance/ask"}]

    quote = live.post("/v1/paid/aml-guidance/ask", json={"query": QUESTIONS[0]})
    assert quote.status_code == 402
    req = quote.json()["accepts"][0]
    assert (req["scheme"], req["maxAmountRequired"], req["payTo"]) == ("exact", "50000", PAY_TO)

    paid = live.post("/v1/paid/aml-guidance/ask", json={"query": QUESTIONS[0]}, headers=payment_header())
    assert paid.status_code == 200, paid.text
    body = paid.json()
    assert "30 days" in body["answer"] and body["payment"]["charged"] is True
    assert json.loads(base64.b64decode(paid.headers["x-payment-response"]))["transaction"] == "5txSig"
    assert [c[0] for c in facilitator["calls"]] == ["/verify", "/settle"]
    assert body["receipt"]["payload"]["principal"]["kind"] == "paid"

    ledger = live.get("/v1/payments", headers=key).json()["payments"]
    assert ledger[0]["amount_usdc"] == "0.05" and ledger[0]["receipt_id"] == body["receipt"]["id"]


def test_x402_failures_and_free_abstentions(live, facilitator):
    setup_listing(live)
    url = "/v1/paid/aml-guidance/ask"
    assert live.post(url, json={"query": "q"}, headers=payment_header("solana")).status_code == 402   # wrong network
    facilitator["valid"] = False
    r = live.post(url, json={"query": QUESTIONS[0]}, headers=payment_header())
    assert r.status_code == 402 and "insufficient_funds" in r.json()["error"]

    facilitator["valid"], facilitator["settle"] = True, False
    r = live.post(url, json={"query": QUESTIONS[0]}, headers=payment_header())
    assert r.status_code == 402 and "answer" not in r.json()           # no settlement, no answer

    facilitator["settle"], facilitator["calls"] = True, []
    free = live.post(url, json={"query": "How big is the SAR backlog this quarter?"}, headers=payment_header()).json()
    assert free["abstained"] and free["payment"]["charged"] is False   # restricted doc invisible; nothing settled
    assert [c[0] for c in facilitator["calls"]] == ["/verify"]
    assert live.post("/v1/paid/nope/ask", json={"query": "q"}).status_code == 404
