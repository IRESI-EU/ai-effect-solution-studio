from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import Boolean, Column, DateTime, Integer, String
from sqlalchemy.orm import Session

from app.db import Base


class DesignAIUsage(Base):
    """One row per Design with AI request, for the daily limit and cost tracking."""

    __tablename__ = "design_ai_usage"

    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    user_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, index=True, default=lambda: datetime.now(timezone.utc))
    provider = Column(String, nullable=False)
    model = Column(String, nullable=False)
    attempts = Column(Integer, nullable=False, default=1)
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    valid = Column(Boolean, nullable=False, default=False)


def requests_last_24h(db: Session, user_id: str) -> int:
    since = datetime.now(timezone.utc) - timedelta(days=1)
    return db.query(DesignAIUsage).filter(DesignAIUsage.user_id == user_id, DesignAIUsage.created_at >= since).count()


class AIAllowanceRequest(Base):
    """A person asking for more AI requests once their total allowance is used up.

    An approved request adds ``amount`` to that person's allowance; administrators
    can also grant extra requests directly (recorded as an approved request).
    """

    __tablename__ = "ai_allowance_requests"

    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    user_id = Column(String, nullable=False, index=True)
    reason = Column(String, nullable=False, default="")
    status = Column(String, nullable=False, default="pending", index=True)  # pending | approved | declined
    amount = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decided_by_user_id = Column(String, nullable=True)


def requests_total(db: Session, user_id: str) -> int:
    return db.query(DesignAIUsage).filter(DesignAIUsage.user_id == user_id).count()


def granted_extra(db: Session, user_id: str) -> int:
    from sqlalchemy import func

    total = (
        db.query(func.coalesce(func.sum(AIAllowanceRequest.amount), 0))
        .filter(AIAllowanceRequest.user_id == user_id, AIAllowanceRequest.status == "approved")
        .scalar()
    )
    return int(total or 0)


def allowance(db: Session, user_id: str, base: int) -> dict:
    """Total AI allowance for one person. ``base`` 0 means no total limit."""
    used = requests_total(db, user_id)
    pending = (
        db.query(AIAllowanceRequest)
        .filter(AIAllowanceRequest.user_id == user_id, AIAllowanceRequest.status == "pending")
        .first()
    )
    if base <= 0:
        return {"total_limit": None, "used_total": used, "remaining_total": None, "request_pending": False}
    limit = base + granted_extra(db, user_id)
    return {
        "total_limit": limit,
        "used_total": used,
        "remaining_total": max(0, limit - used),
        "request_pending": pending is not None,
    }
