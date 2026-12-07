"""Using a run's results: its record, run it again, download, compare."""

from __future__ import annotations

import json

from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.dependencies.auth import can_manage_owned_record, get_current_user
from app.services.showcases import can_use_solution
from app.models.deployment import Deployment
from app.models.run_record import RunRecord
from app.models.user import User
from app.schemas.workflow_submit import WorkflowSubmitRequest
from app.services.audit import record_audit_event
from app.models.solution import Solution
from app.services.run_records import compare_runs, get_record, record_view, results_zip, run_results, _safe
from app.services.workflow_submission import submit_workflow

router = APIRouter(tags=["runs"])

RUN_INPUT_MAX_BYTES = 65536


class StartRunRequest(BaseModel):
    # JSON object for the solution's first steps (optional).
    run_input: dict | None = None
    # Settings for this run only, by step id: {"<node id>": {"horizon": 48}}. Saved settings fill the rest.
    settings: dict[str, dict] | None = None
    name: str | None = None


def _check_input_size(run_input: dict | None) -> None:
    if run_input is not None and len(json.dumps(run_input).encode()) > RUN_INPUT_MAX_BYTES:
        raise HTTPException(status_code=422, detail="Run input must be at most 64 KiB of JSON.")


def _save_deployment(db: Session, user: User, workflow_id: str, solution_id: str | None, name: str, status: str | None, action: str) -> Deployment:
    deployment = Deployment(
        id=str(uuid4()), workflow_id=workflow_id, solution_id=solution_id, name=name,
        status=status or "submitted", is_archived=False, created_by_user_id=user.id,
    )
    db.add(deployment)
    record_audit_event(db, user, action, "deployment", deployment.id)
    db.commit()
    return deployment


def _owned_run(db: Session, user: User, workflow_id: str) -> tuple[RunRecord | None, Deployment | None, str]:
    record = db.query(RunRecord).filter(RunRecord.workflow_id == workflow_id).first()
    deployment = db.query(Deployment).filter(Deployment.workflow_id == workflow_id).first()
    if record is None and deployment is None:
        raise HTTPException(status_code=404, detail="Run not found")
    owner = record.created_by_user_id if record else deployment.created_by_user_id
    if not can_manage_owned_record(user, owner):
        raise HTTPException(status_code=403, detail="You can only access your own runs")
    name = (deployment.name if deployment else None) or (record.name if record else workflow_id)
    return record, deployment, name


def solution_workflow(solution: Solution, overrides: dict[str, dict] | None, name: str | None) -> WorkflowSubmitRequest:
    """The saved solution as the Builder submits it: service steps, their settings, and the edges between them."""
    nodes, ids = [], set()
    for node in solution.nodes or []:
        data = node.get("data") or {}
        service = data.get("service")
        if not isinstance(service, dict):
            continue
        values = dict(data.get("settings") or {})
        values.update((overrides or {}).get(node.get("id"), {}))
        nodes.append({
            "node_id": node.get("id"),
            "service_id": service.get("id"),
            "container_name": service.get("container_name") or service.get("id") or "",
            "image": service.get("image"),
            "proto_uri": service.get("proto_uri"),
            "node_type": service.get("node_type") or "MLModel",
            "operation_name": service.get("operation_name") or service.get("name") or "",
            "input_message_name": service.get("input_message_name") or "Request",
            "output_message_name": service.get("output_message_name") or "Response",
            "internal_host": service.get("internal_host") or service.get("container_name"),
            "internal_port": service.get("internal_port") or "8080",
            "settings": values or None,
        })
        ids.add(node.get("id"))
    if not nodes:
        raise HTTPException(status_code=400, detail="This solution has no services to run.")
    unknown = sorted(set(overrides or {}) - ids)
    if unknown:
        raise HTTPException(status_code=422, detail=f"No step with id: {', '.join(unknown)}. GET /solutions/<id> lists the step ids.")
    edges = [
        {"source": e.get("source"), "target": e.get("target")}
        for e in solution.edges or [] if e.get("source") in ids and e.get("target") in ids
    ]
    return WorkflowSubmitRequest(name=name or solution.name, solution_id=solution.id, nodes=nodes, edges=edges)


@router.post("/solutions/{solution_id}/runs", status_code=201)
def start_run(
    solution_id: str,
    payload: StartRunRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run a saved solution, optionally with an input and settings for this run."""
    solution = db.query(Solution).filter(Solution.id == solution_id).first()
    if solution is None:
        raise HTTPException(status_code=404, detail="Solution not found")
    if not can_use_solution(db, user, solution):
        raise HTTPException(status_code=403, detail="You can only run your own solutions or showcases")
    _check_input_size(payload.run_input)
    workflow = solution_workflow(solution, payload.settings, payload.name)
    if payload.run_input is not None:
        workflow.run_input = payload.run_input
    result = submit_workflow(workflow, db, user, background_tasks)
    workflow_id = result.get("workflow_id") if isinstance(result, dict) else None
    if not workflow_id:
        raise HTTPException(status_code=502, detail="The orchestrator did not start the run.")
    deployment = _save_deployment(db, user, workflow_id, solution.id, workflow.name, result.get("status"), "deployment.created")
    return {
        "workflow_id": workflow_id, "deployment_id": deployment.id, "status": deployment.status,
        "links": {"status": f"/runs/{workflow_id}", "results": f"/runs/{workflow_id}/results", "download": f"/runs/{workflow_id}/results.zip"},
    }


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


@router.get("/runs/{workflow_id}")
def run_status(workflow_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The run's status and each step's status, for scripts that wait for a run to finish."""
    record, deployment, name = _owned_run(db, user, workflow_id)
    results = run_results(db, workflow_id)
    return {
        "workflow_id": workflow_id,
        "name": name,
        "solution_id": (record.solution_id if record else None) or (deployment.solution_id if deployment else None),
        "status": results["status"],
        "finished": results["status"] in ("completed", "failed"),
        "steps": [
            {"step": i + 1, "node_key": s["node_key"], "status": s["status"], "error": s["error"], "outputs": len(s["outputs"])}
            for i, s in enumerate(results["steps"])
        ],
    }


@router.get("/runs/{workflow_id}/results")
def run_results_json(workflow_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Each step's results as JSON (the same content as the download)."""
    _owned_run(db, user, workflow_id)
    results = run_results(db, workflow_id)
    return {
        "workflow_id": workflow_id,
        "status": results["status"],
        "steps": [
            {"step": i + 1, "node_key": s["node_key"], "status": s["status"], "error": s["error"],
             "outputs": [{"format": o["preview"].get("format") or o["format"], "available": bool(o["preview"].get("available")),
                          "content": o["preview"].get("content"), "note": o["preview"].get("note") or o["preview"].get("message")}
                         for o in s["outputs"]]}
            for i, s in enumerate(results["steps"])
        ],
    }


@router.post("/runs/{workflow_id}/run-again")
def run_again(
    workflow_id: str,
    payload: RunAgainRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Start the run again with the same solution steps, settings and input (or a new input)."""
    record = get_record(db, user, workflow_id)
    request = dict(record.request)
    if payload.replace_input:
        _check_input_size(payload.run_input)
        request["run_input"] = payload.run_input
    workflow = WorkflowSubmitRequest(**request)

    result = submit_workflow(workflow, db, user, background_tasks, rerun_of=workflow_id)
    new_id = result.get("workflow_id") if isinstance(result, dict) else None
    if not new_id:
        raise HTTPException(status_code=502, detail="The orchestrator did not start the run.")

    original = db.query(Deployment).filter(Deployment.workflow_id == workflow_id).first()
    deployment = _save_deployment(db, user, new_id, record.solution_id, original.name if original else record.name, result.get("status"), "deployment.rerun")
    return {"workflow_id": new_id, "deployment_id": deployment.id, "status": deployment.status, "rerun_of": workflow_id}


@router.get("/runs/{workflow_id}/results.zip")
def download_results(workflow_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    record, _, name = _owned_run(db, user, workflow_id)
    data = results_zip(db, record, workflow_id, name)
    filename = f"{_safe(name)}-{workflow_id[:8]}-results.zip"
    return Response(content=data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
