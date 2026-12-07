"""Bundles: the run-elsewhere declaration, the check, and the downloaded zip."""

import io
import json
import zipfile
from uuid import uuid4

import pytest

from app.models.service import Service
from app.models.solution import Solution
from app.services.bundle_spec import BundleSpecError, normalize_bundle_spec
from app.services.bundles import to_yaml

GIT = "https://github.com/AI-EFFECT/ai-effect-wp3.git"
REF = "b12cf2fce9b21f0d97d039514fc9d5a4a92681c3"


def _build(dockerfile):
    return {"git": GIT, "ref": REF, "context": "use-cases", "dockerfile": dockerfile}


PROVIDER_SPEC = {
    "build": _build("germany-node/services/data_provider/Dockerfile"),
    "environment": {"PORT": 8080},
    "volumes": [{"name": "shared", "path": "/shared"}],
    "seed": [{"from": "germany-node/data", "to": "/data"}],
}
CHRONICS_SPEC = {
    "build": _build("germany-node/services/villas_chronics/Dockerfile"),
    "environment": {"VILLAS_NODE_URL": "http://villas-node:80"},
    "volumes": [{"name": "shared", "path": "/shared"}],
    "sidecars": [{"name": "villas-node", "image": "ghcr.io/example/villas-node:f2fbc82b", "command": ["node"],
                  "privileged": True, "volumes": [{"name": "shared", "path": "/shared"}]}],
    "notes": "The VILLASnode image is about 3 GB.",
}


def _service(sid, host, spec=None, portable=True):
    contract = {"hosting": {"runs_at": "hub", "portable": portable, "data_rule": "may_leave"}}
    if spec is not None:
        contract["bundle"] = spec
    return Service(
        id=sid, name=sid.replace("-", " ").title(), provider="AI-EFFECT German Node", category="Test",
        description="Test", version="1.2.0", input_type="Workflow Start", output_type="CSV", container_name=sid.replace("-", "_"),
        image=f"{sid}:latest", operation_name="Run", internal_host=host, internal_port="8080", owner_node="germany",
        status="approved", interface_contract=contract,
    )


def _solution(db, services, owner="bundle-owner"):
    sid = f"sol-{uuid4().hex[:8]}"
    nodes = [{"id": f"n{i}", "data": {"service": {"id": s.id, "container_name": s.container_name, "operation_name": "Run",
                                                  "internal_host": s.internal_host, "internal_port": "8080"},
                                      "settings": {}}} for i, s in enumerate(services, start=1)]
    edges = [{"source": f"n{i}", "target": f"n{i + 1}"} for i in range(1, len(services))]
    db.add(Solution(id=sid, name="German chronics study", status="draft", created_by_user_id=owner, nodes=nodes, edges=edges))
    db.commit()
    return sid


@pytest.fixture
def german(session_factory):
    items = [_service("bdl-provider", "data-provider", PROVIDER_SPEC),
             _service("bdl-chronics", "villas-chronics", CHRONICS_SPEC)]
    with session_factory() as db:
        for item in items:
            db.merge(item)
        db.commit()
        return _solution(db, items)


class TestDeclaration:
    def test_a_full_declaration_is_kept(self):
        spec = normalize_bundle_spec(CHRONICS_SPEC)
        assert spec["build"]["dockerfile"] == "germany-node/services/villas_chronics/Dockerfile"
        assert spec["sidecars"][0]["privileged"] is True
        assert normalize_bundle_spec(PROVIDER_SPEC)["environment"] == {"PORT": "8080"}

    @pytest.mark.parametrize("bad, message", [
        ({}, "either an image or a build"),
        ({"image": "a:1", "build": _build("Dockerfile")}, "not both"),
        ({"image": "Not An Image"}, "pullable image"),
        ({"build": {**_build("Dockerfile"), "git": "http://github.com/x/y.git"}}, "https"),
        ({"build": {**_build("Dockerfile"), "git": "git@github.com:x/y.git"}}, "https"),
        ({"build": _build("../etc/Dockerfile")}, "no '..'"),
        ({"image": "a:1", "environment": {"API_KEY": "x"}}, "secret"),
        ({"image": "a:1", "environment": {"lower": "x"}}, "upper case"),
        ({"image": "a:1", "volumes": [{"name": "shared", "path": "relative"}]}, "absolute"),
        ({"image": "a:1", "volumes": [{"name": "shared", "path": "/"}]}, "not /"),
        ({"image": "a:1", "seed": [{"from": "data", "to": "/data"}]}, "needs a build source"),
        ({"image": "a:1", "sidecars": [{"name": "x", "image": "b:1"}, {"name": "x", "image": "c:1"}]}, "distinct name"),
        ({"image": "a:1", "colour": "red"}, "unknown"),
    ])
    def test_invalid_declarations_are_refused(self, bad, message):
        with pytest.raises(BundleSpecError, match=message):
            normalize_bundle_spec(bad)

    def test_endpoint_saves_and_clears(self, client, german):
        bad = client.put("/services/bdl-provider/bundle", json={"image": "a:1", "environment": {"DB_PASSWORD": "x"}})
        assert bad.status_code == 422
        saved = client.put("/services/bdl-provider/bundle", json={"image": "ghcr.io/example/provider:1"})
        assert saved.status_code == 200 and saved.json()["bundle"] == {"image": "ghcr.io/example/provider:1"}
        assert client.get("/services/bdl-provider/bundle").json()["bundle"]["image"] == "ghcr.io/example/provider:1"
        assert client.put("/services/bdl-provider/bundle", json=PROVIDER_SPEC).status_code == 200


def test_yaml_quotes_every_string():
    text = to_yaml({"services": {"a": {"command": ["sh", "-c", "echo 'x: y' # z"], "privileged": True, "env": {}}}})
    assert '"echo \'x: y\' # z"' in text and "privileged: true" in text and "env: {}" in text


def test_check_lists_what_blocks_a_bundle(client, session_factory):
    with session_factory() as db:
        items = [_service("bdl-ok", "ok-host", {"image": "ghcr.io/example/ok:1"}),
                 _service("bdl-local", "local-host", None),
                 _service("bdl-fixed", "fixed-host", {"image": "ghcr.io/example/fixed:1"}, portable=False)]
        for item in items:
            db.merge(item)
        db.commit()
        sid = _solution(db, items)
    check = client.get(f"/solutions/{sid}/bundle/check").json()
    assert check["ready"] is False
    problems = {s["service_id"]: s["problems"] for s in check["steps"]}
    assert problems["bdl-ok"] == []
    assert "does not say how to run it elsewhere" in problems["bdl-local"][0]
    assert "not marked portable" in problems["bdl-fixed"][0]
    refused = client.get(f"/solutions/{sid}/bundle")
    assert refused.status_code == 409 and refused.json()["detail"]["check"]["ready"] is False


def test_the_bundle_runs_the_solution_with_its_settings(client, german):
    check = client.get(f"/solutions/{german}/bundle/check").json()
    assert check["ready"] is True and any("privileged" in w for w in check["warnings"])

    response = client.get(f"/solutions/{german}/bundle")
    assert response.status_code == 200, response.text
    assert 'filename="german-chronics-study-bundle.zip"' in response.headers["content-disposition"]
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = set(archive.namelist())
    base = "german-chronics-study-bundle/"
    for name in ("compose.yaml", "workflow.json", "bundle.json", "runner/run.py", "run.sh", "run.ps1", "README.md", "results/README.txt"):
        assert base + name in names
    assert base + "input.json" not in names
    assert (archive.getinfo(base + "run.sh").external_attr >> 16) & 0o111

    compose = archive.read(base + "compose.yaml").decode()
    assert f'"{GIT}#{REF}:use-cases"' in compose
    assert '"germany-node/services/data_provider/Dockerfile"' in compose
    assert "villas-node:" in compose and "privileged: true" in compose
    assert '"COPY germany-node/data /seed\\n"' in compose.replace("FROM busybox:1.36\\n", "")
    assert '"data-provider-seed-1:/data"' in compose
    assert "service_completed_successfully" in compose
    assert "orchestrator:" in compose and "runner:" in compose and '"run"' in compose
    assert '"ghcr.io/iresi-eu/aie-orchestrator:b12cf2fce9b2@sha256:' in compose
    assert "KEY" not in compose and "PASSWORD" not in compose

    workflow = json.loads(archive.read(base + "workflow.json"))
    hosts = {e["container_name"]: e["ip_address"] for e in workflow["dockerinfo"]["docker_info_list"]}
    assert hosts == {"bdl_provider": "data-provider", "bdl_chronics": "villas-chronics"}
    assert [n["container_name"] for n in workflow["blueprint"]["nodes"]] == ["bdl_provider", "bdl_chronics"]
    assert "services_api_key" not in workflow

    plan = json.loads(archive.read(base + "bundle.json"))
    assert {h["url"] for h in plan["health"]} == {"http://data-provider:8080/health", "http://villas-chronics:8080/health"}
    readme = archive.read(base + "README.md").decode()
    assert "./run.sh" in readme and "privileged" in readme and "3 GB" in readme


def test_other_people_cannot_download_your_solution(anonymous_client, german):
    assert anonymous_client.get(f"/solutions/{german}/bundle/check").status_code in (401, 403)

def _runner():
    import importlib.util
    from app.services.bundles import RUNNER
    spec = importlib.util.spec_from_file_location("bundle_runner_run", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runner_saves_inline_files_and_folders(tmp_path):
    import base64
    run = _runner()
    work = tmp_path / "shared" / "wf-1"
    (work / "chronics").mkdir(parents=True)
    (work / "chronics" / "load_p.csv").write_text("a\n1\n")
    (work / "manifest.json").write_text("{}")
    (work / "task_1.json").write_text("{}")
    (work / "task_1_network_001.svg").write_text("<svg/>")
    out = tmp_path / "out"

    assert run.save_output({"protocol": "inline", "format": "json", "uri": base64.b64encode(b'{"x": 1}').decode()}, out / "a") == ["output.json"]
    assert run.save_output({"protocol": "file", "uri": f"file://{work}/task_1.json"}, out / "b") == ["task_1.json", "task_1_network_001.svg"]
    files = run.save_output({"protocol": "file", "uri": f"file://{work}"}, out / "c", skip={work / "chronics"})
    assert files == ["wf-1/manifest.json", "wf-1/task_1.json", "wf-1/task_1_network_001.svg"]
    assert run.save_output({"protocol": "file", "uri": f"file://{work}/chronics"}, out / "d") == ["chronics/load_p.csv"]
    assert run.save_output({"protocol": "file", "uri": "file:///nowhere/x.csv"}, out / "e") == []
    assert (out / "e" / "missing.txt").exists()