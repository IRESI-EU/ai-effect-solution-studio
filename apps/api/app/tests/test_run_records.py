"""Run records: saved at submission, run again, download results, compare two runs."""

import base64
import io
import json
import zipfile
from uuid import uuid4

import pytest

import app.services.workflow_submission as submission
from app.models.deployment import Deployment
from app.models.run_record import RunRecord
from app.models.service import Service
from app.services import orchestrator_adapter


def inline(value):
    return base64.b64encode(json.dumps(value).encode()).decode()


class FakeOrchestrator:
    """Starts workflows; each run's single step returns a result that differs per run."""

    def __init__(self):
        self.runs: dict[str, int] = {}

    def submit(self, payload):
        workflow_id = f"wf-{uuid4().hex[:10]}"
        self.runs[workflow_id] = len(self.runs) + 1
        return {"workflow_id": workflow_id, "status": "submitted"}

    def status(self, workflow_id):
        return {"workflow_id": workflow_id, "status": "completed"}

    def tasks(self, workflow_id):
        return {"tasks": [{
            "task_id": f"{workflow_id}-t1", "node_key": "rr-forecaster:Forecast", "status": "completed",
            "output_refs": [{"protocol": "inline", "uri": inline({"forecast": self.runs.get(workflow_id, 0) * 2})}],
        }]}


@pytest.fixture
def orchestrator(monkeypatch):
    fake = FakeOrchestrator()
    monkeypatch.setattr(orchestrator_adapter, "submit_to_orchestrator", fake.submit)
    monkeypatch.setattr(orchestrator_adapter, "get_workflow_status", fake.status)
    monkeypatch.setattr(orchestrator_adapter, "get_workflow_tasks", fake.tasks)
    monkeypatch.setattr(submission, "run_runtime_preflight", lambda nodes, db: {"status": "ready"})
    monkeypatch.setattr(submission, "watch_workflow", lambda workflow_id: None)
    return fake


@pytest.fixture
def forecaster(session_factory):
    service = Service(
        id="rr-forecaster", name="Load forecaster", provider="AI-EFFECT Danish Node", category="Forecasting",
        description="Forecasts load", version="1.0.0", input_type="Workflow Start", output_type="Forecast",
        container_name="rr-forecaster", image="rr-forecaster:1.0.0", operation_name="Forecast",
        internal_host="rr-forecaster", internal_port="8080", owner_node="denmark", status="approved",
        interface_contract={"hosting": {"runs_at": "node", "site": "Danish Node, DTU"}},
    )
    with session_factory() as db:
        db.merge(service)
        db.commit()
    return service


def workflow(settings=None, run_input=None):
    body = {
        "name": "Load study",
        "nodes": [{"node_id": "n1", "service_id": "rr-forecaster", "container_name": "rr-forecaster",
                   "operation_name": "Forecast", "settings": settings or {"horizon": 24}}],
        "edges": [],
    }
    if run_input is not None:
        body["run_input"] = run_input
    return body


def start(client, **kwargs):
    response = client.post("/workflows/submit-to-orchestrator", json=workflow(**kwargs))
    assert response.status_code == 200, response.text
    workflow_id = response.json()["workflow_id"]
    client.post("/deployments", json={"workflow_id": workflow_id, "name": "Load study", "status": "submitted"})
    return workflow_id


def test_submission_saves_a_record_with_versions_and_hosting(client, orchestrator, forecaster, session_factory):
    workflow_id = start(client, run_input={"load": 3})
    record = client.get(f"/runs/{workflow_id}/record").json()
    assert record["run_input"] == {"load": 3}
    assert record["settings"] == [{"node_id": "n1", "values": {"horizon": 24}}]
    service = record["services"][0]
    assert (service["version"], service["image"], service["hosting"]["site"]) == ("1.0.0", "rr-forecaster:1.0.0", "Danish Node, DTU")
    assert record["changes_since"] == {"services": [], "solution_changed": False}

    # A new version of the service shows up as a change since the run.
    with session_factory() as db:
        db.get(Service, "rr-forecaster").version = "1.1.0"
        db.commit()
    changes = client.get(f"/runs/{workflow_id}/record").json()["changes_since"]["services"]
    assert changes == [{"node_id": "n1", "name": "Load forecaster", "change": "version", "before": "1.0.0", "after": "1.1.0"}]


def test_run_again_repeats_settings_and_input(client, orchestrator, forecaster, session_factory):
    first = start(client, settings={"horizon": 48}, run_input={"load": 5})
    again = client.post(f"/runs/{first}/run-again", json={})
    assert again.status_code == 200, again.text
    second = again.json()["workflow_id"]
    assert second != first and again.json()["rerun_of"] == first

    record = client.get(f"/runs/{second}/record").json()
    assert record["rerun_of"] == first and record["run_input"] == {"load": 5}
    assert record["settings"][0]["values"] == {"horizon": 48}
    with session_factory() as db:
        deployment = db.query(Deployment).filter(Deployment.workflow_id == second).one()
        assert deployment.name == "Load study"

    replaced = client.post(f"/runs/{first}/run-again", json={"replace_input": True, "run_input": {"load": 9}}).json()
    assert client.get(f"/runs/{replaced['workflow_id']}/record").json()["run_input"] == {"load": 9}


def test_download_contains_record_and_each_result(client, orchestrator, forecaster):
    workflow_id = start(client, run_input={"load": 1})
    response = client.get(f"/runs/{workflow_id}/results.zip")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = archive.namelist()
    assert "run.json" in names and "README.txt" in names
    output = next(n for n in names if n.startswith("steps/01-"))
    assert json.loads(archive.read(output))["forecast"] >= 2
    run = json.loads(archive.read("run.json"))
    assert run["status"] == "completed" and run["record"]["services"][0]["version"]


def test_compare_shows_setting_input_and_result_differences(client, orchestrator, forecaster):
    a = start(client, settings={"horizon": 24}, run_input={"load": 1})
    b = start(client, settings={"horizon": 48}, run_input={"load": 2})
    result = client.get(f"/runs/compare?a={a}&b={b}")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["input"]["same"] is False
    assert body["settings"] == [{"node_id": "n1", "name": "Load forecaster", "key": "horizon", "a": 24, "b": 48}]
    step = body["steps"][0]
    assert step["node_key"] == "rr-forecaster:Forecast" and step["same_result"] is False
    assert client.get(f"/runs/compare?a={a}&b={a}").status_code == 400


def test_runs_are_private_to_their_owner(client, anonymous_client, orchestrator, forecaster):
    from app.tests.test_auth_rbac import approve_user, register_user

    workflow_id = start(client)
    email = f"runs-{uuid4().hex[:8]}@example.org"
    registration = register_user(anonymous_client, email=email, role="node_manager", node="germany")
    assert approve_user(client, registration.json()).status_code == 200
    anonymous_client.post("/auth/login", json={"email": email, "password": "ResearchPassword123"})
    assert anonymous_client.get(f"/runs/{workflow_id}/record").status_code == 403
    assert anonymous_client.post(f"/runs/{workflow_id}/run-again", json={}).status_code == 403
    assert anonymous_client.get(f"/runs/{workflow_id}/results.zip").status_code == 403
    assert workflow_id not in [r["workflow_id"] for r in anonymous_client.get("/runs").json()["runs"]]


def test_runs_without_a_record_cannot_be_repeated(client, orchestrator, session_factory):
    with session_factory() as db:
        assert db.query(RunRecord).filter(RunRecord.workflow_id == "wf-old").first() is None
    response = client.post("/runs/wf-old/run-again", json={})
    assert response.status_code == 404 and "before run records" in response.json()["detail"]
