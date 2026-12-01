"""MCP transport and protocol behaviour that needs no database."""

from tests.conftest import SERVICE_KEY

AUTH = {"Authorization": f"Bearer {SERVICE_KEY}"}


def rpc(client, payload, headers=AUTH):
    return client.post("/mcp", json=payload, headers=headers)


def test_requires_bearer_and_announces_scheme(client):
    r = rpc(client, {"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={})
    assert r.status_code == 401 and "Bearer" in r.headers["www-authenticate"]


def test_unknown_origin_is_refused(client):
    r = rpc(client, {"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={**AUTH, "Origin": "https://evil.example"})
    assert r.status_code == 403


def test_initialize_negotiates_version_and_lists_tools(client):
    r = rpc(client, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t"}}})
    result = r.json()["result"]
    assert result["protocolVersion"] == "2025-03-26" and result["serverInfo"]["name"] == "probative"
    assert "tools" in result["capabilities"]
    future = rpc(client, {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}})
    assert future.json()["result"]["protocolVersion"] == "2025-06-18"
    assert rpc(client, {"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    tools = rpc(client, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}).json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"ask_with_receipt", "search_knowledge", "find_contradictions"} <= names
    assert all("_scope" not in t and t["inputSchema"]["type"] == "object" for t in tools)


def test_protocol_errors(client):
    assert client.post("/mcp", content=b"{nope", headers={**AUTH, "content-type": "application/json"}).json()["error"]["code"] == -32700
    assert rpc(client, {"jsonrpc": "2.0", "id": 1, "method": "resources/list"}).json()["error"]["code"] == -32601
    assert rpc(client, {"id": 1, "method": "ping"}).json()["error"]["code"] == -32600
    bad = rpc(client, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "nope", "arguments": {}}})
    assert bad.json()["error"]["code"] == -32602
    assert client.get("/mcp", headers=AUTH).status_code == 405


def test_tool_failures_are_reported_as_tool_errors(client):
    # No database in unit tests: the tool reports the failure instead of breaking the session.
    r = rpc(client, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                     "params": {"name": "search_knowledge", "arguments": {"query": "sar deadline"}}})
    result = r.json()["result"]
    assert result["isError"] is True and "DATABASE_URL" in result["content"][0]["text"]
