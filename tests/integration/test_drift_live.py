"""Drift intelligence end to end: stale answers, events, webhooks, contradictions, gaps."""

import json

import httpx
import pytest

from drift import webhooks
from tests.integration.conftest import requires_db
from tests.integration.helpers import create_tenant, put_doc

pytestmark = requires_db

COMPLAINTS = """# Complaints Handling Procedure

## Acknowledgement
We acknowledge every complaint in writing within 2 business days of receipt.

## Final response
A final response for complaints about payment services is issued within 15 business days of receipt.
"""


@pytest.fixture
def receiver(monkeypatch):
    """Capture webhook requests instead of sending them."""
    received = []
    status = {"code": 200}

    def handler(request: httpx.Request):
        received.append(request)
        return httpx.Response(status["code"])

    monkeypatch.setattr(webhooks, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(webhooks, "_skip_dns_check", True)
    return received, status


def ask(client, key, query):
    return client.post("/v1/ask", headers=key, json={"query": query}).json()


def test_revising_a_cited_passage_makes_exactly_those_answers_stale(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS)
    ack = ask(live, key, "How quickly do we acknowledge a complaint?")["receipt"]["id"]
    final = ask(live, key, "What is the deadline for a final response to a payment services complaint?")["receipt"]["id"]

    result = put_doc(live, key, "complaints", "Complaints Handling Procedure",
                     COMPLAINTS.replace("within 2 business days", "within 1 business day"))
    drift = result["drift"][0]
    assert drift["receipts_affected"] == 1

    assert live.get(f"/v1/receipts/{ack}", headers=key).json()["validity"] == "stale"
    assert live.get(f"/v1/receipts/{final}", headers=key).json()["validity"] == "current"

    event = live.get(f"/v1/drift/events/{drift['drift_event_id']}", headers=key).json()
    assert event["kind"] == "revised" and (event["previous_revision"], event["new_revision"]) == (1, 2)
    assert [a["receipt_id"] for a in event["affected_receipts"]] == [ack]
    assert "2 business days" in event["affected_receipts"][0]["cited_passage_at_answer_time"]
    assert "2 business days" in event["removed_passages"][0]["excerpt"]
    assert "1 business day" in event["added_passages"][0]["excerpt"]

    stale = live.get("/v1/receipts?validity=stale", headers=key).json()["receipts"]
    assert [r["id"] for r in stale] == [ack] and "revision 2" in stale[0]["stale_reason"]

    report = live.get("/v1/drift/report", headers=key).json()
    assert report["receipts_invalidated"] == 1 and report["receipts_by_validity"] == {"current": 1, "stale": 1}
    assert report["documents"][0]["external_id"] == "complaints"

    acked = live.post(f"/v1/drift/events/{drift['drift_event_id']}/acknowledge", headers=key,
                      json={"note": "Support macros updated."}).json()
    assert acked["status"] == "acknowledged"
    assert live.get("/v1/drift/events?status=open&affecting_answers=true", headers=key).json()["events"] == []


def test_withdrawal_invalidates_every_answer_citing_the_document(live):
    _, key = create_tenant(live, "kestrel")
    doc = put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS)
    rid = ask(live, key, "What is the deadline for a final response to a payment services complaint?")["receipt"]["id"]
    out = live.delete(f"/v1/documents/{doc['source_id']}", headers=key).json()
    assert out["drift"][0]["receipts_affected"] == 1
    detail = live.get(f"/v1/receipts/{rid}", headers=key).json()
    assert detail["validity"] == "stale" and "withdrawn" in detail["stale_reason"]


def test_webhooks_are_signed_and_only_sent_for_subscribed_events(live, receiver):
    received, _ = receiver
    _, key = create_tenant(live, "kestrel")
    hook = live.post("/v1/webhooks", headers=key, json={"url": "https://hooks.example.com/probative"}).json()
    secret = hook["secret"]
    put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS)
    ask(live, key, "How quickly do we acknowledge a complaint?")

    # Unrelated edit: document.revised only, which this endpoint did not subscribe to.
    put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS + "\n## Scope\nApplies to all brands.")
    assert received == []

    put_doc(live, key, "complaints", "Complaints Handling Procedure",
            COMPLAINTS.replace("within 2 business days", "within 1 business day") + "\n## Scope\nApplies to all brands.")
    assert len(received) == 1
    req = received[0]
    assert req.headers["probative-event"] == "drift.detected"
    assert webhooks.verify_signature_header(secret, req.content, req.headers["probative-signature"])
    assert not webhooks.verify_signature_header("whsec_wrong", req.content, req.headers["probative-signature"])
    body = json.loads(req.content)
    assert body["data"]["receipts_affected"] == 1 and body["data"]["document"]["external_id"] == "complaints"

    deliveries = live.get(f"/v1/webhooks/{hook['id']}/deliveries", headers=key).json()["deliveries"]
    assert [d["status"] for d in deliveries] == ["delivered"]
    assert live.post(f"/v1/webhooks/{hook['id']}/test", headers=key).json()["delivered"] is True


def test_failed_delivery_is_retried_later(live, receiver):
    received, status = receiver
    status["code"] = 503
    _, key = create_tenant(live, "kestrel")
    hook = live.post("/v1/webhooks", headers=key,
                     json={"url": "https://hooks.example.com/x", "events": ["document.revised"]}).json()
    put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS)
    put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS.replace("15", "10"))
    d = live.get(f"/v1/webhooks/{hook['id']}/deliveries", headers=key).json()["deliveries"][0]
    assert (d["status"], d["attempts"], d["response_status"]) == ("pending", 1, 503)
    assert len(received) == 1


@pytest.mark.parametrize("url", ["http://hooks.example.com/x", "https://127.0.0.1/x", "https://10.1.2.3/x",
                                 "https://localhost/x", "https://user:pw@hooks.example.com/x",
                                 "https://metadata.internal/x"])
def test_webhook_urls_to_private_or_insecure_targets_are_refused(live, url):
    _, key = create_tenant(live, "kestrel")
    r = live.post("/v1/webhooks", headers=key, json={"url": url})
    assert r.status_code == 422


def test_contradictions_across_documents(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "retention", "Data Retention Schedule",
            "# Data Retention Schedule\n\n| Record type | Retention period |\n|---|---|\n"
            "| Customer due diligence records | 5 years after the relationship ends |\n")
    put_doc(live, key, "bulletin", "Regulatory Bulletin 2026-07",
            "# Bulletin\n\n## What has changed\nCustomer due diligence records must now be retained for 7 years "
            "after the end of the business relationship.")
    put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS)
    found = live.post("/v1/analysis/contradictions", headers=key, json={}).json()["contradictions"]
    assert len(found) == 1
    c = found[0]
    assert c["kind"] == "numeric" and c["unit"] == "years" and set(c["values"]) == {"5", "7"}
    assert {c["a"]["document_title"], c["b"]["document_title"]} == {"Data Retention Schedule",
                                                                    "Regulatory Bulletin 2026-07"}
    topical = live.post("/v1/analysis/contradictions", headers=key,
                        json={"topic": "customer due diligence record retention"}).json()
    assert len(topical["contradictions"]) == 1


def test_coverage_gaps_count_repeated_unanswered_questions(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "complaints", "Complaints Handling Procedure", COMPLAINTS)
    for _ in range(2):
        ask(live, key, "What is the parental leave policy?")
    ask(live, key, "How quickly do we acknowledge a complaint?")
    live.post("/feedback/", headers=key, json={"query": "x", "rating": "negative", "failure_category": "stale_content"})
    gaps = live.get("/v1/analysis/gaps", headers=key).json()
    assert gaps["answers_total"] == 3 and gaps["abstention_rate"] == round(2 / 3, 4)
    assert gaps["unanswered_questions"][0]["times_asked"] == 2
    assert gaps["unanswered_questions"][0]["query"] is None          # content not retained
    assert gaps["negative_feedback"] == {"stale_content": 1}
