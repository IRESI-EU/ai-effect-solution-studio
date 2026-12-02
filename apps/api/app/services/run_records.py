"""Run records: what a run used, what it produced, how it differs from another run.

A record is saved when a workflow is submitted (see workflow_submission). It
keeps the submitted request, so the run can be repeated with the same settings
and input, and the version, image and hosting of every service it used.
"""

from __future__ import annotations

import io
import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.run_output_snapshot import RunOutputSnapshot
from app.models.run_record import RunRecord
from app.models.service import Service
from app.models.solution import Solution
from app.models.user import User
from app.schemas.workflow_submit import WorkflowSubmitRequest
from app.services import orchestrator_adapter
from app.services.data_reference_service import preview_data_reference
from app.services.run_snapshots import saved_preview
from app.services.service_hosting import get_hosting

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- recording

def service_entries(db: Session, workflow: WorkflowSubmitRequest) -> list[dict[str, Any]]:
    ids = [node.service_id for node in workflow.nodes if node.service_id]
    services = {s.id: s for s in db.query(Service).filter(Service.id.in_(ids)).all()} if ids else {}
    entries = []
    for node in workflow.nodes:
        service = services.get(node.service_id or "")
        hosting = get_hosting(service) if service else None
        entries.append({
            "node_id": node.node_id,
            "service_id": node.service_id,
            "container_name": node.container_name,
            "name": service.name if service else node.container_name,
            "version": service.version if service else None,
            "image": (service.image if service else None) or node.image,
            "provider": service.provider if service else None,
            "hosting": {k: hosting.get(k) for k in ("runs_at", "site", "operator", "data_rule")} if hosting else None,
        })
    return entries


def record_run(db: Session, workflow_id: str, workflow: WorkflowSubmitRequest, user: User, *, rerun_of: str | None = None) -> RunRecord | None:
    """Save the run record. Never fails the submission: the run has already started."""
    try:
        solution = db.query(Solution).filter(Solution.id == workflow.solution_id).first() if workflow.solution_id else None
        record = RunRecord(
            workflow_id=workflow_id,
            solution_id=workflow.solution_id,
            name=workflow.name,
            request=workflow.model_dump(mode="json"),
            services=service_entries(db, workflow),
            solution_updated_at=solution.updated_at if solution else None,
            rerun_of=rerun_of,
            created_by_user_id=user.id,
        )
        db.add(record)
        db.commit()
        return record
    except Exception:
        db.rollback()
        logger.exception("Could not save the run record for workflow %s", workflow_id)
        return None


def get_record(db: Session, user: User, workflow_id: str) -> RunRecord:
    from app.dependencies.auth import can_manage_owned_record

    record = db.query(RunRecord).filter(RunRecord.workflow_id == workflow_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail="This run has no record. Runs started before run records existed cannot be repeated or compared.")
    if not can_manage_owned_record(user, record.created_by_user_id):
        raise HTTPException(status_code=403, detail="You can only access your own runs")
    return record


# ---------------------------------------------------------------- reading

def changes_since(db: Session, record: RunRecord) -> dict[str, Any]:
    """What differs now from when the run started: service versions or images, and the solution."""
    ids = [entry["service_id"] for entry in record.services if entry.get("service_id")]
    current = {s.id: s for s in db.query(Service).filter(Service.id.in_(ids)).all()} if ids else {}
    services = []
    for entry in record.services:
        sid = entry.get("service_id")
        if not sid:
            continue
        now = current.get(sid)
        if now is None:
            services.append({"node_id": entry["node_id"], "name": entry["name"], "change": "removed"})
            continue
        if (now.version or None) != entry.get("version"):
            services.append({"node_id": entry["node_id"], "name": entry["name"], "change": "version", "before": entry.get("version"), "after": now.version})
        elif (now.image or None) != entry.get("image"):
            services.append({"node_id": entry["node_id"], "name": entry["name"], "change": "image", "before": entry.get("image"), "after": now.image})
    solution_changed = False
    if record.solution_id:
        solution = db.query(Solution).filter(Solution.id == record.solution_id).first()
        solution_changed = bool(solution and solution.updated_at and record.solution_updated_at and solution.updated_at > record.solution_updated_at)
    return {"services": services, "solution_changed": solution_changed}


def record_view(db: Session, record: RunRecord) -> dict[str, Any]:
    request = record.request or {}
    settings = [
        {"node_id": node.get("node_id"), "values": node.get("settings")}
        for node in request.get("nodes", []) if node.get("settings")
    ]
    return {
        "workflow_id": record.workflow_id,
        "name": record.name,
        "solution_id": record.solution_id,
        "started_at": record.created_at.isoformat() if record.created_at else None,
        "rerun_of": record.rerun_of,
        "services": record.services,
        "settings": settings,
        "run_input": request.get("run_input"),
        "changes_since": changes_since(db, record),
    }


def _snapshot_tasks(db: Session, workflow_id: str) -> list[dict[str, Any]]:
    rows = db.query(RunOutputSnapshot).filter(RunOutputSnapshot.workflow_id == workflow_id).order_by(RunOutputSnapshot.captured_at).all()
    tasks: dict[str, dict[str, Any]] = {}
    for row in rows:
        task = tasks.setdefault(row.task_id, {"task_id": row.task_id, "node_key": row.node_key, "status": "completed", "output_refs": []})
        task["output_refs"].append({"protocol": row.protocol, "uri": row.uri, "format": row.format})
    return list(tasks.values())


def run_results(db: Session, workflow_id: str) -> dict[str, Any]:
    """Each step's status and outputs, from the orchestrator, or from saved copies if it is unreachable."""
    status = None
    try:
        status = (orchestrator_adapter.get_workflow_status(workflow_id) or {}).get("status")
        payload = orchestrator_adapter.get_workflow_tasks(workflow_id)
        tasks = payload.get("tasks", []) if isinstance(payload, dict) else payload or []
        live = True
    except HTTPException:
        tasks = _snapshot_tasks(db, workflow_id)
        live = False
    steps = []
    for task in tasks:
        outputs = []
        for ref in task.get("output_refs") or []:
            protocol, uri = (ref.get("protocol") or "").lower(), ref.get("uri") or ""
            preview = saved_preview(db, workflow_id, task.get("task_id") or "", uri)
            if preview is None and live:
                try:
                    preview = preview_data_reference(protocol, uri, task.get("task_id"), format_hint=ref.get("format"), db=db)
                except Exception:
                    preview = {"available": False, "message": "The result could not be read."}
            outputs.append({"protocol": protocol, "uri": uri, "format": ref.get("format"), "preview": preview or {"available": False}})
        steps.append({
            "task_id": task.get("task_id"), "node_key": task.get("node_key"), "status": task.get("status"),
            "error": task.get("error"), "outputs": outputs,
        })
    return {"status": status, "live": live, "steps": steps}


# ---------------------------------------------------------------- download

_EXTENSIONS = {"svg": ".svg", "csv": ".csv", "json": ".json", "xml": ".xml", "html": ".html", "md": ".md"}


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name or "step").strip("-")[:60] or "step"


def _output_file(preview: dict[str, Any]) -> tuple[str, bytes] | None:
    if not preview.get("available"):
        return None
    content = preview.get("content")
    if content is None:
        return None
    fmt = str(preview.get("format") or "").lower()
    if isinstance(content, str):
        return _EXTENSIONS.get(fmt, ".txt"), content.encode("utf-8")
    return ".json", json.dumps(content, indent=2, ensure_ascii=False, default=str).encode("utf-8")


def results_zip(db: Session, record: RunRecord | None, workflow_id: str, name: str) -> bytes:
    results = run_results(db, workflow_id)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        summary = {
            "run": name,
            "workflow_id": workflow_id,
            "status": results["status"],
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "record": record_view(db, record) if record else None,
            "steps": [
                {"step": i + 1, "node_key": s["node_key"], "status": s["status"], "error": s["error"],
                 "outputs": [{"protocol": o["protocol"], "uri": o["uri"], "format": o["format"],
                              "note": o["preview"].get("note") or o["preview"].get("message")} for o in s["outputs"]]}
                for i, s in enumerate(results["steps"])
            ],
        }
        archive.writestr("run.json", json.dumps(summary, indent=2, ensure_ascii=False, default=str))
        missing = 0
        for i, step in enumerate(results["steps"]):
            folder = f"steps/{i + 1:02d}-{_safe(str(step['node_key'] or step['task_id']))}"
            for k, output in enumerate(step["outputs"]):
                written = _output_file(output["preview"])
                if written is None:
                    missing += 1
                    continue
                extension, data = written
                archive.writestr(f"{folder}/output-{k + 1}{extension}", data)
        archive.writestr("README.txt", (
            f"Results of the run \"{name}\" ({workflow_id}) from the AI-EFFECT Solution Studio.\n\n"
            "run.json   what the run used (services, versions, settings, input) and each step's status\n"
            "steps/     each step's results, one file per output\n"
            + (f"\n{missing} output(s) could not be read and are listed in run.json without a file.\n" if missing else "")
            + ("\nThe orchestrator was not reachable; only results saved during the run are included.\n" if not results["live"] else "")
        ))
    return buffer.getvalue()


# ---------------------------------------------------------------- compare

def _first_content(step: dict[str, Any] | None) -> Any:
    for output in (step or {}).get("outputs", []):
        if output["preview"].get("available"):
            return output["preview"].get("content")
    return None


def compare_runs(db: Session, a: RunRecord, b: RunRecord) -> dict[str, Any]:
    def nodes(record):
        return {n.get("node_id"): n for n in (record.request or {}).get("nodes", [])}

    def services(record):
        return {s.get("node_id"): s for s in record.services}

    na, nb = nodes(a), nodes(b)
    sa, sb = services(a), services(b)
    name_of = {**{k: v.get("name") for k, v in sb.items()}, **{k: v.get("name") for k, v in sa.items()}}

    settings_diff = []
    for node_id in sorted(set(na) | set(nb), key=str):
        va, vb = (na.get(node_id) or {}).get("settings") or {}, (nb.get(node_id) or {}).get("settings") or {}
        for key in sorted(set(va) | set(vb)):
            if va.get(key) != vb.get(key):
                settings_diff.append({"node_id": node_id, "name": name_of.get(node_id), "key": key, "a": va.get(key), "b": vb.get(key)})

    services_diff = []
    for node_id in sorted(set(sa) | set(sb), key=str):
        x, y = sa.get(node_id), sb.get(node_id)
        if x is None or y is None:
            services_diff.append({"node_id": node_id, "name": name_of.get(node_id), "only_in": "a" if y is None else "b"})
        elif (x.get("version"), x.get("image")) != (y.get("version"), y.get("image")):
            services_diff.append({"node_id": node_id, "name": name_of.get(node_id), "a_version": x.get("version"), "b_version": y.get("version"),
                                  "a_image": x.get("image"), "b_image": y.get("image")})

    ra, rb = run_results(db, a.workflow_id), run_results(db, b.workflow_id)
    steps_a = {s["node_key"]: s for s in ra["steps"]}
    steps_b = {s["node_key"]: s for s in rb["steps"]}
    order = [s["node_key"] for s in ra["steps"]] + [k for k in steps_b if k not in steps_a]
    steps = []
    for key in order:
        x, y = steps_a.get(key), steps_b.get(key)
        ca, cb = _first_content(x), _first_content(y)
        steps.append({
            "node_key": key,
            "a_status": x and x["status"], "b_status": y and y["status"],
            "same_result": None if ca is None or cb is None else ca == cb,
            "a_result": ca, "b_result": cb,
        })

    input_a, input_b = (a.request or {}).get("run_input"), (b.request or {}).get("run_input")
    return {
        "a": {"workflow_id": a.workflow_id, "name": a.name, "started_at": a.created_at.isoformat() if a.created_at else None, "status": ra["status"]},
        "b": {"workflow_id": b.workflow_id, "name": b.name, "started_at": b.created_at.isoformat() if b.created_at else None, "status": rb["status"]},
        "same_solution": bool(a.solution_id and a.solution_id == b.solution_id),
        "input": {"same": input_a == input_b, "a": input_a, "b": input_b},
        "settings": settings_diff,
        "services": services_diff,
        "steps": steps,
    }
