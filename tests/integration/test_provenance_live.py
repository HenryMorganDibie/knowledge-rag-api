"""Multi-source provenance end to end: registry, reconciliation, validity, records, live web, lineage."""

from datetime import datetime, timedelta

import httpx
import pytest

from provenance import web
from tests.integration.conftest import requires_db
from tests.integration.helpers import create_tenant

pytestmark = requires_db

REG = "Customer due diligence records must be retained for 5 years after the business relationship ends."
INTERNAL = "Customer due diligence records must be retained for 7 years after the business relationship ends."
QUESTION = "How long must customer due diligence records be retained after the business relationship ends?"


def source(client, key, headers, **kw):
    r = client.post("/v1/sources", headers=headers, json={"key": key, "name": key.title(), **kw})
    assert r.status_code == 201, r.text
    return r.json()


def doc(client, headers, external_id, title, content, **kw):
    r = client.post("/v1/documents", headers=headers, json={
        "external_id": external_id, "title": title, "content": f"# {title}\n\n{content}\n", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def ask(client, headers, **body):
    r = client.post("/v1/ask", headers=headers, json={"query": QUESTION, **body})
    assert r.status_code == 200, r.text
    return r.json()


def test_higher_authority_source_wins_and_the_receipt_records_why(live):
    _, key = create_tenant(live, "heron")
    source(live, "regulator", key, authority=90, authority_label="regulator", jurisdiction="UK")
    source(live, "intranet", key, authority=40, authority_label="internal-policy")
    doc(live, key, "mlr-2017", "Money Laundering Regulations", REG, source="regulator")
    doc(live, key, "kyc-manual", "KYC Manual", INTERNAL, source="intranet")

    body = ask(live, key)
    assert not body["abstained"]
    assert "5 years" in body["answer"] and "7 years" not in body["answer"]
    rec = body["reconciliation"]
    assert rec["mode"] == "auto" and rec["unresolved"] == 0
    assert rec["conflicts"][0]["resolution"]["rule"] == "authority"
    assert [e["external_id"] for e in rec["excluded"]] == ["kyc-manual"]
    cite = body["citations"][0]
    assert cite["source"]["key"] == "regulator" and cite["source"]["authority"] == 90
    assert cite["source"]["jurisdiction"] == "UK"

    payload = body["receipt"]["payload"]
    assert payload["v"] == "probative.receipt.v2"
    assert payload["citations"][0]["source"]["key"] == "regulator"
    assert payload["reconciliation"]["excluded"][0]["rule"] == "authority"
    check = live.post("/v1/receipts/verify", headers=key, json={"payload": payload, "signature": body["receipt"]["signature"],
                                                          "key_id": body["receipt"]["key_id"]}).json()
    assert check["signature_valid"] is True

    reported = ask(live, key, reconcile="report")
    assert reported["reconciliation"]["excluded"] and reported["chunks_used"] >= 2


def test_equal_authority_conflicts_are_reported_not_guessed(live):
    _, key = create_tenant(live, "plover")
    doc(live, key, "a", "Policy A", REG)
    doc(live, key, "b", "Policy B", INTERNAL)
    rec = ask(live, key)["reconciliation"]
    assert rec["unresolved"] == 1 and rec["excluded"] == []
    assert rec["conflicts"][0]["resolution"]["winner"] is None


def test_superseded_documents_are_set_aside(live):
    _, key = create_tenant(live, "avocet")
    doc(live, key, "policy-2019", "Retention Policy 2019", INTERNAL)
    doc(live, key, "policy-2024", "Retention Policy 2024", REG, supersedes=["policy-2019"])
    body = ask(live, key)
    assert "5 years" in body["answer"]
    excluded = {e["external_id"]: e["rule"] for e in body["reconciliation"]["excluded"]}
    assert excluded == {"policy-2019": "supersedes"}

    off = ask(live, key, reconcile="off")
    assert off["reconciliation"]["mode"] == "off"


def test_effective_dates_and_point_in_time_questions(live):
    _, key = create_tenant(live, "curlew")
    future = (datetime.utcnow() + timedelta(days=30)).isoformat() + "Z"
    doc(live, key, "current", "Retention Policy", INTERNAL,
        effective_to=future)
    doc(live, key, "next", "Retention Policy (next year)", REG, effective_from=future, supersedes=["current"])

    now = ask(live, key)
    assert "7 years" in now["answer"]
    later = ask(live, key, as_of=(datetime.utcnow() + timedelta(days=60)).isoformat() + "Z")
    assert "5 years" in later["answer"] and "7 years" not in later["answer"]
    assert later["receipt"]["payload"]["as_of"].startswith(str((datetime.utcnow() + timedelta(days=60)).year))


def test_structured_records_cite_the_fields_that_support_the_claim(live):
    _, key = create_tenant(live, "godwit")
    source(live, "fee-schedule", key, kind="records", authority=70, url="https://crm.example.com/fees")
    r = live.post("/v1/sources/fee-schedule/records", headers=key, json={"upstream_version": "2026-11-30", "records": [
        {"id": "wire-intl", "title": "International wire transfer fee",
         "fields": {"product": "International wire transfer", "fee": "25 USD", "waived_for": "Premier accounts"}},
        {"id": "atm", "title": "Out-of-network ATM fee",
         "fields": {"product": "Out-of-network ATM withdrawal", "fee": "3 USD"}},
    ]})
    assert r.status_code == 200, r.text
    assert r.json()["ingested"] == 2

    body = live.post("/v1/ask", headers=key, json={"query": "What is the fee for an international wire transfer?"}).json()
    assert not body["abstained"], body
    cite = next(c for c in body["citations"] if c.get("record"))
    assert cite["record"]["record_id"] == "wire-intl"
    assert "fee" in cite["record"]["matched_fields"] and cite["record"]["values"]["fee"] == "25 USD"
    assert cite["locator"]["type"] == "record" and cite["source"]["method"] == "structured_records"
    assert cite["source"]["upstream_version"] == "2026-11-30"

    again = live.post("/v1/sources/fee-schedule/records", headers=key, json={"mode": "replace", "records": [
        {"id": "wire-intl", "title": "International wire transfer fee",
         "fields": {"product": "International wire transfer", "fee": "30 USD", "waived_for": "Premier accounts"}},
    ]}).json()
    assert again["ingested"] == 1 and again["withdrawn"] == 1
    receipt = live.get(f"/v1/receipts/{body['receipt']['id']}", headers=key).json()
    assert receipt["validity"] == "stale"

    lineage = live.get(f"/v1/receipts/{body['receipt']['id']}/lineage", headers=key).json()
    link = lineage["citations"][0]
    assert link["registry_source"]["key"] == "fee-schedule"
    assert link["revision"]["provenance"]["method"] == "structured_records"
    assert link["passage"]["record"]["matched_fields"]

    wrong_kind = live.post("/v1/sources/nope/records", headers=key, json={"records": [{"id": "1", "fields": {"a": 1}}]})
    assert wrong_kind.status_code == 404


def test_live_web_sources_are_snapshotted_with_http_provenance(live, monkeypatch):
    pages = {"v": "Wire transfers to sanctioned jurisdictions are prohibited and must be reported within 24 hours."}

    def handler(request: httpx.Request):
        return httpx.Response(200, headers={"content-type": "text/html", "etag": '"abc123"'},
                              text=f"<html><head><title>Sanctions guidance</title></head><body>"
                                   f"<h1>Sanctions guidance</h1><p>{pages['v']}</p></body></html>")

    monkeypatch.setattr(web, "_transport", httpx.MockTransport(handler))
    _, key = create_tenant(live, "tern")
    bad = live.post("/v1/sources", headers=key, json={"key": "bad", "name": "Bad", "kind": "web",
                                                       "config": {"urls": ["http://169.254.169.254/latest"]}})
    assert bad.status_code == 422
    source(live, "ofsi", key, kind="web", authority=95,
           config={"urls": ["https://www.gov.example/sanctions"], "live": True, "ttl_seconds": 3600})

    q = {"query": "How quickly must wire transfers to sanctioned jurisdictions be reported?"}
    body = live.post("/v1/ask", headers=key, json=q).json()
    assert body["live_refresh"][0]["refreshed"] is True
    assert not body["abstained"] and "24 hours" in body["answer"]
    cite = body["citations"][0]
    assert cite["source"]["method"] == "web_fetch" and cite["source"]["upstream_version"] == '"abc123"'
    assert cite["locator"]["url"] == "https://www.gov.example/sanctions"

    # Within the TTL the snapshot is reused, not refetched.
    assert "live_refresh" not in live.post("/v1/ask", headers=key, json=q).json()

    pages["v"] = pages["v"].replace("24 hours", "12 hours")
    refreshed = live.post("/v1/sources/ofsi/refresh", headers=key).json()
    assert refreshed["pages"][0]["action"] == "ingested" and refreshed["pages"][0]["revision"] == 2
    assert live.get(f"/v1/receipts/{body['receipt']['id']}", headers=key).json()["validity"] == "stale"

    chunk_id = cite["chunk_id"]
    ev = live.get(f"/v1/evidence/{chunk_id}", headers=key)
    assert ev.status_code == 404   # that passage was replaced by revision 2
    listing = live.get("/v1/sources", headers=key).json()["sources"]
    assert listing[0]["key"] == "ofsi" and listing[0]["documents"] == 1


def test_source_filter_and_evidence(live):
    _, key = create_tenant(live, "stint")
    source(live, "regulator", key, authority=90)
    source(live, "intranet", key, authority=40)
    doc(live, key, "mlr", "Money Laundering Regulations", REG, source="regulator")
    doc(live, key, "kyc", "KYC Manual", INTERNAL, source="intranet")
    only = ask(live, key, sources=["intranet"])
    assert "7 years" in only["answer"] and only["reconciliation"]["conflicts"] == []
    r = live.post("/v1/retrieve", headers=key, json={"query": QUESTION, "sources": ["regulator"]}).json()
    assert {c["source"]["key"] for c in r["chunks"]} == {"regulator"}
    ev = live.get(f"/v1/evidence/{r['chunks'][0]['chunk_id']}", headers=key).json()
    assert ev["registry_source"]["key"] == "regulator" and ev["revision"]["provenance"]["method"] == "api_push"
    unknown = live.post("/v1/documents", headers=key, json={"external_id": "x", "title": "x", "content": "x",
                                                             "source": "missing"})
    assert unknown.status_code == 422
