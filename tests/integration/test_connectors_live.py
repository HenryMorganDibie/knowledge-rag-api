"""Connector lifecycle against PostgreSQL: configure, sync, source deletion becomes withdrawal + drift, scheduler."""

import httpx
import pytest

from ingestion import sync
from tests.integration.conftest import fetch, requires_db, run
from tests.integration.helpers import ADMIN, create_tenant

pytestmark = requires_db

FEED = "https://regulator.example/bulletins.xml"


def feed(items):
    body = "".join(f"<item><title>{t}</title><link>https://regulator.example/{i}</link><guid>{i}</guid>"
                   f"<description>{d}</description></item>" for i, t, d in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{body}</channel></rss>'.encode()


@pytest.fixture
def source(monkeypatch):
    state = {"items": [("b1", "Bulletin 1", "Suspicious activity reports are due within 30 days of detection."),
                       ("b2", "Bulletin 2", "Complaints are acknowledged within 2 business days.")]}
    monkeypatch.setattr(sync, "_transport", httpx.MockTransport(
        lambda request: httpx.Response(200, content=feed(state["items"]))))
    return state


def create_rss(client, key, **extra):
    r = client.post("/v1/connectors", headers=key, json={
        "type": "rss", "name": "Regulator bulletins", "config": {"feed_urls": [FEED]}, "acl_groups": ["compliance"],
        **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_sync_ingests_applies_default_acl_and_hides_secrets(live, source):
    _, key = create_tenant(live, "kestrel")
    conn = create_rss(live, key)
    job = live.post(f"/v1/connectors/{conn['id']}/sync", headers=key).json()
    status = live.get(f"/ingest/jobs/{job['job_id']}", headers=key).json()
    assert (status["status"], status["documents_changed"], status["connector_id"]) == ("completed", 2, conn["id"])
    docs = live.get("/v1/documents", headers=key).json()["documents"]
    assert {d["source_type"] for d in docs} == {"rss"} and all(d["acl_groups"] == ["compliance"] for d in docs)
    again = live.post(f"/v1/connectors/{conn['id']}/sync", headers=key).json()
    assert live.get(f"/ingest/jobs/{again['job_id']}", headers=key).json()["documents_skipped"] == 2

    secret = live.post("/v1/connectors", headers=key, json={
        "type": "notion", "name": "Wiki", "secrets": {"integration_token": "secret_SUPER"}}).json()
    assert secret["secrets_set"] == ["integration_token"] and "SUPER" not in str(secret)
    stored = run(fetch("SELECT secrets_encrypted FROM connector_configs WHERE id = :i", {"i": secret["id"]},
                       as_app=False))
    assert "SUPER" not in stored[0][0]


def test_document_deleted_at_source_is_withdrawn_and_drifts(live, source):
    _, key = create_tenant(live, "kestrel")
    conn = create_rss(live, key)
    live.post(f"/v1/connectors/{conn['id']}/sync", headers=key)
    ans = live.post("/v1/ask", headers=key, json={"query": "When are suspicious activity reports due?",
                                                  "acl_groups": ["compliance"]}).json()
    assert not ans["abstained"]

    source["items"] = source["items"][1:]          # Bulletin 1 removed by the regulator
    live.post(f"/v1/connectors/{conn['id']}/sync", headers=key)
    assert live.get(f"/v1/receipts/{ans['receipt']['id']}", headers=key).json()["validity"] == "stale"
    events = live.get("/v1/drift/events", headers=key).json()["events"]
    assert events[0]["kind"] == "withdrawn" and events[0]["receipts_affected"] == 1


def test_failed_sync_is_recorded_without_leaking_details(live, monkeypatch):
    _, key = create_tenant(live, "kestrel")
    monkeypatch.setattr(sync, "_transport", httpx.MockTransport(lambda r: httpx.Response(401)))
    conn = create_rss(live, key)
    job = live.post(f"/v1/connectors/{conn['id']}/sync", headers=key).json()
    status = live.get(f"/ingest/jobs/{job['job_id']}", headers=key).json()
    assert status["status"] == "failed" and "Access denied" in status["error_detail"]
    view = live.get(f"/v1/connectors/{conn['id']}", headers=key).json()
    assert view["last_status"] == "failed"
    assert live.post(f"/v1/connectors/{conn['id']}/test", headers=key).json()["ok"] is False


def test_unsafe_connector_urls_and_unknown_types_rejected(live):
    _, key = create_tenant(live, "kestrel")
    bad = live.post("/v1/connectors", headers=key, json={"type": "rss", "name": "x",
                                                         "config": {"feed_urls": ["https://10.0.0.5/feed"]}})
    assert bad.status_code == 422
    wrong_host = live.post("/v1/connectors", headers=key, json={
        "type": "confluence", "name": "x", "config": {"base_url": "https://evil.example", "space_keys": ["A"],
                                                      "email": "e"}, "secrets": {"api_token": "t"}})
    assert wrong_host.status_code == 422
    assert live.post("/v1/connectors", headers=key, json={"type": "ftp", "name": "x"}).status_code == 422
    types = {t["type"] for t in live.get("/v1/connectors/types", headers=key).json()["types"]}
    assert {"confluence", "google_drive", "imanage", "canvas", "federal_register"} <= types


def test_scheduler_tick_runs_due_connectors_only(live, source):
    _, key = create_tenant(live, "kestrel")
    due = create_rss(live, key, sync_interval_minutes=60)
    manual = create_rss(live, key)
    report = live.post("/v1/admin/scheduler/tick", headers=ADMIN).json()
    assert [s["connector_id"] for s in report["syncs"]] == [due["id"]]
    assert live.get(f"/v1/connectors/{manual['id']}", headers=key).json()["last_status"] is None
    assert live.post("/v1/admin/scheduler/tick", headers=ADMIN).json()["syncs"] == []   # not due again yet
    assert live.post("/v1/admin/scheduler/tick", headers=key).status_code == 401
