"""
Accounts (v1): self-serve sign-up, passwordless email sign-in, workspace
switching and team members.

Sign-up and sign-in send a single-use link; nothing reveals whether an
email address already has an account. Following a sign-up link creates the
user, the workspace (on the free Developer plan) with its owner membership
and a first API key, shown once.
"""

import hashlib
import re
import secrets
import uuid
from datetime import timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from api.routes.v1.admin import issue_key, tenant_dict
from billing.service import enforce_limit
from core.auth import ALL_SCOPES, ROLE_SCOPES, Principal, mint_session_token, require
from core.config import settings
from core.database import get_db
from core.email import EmailNotConfigured, link_email, send_email
from core.logger import get_logger
from core.models import LoginToken, Membership, Tenant, User, utcnow
from core.security import rate_limit

logger = get_logger(__name__)
router = APIRouter()
_auth_limit = Depends(rate_limit("auth", "RATE_LIMIT_AUTH_PER_MINUTE"))
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


def _email(v: str) -> str:
    v = (v or "").strip().lower()
    if len(v) > 320 or not _EMAIL.match(v):
        raise ValueError("enter a valid email address")
    return v


class SignupIn(BaseModel):
    email: str
    name: Optional[str] = Field(default=None, max_length=200)
    workspace: str = Field(min_length=2, max_length=200, description="Your organisation or project name.")

    @field_validator("email")
    @classmethod
    def _check_email(cls, v):
        return _email(v)


class EmailIn(BaseModel):
    email: str
    @field_validator("email")
    @classmethod
    def _check_email(cls, v):
        return _email(v)


class VerifyIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class SwitchIn(BaseModel):
    workspace_id: uuid.UUID


class InviteIn(BaseModel):
    email: str
    role: Literal["admin", "member"] = "member"
    @field_validator("email")
    @classmethod
    def _check_email(cls, v):
        return _email(v)


class RoleIn(BaseModel):
    role: Literal["owner", "admin", "member"]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _send_link(db, *, email: str, purpose: str, tenant_id=None, role=None, payload=None,
                     workspace_name: Optional[str] = None) -> dict:
    token = secrets.token_urlsafe(32)
    db.add(LoginToken(token_hash=_hash(token), email=email, purpose=purpose, tenant_id=tenant_id, role=role,
                      payload=payload or {}, expires_at=utcnow() + timedelta(minutes=settings.LOGIN_TOKEN_TTL_MINUTES)))
    await db.commit()
    link = f"{settings.APP_URL.rstrip('/')}/#verify?token={token}"
    subject, html, text = link_email(purpose, link, workspace_name)
    try:
        sent = await send_email(email, subject, html, text)
    except EmailNotConfigured:
        raise HTTPException(503, "Email delivery is not configured on this deployment (SENDBYTE_API_KEY or RESEND_API_KEY).")
    except RuntimeError:
        raise HTTPException(502, "The email could not be sent. Try again shortly.")
    out = {"sent": True, "expires_in_minutes": settings.LOGIN_TOKEN_TTL_MINUTES}
    if sent.provider == "log" and settings.APP_ENV != "production":
        out["dev_link"] = link   # local development only: no email provider configured
    return out


async def _unique_slug(db, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "workspace"
    if len(base) < 2:
        base = f"{base}-ws"
    for _ in range(8):
        slug = f"{base}-{secrets.token_hex(2)}"
        if (await db.execute(select(Tenant.id).where(Tenant.slug == slug))).scalar_one_or_none() is None:
            return slug
    return f"ws-{uuid.uuid4().hex[:12]}"


def _user_dict(u: User) -> dict:
    return {"id": str(u.id), "email": u.email, "name": u.name}


async def _workspaces(db, user_id: uuid.UUID) -> list:
    rows = (await db.execute(select(Membership, Tenant).join(Tenant, Tenant.id == Membership.tenant_id)
                             .where(Membership.user_id == user_id, Tenant.is_active.is_(True))
                             .order_by(Membership.created_at))).all()
    return [{"id": str(t.id), "name": t.name, "slug": t.slug, "plan": t.plan, "role": m.role} for m, t in rows]


async def _session(db, user: User, tenant_id: uuid.UUID, role: str, extra: Optional[dict] = None) -> dict:
    token, exp = mint_session_token(user.id, tenant_id, role)
    tenant = await db.get(Tenant, tenant_id)
    return {"session": {"token": token, "token_type": "Bearer", "expires_at": exp},
            "user": _user_dict(user), "workspace": {**tenant_dict(tenant), "role": role},
            "workspaces": await _workspaces(db, user.id), "scopes": sorted(ROLE_SCOPES[role]), **(extra or {})}


# --------------------------------------------------------------------------- sign-up and sign-in

@router.post("/signup", dependencies=[_auth_limit])
async def signup(body: SignupIn, db=Depends(get_db)):
    """Start self-serve sign-up: a confirmation link is emailed. Existing users get a sign-in link instead."""
    if not settings.SIGNUP_ENABLED:
        raise HTTPException(403, "Self-serve sign-up is disabled on this deployment.")
    existing = (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    if existing is not None:
        return await _send_link(db, email=body.email, purpose="login")
    return await _send_link(db, email=body.email, purpose="signup", workspace_name=body.workspace,
                            payload={"workspace": body.workspace, "name": body.name})


@router.post("/auth/magic-link", dependencies=[_auth_limit])
async def magic_link(body: EmailIn, db=Depends(get_db)):
    """Email a sign-in link. The response is the same whether or not the address has an account."""
    user = (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    if user is None or not user.is_active:
        return {"sent": True, "expires_in_minutes": settings.LOGIN_TOKEN_TTL_MINUTES}
    return await _send_link(db, email=body.email, purpose="login")


@router.post("/auth/verify", dependencies=[_auth_limit])
async def verify(body: VerifyIn, db=Depends(get_db)):
    """Exchange an emailed link for a console session (and, after sign-up, the workspace's first API key)."""
    now = utcnow()
    row = (await db.execute(select(LoginToken).where(LoginToken.token_hash == _hash(body.token))
                            .with_for_update())).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at < now:
        raise HTTPException(400, "This link is invalid, already used or expired. Request a new one.")
    row.used_at = now

    user = (await db.execute(select(User).where(User.email == row.email))).scalar_one_or_none()
    payload = row.payload or {}
    if user is None:
        if row.purpose == "login":
            raise HTTPException(400, "This link is invalid, already used or expired. Request a new one.")
        user = User(email=row.email, name=payload.get("name"))
        db.add(user)
        await db.flush()
    if not user.is_active:
        raise HTTPException(403, "This account is disabled.")
    user.last_login_at = now

    extra: dict = {}
    if row.purpose == "signup":
        tenant = Tenant(slug=await _unique_slug(db, payload.get("workspace") or "workspace"),
                        name=payload.get("workspace") or "My workspace", plan="developer")
        db.add(tenant)
        await db.flush()
        db.add(Membership(user_id=user.id, tenant_id=tenant.id, role="owner"))
        await db.flush()
        extra["api_key"] = await issue_key(db, tenant.id, "default", sorted(ALL_SCOPES))
        extra["created_workspace"] = True
        tenant_id, role = tenant.id, "owner"
    elif row.purpose == "invite":
        membership = (await db.execute(select(Membership).where(
            Membership.user_id == user.id, Membership.tenant_id == row.tenant_id))).scalar_one_or_none()
        if membership is None:
            membership = Membership(user_id=user.id, tenant_id=row.tenant_id, role=row.role or "member",
                                    invited_by=uuid.UUID(payload["invited_by"]) if payload.get("invited_by") else None)
            db.add(membership)
        tenant_id, role = row.tenant_id, membership.role
    else:
        workspaces = await _workspaces(db, user.id)
        if not workspaces:
            await db.commit()
            raise HTTPException(403, "Your account has no workspace. Ask an owner to invite you, or sign up.")
        tenant_id, role = uuid.UUID(workspaces[0]["id"]), workspaces[0]["role"]
    await db.commit()
    return await _session(db, user, tenant_id, role, extra)


@router.get("/auth/session")
async def current_session(principal: Principal = Depends(require("query")), db=Depends(get_db)):
    """The signed-in user, the active workspace and every workspace they can switch to."""
    if principal.kind != "session":
        raise HTTPException(400, "This endpoint describes console sessions; API keys use GET /v1/me.")
    user = await db.get(User, principal.user_id)
    tenant = await db.get(Tenant, principal.tenant_id)
    return {"user": _user_dict(user), "workspace": {**tenant_dict(tenant), "role": principal.role},
            "workspaces": await _workspaces(db, user.id), "scopes": sorted(principal.scopes)}


@router.post("/auth/switch")
async def switch_workspace(body: SwitchIn, principal: Principal = Depends(require("query")), db=Depends(get_db)):
    if principal.kind != "session":
        raise HTTPException(400, "Only console sessions can switch workspace.")
    m = (await db.execute(select(Membership).where(Membership.user_id == principal.user_id,
                                                   Membership.tenant_id == body.workspace_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(404, "You are not a member of that workspace.")
    return await _session(db, await db.get(User, principal.user_id), m.tenant_id, m.role)


# --------------------------------------------------------------------------- members

@router.get("/members")
async def list_members(principal: Principal = Depends(require("members")), db=Depends(get_db)):
    rows = (await db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                             .where(Membership.tenant_id == principal.tenant_id).order_by(Membership.created_at))).all()
    pending = (await db.execute(select(LoginToken).where(
        LoginToken.tenant_id == principal.tenant_id, LoginToken.purpose == "invite", LoginToken.used_at.is_(None),
        LoginToken.expires_at > utcnow()))).scalars().all()
    return {"members": [{"user_id": str(u.id), "email": u.email, "name": u.name, "role": m.role,
                         "joined_at": m.created_at.isoformat() if m.created_at else None,
                         "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None} for m, u in rows],
            "pending_invitations": [{"email": t.email, "role": t.role, "expires_at": t.expires_at.isoformat()}
                                    for t in pending]}


@router.post("/members/invite", status_code=201, dependencies=[_auth_limit])
async def invite(body: InviteIn, principal: Principal = Depends(require("members")), db=Depends(get_db)):
    """Email an invitation. Admins can invite admins and members; only owners create owners (via role change)."""
    existing = (await db.execute(select(Membership).join(User, User.id == Membership.user_id).where(
        Membership.tenant_id == principal.tenant_id, User.email == body.email))).scalar_one_or_none()
    if existing:
        raise HTTPException(409, f"{body.email} is already a member.")
    await enforce_limit(db, principal.tenant_id, "members")
    tenant = await db.get(Tenant, principal.tenant_id)
    out = await _send_link(db, email=body.email, purpose="invite", tenant_id=principal.tenant_id, role=body.role,
                           workspace_name=tenant.name,
                           payload={"invited_by": str(principal.user_id) if principal.user_id else None})
    return {**out, "email": body.email, "role": body.role}


async def _member(db, tenant_id, user_id) -> Membership:
    m = (await db.execute(select(Membership).where(Membership.tenant_id == tenant_id,
                                                   Membership.user_id == user_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(404, "Member not found.")
    return m


async def _owners(db, tenant_id) -> int:
    return (await db.execute(select(func.count()).select_from(Membership).where(
        Membership.tenant_id == tenant_id, Membership.role == "owner"))).scalar_one()


@router.patch("/members/{user_id}")
async def change_role(user_id: uuid.UUID, body: RoleIn, principal: Principal = Depends(require("members")),
                      db=Depends(get_db)):
    m = await _member(db, principal.tenant_id, user_id)
    acting_owner = principal.role == "owner" or principal.is_platform_admin or principal.kind == "api_key"
    if (body.role == "owner" or m.role == "owner") and not acting_owner:
        raise HTTPException(403, "Only an owner can grant or remove the owner role.")
    if m.role == "owner" and body.role != "owner" and await _owners(db, principal.tenant_id) <= 1:
        raise HTTPException(409, "A workspace must keep at least one owner.")
    m.role = body.role
    await db.commit()
    return {"user_id": str(user_id), "role": m.role}


@router.delete("/members/{user_id}")
async def remove_member(user_id: uuid.UUID, principal: Principal = Depends(require("members")), db=Depends(get_db)):
    """Remove someone from the workspace. Their sessions stop working immediately."""
    m = await _member(db, principal.tenant_id, user_id)
    acting_owner = principal.role == "owner" or principal.is_platform_admin or principal.kind == "api_key"
    if m.role == "owner" and not acting_owner:
        raise HTTPException(403, "Only an owner can remove an owner.")
    if m.role == "owner" and await _owners(db, principal.tenant_id) <= 1:
        raise HTTPException(409, "A workspace must keep at least one owner.")
    await db.delete(m)
    await db.commit()
    return {"removed": str(user_id)}
