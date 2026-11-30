"""
Legal document management systems: iManage Work and NetDocuments.

PREVIEW: both are partner-gated APIs. These connectors follow the vendors'
public API documentation and are tested against recorded response shapes
only; validate them in a customer sandbox before production use.
"""

import base64
import time
from typing import AsyncIterator, Optional

from ingestion.connectors.base import Connector, ConnectorError, FieldSpec, SourceDocument, file_to_document

SUPPORTED = (".pdf", ".docx", ".txt", ".html", ".htm", ".md")


class IManageSource(Connector):
    type = "imanage"
    display_name = "iManage Work"
    category = "legal"
    preview = True
    fields = [
        FieldSpec("base_url", "iManage server URL, e.g. https://cloudimanage.com"),
        FieldSpec("library_id", "Library (database) ID, e.g. ACTIVE."),
        FieldSpec("folder_ids", "Folder IDs to ingest, e.g. [\"ACTIVE!123\"].", kind="list"),
        FieldSpec("client_id", "OAuth client ID registered for the application."),
        FieldSpec("username", "Service account username."),
        FieldSpec("password", "Service account password.", secret=True),
        FieldSpec("client_secret", "OAuth client secret.", secret=True),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._token: Optional[str] = None
        self._customer: Optional[str] = None

    async def _headers(self) -> dict:
        base = self.config["base_url"].rstrip("/")
        if not self._token:
            body = (await self.http.post(f"{base}/auth/oauth2/token", data={
                "grant_type": "password", "username": self.config["username"], "password": self.secrets["password"],
                "client_id": self.config["client_id"], "client_secret": self.secrets["client_secret"],
            })).json()
            self._token = body["access_token"]
        headers = {"X-Auth-Token": self._token}
        if not self._customer:
            info = (await self.http.get(f"{base}/api", headers=headers)).json()
            self._customer = str(((info.get("data") or {}).get("user") or {}).get("customer_id") or "")
            if not self._customer:
                raise ConnectorError("iManage did not return a customer ID for this account")
        return headers

    async def documents(self) -> AsyncIterator[SourceDocument]:
        base = self.config["base_url"].rstrip("/")
        lib = self.config["library_id"]
        for folder in self.config["folder_ids"]:
            headers = await self._headers()
            root = f"{base}/work/api/v2/customers/{self._customer}/libraries/{lib}"
            offset = 0
            while True:
                body = (await self.http.get(f"{root}/folders/{folder}/documents", headers=headers,
                                            params={"limit": 100, "offset": offset})).json()
                docs = body.get("data") or []
                for d in docs:
                    name = d.get("name") or d.get("id")
                    ext = "." + (d.get("extension") or "").lower().lstrip(".")
                    if ext not in SUPPORTED:
                        continue
                    data = (await self.http.get(f"{root}/documents/{d['id']}/download", headers=headers)).content
                    doc = file_to_document(data, f"{name}{ext}", external_id=f"imanage:{d['id']}",
                                           url=d.get("iwl"), title=name, category_path=f"iManage > {folder}",
                                           metadata={"version": d.get("version"), "edit_date": d.get("edit_date")})
                    if doc:
                        yield doc
                offset += len(docs)
                if len(docs) < 100:
                    break


NETDOCS_HOSTS = {"us": "https://api.vault.netvoyage.com", "eu": "https://api.eu.netdocuments.com",
                 "au": "https://api.au.netdocuments.com"}


class NetDocumentsSource(Connector):
    type = "netdocuments"
    display_name = "NetDocuments"
    category = "legal"
    preview = True
    allowed_host_suffixes = ["netvoyage.com", "netdocuments.com"]
    fields = [
        FieldSpec("region", "Data centre: us, eu or au.", required=False, default="us"),
        FieldSpec("folder_ids", "Folder IDs to ingest.", kind="list"),
        FieldSpec("client_id", "OAuth client ID (client credentials)."),
        FieldSpec("client_secret", "OAuth client secret.", secret=True),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._token: Optional[str] = None
        self._expires = 0.0

    def _base(self) -> str:
        region = self.cfg("region", "us")
        if region not in NETDOCS_HOSTS:
            raise ConnectorError("region must be us, eu or au")
        return NETDOCS_HOSTS[region]

    async def _headers(self) -> dict:
        if not self._token or time.monotonic() > self._expires - 120:
            basic = base64.b64encode(f"{self.config['client_id']}:{self.secrets['client_secret']}".encode()).decode()
            body = (await self.http.post(f"{self._base()}/v1/OAuth", headers={"Authorization": f"Basic {basic}"},
                                         data={"grant_type": "client_credentials", "scope": "read"})).json()
            self._token = body["access_token"]
            self._expires = time.monotonic() + int(body.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}

    async def documents(self) -> AsyncIterator[SourceDocument]:
        base = self._base()
        for folder in self.config["folder_ids"]:
            body = (await self.http.get(f"{base}/v1/Folder/{folder}", headers=await self._headers(),
                                        params={"$select": "standardAttributes"})).json()
            for item in body.get("standardList") or []:
                attrs = item.get("standardAttributes") or item
                ext = "." + (attrs.get("extension") or "").lower().lstrip(".")
                if ext not in SUPPORTED:
                    continue
                doc_id = attrs.get("id") or attrs.get("envId")
                data = (await self.http.get(f"{base}/v1/Document/{doc_id}", headers=await self._headers())).content
                doc = file_to_document(data, f"{attrs.get('name', doc_id)}{ext}", external_id=f"netdocs:{doc_id}",
                                       url=attrs.get("url"), title=attrs.get("name"),
                                       category_path=f"NetDocuments > {folder}",
                                       metadata={"version": attrs.get("version"), "modified": attrs.get("modified")})
                if doc:
                    yield doc
