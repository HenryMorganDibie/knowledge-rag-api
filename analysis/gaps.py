"""
Coverage gaps: what people ask that the knowledge base cannot answer.

Built from receipts (abstentions and partially verified answers, grouped by
query hash) and negative feedback (grouped by failure category). Query text
appears only for tenants that retain content; otherwise questions are
counted by hash, which still shows how often the same unanswered question recurs.
"""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import AnswerReceipt, FeedbackLog


async def coverage_gaps(db: AsyncSession, tenant_id: uuid.UUID, since: Optional[datetime] = None, limit: int = 25) -> dict:
    base = [AnswerReceipt.tenant_id == tenant_id]
    if since:
        base.append(AnswerReceipt.issued_at >= since)

    totals = dict((await db.execute(
        select(AnswerReceipt.verification_status, func.count()).where(*base)
        .group_by(AnswerReceipt.verification_status))).all())
    answered = sum(totals.values()) or 0

    unanswered = (await db.execute(
        select(AnswerReceipt.query_sha256, func.count().label("n"), func.max(AnswerReceipt.issued_at).label("last"),
               func.max(AnswerReceipt.query_text).label("sample"))
        .where(*base, AnswerReceipt.verification_status == "abstained")
        .group_by(AnswerReceipt.query_sha256).order_by(func.count().desc()).limit(limit))).all()

    partial = (await db.execute(
        select(AnswerReceipt.query_sha256, func.count().label("n"), func.max(AnswerReceipt.query_text).label("sample"))
        .where(*base, AnswerReceipt.verification_status.in_(["partial", "unverified"]))
        .group_by(AnswerReceipt.query_sha256).order_by(func.count().desc()).limit(limit))).all()

    fb_filter = [FeedbackLog.tenant_id == tenant_id, FeedbackLog.rating == "negative"]
    if since:
        fb_filter.append(FeedbackLog.created_at >= since)
    feedback = (await db.execute(
        select(FeedbackLog.failure_category, func.count()).where(*fb_filter)
        .group_by(FeedbackLog.failure_category))).all()

    return {
        "since": since.isoformat() if since else None,
        "answers_total": answered,
        "by_verification_status": totals,
        "abstention_rate": round(totals.get("abstained", 0) / answered, 4) if answered else None,
        "unanswered_questions": [{"query_sha256": r.query_sha256, "times_asked": r.n,
                                  "last_asked": r.last.isoformat() if r.last else None, "query": r.sample}
                                 for r in unanswered],
        "partially_supported_questions": [{"query_sha256": r.query_sha256, "times_asked": r.n, "query": r.sample}
                                          for r in partial],
        "negative_feedback": {(k or "uncategorised"): v for k, v in feedback},
    }
