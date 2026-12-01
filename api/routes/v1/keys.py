"""Tenant self-service: API keys and end-user tokens."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from api.routes.v1.admin import KeyCreate, issue_key, validate_scopes
from api.routes.v1.schemas import validate_groups
from core.auth import Principal, mint_user_token, require
from core.config import settings
from core.database import get_db
from core.models import ApiKey, Tenant, utcnow

router = APIRouter()


def _key_dict(k: ApiKey) -> dict:
    return {"id": str(k.id), "name": k.name, "prefix": k.prefix, "scopes": k.scopes,
            "created_at": k.created_at.isoformat() if k.created_at else None,
            "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            "revoked": k.revoked_at is not None}


@router.get("/me")
async def whoami(principal: Principal = Depends(require("query")), db=Depends(get_db)):
    """The workspace and permissions behind the presented credential (used by the console to sign in)."""
    tenant = await db.get(Tenant, principal.tenant_id)
    return {
        "workspace": {"id": str(principal.tenant_id), "slug": tenant.slug if tenant else None,
                      "name": tenant.name if tenant else None, "plan": tenant.plan if tenant else None,
                      "retain_content": bool(tenant and tenant.retain_content)},
        "credential": {"kind": principal.kind, "scopes": sorted(principal.scopes),
                       "key_id": str(principal.key_id) if principal.key_id else None,
                       "groups": list(principal.token_groups) if principal.kind == "user_token" else None,
                       **({"role": principal.role} if principal.kind == "session" else {})},
        "user": await _user(db, principal),
    }


async def _user(db, principal: Principal):
    if principal.kind != "session" or principal.user_id is None:
        return None
    from core.models import User
    u = await db.get(User, principal.user_id)
    return {"id": str(u.id), "email": u.email, "name": u.name} if u else None


@router.get("/keys")
async def list_keys(principal: Principal = Depends(require("keys")), db=Depends(get_db)):
    rows = (await db.execute(select(ApiKey).where(ApiKey.tenant_id == principal.tenant_id)
                             .order_by(ApiKey.created_at))).scalars()
    return {"keys": [_key_dict(k) for k in rows]}


@router.post("/keys", status_code=201)
async def create_key(body: KeyCreate, principal: Principal = Depends(require("keys")), db=Depends(get_db)):
    scopes = validate_scopes(body.scopes)
    if not principal.is_platform_admin and not set(scopes) <= principal.scopes:
        raise HTTPException(status_code=403, detail="A key cannot grant scopes it does not hold.")
    return await issue_key(db, principal.tenant_id, body.name, scopes)


@router.delete("/keys/{key_id}")
async def revoke_key(key_id: uuid.UUID, principal: Principal = Depends(require("keys")), db=Depends(get_db)):
    key = (await db.execute(select(ApiKey).where(ApiKey.id == key_id, ApiKey.tenant_id == principal.tenant_id))
           ).scalar_one_or_none()
    if key is None:
        raise HTTPException(status_code=404, detail="Key not found.")
    key.revoked_at = key.revoked_at or utcnow()
    await db.commit()
    return _key_dict(key)


class UserTokenRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=256, description="Your stable end-user ID.")
    groups: list[str] = Field(default_factory=list, max_length=50, description="The user's ACL groups.")
    ttl_seconds: int = Field(default=settings.USER_TOKEN_TTL_SECONDS, ge=60, le=settings.USER_TOKEN_MAX_TTL_SECONDS)

    @field_validator("groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v) or []


@router.post("/auth/user-tokens", status_code=201)
async def create_user_token(body: UserTokenRequest, principal: Principal = Depends(require("query"))):
    """
    Mint a short-lived, query-only token for one end user. Hand it to a browser
    or an agent: the user's groups are sealed inside, so the holder cannot widen
    its own access by editing request bodies.
    """
    if principal.kind not in ("api_key", "platform_admin") and not (principal.kind == "session" and principal.has("keys")):
        raise HTTPException(status_code=403, detail="Only server API keys and workspace admins can mint user tokens.")
    token, exp = mint_user_token(principal.tenant_id, body.subject, body.groups, body.ttl_seconds)
    return {"token": token, "token_type": "Bearer", "expires_at": exp, "scopes": ["query"], "groups": body.groups}
