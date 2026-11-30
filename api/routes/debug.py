"""
Debug endpoint: full retrieval trace (vector scores, full-text ranks, RRF,
rerank) for diagnosing why a passage was or was not retrieved.
"""

from fastapi import APIRouter, Depends

from api.routes.v1.query import _query_limit
from api.routes.v1.schemas import QueryRequest
from core.auth import Context, context
from retrieval.hybrid_retriever import retrieve

router = APIRouter()


@router.post("/trace", dependencies=[_query_limit])
async def debug_trace(request: QueryRequest, ctx: Context = Depends(context("debug"))):
    """Full retrieval trace with all intermediate scores (requires the 'debug' scope)."""
    groups = ctx.principal.resolve_groups(request.acl_groups)
    result = await retrieve(db=ctx.db, query=request.query, acl_groups=groups, top_k=request.top_k,
                            diagnostics=True, tenant_id=ctx.tenant_id)
    return {"query": request.query, "acl_groups_applied": groups, "retrieval_result": result}
