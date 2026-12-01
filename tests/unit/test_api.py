"""HTTP-level tests: contracts, validation, auth boundaries, ACL, limits, and secret hygiene."""

import pytest

from core.config import settings
from tests.conftest import SERVICE_KEY

DEV = "lumen-developer-docs"
SECRET_VALUES = {
    "OPENAI_API_KEY": "sk-test-SECRET-openai-value",
    "DOCUMENT360_API_KEY": "d360-SECRET-token-value",
    "AZURE_CLIENT_SECRET": "azure-SECRET-client-value",
    "AWS_SECRET_ACCESS_KEY": "aws-SECRET-access-value",
    "DATABASE_URL": "postgresql+asyncpg://user:SECRET-db-password@127.0.0.1:1/x",
}


def test_demo_ask_flow_and_open_citation(client):
    r = client.post("/demo/ask", json={"collection_id": DEV, "query": "How do I verify a webhook signature?"})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "sandbox" and body["grounded"]
    cite = body["citations"][0]
    doc = client.get(f"/demo/documents/{cite['document_id']}")
    assert doc.status_code == 200
    assert cite["chunk_id"] in {c["chunk_id"] for c in doc.json()["chunks"]}


def test_demo_collections_hide_restricted_documents(client):
    body = client.get("/demo/collections").json()
    it = next(c for c in body["collections"] if c["id"] == "lumen-it-operations")
    assert it["restricted_documents_hidden"] == 1
    assert "sp-break-glass" not in {d["id"] for d in it["documents"]}
    assert client.get("/demo/documents/sp-break-glass").status_code == 404


@pytest.mark.parametrize("payload", [
    {"collection_id": DEV, "query": "   "},
    {"collection_id": DEV, "query": "x" * 501},
    {"collection_id": "../etc/passwd", "query": "hi"},
    {"collection_id": DEV, "query": "hi", "top_k": 0},
    {"collection_id": DEV, "query": "hi", "top_k": 11},
    {"collection_id": DEV, "query": "hi", "retrieval_mode": "sql"},
    {"query": "hi"},
])
def test_demo_rejects_malformed_input(client, payload):
    assert client.post("/demo/ask", json=payload).status_code == 422


def test_demo_ingest_rejects_arbitrary_targets(client):
    r = client.post("/demo/ingest", json={"collection_id": "http://169.254.169.254/latest", "scenario": "unchanged"})
    assert r.status_code == 422
    r = client.post("/demo/ingest", json={"collection_id": DEV, "scenario": "unchanged", "url": "http://evil"})
    assert r.status_code == 200 and "url" not in r.json()


def test_body_size_limit(client):
    r = client.post("/demo/ask", content=b'{"q":"' + b"a" * (settings.MAX_REQUEST_BYTES + 10) + b'"}',
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_security_headers(client):
    r = client.get("/health/")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-request-id"]


def test_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_QUERY_PER_MINUTE", 3)
    payload = {"collection_id": DEV, "query": "rate limit"}
    codes = [client.post("/demo/retrieve", json=payload).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    r = client.post("/demo/retrieve", json=payload)
    assert int(r.headers["retry-after"]) >= 1


@pytest.mark.parametrize("method,path", [
    ("post", "/ingest/document360"),
    ("post", "/ingest/sharepoint"),
    ("get", "/ingest/jobs"),
    ("post", "/debug/trace"),
    ("post", "/feedback/"),
])
def test_protected_operations_require_service_key(client, method, path):
    assert client.request(method.upper(), path, json={}).status_code == 401
    assert client.request(method.upper(), path, json={}, headers={"X-API-Key": "wrong"}).status_code == 401


def test_protected_operations_disabled_without_configured_key(client, monkeypatch):
    monkeypatch.setattr(settings, "SERVICE_API_KEY", "")
    assert client.post("/ingest/document360", headers={"X-API-Key": ""}).status_code == 403


def test_live_queries_require_key_by_default(client):
    r = client.post("/retrieve/", json={"query": "sso"})
    assert r.status_code == 401
    assert "/demo" in r.json()["detail"]


def test_live_query_without_database_is_503_not_fabricated(client):
    r = client.post("/ask/", json={"query": "sso"}, headers={"X-API-Key": SERVICE_KEY})
    assert r.status_code == 503
    assert "mode" not in r.json()


def test_ingest_unconfigured_connector_is_503(client, monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/x")
    monkeypatch.setattr(settings, "DOCUMENT360_API_KEY", "")
    r = client.post("/ingest/document360", headers={"X-API-Key": SERVICE_KEY})
    assert r.status_code == 503
    assert "DOCUMENT360_API_KEY" in r.json()["detail"]


def test_anonymous_acl_groups_are_ignored(client, monkeypatch, fake_tenant_db):
    """Client-supplied acl_groups must not widen access for anonymous callers."""
    captured = {}

    async def fake_retrieve(db, query, acl_groups, top_k, diagnostics, tenant_id, **_):
        captured["acl_groups"] = acl_groups
        captured["tenant_id"] = tenant_id
        return {"query": query, "chunks": [], "total_retrieved": 0}

    from api.routes.v1 import query

    monkeypatch.setattr(query, "retrieve", fake_retrieve)
    monkeypatch.setattr(settings, "ALLOW_ANONYMOUS_LIVE_QUERIES", True)
    client.post("/retrieve/", json={"query": "salary", "acl_groups": ["hr", "admins"]})
    assert captured["acl_groups"] == []
    client.post("/retrieve/", json={"query": "salary", "acl_groups": ["hr"]}, headers={"X-API-Key": SERVICE_KEY})
    assert captured["acl_groups"] == ["hr"]
    client.post("/v1/retrieve", json={"query": "salary", "acl_groups": ["hr"]},
                headers={"Authorization": f"Bearer {SERVICE_KEY}"})
    assert captured["acl_groups"] == ["hr"]


def test_integration_status_without_config(client):
    body = client.get("/health/integrations").json()
    states = {i["key"]: i["state"] for i in body["integrations"]}
    assert states == {
        "document360": "unavailable", "microsoft_graph": "unavailable", "postgres": "unavailable",
        "pgvector": "unavailable", "embeddings": "unavailable", "llm": "unavailable", "object_storage": "unavailable", "demo_kb": "demo",
    }
    assert body["live_query_ready"] is False


def test_configured_but_unreachable_is_disconnected_not_connected(client, monkeypatch):
    """Configuration alone must never produce 'connected'."""
    monkeypatch.setattr(settings, "INTEGRATION_CHECK_TIMEOUT_SECONDS", 2.0)
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/x")
    monkeypatch.setattr(settings, "DOCUMENT360_API_KEY", "token")
    monkeypatch.setattr(settings, "DOCUMENT360_PROJECT_ID", "proj")
    monkeypatch.setattr(settings, "DOCUMENT360_BASE_URL", "http://127.0.0.1:1/v2")
    import core.database as database
    monkeypatch.setattr(database, "_engine", None)
    body = client.get("/health/integrations").json()
    states = {i["key"]: i["state"] for i in body["integrations"]}
    assert states["postgres"] == "disconnected"
    assert states["document360"] == "disconnected"
    monkeypatch.setattr(database, "_engine", None)


def test_responses_never_contain_secret_values(client, monkeypatch):
    for k, v in SECRET_VALUES.items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(settings, "INTEGRATION_CHECK_TIMEOUT_SECONDS", 2.0)
    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(settings, "DOCUMENT360_PROJECT_ID", "proj")
    monkeypatch.setattr(settings, "DOCUMENT360_BASE_URL", "http://127.0.0.1:1/v2")
    import core.database as database
    monkeypatch.setattr(database, "_engine", None)
    responses = [
        client.get("/health/integrations"),
        client.get("/health/ready"),
        client.get("/openapi.json"),
        client.post("/demo/ask", json={"collection_id": DEV, "query": "api keys"}),
        client.post("/ask/", json={"query": "x"}, headers={"X-API-Key": SERVICE_KEY}),
    ]
    for r in responses:
        for secret in SECRET_VALUES.values():
            assert secret not in r.text
        assert "SECRET" not in r.text
        assert "Traceback" not in r.text
    monkeypatch.setattr(database, "_engine", None)


def test_unhandled_errors_are_opaque(client, monkeypatch):
    from demo import engine

    def boom(*a, **k):
        raise RuntimeError("internal detail: /etc/secret path")

    monkeypatch.setattr(engine, "answer", boom)
    from fastapi.testclient import TestClient
    from api.main import app

    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.post("/demo/ask", json={"collection_id": DEV, "query": "hi"})
    assert r.status_code == 500
    assert "internal detail" not in r.text and r.json()["request_id"]


def test_cors_allows_only_configured_origins(client):
    ok = client.options("/demo/ask", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.options("/demo/ask", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in bad.headers


def test_allowed_origins_parsing(monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_ORIGINS", "https://a.example, https://b.example")
    assert settings.allowed_origins == ["https://a.example", "https://b.example"]
    monkeypatch.setattr(settings, "ALLOWED_ORIGINS", '["https://c.example"]')
    assert settings.allowed_origins == ["https://c.example"]


def test_demo_answers_are_verified_and_receipted_and_drift_is_simulated(client):
    body = client.post("/demo/ask", json={"collection_id": "kestrel-compliance",
                                          "query": "How quickly do we acknowledge a complaint?"}).json()
    assert body["verification"]["status"] == "verified" and "2 business days" in body["answer"]
    receipt = body["receipt"]
    assert receipt["payload"]["environment"] == "sandbox" and receipt["payload"]["tenant_id"] == "sandbox"
    now = client.post("/demo/receipts/verify", json={"receipt": receipt}).json()
    assert now["signature_valid"] and now["current"] is True
    after = client.post("/demo/receipts/verify", json={"receipt": receipt, "scenario": "upstream_edit"}).json()
    assert after["current"] is False and "1 business day" in after["citations"][0]["replaced_by"]
    forged = {**receipt, "payload": {**receipt["payload"], "answer_sha256": "0" * 64}}
    assert client.post("/demo/receipts/verify", json={"receipt": forged}).json()["signature_valid"] is False
    assert client.post("/demo/receipts/verify", json={"receipt": {"payload": "x"}}).status_code == 422


def test_demo_abstention_still_receipted(client):
    body = client.post("/demo/ask", json={"collection_id": "kestrel-compliance",
                                          "query": "What should be done with a confirmed sanctions match?"}).json()
    assert not body["grounded"] and body["verification"]["status"] == "abstained"
    assert body["receipt"]["payload"]["citations"] == []


def test_demo_contradictions_find_the_retention_conflict(client):
    found = client.get("/demo/contradictions").json()["contradictions"]
    titles = {frozenset((f["a"]["document_title"], f["b"]["document_title"])) for f in found}
    assert frozenset(("Data-Retention-Schedule.xlsx", "Regulatory-Bulletin-2026-07.pdf")) in titles
    assert all(f["kind"] == "numeric" and set(f["values"]) == {"5", "7"} for f in found)
    assert client.get("/demo/contradictions?collection_id=lumen-developer-docs").json()["contradictions"] == []
    assert client.get("/demo/contradictions?collection_id=../x").status_code == 422


def test_sandbox_is_the_primary_path_and_demo_remains_an_alias(client):
    q = {"collection_id": "kestrel-compliance", "query": "When must a suspicious activity report be filed?"}
    a = client.post("/sandbox/ask", json=q).json()
    b = client.post("/demo/ask", json=q).json()
    assert a["mode"] == b["mode"] == "sandbox" and a["answer"] == b["answer"]
    paths = client.get("/openapi.json").json()["paths"]
    assert "/sandbox/ask" in paths and "/demo/ask" not in paths


def test_cron_tick_requires_the_cron_secret(client, monkeypatch):
    monkeypatch.setattr(settings, "CRON_SECRET", "")
    assert client.get("/v1/admin/scheduler/tick").status_code == 401
    monkeypatch.setattr(settings, "CRON_SECRET", "cron-secret-value")
    assert client.get("/v1/admin/scheduler/tick", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/v1/admin/migrate").status_code == 401


@pytest.mark.asyncio
async def test_embedding_health_follows_the_configured_provider(monkeypatch):
    from core import integrations
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "local")
    assert (await integrations.check_embeddings())["state"] == "connected"
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    r = await integrations.check_embeddings()
    assert r["state"] == "unavailable" and r["missing_config"] == ["GEMINI_API_KEY"]


def test_database_errors_expose_only_the_sqlstate():
    from core.integrations import _describe_error

    class PoolerError(Exception):
        sqlstate = "XX000"

    assert _describe_error(PoolerError("Tenant or user not found: warrant_app.secret")) == \
        "check failed (PoolerError, SQLSTATE XX000)"
