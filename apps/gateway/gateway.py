"""AI-EFFECT gateway for node-hosted services.

One small program, two roles:

hub   Runs on the AI-EFFECT server, on the services network. The orchestrator
      calls it like any local service (http://<name>:<port>/control/...). It
      looks up <name> in its approved routes and forwards the call over HTTPS
      to the node, adding that route's key.

node  Runs at the node, next to the service. It accepts only calls that carry
      the key, and passes them to the service on the node's own network.

Only the control interface and the health check are forwarded:
    POST /control/execute    GET /control/status/{id}    GET /control/output/{id}
    GET  /health             (forwarded to the route's health path)

Data relay ("relay_files": true). Steps on the hub hand data to each other as
files on a shared disk (file:///data/...). A node cannot read the hub's disk and
the hub cannot read the node's, so the two gateways carry the files across:

    hub   input file on the hub disk  -> inline copy  -> node writes it to the
          same path on its disk and passes the service a file reference
    node  output file on the node disk -> inline copy -> hub writes it to the
          same path on the hub disk and hands the orchestrator a file reference

A result often comes with files written next to it (task_1.json and
task_1_network_001.svg): files in the same folder whose names start with the
result's name and "_" travel with it.

Paths travel relative to each side's data folder, so the hub and the node may
use different folders. Files over 5 MiB, or outside the data folder, are refused.

Configuration is a JSON file (GATEWAY_CONFIG, default /config/gateway.json).
Keys are never in the file: each route names the environment variable that
holds its key. See apps/gateway/README.md.
"""

from __future__ import annotations

import base64
import hmac
import http.client
import json
import logging
import os
import re
import ssl
import sys
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

KEY_HEADER = "X-AI-Effect-Gateway-Key"
MAX_BODY_BYTES = 10 * 1024 * 1024
CONTROL_PATHS = (
    ("POST", re.compile(r"^/control/execute$")),
    ("GET", re.compile(r"^/control/status/[A-Za-z0-9._:-]{1,200}$")),
    ("GET", re.compile(r"^/control/output/[A-Za-z0-9._:-]{1,200}$")),
)
HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "host", "content-length", KEY_HEADER.lower(),
}

RELAY_KEY = "ai_effect_relay_path"
COMPANIONS_KEY = "ai_effect_relay_companions"
RELAY_MAX_BYTES = 5 * 1024 * 1024   # all files of one reference together
MAX_COMPANIONS = 50

log = logging.getLogger("gateway")


class ConfigError(ValueError):
    pass


class RelayError(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    """Where calls go and how they are authenticated."""

    url: str                 # base URL, e.g. https://node.example.org/ai-effect
    key: str                 # key added (hub) or required (node)
    timeout: float = 60.0
    health_path: str = "/health"
    ca_file: str | None = None
    data_dir: str | None = None   # set when files are relayed

    @property
    def parts(self):
        return urlsplit(self.url)


def _key_from_env(name: str, where: str) -> str:
    if not name or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", name):
        raise ConfigError(f"{where}: key_env must name an environment variable, e.g. PILOT_NODE_KEY")
    value = os.environ.get(name, "")
    if len(value) < 32:
        raise ConfigError(f"{where}: environment variable {name} must hold a key of at least 32 characters")
    return value


def _target(raw: dict, where: str, allow_http: bool) -> Target:
    url = str(raw.get("target") or raw.get("upstream") or "").rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ConfigError(f"{where}: needs an https:// URL")
    if parts.scheme == "http" and not allow_http:
        raise ConfigError(f"{where}: plain http is only allowed with \"allow_http\": true")
    if parts.query or parts.fragment or parts.username:
        raise ConfigError(f"{where}: the URL may not contain a query, fragment or credentials")
    health = str(raw.get("health_path") or "/health")
    if not health.startswith("/") or "//" in health or "?" in health:
        raise ConfigError(f"{where}: health_path must be a plain path such as /health")
    timeout = float(raw.get("timeout", 60))
    if not 1 <= timeout <= 600:
        raise ConfigError(f"{where}: timeout must be between 1 and 600 seconds")
    data_dir = None
    if raw.get("relay_files"):
        data_dir = str(raw.get("data_dir") or "/data")
        if not os.path.isabs(data_dir) or os.path.realpath(data_dir) == "/":
            raise ConfigError(f"{where}: data_dir must be an absolute folder other than /")
    return Target(url=url, key=_key_from_env(str(raw.get("key_env") or ""), where), timeout=timeout,
                  health_path=health, ca_file=raw.get("ca_file"), data_dir=data_dir)


@dataclass(frozen=True)
class Config:
    mode: str
    routes: dict              # hub: service name -> Target at the node
    upstream: Target | None   # node: the local service


def load_config(raw: dict) -> Config:
    mode = raw.get("mode")
    if mode == "hub":
        routes_raw = raw.get("routes") or {}
        if not isinstance(routes_raw, dict) or not routes_raw:
            raise ConfigError("hub mode needs at least one route")
        routes = {}
        for name, route in routes_raw.items():
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", name):
                raise ConfigError(f"route name {name!r}: use lower-case letters, digits and dashes")
            routes[name] = _target(route, f"route {name}", bool(route.get("allow_http")))
        return Config("hub", routes, None)
    if mode == "node":
        return Config("node", {}, _target(raw, "upstream", True))
    raise ConfigError("mode must be \"hub\" or \"node\"")


def allowed(method: str, path: str, health_path: str) -> bool:
    if method == "GET" and path == health_path:
        return True
    return any(method == m and pattern.match(path) for m, pattern in CONTROL_PATHS)


def _inside(data_dir: str, path: str) -> str:
    if path.startswith("file://"):
        path = path[len("file://"):]
    root = os.path.realpath(data_dir)
    real = os.path.realpath(path)
    if not real.startswith(root + os.sep):
        raise RelayError(f"{path} is outside the relayed data folder")
    return real


def _companions(real: str) -> list:
    folder, name = os.path.split(real)
    stem = os.path.splitext(name)[0] + "_"
    found = []
    for entry in sorted(os.listdir(folder)):
        candidate = os.path.join(folder, entry)
        if entry.startswith(stem) and entry != name and os.path.isfile(candidate) and not os.path.islink(candidate):
            found.append(candidate)
    if len(found) > MAX_COMPANIONS:
        raise RelayError(f"more than {MAX_COMPANIONS} companion files")
    return found


def file_to_inline(ref: dict, data_dir: str, with_companions: bool = False) -> dict:
    root = os.path.realpath(data_dir)
    real = _inside(data_dir, ref.get("uri") or "")
    if not os.path.isfile(real):
        raise RelayError(f"{ref.get('uri')} is not a file that can be relayed")
    extra = _companions(real) if with_companions else []
    total = os.path.getsize(real) + sum(os.path.getsize(path) for path in extra)
    if total > RELAY_MAX_BYTES:
        raise RelayError(f"{ref.get('uri')} and its companion files are larger than 5 MiB and cannot be relayed")
    with open(real, "rb") as handle:
        data = handle.read()
    metadata = {**(ref.get("metadata") or {}), RELAY_KEY: os.path.relpath(real, root)}
    if extra:
        companions = []
        for path in extra:
            with open(path, "rb") as handle:
                companions.append({"path": os.path.relpath(path, root), "data": base64.b64encode(handle.read()).decode()})
        metadata[COMPANIONS_KEY] = companions
    return {**ref, "protocol": "inline", "uri": base64.b64encode(data).decode(), "size_bytes": len(data), "metadata": metadata}


def _write_relayed(data_dir: str, relative: str, encoded: str) -> str:
    if os.path.isabs(relative):
        raise RelayError("relayed paths must be relative to the data folder")
    target = os.path.join(data_dir, relative)
    real = _inside(data_dir, target)
    try:
        data = base64.b64decode(encoded or "", validate=True)
    except ValueError as error:
        raise RelayError("relayed data is not valid base64") from error
    if len(data) > RELAY_MAX_BYTES:
        raise RelayError("relayed data is larger than 5 MiB")
    os.makedirs(os.path.dirname(real), exist_ok=True)
    with open(real, "wb") as handle:
        handle.write(data)
    return target


def inline_to_file(ref: dict, data_dir: str) -> dict:
    metadata = dict(ref.get("metadata") or {})
    relative = str(metadata.pop(RELAY_KEY))
    companions = metadata.pop(COMPANIONS_KEY, None) or []
    if not isinstance(companions, list) or len(companions) > MAX_COMPANIONS:
        raise RelayError("invalid companion files")
    target = _write_relayed(data_dir, relative, ref.get("uri") or "")
    for companion in companions:
        if not isinstance(companion, dict):
            raise RelayError("invalid companion files")
        _write_relayed(data_dir, str(companion.get("path") or ""), str(companion.get("data") or ""))
    out = {**ref, "protocol": "file", "uri": target, "metadata": metadata}
    out.pop("size_bytes", None)
    return out


def _relay_ref(ref, data_dir: str, pack: bool, with_companions: bool = False):
    if not isinstance(ref, dict):
        return ref
    try:
        if pack and ref.get("protocol") == "file":
            return file_to_inline(ref, data_dir, with_companions)
        if not pack and ref.get("protocol") == "inline" and RELAY_KEY in (ref.get("metadata") or {}):
            return inline_to_file(ref, data_dir)
    except OSError as error:
        raise RelayError(f"could not read or write the file ({error.strerror})") from error
    return ref


def relay_request(body: bytes, data_dir: str, pack: bool) -> bytes:
    """Inputs of /control/execute: pack (file -> inline) at the hub, unpack at the node."""
    document = json.loads(body or b"{}")
    if isinstance(document.get("inputs"), list):
        document["inputs"] = [_relay_ref(ref, data_dir, pack) for ref in document["inputs"]]
    return json.dumps(document).encode()


def relay_response(data: bytes, data_dir: str, pack: bool) -> bytes:
    """The output of /control/execute or /control/output: pack at the node, unpack at the hub."""
    document = json.loads(data or b"null")
    if isinstance(document, dict) and isinstance(document.get("output"), dict):
        document["output"] = _relay_ref(document["output"], data_dir, pack, with_companions=True)
    return json.dumps(document).encode()


def forward(target: Target, method: str, path: str, query: str, headers: dict, body: bytes, add_key: bool):
    parts = target.parts
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if parts.scheme == "https":
        context = ssl.create_default_context(cafile=target.ca_file) if target.ca_file else ssl.create_default_context()
        connection = http.client.HTTPSConnection(parts.hostname, port, timeout=target.timeout, context=context)
    else:
        connection = http.client.HTTPConnection(parts.hostname, port, timeout=target.timeout)
    out = {k: v for k, v in headers.items() if k.lower() not in HOP_HEADERS}
    if add_key:
        out[KEY_HEADER] = target.key
    if body:
        out["Content-Length"] = str(len(body))
    full_path = (parts.path or "") + path + (f"?{query}" if query else "")
    try:
        connection.request(method, full_path, body=body or None, headers=out)
        response = connection.getresponse()
        data = response.read(MAX_BODY_BYTES + 1)
        if len(data) > MAX_BODY_BYTES:
            return 502, {"Content-Type": "application/json"}, _json({"detail": "The remote response is larger than 10 MiB."})
        keep = {k: v for k, v in response.getheaders() if k.lower() not in HOP_HEADERS}
        return response.status, keep, data
    finally:
        connection.close()


def _json(value) -> bytes:
    return json.dumps(value).encode()


def make_handler(config: Config):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ai-effect-gateway/1"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # one line per call is written in _handle instead
            return

        def _send(self, status: int, headers: dict, body: bytes):
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _error(self, status: int, detail: str):
            self._send(status, {"Content-Type": "application/json"}, _json({"detail": detail}))

        def _handle(self):
            started = time.monotonic()
            split = urlsplit(self.path)
            path, query = split.path, split.query
            name = (self.headers.get("Host") or "").split(":")[0].lower()
            status = 500
            try:
                if path == "/_gateway/health" and self.command == "GET":
                    status = 200
                    info = {"status": "ok", "mode": config.mode}
                    if config.mode == "hub":
                        info["routes"] = sorted(config.routes)
                    return self._send(200, {"Content-Type": "application/json"}, _json(info))

                if config.mode == "hub":
                    target = config.routes.get(name)
                    if target is None:
                        status = 404
                        return self._error(404, f"No node-hosted service is configured for '{name}'.")
                    check_health = "/health"
                else:
                    target = config.upstream
                    supplied = self.headers.get(KEY_HEADER, "")
                    if not supplied or not hmac.compare_digest(supplied.encode(), target.key.encode()):
                        status = 401
                        return self._error(401, "Missing or wrong gateway key.")
                    check_health = target.health_path

                if not allowed(self.command, path, check_health):
                    status = 403
                    return self._error(403, "Only the control interface and the health check are forwarded.")
                # The orchestrator and the readiness check ask the hub for /health;
                # the node's own health path may differ.
                remote_path = target.health_path if (config.mode == "hub" and path == "/health") else path

                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY_BYTES:
                    status = 413
                    return self._error(413, "The request is larger than 10 MiB.")
                body = self.rfile.read(length) if length else b""
                headers = {k: v for k, v in self.headers.items()}
                relay = target.data_dir if path.startswith("/control/") else None
                hub = config.mode == "hub"
                if relay and self.command == "POST":
                    body = relay_request(body, relay, pack=hub)
                status, out_headers, data = forward(target, self.command, remote_path, query, headers, body, add_key=hub)
                if relay and status == 200 and (path == "/control/execute" or path.startswith("/control/output/")):
                    data = relay_response(data, relay, pack=not hub)
                    out_headers = {k: v for k, v in out_headers.items() if k.lower() != "content-length"}
                return self._send(status, out_headers, data)
            except RelayError as error:
                status = 422
                return self._error(422, f"Data relay: {error}")
            except json.JSONDecodeError:
                status = 502
                return self._error(502, "Data relay: the message was not valid JSON.")
            except (TimeoutError, OSError, http.client.HTTPException) as error:
                timed_out = isinstance(error, TimeoutError) or "timed out" in str(error)
                status = 504 if timed_out else 502
                where = "node" if config.mode == "hub" else "service"
                return self._error(status, f"The {where} did not answer in time." if timed_out else f"The {where} could not be reached.")
            finally:
                log.info("%s %s %s %s %d %dms", config.mode, name or "-", self.command, path, status,
                         (time.monotonic() - started) * 1000)

        do_GET = _handle
        do_POST = _handle

        def do_PUT(self):
            self._error(405, "Method not allowed.")

        do_DELETE = do_PATCH = do_PUT

    return Handler


def serve(config: Config, host: str = "0.0.0.0", port: int = 8080) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(config))
    server.daemon_threads = True
    return server


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
    path = os.environ.get("GATEWAY_CONFIG", "/config/gateway.json")
    try:
        with open(path, encoding="utf-8") as handle:
            config = load_config(json.load(handle))
    except (OSError, ValueError) as error:
        print(f"gateway: cannot start: {error}", file=sys.stderr)
        return 2
    port = int(os.environ.get("GATEWAY_PORT", "8080"))
    log.info("gateway starting in %s mode on port %d (%s)", config.mode, port,
             ", ".join(sorted(config.routes)) if config.mode == "hub" else config.upstream.url)
    serve(config, port=port).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())