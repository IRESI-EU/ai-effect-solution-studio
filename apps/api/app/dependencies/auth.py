from datetime import UTC, datetime, timedelta
from typing import Callable

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_session_token
from app.db import get_db
from app.models.user import User, UserSession


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# What a personal access token may do: the run API for scripts. Everything else
# (administration, publishing, account changes, Design with AI) needs a signed-in session.
TOKEN_PREFIX = "aie_"
TOKEN_ROUTES = {
    ("GET", "/auth/me"),
    ("GET", "/services"),
    ("GET", "/services/{service_id}"),
    ("GET", "/solutions"),
    ("GET", "/solutions/{solution_id}"),
    ("POST", "/solutions/{solution_id}/runs"),
    ("GET", "/runs"),
    ("GET", "/runs/compare"),
    ("GET", "/runs/{workflow_id}"),
    ("GET", "/runs/{workflow_id}/record"),
    ("GET", "/runs/{workflow_id}/results"),
    ("GET", "/runs/{workflow_id}/results.zip"),
    ("POST", "/runs/{workflow_id}/run-again"),
    ("GET", "/solutions/{solution_id}/bundle/check"),
    ("GET", "/solutions/{solution_id}/bundle"),
    ("GET", "/solutions/{solution_id}/bundle/kubernetes"),
    ("GET", "/solutions/{solution_id}/bundle/cloud-init"),
    ("GET", "/showcases"),
}


def _user_from_access_token(request: Request, raw_token: str, db: Session) -> User:
    from app.models.access_token import AccessToken

    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="The access token is not valid, has expired or was revoked.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not settings.access_tokens_enabled or not raw_token.startswith(TOKEN_PREFIX):
        raise unauthorized
    token = (
        db.query(AccessToken)
        .filter(
            AccessToken.token_hash == hash_session_token(raw_token),
            AccessToken.revoked_at.is_(None),
            AccessToken.expires_at > utc_now(),
        )
        .first()
    )
    if not token or token.user.status != "active":
        raise unauthorized
    route = request.scope.get("route")
    if (request.method, getattr(route, "path", "")) not in TOKEN_ROUTES:
        raise HTTPException(
            status_code=403,
            detail="Access tokens can only be used for the run API. Sign in on the website for this action.",
        )
    if token.last_used_at is None or token.last_used_at < utc_now() - timedelta(minutes=5):
        token.last_used_at = utc_now()
        db.commit()
    request.state.access_token_id = token.id
    return token.user


def get_optional_user(
    request: Request,
    session_token: str | None = Cookie(default=None, alias=settings.session_cookie_name),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User | None:
    if authorization:
        scheme, _, credentials = authorization.partition(" ")
        if scheme.lower() == "bearer" and credentials.strip():
            return _user_from_access_token(request, credentials.strip(), db)
    if not session_token:
        return None
    token_hash = hash_session_token(session_token)
    session = (
        db.query(UserSession)
        .filter(UserSession.token_hash == token_hash, UserSession.expires_at > utc_now())
        .first()
    )
    if not session or session.user.status != "active":
        return None
    if session.last_seen_at < utc_now() - timedelta(minutes=5):
        session.last_seen_at = utc_now()
        db.commit()
    return session.user


def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user


def require_roles(*roles: str) -> Callable:
    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="You do not have permission for this action")
        return user

    return dependency


require_admin = require_roles("platform_admin")
require_service_publisher = require_roles("platform_admin", "node_manager")


def can_manage_owned_record(user: User, owner_user_id: str | None) -> bool:
    return user.role == "platform_admin" or (owner_user_id is not None and owner_user_id == user.id)


def can_manage_service(user: User, owner_node: str | None) -> bool:
    if user.role == "platform_admin":
        return True
    return user.role == "node_manager" and owner_node is not None and owner_node == user.node
