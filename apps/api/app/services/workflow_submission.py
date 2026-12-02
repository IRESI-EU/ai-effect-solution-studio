"""Submit a workflow to the orchestrator, watch its outputs, and record what it ran with.

Shared by the Builder's "Deploy" (POST /workflows/submit-to-orchestrator) and
"Run again" (POST /runs/{workflow_id}/run-again).
"""

from __future__ import annotations

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.orm import Session

from app.dependencies.auth import can_manage_owned_record
from app.models.solution import Solution
from app.models.user import User
from app.schemas.workflow_submit import WorkflowSubmitRequest
from app.services import orchestrator_adapter
from app.services.run_records import record_run
from app.services.run_snapshots import watch_workflow
from app.services.runtime_preflight import run_runtime_preflight
from app.services.workflow_compiler import compile_to_wp3_payload


def submit_workflow(
    workflow: WorkflowSubmitRequest,
    db: Session,
    user: User,
    background_tasks: BackgroundTasks,
    *,
    rerun_of: str | None = None,
) -> dict:
    if workflow.solution_id:
        solution = db.query(Solution).filter(Solution.id == workflow.solution_id).first()
        if not solution:
            raise HTTPException(status_code=404, detail="Solution not found")
        if not can_manage_owned_record(user, solution.created_by_user_id):
            raise HTTPException(status_code=403, detail="You can only deploy your own solutions")
        if solution.status == "archived":
            raise HTTPException(status_code=400, detail="Archived solutions cannot be submitted to the orchestrator.")

    preflight = run_runtime_preflight(workflow.nodes, db)
    if preflight["status"] == "blocked":
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Deployment readiness is blocked. Resolve the reported service issues before confirming deployment.",
                "preflight": preflight,
            },
        )

    compiled_payload = compile_to_wp3_payload(workflow, db)
    orchestrator_payload = {"blueprint": compiled_payload["blueprint"], "dockerinfo": compiled_payload["dockerinfo"]}
    if "inputs" in compiled_payload:
        orchestrator_payload["inputs"] = compiled_payload["inputs"]
    if "services_api_key" in compiled_payload:
        orchestrator_payload["services_api_key"] = compiled_payload["services_api_key"]
    # Per-node settings. Only sent when present, so orchestrators without
    # settings support keep accepting workflows that use none.
    for key in ("parameters", "node_inputs"):
        if compiled_payload.get(key):
            orchestrator_payload[key] = compiled_payload[key]

    orchestrator_result = orchestrator_adapter.submit_to_orchestrator(orchestrator_payload)

    if isinstance(orchestrator_result, dict) and orchestrator_result.get("workflow_id"):
        workflow_id = orchestrator_result["workflow_id"]
        # Save each step's gRPC output as it completes, so this run's results stay
        # viewable after later runs replace the services' in-memory copies.
        background_tasks.add_task(watch_workflow, workflow_id)
        record_run(db, workflow_id, workflow, user, rerun_of=rerun_of)

    if isinstance(orchestrator_result, dict):
        orchestrator_result["solution_studio_metadata"] = compiled_payload.get("solution_studio_metadata")
    return orchestrator_result
