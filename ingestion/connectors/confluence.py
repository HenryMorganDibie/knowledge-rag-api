"""
Confluence Cloud (REST API v2). Pages are fetched in storage format (XHTML),
which the structure-aware chunker reads directly.
Auth: Atlassian account email + API token (HTTP basic).
"""

import base64
from typing import AsyncIterator
from urllib.parse import urljoin

from ingestion.connectors.base import Connector, ConnectorError, FieldSpec, SourceDocument


class ConfluenceSource(Connector):
    type = "confluence"
    display_name = "Confluence Cloud"
    category = "knowledge base"
    allowed_host_suffixes = ["atlassian.net"]
    fields = [
        FieldSpec("base_url", "Site URL, e.g. https://acme.atlassian.net"),
        FieldSpec("space_keys", "Space keys to ingest, e.g. [\"COMP\", \"RISK\"].", kind="list"),
        FieldSpec("email", "Atlassian account email that owns the API token."),
        FieldSpec("api_token", "Atlassian API token.", secret=True),
    ]

    def _headers(self) -> dict:
        raw = f"{self.config['email']}:{self.secrets['api_token']}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode(), "Accept": "application/json"}

    async def documents(self) -> AsyncIterator[SourceDocument]:
        base = self.config["base_url"].rstrip("/")
        headers = self._headers()
        for key in self.config["space_keys"]:
            spaces = (await self.http.get(f"{base}/wiki/api/v2/spaces", params={"keys": key},
                                          headers=headers)).json().get("results", [])
            if not spaces:
                raise ConnectorError(f"Confluence space '{key}' not found or not visible to this account")
            space = spaces[0]
            url = f"{base}/wiki/api/v2/spaces/{space['id']}/pages"
            params = {"body-format": "storage", "limit": 50, "status": "current"}
            while url:
                body = (await self.http.get(url, params=params, headers=headers)).json()
                for page in body.get("results", []):
                    html = ((page.get("body") or {}).get("storage") or {}).get("value") or ""
                    webui = (page.get("_links") or {}).get("webui", "")
                    yield SourceDocument(
                        external_id=f"confluence:{page['id']}", title=page.get("title") or page["id"], html=html,
                        raw_bytes=html.encode("utf-8"), url=f"{base}/wiki{webui}" if webui else None,
                        category_path=f"{space.get('name') or key}",
                        metadata={"space": key, "version": (page.get("version") or {}).get("number")},
                    )
                nxt = (body.get("_links") or {}).get("next")
                # Paging links are relative; resolving them against the site keeps them on the same host.
                url, params = (urljoin(base + "/", nxt.lstrip("/")) if nxt else None), None
