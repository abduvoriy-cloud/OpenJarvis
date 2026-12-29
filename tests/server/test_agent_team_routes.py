"""HTTP tests for Agent Center team preset routes."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from openjarvis.agents.manager import AgentManager

try:
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover
    HAS_FASTAPI = False

pytestmark = pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")


@pytest.fixture
def manager():
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        mgr = AgentManager(db_path=str(Path(tmpdir) / "agents.db"))
        yield mgr
        mgr.close()


@pytest.fixture
def client(manager):
    from fastapi import FastAPI

    from openjarvis.server.agent_manager_routes import create_agent_manager_router

    app = FastAPI()
    for router in create_agent_manager_router(manager):
        app.include_router(router)
    return TestClient(app)


class FakeEngine:
    def __init__(self, *, fail_role: str | None = None, sleep_s: float = 0.0):
        self.fail_role = fail_role
        self.sleep_s = sleep_s
        self.calls = []
        self.lock = threading.Lock()

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        system = messages[0].content or ""
        user = messages[1].content or ""
        with self.lock:
            self.calls.append(
                {
                    "system": system,
                    "user": user,
                    "model": model,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                }
            )
        if "independent cross-check verifier" in system:
            return {
                "content": '{"status":"passed","summary":"coherent team output","issues":[]}'
            }
        match = re.search(r"\(([a-z]+)\)", user)
        role_id = match.group(1) if match else "unknown"
        if role_id == self.fail_role:
            raise RuntimeError(f"{role_id} backend unavailable")
        if self.sleep_s:
            time.sleep(self.sleep_s)
        return {"content": f"Contribution from {role_id} for the task"}

    def list_models(self):
        return ["fake-model"]


def _attach_engine(client, engine, model="fake-model"):
    client.app.state.engine = engine
    client.app.state.model = model


def test_team_catalog_roles_and_presets_endpoints(client):
    resp = client.get("/v1/agents/team/catalog")
    assert resp.status_code == 200
    catalog = resp.json()
    assert len(catalog["roles"]) == 10
    assert len(catalog["presets"]) >= 5
    assert catalog["presets"][0]["role_ids"] == [r["id"] for r in catalog["roles"]]

    roles_resp = client.get("/v1/agents/team/roles")
    assert roles_resp.status_code == 200
    assert len(roles_resp.json()["roles"]) == 10

    presets_resp = client.get("/v1/agents/team/presets")
    assert presets_resp.status_code == 200
    assert {p["id"] for p in presets_resp.json()["presets"]} >= {
        "full-ecosystem",
        "research-squad",
        "engineering-squad",
        "operations-squad",
        "personal-assistant",
    }


def test_team_preset_detail_and_unknown_preset(client):
    resp = client.get("/v1/agents/team/presets/personal-assistant")
    assert resp.status_code == 200
    data = resp.json()
    assert data["preset"]["id"] == "personal-assistant"
    assert [role["id"] for role in data["roles"]] == [
        "main",
        "planning",
        "browser",
        "memory",
        "knowledge",
    ]

    missing = client.get("/v1/agents/team/presets/nope")
    assert missing.status_code == 404
    assert "Unknown agent team preset" in missing.json()["detail"]


def test_team_plan_endpoint_and_validation(client):
    resp = client.post(
        "/v1/agents/team/presets/research-squad/plan",
        json={"task": "Compare two options", "role_ids": ["main", "knowledge"], "max_parallel": 4},
    )
    assert resp.status_code == 200
    plan = resp.json()
    assert plan["preset"]["id"] == "research-squad"
    assert plan["role_count"] == 2
    assert plan["max_parallel"] == 2
    assert [r["role"]["id"] for r in plan["roles"]] == ["main", "knowledge"]

    bad = client.post(
        "/v1/agents/team/presets/research-squad/plan",
        json={"task": "x", "role_ids": ["missing"]},
    )
    assert bad.status_code == 404


def test_team_instantiate_creates_managed_agents(client, manager):
    resp = client.post(
        "/v1/agents/team/presets/engineering-squad/instantiate",
        json={
            "name_prefix": "Release",
            "task": "Review the patch",
            "role_ids": ["main", "coding", "security"],
            "overrides": {"budget": 1.5},
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["team_id"].startswith("team-")
    assert data["summary"]["agents_created"] == 3
    assert [a["name"] for a in data["agents"]] == [
        "Release - Main Orchestrator",
        "Release - Coding Engineer",
        "Release - Security Auditor",
    ]
    assert manager.list_agents()
    assert all(a["config"]["budget"] == 1.5 for a in data["agents"])
    assert data["agents"][2]["config"]["team"]["is_verifier"] is True

    bad = client.post(
        "/v1/agents/team/presets/engineering-squad/instantiate",
        json={"role_ids": ["missing"]},
    )
    assert bad.status_code == 404


def test_team_run_requires_engine(client):
    resp = client.post(
        "/v1/agents/team/presets/personal-assistant/run",
        json={"task": "Plan the day", "role_ids": ["main"]},
    )
    assert resp.status_code == 503
    assert "engine" in resp.json()["detail"].lower()


def test_team_run_with_engine_returns_verified_receipt(client):
    engine = FakeEngine(sleep_s=0.04)
    _attach_engine(client, engine)

    resp = client.post(
        "/v1/agents/team/presets/research-squad/run",
        json={
            "task": "Evaluate the launch plan",
            "role_ids": ["main", "research", "knowledge"],
            "max_parallel": 2,
            "max_tokens": 9999,
        },
    )
    assert resp.status_code == 200
    receipt = resp.json()
    assert receipt["status"] == "passed"
    assert receipt["preset"]["id"] == "research-squad"
    assert receipt["task"] == "Evaluate the launch plan"
    assert receipt["max_parallel"] == 2
    assert [r["role_id"] for r in receipt["roles"]] == ["main", "research", "knowledge"]
    assert all(r["status"] == "completed" for r in receipt["roles"])
    assert receipt["roles"][0]["text"] == "Contribution from main for the task"
    assert receipt["roles"][1]["text"] == "Contribution from research for the task"
    assert receipt["verification"]["kind"] == "executor"
    assert receipt["verification"]["independent"] is True
    assert receipt["verification"]["status"] == "passed"
    assert receipt["summary"]["roles_completed"] == 3
    # 3 role calls + 1 independent verifier call
    assert len(engine.calls) == 4
    assert all(call["model"] == "fake-model" for call in engine.calls)
    assert all(call["max_tokens"] == 2048 for call in engine.calls[:3])
    assert engine.calls[-1]["temperature"] == 0.0
    assert engine.calls[-1]["max_tokens"] == 512
    verifier_prompt = engine.calls[-1]["user"]
    assert "Contribution from main" in verifier_prompt
    assert "Contribution from knowledge" in verifier_prompt
    assert "strict JSON" in verifier_prompt


def test_team_run_reports_partial_when_role_or_verifier_fails(client):
    engine = FakeEngine(fail_role="research")
    _attach_engine(client, engine)
    resp = client.post(
        "/v1/agents/team/presets/research-squad/run",
        json={"task": "Check facts", "role_ids": ["main", "research", "knowledge"]},
    )
    assert resp.status_code == 200
    receipt = resp.json()
    assert receipt["status"] == "partial"
    failed = [r for r in receipt["roles"] if r["status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["role_id"] == "research"
    assert "backend unavailable" in failed[0]["error"]


def test_team_run_unknown_role_returns_404(client):
    _attach_engine(client, FakeEngine())
    resp = client.post(
        "/v1/agents/team/presets/personal-assistant/run",
        json={"task": "x", "role_ids": ["missing"]},
    )
    assert resp.status_code == 404