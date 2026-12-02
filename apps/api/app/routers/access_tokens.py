"""Personal access tokens: create, list and revoke your own (signed-in session only)."""

from __future__ import annotations

import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_session_token
from app.db import get_db
from app.dependencies.auth import TOKEN_PREFIX, get_current_user, utc_now
from app.models.access_token import AccessToken
from app.models.user import User
from app.services.audit import record_audit_event

router = APIRouter(tags=["access tokens"])


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    expires_in_days: int = Field(default=90, ge=1)


def _view(token: AccessToken) -> dict:
    return {
        "id": token.id,
        "name": token.name,
        "prefix": token.prefix,
        "created_at": token.created_at.isoformat() + "Z",
        "expires_at": token.expires_at.isoformat() + "Z",
        "last_used_at": token.last_used_at.isoformat() + "Z" if token.last_used_at else None,
    }


def _active(db: Session, user: User):
    return (
        db.query(AccessToken)
        .filter(AccessToken.user_id == user.id, AccessToken.revoked_at.is_(None), AccessToken.expires_at > utc_now())
        .order_by(AccessToken.created_at.desc())
    )


def _require_enabled() -> None:
    if not settings.access_tokens_enabled:
        raise HTTPException(status_code=404, detail="Access tokens are not enabled on this platform.")


@router.get("/auth/tokens")
def list_tokens(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_enabled()
    return {
        "tokens": [_view(t) for t in _active(db, user).all()],
        "max_tokens": settings.access_tokens_max_per_user,
        "max_days": settings.access_tokens_max_days,
    }


@router.post("/auth/tokens", status_code=201)
def create_token(payload: TokenCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_enabled()
    if payload.expires_in_days > settings.access_tokens_max_days:
        raise HTTPException(status_code=422, detail=f"A token can last at most {settings.access_tokens_max_days} days.")
    if _active(db, user).count() >= settings.access_tokens_max_per_user:
        raise HTTPException(status_code=409, detail=f"You already have {settings.access_tokens_max_per_user} tokens. Revoke one you no longer use first.")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = AccessToken(
        user_id=user.id,
        name=payload.name.strip(),
        token_hash=hash_session_token(raw),
        prefix=raw[:12],
        expires_at=utc_now() + timedelta(days=payload.expires_in_days),
    )
    db.add(token)
    db.flush()
    record_audit_event(db, user, "access_token.created", "access_token", token.id, {"name": token.name, "expires_in_days": payload.expires_in_days})
    db.commit()
    return {**_view(token), "token": raw}


@router.delete("/auth/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _require_enabled()
    token = db.query(AccessToken).filter(AccessToken.id == token_id, AccessToken.user_id == user.id).first()
    if token is None or token.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Token not found")
    token.revoked_at = utc_now()
    record_audit_event(db, user, "access_token.revoked", "access_token", token.id, {"name": token.name})
    db.commit()
