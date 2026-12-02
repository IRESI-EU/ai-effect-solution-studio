"""Using a run's results: its record, run it again, download, compare."""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.dependencies.auth import can_manage_owned_record, get_current_user
from app.models.deployment import Deployment
from app.models.run_record import RunRecord
from app.models.user import User
from app.schemas.workflow_submit import WorkflowSubmitRequest
from app.services.audit import record_audit_event
from app.services.run_records import compare_runs, get_record, record_view, results_zip, _safe
from app.services.workflow_submission import submit_workflow

router = APIRouter(tags=["runs"])

RUN_INPUT_MAX_BYTES = 65536


class RunAgainRequest(BaseModel):
    # None keeps the recorded input; an object replaces it for this run.
    run_input: dict | None = None
    replace_input: bool = False


@router.get("/runs")
def list_runs(
    solution_id: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Recorded runs, newest first; with solution_id, only that solution's runs."""
    query = db.query(RunRecord)
    if user.role != "platform_admin":
        query = query.filter(RunRecord.created_by_user_id == user.id)
    if solution_id:
        query = query.filter(RunRecord.solution_id == solution_id)
    records = query.order_by(RunRecord.created_at.desc()).limit(limit).all()
    return {"runs": [
        {"workflow_id": r.workflow_id, "name": r.name, "solution_id": r.solution_id,
         "started_at": r.created_at.isoformat() if r.created_at else None, "rerun_of": r.rerun_of}
        for r in records
    ]}


@router.get("/runs/compare")
def compare(a: str, b: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if a == b:
        raise HTTPException(status_code=400, detail="Choose two different runs to compare.")
    return compare_runs(db, get_record(db, user, a), get_record(db, user, b))


@router.get("/runs/{workflow_id}/record")
def run_record(workflow_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return record_view(db, get_record(db, user, workflow_id))


@router.post("/runs/{workflow_id}/run-again")
def run_again(
    workflow_id: str,
    payload: RunAgainRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Start the run again with the same solution steps, settings and input (or a new input)."""
    import json

    record = get_record(db, user, workflow_id)
    request = dict(record.request)
    if payload.replace_input:
        if payload.run_input is not None and len(json.dumps(payload.run_input).encode()) > RUN_INPUT_MAX_BYTES:
            raise HTTPException(status_code=422, detail="Run input must be at most 64 KiB of JSON.")
        request["run_input"] = payload.run_input
    workflow = WorkflowSubmitRequest(**request)

    result = submit_workflow(workflow, db, user, background_tasks, rerun_of=workflow_id)
    new_id = result.get("workflow_id") if isinstance(result, dict) else None
    if not new_id:
        raise HTTPException(status_code=502, detail="The orchestrator did not start the run.")

    original = db.query(Deployment).filter(Deployment.workflow_id == workflow_id).first()
    deployment = Deployment(
        id=str(uuid4()), workflow_id=new_id, solution_id=record.solution_id,
        name=original.name if original else record.name, status=result.get("status") or "submitted",
        is_archived=False, created_by_user_id=user.id,
    )
    db.add(deployment)
    record_audit_event(db, user, "deployment.rerun", "deployment", deployment.id)
    db.commit()
    return {"workflow_id": new_id, "deployment_id": deployment.id, "status": deployment.status, "rerun_of": workflow_id}


@router.get("/runs/{workflow_id}/results.zip")
def download_results(workflow_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    record = db.query(RunRecord).filter(RunRecord.workflow_id == workflow_id).first()
    deployment = db.query(Deployment).filter(Deployment.workflow_id == workflow_id).first()
    owner = record.created_by_user_id if record else deployment.created_by_user_id if deployment else None
    if record is None and deployment is None:
        raise HTTPException(status_code=404, detail="Run not found")
    if not can_manage_owned_record(user, owner):
        raise HTTPException(status_code=403, detail="You can only access your own runs")
    name = (deployment.name if deployment else None) or (record.name if record else workflow_id)
    data = results_zip(db, record, workflow_id, name)
    filename = f"{_safe(name)}-{workflow_id[:8]}-results.zip"
    return Response(content=data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
