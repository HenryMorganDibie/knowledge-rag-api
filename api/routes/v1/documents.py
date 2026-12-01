"""
Document ingestion API: push content directly (JSON) or upload files
(PDF, DOCX, HTML, Markdown, text). Re-sending a document with the same
external_id publishes a new revision atomically and triggers drift detection.
"""

import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import func, select

from api.routes.v1.schemas import DocumentIn, parse_group_field
from core.auth import Context, context
from core.config import settings
from core.models import DocumentChunk, DocumentRevision, DocumentSource
from core.security import rate_limit
from ingestion.parsers import UnsupportedDocument, detect_format, markdown_to_html, parse_document
from ingestion.pipeline import delete_document, ingest_document
from storage.s3_client import compute_fingerprint
from drift.webhooks import dispatch_pending

router = APIRouter()
_ingest_limit = Depends(rate_limit("ingest", "RATE_LIMIT_INGEST_PER_MINUTE"))


def _after_publish(result: dict, background: BackgroundTasks, ctx: Context) -> dict:
    """Send any webhook deliveries the publish queued (they are already safely in the outbox)."""
    if any(d.get("webhooks_queued") for d in result.get("drift") or []):
        background.add_task(dispatch_pending, ctx.tenant_id)
    return result


async def _registry_id(ctx: Context, key: Optional[str]) -> Optional[uuid.UUID]:
    if not key:
        return None
    from core.models import Source
    found = (await ctx.db.execute(select(Source.id).where(Source.tenant_id == ctx.tenant_id, Source.key == key))
             ).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=422, detail=f"Unknown source '{key}'. Register it with POST /v1/sources.")
    return found


def _to_html(body: DocumentIn) -> str:
    if body.content_format == "html":
        return body.content
    if body.content_format == "markdown":
        return markdown_to_html(body.content)
    return parse_document(body.content.encode("utf-8"), "text").html


@router.post("/documents", status_code=201, dependencies=[_ingest_limit])
async def put_document(body: DocumentIn, background: BackgroundTasks, ctx: Context = Depends(context("ingest"))):
    """Create or revise a document from JSON content, optionally attributed to a registered source."""
    raw = body.content.encode("utf-8")
    registry_id = await _registry_id(ctx, body.source)
    result = await ingest_document(
        db=ctx.db, tenant_id=ctx.tenant_id, source_type="api", external_id=body.external_id, title=body.title,
        html_content=_to_html(body), raw_bytes=raw, url=body.url, category_path=None,
        acl_groups=body.acl_groups, fingerprint=compute_fingerprint(raw), metadata=body.metadata,
        raw_filename=f"content.{ {'html': 'html', 'markdown': 'md', 'text': 'txt'}[body.content_format] }",
        registry_source_id=registry_id, effective_from=body.effective_from, effective_to=body.effective_to,
        supersedes=body.supersedes,
    )
    return _after_publish(result, background, ctx)


@router.post("/documents/upload", status_code=201, dependencies=[_ingest_limit])
async def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(..., description="PDF, DOCX, HTML, Markdown or text file."),
    external_id: Optional[str] = Form(default=None, max_length=512,
                                      description="Defaults to 'upload:<filename>', so re-uploading revises it."),
    title: Optional[str] = Form(default=None, max_length=500),
    acl_groups: Optional[str] = Form(default=None, description="Comma-separated groups. Empty = whole tenant."),
    url: Optional[str] = Form(default=None, max_length=2048),
    source: Optional[str] = Form(default=None, max_length=64, description="Key of a registered source."),
    supersedes: Optional[str] = Form(default=None, description="Comma-separated external_ids this file replaces."),
    ctx: Context = Depends(context("ingest")),
):
    data = await file.read(settings.MAX_UPLOAD_BYTES + 1)
    if len(data) > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.MAX_UPLOAD_BYTES} bytes.")
    if not data:
        raise HTTPException(status_code=422, detail="The uploaded file is empty.")
    try:
        groups = parse_group_field(acl_groups)
        fmt = detect_format(file.filename, file.content_type)
        parsed = parse_document(data, fmt, file.filename)
    except UnsupportedDocument as e:
        raise HTTPException(status_code=415, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="url must be http(s)")
    filename = (file.filename or "document").rsplit("/", 1)[-1][:200]
    result = await ingest_document(
        db=ctx.db, tenant_id=ctx.tenant_id, source_type="upload", external_id=external_id or f"upload:{filename}",
        title=title or parsed.title or filename, html_content=parsed.html, raw_bytes=data, url=url,
        category_path=None, acl_groups=groups, fingerprint=compute_fingerprint(data),
        metadata={"format": parsed.format, "filename": filename, "page_count": parsed.page_count},
        raw_filename=filename, registry_source_id=await _registry_id(ctx, source),
        supersedes=[x.strip() for x in (supersedes or "").split(",") if x.strip()],
        provenance={"content_type": file.content_type, "transforms": [f"parse-{parsed.format}"]},
    )
    return _after_publish(result, background, ctx)


def _source_dict(s: DocumentSource, chunk_count: int = None, revision_number: int = None) -> dict:
    return {
        "id": str(s.id), "external_id": s.external_id, "title": s.title, "source_type": s.source_type,
        "url": s.url, "acl_groups": s.acl_groups or [], "is_active": s.is_active,
        "fingerprint": s.content_fingerprint, "metadata": s.metadata_ or {},
        "last_ingested_at": s.last_ingested_at.isoformat() if s.last_ingested_at else None,
        "chunk_count": chunk_count, "current_revision": revision_number,
        "effective_from": s.effective_from.isoformat() if s.effective_from else None,
        "effective_to": s.effective_to.isoformat() if s.effective_to else None,
        "supersedes": list(s.supersedes or []),
        "registry_source_id": str(s.registry_source_id) if s.registry_source_id else None,
    }


@router.get("/documents")
async def list_documents(
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    include_withdrawn: bool = False, ctx: Context = Depends(context("ingest")),
):
    chunks = (select(DocumentChunk.source_id, func.count().label("n"))
              .where(DocumentChunk.tenant_id == ctx.tenant_id).group_by(DocumentChunk.source_id).subquery())
    revs = (select(DocumentRevision.source_id, func.max(DocumentRevision.revision_number).label("rev"))
            .where(DocumentRevision.tenant_id == ctx.tenant_id).group_by(DocumentRevision.source_id).subquery())
    stmt = (select(DocumentSource, chunks.c.n, revs.c.rev)
            .outerjoin(chunks, chunks.c.source_id == DocumentSource.id)
            .outerjoin(revs, revs.c.source_id == DocumentSource.id)
            .where(DocumentSource.tenant_id == ctx.tenant_id))
    if not include_withdrawn:
        stmt = stmt.where(DocumentSource.is_active.is_(True))
    rows = (await ctx.db.execute(stmt.order_by(DocumentSource.last_ingested_at.desc()).limit(limit).offset(offset))).all()
    return {"documents": [_source_dict(s, n or 0, rev) for s, n, rev in rows], "limit": limit, "offset": offset}


@router.get("/documents/{document_id}")
async def get_document(document_id: uuid.UUID, ctx: Context = Depends(context("ingest"))):
    source = (await ctx.db.execute(select(DocumentSource).where(
        DocumentSource.tenant_id == ctx.tenant_id, DocumentSource.id == document_id))).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    revisions = (await ctx.db.execute(select(DocumentRevision).where(DocumentRevision.source_id == source.id)
                                      .order_by(DocumentRevision.revision_number.desc()))).scalars().all()
    chunks = (await ctx.db.execute(select(DocumentChunk).where(DocumentChunk.source_id == source.id)
                                   .order_by(DocumentChunk.chunk_index))).scalars().all()
    out = _source_dict(source, len(chunks), revisions[0].revision_number if revisions else None)
    out["revisions"] = [{
        "id": str(r.id), "revision_number": r.revision_number, "fingerprint": r.content_fingerprint,
        "ingested_at": r.ingested_at.isoformat() if r.ingested_at else None, "chunk_count": r.chunk_count,
        "change_summary": r.change_summary,
    } for r in revisions]
    out["chunks"] = [{
        "chunk_id": str(c.id), "chunk_index": c.chunk_index, "chunk_type": c.chunk_type,
        "section_path": c.section_path, "heading": c.heading, "content": c.content,
        "content_hash": c.content_hash, "page": (c.metadata_ or {}).get("page"),
    } for c in chunks]
    return out


@router.delete("/documents/{document_id}")
async def withdraw_document(document_id: uuid.UUID, background: BackgroundTasks,
                            ctx: Context = Depends(context("ingest"))):
    """Withdraw a document from retrieval. Receipts that cited it are marked stale."""
    result = await delete_document(ctx.db, ctx.tenant_id, document_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return _after_publish(result, background, ctx)
