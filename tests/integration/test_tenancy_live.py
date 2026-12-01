"""
Full-stack tests against PostgreSQL + pgvector: tenant isolation (application
filter and row-level security), end-user tokens, ACLs, key scopes, uploads,
revisions and withdrawal.
"""

from tests.helpers.documents import make_docx, make_pdf
from tests.integration.conftest import fetch, requires_db, run
from tests.integration.helpers import ADMIN, create_tenant, put_doc

pytestmark = requires_db

POLICY_A = """# Complaints Handling Policy

## Acknowledgement
We acknowledge every complaint within two business days of receipt.

## Final response
A final response is issued within fifteen business days.
"""

POLICY_B = """# Complaints Handling Policy

## Acknowledgement
Complaints are acknowledged within ten business days at Tenant B.
"""


def test_tenants_never_see_each_others_documents(live):
    tid_a, key_a = create_tenant(live, "alpha-pay")
    tid_b, key_b = create_tenant(live, "beta-bank")
    put_doc(live, key_a, "complaints", "Complaints Policy", POLICY_A)
    put_doc(live, key_b, "complaints", "Complaints Policy", POLICY_B)

    a = live.post("/v1/retrieve", headers=key_a, json={"query": "acknowledge complaint business days"}).json()
    b = live.post("/v1/retrieve", headers=key_b, json={"query": "acknowledge complaint business days"}).json()
    assert a["chunks"] and b["chunks"]
    assert all("Tenant B" not in c["content"] for c in a["chunks"])
    assert any("Tenant B" in c["content"] for c in b["chunks"])

    # Same external_id in two tenants = two independent documents.
    docs_a = live.get("/v1/documents", headers=key_a).json()["documents"]
    assert [d["external_id"] for d in docs_a] == ["complaints"]
    other_id = live.get("/v1/documents", headers=key_b).json()["documents"][0]["id"]
    assert live.get(f"/v1/documents/{other_id}", headers=key_a).status_code == 404


def test_row_level_security_blocks_unscoped_sql(live):
    tid_a, key_a = create_tenant(live, "alpha-pay")
    tid_b, key_b = create_tenant(live, "beta-bank")
    put_doc(live, key_a, "a1", "Doc A", POLICY_A)
    put_doc(live, key_b, "b1", "Doc B", POLICY_B)

    # No WHERE clause at all: the policy alone decides what the app role sees.
    unbound = run(fetch("SELECT count(*) FROM document_chunks"))
    only_a = run(fetch("SELECT DISTINCT tenant_id::text FROM document_chunks", tenant_id=tid_a))
    superuser = run(fetch("SELECT count(DISTINCT tenant_id) FROM document_chunks", as_app=False))
    assert unbound[0][0] == 0
    assert [r[0] for r in only_a] == [tid_a]
    assert superuser[0][0] == 2


def test_user_tokens_carry_groups_and_ignore_request_body(live):
    _, key = create_tenant(live, "gamma-credit")
    put_doc(live, key, "public-guide", "Customer Guide", "# Guide\n\nRefunds are processed within five days.")
    put_doc(live, key, "sanctions", "Sanctions Screening Procedure",
            "# Sanctions\n\nRefunds to sanctioned parties are frozen and escalated to the MLRO.",
            groups=["compliance-team"])

    def mint(groups):
        r = live.post("/v1/auth/user-tokens", headers=key, json={"subject": "user-17", "groups": groups})
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    outsider, insider = mint([]), mint(["compliance-team"])
    query = {"query": "refunds sanctioned parties frozen", "acl_groups": ["compliance-team"]}
    seen_out = {c["document_title"] for c in live.post("/v1/retrieve", headers=outsider, json=query).json()["chunks"]}
    seen_in = {c["document_title"] for c in live.post("/v1/retrieve", headers=insider, json=query).json()["chunks"]}
    assert "Sanctions Screening Procedure" not in seen_out      # body groups ignored for user tokens
    assert "Sanctions Screening Procedure" in seen_in
    # User tokens are query-only.
    assert live.get("/v1/documents", headers=insider).status_code == 403
    assert live.post("/v1/auth/user-tokens", headers=insider, json={"subject": "x"}).status_code == 403


def test_key_scopes_and_revocation(live):
    tid, key = create_tenant(live, "delta-fx")
    r = live.post("/v1/keys", headers=key, json={"name": "chatbot", "scopes": ["query"]})
    assert r.status_code == 201
    query_only = {"X-API-Key": r.json()["api_key"]}
    assert live.post("/v1/retrieve", headers=query_only, json={"query": "anything"}).status_code == 200
    assert live.post("/v1/documents", headers=query_only, json={
        "external_id": "x", "title": "x", "content": "x"}).status_code == 403
    assert live.post("/v1/keys", headers=query_only, json={"name": "escalate", "scopes": ["ingest"]}).status_code == 403

    assert live.delete(f"/v1/keys/{r.json()['id']}", headers=key).status_code == 200
    assert live.post("/v1/retrieve", headers=query_only, json={"query": "anything"}).status_code == 401
    assert live.post("/v1/retrieve", headers={"X-API-Key": "prb_nope_bad"}, json={"query": "x"}).status_code == 401
    assert live.post("/v1/admin/tenants", headers=key, json={"slug": "evil", "name": "x"}).status_code == 401


def test_revisions_skip_unchanged_and_answers_cite_titles(live):
    _, key = create_tenant(live, "epsilon-pay")
    first = put_doc(live, key, "complaints", "Complaints Handling Policy", POLICY_A)
    assert first["action"] == "ingested" and first["revision"] == 1
    assert put_doc(live, key, "complaints", "Complaints Handling Policy", POLICY_A)["action"] == "skipped"
    second = put_doc(live, key, "complaints", "Complaints Handling Policy",
                     POLICY_A.replace("two business days", "one business day"))
    assert second["revision"] == 2
    assert "1 passage(s) removed or edited, 1 added" in second["change_summary"]

    ans = live.post("/v1/ask", headers=key, json={"query": "How quickly do we acknowledge a complaint?"}).json()
    assert not ans["abstained"]
    assert "one business day" in ans["answer"] and "[1]" in ans["answer"]
    cite = ans["citations"][0]
    assert cite["document_title"] == "Complaints Handling Policy"
    assert cite["revision_number"] == 2 and len(cite["content_hash"]) == 64

    doc = live.get(f"/v1/documents/{first['source_id']}", headers=key).json()
    assert [r["revision_number"] for r in doc["revisions"]] == [2, 1]


def test_out_of_scope_question_abstains(live):
    _, key = create_tenant(live, "zeta-pay")
    put_doc(live, key, "complaints", "Complaints Handling Policy", POLICY_A)
    ans = live.post("/v1/ask", headers=key, json={"query": "What is the office dress code on Fridays?"}).json()
    assert ans["abstained"] and ans["citations"] == []


def test_pdf_and_docx_uploads_keep_pages_and_headings(live):
    _, key = create_tenant(live, "eta-bank")
    pdf = make_pdf([
        ["AML POLICY", "1 Scope", "This policy applies to all payment products."],
        ["5 Reporting", "5.2 Suspicious activity reports",
         "A SAR must be filed within thirty days of initial detection."],
    ])
    r = live.post("/v1/documents/upload", headers=key, files={"file": ("aml-policy.pdf", pdf, "application/pdf")},
                  data={"acl_groups": "compliance-team"})
    assert r.status_code == 201, r.text
    detail = live.get(f"/v1/documents/{r.json()['source_id']}", headers=key).json()
    sar = next(c for c in detail["chunks"] if "SAR must be filed" in c["content"])
    assert sar["page"] == 2
    assert "5.2 Suspicious activity reports" in sar["section_path"]
    assert detail["acl_groups"] == ["compliance-team"] and detail["metadata"]["page_count"] == 2

    docx = make_docx([("h1", "Data Retention Standard"), ("h2", "Retention periods"),
                      ("p", "Customer due diligence records are kept for five years after the relationship ends."),
                      ("table", [["Record", "Period"], ["Call recordings", "12 months"]])])
    r = live.post("/v1/documents/upload", headers=key, files={"file": ("retention.docx", docx)})
    assert r.status_code == 201, r.text
    detail = live.get(f"/v1/documents/{r.json()['source_id']}", headers=key).json()
    assert detail["title"] == "Data Retention Standard"
    assert {c["chunk_type"] for c in detail["chunks"]} == {"text", "table"}
    assert live.post("/v1/documents/upload", headers=key,
                     files={"file": ("malware.exe", b"MZ...", "application/octet-stream")}).status_code == 415


def test_withdrawn_documents_leave_retrieval(live):
    _, key = create_tenant(live, "theta-pay")
    doc = put_doc(live, key, "complaints", "Complaints Handling Policy", POLICY_A)
    assert live.post("/v1/retrieve", headers=key, json={"query": "acknowledge complaints"}).json()["chunks"]
    assert live.delete(f"/v1/documents/{doc['source_id']}", headers=key).status_code == 200
    assert live.post("/v1/retrieve", headers=key, json={"query": "acknowledge complaints"}).json()["chunks"] == []


def test_platform_key_acts_on_default_tenant(live):
    put_doc(live, ADMIN, "legacy-doc", "Legacy Runbook", "# Runbook\n\nRestart the ingestion worker nightly.")
    r = live.post("/ask/", headers=ADMIN, json={"query": "When is the ingestion worker restarted?"})
    assert r.status_code == 200 and not r.json()["abstained"]


def test_me_describes_the_workspace_and_credential(live):
    tid, key = create_tenant(live, "kestrel")
    me = live.get("/v1/me", headers=key).json()
    assert me["workspace"] == {"id": tid, "slug": "kestrel", "name": "Kestrel", "plan": "developer",
                               "retain_content": False}
    assert me["credential"]["kind"] == "api_key" and "ingest" in me["credential"]["scopes"]
    token = live.post("/v1/auth/user-tokens", headers=key, json={"subject": "u", "groups": ["ops"]}).json()["token"]
    user = live.get("/v1/me", headers={"Authorization": f"Bearer {token}"}).json()["credential"]
    assert user == {"kind": "user_token", "scopes": ["query"], "key_id": None, "groups": ["ops"]}
    assert live.get("/v1/me").status_code == 401
