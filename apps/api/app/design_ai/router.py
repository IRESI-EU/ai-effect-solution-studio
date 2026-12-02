from typing import Annotated, Literal

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db import get_db
from app.dependencies.auth import get_current_user, require_admin, require_service_publisher
from app.design_ai.catalogue import build_catalogue
from app.design_ai.composer import compose
from app.design_ai.onboarding import assist
from app.design_ai.providers import ModelError, get_model
from app.design_ai.usage import AIAllowanceRequest, DesignAIUsage, allowance, requests_last_24h
from app.services.audit import record_audit_event
from app.models.user import User

router = APIRouter(tags=["design-ai"])


def check_ai_limits(db: Session, user: User) -> None:
    """Refuse the request when today's limit or the person's total allowance is used up."""
    if requests_last_24h(db, user.id) >= settings.design_ai_daily_requests_per_user:
        raise HTTPException(status_code=429, detail="You have reached today's AI limit. Please try again tomorrow.")
    status = allowance(db, user.id, settings.design_ai_total_requests_per_user)
    if status["remaining_total"] == 0:
        raise HTTPException(status_code=429, detail={
            "code": "allowance_exhausted",
            "message": f"You have used your AI allowance of {status['total_limit']} requests. "
                       + ("Your request for more is waiting for an administrator." if status["request_pending"]
                          else "You can ask an administrator for more."),
            **status,
        })


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ComposeRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
    current: dict | None = None  # current canvas: {"steps": [...], "connections": [...]}


@router.get("/design-ai/status")
def design_ai_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    used = requests_last_24h(db, user.id)
    return {
        "enabled": settings.design_ai_enabled,
        "provider": settings.design_ai_provider,
        "model": get_model().model,
        "daily_limit": settings.design_ai_daily_requests_per_user,
        "used_last_24h": used,
        # The onboarding helper needs a real model; the offline composer cannot write text.
        "onboarding_helper": settings.design_ai_enabled and settings.design_ai_provider == "openai",
        **allowance(db, user.id, settings.design_ai_total_requests_per_user),
    }


@router.post("/design-ai/compose")
def design_ai_compose(payload: ComposeRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not settings.design_ai_enabled:
        raise HTTPException(status_code=503, detail="Design with AI is switched off on this platform.")
    if not payload.messages or payload.messages[-1].role != "user":
        raise HTTPException(status_code=422, detail="The last message must come from the user.")
    check_ai_limits(db, user)

    model = get_model()
    cards = build_catalogue(db)
    try:
        result = compose(model, cards, [m.model_dump() for m in payload.messages], payload.current)
    except ModelError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    db.add(DesignAIUsage(
        user_id=user.id, provider=model.name, model=model.model, attempts=result.attempts,
        prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens, valid=not result.errors,
    ))
    db.commit()

    return {
        "reply": result.reply,
        "clarifying_question": result.clarifying_question,
        "workflow": result.workflow,
        "valid": not result.errors and result.workflow is not None,
        "errors": result.errors,
        "attempts": result.attempts,
        "provider": model.name,
        "model": model.model,
    }


class OnboardingRequest(BaseModel):
    task: Literal["draft", "explain", "ask"]
    # Only the text the person chose to send. Keys are short labels such as "notes" or "check".
    fields: dict[Annotated[str, Field(max_length=40)], Annotated[str, Field(max_length=20000)]] = Field(default_factory=dict, max_length=12)


@router.post("/design-ai/onboarding")
def onboarding_assist(
    payload: OnboardingRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_service_publisher),
):
    """Add a service helper: draft a description, explain check results, or answer a question."""
    if not (settings.design_ai_enabled and settings.design_ai_provider == "openai"):
        raise HTTPException(status_code=503, detail="The onboarding helper is switched off on this platform.")
    if not any(value.strip() for value in payload.fields.values()):
        raise HTTPException(status_code=422, detail="Nothing was sent to the helper.")
    check_ai_limits(db, user)

    model = get_model()
    try:
        result = assist(model, payload.task, payload.fields)
    except ModelError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    db.add(DesignAIUsage(
        user_id=user.id, provider=f"{model.name}:onboarding", model=model.model, attempts=1,
        prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens, valid=True,
    ))
    db.commit()
    return {"task": payload.task, "result": result.data, "removed_secrets": result.removed, "model": model.model}


# ----------------------------------------------------------------- allowance requests

class AllowanceRequestBody(BaseModel):
    reason: str = Field(default="", max_length=500)


def _request_view(request: AIAllowanceRequest, db: Session) -> dict:
    person = db.get(User, request.user_id)
    return {
        "id": request.id,
        "user_id": request.user_id,
        "user_name": person.display_name if person else None,
        "user_email": person.email if person else None,
        "reason": request.reason,
        "status": request.status,
        "amount": request.amount,
        "created_at": request.created_at,
        "decided_at": request.decided_at,
        **allowance(db, request.user_id, settings.design_ai_total_requests_per_user),
    }


@router.post("/design-ai/allowance-requests", status_code=201)
def request_more_ai(payload: AllowanceRequestBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Ask an administrator for more AI requests (one open request per person)."""
    if settings.design_ai_total_requests_per_user <= 0:
        raise HTTPException(status_code=400, detail="There is no total AI allowance on this platform.")
    existing = db.query(AIAllowanceRequest).filter(
        AIAllowanceRequest.user_id == user.id, AIAllowanceRequest.status == "pending"
    ).first()
    if existing:
        return _request_view(existing, db)
    request = AIAllowanceRequest(user_id=user.id, reason=payload.reason.strip())
    db.add(request)
    record_audit_event(db, user, "ai_allowance.requested", "user", user.id, {"reason": request.reason})
    db.commit()
    db.refresh(request)
    return _request_view(request, db)


@router.get("/admin/ai-allowance-requests")
def list_allowance_requests(
    status: Literal["pending", "approved", "declined", "all"] = "pending",
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    query = db.query(AIAllowanceRequest)
    if status != "all":
        query = query.filter(AIAllowanceRequest.status == status)
    requests = query.order_by(AIAllowanceRequest.created_at.desc()).limit(200).all()
    return {"default_top_up": settings.design_ai_default_top_up, "requests": [_request_view(r, db) for r in requests]}


class ApproveBody(BaseModel):
    amount: int = Field(ge=1, le=10000)


def _pending_or_404(request_id: str, db: Session) -> AIAllowanceRequest:
    request = db.get(AIAllowanceRequest, request_id)
    if not request:
        raise HTTPException(status_code=404, detail="Request not found")
    if request.status != "pending":
        raise HTTPException(status_code=409, detail=f"This request was already {request.status}.")
    return request


@router.post("/admin/ai-allowance-requests/{request_id}/approve")
def approve_allowance_request(
    request_id: str, payload: ApproveBody, db: Session = Depends(get_db), admin: User = Depends(require_admin)
):
    request = _pending_or_404(request_id, db)
    request.status, request.amount = "approved", payload.amount
    request.decided_at, request.decided_by_user_id = datetime.now(timezone.utc), admin.id
    record_audit_event(db, admin, "ai_allowance.approved", "user", request.user_id, {"amount": payload.amount})
    db.commit()
    return _request_view(request, db)


@router.post("/admin/ai-allowance-requests/{request_id}/decline")
def decline_allowance_request(request_id: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    request = _pending_or_404(request_id, db)
    request.status = "declined"
    request.decided_at, request.decided_by_user_id = datetime.now(timezone.utc), admin.id
    record_audit_event(db, admin, "ai_allowance.declined", "user", request.user_id)
    db.commit()
    return _request_view(request, db)

