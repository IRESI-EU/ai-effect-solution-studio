"""Other places to run a bundle: a Kubernetes cluster, or a fresh cloud VM (docs/DEPLOYMENT_OPTIONS.md).

Both reuse what the Docker bundle is made of (services/bundles.py): the same services, declarations,
workflow and runner. Kubernetes cannot build images, so every service, helper and the orchestrator
must be a published image.
"""

from __future__ import annotations

import base64
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.solution import Solution
from app.services.bundle_spec import get_bundle_spec
from app.services.bundles import RUNNER, ZipWriter, _slug, _steps, build_bundle, bundle_check, prepare_bundle, to_yaml

STORAGE_LABEL = "aie.storage"
CLOUD_INIT_SOFT_LIMIT = 16_000  # AWS refuses user data over 16 KB; other clouds allow more


# ---------------------------------------------------------------- kubernetes

def kubernetes_check(db: Session, solution: Solution) -> dict[str, Any]:
    """The Docker bundle check, plus: everything must be a published image."""
    check = bundle_check(db, solution)
    problems = list(check["problems"])
    if not settings.bundle_orchestrator_image:
        problems.append("The orchestrator has no published image (BUNDLE_ORCHESTRATOR_IMAGE).")
    steps = []
    for step, (_, service) in zip(check["steps"], _steps(db, solution)):
        extra = []
        spec = get_bundle_spec(service) if service is not None else None
        if spec and "build" in spec:
            extra.append("is built from source; Kubernetes needs a published image")
        for side in (spec or {}).get("sidecars", []):
            if "build" in side:
                extra.append(f"needs the helper {side['name']} built from source; Kubernetes needs a published image")
        steps.append({**step, "problems": step["problems"] + extra})
    ready = bool(steps) and not problems and all(not s["problems"] for s in steps)
    return {"ready": ready, "steps": steps, "problems": problems, "warnings": check["warnings"]}


def _name(text: str) -> str:
    """A Kubernetes object name (DNS-1123 label)."""
    return _slug(text, "x")[:40]


def _env(values: dict[str, Any]) -> list[dict[str, str]]:
    return [{"name": k, "value": str(v)} for k, v in values.items()]


def _deployment(namespace: str, name: str, container: dict, *, replicas: int = 1, volumes: list[dict] | None = None,
                shared_storage: bool = False) -> dict:
    labels = {"app": name}
    if shared_storage:
        labels[STORAGE_LABEL] = "shared"
    pod: dict[str, Any] = {"containers": [container]}
    if volumes:
        pod["volumes"] = volumes
    if shared_storage:
        # Volumes are ReadWriteOnce by default, so every pod that shares them runs on the same node.
        pod["affinity"] = {"podAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
            {"labelSelector": {"matchLabels": {STORAGE_LABEL: "shared"}}, "topologyKey": "kubernetes.io/hostname"}]}}
    return {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": name, "namespace": namespace, "labels": {"app": name}},
        "spec": {"replicas": replicas, "selector": {"matchLabels": {"app": name}},
                 "template": {"metadata": {"labels": labels}, "spec": pod}},
    }


def _service(namespace: str, name: str, port: int | None) -> dict:
    # Headless, so a name resolves straight to the pod and any port works (helpers do not declare theirs).
    spec: dict[str, Any] = {"clusterIP": "None", "selector": {"app": name}}
    if port:
        spec["ports"] = [{"name": "http", "port": port, "targetPort": port}]
    return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "namespace": namespace}, "spec": spec}


def _pvc(namespace: str, name: str, size: str = "1Gi") -> dict:
    return {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": name, "namespace": namespace},
            "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": size}}}}


def _docs(items: list[dict]) -> str:
    return "\n---\n".join(to_yaml(item) for item in items) + "\n"


def kubernetes_manifests(prepared: dict) -> tuple[str, str, str, str]:
    """(namespace, solution manifests, runner job, results reader pod)."""
    namespace = _name(f"aie-{prepared['slug']}")
    services = prepared["services"]
    items: list[dict] = [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": namespace}}]
    volume_paths: dict[str, str] = {}

    def claim(volumes: list[dict]) -> tuple[list[dict], list[dict]]:
        mounts, pod_volumes = [], []
        for v in volumes:
            pvc = _name(f"data-{v['name']}")
            volume_paths.setdefault(pvc, v["path"])
            mounts.append({"name": pvc, "mountPath": v["path"]})
            pod_volumes.append({"name": pvc, "persistentVolumeClaim": {"claimName": pvc}})
        return mounts, pod_volumes

    items.append(_deployment(namespace, "redis", {"name": "redis", "image": "redis:7-alpine", "ports": [{"containerPort": 6379}]}))
    items.append(_service(namespace, "redis", 6379))
    orch_env = {"REDIS_URL": "redis://redis:6379"}
    image = settings.bundle_orchestrator_image
    items.append(_deployment(namespace, "orchestrator", {"name": "orchestrator", "image": image,
                             "env": _env({**orch_env, "HOST": "0.0.0.0", "PORT": "8000"}), "ports": [{"containerPort": 8000}]}))
    items.append(_service(namespace, "orchestrator", 8000))
    items.append(_deployment(namespace, "worker", {"name": "worker", "image": image, "command": ["python", "worker_daemon.py"],
                             "env": _env({**orch_env, "WORKER_POLL_INTERVAL": "1.0"})}, replicas=2))

    sidecars: dict[str, dict] = {}
    for key, service, spec in services:
        port = int(service.internal_port or 8080)
        container: dict[str, Any] = {"name": key, "image": spec["image"], "ports": [{"containerPort": port}]}
        if spec.get("command"):
            container["args"] = spec["command"]
        if spec.get("environment"):
            container["env"] = _env(spec["environment"])
        mounts, pod_volumes = claim(spec.get("volumes", []))
        if mounts:
            container["volumeMounts"] = mounts
        items.append(_deployment(namespace, key, container, volumes=pod_volumes, shared_storage=bool(mounts)))
        items.append(_service(namespace, key, port))
        for side in spec.get("sidecars", []):
            sidecars.setdefault(side["name"], side)

    for name, side in sidecars.items():
        container = {"name": name, "image": side["image"]}
        if side.get("command"):
            container["args"] = side["command"]
        if side.get("environment"):
            container["env"] = _env(side["environment"])
        if side.get("privileged"):
            container["securityContext"] = {"privileged": True}
        mounts, pod_volumes = claim(side.get("volumes", []))
        if mounts:
            container["volumeMounts"] = mounts
        items.append(_deployment(namespace, name, container, volumes=pod_volumes, shared_storage=bool(mounts)))
        items.append(_service(namespace, name, None))

    for pvc in sorted(volume_paths):
        items.append(_pvc(namespace, pvc))
    items.append(_pvc(namespace, "results"))

    files = {"workflow.json": json.dumps(prepared["payload"], indent=2), "bundle.json": json.dumps(prepared["plan"], indent=2),
             "run.py": RUNNER.read_text(encoding="utf-8")}
    if prepared["run_input"] is not None:
        files["input.json"] = json.dumps(prepared["run_input"], indent=2)
    items.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "runner", "namespace": namespace}, "data": files})

    mounts = [{"name": "bundle", "mountPath": "/bundle"}, {"name": "results", "mountPath": "/results"}]
    pod_volumes = [{"name": "bundle", "configMap": {"name": "runner", "items":
                    [{"key": k, "path": "runner/run.py" if k == "run.py" else k} for k in files]}},
                   {"name": "results", "persistentVolumeClaim": {"claimName": "results"}}]
    for pvc, path in sorted(volume_paths.items()):
        mounts.append({"name": pvc, "mountPath": path})
        pod_volumes.append({"name": pvc, "persistentVolumeClaim": {"claimName": pvc}})
    affinity = {"podAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
        {"labelSelector": {"matchLabels": {STORAGE_LABEL: "shared"}}, "topologyKey": "kubernetes.io/hostname"}]}}
    job = {
        "apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "runner", "namespace": namespace},
        "spec": {"backoffLimit": 0, "template": {"metadata": {"labels": {STORAGE_LABEL: "shared"}}, "spec": {
            "restartPolicy": "Never", "affinity": affinity, "volumes": pod_volumes,
            "containers": [{"name": "runner", "image": "python:3.12-slim", "command": ["python", "/bundle/runner/run.py"],
                            "env": _env({"ORCHESTRATOR_URL": "http://orchestrator:8000", "PYTHONUNBUFFERED": "1",
                                         "READY_TIMEOUT": "1800"}),
                            "volumeMounts": mounts}]}}},
    }
    reader = {
        "apiVersion": "v1", "kind": "Pod", "metadata": {"name": "results-reader", "namespace": namespace,
                                                         "labels": {STORAGE_LABEL: "shared"}},
        "spec": {"affinity": affinity, "containers": [{"name": "reader", "image": "busybox:1.36", "command": ["sleep", "3600"],
                                                       "volumeMounts": [{"name": "results", "mountPath": "/results"}]}],
                 "volumes": [{"name": "results", "persistentVolumeClaim": {"claimName": "results"}}]},
    }
    return namespace, _docs(items), _docs([job]), _docs([reader])


K8S_RUN_SH = """#!/bin/sh
# Runs this solution once on a Kubernetes cluster and copies the results to results/.
set -e
cd "$(dirname "$0")"
NS="__NAMESPACE__"
KUBECTL="${KUBECTL:-kubectl}"
if ! $KUBECTL version --client >/dev/null 2>&1; then
  echo "kubectl is needed, pointed at your cluster: https://kubernetes.io/docs/tasks/tools/" >&2
  exit 1
fi
echo "Starting the services in namespace $NS. Pulling the images the first time can take a while."
$KUBECTL apply -f solution.yaml
$KUBECTL -n "$NS" wait --for=condition=available deployment --all --timeout="${READY_TIMEOUT:-1800s}"
$KUBECTL -n "$NS" delete job runner --ignore-not-found --wait=true
$KUBECTL -n "$NS" delete pod results-reader --ignore-not-found --wait=true
$KUBECTL apply -f runner-job.yaml
echo "Running the workflow."
status=1
while :; do
  done_count=$($KUBECTL -n "$NS" get job runner -o jsonpath='{.status.succeeded}')
  failed_count=$($KUBECTL -n "$NS" get job runner -o jsonpath='{.status.failed}')
  if [ "$done_count" = "1" ]; then status=0; break; fi
  if [ -n "$failed_count" ] && [ "$failed_count" != "0" ]; then status=1; break; fi
  sleep 5
done
$KUBECTL -n "$NS" logs job/runner || true
$KUBECTL apply -f results-reader.yaml
$KUBECTL -n "$NS" wait --for=condition=ready pod/results-reader --timeout=300s
mkdir -p results
$KUBECTL cp "$NS/results-reader:/results" ./results
$KUBECTL -n "$NS" delete pod results-reader --wait=false
echo "Results are in results/."
if [ "${KEEP_RUNNING:-0}" != "1" ]; then
  $KUBECTL delete namespace "$NS" --wait=false
fi
exit $status
"""


def _k8s_readme(solution: Solution, prepared: dict, check: dict, namespace: str) -> str:
    lines = [
        f"# {solution.name} on Kubernetes",
        "",
        f"Downloaded from AI-EFFECT Solution Studio on {prepared['generated'][:10]}. The same services, settings and "
        "orchestrator as on the platform, as plain Kubernetes manifests for any cluster (AKS, EKS, GKE, k3s, kind, ...).",
        "",
        "## Run it",
        "",
        "You need `kubectl` pointed at a cluster that can pull public images and has a default storage class. Then:",
        "",
        "```",
        "./run.sh",
        "```",
        "",
        f"It creates the namespace `{namespace}`, starts the services, runs the workflow once as a Job and copies each "
        "step's outputs to `results/`. Then it deletes the namespace; set `KEEP_RUNNING=1` to keep it. "
        "Without the script: `kubectl apply -f solution.yaml`, then `kubectl apply -f runner-job.yaml`.",
        "",
        "## Good to know",
        "",
        "- Shared folders are `ReadWriteOnce` volumes, so the pods that share them are kept on one node. "
        "With a `ReadWriteMany` storage class you can change `accessModes` and drop the `podAffinity`.",
        "- No ports are exposed outside the cluster. `kubectl -n " + namespace + " port-forward svc/orchestrator 8000` "
        "reaches the orchestrator.",
        "- No keys or passwords are included. The services' own licences apply.",
    ]
    if check["warnings"]:
        lines += ["", "## Before you run it", ""] + [f"- {w}" for w in check["warnings"]]
        if any("privileged" in w for w in check["warnings"]):
            lines.append("- Privileged helpers need a namespace that allows them (Pod Security `privileged`).")
    lines += ["", "## Images", ""]
    for key, service, spec in prepared["services"]:
        lines.append(f"- `{key}` ({service.name} {service.version or ''}): `{spec['image']}`")
        for side in spec.get("sidecars", []):
            lines.append(f"- `{side['name']}` (helper): `{side['image']}`")
    lines += [f"- `orchestrator`, `worker`: `{settings.bundle_orchestrator_image}`", ""]
    return "\n".join(lines)


def build_kubernetes(db: Session, solution: Solution, *, run_input: dict | None = None, overrides: dict | None = None,
                     platform_url: str = "") -> tuple[bytes, str]:
    check = kubernetes_check(db, solution)
    if not check["ready"]:
        raise HTTPException(status_code=409, detail={"message": "This solution cannot be downloaded for Kubernetes yet.", "check": check})
    prepared = prepare_bundle(db, solution, run_input=run_input, overrides=overrides, platform_url=platform_url)
    namespace, manifests, job, reader = kubernetes_manifests(prepared)
    folder = prepared["slug"] + "-kubernetes"
    header = "# Generated by AI-EFFECT Solution Studio. See README.md.\n"
    out = ZipWriter(folder)
    out.add("solution.yaml", header + manifests)
    out.add("runner-job.yaml", header + job)
    out.add("results-reader.yaml", header + reader)
    out.add("run.sh", K8S_RUN_SH.replace("__NAMESPACE__", namespace), 0o755)
    out.add("README.md", _k8s_readme(solution, prepared, check, namespace))
    return out.close(), f"{folder}.zip"


# ---------------------------------------------------------------- cloud VM

def build_cloud_init(db: Session, solution: Solution, *, run_input: dict | None = None, overrides: dict | None = None,
                     platform_url: str = "") -> tuple[str, str]:
    """A cloud-init file that turns a fresh Ubuntu VM on any cloud into a running bundle."""
    data, filename = build_bundle(db, solution, run_input=run_input, overrides=overrides, platform_url=platform_url)
    folder = filename[:-4]
    slug = folder[: -len("-bundle")]
    encoded = base64.b64encode(data).decode()
    lines = [
        "#cloud-config",
        f"# {solution.name}: runs this AI-EFFECT solution once on a fresh Ubuntu 22.04 or 24.04 VM.",
        "# Generated by AI-EFFECT Solution Studio. Give this file as the VM's user data, for example:",
        f"#   AWS:     aws ec2 run-instances --image-id <ubuntu ami> --instance-type t3.large --user-data file://{slug}-cloud-init.yaml",
        f"#   Azure:   az vm create -g <group> -n {slug[:40]} --image Ubuntu2404 --size Standard_D2s_v5 --custom-data {slug}-cloud-init.yaml",
        f"#   Google:  gcloud compute instances create {slug[:40]} --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud --metadata-from-file=user-data={slug}-cloud-init.yaml",
        "#   Others (Hetzner, OVHcloud, Scaleway, OpenStack): paste it into the user data / cloud-init field.",
        f"# Progress: /var/log/ai-effect-bundle.log. Results: /opt/ai-effect/{folder}/results/. Exit code: results/exit-code.",
        "# No keys or passwords are included.",
        "package_update: true",
        "packages:",
        "  - docker.io",
        "  - docker-compose-v2",
        "  - unzip",
        "write_files:",
        "  - path: /opt/ai-effect/bundle.zip",
        "    encoding: b64",
        "    permissions: \"0644\"",
        f"    content: {encoded}",
        "runcmd:",
        "  - systemctl enable --now docker",
        f"  - [sh, -c, \"cd /opt/ai-effect && unzip -o -q bundle.zip && cd {folder} && (./run.sh > /var/log/ai-effect-bundle.log 2>&1; echo $? > results/exit-code)\"]",
        "",
    ]
    text = "\n".join(lines)
    if len(text.encode()) > CLOUD_INIT_SOFT_LIMIT:
        text = text.replace("# No keys or passwords are included.\n",
                            "# No keys or passwords are included.\n# This file is over 16 KB, which AWS refuses as user data; Azure, Google and most others accept it.\n")
    return text, f"{slug}-cloud-init.yaml"