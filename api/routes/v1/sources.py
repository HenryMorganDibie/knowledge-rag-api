"""
Source registry (v1): where knowledge comes from, how much it is trusted,
and the ingestion paths that do not start from a customer-uploaded file:
structured records pushed from a system of record, and live web sources
fetched and snapshotted by Probative.
"""

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import func, select

from api.routes.v1.schemas import RecordsIn, SourceIn, SourcePatch
from core.auth import Context, context
from core.models import DocumentSource, Source
from core.netguard import UnsafeURL, check_url_shape
from core.security import rate_limit
from drift.webhooks import dispatch_pending
from provenance.lineage import evidence, receipt_lineage, source_view
from provenance.records import ingest_records
from provenance.web import MAX_URLS, refresh_web_source

router = APIRouter()
_ingest_limit = Depends(rate_limit("ingest", "RATE_LIMIT_INGEST_PER_MINUTE"))


def _validate_config(kind: str, config: dict) -> dict:
    config = dict(config or {})
    if kind == "web":
        urls = config.get("urls") or []
        if not isinstance(urls, list) or not urls or len(urls) > MAX_URLS:
            raise HTTPException(422, f"web sources need config.urls: a list of 1 to {MAX_URLS} https URLs")
        allowed = config.get("allowed_hosts") or None
        for u in urls:
            try:
                check_url_shape(str(u), allowed_host_suffixes=allowed)
            except UnsafeURL as e:
                raise HTTPException(422, f"{u}: {e}")
        ttl = config.get("ttl_seconds", 86400)
        if not isinstance(ttl, int) or not 60 <= ttl <= 30 * 86400:
            raise HTTPException(422, "config.ttl_seconds must be an integer between 60 and 2592000")
        config["live"] = bool(config.get("live", False))
    return config


async def _get(ctx: Context, key: str) -> Source:
    source = (await ctx.db.execute(select(Source).where(Source.tenant_id == ctx.tenant_id, Source.key == key))
              ).scalar_one_or_none()
    if source is None:
        raise HTTPException(404, f"No source with key '{key}'.")
    return source


async def _with_counts(ctx: Context, source: Source) -> dict:
    count = (await ctx.db.execute(select(func.count()).select_from(DocumentSource).where(
        DocumentSource.tenant_id == ctx.tenant_id, DocumentSource.registry_source_id == source.id,
        DocumentSource.is_active.is_(True)))).scalar_one()
    return {**source_view(source), "config": source.config or {}, "acl_groups": source.acl_groups or [],
            "documents": count, "last_refresh_error": source.last_refresh_error}


@router.post("/sources", status_code=201)
async def create_source(body: SourceIn, ctx: Context = Depends(context("ingest"))):
    """Register a source of knowledge with its authority, jurisdiction and licence."""
    exists = (await ctx.db.execute(select(Source.id).where(Source.tenant_id == ctx.tenant_id, Source.key == body.key))
              ).scalar_one_or_none()
    if exists:
        raise HTTPException(409, f"A source with key '{body.key}' already exists.")
    source = Source(tenant_id=ctx.tenant_id, **{**body.model_dump(), "config": _validate_config(body.kind, body.config)})
    ctx.db.add(source)
    await ctx.db.commit()
    return await _with_counts(ctx, source)


@router.get("/sources")
async def list_sources(ctx: Context = Depends(context("ingest"))):
    rows = (await ctx.db.execute(select(Source).where(Source.tenant_id == ctx.tenant_id).order_by(
        Source.authority.desc(), Source.key))).scalars().all()
    return {"sources": [await _with_counts(ctx, s) for s in rows]}


@router.get("/sources/{key}")
async def get_source(key: str, ctx: Context = Depends(context("ingest"))):
    return await _with_counts(ctx, await _get(ctx, key))


@router.patch("/sources/{key}")
async def update_source(key: str, body: SourcePatch, ctx: Context = Depends(context("ingest"))):
    """Change a source's authority or metadata. New authority applies to the next reconciliation."""
    source = await _get(ctx, key)
    changes = body.model_dump(exclude_unset=True)
    if "config" in changes:
        changes["config"] = _validate_config(source.kind, changes["config"])
    for k, v in changes.items():
        setattr(source, k, v)
    await ctx.db.commit()
    return await _with_counts(ctx, source)


@router.get("/sources/{key}/documents")
async def source_documents(key: str, ctx: Context = Depends(context("ingest"))):
    source = await _get(ctx, key)
    rows = (await ctx.db.execute(select(DocumentSource).where(
        DocumentSource.tenant_id == ctx.tenant_id, DocumentSource.registry_source_id == source.id,
        DocumentSource.is_active.is_(True)).order_by(DocumentSource.last_ingested_at.desc()).limit(500))).scalars().all()
    from provenance.lineage import document_view
    return {"source": key, "documents": [document_view(d) for d in rows]}


@router.post("/sources/{key}/records", dependencies=[_ingest_limit])
async def push_records(key: str, body: RecordsIn, background: BackgroundTasks,
                       ctx: Context = Depends(context("ingest"))):
    """
    Ingest structured records (rows from a CRM, register, catalogue or fee
    schedule). Each record becomes a citable document whose fields are matched
    individually against the claims that cite it. Unchanged records are skipped;
    changed ones publish a new revision and trigger drift detection.
    """
    source = await _get(ctx, key)
    if source.kind != "records":
        raise HTTPException(409, f"Source '{key}' is of kind '{source.kind}'; records need a 'records' source.")
    result = await ingest_records(ctx.db, ctx.tenant_id, source, [r.model_dump() for r in body.records],
                                  mode=body.mode, upstream_version=body.upstream_version)
    drift = [d for r in result["records"] for d in r["drift"]] + [d for w in result["withdrawn_records"] for d in w["drift"]]
    if any(d.get("webhooks_queued") for d in drift):
        background.add_task(dispatch_pending, ctx.tenant_id)
    return result


@router.post("/sources/{key}/refresh", dependencies=[_ingest_limit])
async def refresh_source(key: str, ctx: Context = Depends(context("ingest"))):
    """Fetch every URL of a web source now and snapshot whatever changed."""
    source = await _get(ctx, key)
    if source.kind != "web":
        raise HTTPException(409, f"Only web sources can be refreshed; '{key}' is '{source.kind}'.")
    return await refresh_web_source(ctx.db, ctx.tenant_id, source)


@router.get("/receipts/{receipt_id}/lineage")
async def lineage(receipt_id: str, ctx: Context = Depends(context("receipts"))):
    """Every cited passage traced back through revision, document and registry source to its upstream origin."""
    out = await receipt_lineage(ctx.db, ctx.tenant_id, receipt_id)
    if out is None:
        raise HTTPException(404, "Receipt not found.")
    return out


@router.get("/evidence/{chunk_id}")
async def get_evidence(chunk_id: uuid.UUID, ctx: Context = Depends(context("query"))):
    """One passage of current evidence with its full provenance chain. ACL-restricted passages need the
    'ingest' scope."""
    out = await evidence(ctx.db, ctx.tenant_id, chunk_id)
    if out is None:
        raise HTTPException(404, "Passage not found.")
    if out["acl_groups"] and not ctx.principal.has("ingest"):
        groups = set(ctx.principal.resolve_groups(None))
        if not groups & set(out["acl_groups"]):
            raise HTTPException(404, "Passage not found.")
    return out
