"""How to run a portable service somewhere else: the image or source, and what it needs.

Stored in ``service.interface_contract["bundle"]``. Used to build a downloadable bundle
(Docker Compose) of a solution whose services are all portable. See docs/BUNDLES.md.

    {
      "image": "ghcr.io/iresi-eu/germany-data-provider:2026-12",   # a pullable image, or
      "build": {                                                    # built from public source
        "git": "https://github.com/AI-EFFECT/ai-effect-wp3.git",
        "ref": "b12cf2fce9b21f0d97d039514fc9d5a4a92681c3",
        "context": "use-cases",
        "dockerfile": "germany-node/services/data_provider/Dockerfile"
      },
      "environment": {"PORT": "8080"},                              # no secrets
      "volumes": [{"name": "shared", "path": "/shared"}],           # shared between the bundle's containers
      "seed": [{"from": "germany-node/data", "to": "/data"}],       # files from the source, copied in (build only)
      "sidecars": [                                                 # helper containers the service calls
        {"name": "villas-node", "image": "...", "command": ["node"], "privileged": true,
         "volumes": [{"name": "shared", "path": "/shared"}]}
      ],
      "notes": "Needs about 4 GB of disk for the VILLASnode image."
    }
"""

from __future__ import annotations

import re
from typing import Any

BUNDLE_KEY = "bundle"

IMAGE_RE = re.compile(r"^[a-z0-9]+(?:[._/-][a-z0-9]+)*(?::[0-9]+)?(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?$")
GIT_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?/[A-Za-z0-9._~/-]+$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
SECRET_WORDS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD", "CREDENTIAL")
MAX_ENV = 30
MAX_VOLUMES = 10
MAX_SEED = 10
MAX_SIDECARS = 5
MAX_COMMAND = 20


class BundleSpecError(ValueError):
    """Raised when a bundle declaration is malformed."""


def _relative_path(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BundleSpecError(f"{where} must be a path inside the source")
    value = value.strip().strip("/")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts) or "\\" in value or len(value) > 300:
        raise BundleSpecError(f"{where} must be a plain relative path (no '..')")
    return value


def _container_path(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 200:
        raise BundleSpecError(f"{where} must be an absolute path in the container, e.g. /shared")
    parts = value.rstrip("/").split("/")[1:]
    if not parts or any(part in ("", ".", "..") for part in parts) or "\\" in value or ":" in value:
        raise BundleSpecError(f"{where} must be a plain absolute path (no '..'), and not /")
    return "/" + "/".join(parts)


def _source(raw: dict, where: str) -> dict[str, Any]:
    image, build = raw.get("image"), raw.get("build")
    if bool(image) == bool(build):
        raise BundleSpecError(f"{where}: give either an image or a build source, not both")
    if image:
        if not isinstance(image, str) or not IMAGE_RE.match(image.strip()) or len(image) > 250:
            raise BundleSpecError(f"{where}: image must be a pullable image reference, e.g. ghcr.io/org/name:tag")
        return {"image": image.strip()}
    if not isinstance(build, dict):
        raise BundleSpecError(f"{where}: build must be an object with git, ref, context and dockerfile")
    unknown = set(build) - {"git", "ref", "context", "dockerfile"}
    if unknown:
        raise BundleSpecError(f"{where}: unknown build fields: {', '.join(sorted(unknown))}")
    git = build.get("git")
    if not isinstance(git, str) or not GIT_RE.match(git.strip()) or len(git) > 250:
        raise BundleSpecError(f"{where}: build.git must be a public https git address")
    ref = build.get("ref")
    if not isinstance(ref, str) or not REF_RE.match(ref.strip()) or ".." in ref:
        raise BundleSpecError(f"{where}: build.ref must be a commit, tag or branch (a commit keeps the bundle reproducible)")
    out = {"git": git.strip(), "ref": ref.strip()}
    if build.get("context"):
        out["context"] = _relative_path(build["context"], f"{where}: build.context")
    out["dockerfile"] = _relative_path(build.get("dockerfile") or "Dockerfile", f"{where}: build.dockerfile")
    return {"build": out}


def _environment(raw: Any, where: str) -> dict[str, str]:
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or len(raw) > MAX_ENV:
        raise BundleSpecError(f"{where}: environment must be an object of at most {MAX_ENV} variables")
    out = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not ENV_RE.match(name):
            raise BundleSpecError(f"{where}: environment variable names are upper case, e.g. PORT")
        if any(word in name for word in SECRET_WORDS):
            raise BundleSpecError(f"{where}: {name} looks like a secret; bundles are shared, so leave secrets out")
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise BundleSpecError(f"{where}: {name} must be text or a number")
        value = str(value)
        if len(value) > 500 or "\n" in value:
            raise BundleSpecError(f"{where}: {name} must be one line of at most 500 characters")
        out[name] = value
    return out


def _volumes(raw: Any, where: str) -> list[dict[str, str]]:
    if raw in (None, []):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_VOLUMES:
        raise BundleSpecError(f"{where}: volumes must be a list of at most {MAX_VOLUMES}")
    out, paths = [], set()
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"name", "path"}:
            raise BundleSpecError(f"{where}: each volume is {{\"name\": ..., \"path\": ...}}")
        name = item.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise BundleSpecError(f"{where}: volume names are lower case letters, digits and '-', e.g. shared")
        path = _container_path(item.get("path"), f"{where}: volume {name} path")
        if path in paths:
            raise BundleSpecError(f"{where}: two volumes at {path}")
        paths.add(path)
        out.append({"name": name, "path": path})
    return out


def _command(raw: Any, where: str) -> list[str] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw or len(raw) > MAX_COMMAND or not all(isinstance(x, str) and 0 < len(x) <= 200 for x in raw):
        raise BundleSpecError(f"{where}: command must be a list of up to {MAX_COMMAND} words")
    return list(raw)


def normalize_bundle_spec(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BundleSpecError("the bundle declaration must be an object")
    unknown = set(raw) - {"image", "build", "environment", "volumes", "seed", "sidecars", "command", "notes"}
    if unknown:
        raise BundleSpecError(f"unknown bundle fields: {', '.join(sorted(unknown))}")
    out = _source(raw, "service")
    env = _environment(raw.get("environment"), "service")
    if env:
        out["environment"] = env
    command = _command(raw.get("command"), "service")
    if command:
        out["command"] = command
    volumes = _volumes(raw.get("volumes"), "service")
    seed = raw.get("seed")
    if seed:
        if "build" not in out:
            raise BundleSpecError("seed copies files from the build source, so it needs a build source")
        if not isinstance(seed, list) or len(seed) > MAX_SEED:
            raise BundleSpecError(f"seed must be a list of at most {MAX_SEED}")
        seeds = []
        for item in seed:
            if not isinstance(item, dict) or set(item) - {"from", "to"}:
                raise BundleSpecError("each seed is {\"from\": <path in the source>, \"to\": <path in the container>}")
            to = _container_path(item.get("to"), "seed to")
            if any(v["path"] == to for v in volumes) or any(s["to"] == to for s in seeds):
                raise BundleSpecError(f"seed to {to} is already used")
            seeds.append({"from": _relative_path(item.get("from"), "seed from"), "to": to})
        out["seed"] = seeds
    if volumes:
        out["volumes"] = volumes
    sidecars = raw.get("sidecars")
    if sidecars:
        if not isinstance(sidecars, list) or len(sidecars) > MAX_SIDECARS:
            raise BundleSpecError(f"sidecars must be a list of at most {MAX_SIDECARS}")
        names, items = set(), []
        for item in sidecars:
            if not isinstance(item, dict):
                raise BundleSpecError("each sidecar is an object")
            unknown = set(item) - {"name", "image", "build", "command", "environment", "volumes", "privileged"}
            if unknown:
                raise BundleSpecError(f"unknown sidecar fields: {', '.join(sorted(unknown))}")
            name = item.get("name")
            if not isinstance(name, str) or not NAME_RE.match(name) or name in names:
                raise BundleSpecError("each sidecar needs a distinct name: lower case letters, digits and '-'")
            names.add(name)
            where = f"sidecar {name}"
            side = {"name": name, **_source(item, where)}
            command = _command(item.get("command"), where)
            if command:
                side["command"] = command
            env = _environment(item.get("environment"), where)
            if env:
                side["environment"] = env
            vols = _volumes(item.get("volumes"), where)
            if vols:
                side["volumes"] = vols
            if item.get("privileged") is not None:
                if not isinstance(item["privileged"], bool):
                    raise BundleSpecError(f"{where}: privileged must be true or false")
                if item["privileged"]:
                    side["privileged"] = True
            items.append(side)
        out["sidecars"] = items
    notes = raw.get("notes")
    if notes:
        if not isinstance(notes, str) or len(notes.strip()) > 500:
            raise BundleSpecError("notes must be text of at most 500 characters")
        out["notes"] = notes.strip()
    return out


def get_bundle_spec(service: Any) -> dict[str, Any] | None:
    """The service's declaration, or None when it has none (or a stored one no longer validates)."""
    contract = service.interface_contract if isinstance(service.interface_contract, dict) else {}
    stored = contract.get(BUNDLE_KEY)
    if not isinstance(stored, dict):
        return None
    try:
        return normalize_bundle_spec(stored)
    except BundleSpecError:
        return None