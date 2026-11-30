"""Feedback API: thumbs up/down and failure category capture."""

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from core.auth import Context, context
from core.models import FeedbackLog, utcnow
from core.security import rate_limit

router = APIRouter()


class FeedbackRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    answer: Optional[str] = Field(default=None, max_length=8000)
    rating: Literal["positive", "negative"]
    failure_category: Optional[Literal[
        "wrong_answer", "missing_citation", "stale_content", "irrelevant_chunks", "other"
    ]] = None
    comment: Optional[str] = Field(default=None, max_length=2000)
    chunk_ids: Optional[List[str]] = Field(default=None, max_length=50)
    receipt_id: Optional[str] = Field(default=None, max_length=40)
    user_id: Optional[str] = Field(default=None, max_length=256)


@router.post("/", dependencies=[Depends(rate_limit("query", "RATE_LIMIT_QUERY_PER_MINUTE"))])
async def submit_feedback(request: FeedbackRequest, ctx: Context = Depends(context("feedback"))):
    """
    Record thumbs up/down feedback with an optional failure category and receipt.
    Requires the 'feedback' scope: feedback persists query text, so it is
    accepted only from the tenant's backend, not from anonymous browsers.
    """
    log = FeedbackLog(
        tenant_id=ctx.tenant_id, query=request.query, answer=request.answer, rating=request.rating,
        failure_category=request.failure_category, comment=request.comment, chunk_ids=request.chunk_ids or [],
        receipt_id=request.receipt_id, user_id=request.user_id, created_at=utcnow(),
    )
    ctx.db.add(log)
    await ctx.db.commit()
    return {"status": "recorded", "feedback_id": str(log.id)}
