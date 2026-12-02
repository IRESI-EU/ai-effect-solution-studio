"""Personal access tokens and the run API for scripts."""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.dependencies.auth import utc_now
from app.main import app
from app.models.access_token import AccessToken
from app.models.solution import Solution
from app.tests.test_auth_rbac import approve_user, register_user
from app.tests.test_run_records import forecaster, orchestrator  # noqa: F401  (fixtures)


@pytest.fixture
def person(client, anonymous_client):
    """A signed-in node manager (anonymous_client carries their session)."""
    email = f"tokens-{uuid4().hex[:8]}@example.org"
    registration = register_user(anonymous_client, email=email, role="node_manager", node="denmark")
    assert approve_user(client, registration.json()).status_code == 200
    assert anonymous_client.post("/auth/login", json={"email": email, "password": "ResearchPassword123"}).status_code == 200
    return registration.json()["id"]


def bearer(token):
    """A client with no session cookie, only the token."""
    script = TestClient(app)
    script.headers["Authorization"] = f"Bearer {token}"
    return script


def new_token(session_client, name="laptop", days=30):
    response = session_client.post("/auth/tokens", json={"name": name, "expires_in_days": days})
    assert response.status_code == 201, response.text
    return response.json()


def test_token_is_shown_once_and_works_for_the_run_api(anonymous_client, person):
    created = new_token(anonymous_client)
    assert created["token"].startswith("aie_") and created["prefix"] == created["token"][:12]
    listed = anonymous_client.get("/auth/tokens").json()["tokens"]
    assert [t["name"] for t in listed] == ["laptop"] and "token" not in listed[0]

    script = bearer(created["token"])
    me = script.get("/auth/me")
    assert me.status_code == 200 and me.json()["id"] == person
    assert script.get("/services").status_code == 200
    assert anonymous_client.get("/auth/tokens").json()["tokens"][0]["last_used_at"] is not None


def test_tokens_cannot_do_anything_outside_the_run_api(anonymous_client, person):
    script = bearer(new_token(anonymous_client)["token"])
    refused = script.post("/auth/tokens", json={"name": "another"})
    assert refused.status_code == 403 and "run API" in refused.json()["detail"]
    assert script.post("/auth/change-password", json={"current_password": "x", "new_password": "y" * 12}).status_code == 403
    assert script.put("/services/rr-forecaster/hosting", json={"runs_at": "hub"}).status_code == 403
    assert script.get("/admin/users").status_code == 403


def test_bad_revoked_and_expired_tokens_are_refused(anonymous_client, person, session_factory):
    assert bearer("aie_not-a-real-token").get("/auth/me").status_code == 401
    assert bearer("something-else").get("/auth/me").status_code == 401

    created = new_token(anonymous_client)
    assert anonymous_client.delete(f"/auth/tokens/{created['id']}").status_code == 204
    assert bearer(created["token"]).get("/auth/me").status_code == 401
    assert anonymous_client.delete(f"/auth/tokens/{created['id']}").status_code == 404

    expired = new_token(anonymous_client, name="old")
    with session_factory() as db:
        db.get(AccessToken, expired["id"]).expires_at = utc_now() - timedelta(minutes=1)
        db.commit()
    assert bearer(expired["token"]).get("/auth/me").status_code == 401
    assert all(t["id"] != expired["id"] for t in anonymous_client.get("/auth/tokens").json()["tokens"])


def test_limits_on_lifetime_and_count(anonymous_client, person, monkeypatch):
    assert anonymous_client.post("/auth/tokens", json={"name": "x", "expires_in_days": settings.access_tokens_max_days + 1}).status_code == 422
    monkeypatch.setattr(settings, "access_tokens_max_per_user", 2)
    new_token(anonymous_client, "one")
    new_token(anonymous_client, "two")
    assert anonymous_client.post("/auth/tokens", json={"name": "three"}).status_code == 409


def test_tokens_stop_working_when_the_account_is_disabled(anonymous_client, person, session_factory):
    from app.models.user import User

    script = bearer(new_token(anonymous_client)["token"])
    with session_factory() as db:
        db.get(User, person).status = "suspended"
        db.commit()
    assert script.get("/auth/me").status_code == 401


def test_a_script_runs_a_solution_and_reads_its_results(anonymous_client, person, orchestrator, forecaster, session_factory):  # noqa: F811
    solution_id = f"sol-{uuid4().hex[:8]}"
    with session_factory() as db:
        db.add(Solution(
            id=solution_id, name="Danish load study", status="draft", created_by_user_id=person,
            nodes=[
                {"id": "input", "type": "workflow_input", "data": {}},
                {"id": "n1", "data": {"service": {"id": "rr-forecaster", "container_name": "rr-forecaster", "operation_name": "Forecast"},
                                      "settings": {"horizon": 24}}},
            ],
            edges=[{"source": "input", "target": "n1"}],
        ))
        db.commit()
    script = bearer(new_token(anonymous_client)["token"])

    started = script.post(f"/solutions/{solution_id}/runs", json={"run_input": {"load": 4}, "settings": {"n1": {"horizon": 48}}})
    assert started.status_code == 201, started.text
    workflow_id = started.json()["workflow_id"]
    assert started.json()["links"]["results"] == f"/runs/{workflow_id}/results"

    status = script.get(f"/runs/{workflow_id}").json()
    assert status["finished"] is True and status["steps"][0]["status"] == "completed"
    results = script.get(f"/runs/{workflow_id}/results").json()
    assert results["steps"][0]["outputs"][0]["content"]["forecast"] >= 2
    record = script.get(f"/runs/{workflow_id}/record").json()
    assert record["run_input"] == {"load": 4} and record["settings"][0]["values"] == {"horizon": 48}
    assert script.get(f"/runs/{workflow_id}/results.zip").status_code == 200
    assert script.post(f"/runs/{workflow_id}/run-again", json={}).status_code == 200
    assert workflow_id in [r["workflow_id"] for r in script.get(f"/runs?solution_id={solution_id}").json()["runs"]]

    assert script.post(f"/solutions/{solution_id}/runs", json={"settings": {"nope": {}}}).status_code == 422


def test_scripts_cannot_run_other_peoples_solutions(client, anonymous_client, person, orchestrator, forecaster, session_factory):  # noqa: F811
    solution_id = f"sol-{uuid4().hex[:8]}"
    with session_factory() as db:
        db.add(Solution(id=solution_id, name="Someone else's", status="draft", created_by_user_id="another-user",
                        nodes=[{"id": "n1", "data": {"service": {"id": "rr-forecaster"}}}], edges=[]))
        db.commit()
    script = bearer(new_token(anonymous_client)["token"])
    assert script.post(f"/solutions/{solution_id}/runs", json={}).status_code == 403
