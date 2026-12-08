"""Showcases: solutions shared with every signed-in user (docs/DEPLOYMENT_OPTIONS.md)."""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.dependencies.auth import get_current_user, require_admin
from app.models.deployment import Deployment
from app.models.service import Service
from app.models.solution import Solution
from app.models.solution_showcase import SolutionShowcase
from app.models.user import User
from app.services.audit import record_audit_event
from app.services.bundle_targets import kubernetes_check
from app.services.bundles import bundle_check
from app.services.service_hosting import get_hosting
from app.services.showcases import get_showcase

router = APIRouter(tags=["showcases"])

# Words that keep their capitals in readable step names.
ACRONYMS = {"villas": "VILLAS", "api": "API", "pv": "PV", "ev": "EV", "llm": "LLM"}


class ShowcaseRequest(BaseModel):
    summary: str | None = Field(default=None, max_length=600)


def readable_step(name: str | None, operation: str | None = None) -> tuple[str, str]:
    """Imported services are named like "data_provider1 / ProvideData": give "Data provider", "Provide data"."""
    key, _, op = (name or "").partition(" / ")
    base = re.sub(r"\d+$", "", key.strip()).replace("_", " ").replace("-", " ")
    base = " ".join(base.split())
    title = (base[:1].upper() + base[1:].lower()) if base else (name or "Step")
    title = " ".join(ACRONYMS.get(w.lower(), w) for w in title.split())
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", (op or operation or "").strip()).lower()
    return title, (words[:1].upper() + words[1:])


def _last_run(db: Session, solution: Solution) -> dict | None:
    run = (
        db.query(Deployment)
        .filter(Deployment.solution_id == solution.id, Deployment.is_archived == False)  # noqa: E712
        .order_by(Deployment.created_at.desc())
        .first()
    )
    if run is None:
        return None
    return {"status": run.status, "started_at": run.created_at, "updated_at": run.updated_at}


def _steps(db: Session, solution: Solution) -> list[dict]:
    steps = []
    for node in solution.nodes or []:
        ref = (node.get("data") or {}).get("service")
        if not isinstance(ref, dict):
            continue
        service = db.query(Service).filter(Service.id == ref.get("id")).first() if ref.get("id") else None
        hosting = get_hosting(service) if service else {}
        name = service.name if service else ref.get("name")
        title, operation = readable_step(name, service.operation_name if service else ref.get("operation_name"))
        steps.append({
            "node_id": node.get("id"),
            "name": name,
            "title": title,
            "operation": operation,
            "owner_node": service.owner_node if service else None,
            "runs_at": hosting.get("runs_at", "hub"),
            "site": hosting.get("site"),
            "via_gateway": bool(hosting.get("via_gateway")),
            "portable": hosting.get("portable"),
        })
    return steps


def _card(db: Session, solution: Solution, showcase: SolutionShowcase) -> dict:
    docker = bundle_check(db, solution)
    kubernetes = kubernetes_check(db, solution)
    steps = _steps(db, solution)
    return {
        "id": solution.id,
        "name": solution.name,
        "description": solution.description,
        "summary": showcase.summary,
        "published_at": showcase.published_at,
        "steps": steps,
        "nodes": sorted({s["owner_node"] for s in steps if s["owner_node"]}),
        "last_run": _last_run(db, solution),
        "options": {
            "hosted": True,
            "api": True,
            "node": any(s["runs_at"] == "node" for s in steps),
            "docker": docker["ready"],
            "kubernetes": kubernetes["ready"],
            "cloud_vm": docker["ready"],
        },
    }


@router.get("/showcases")
def list_showcases(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Solutions shared with everyone, with the ways each one can run."""
    rows = (
        db.query(SolutionShowcase, Solution)
        .join(Solution, Solution.id == SolutionShowcase.solution_id)
        .filter(Solution.status != "archived")
        .order_by(SolutionShowcase.published_at.asc())
        .all()
    )
    return [_card(db, solution, showcase) for showcase, solution in rows]


@router.get("/solutions/{solution_id}/showcase")
def get_solution_showcase(solution_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    showcase = get_showcase(db, solution_id)
    return {"showcase": bool(showcase), "summary": showcase.summary if showcase else None}


@router.put("/solutions/{solution_id}/showcase")
def share_solution(solution_id: str, payload: ShowcaseRequest, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    """Share a solution with every signed-in user (administrators only)."""
    solution = db.query(Solution).filter(Solution.id == solution_id).first()
    if solution is None:
        raise HTTPException(status_code=404, detail="Solution not found")
    if solution.status == "archived":
        raise HTTPException(status_code=422, detail="Restore the solution before sharing it.")
    showcase = get_showcase(db, solution_id)
    if showcase is None:
        showcase = SolutionShowcase(solution_id=solution_id, published_by_user_id=user.id, published_at=datetime.utcnow())
        db.add(showcase)
    showcase.summary = (payload.summary or "").strip() or None
    record_audit_event(db, user, "solution.showcased", "solution", solution_id)
    db.commit()
    return {"showcase": True, "summary": showcase.summary}


@router.delete("/solutions/{solution_id}/showcase")
def unshare_solution(solution_id: str, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    showcase = get_showcase(db, solution_id)
    if showcase is not None:
        db.delete(showcase)
        record_audit_event(db, user, "solution.unshowcased", "solution", solution_id)
        db.commit()
    return {"showcase": False, "summary": None}