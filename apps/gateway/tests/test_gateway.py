"""The gateway end to end: hub gateway -> node gateway -> a fake control-interface service."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import gateway

KEY = "k" * 40


class FakeService(BaseHTTPRequestHandler):
    """A tiny control-interface service that records what it received."""

    seen = []

    def log_message(self, *args):
        return

    def _reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        FakeService.seen.append(("GET", self.path, dict(self.headers)))
        if self.path == "/healthz":
            return self._reply(200, {"status": "healthy"})
        if self.path.startswith("/control/status/"):
            return self._reply(200, {"status": "complete"})
        if self.path.startswith("/control/output/"):
            return self._reply(200, {"output": {"protocol": "inline", "uri": "e30=", "format": "json"}})
        if self.path == "/slow":
            time.sleep(3)
        return self._reply(404, {"detail": "not here"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        FakeService.seen.append(("POST", self.path, dict(self.headers), body))
        return self._reply(200, {"task_id": "t-1", "status": "running", "echo": body})


def start(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


@pytest.fixture
def chain(monkeypatch):
    """Service <- node gateway <- hub gateway, all on localhost."""
    monkeypatch.setenv("PILOT_NODE_KEY", KEY)
    FakeService.seen = []
    service = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeService))
    node = start(gateway.serve(gateway.load_config({
        "mode": "node", "upstream": f"http://127.0.0.1:{service.server_port}",
        "key_env": "PILOT_NODE_KEY", "health_path": "/healthz",
    }), "127.0.0.1", 0))
    hub = start(gateway.serve(gateway.load_config({
        "mode": "hub",
        "routes": {"pilot-node-svc": {"target": f"http://127.0.0.1:{node.server_port}", "key_env": "PILOT_NODE_KEY",
                                      "allow_http": True, "health_path": "/healthz", "timeout": 2}},
    }), "127.0.0.1", 0))
    yield {"service": service, "node": node, "hub": hub}
    for server in (hub, node, service):
        server.shutdown()


def call(port, method, path, host="pilot-node-svc:8080", body=None, headers=None):
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Host": host, "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null")


def test_the_control_interface_passes_through_the_whole_chain(chain):
    hub = chain["hub"].server_port
    status, body = call(hub, "POST", "/control/execute", body={"method": "Run", "inputs": [], "parameters": {"x": 1}})
    assert status == 200 and body["task_id"] == "t-1" and body["echo"]["parameters"] == {"x": 1}
    assert call(hub, "GET", "/control/status/t-1") == (200, {"status": "complete"})
    assert call(hub, "GET", "/control/output/t-1")[1]["output"]["protocol"] == "inline"
    # The service never sees the key.
    assert all(gateway.KEY_HEADER.lower() not in {k.lower() for k in seen[2]} for seen in FakeService.seen)


def test_health_is_mapped_to_the_node_health_path(chain):
    assert call(chain["hub"].server_port, "GET", "/health") == (200, {"status": "healthy"})
    assert FakeService.seen[-1][1] == "/healthz"


def test_only_the_control_interface_is_forwarded(chain):
    hub = chain["hub"].server_port
    assert call(hub, "GET", "/admin")[0] == 403
    assert call(hub, "POST", "/control/status/t-1")[0] == 403
    assert call(hub, "GET", "/control/status/../../etc")[0] == 403
    assert call(hub, "PUT", "/control/execute", body={})[0] == 405
    assert FakeService.seen == []


def test_unknown_names_are_refused(chain):
    status, body = call(chain["hub"].server_port, "POST", "/control/execute", host="somewhere-else:8080", body={})
    assert status == 404 and "somewhere-else" in body["detail"]


def test_the_node_refuses_calls_without_the_key(chain):
    node = chain["node"].server_port
    assert call(node, "POST", "/control/execute", body={})[0] == 401
    assert call(node, "POST", "/control/execute", body={}, headers={gateway.KEY_HEADER: "x" * 40})[0] == 401
    assert call(node, "POST", "/control/execute", body={}, headers={gateway.KEY_HEADER: KEY})[0] == 200


def test_unreachable_node_gives_502(chain, monkeypatch):
    monkeypatch.setenv("DEAD_NODE_KEY", KEY)
    hub = start(gateway.serve(gateway.load_config({
        "mode": "hub", "routes": {"dead-node": {"target": "http://127.0.0.1:9", "key_env": "DEAD_NODE_KEY", "allow_http": True}},
    }), "127.0.0.1", 0))
    try:
        status, body = call(hub.server_port, "GET", "/health", host="dead-node:8080")
        assert status == 502 and "could not be reached" in body["detail"]
    finally:
        hub.shutdown()


def test_gateway_health_lists_routes(chain):
    assert call(chain["hub"].server_port, "GET", "/_gateway/health") == (200, {"status": "ok", "mode": "hub", "routes": ["pilot-node-svc"]})


@pytest.mark.parametrize("raw, message", [
    ({"mode": "hub", "routes": {}}, "at least one route"),
    ({"mode": "hub", "routes": {"Bad Name": {"target": "https://x.org", "key_env": "PILOT_NODE_KEY"}}}, "lower-case"),
    ({"mode": "hub", "routes": {"svc": {"target": "http://x.org", "key_env": "PILOT_NODE_KEY"}}}, "allow_http"),
    ({"mode": "hub", "routes": {"svc": {"target": "https://x.org", "key_env": "MISSING_KEY"}}}, "at least 32"),
    ({"mode": "hub", "routes": {"svc": {"target": "https://u:p@x.org", "key_env": "PILOT_NODE_KEY"}}}, "credentials"),
    ({"mode": "relay"}, "mode must be"),
])
def test_bad_configuration_is_refused(raw, message, monkeypatch):
    monkeypatch.setenv("PILOT_NODE_KEY", KEY)
    monkeypatch.delenv("MISSING_KEY", raising=False)
    with pytest.raises(gateway.ConfigError, match=message):
        gateway.load_config(raw)

# ---------------------------------------------------------------- data relay


class FileService(BaseHTTPRequestHandler):
    # Reads its input file from its own disk and writes its output file there, like the Danish services.
    data_dir = None

    def log_message(self, *args):
        return

    def do_POST(self):
        import os
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        source = request["inputs"][0]
        assert source["protocol"] == "file" and source["uri"].startswith(FileService.data_dir)
        with open(source["uri"]) as handle:
            value = json.load(handle)["n"]
        out_dir = os.path.join(FileService.data_dir, request["workflow_id"])
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, "out.json")
        with open(out_path, "w") as handle:
            json.dump({"n": value * 10}, handle)
        with open(os.path.join(out_dir, "out_drawing_001.svg"), "w") as handle:
            handle.write("<svg/>")
        with open(os.path.join(out_dir, "other.txt"), "w") as handle:
            handle.write("not a companion")
        body = json.dumps({"status": "complete", "output": {"protocol": "file", "uri": out_path, "format": "json"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def relay_chain(monkeypatch, tmp_path):
    monkeypatch.setenv("PILOT_NODE_KEY", KEY)
    hub_dir, node_dir = tmp_path / "hub-data", tmp_path / "node-data"
    hub_dir.mkdir()
    node_dir.mkdir()
    FileService.data_dir = str(node_dir)
    service = start(ThreadingHTTPServer(("127.0.0.1", 0), FileService))
    node = start(gateway.serve(gateway.load_config({
        "mode": "node", "upstream": f"http://127.0.0.1:{service.server_port}", "key_env": "PILOT_NODE_KEY",
        "relay_files": True, "data_dir": str(node_dir),
    }), "127.0.0.1", 0))
    hub = start(gateway.serve(gateway.load_config({
        "mode": "hub", "routes": {"pilot-node-svc": {
            "target": f"http://127.0.0.1:{node.server_port}", "key_env": "PILOT_NODE_KEY", "allow_http": True,
            "relay_files": True, "data_dir": str(hub_dir)}},
    }), "127.0.0.1", 0))
    yield {"hub": hub, "hub_dir": hub_dir, "node_dir": node_dir}
    for server in (hub, node, service):
        server.shutdown()


def test_files_are_carried_to_the_node_and_results_back_to_the_hub(relay_chain):
    hub_dir = relay_chain["hub_dir"]
    (hub_dir / "wf-1").mkdir()
    (hub_dir / "wf-1" / "in.json").write_text(json.dumps({"n": 4}))
    status, body = call(relay_chain["hub"].server_port, "POST", "/control/execute", body={
        "method": "Run", "workflow_id": "wf-1", "task_id": "t-1",
        "inputs": [{"protocol": "file", "uri": str(hub_dir / "wf-1" / "in.json"), "format": "json"}],
    })
    assert status == 200, body
    # The node received the file on its own disk...
    assert json.loads((relay_chain["node_dir"] / "wf-1" / "in.json").read_text()) == {"n": 4}
    # ...and the result came back as a file on the hub disk, at the same relative path.
    output = body["output"]
    assert output["protocol"] == "file" and output["uri"] == str(hub_dir / "wf-1" / "out.json")
    assert gateway.RELAY_KEY not in output.get("metadata", {})
    assert json.loads((hub_dir / "wf-1" / "out.json").read_text()) == {"n": 40}
    # Files written next to the result travel with it; unrelated files stay at the node.
    assert (hub_dir / "wf-1" / "out_drawing_001.svg").read_text() == "<svg/>"
    assert not (hub_dir / "wf-1" / "other.txt").exists()
    assert gateway.COMPANIONS_KEY not in output.get("metadata", {})


def test_files_outside_the_data_folder_are_not_relayed(relay_chain, tmp_path):
    secret = tmp_path / "secret.json"
    secret.write_text("{}")
    status, body = call(relay_chain["hub"].server_port, "POST", "/control/execute", body={
        "method": "Run", "workflow_id": "wf-2", "task_id": "t-2",
        "inputs": [{"protocol": "file", "uri": str(secret), "format": "json"}],
    })
    assert status == 422 and "outside the relayed data folder" in body["detail"]
    status, body = call(relay_chain["hub"].server_port, "POST", "/control/execute", body={
        "method": "Run", "workflow_id": "wf-2", "task_id": "t-2",
        "inputs": [{"protocol": "file", "uri": str(relay_chain["hub_dir"] / ".." / "secret.json"), "format": "json"}],
    })
    assert status == 422


def test_relayed_paths_cannot_escape_the_node_folder(tmp_path):
    with pytest.raises(gateway.RelayError):
        gateway.inline_to_file({"protocol": "inline", "uri": "e30=", "metadata": {gateway.RELAY_KEY: "../escape.json"}}, str(tmp_path))
    with pytest.raises(gateway.RelayError):
        gateway.inline_to_file({"protocol": "inline", "uri": "e30=", "metadata": {gateway.RELAY_KEY: "/etc/passwd"}}, str(tmp_path))
    with pytest.raises(gateway.RelayError):
        gateway.inline_to_file({"protocol": "inline", "uri": "e30=", "metadata": {
            gateway.RELAY_KEY: "ok.json", gateway.COMPANIONS_KEY: [{"path": "../../escape.svg", "data": "e30="}]}}, str(tmp_path))


def test_large_files_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway, "RELAY_MAX_BYTES", 10)
    big = tmp_path / "big.json"
    big.write_text("x" * 11)
    with pytest.raises(gateway.RelayError, match="larger"):
        gateway.file_to_inline({"protocol": "file", "uri": str(big)}, str(tmp_path))
