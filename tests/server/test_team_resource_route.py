"""HTTP team route wiring to the Resource Manager."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from openjarvis.agents.manager import AgentManager
from openjarvis.system.resource_manager import ResourceManager, ResourcePolicy

try:
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover
    HAS_FASTAPI = False

pytestmark = pytest.mark.skipif(not HAS_FASTAPI, reason="fastapi not installed")


class FakeEngine:
    def __init__(self):
        self.calls = []

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        system = messages[0].content or ""
        user = messages[1].content or ""
        self.calls.append({"system": system, "user": user, "model": model})
        if "independent cross-check verifier" in system:
            return {
                "content": '{"status":"passed","summary":"coherent team output","issues":[]}'
            }
        match = re.search(r"\(([a-z]+)\)", user)
        role_id = match.group(1) if match else "unknown"
        return {"content": f"Contribution from {role_id} for the task"}

    def list_models(self):
        return ["fake-model"]


def _manager(*, max_parallel: int = 2, available_mb: float = 4096.0) -> ResourceManager:
    return ResourceManager(
        ResourcePolicy(
            max_parallel=max_parallel,
            min_free_ram_mb=1024,
            target_free_ram_mb=2048,
        ),
        cpu_probe=lambda: {"percent": 5.0, "count": 4},
        memory_probe=lambda: {
            "total_mb": 16000.0,
            "available_mb": available_mb,
            "used_mb": 16000.0 - available_mb,
            "percent": round((16000.0 - available_mb) / 16000.0 * 100.0, 1),
        },
        vram_probe=lambda: {
            "total_mb": 4096.0,
            "used_mb": 512.0,
            "free_mb": 3584.0,
            "source": "test",
        },
        snapshot_ttl_s=0.0,
    )


@pytest.fixture
def manager(tmp_path):
    mgr = AgentManager(str(Path(tmp_path) / "agents.db"))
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


def test_team_run_route_uses_app_state_resource_manager_and_rejects_low_memory(
    client,
):
    engine = FakeEngine()
    client.app.state.engine = engine
    client.app.state.model = "fake-model"
    client.app.state.resource_manager = _manager(available_mb=100.0)

    resp = client.post(
        "/v1/agents/team/presets/research-squad/run",
        json={"task": "Check facts", "role_ids": ["main", "knowledge"]},
    )

    assert resp.status_code == 200
    receipt = resp.json()
    assert receipt["status"] == "failed"
    assert all("ResourceExhausted" in role["error"] for role in receipt["roles"])
    assert engine.calls == []


def test_team_run_route_clamps_requested_parallelism_to_manager_policy(client):
    engine = FakeEngine()
    client.app.state.engine = engine
    client.app.state.model = "fake-model"
    client.app.state.resource_manager = _manager(max_parallel=1)

    resp = client.post(
        "/v1/agents/team/presets/personal-assistant/run",
        json={
            "task": "Prepare my day",
            "role_ids": ["main", "planning"],
            "max_parallel": 4,
        },
    )

    assert resp.status_code == 200
    receipt = resp.json()
    assert receipt["max_parallel"] == 1
    assert receipt["status"] == "passed"
    assert receipt["overlap_observed"] is False
    assert [role["status"] for role in receipt["roles"]] == ["completed", "completed"]
    # 2 role calls + 1 verifier call, all admitted sequentially.
    assert len(engine.calls) == 3
