"""Agents and SDKs against the live stack: MCP tools and the Python SDK end to end."""

import sys
from pathlib import Path

from tests.integration.conftest import requires_db
from tests.integration.helpers import create_tenant, put_doc

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk" / "python"))
from probative import Probative, ProbativeError, verify_receipt_offline  # noqa: E402

pytestmark = requires_db

POLICY = "# AML Policy\n\n## SAR filing\nThe MLRO files a suspicious activity report within 30 days of initial detection."
RESTRICTED = "# Sanctions\n\n## True match\nA confirmed sanctions match is frozen and reported within 24 hours."


def call(client, headers, name, arguments, id_=1):
    r = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": id_, "method": "tools/call",
                                                   "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_agent_with_user_token_gets_verified_receipted_answers_within_its_groups(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "aml", "AML Policy", POLICY)
    put_doc(live, key, "sanctions", "Sanctions Procedure", RESTRICTED, groups=["compliance-team"])
    token = live.post("/v1/auth/user-tokens", headers=key, json={"subject": "agent-user"}).json()["token"]
    agent = {"Authorization": f"Bearer {token}"}

    tools = live.post("/mcp", headers=agent, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()
    names = {t["name"] for t in tools["result"]["tools"]}
    assert "ask_with_receipt" in names and "list_drift_events" not in names      # query-only token

    res = call(live, agent, "ask_with_receipt", {"query": "When must a SAR be filed?"})
    assert res["isError"] is False
    data = res["structuredContent"]
    assert "30 days" in data["answer"] and data["verification"]["status"] == "verified"
    assert data["citations"][0]["document_title"] == "AML Policy"

    receipt = call(live, agent, "get_receipt", {"receipt_id": data["receipt_id"]}, 2)
    assert receipt["structuredContent"]["validity"] == "current"
    assert call(live, agent, "check_receipt_currency", {"receipt_id": data["receipt_id"]}, 3)["structuredContent"]["current"]

    leaked = call(live, agent, "search_knowledge", {"query": "confirmed sanctions match frozen"}, 4)
    assert all(p["document_title"] != "Sanctions Procedure" for p in leaked["structuredContent"]["passages"])
    denied = call(live, agent, "list_drift_events", {}, 5)
    assert denied["isError"] is True and "scope" in denied["content"][0]["text"]
    assert call(live, agent, "ask_with_receipt", {"query": ""}, 6)["isError"] is True


def test_server_key_agent_sees_drift_and_contradiction_tools(live):
    _, key = create_tenant(live, "kestrel")
    put_doc(live, key, "aml", "AML Policy", POLICY)
    out = call(live, key, "find_contradictions", {"topic": "SAR filing"})
    assert out["isError"] is False and out["structuredContent"]["contradictions"] == []
    assert call(live, key, "list_drift_events", {"limit": 5}, 2)["isError"] is False


def test_python_sdk_end_to_end(live, tmp_path):
    _, key = create_tenant(live, "kestrel")
    client = Probative("http://testserver", api_key=key["X-API-Key"], http_client=live)
    path = tmp_path / "complaints.md"
    path.write_text("# Complaints\n\n## Acknowledgement\nWe acknowledge complaints within 2 business days.")
    uploaded = client.upload_document(path, acl_groups=["ops"])
    assert uploaded["action"] == "ingested"
    answer = client.ask("How quickly do we acknowledge complaints?", acl_groups=["ops"])
    assert verify_receipt_offline(answer["receipt"], client.public_keys())
    assert client.verify_receipt(answer["receipt"])["currency"]["current"] is True
    assert client.get_receipt(answer["receipt"]["id"])["verification_status"] == "verified"
    token = client.create_user_token("u-1", groups=[])["token"]
    user = Probative("http://testserver", token=token, http_client=live)
    assert user.ask("How quickly do we acknowledge complaints?")["abstained"] is True   # not in group 'ops'
    try:
        user.list_documents()
        raise AssertionError("expected 403")
    except ProbativeError as e:
        assert e.status == 403
