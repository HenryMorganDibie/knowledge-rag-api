"""Document360 and SharePoint, adapted to the connector framework with per-tenant credentials."""

from typing import AsyncIterator

from ingestion.connectors.base import Connector, FieldSpec, SourceDocument, file_to_document
from ingestion.connectors.document360 import Document360Connector
from ingestion.connectors.sharepoint import SharePointConnector


class Document360Source(Connector):
    type = "document360"
    display_name = "Document360"
    category = "knowledge base"
    allowed_host_suffixes = ["document360.io"]
    fields = [
        FieldSpec("project_id", "Project version ID the token can read."),
        FieldSpec("base_url", "API base URL.", required=False, default="https://apihub.document360.io/v2"),
        FieldSpec("api_token", "Document360 API token (Settings > API tokens).", secret=True),
    ]

    async def documents(self) -> AsyncIterator[SourceDocument]:
        inner = Document360Connector(api_key=self.secrets["api_token"], project_id=self.config["project_id"],
                                     base_url=self.cfg("base_url", "https://apihub.document360.io/v2"),
                                     transport=self.transport)
        async for a in inner.fetch_all_articles():
            yield SourceDocument(external_id=a.external_id, title=a.title, html=a.html_content, raw_bytes=a.raw_bytes,
                                 url=a.url, category_path=a.category_path, acl_groups=a.acl_groups or None)


class SharePointSource(Connector):
    type = "sharepoint"
    display_name = "SharePoint (Microsoft Graph)"
    category = "file storage"
    allowed_host_suffixes = ["graph.microsoft.com", "login.microsoftonline.com", "sharepoint.com"]
    fields = [
        FieldSpec("azure_tenant_id", "Entra ID (Azure AD) tenant ID."),
        FieldSpec("client_id", "App registration client ID (Sites.Read.All or Sites.Selected)."),
        FieldSpec("site_id", "SharePoint site ID."),
        FieldSpec("client_secret", "App registration client secret.", secret=True),
    ]

    async def documents(self) -> AsyncIterator[SourceDocument]:
        inner = SharePointConnector(azure_tenant_id=self.config["azure_tenant_id"], client_id=self.config["client_id"],
                                    client_secret=self.secrets["client_secret"], site_id=self.config["site_id"],
                                    transport=self.transport)
        async for f in inner.fetch_all_files():
            # Re-parse the original bytes so headings, tables and PDF pages survive.
            doc = file_to_document(f.raw_bytes, f.title, external_id=f.external_id, url=f.url, title=f.title)
            if doc:
                doc.acl_groups = f.acl_groups or None
                yield doc
