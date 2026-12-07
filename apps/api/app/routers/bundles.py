"""Download a solution to run elsewhere: Docker, Kubernetes or a cloud VM (docs/BUNDLES.md, docs/DEPLOYMENT_OPTIONS.md)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.dependencies.auth import get_current_user
from app.models.solution import Solution
from app.models.user import User
from app.services.audit import record_audit_event
from app.services.bundle_targets import build_cloud_init, build_kubernetes, kubernetes_check
from app.services.bundles import build_bundle, bundle_check
from app.services.run_records import get_record
from app.services.showcases import can_use_solution

router = APIRouter(tags=["bundles"])


def _solution(db: Session, user: User, solution_id: str) -> Solution:
    solution = db.query(Solution).filter(Solution.id == solution_id).first()
    if solution is None:
        raise HTTPException(status_code=404, detail="Solution not found")
    if not can_use_solution(db, user, solution):
        raise HTTPException(status_code=403, detail="You can only download your own solutions or showcases")
    return solution


def _from_run(db: Session, user: User, solution: Solution, from_run: str | None) -> tuple[dict | None, dict | None]:
    if not from_run:
        return None, None
    record = get_record(db, user, from_run)
    if record.solution_id != solution.id:
        raise HTTPException(status_code=422, detail="That run is not of this solution.")
    request_data = record.request or {}
    overrides = {n["node_id"]: n["settings"] for n in request_data.get("nodes", []) if n.get("node_id") and n.get("settings")}
    return request_data.get("run_input"), overrides


def _download(db: Session, user: User, solution: Solution, target: str, from_run: str | None, data: bytes | str,
              filename: str, media_type: str) -> Response:
    record_audit_event(db, user, "solution.bundle_downloaded", "solution", solution.id, {"from_run": from_run, "target": target})
    db.commit()
    return Response(content=data, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/solutions/{solution_id}/bundle/check")
def check_bundle(solution_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Whether the solution can be downloaded, step by step. kubernetes says the same for a cluster."""
    solution = _solution(db, user, solution_id)
    return {**bundle_check(db, solution), "kubernetes": kubernetes_check(db, solution)}


@router.get("/solutions/{solution_id}/bundle")
def download_bundle(solution_id: str, request: Request, from_run: str | None = None,
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The Docker Compose bundle as a zip. With from_run, the bundle uses that run's input and settings."""
    solution = _solution(db, user, solution_id)
    run_input, overrides = _from_run(db, user, solution, from_run)
    data, filename = build_bundle(db, solution, run_input=run_input, overrides=overrides, platform_url=str(request.base_url).rstrip("/"))
    return _download(db, user, solution, "docker", from_run, data, filename, "application/zip")


@router.get("/solutions/{solution_id}/bundle/kubernetes")
def download_kubernetes(solution_id: str, request: Request, from_run: str | None = None,
                        db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Kubernetes manifests and a run script, as a zip."""
    solution = _solution(db, user, solution_id)
    run_input, overrides = _from_run(db, user, solution, from_run)
    data, filename = build_kubernetes(db, solution, run_input=run_input, overrides=overrides, platform_url=str(request.base_url).rstrip("/"))
    return _download(db, user, solution, "kubernetes", from_run, data, filename, "application/zip")


@router.get("/solutions/{solution_id}/bundle/cloud-init")
def download_cloud_init(solution_id: str, request: Request, from_run: str | None = None,
                        db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """A cloud-init file that runs the bundle on a fresh Ubuntu VM on any cloud."""
    solution = _solution(db, user, solution_id)
    run_input, overrides = _from_run(db, user, solution, from_run)
    text, filename = build_cloud_init(db, solution, run_input=run_input, overrides=overrides, platform_url=str(request.base_url).rstrip("/"))
    return _download(db, user, solution, "cloud_vm", from_run, text, filename, "text/yaml")