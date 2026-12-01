"""Retrieval and grounded answers (v1)."""

from fastapi import APIRouter, BackgroundTasks, Depends

from api.routes.v1.schemas import AskRequest, RetrieveRequest
from core.auth import Context, context
from core.config import settings
from billing.service import check_answer_quota, record_answer, report_usage
from provenance.web import refresh_due
from core.security import rate_limit
from orchestrator.answer_engine import answer
from receipts.service import issue_receipt
from retrieval.hybrid_retriever import retrieve

router = APIRouter()
_query_limit = Depends(rate_limit("query", "RATE_LIMIT_QUERY_PER_MINUTE"))


async def run_retrieve(body: RetrieveRequest, ctx: Context) -> dict:
    groups = ctx.principal.resolve_groups(body.acl_groups)
    result = await retrieve(db=ctx.db, query=body.query, acl_groups=groups, top_k=body.top_k,
                            diagnostics=body.diagnostics, tenant_id=ctx.tenant_id,
                            source_keys=getattr(body, "sources", None), as_of=getattr(body, "as_of", None))
    if body.diagnostics:
        result["diagnostics"]["acl_groups_applied"] = groups
    return result


async def run_ask(body: AskRequest, ctx: Context) -> dict:
    """Answer, verify and issue a signed receipt (abstentions get receipts too)."""
    groups = ctx.principal.resolve_groups(body.acl_groups)
    await check_answer_quota(ctx.db, ctx.tenant_id)
    sources = getattr(body, "sources", None)
    live = []
    if getattr(body, "refresh_live", True):
        live = await refresh_due(ctx.db, ctx.tenant_id, sources, budget_seconds=settings.LIVE_REFRESH_BUDGET_SECONDS)
    result = await answer(ctx.db, body.query, acl_groups=groups, top_k=body.top_k, tenant_id=ctx.tenant_id,
                          verification_mode=getattr(body, "verification", None), source_keys=sources,
                          as_of=getattr(body, "as_of", None), reconcile_mode=getattr(body, "reconcile", "auto"))
    if live:
        result["live_refresh"] = live
    result["receipt"] = await issue_receipt(ctx.db, ctx.principal, body.query, result, groups)
    if not result["abstained"]:
        await record_answer(ctx.db, ctx.tenant_id, result["receipt"]["id"])   # abstentions are never billed
    result.pop("context", None)
    return result


@router.post("/retrieve", dependencies=[_query_limit])
async def retrieve_endpoint(body: RetrieveRequest, ctx: Context = Depends(context("query"))):
    """Hybrid retrieval (vector + full-text, RRF, optional rerank), tenant and ACL scoped."""
    return await run_retrieve(body, ctx)


@router.post("/ask", dependencies=[_query_limit])
async def ask_endpoint(body: AskRequest, background: BackgroundTasks, ctx: Context = Depends(context("query"))):
    """
    Grounded answer with an inline citation after every sentence. Every claim is
    verified against the passage it cites; the response carries the verdicts and
    a signed receipt that pins the exact document revisions relied on.
    """
    result = await run_ask(body, ctx)
    if not result["abstained"]:
        background.add_task(report_usage, ctx.tenant_id)
    return result
