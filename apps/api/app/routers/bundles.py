"""Download a solution as a bundle to run elsewhere (docs/BUNDLES.md)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.dependencies.auth import can_manage_owned_record, get_current_user
from app.models.solution import Solution
from app.models.user import User
from app.services.audit import record_audit_event
from app.services.bundles import build_bundle, bundle_check
from app.services.run_records import get_record

router = APIRouter(tags=["bundles"])


def _solution(db: Session, user: User, solution_id: str) -> Solution:
    solution = db.query(Solution).filter(Solution.id == solution_id).first()
    if solution is None:
        raise HTTPException(status_code=404, detail="Solution not found")
    if not can_manage_owned_record(user, solution.created_by_user_id):
        raise HTTPException(status_code=403, detail="You can only download your own solutions")
    return solution


@router.get("/solutions/{solution_id}/bundle/check")
def check_bundle(solution_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Whether the solution can be downloaded as a bundle, step by step."""
    return bundle_check(db, _solution(db, user, solution_id))


@router.get("/solutions/{solution_id}/bundle")
def download_bundle(
    solution_id: str,
    request: Request,
    from_run: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """The bundle as a zip. With from_run, the bundle uses that run's input and settings."""
    solution = _solution(db, user, solution_id)
    run_input, overrides = None, None
    if from_run:
        record = get_record(db, user, from_run)
        if record.solution_id != solution.id:
            raise HTTPException(status_code=422, detail="That run is not of this solution.")
        request_data = record.request or {}
        run_input = request_data.get("run_input")
        overrides = {n["node_id"]: n["settings"] for n in request_data.get("nodes", []) if n.get("node_id") and n.get("settings")}
    data, filename = build_bundle(db, solution, run_input=run_input, overrides=overrides,
                                  platform_url=str(request.base_url).rstrip("/"))
    record_audit_event(db, user, "solution.bundle_downloaded", "solution", solution.id, {"from_run": from_run})
    db.commit()
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
