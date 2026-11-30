"""Legacy answer route (POST /ask/). Same behaviour as POST /v1/ask."""

from fastapi import APIRouter, Depends

from api.routes.v1.query import _query_limit, run_ask
from api.routes.v1.schemas import QueryRequest
from core.auth import Context, context

router = APIRouter()


@router.post("/", dependencies=[_query_limit])
async def ask(request: QueryRequest, ctx: Context = Depends(context("query"))):
    """Grounded answer with citations. Prefer /v1/ask."""
    return await run_ask(request, ctx)
