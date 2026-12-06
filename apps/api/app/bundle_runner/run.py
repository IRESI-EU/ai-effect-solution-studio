"""Runs the bundled workflow once and saves the results. Standard library only.

Started by run.sh / run.ps1 as the compose service "runner". It waits until the
orchestrator and every service answer, submits workflow.json (with input.json as
the run input when present), waits for the run to finish and writes each step's
outputs to /results/<workflow id>/.
"""

import base64
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BUNDLE = Path(os.environ.get("BUNDLE_DIR", "/bundle"))
RESULTS = Path(os.environ.get("RESULTS_DIR", "/results"))
ORCHESTRATOR = os.environ.get("ORCHESTRATOR_URL", "http://orchestrator:8000").rstrip("/")
READY_TIMEOUT = float(os.environ.get("READY_TIMEOUT", "900"))
RUN_TIMEOUT = float(os.environ.get("RUN_TIMEOUT", "3600"))
POLL = float(os.environ.get("POLL_INTERVAL", "3"))
MAX_COMPANIONS = 200


def say(message):
    print(message, flush=True)


def call(method, url, body=None, timeout=20):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}


def wait_until_ready(url, label):
    deadline = time.monotonic() + READY_TIMEOUT
    last = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                if response.status < 400:
                    say(f"  ready: {label}")
                    return
        except (urllib.error.URLError, OSError, ValueError) as error:
            last = error
        time.sleep(2)
    raise SystemExit(f"{label} did not become ready within {int(READY_TIMEOUT)} s ({last}). See: docker compose logs")


def safe(text):
    keep = "".join(c if c.isalnum() or c in "-_." else "-" for c in str(text))
    return keep.strip("-.")[:60] or "step"


def local_path(uri):
    return Path(uri[len("file://"):] if uri.startswith("file://") else uri)


def save_output(ref, folder, skip=()):
    """Write one output reference into folder; returns the files written.

    skip: folders that other steps output themselves, left out when a step's output
    is a parent folder (such as the whole run folder)."""
    protocol, uri = ref.get("protocol"), ref.get("uri") or ""
    folder.mkdir(parents=True, exist_ok=True)
    if protocol == "inline":
        target = folder / f"output.{safe(ref.get('format') or 'bin')}"
        target.write_bytes(base64.b64decode(uri))
        return [target.name]
    if protocol == "file":
        source = local_path(uri)
        if source.is_dir():
            target = folder / (source.name or "output")
            inside = {p for p in skip if p != source and source in p.parents}
            shutil.copytree(source, target, dirs_exist_ok=True,
                            ignore=lambda d, names: [n for n in names if Path(d) / n in inside])
            return sorted(str(p.relative_to(folder)) for p in target.rglob("*") if p.is_file())
        if not source.is_file():
            (folder / "missing.txt").write_text(f"{uri} was not found in the bundle's shared volumes.\n")
            return []
        written = []
        companions = sorted(source.parent.glob(f"{source.stem}_*"))[:MAX_COMPANIONS]
        for item in [source, *companions]:
            if item.is_file():
                shutil.copy2(item, folder / item.name)
                written.append(item.name)
        return written
    (folder / "reference.json").write_text(json.dumps(ref, indent=2))
    return ["reference.json"]


def main():
    plan = json.loads((BUNDLE / "bundle.json").read_text())
    payload = json.loads((BUNDLE / "workflow.json").read_text())

    say("Waiting for the orchestrator and the services...")
    wait_until_ready(f"{ORCHESTRATOR}/health", "orchestrator")
    for check in plan.get("health", []):
        wait_until_ready(check["url"], check["label"])

    input_file = BUNDLE / "input.json"
    if input_file.is_file() and input_file.read_text().strip():
        value = json.loads(input_file.read_text())
        payload["inputs"] = [{
            "protocol": "inline", "format": "json",
            "uri": base64.b64encode(json.dumps(value).encode()).decode("ascii"),
        }]
        say("Using input.json as the run input.")

    started = call("POST", f"{ORCHESTRATOR}/workflows", payload)
    workflow_id = started.get("workflow_id")
    if not workflow_id:
        raise SystemExit(f"The orchestrator did not start the run: {started}")
    say(f"Run {workflow_id} started.")

    deadline = time.monotonic() + RUN_TIMEOUT
    status, shown = None, None
    while time.monotonic() < deadline:
        status = (call("GET", f"{ORCHESTRATOR}/workflows/{workflow_id}") or {}).get("status")
        if status != shown:
            say(f"  status: {status}")
            shown = status
        if status in ("completed", "failed", "cancelled"):
            break
        time.sleep(POLL)
    else:
        raise SystemExit(f"The run did not finish within {int(RUN_TIMEOUT)} s.")

    tasks = call("GET", f"{ORCHESTRATOR}/workflows/{workflow_id}/tasks")
    tasks = tasks.get("tasks", []) if isinstance(tasks, dict) else tasks or []
    out = RESULTS / workflow_id
    out.mkdir(parents=True, exist_ok=True)
    summary = {"workflow_id": workflow_id, "status": status, "solution": plan.get("solution"), "steps": []}
    outputs = {local_path(r.get("uri") or "") for t in tasks for r in t.get("output_refs") or [] if r.get("protocol") == "file"}
    for number, task in enumerate(tasks, start=1):
        folder = out / "steps" / f"{number:02d}-{safe(task.get('node_key') or task.get('task_id'))}"
        files = []
        for ref in task.get("output_refs") or []:
            files += save_output(ref, folder, outputs)
        summary["steps"].append({"step": number, "node_key": task.get("node_key"), "status": task.get("status"),
                                 "error": task.get("error"), "files": files})
        say(f"  step {number} {task.get('node_key')}: {task.get('status')}" + (f", {len(files)} file(s)" if files else ""))
    (out / "run.json").write_text(json.dumps(summary, indent=2))
    say(f"Run {status}. Results are in results/{workflow_id}/")
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())