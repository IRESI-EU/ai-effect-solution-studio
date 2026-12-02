"""Total AI allowance per person, requests for more, and administrator approval."""

from uuid import uuid4

import pytest

import app.design_ai.router as design_ai_router
from app.core.config import settings
from app.design_ai.providers import ModelResult
from app.design_ai.usage import DesignAIUsage
from app.tests.test_auth_rbac import approve_user, register_user


class FakeModel:
    name = "openai"
    model = "fake-mini"

    def complete_json(self, messages, name, schema):
        return ModelResult({"answer": "ok"}, prompt_tokens=10, completion_tokens=2)


@pytest.fixture
def researcher(client, anonymous_client):
    email = f"allowance-{uuid4().hex[:8]}@example.org"
    registration = register_user(anonymous_client, email=email, role="node_manager", node="germany")
    assert registration.status_code == 201
    assert approve_user(client, registration.json()).status_code == 200
    assert anonymous_client.post("/auth/login", json={"email": email, "password": "ResearchPassword123"}).status_code == 200
    return registration.json()["id"]


@pytest.fixture
def ai_on(monkeypatch):
    monkeypatch.setattr(settings, "design_ai_enabled", True)
    monkeypatch.setattr(settings, "design_ai_provider", "openai")
    monkeypatch.setattr(settings, "design_ai_daily_requests_per_user", 1000)
    monkeypatch.setattr(design_ai_router, "get_model", lambda: FakeModel())


def ask(client):
    return client.post("/design-ai/onboarding", json={"task": "ask", "fields": {"question": "What is a health check?"}})


def use_requests(session_factory, user_id, count):
    with session_factory() as db:
        for _ in range(count):
            db.add(DesignAIUsage(user_id=user_id, provider="openai", model="fake-mini", valid=True))
        db.commit()


def test_no_total_limit_by_default(anonymous_client, researcher, ai_on):
    status = anonymous_client.get("/design-ai/status").json()
    assert status["total_limit"] is None and status["remaining_total"] is None
    assert ask(anonymous_client).status_code == 200
    assert anonymous_client.post("/design-ai/allowance-requests", json={"reason": "x"}).status_code == 400


def test_allowance_request_and_admin_approval(client, anonymous_client, researcher, ai_on, session_factory, monkeypatch):
    monkeypatch.setattr(settings, "design_ai_total_requests_per_user", 3)
    use_requests(session_factory, researcher, 2)

    status = anonymous_client.get("/design-ai/status").json()
    assert (status["total_limit"], status["used_total"], status["remaining_total"]) == (3, 2, 1)
    assert ask(anonymous_client).status_code == 200

    refused = ask(anonymous_client)
    assert refused.status_code == 429
    assert refused.json()["detail"]["code"] == "allowance_exhausted"
    assert refused.json()["detail"]["request_pending"] is False

    created = anonymous_client.post("/design-ai/allowance-requests", json={"reason": "Testing the German pipeline"})
    assert created.status_code == 201 and created.json()["status"] == "pending"
    # A second request returns the open one instead of piling up.
    again = anonymous_client.post("/design-ai/allowance-requests", json={"reason": "please"})
    assert again.json()["id"] == created.json()["id"]
    assert ask(anonymous_client).json()["detail"]["request_pending"] is True

    # Only administrators see and decide requests.
    assert anonymous_client.get("/admin/ai-allowance-requests").status_code == 403
    pending = client.get("/admin/ai-allowance-requests").json()
    mine = next(r for r in pending["requests"] if r["id"] == created.json()["id"])
    assert mine["reason"] == "Testing the German pipeline" and mine["used_total"] == 3

    approved = client.post(f"/admin/ai-allowance-requests/{mine['id']}/approve", json={"amount": 5})
    assert approved.status_code == 200 and approved.json()["total_limit"] == 8
    assert client.post(f"/admin/ai-allowance-requests/{mine['id']}/decline").status_code == 409

    status = anonymous_client.get("/design-ai/status").json()
    assert (status["total_limit"], status["remaining_total"], status["request_pending"]) == (8, 5, False)
    assert ask(anonymous_client).status_code == 200


def test_declined_request_keeps_the_limit(client, anonymous_client, researcher, ai_on, session_factory, monkeypatch):
    monkeypatch.setattr(settings, "design_ai_total_requests_per_user", 1)
    use_requests(session_factory, researcher, 1)
    created = anonymous_client.post("/design-ai/allowance-requests", json={"reason": ""}).json()
    declined = client.post(f"/admin/ai-allowance-requests/{created['id']}/decline")
    assert declined.status_code == 200 and declined.json()["status"] == "declined"
    assert ask(anonymous_client).status_code == 429
    # After a decline the person may ask again.
    assert anonymous_client.post("/design-ai/allowance-requests", json={"reason": "new need"}).json()["id"] != created["id"]
