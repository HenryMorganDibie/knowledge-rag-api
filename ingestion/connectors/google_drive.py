"""
Google Drive via a service account (OAuth 2.0 JWT bearer grant, RS256).
Google Docs are exported as HTML; PDF, DOCX, Markdown and text files are
downloaded and parsed. Folders are walked recursively.
"""

import json
import time
from typing import AsyncIterator, Optional

import jwt

from ingestion.connectors.base import Connector, FieldSpec, SourceDocument, file_to_document

TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE = "https://www.googleapis.com/drive/v3"
SCOPE = "https://www.googleapis.com/auth/drive.readonly"
FOLDER = "application/vnd.google-apps.folder"
GOOGLE_DOC = "application/vnd.google-apps.document"
FILE_EXT = {"application/pdf": ".pdf", "text/plain": ".txt", "text/markdown": ".md", "text/html": ".html",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx"}


class GoogleDriveSource(Connector):
    type = "google_drive"
    display_name = "Google Drive"
    category = "file storage"
    allowed_host_suffixes = ["googleapis.com"]
    fields = [
        FieldSpec("folder_ids", "Folder IDs to ingest (shared with the service account).", kind="list"),
        FieldSpec("impersonate", "Workspace user to impersonate (domain-wide delegation).", required=False),
        FieldSpec("service_account_json", "Service account key file contents.", secret=True, kind="json"),
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._token: Optional[str] = None
        self._expires = 0.0

    def _assertion(self) -> str:
        sa = self.secrets["service_account_json"]
        sa = json.loads(sa) if isinstance(sa, str) else sa
        now = int(time.time())
        claims = {"iss": sa["client_email"], "scope": SCOPE, "aud": TOKEN_URL, "iat": now, "exp": now + 3600}
        if self.cfg("impersonate"):
            claims["sub"] = self.config["impersonate"]
        return jwt.encode(claims, sa["private_key"], algorithm="RS256", headers={"kid": sa.get("private_key_id")})

    async def _headers(self) -> dict:
        if not self._token or time.monotonic() > self._expires - 120:
            body = (await self.http.post(TOKEN_URL, data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": self._assertion()})).json()
            self._token = body["access_token"]
            self._expires = time.monotonic() + int(body.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}"}

    async def _walk(self, folder_id: str, path: str):
        token = None
        while True:
            params = {"q": f"'{folder_id}' in parents and trashed = false", "pageSize": 100,
                      "fields": "nextPageToken, files(id, name, mimeType, modifiedTime, webViewLink, md5Checksum)",
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if token:
                params["pageToken"] = token
            body = (await self.http.get(f"{DRIVE}/files", params=params, headers=await self._headers())).json()
            for f in body.get("files", []):
                if f["mimeType"] == FOLDER:
                    async for nested in self._walk(f["id"], f"{path} > {f['name']}"):
                        yield nested
                else:
                    yield f, path
            token = body.get("nextPageToken")
            if not token:
                return

    async def documents(self) -> AsyncIterator[SourceDocument]:
        for folder in self.config["folder_ids"]:
            async for f, path in self._walk(folder, "Drive"):
                headers = await self._headers()
                if f["mimeType"] == GOOGLE_DOC:
                    data = (await self.http.get(f"{DRIVE}/files/{f['id']}/export", params={"mimeType": "text/html"},
                                                headers=headers)).content
                    name = f["name"] + ".html"
                elif f["mimeType"] in FILE_EXT:
                    data = (await self.http.get(f"{DRIVE}/files/{f['id']}", params={"alt": "media"},
                                                headers=headers)).content
                    name = f["name"] if "." in f["name"] else f["name"] + FILE_EXT[f["mimeType"]]
                else:
                    continue
                doc = file_to_document(data, name, external_id=f"gdrive:{f['id']}", url=f.get("webViewLink"),
                                       title=f["name"], category_path=path,
                                       metadata={"modified_time": f.get("modifiedTime")})
                if doc:
                    yield doc
