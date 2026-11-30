"""
Connector framework.

A connector turns an external system into a stream of SourceDocuments. Each
connector declares its configuration fields (secret ones are encrypted at
rest and never returned by the API) and, when it talks to a host the tenant
chooses, the host suffixes it may reach. All HTTP goes through ConnectorHTTP,
which enforces that allowlist, re-checks that hosts resolve to public
addresses (SSRF), backs off on 429, and caps response sizes.
"""

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator, Dict, List, Optional, Sequence
from urllib.parse import urlsplit

import httpx

from core.logger import get_logger
from core.netguard import UnsafeURL, assert_public_url
from ingestion.parsers import UnsupportedDocument, detect_format, parse_document
from storage.s3_client import compute_fingerprint

logger = get_logger(__name__)

MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024


class ConnectorError(RuntimeError):
    """A connector could not complete (bad credentials, unreachable host, unexpected response)."""


@dataclass
class FieldSpec:
    name: str
    description: str
    required: bool = True
    secret: bool = False
    kind: str = "string"            # string | list | integer | json | boolean
    default: object = None


@dataclass
class SourceDocument:
    external_id: str
    title: str
    html: str
    raw_bytes: bytes
    url: Optional[str] = None
    category_path: Optional[str] = None
    acl_groups: Optional[List[str]] = None      # None = use the connector's default groups
    metadata: Dict = field(default_factory=dict)
    raw_filename: Optional[str] = None

    @property
    def fingerprint(self) -> str:
        return compute_fingerprint(self.raw_bytes)


class ConnectorHTTP:
    """httpx wrapper: host allowlist, public-address check, 429 back-off, size cap."""

    def __init__(self, allowed_host_suffixes: Optional[Sequence[str]] = None, check_dns: bool = True,
                 transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 60.0,
                 follow_redirects: bool = False, headers: Optional[dict] = None):
        self.allowed = list(allowed_host_suffixes) if allowed_host_suffixes else None
        self.check_dns = check_dns and transport is None
        self.client = httpx.AsyncClient(timeout=timeout, transport=transport, follow_redirects=False,
                                        headers=headers or {})
        self.follow_redirects = follow_redirects
        self._checked: set = set()

    async def _guard(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        if host in self._checked:
            return
        try:
            if self.check_dns:
                await assert_public_url(url, allowed_host_suffixes=self.allowed)
            elif self.allowed:
                from core.netguard import check_url_shape
                check_url_shape(url, allowed_host_suffixes=self.allowed)
        except UnsafeURL as e:
            raise ConnectorError(f"Refusing to contact {host}: {e}") from e
        self._checked.add(host)

    async def request(self, method: str, url: str, *, retries: int = 3, **kwargs) -> httpx.Response:
        for redirect in range(5):
            await self._guard(url)
            for attempt in range(retries + 1):
                try:
                    resp = await self.client.request(method, url, **kwargs)
                except httpx.HTTPError as e:
                    raise ConnectorError(f"{type(e).__name__} contacting {urlsplit(url).hostname}") from e
                if resp.status_code == 429 and attempt < retries:
                    delay = min(float(resp.headers.get("retry-after", "2") or 2), 30.0)
                    await asyncio.sleep(delay)
                    continue
                break
            if resp.is_redirect and self.follow_redirects:
                # Every hop is re-validated against the allowlist and the public-address check.
                url = str(resp.next_request.url) if resp.next_request else resp.headers["location"]
                method, kwargs = "GET", {k: v for k, v in kwargs.items() if k in ("headers", "params")}
                continue
            if resp.status_code in (401, 403):
                raise ConnectorError(f"Access denied by {urlsplit(url).hostname} (HTTP {resp.status_code}); "
                                     "check the connector credentials and permissions.")
            if resp.status_code >= 400:
                raise ConnectorError(f"{urlsplit(url).hostname} returned HTTP {resp.status_code}")
            if len(resp.content) > MAX_DOWNLOAD_BYTES:
                raise ConnectorError("Response exceeds the download size limit")
            return resp
        raise ConnectorError("Too many redirects")

    async def get(self, url: str, **kwargs) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def aclose(self) -> None:
        await self.client.aclose()


class Connector(ABC):
    type: str = ""
    display_name: str = ""
    category: str = ""              # knowledge base | file storage | legal | education | regulatory
    fields: List[FieldSpec] = []
    # Fixed API hosts, or None when the tenant supplies the host (then config_host_suffixes may restrict it).
    allowed_host_suffixes: Optional[List[str]] = None
    preview: bool = False           # built from public documentation; validate in a customer sandbox

    def __init__(self, config: dict, secrets: dict, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.config = config
        self.secrets = secrets
        self.transport = transport
        self.http = ConnectorHTTP(self.allowed_host_suffixes, transport=transport,
                                  follow_redirects=getattr(self, "follow_redirects", False))

    @classmethod
    def schema(cls) -> dict:
        return {"type": cls.type, "display_name": cls.display_name, "category": cls.category,
                "preview": cls.preview,
                "fields": [{"name": f.name, "description": f.description, "required": f.required,
                            "secret": f.secret, "kind": f.kind, "default": f.default} for f in cls.fields]}

    @classmethod
    def validate(cls, config: dict, secrets: dict) -> None:
        for f in cls.fields:
            source = secrets if f.secret else config
            if f.required and source.get(f.name) in (None, "", []):
                raise ValueError(f"'{f.name}' is required for the {cls.display_name} connector")
        unknown_secret = set(secrets) - {f.name for f in cls.fields if f.secret}
        unknown_config = set(config) - {f.name for f in cls.fields if not f.secret}
        if unknown_secret or unknown_config:
            raise ValueError(f"Unknown fields: {', '.join(sorted(unknown_secret | unknown_config))}")

    def cfg(self, name: str, default=None):
        value = self.config.get(name)
        return default if value in (None, "", []) else value

    @abstractmethod
    def documents(self) -> AsyncIterator[SourceDocument]:
        ...

    async def check(self) -> dict:
        """Prove the credentials work by reading at most one document."""
        async for doc in self.documents():
            return {"ok": True, "sample_document": doc.title}
        return {"ok": True, "sample_document": None}

    async def aclose(self) -> None:
        await self.http.aclose()


def file_to_document(data: bytes, filename: str, *, external_id: str, url: Optional[str], title: Optional[str] = None,
                     category_path: Optional[str] = None, metadata: Optional[dict] = None,
                     content_type: Optional[str] = None) -> Optional[SourceDocument]:
    """Parse a downloaded file (PDF, DOCX, HTML, Markdown, text). Unsupported types are skipped, not fatal."""
    try:
        fmt = detect_format(filename, content_type)
        parsed = parse_document(data, fmt, filename)
    except UnsupportedDocument as e:
        logger.info(f"Skipping {filename}: {e}")
        return None
    return SourceDocument(external_id=external_id, title=title or parsed.title or filename, html=parsed.html,
                          raw_bytes=data, url=url, category_path=category_path, raw_filename=filename,
                          metadata={"format": parsed.format, "filename": filename, "page_count": parsed.page_count,
                                    **(metadata or {})})
