"""Shared request models and validators for the v1 API."""

import re
from typing import List, Literal, Optional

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


class QueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000, description="Natural-language question.")
    acl_groups: Optional[List[str]] = Field(
        default=None, max_length=50,
        description="End-user groups. Honoured for server API keys only; user tokens carry their own groups "
                    "and anonymous callers are public-only.",
    )
    top_k: int = Field(default=5, ge=1, le=20)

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
