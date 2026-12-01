"""
Platform administration (SERVICE_API_KEY only): onboard tenants and issue
their first API key. Tenants then manage their own keys under /v1/keys.
"""

import hmac
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from core.auth import ALL_SCOPES, generate_api_key, require_platform_admin
from core.config import settings
from core.database import get_db
from core.models import ApiKey, Tenant

router = APIRouter(dependencies=[Depends(require_platform_admin)])
cron_router = APIRouter()


class TenantCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str = Field(min_length=1, max_length=200)
    plan: str = Field(default="developer", pattern="^(developer|team|business|enterprise)$")
    retain_content: bool = Field(default=False, description="Store query and answer text on receipts.")


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    scopes: Optional[List[str]] = Field(default=None, description="Defaults to all scopes.")


def tenant_dict(t: Tenant) -> dict:
    return {"id": str(t.id), "slug": t.slug, "name": t.name, "plan": t.plan, "retain_content": t.retain_content,
            "is_active": t.is_active, "created_at": t.created_at.isoformat() if t.created_at else None}


def validate_scopes(scopes: Optional[List[str]]) -> List[str]:
    if scopes is None:
        return sorted(ALL_SCOPES)
    unknown = set(scopes) - ALL_SCOPES
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown scopes: {', '.join(sorted(unknown))}.")
    if not scopes:
        raise HTTPException(status_code=422, detail="At least one scope is required.")
    return sorted(set(scopes))


async def issue_key(db, tenant_id: uuid.UUID, name: str, scopes: List[str]) -> dict:
    plaintext, prefix, digest = generate_api_key()
    key = ApiKey(tenant_id=tenant_id, name=name, prefix=prefix, key_hash=digest, scopes=scopes)
    db.add(key)
    await db.commit()
    return {"id": str(key.id), "name": name, "scopes": scopes, "prefix": prefix, "api_key": plaintext,
            "note": "Store this key now. Only its hash is kept; it cannot be shown again."}


@router.post("/tenants", status_code=201)
async def create_tenant(body: TenantCreate, db=Depends(get_db)):
    """Create a tenant and its first API key (all scopes)."""
    tenant = Tenant(slug=body.slug, name=body.name, plan=body.plan, retain_content=body.retain_content)
    db.add(tenant)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"Tenant slug '{body.slug}' already exists.")
    key = await issue_key(db, tenant.id, "initial", sorted(ALL_SCOPES))
    return {"tenant": tenant_dict(tenant), "api_key": key}


class TenantPatch(BaseModel):
    plan: Optional[str] = Field(default=None, pattern="^(developer|team|business|enterprise)$")
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    is_active: Optional[bool] = None
    retain_content: Optional[bool] = None


@router.patch("/tenants/{tenant_id}")
async def update_tenant(tenant_id: uuid.UUID, body: TenantPatch, db=Depends(get_db)):
    """Change a tenant's plan (e.g. an Enterprise contract signed offline), name or status."""
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(tenant, k, v)
    await db.commit()
    return {"tenant": tenant_dict(tenant)}


@router.get("/tenants")
async def list_tenants(db=Depends(get_db)):
    rows = (await db.execute(select(Tenant).order_by(Tenant.created_at))).scalars()
    return {"tenants": [tenant_dict(t) for t in rows]}


@router.post("/tenants/{tenant_id}/keys", status_code=201)
async def create_tenant_key(tenant_id: uuid.UUID, body: KeyCreate, db=Depends(get_db)):
    if await db.get(Tenant, tenant_id) is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    return await issue_key(db, tenant_id, body.name, validate_scopes(body.scopes))


@router.post("/scheduler/tick")
async def scheduler_tick():
    """Run due connector syncs, retry webhook deliveries and anchor receipts. Call from cron."""
    import scheduler
    return await scheduler.tick()


@router.post("/migrate")
async def migrate():
    """Create or upgrade the schema and tenant isolation policies (idempotent)."""
    from core.database import init_db
    await init_db()
    return {"status": "ok"}


@cron_router.get("/scheduler/tick", include_in_schema=False)
async def scheduler_tick_cron(request: Request):
    """Vercel Cron entry point: GET with Authorization: Bearer $CRON_SECRET."""
    expected = settings.CRON_SECRET
    supplied = request.headers.get("authorization", "")
    if not expected or not hmac.compare_digest(supplied.encode(), f"Bearer {expected}".encode()):
        raise HTTPException(status_code=401, detail="Invalid cron credential.")
    import scheduler
    return await scheduler.tick()


@router.post("/tenants/{tenant_id}/deactivate")
async def deactivate_tenant(tenant_id: uuid.UUID, db=Depends(get_db)):
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    tenant.is_active = False
    await db.commit()
    return tenant_dict(tenant)
