"""Where a service runs: declaration rules, the endpoint, and manifest import."""

import pytest

from app.models.service import Service
from app.schemas.service_import import ValidationMessage
from app.services.service_hosting import HostingError, get_hosting, normalize_hosting
from app.services.service_manifest_importer import normalize_manifest


def _service(sid, owner="germany", contract=None):
    return Service(
        id=sid, name=sid, provider="AI-EFFECT German Node", category="Test", description="Test service",
        input_type="Workflow Start", output_type="Workflow Output", container_name=sid,
        image=f"{sid}:1.0.0", operation_name="Run", internal_host=sid, internal_port="8080",
        owner_node=owner, status="approved", interface_contract=contract or {},
    )


@pytest.fixture
def hosted(session_factory):
    items = [_service("host-german"), _service("host-danish", owner="denmark")]
    with session_factory() as db:
        for item in items:
            db.merge(item)
        db.commit()
    return items


class TestRules:
    def test_default_is_the_hub_operated_by_the_provider(self):
        hosting = get_hosting(_service("x"))
        assert hosting == {"declared": False, "runs_at": "hub", "operator": "AI-EFFECT German Node",
                           "portable": None, "data_rule": None}

    def test_node_hosting_needs_a_site(self):
        with pytest.raises(HostingError, match="site"):
            normalize_hosting({"runs_at": "node"})
        assert normalize_hosting({"runs_at": "node", "site": " Danish Node, DTU "})["site"] == "Danish Node, DTU"

    @pytest.mark.parametrize("bad, message", [
        ({"runs_at": "moon"}, "runs_at"),
        ({"runs_at": "hub", "portable": "yes"}, "portable"),
        ({"runs_at": "hub", "data_rule": "sometimes"}, "data_rule"),
        ({"runs_at": "hub", "colour": "red"}, "unknown"),
        ({"runs_at": "hub", "notes": "x" * 501}, "notes"),
        ({"runs_at": "hub", "portable": True, "data_rule": "stays_on_site"}, "cannot be marked portable"),
        ({"runs_at": "hub", "via_gateway": True}, "not reached through the gateway"),
        ({"runs_at": "node", "site": "x", "via_gateway": "yes"}, "via_gateway"),
    ])
    def test_invalid_declarations_are_refused(self, bad, message):
        with pytest.raises(HostingError, match=message):
            normalize_hosting(bad)

    def test_gateway_flag_is_kept_for_remote_services(self):
        assert normalize_hosting({"runs_at": "node", "site": "Danish Node", "via_gateway": True})["via_gateway"] is True
        assert "via_gateway" not in normalize_hosting({"runs_at": "node", "site": "Danish Node", "via_gateway": False})

    def test_stored_declaration_overrides_defaults(self):
        service = _service("y", contract={"hosting": {"runs_at": "node", "site": "German Node lab", "operator": "Lab team",
                                                      "portable": False, "data_rule": "stays_on_site"}})
        hosting = get_hosting(service)
        assert hosting["declared"] is True and hosting["operator"] == "Lab team" and hosting["data_rule"] == "stays_on_site"


def test_endpoint_reads_writes_and_clears(client, hosted):
    assert client.get("/services/host-german/hosting").json()["hosting"]["runs_at"] == "hub"
    body = {"runs_at": "node", "site": "German Node, RWTH lab", "operator": "German Node team", "portable": False,
            "data_rule": "stays_on_site", "notes": "Needs the real-time simulator"}
    saved = client.put("/services/host-german/hosting", json=body)
    assert saved.status_code == 200
    assert saved.json()["hosting"]["site"] == "German Node, RWTH lab" and saved.json()["hosting"]["declared"] is True
    assert client.put("/services/host-german/hosting", json={"runs_at": "node"}).status_code == 422
    cleared = client.put("/services/host-german/hosting", json=None)
    assert cleared.json()["hosting"]["declared"] is False


def test_only_the_owner_node_or_an_admin_may_change_it(anonymous_client, client, hosted):
    from uuid import uuid4

    from app.tests.test_auth_rbac import approve_user, register_user

    email = f"hosting-{uuid4().hex[:8]}@example.org"
    registration = register_user(anonymous_client, email=email, role="node_manager", node="germany")
    assert approve_user(client, registration.json()).status_code == 200
    anonymous_client.post("/auth/login", json={"email": email, "password": "ResearchPassword123"})
    assert anonymous_client.put("/services/host-german/hosting", json={"runs_at": "hub"}).status_code == 200
    assert anonymous_client.put("/services/host-danish/hosting", json={"runs_at": "hub"}).status_code == 403


def test_manifest_hosting_is_imported_and_checked():
    manifest = {
        "schema_version": "1.0",
        "service": {"id": "m-host", "name": "M", "provider": "Node", "category": "Test", "version": "1.0.0", "description": "x"},
        "runtime": {"type": "docker", "container_name": "m-host", "image": "m:1", "internal_port": "8080"},
        "interface": {"type": "control", "operation_name": "Run", "input_type": "Workflow Start", "output_type": "Workflow Output"},
        "hosting": {"runs_at": "node", "site": "Portuguese Node", "data_rule": "stays_on_site"},
    }
    validation: list[ValidationMessage] = []
    service = normalize_manifest(manifest, "provider-supplied", "unversioned", "m.json", validation)
    assert service.interface_contract["hosting"]["site"] == "Portuguese Node"

    manifest["hosting"] = {"runs_at": "node"}
    validation = []
    service = normalize_manifest(manifest, "provider-supplied", "unversioned", "m.json", validation)
    assert "hosting" not in service.interface_contract
    assert any(item.level == "error" and item.message.startswith("hosting:") for item in validation)
