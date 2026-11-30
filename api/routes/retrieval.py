"""Legacy retrieval route (POST /retrieve/). Same behaviour as POST /v1/retrieve."""

from fastapi import APIRouter, Depends

from api.routes.v1.query import _query_limit, run_retrieve
from api.routes.v1.schemas import RetrieveRequest
from core.auth import Context, context

router = APIRouter()


@router.post("/", dependencies=[_query_limit])
async def retrieval_endpoint(request: RetrieveRequest, ctx: Context = Depends(context("query"))):
    """Hybrid retrieval: vector + full-text merged with RRF, tenant and ACL scoped. Prefer /v1/retrieve."""
    return await run_retrieve(request, ctx)
