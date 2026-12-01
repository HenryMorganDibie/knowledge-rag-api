"""Connector management: configure, test and sync external sources per tenant."""

import uuid
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from api.routes.v1.schemas import validate_groups
from core import secretbox
from billing.service import enforce_limit
from core.auth import Context, context
from core.models import ConnectorConfig
from core.netguard import UnsafeURL, check_url_shape
from core.security import rate_limit
from ingestion import sync
from ingestion.connectors.base import ConnectorError
from ingestion.connectors.registry import CONNECTORS, get_connector_class

router = APIRouter()
URL_FIELDS = ("base_url",)
URL_LIST_FIELDS = ("feed_urls",)


class ConnectorCreate(BaseModel):
    type: str
    name: str = Field(min_length=1, max_length=200)
    config: dict = Field(default_factory=dict)
    secrets: dict = Field(default_factory=dict)
    acl_groups: List[str] = Field(default_factory=list, max_length=50,
                                  description="Applied to documents whose source supplies no permissions.")
    sync_interval_minutes: Optional[int] = Field(default=None, ge=15, le=10_080)
    withdraw_missing: bool = Field(default=True, description="Withdraw documents deleted at the source.")

    @field_validator("acl_groups")
    @classmethod
    def _groups(cls, v):
        return validate_groups(v) or []


def _view(c: ConnectorConfig) -> dict:
    cls = CONNECTORS.get(c.type)
    return {"id": str(c.id), "type": c.type, "display_name": cls.display_name if cls else c.type, "name": c.name,
            "config": c.config, "secrets_set": c.secret_fields, "acl_groups": c.acl_groups,
            "sync_interval_minutes": c.sync_interval_minutes, "withdraw_missing": c.withdraw_missing,
            "is_active": c.is_active, "preview": bool(cls and cls.preview),
            "last_sync_at": c.last_sync_at.isoformat() if c.last_sync_at else None,
            "last_status": c.last_status, "last_error": c.last_error,
            "last_job_id": str(c.last_job_id) if c.last_job_id else None}


def _check_urls(cls, config: dict) -> None:
    urls = [config[f] for f in URL_FIELDS if config.get(f)]
    urls += [u for f in URL_LIST_FIELDS for u in (config.get(f) or [])]
    for url in urls:
        try:
            check_url_shape(str(url), allowed_host_suffixes=cls.allowed_host_suffixes)
        except UnsafeURL as e:
            raise HTTPException(status_code=422, detail=f"{url}: {e}")


async def _get(ctx: Context, connector_id: uuid.UUID) -> ConnectorConfig:
    c = (await ctx.db.execute(select(ConnectorConfig).where(
        ConnectorConfig.tenant_id == ctx.tenant_id, ConnectorConfig.id == connector_id))).scalar_one_or_none()
    if c is None:
        raise HTTPException(status_code=404, detail="Connector not found.")
    return c


@router.get("/connectors/types")
async def connector_types(ctx: Context = Depends(context("connectors"))):
    return {"types": [cls.schema() for cls in CONNECTORS.values()]}


@router.post("/connectors", status_code=201)
async def create_connector(body: ConnectorCreate, ctx: Context = Depends(context("connectors"))):
    await enforce_limit(ctx.db, ctx.tenant_id, "connectors")
    try:
        cls = get_connector_class(body.type)
        cls.validate(body.config, body.secrets)
    except KeyError:
        raise HTTPException(status_code=422, detail=f"Unknown connector type '{body.type}'.")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    _check_urls(cls, body.config)
    c = ConnectorConfig(tenant_id=ctx.tenant_id, type=body.type, name=body.name, config=body.config,
                        secrets_encrypted=secretbox.encrypt(body.secrets), secret_fields=sorted(body.secrets),
                        acl_groups=body.acl_groups, sync_interval_minutes=body.sync_interval_minutes,
                        withdraw_missing=body.withdraw_missing)
    ctx.db.add(c)
    await ctx.db.commit()
    return _view(c)


@router.get("/connectors")
async def list_connectors(ctx: Context = Depends(context("connectors"))):
    rows = (await ctx.db.execute(select(ConnectorConfig).where(ConnectorConfig.tenant_id == ctx.tenant_id)
                                 .order_by(ConnectorConfig.created_at))).scalars()
    return {"connectors": [_view(c) for c in rows]}


@router.get("/connectors/{connector_id}")
async def get_connector(connector_id: uuid.UUID, ctx: Context = Depends(context("connectors"))):
    return _view(await _get(ctx, connector_id))


@router.delete("/connectors/{connector_id}")
async def delete_connector(connector_id: uuid.UUID, ctx: Context = Depends(context("connectors"))):
    """Remove the connector. Its documents stay published; withdraw them with DELETE /v1/documents/{id}."""
    c = await _get(ctx, connector_id)
    await ctx.db.delete(c)
    await ctx.db.commit()
    return {"deleted": str(connector_id)}


@router.post("/connectors/{connector_id}/test",
             dependencies=[Depends(rate_limit("ingest", "RATE_LIMIT_INGEST_PER_MINUTE"))])
async def test_connector(connector_id: uuid.UUID, ctx: Context = Depends(context("connectors"))):
    """Check the credentials by reading one document. Nothing is ingested."""
    c = await _get(ctx, connector_id)
    connector = sync.build_connector(c)
    try:
        return await connector.check()
    except ConnectorError as e:
        return {"ok": False, "error": str(e)}
    finally:
        await connector.aclose()


@router.post("/connectors/{connector_id}/sync", status_code=202,
             dependencies=[Depends(rate_limit("ingest", "RATE_LIMIT_INGEST_PER_MINUTE"))])
async def sync_connector(connector_id: uuid.UUID, background: BackgroundTasks,
                         ctx: Context = Depends(context("ingest"))):
    c = await _get(ctx, connector_id)
    if not c.is_active:
        raise HTTPException(status_code=409, detail="Connector is disabled.")
    job = await sync.start_connector_job(ctx.db, ctx.tenant_id, c)
    background.add_task(sync.run_connector_sync, job.id, ctx.tenant_id, c.id)
    return {"job_id": str(job.id), "status": "pending", "connector_id": str(c.id)}
