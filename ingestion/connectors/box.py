"""
Box via Client Credentials Grant (server authentication, enterprise or user
subject). Folders are walked recursively; downloads follow Box's redirect to
its content host, and every redirect hop is re-validated.
"""

import time
from typing import AsyncIterator, Optional

from ingestion.connectors.base import Connector, FieldSpec, SourceDocument, file_to_document

API = "https://api.box.com/2.0"
TOKEN_URL = "https://api.box.com/oauth2/token"
SUPPORTED = (".pdf", ".docx", ".md", ".txt", ".html", ".htm")


class BoxSource(Connector):
    type = "box"
    display_name = "Box"
    category = "file storage"
    allowed_host_suffixes = ["api.box.com", "boxcloud.com"]
    follow_redirects = True
    fields = [
        FieldSpec("folder_ids", "Folder IDs to ingest.", kind="list"),
        FieldSpec("client_id", "Box app client ID."),
        FieldSpec("subject_type", "'enterprise' or 'user'.", required=False, default="enterprise"),
        FieldSpec("subject_id", "Enterprise ID or user ID the app acts as."),
        FieldSpec("client_secret", "Box app client secret.", secret=True),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._token: Optional[str] = None
        self._expires = 0.0

    async def _headers(self) -> dict:
        if not self._token or time.monotonic() > self._expires - 120:
            body = (await self.http.post(TOKEN_URL, data={
                "grant_type": "client_credentials", "client_id": self.config["client_id"],
                "client_secret": self.secrets["client_secret"],
                "box_subject_type": self.cfg("subject_type", "enterprise"), "box_subject_id": self.config["subject_id"],
            })).json()
            self._token = body["access_token"]
            self._expires = time.monotonic() + int(body.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}"}

    async def _walk(self, folder_id: str, path: str):
        offset = 0
        while True:
            body = (await self.http.get(f"{API}/folders/{folder_id}/items", headers=await self._headers(), params={
                "fields": "id,type,name,sha1,modified_at", "limit": 1000, "offset": offset})).json()
            entries = body.get("entries", [])
            for e in entries:
                if e["type"] == "folder":
                    async for nested in self._walk(e["id"], f"{path} > {e['name']}"):
                        yield nested
                elif e["type"] == "file":
                    yield e, path
            offset += len(entries)
            if not entries or offset >= int(body.get("total_count", 0)):
                return

    async def documents(self) -> AsyncIterator[SourceDocument]:
        for folder in self.config["folder_ids"]:
            async for f, path in self._walk(folder, "Box"):
                if not f["name"].lower().endswith(SUPPORTED):
                    continue
                data = (await self.http.get(f"{API}/files/{f['id']}/content", headers=await self._headers())).content
                doc = file_to_document(data, f["name"], external_id=f"box:{f['id']}",
                                       url=f"https://app.box.com/file/{f['id']}", category_path=path,
                                       metadata={"sha1": f.get("sha1"), "modified_at": f.get("modified_at")})
                if doc:
                    yield doc
