"""
Connectors against mocked APIs (response shapes from each vendor's public
documentation): auth headers, pagination, parsing, and the host guard.
"""

import base64
import json

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from ingestion.connectors.base import ConnectorError, ConnectorHTTP
from ingestion.connectors.registry import CONNECTORS, get_connector_class
from ingestion.connectors.regulatory import parse_feed
from tests.helpers.documents import make_pdf


def mock(routes: dict, seen: list = None):
    """routes: {(method, url_prefix): response or callable(request)}; longest prefix wins."""
    def handler(request: httpx.Request):
        if seen is not None:
            seen.append(request)
        url = str(request.url)
        matches = [(m, p) for (m, p) in routes if m == request.method and url.startswith(p)]
        if not matches:
            return httpx.Response(404, json={"error": f"unmocked {request.method} {url}"})
        r = routes[max(matches, key=lambda k: len(k[1]))]
        return r(request) if callable(r) else r
    return httpx.MockTransport(handler)


async def collect(connector):
    try:
        return [d async for d in connector.documents()]
    finally:
        await connector.aclose()


def make(kind, config, secrets, transport):
    cls = get_connector_class(kind)
    cls.validate(config, secrets)
    return cls(config, secrets, transport=transport)


def test_every_connector_declares_a_schema():
    for kind, cls in CONNECTORS.items():
        schema = cls.schema()
        assert schema["type"] == kind and schema["fields"]
        assert any(f["secret"] for f in schema["fields"]) or kind in ("federal_register", "rss")


def test_validation_rejects_missing_and_unknown_fields():
    with pytest.raises(ValueError, match="api_token"):
        get_connector_class("confluence").validate({"base_url": "https://a.atlassian.net", "space_keys": ["X"],
                                                    "email": "e"}, {})
    with pytest.raises(ValueError, match="Unknown"):
        get_connector_class("rss").validate({"feed_urls": ["https://x.example/feed"], "evil": 1}, {})


@pytest.mark.asyncio
async def test_host_guard_blocks_off_list_and_redirect_escape():
    http = ConnectorHTTP(["api.box.com"], transport=mock({}))
    with pytest.raises(ConnectorError, match="Refusing"):
        await http.get("https://attacker.example/steal")
    redirecting = ConnectorHTTP(["api.box.com"], follow_redirects=True, transport=mock({
        ("GET", "https://api.box.com/2.0/files/1/content"): httpx.Response(302, headers={"location": "https://169.254.169.254/x"}),
    }))
    with pytest.raises(ConnectorError, match="Refusing"):
        await redirecting.get("https://api.box.com/2.0/files/1/content")


@pytest.mark.asyncio
async def test_confluence_pages_with_relative_pagination():
    seen = []
    base = "https://acme.atlassian.net"
    transport = mock({
        ("GET", f"{base}/wiki/api/v2/spaces?keys=COMP"): httpx.Response(200, json={"results": [{"id": "77", "name": "Compliance"}]}),
        ("GET", f"{base}/wiki/api/v2/spaces/77/pages?body-format"): httpx.Response(200, json={
            "results": [{"id": "1", "title": "AML Policy", "version": {"number": 4},
                         "body": {"storage": {"value": "<h2>SARs</h2><p>File within 30 days.</p>"}},
                         "_links": {"webui": "/spaces/COMP/pages/1"}}],
            "_links": {"next": "/wiki/api/v2/spaces/77/pages?cursor=abc"}}),
        ("GET", f"{base}/wiki/api/v2/spaces/77/pages?cursor=abc"): httpx.Response(200, json={
            "results": [{"id": "2", "title": "KYC", "body": {"storage": {"value": "<p>Verify ID.</p>"}}, "_links": {}}],
            "_links": {}}),
    }, seen)
    docs = await collect(make("confluence", {"base_url": base, "space_keys": ["COMP"], "email": "a@b.c"},
                              {"api_token": "tok"}, transport))
    assert [d.external_id for d in docs] == ["confluence:1", "confluence:2"]
    assert docs[0].url == f"{base}/wiki/spaces/COMP/pages/1" and "30 days" in docs[0].html
    assert seen[0].headers["authorization"] == "Basic " + base64.b64encode(b"a@b.c:tok").decode()


@pytest.mark.asyncio
async def test_confluence_refuses_non_atlassian_host():
    with pytest.raises(ConnectorError):
        await collect(make("confluence", {"base_url": "https://evil.example", "space_keys": ["X"], "email": "e"},
                           {"api_token": "t"}, mock({})))


@pytest.mark.asyncio
async def test_notion_search_and_block_tree():
    seen = []
    transport = mock({
        ("POST", "https://api.notion.com/v1/search"): httpx.Response(200, json={
            "results": [{"id": "p1", "url": "https://notion.so/p1", "properties": {
                "Name": {"type": "title", "title": [{"plain_text": "Complaints Policy"}]}}}],
            "has_more": False}),
        ("GET", "https://api.notion.com/v1/blocks/p1/children"): httpx.Response(200, json={"results": [
            {"id": "b1", "type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "Acknowledgement"}]}},
            {"id": "b2", "type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "Within 2 business days."}]}},
            {"id": "t1", "type": "table", "table": {}, "has_children": True},
        ], "has_more": False}),
        ("GET", "https://api.notion.com/v1/blocks/t1/children"): httpx.Response(200, json={"results": [
            {"id": "r1", "type": "table_row", "table_row": {"cells": [[{"plain_text": "Channel"}], [{"plain_text": "SLA"}]]}},
            {"id": "r2", "type": "table_row", "table_row": {"cells": [[{"plain_text": "Email"}], [{"plain_text": "1 day"}]]}},
        ], "has_more": False}),
    }, seen)
    docs = await collect(make("notion", {}, {"integration_token": "secret_x"}, transport))
    assert docs[0].title == "Complaints Policy"
    assert "<h2>Acknowledgement</h2>" in docs[0].html and "<td>Email</td>" in docs[0].html
    assert seen[0].headers["notion-version"] == "2022-06-28"


@pytest.mark.asyncio
async def test_canvas_pages_follow_link_header_on_same_host_only():
    base = "https://school.instructure.com"
    transport = mock({
        ("GET", f"{base}/api/v1/courses/9/pages?per_page"): httpx.Response(200, json=[
            {"url": "honour-code", "page_id": 5, "published": True}, {"url": "draft", "published": False}],
            headers={"link": f'<{base}/api/v1/courses/9/pages?page=2>; rel="next"'}),
        ("GET", f"{base}/api/v1/courses/9/pages?page=2"): httpx.Response(200, json=[]),
        ("GET", f"{base}/api/v1/courses/9/pages/honour-code"): httpx.Response(200, json={
            "title": "Honour Code", "body": "<p>Plagiarism leads to a hearing within 10 days.</p>",
            "html_url": f"{base}/courses/9/pages/honour-code"}),
    })
    docs = await collect(make("canvas", {"base_url": base, "course_ids": ["9"]}, {"access_token": "t"}, transport))
    assert [d.title for d in docs] == ["Honour Code"]

    evil = mock({("GET", f"{base}/api/v1/courses/9/pages?per_page"): httpx.Response(200, json=[],
                 headers={"link": '<https://attacker.example/x>; rel="next"'})})
    with pytest.raises(ConnectorError, match="left the configured host"):
        await collect(make("canvas", {"base_url": base, "course_ids": ["9"]}, {"access_token": "t"}, evil))


@pytest.mark.asyncio
async def test_google_drive_jwt_grant_export_and_recursion():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    sa = {"client_email": "probative@proj.iam.gserviceaccount.com", "private_key": pem, "private_key_id": "k1"}
    seen = []

    def token(request):
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        assert form["grant_type"] == "urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer"
        return httpx.Response(200, json={"access_token": "ya29.x", "expires_in": 3600})

    def files(request):
        q = request.url.params["q"]
        if "'root1' in parents" in q:
            return httpx.Response(200, json={"files": [
                {"id": "f1", "name": "Policies", "mimeType": "application/vnd.google-apps.folder"},
                {"id": "d1", "name": "AML Policy", "mimeType": "application/vnd.google-apps.document",
                 "webViewLink": "https://docs.google.com/d1"}]})
        return httpx.Response(200, json={"files": [
            {"id": "p1", "name": "Retention.pdf", "mimeType": "application/pdf"},
            {"id": "x1", "name": "photo.png", "mimeType": "image/png"}]})

    transport = mock({
        ("POST", "https://oauth2.googleapis.com/token"): token,
        ("GET", "https://www.googleapis.com/drive/v3/files?"): files,
        ("GET", "https://www.googleapis.com/drive/v3/files/d1/export"): httpx.Response(
            200, content=b"<h1>AML Policy</h1><p>SARs within 30 days.</p>"),
        ("GET", "https://www.googleapis.com/drive/v3/files/p1?alt=media"): httpx.Response(
            200, content=make_pdf([["RETENTION", "Keep KYC files for five years."]])),
    }, seen)
    docs = await collect(make("google_drive", {"folder_ids": ["root1"]}, {"service_account_json": json.dumps(sa)},
                              transport))
    assert sorted(d.external_id for d in docs) == ["gdrive:d1", "gdrive:p1"]
    pdf = next(d for d in docs if d.external_id == "gdrive:p1")
    assert pdf.category_path == "Drive > Policies" and pdf.metadata["format"] == "pdf"
    assert all(r.headers.get("authorization") == "Bearer ya29.x" for r in seen if "drive/v3" in str(r.url))


@pytest.mark.asyncio
async def test_box_client_credentials_and_redirected_download():
    transport = mock({
        ("POST", "https://api.box.com/oauth2/token"): httpx.Response(200, json={"access_token": "box", "expires_in": 3600}),
        ("GET", "https://api.box.com/2.0/folders/0/items"): httpx.Response(200, json={"total_count": 2, "entries": [
            {"type": "file", "id": "11", "name": "Complaints.md", "sha1": "abc"},
            {"type": "file", "id": "12", "name": "logo.png"}]}),
        ("GET", "https://api.box.com/2.0/files/11/content"): httpx.Response(
            302, headers={"location": "https://dl.boxcloud.com/d/11"}),
        ("GET", "https://dl.boxcloud.com/d/11"): httpx.Response(200, content=b"# Complaints\n\nAcknowledge in 2 days."),
    })
    docs = await collect(make("box", {"folder_ids": ["0"], "client_id": "c", "subject_id": "e1"},
                              {"client_secret": "s"}, transport))
    assert [d.external_id for d in docs] == ["box:11"] and "Acknowledge" in docs[0].html


@pytest.mark.asyncio
async def test_imanage_and_netdocuments_preview_connectors():
    base = "https://cloudimanage.com"
    imanage = mock({
        ("POST", f"{base}/auth/oauth2/token"): httpx.Response(200, json={"access_token": "im"}),
        ("GET", f"{base}/api"): httpx.Response(200, json={"data": {"user": {"customer_id": 42}}}),
        ("GET", f"{base}/work/api/v2/customers/42/libraries/ACTIVE/folders/ACTIVE!9/documents"): httpx.Response(
            200, json={"data": [{"id": "ACTIVE!100.1", "name": "Engagement Terms", "extension": "md"}]}),
        ("GET", f"{base}/work/api/v2/customers/42/libraries/ACTIVE/documents/ACTIVE!100.1/download"): httpx.Response(
            200, content=b"# Engagement Terms\n\nFees are payable within 30 days."),
    })
    docs = await collect(make("imanage", {"base_url": base, "library_id": "ACTIVE", "folder_ids": ["ACTIVE!9"],
                                          "client_id": "c", "username": "svc"},
                              {"password": "p", "client_secret": "s"}, imanage))
    assert docs[0].external_id == "imanage:ACTIVE!100.1" and get_connector_class("imanage").preview

    nd = "https://api.vault.netvoyage.com"
    netdocs = mock({
        ("POST", f"{nd}/v1/OAuth"): httpx.Response(200, json={"access_token": "nd", "expires_in": 3600}),
        ("GET", f"{nd}/v1/Folder/F1"): httpx.Response(200, json={"standardList": [
            {"standardAttributes": {"id": "4821-1", "name": "Conflicts Policy", "extension": "txt"}}]}),
        ("GET", f"{nd}/v1/Document/4821-1"): httpx.Response(200, content=b"Conflict checks run before engagement."),
    })
    docs = await collect(make("netdocuments", {"folder_ids": ["F1"], "client_id": "c"}, {"client_secret": "s"}, netdocs))
    assert docs[0].external_id == "netdocs:4821-1"


@pytest.mark.asyncio
async def test_federal_register_query_and_full_text():
    seen = []
    api = "https://www.federalregister.gov/api/v1"
    transport = mock({
        ("GET", f"{api}/documents.json"): httpx.Response(200, json={"results": [{
            "document_number": "2026-01234", "title": "Payment Account Record Retention", "type": "Rule",
            "abstract": "Extends record retention to seven years.", "html_url": "https://www.federalregister.gov/d/2026-01234",
            "body_html_url": f"{api}/../documents/full_text/html/2026-01234.html".replace("/api/v1/..", ""),
            "publication_date": "2026-07-01", "effective_on": "2026-10-01",
            "agencies": [{"name": "Consumer Financial Protection Bureau"}]}]}),
        ("GET", "https://www.federalregister.gov/documents/full_text"): httpx.Response(
            200, text="<h2>Rule text</h2><p>Records must be retained for 7 years.</p>"),
    }, seen)
    docs = await collect(make("federal_register", {"agencies": ["consumer-financial-protection-bureau"]}, {}, transport))
    assert docs[0].external_id == "federal-register:2026-01234"
    assert "7 years" in docs[0].html and docs[0].metadata["effective_on"] == "2026-10-01"
    assert "conditions%5Bagencies%5D%5B%5D=consumer-financial-protection-bureau" in str(seen[0].url)


def test_feed_parsing_rss_atom_and_dtd_refusal():
    rss = b"""<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
      <item><title>Bulletin 7</title><link>https://reg.example/b7</link><guid>b7</guid>
      <content:encoded><![CDATA[<p>New threshold: 5,000 EUR.</p>]]></content:encoded></item></channel></rss>"""
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>urn:x:1</id><title>Guidance</title>
      <link rel="alternate" href="https://reg.example/g1"/><summary>Plain summary</summary></entry></feed>"""
    assert parse_feed(rss)[0]["content"] == "<p>New threshold: 5,000 EUR.</p>"
    assert parse_feed(atom)[0]["link"] == "https://reg.example/g1"
    with pytest.raises(ConnectorError):
        parse_feed(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss/>')


@pytest.mark.asyncio
async def test_sharepoint_adapter_reparses_files_and_fails_closed_on_acl_errors():
    graph = "https://graph.microsoft.com/v1.0"
    transport = mock({
        ("POST", "https://login.microsoftonline.com/t1/oauth2/v2.0/token"): httpx.Response(
            200, json={"access_token": "g", "expires_in": 3600}),
        ("GET", f"{graph}/sites/s1/drive/root/children"): httpx.Response(200, json={"value": [
            {"id": "i1", "name": "AML.md", "file": {}, "webUrl": "https://acme.sharepoint.com/AML.md",
             "@microsoft.graph.downloadUrl": "https://acme.sharepoint.com/dl/i1"}]}),
        ("GET", "https://acme.sharepoint.com/dl/i1"): httpx.Response(200, content=b"# AML\n\n## SARs\nWithin 30 days."),
        ("GET", f"{graph}/sites/s1/drive/items/i1/permissions"): httpx.Response(500),
    })
    from ingestion.connectors.sharepoint import ACL_UNAVAILABLE
    # The legacy connector only accepts these extensions; Markdown is added by the adapter's re-parse path.
    import ingestion.connectors.sharepoint as sp
    original = sp.SharePointConnector._process_file

    async def allow_md(self, client, headers, item):
        item = {**item, "name": item["name"].replace(".md", ".txt")}
        return await original(self, client, headers, item)

    sp.SharePointConnector._process_file = allow_md
    try:
        docs = await collect(make("sharepoint", {"azure_tenant_id": "t1", "client_id": "c", "site_id": "s1"},
                                  {"client_secret": "s"}, transport))
    finally:
        sp.SharePointConnector._process_file = original
    assert docs[0].acl_groups == [ACL_UNAVAILABLE]
