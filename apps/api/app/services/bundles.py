"""Download a solution as a bundle: Docker Compose, the orchestrator, the workflow and instructions.

Only solutions whose services are all marked portable, and declare how to run them
elsewhere (services/bundle_spec.py), can be bundled. See docs/BUNDLES.md.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.service import Service
from app.models.solution import Solution
from app.services.bundle_spec import get_bundle_spec
from app.services.service_hosting import get_hosting
from app.services.workflow_compiler import compile_to_wp3_payload

RUNNER = Path(__file__).resolve().parent.parent / "bundle_runner" / "run.py"
RESERVED = {"orchestrator", "worker", "redis", "runner"}


# ---------------------------------------------------------------- yaml (no dependency)

_PLAIN_KEY = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    return json.dumps(str(value), ensure_ascii=False)  # a JSON string is a valid YAML double-quoted scalar


def to_yaml(value: Any, indent: int = 0) -> str:
    pad = "  " * indent
    lines: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            label = key if _PLAIN_KEY.match(key) else json.dumps(key)
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{label}:")
                lines.append(to_yaml(item, indent + 1))
            elif isinstance(item, (dict, list)):
                lines.append(f"{pad}{label}: {'{}' if isinstance(item, dict) else '[]'}")
            else:
                lines.append(f"{pad}{label}: {_scalar(item)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item:
                nested = to_yaml(item, indent + 1).split("\n")
                lines.append(f"{pad}- {nested[0].lstrip()}")
                lines.extend(nested[1:])
            elif isinstance(item, list) and item:
                lines.append(f"{pad}-")
                lines.append(to_yaml(item, indent + 1))
            else:
                lines.append(f"{pad}- {_scalar(item)}")
    return "\n".join(lines)


# ---------------------------------------------------------------- check

def _slug(text: str, fallback: str = "service") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40].strip("-")
    return slug if slug and slug[0].isalpha() else f"{fallback}-{slug}".strip("-")[:40]


def _steps(db: Session, solution: Solution) -> list[tuple[dict, Service | None]]:
    out = []
    for node in solution.nodes or []:
        service = (node.get("data") or {}).get("service")
        if not isinstance(service, dict):
            continue
        record = db.query(Service).filter(Service.id == service.get("id")).first() if service.get("id") else None
        out.append((node, record))
    return out


def bundle_check(db: Session, solution: Solution) -> dict[str, Any]:
    """Whether the solution can be downloaded as a bundle, and why not."""
    steps, warnings = [], []
    for node, service in _steps(db, solution):
        label = ((node.get("data") or {}).get("service") or {}).get("name") or node.get("id")
        problems: list[str] = []
        if service is None:
            problems.append("is not in the catalogue any more")
        else:
            label = service.name
            hosting = get_hosting(service)
            spec = get_bundle_spec(service)
            if hosting.get("portable") is not True:
                problems.append("is not marked portable by its owner")
            if spec is None:
                problems.append("does not say how to run it elsewhere (image or source)")
            for side in (spec or {}).get("sidecars", []):
                if side.get("privileged"):
                    warnings.append(f"{service.name} starts a privileged helper container ({side['name']}).")
            if spec and spec.get("notes"):
                warnings.append(f"{service.name}: {spec['notes']}")
        steps.append({"node_id": node.get("id"), "service_id": service.id if service else None, "name": label,
                      "version": service.version if service else None, "problems": problems})
    if not steps:
        return {"ready": False, "steps": [], "problems": ["This solution has no services."], "warnings": []}
    return {"ready": all(not s["problems"] for s in steps), "steps": steps, "problems": [], "warnings": warnings}


# ---------------------------------------------------------------- compose

def _source_block(spec: dict) -> dict[str, Any]:
    if "image" in spec:
        return {"image": spec["image"]}
    build = spec["build"]
    context = f"{build['git']}#{build['ref']}" + (f":{build['context']}" if build.get("context") else "")
    return {"build": {"context": context, "dockerfile": build["dockerfile"]}}


def _orchestrator_source() -> dict[str, Any]:
    if settings.bundle_orchestrator_image:
        return {"image": settings.bundle_orchestrator_image}
    context = f"{settings.bundle_orchestrator_git}#{settings.bundle_orchestrator_ref}"
    if settings.bundle_orchestrator_context:
        context += f":{settings.bundle_orchestrator_context}"
    tag = re.sub(r"[^a-z0-9.-]", "", settings.bundle_orchestrator_ref.lower())[:12] or "latest"
    return {"image": f"aie-bundle-orchestrator:{tag}", "build": {"context": context, "dockerfile": "Dockerfile"}}


def build_compose(solution: Solution, services: list[tuple[str, Service, dict]]) -> tuple[dict, list[dict], dict[str, str]]:
    """The compose document, the health checks the runner waits for, and each volume's path for the runner."""
    compose: dict[str, Any] = {"name": f"aie-{_slug(solution.name, 'solution')}"[:50].strip("-"), "services": {}}
    out = compose["services"]
    volume_paths: dict[str, str] = {}
    sidecars: dict[str, dict] = {}
    health = []

    orch = _orchestrator_source()
    out["redis"] = {
        "image": "redis:7-alpine", "restart": "unless-stopped",
        "healthcheck": {"test": ["CMD", "redis-cli", "ping"], "interval": "5s", "timeout": "3s", "retries": 5},
    }
    common = {"environment": {"REDIS_URL": "redis://redis:6379"}, "depends_on": {"redis": {"condition": "service_healthy"}},
              "restart": "unless-stopped"}
    out["orchestrator"] = {**orch, **json.loads(json.dumps(common))}
    out["orchestrator"]["environment"].update({"HOST": "0.0.0.0", "PORT": "8000"})
    out["worker"] = {**orch, **json.loads(json.dumps(common)), "command": ["python", "worker_daemon.py"],
                     "deploy": {"replicas": 2}}
    out["worker"]["environment"]["WORKER_POLL_INTERVAL"] = "1.0"

    def mount(volumes: list[dict]) -> list[str]:
        for v in volumes:
            volume_paths.setdefault(v["name"], v["path"])
        return [f"{v['name']}:{v['path']}" for v in volumes]

    for key, service, spec in services:
        block: dict[str, Any] = {**_source_block(spec), "restart": "unless-stopped"}
        if spec.get("command"):
            block["command"] = spec["command"]
        if spec.get("environment"):
            block["environment"] = spec["environment"]
        mounts = mount(spec.get("volumes", []))
        depends: dict[str, Any] = {}
        for index, seed in enumerate(spec.get("seed", []), start=1):
            seed_key = f"{key}-seed-{index}"
            build = spec["build"]
            context = f"{build['git']}#{build['ref']}" + (f":{build['context']}" if build.get("context") else "")
            out[seed_key] = {
                "build": {"context": context, "dockerfile_inline": f"FROM busybox:1.36\nCOPY {seed['from']} /seed\n"},
                "command": ["sh", "-c", "cp -a /seed/. /target/"],
                "volumes": [f"{seed_key}:/target"],
            }
            mounts.append(f"{seed_key}:{seed['to']}")
            depends[seed_key] = {"condition": "service_completed_successfully"}
        for side in spec.get("sidecars", []):
            name = side["name"]
            if name in RESERVED or name in {k for k, _, _ in services}:
                raise HTTPException(status_code=409, detail=f"{service.name} needs a helper named {name}, which clashes with another container in the bundle.")
            if name in sidecars and sidecars[name] != side:
                raise HTTPException(status_code=409, detail=f"Two services need different helper containers both named {name}.")
            sidecars[name] = side
            depends[name] = {"condition": "service_started"}
        if mounts:
            block["volumes"] = mounts
        if depends:
            block["depends_on"] = depends
        out[key] = block
        health.append({"label": service.name, "url": f"http://{key}:{service.internal_port or '8080'}{service.health_path or '/health'}"})

    for name, side in sidecars.items():
        block = {**_source_block(side), "restart": "unless-stopped"}
        for field in ("command", "environment"):
            if side.get(field):
                block[field] = side[field]
        if side.get("privileged"):
            block["privileged"] = True
        if side.get("volumes"):
            block["volumes"] = mount(side["volumes"])
        out[name] = block

    out["runner"] = {
        "image": "python:3.12-slim",
        "profiles": ["run"],
        "command": ["python", "/bundle/runner/run.py"],
        "environment": {"ORCHESTRATOR_URL": "http://orchestrator:8000", "PYTHONUNBUFFERED": "1"},
        "volumes": ["./:/bundle:ro", "./results:/results"] + [f"{name}:{path}" for name, path in volume_paths.items()],
        "depends_on": {"orchestrator": {"condition": "service_started"}, "worker": {"condition": "service_started"}},
    }
    named = sorted(set(volume_paths) | {f"{k}-seed-{i}" for k, _, spec in services for i in range(1, len(spec.get("seed", [])) + 1)})
    if named:
        compose["volumes"] = {name: {} for name in named}
    return compose, health, volume_paths


# ---------------------------------------------------------------- bundle

RUN_SH = """#!/bin/sh
# Runs this solution once on this computer and saves the results in results/.
set -e
cd "$(dirname "$0")"
if ! docker compose version >/dev/null 2>&1; then
  echo "Docker with the compose plugin is needed: https://docs.docker.com/get-docker/" >&2
  exit 1
fi
echo "Building and starting the services. The first time can take a while."
docker compose up -d --build
status=0
docker compose run --rm runner || status=$?
if [ "${KEEP_RUNNING:-0}" != "1" ]; then
  docker compose down
fi
exit $status
"""

RUN_PS1 = """# Runs this solution once on this computer and saves the results in results\\.
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
docker compose version *> $null
if ($LASTEXITCODE -ne 0) { Write-Error "Docker Desktop is needed: https://docs.docker.com/get-docker/"; exit 1 }
Write-Host "Building and starting the services. The first time can take a while."
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose run --rm runner
$status = $LASTEXITCODE
if ($env:KEEP_RUNNING -ne "1") { docker compose down }
exit $status
"""


def _readme(solution: Solution, steps: list[dict], services: list[tuple[str, Service, dict]], check: dict,
            generated: str, has_input: bool) -> str:
    lines = [
        f"# {solution.name}",
        "",
        f"A bundle of this AI-EFFECT solution, downloaded from Solution Studio on {generated[:10]}. "
        "It runs the solution on your own computer: the same services, settings and orchestrator as on the platform.",
        "",
        "## Run it",
        "",
        "You need Docker with the compose plugin (Docker Desktop on Windows and macOS). Then, in this folder:",
        "",
        "```",
        "./run.sh          # Linux and macOS",
        ".\\run.ps1         # Windows PowerShell",
        "```",
        "",
        "The first run builds or downloads every image, which can take a while. Each run then starts the services, "
        "runs the workflow once and saves each step's outputs in `results/<run id>/`, with `run.json` as a summary. "
        "The services stop afterwards; set `KEEP_RUNNING=1` to leave them running. "
        "`docker compose down -v` removes everything, including the data volumes.",
        "",
        "## Input",
        "",
        ("`input.json` holds the run input this bundle was made with. Change it to run with another input."
         if has_input else
         "This bundle was made without a run input. To give one, put a JSON object in `input.json` next to this file."),
        "",
        "## Steps",
        "",
        "| Step | Service | Version | Runs as |",
        "|---|---|---|---|",
    ]
    by_id = {service.id: (key, spec) for key, service, spec in services}
    for number, step in enumerate(steps, start=1):
        key, spec = by_id.get(step["service_id"], ("", {}))
        source = spec.get("image") or (f"built from {spec['build']['git']} at {spec['build']['ref'][:12]}" if spec.get("build") else "")
        lines.append(f"| {number} | {step['name']} | {step['version'] or ''} | `{key}`: {source} |")
    lines += ["", f"Orchestrator: {settings.bundle_orchestrator_image or settings.bundle_orchestrator_git + ' at ' + settings.bundle_orchestrator_ref[:12]}.", ""]
    if check["warnings"]:
        lines += ["## Before you run it", ""] + [f"- {w}" for w in check["warnings"]] + [""]
    lines += [
        "## What is in this folder",
        "",
        "- `compose.yaml`: the services, the orchestrator (with Redis and workers) and the runner.",
        "- `workflow.json`: the workflow as the platform sends it to the orchestrator, with this solution's settings.",
        "- `bundle.json`: what the runner checks before it starts, and where the bundle came from.",
        "- `runner/run.py`: submits the workflow, waits for it and saves the results.",
        "",
        "No keys or passwords are included. The services' own licences apply.",
        "",
    ]
    return "\n".join(lines)


def prepare_bundle(db: Session, solution: Solution, *, run_input: dict | None = None, overrides: dict | None = None,
                   platform_url: str = "") -> dict[str, Any]:
    """What every download target shares: the check, each service's container name and declaration,
    the workflow with hosts rewritten to those names, and the plan the runner reads. Raises 409 when not ready."""
    from app.routers.runs import solution_workflow  # the saved solution as the Builder submits it

    check = bundle_check(db, solution)
    if not check["ready"]:
        raise HTTPException(status_code=409, detail={"message": "This solution cannot be downloaded as a bundle yet.", "check": check})

    keys: dict[str, str] = {}
    services: list[tuple[str, Service, dict]] = []
    for node, service in _steps(db, solution):
        if service.id in keys:
            continue
        key = _slug(service.internal_host or service.container_name or service.name)
        while key in RESERVED or key in keys.values():
            key = f"{key[:36]}-{len(keys) + 1}"
        keys[service.id] = key
        services.append((key, service, get_bundle_spec(service)))

    workflow = solution_workflow(solution, overrides, solution.name)
    compiled = compile_to_wp3_payload(workflow, db)
    by_container = {}
    for step in workflow.nodes:
        if step.service_id in keys:
            service = next(s for _, s, _ in services if s.id == step.service_id)
            by_container[step.container_name] = (keys[step.service_id], service.internal_port or "8080")
    for entry in compiled["dockerinfo"]["docker_info_list"]:
        if entry["container_name"] in by_container:
            entry["ip_address"], entry["port"] = by_container[entry["container_name"]]
    payload = {"blueprint": compiled["blueprint"], "dockerinfo": compiled["dockerinfo"]}
    for key in ("parameters", "node_inputs"):
        if compiled.get(key):
            payload[key] = compiled[key]

    generated = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    health = [{"label": s.name, "url": f"http://{key}:{s.internal_port or '8080'}{s.health_path or '/health'}"} for key, s, _ in services]
    plan = {
        "solution": {"id": solution.id, "name": solution.name},
        "generated_at": generated,
        "platform": platform_url,
        "health": health,
        "services": [{"service_id": s.id, "name": s.name, "version": s.version, "container": key} for key, s, _ in services],
    }
    return {"check": check, "services": services, "payload": payload, "plan": plan, "generated": generated,
            "run_input": run_input, "slug": _slug(solution.name, "solution")}


class ZipWriter:
    """A zip whose files all sit in one folder, with Unix modes kept (run.sh stays executable)."""

    def __init__(self, folder: str):
        self.folder = folder
        self.buffer = io.BytesIO()
        self.archive = zipfile.ZipFile(self.buffer, "w", zipfile.ZIP_DEFLATED)

    def add(self, name: str, text: str, mode: int = 0o644) -> None:
        info = zipfile.ZipInfo(f"{self.folder}/{name}", date_time=datetime.now().timetuple()[:6])
        info.external_attr = (0o100000 | mode) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        self.archive.writestr(info, text)

    def close(self) -> bytes:
        self.archive.close()
        return self.buffer.getvalue()


def build_bundle(db: Session, solution: Solution, *, run_input: dict | None = None, overrides: dict | None = None,
                 platform_url: str = "") -> tuple[bytes, str]:
    """The Docker Compose zip and its file name. Raises 409 when the solution cannot be bundled."""
    prepared = prepare_bundle(db, solution, run_input=run_input, overrides=overrides, platform_url=platform_url)
    services, check, generated = prepared["services"], prepared["check"], prepared["generated"]
    compose, _, _ = build_compose(solution, services)

    folder = prepared["slug"] + "-bundle"
    out = ZipWriter(folder)
    out.add("compose.yaml", "# Generated by AI-EFFECT Solution Studio. Run ./run.sh (or .\\run.ps1) rather than compose directly.\n"
            + to_yaml(compose) + "\n")
    out.add("workflow.json", json.dumps(prepared["payload"], indent=2) + "\n")
    out.add("bundle.json", json.dumps(prepared["plan"], indent=2) + "\n")
    out.add("runner/run.py", RUNNER.read_text(encoding="utf-8"))
    out.add("run.sh", RUN_SH, 0o755)
    out.add("run.ps1", RUN_PS1.replace("\n", "\r\n"))
    out.add("results/README.txt", "Each run saves its outputs here, in a folder named after the run.\n")
    if run_input is not None:
        out.add("input.json", json.dumps(run_input, indent=2) + "\n")
    out.add("README.md", _readme(solution, check["steps"], services, check, generated, run_input is not None))
    return out.close(), f"{folder}.zip"
