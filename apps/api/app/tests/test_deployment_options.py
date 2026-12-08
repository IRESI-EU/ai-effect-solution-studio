"""Showcases, and the Kubernetes and cloud VM downloads (docs/DEPLOYMENT_OPTIONS.md)."""

import base64
import io
import json
import zipfile
from uuid import uuid4

import pytest

from app.core.config import settings
from app.tests.test_auth_rbac import approve_user, register_user
from app.tests.test_bundles import CHRONICS_SPEC, _service, _solution

IMAGE_PROVIDER = {"image": "ghcr.io/example/provider:1@sha256:" + "a" * 64, "environment": {"PORT": "8080"},
                  "volumes": [{"name": "shared", "path": "/shared"}]}
IMAGE_CHRONICS = {**CHRONICS_SPEC, "build": None}
IMAGE_CHRONICS.pop("build")
IMAGE_CHRONICS["image"] = "ghcr.io/example/chronics:1@sha256:" + "b" * 64


@pytest.fixture
def published(session_factory):
    """A two-step solution made only of published images, owned by someone else."""
    items = [_service("opt-provider", "data-provider", IMAGE_PROVIDER),
             _service("opt-chronics", "villas-chronics", IMAGE_CHRONICS)]
    with session_factory() as db:
        for item in items:
            db.merge(item)
        db.commit()
        return _solution(db, items, owner="someone-else")


@pytest.fixture
def from_source(session_factory):
    items = [_service("src-provider", "src-provider", {"build": {"git": "https://github.com/x/y.git", "ref": "a" * 40,
                                                                  "dockerfile": "Dockerfile"}})]
    with session_factory() as db:
        for item in items:
            db.merge(item)
        db.commit()
        return _solution(db, items, owner="someone-else")


@pytest.fixture
def member(client, anonymous_client):
    """A signed-in node manager (anonymous_client carries their session)."""
    email = f"showcase-{uuid4().hex[:8]}@example.org"
    registration = register_user(anonymous_client, email=email, role="node_manager", node="denmark")
    assert approve_user(client, registration.json()).status_code == 200
    assert anonymous_client.post("/auth/login", json={"email": email, "password": "ResearchPassword123"}).status_code == 200
    return anonymous_client


def _zip(response):
    assert response.status_code == 200, response.text
    return zipfile.ZipFile(io.BytesIO(response.content))


class TestShowcases:
    def test_a_showcase_is_visible_to_every_signed_in_user(self, client, member, published):
        assert member.get(f"/solutions/{published}").status_code == 403
        assert member.get(f"/solutions/{published}/bundle/check").status_code == 403
        assert member.put(f"/solutions/{published}/showcase", json={"summary": "x"}).status_code == 403

        shared = client.put(f"/solutions/{published}/showcase", json={"summary": "German chronics, three ways to run."})
        assert shared.status_code == 200 and shared.json()["showcase"] is True

        assert member.get(f"/solutions/{published}").status_code == 200
        workspace = member.get(f"/solutions/{published}/workspace")
        assert workspace.status_code == 200 and workspace.json()["showcase"] is True
        cards = {c["id"]: c for c in member.get("/showcases").json()}
        card = cards[published]
        assert card["summary"] == "German chronics, three ways to run."
        assert card["options"] == {"hosted": True, "api": True, "node": False, "docker": True, "kubernetes": True, "cloud_vm": True}
        assert [s["name"] for s in card["steps"]] == ["Opt Provider", "Opt Chronics"]
        assert [s["title"] for s in card["steps"]] == ["Opt provider", "Opt chronics"]
        assert card["last_run"] is None
        # Viewing is not editing.
        assert member.put(f"/solutions/{published}", json={"name": "Mine now", "nodes": [], "edges": []}).status_code == 403

        assert client.delete(f"/solutions/{published}/showcase").json()["showcase"] is False
        assert member.get(f"/solutions/{published}").status_code == 403
        assert published not in {c["id"] for c in member.get("/showcases").json()}

    def test_step_names_read_as_words(self):
        from app.routers.showcases import readable_step
        assert readable_step("data_provider1 / ProvideData") == ("Data provider", "Provide data")
        assert readable_step("benchmark-runner / RunBenchmark") == ("Benchmark runner", "Run benchmark")
        assert readable_step("Input Provider1", "GetConfiguration") == ("Input provider", "Get configuration")
        assert readable_step("Plain", "") == ("Plain", "")
        assert readable_step("villas_chronics1 / GenerateChronics") == ("VILLAS chronics", "Generate chronics")

    def test_a_card_shows_the_latest_run(self, client, member, published, session_factory):
        from datetime import datetime, timedelta
        from app.models.deployment import Deployment
        client.put(f"/solutions/{published}/showcase", json={})
        with session_factory() as db:
            now = datetime.utcnow()
            db.add(Deployment(id="d-old", workflow_id="wf-old", solution_id=published, name="x", status="failed", created_at=now - timedelta(hours=2), updated_at=now - timedelta(hours=2)))
            db.add(Deployment(id="d-new", workflow_id="wf-new", solution_id=published, name="x", status="completed", created_at=now, updated_at=now))
            db.commit()
        card = {c["id"]: c for c in member.get("/showcases").json()}[published]
        assert card["last_run"]["status"] == "completed"

    def test_archived_solutions_cannot_be_shared(self, client, session_factory, published):
        from app.models.solution import Solution
        with session_factory() as db:
            db.query(Solution).filter(Solution.id == published).update({"status": "archived"})
            db.commit()
        assert client.put(f"/solutions/{published}/showcase", json={}).status_code == 422


class TestKubernetes:
    def test_source_builds_are_not_ready_for_kubernetes(self, client, from_source):
        check = client.get(f"/solutions/{from_source}/bundle/check").json()
        assert check["ready"] is True
        assert check["kubernetes"]["ready"] is False
        assert "published image" in check["kubernetes"]["steps"][0]["problems"][0]
        assert client.get(f"/solutions/{from_source}/bundle/kubernetes").status_code == 409

    def test_no_orchestrator_image_means_no_kubernetes(self, client, published, monkeypatch):
        monkeypatch.setattr(settings, "bundle_orchestrator_image", "")
        check = client.get(f"/solutions/{published}/bundle/check").json()
        assert check["kubernetes"]["ready"] is False and "orchestrator" in check["kubernetes"]["problems"][0]

    def test_the_manifests_run_the_solution(self, client, published):
        archive = _zip(client.get(f"/solutions/{published}/bundle/kubernetes"))
        base = "german-chronics-study-kubernetes/"
        names = set(archive.namelist())
        for name in ("solution.yaml", "runner-job.yaml", "results-reader.yaml", "run.sh", "README.md"):
            assert base + name in names
        assert (archive.getinfo(base + "run.sh").external_attr >> 16) & 0o111

        manifests = archive.read(base + "solution.yaml").decode()
        docs = manifests.split("\n---\n")
        kinds = [line.split(": ", 1)[1].strip('"') for d in docs for line in d.splitlines() if line.startswith("kind: ")]
        assert kinds.count("Namespace") == 1 and kinds.count("ConfigMap") == 1
        assert kinds.count("Deployment") == 6  # redis, orchestrator, worker, two services, the VILLAS helper
        assert kinds.count("PersistentVolumeClaim") == 2  # the shared folder and the results
        assert 'name: "aie-german-chronics-study"' in manifests
        assert '"ghcr.io/example/provider:1@sha256:' in manifests and '"ghcr.io/example/chronics:1@sha256:' in manifests
        assert settings.bundle_orchestrator_image in manifests
        assert "privileged: true" in manifests and 'clusterIP: "None"' in manifests
        assert "podAffinity" in manifests and '"kubernetes.io/hostname"' in manifests
        assert '"python"' in manifests and '"worker_daemon.py"' in manifests
        assert "KEY" not in manifests and "PASSWORD" not in manifests
        # The workflow reaches each service by its Service name.
        assert '\\"ip_address\\": \\"data-provider\\"' in manifests or '"ip_address": "data-provider"' in manifests.replace('\\"', '"')

        job = archive.read(base + "runner-job.yaml").decode()
        assert "kind: \"Job\"" in job or "kind: Job" in job
        assert '"/bundle/runner/run.py"' in job and '"runner/run.py"' in job and '"/shared"' in job
        script = archive.read(base + "run.sh").decode()
        assert 'NS="aie-german-chronics-study"' in script and "kubectl cp" in script.replace("$KUBECTL", "kubectl")

    def test_other_people_cannot_download_it(self, member, published):
        assert member.get(f"/solutions/{published}/bundle/kubernetes").status_code == 403


class TestCloudInit:
    def test_cloud_init_carries_the_bundle(self, client, published):
        response = client.get(f"/solutions/{published}/bundle/cloud-init")
        assert response.status_code == 200
        assert response.headers["content-disposition"].endswith('german-chronics-study-cloud-init.yaml"')
        text = response.text
        assert text.startswith("#cloud-config\n")
        assert "docker-compose-v2" in text and "aws ec2 run-instances" in text and "az vm create" in text
        encoded = next(line.split("content: ", 1)[1] for line in text.splitlines() if line.strip().startswith("content: "))
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(encoded)))
        assert "german-chronics-study-bundle/compose.yaml" in archive.namelist()
        assert "cd german-chronics-study-bundle && (./run.sh" in text