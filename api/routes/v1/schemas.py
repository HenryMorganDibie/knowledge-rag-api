"""Shared request models and validators for the v1 API."""

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from core.config import settings

_GROUP_MAX = 128


def validate_groups(v: Optional[List[str]]) -> Optional[List[str]]:
    if v is None:
        return v
    cleaned = []
    for g in v:
        g = (g or "").strip()
        if not g or len(g) > _GROUP_MAX:
            raise ValueError(f"group names must be non-empty and at most {_GROUP_MAX} characters")
        cleaned.append(g)
    return sorted(set(cleaned))


def naive_utc(v: Optional[datetime]) -> Optional[datetime]:
    """Timestamps are stored naive in UTC; accept aware values and convert."""
    if v is None:
        return v
    return v.astimezone(timezone.utc).replace(tzinfo=None) if v.tzinfo else v


_KEY = r"^[a-z0-9][a-z0-9-]{1,62}$"


class QueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000, description="Natural-language question.")
    acl_groups: Optional[List[str]] = Field(
        default=None, max_length=50,
        description="End-user groups. Honoured for server API keys only; user tokens carry their own groups "
                    "and anonymous callers are public-only.",
    )
    top_k: int = Field(default=5, ge=1, le=20)
    sources: Optional[List[str]] = Field(
        default=None, max_length=20,
        description="Only use evidence from these registered sources (keys). Omit for every source.")
    as_of: Optional[datetime] = Field(
        default=None, description="Evaluate effective dates at this instant (default now): documents not yet in "
                                  "effect, or lapsed, are not evidence.")

    @field_validator("as_of")
    @classmethod
    def _as_of(cls, v):
        return naive_utc(v)

    @field_validator("query")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("query must not be blank")
        return v

    @field_validator("acl_groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v)


class AskRequest(QueryRequest):
    verification: Optional[Literal["strict", "annotate"]] = Field(
        default=None, description="strict: unsupported claims are removed (default). annotate: kept and labelled.")
    reconcile: Literal["auto", "report", "off"] = Field(
        default="auto", description="auto: when sources disagree, the lower-precedence passage is set aside "
                                    "(supersedes, authority, effective date, recency). report: keep all, report "
                                    "conflicts. off: no reconciliation.")
    refresh_live: bool = Field(default=True, description="Refresh live web sources whose snapshot is older than "
                                                         "their TTL before answering.")


class RetrieveRequest(QueryRequest):
    diagnostics: bool = False


class DocumentIn(BaseModel):
    external_id: str = Field(min_length=1, max_length=512,
                             description="Your stable ID for the document. Re-sending it creates a new revision.")
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=settings.MAX_DOCUMENT_CHARS)
    content_format: str = Field(default="markdown", pattern="^(html|markdown|text)$")
    url: Optional[str] = Field(default=None, max_length=2048)
    acl_groups: List[str] = Field(default_factory=list, max_length=50,
                                  description="Groups allowed to see this document. Empty = everyone in the tenant.")
    metadata: dict = Field(default_factory=dict)
    source: Optional[str] = Field(default=None, pattern=_KEY,
                                  description="Key of the registered source this document belongs to.")
    effective_from: Optional[datetime] = None
    effective_to: Optional[datetime] = None
    supersedes: List[str] = Field(default_factory=list, max_length=50,
                                  description="external_ids of documents this one replaces.")

    @field_validator("effective_from", "effective_to")
    @classmethod
    def _dates(cls, v):
        return naive_utc(v)

    @field_validator("acl_groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v) or []

    @field_validator("url")
    @classmethod
    def _url(cls, v: Optional[str]) -> Optional[str]:
        if v and not re.match(r"^https?://", v):
            raise ValueError("url must be http(s)")
        return v


def parse_group_field(raw: Optional[str]) -> List[str]:
    """Multipart forms send groups as 'a,b,c'."""
    if not raw:
        return []
    return validate_groups([g for g in raw.split(",") if g.strip()]) or []


# --------------------------------------------------------------------------- source registry

SourceKind = Literal["documents", "records", "web", "connector"]


class SourceIn(BaseModel):
    key: str = Field(pattern=_KEY, description="Stable slug, e.g. 'fca-handbook' or 'crm-accounts'.")
    name: str = Field(min_length=1, max_length=200)
    kind: SourceKind = "documents"
    authority: int = Field(default=50, ge=0, le=100,
                           description="Precedence when sources disagree; higher wins. Unattributed content is 50.")
    authority_label: Optional[str] = Field(default=None, max_length=64,
                                           description="e.g. regulator, statute, internal-policy, vendor.")
    publisher: Optional[str] = Field(default=None, max_length=200)
    jurisdiction: Optional[str] = Field(default=None, max_length=64)
    licence: Optional[str] = Field(default=None, max_length=200)
    url: Optional[str] = Field(default=None, max_length=2048)
    config: Dict[str, Any] = Field(default_factory=dict, description=(
        "web: {urls: [...], live: bool, ttl_seconds: int, allowed_hosts: [...]}. Other kinds: free-form."))
    acl_groups: List[str] = Field(default_factory=list, max_length=50)

    @field_validator("acl_groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v) or []


class SourcePatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    authority: Optional[int] = Field(default=None, ge=0, le=100)
    authority_label: Optional[str] = Field(default=None, max_length=64)
    publisher: Optional[str] = Field(default=None, max_length=200)
    jurisdiction: Optional[str] = Field(default=None, max_length=64)
    licence: Optional[str] = Field(default=None, max_length=200)
    url: Optional[str] = Field(default=None, max_length=2048)
    config: Optional[Dict[str, Any]] = None
    acl_groups: Optional[List[str]] = Field(default=None, max_length=50)
    is_active: Optional[bool] = None

    @field_validator("acl_groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v)


Scalar = Optional[Any]


class RecordIn(BaseModel):
    id: str = Field(min_length=1, max_length=256)
    title: Optional[str] = Field(default=None, max_length=500)
    fields: Dict[str, Scalar] = Field(min_length=1, max_length=200)
    url: Optional[str] = Field(default=None, max_length=2048)
    version: Optional[str] = Field(default=None, max_length=128, description="Upstream version or updated_at.")
    acl_groups: Optional[List[str]] = Field(default=None, max_length=50)
    effective_from: Optional[datetime] = None
    effective_to: Optional[datetime] = None
    supersedes: List[str] = Field(default_factory=list, max_length=50)

    @field_validator("fields")
    @classmethod
    def _fields(cls, v: dict) -> dict:
        for name, value in v.items():
            if not name or len(name) > 128:
                raise ValueError("field names must be 1 to 128 characters")
            items = value if isinstance(value, list) else [value]
            for item in items:
                if item is not None and not isinstance(item, (str, int, float, bool)):
                    raise ValueError(f"field '{name}' must be a scalar or a list of scalars")
                if isinstance(item, str) and len(item) > 20_000:
                    raise ValueError(f"field '{name}' is too long")
        return v

    @field_validator("effective_from", "effective_to")
    @classmethod
    def _dates(cls, v):
        return naive_utc(v)

    @field_validator("acl_groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v)


class RecordsIn(BaseModel):
    records: List[RecordIn] = Field(min_length=1, max_length=500)
    mode: Literal["upsert", "replace"] = Field(
        default="upsert", description="replace: records of this source missing from the batch are withdrawn.")
    upstream_version: Optional[str] = Field(default=None, max_length=128)
