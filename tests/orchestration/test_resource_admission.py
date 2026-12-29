"""Resource Manager admission in the orchestration coordinator."""

from __future__ import annotations

import threading
import time

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.coordinator import OrchestrationCoordinator
from openjarvis.orchestration.planner import Plan, PlanStep
from openjarvis.system.resource_manager import ResourceManager, ResourcePolicy


class ScriptedEngine:
    engine_id = "ollama"

    def __init__(self, contents):
        self.contents = list(contents)

    def list_models(self):
        return ["qwen3.5:2b"]

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        if self.contents:
            return {"content": self.contents.pop(0)}
        return {"content": "ok"}


@pytest.fixture(autouse=True)
def _models(monkeypatch):
    from openjarvis.orchestration.capabilities import ModelCapabilities

    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id="qwen3.5:2b",
                engine_key="ollama",
                local=True,
                parameter_count_b=2.0,
                context_length=131072,
                supports_tools=True,
                source="test",
            )
        ],
    )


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


def _make_agent(key, behaviour):
    @AgentRegistry.register(key)
    class _Specialist(BaseAgent):
        agent_id = key

        def run(self, input, context=None, **kwargs):
            return behaviour(input, context, key)

    return _Specialist


def _coordinator(engine, plan, **kwargs):
    coordinator = OrchestrationCoordinator(
        engine=engine, model="qwen3.5:2b", engine_key="ollama", **kwargs
    )
    coordinator._planner = type("P", (), {"plan": lambda self, goal, **k: plan})()
    return coordinator


def test_resource_rejection_blocks_step_without_retry_or_agent_run():
    calls: list[int] = []

    def behaviour(text, ctx, key):
        calls.append(1)
        return AgentResult(content="should not run")

    _make_agent("res_blocked", behaviour)
    plan = Plan(
        goal="work",
        steps=(
            PlanStep(index=1, goal="work", agent="res_blocked", depends_on=()),
        ),
        source="test",
    )
    coordinator = _coordinator(
        ScriptedEngine([]),
        plan,
        resource_manager=_manager(available_mb=100.0),
        resource_timeout_s=0.05,
    )

    result = coordinator.run("work")

    assert calls == []
    step = result.steps[0]
    assert step.blocked is True
    assert step.ok is False
    assert step.content == ""
    assert step.failure["category"] == "resource_exhausted"
    assert step.failure["retryable"] is False
    assert step.recovery["attempts"] == 1
    assert step.recovery["recovered"] is False
    assert step.recovery["retry_blocked"]["category"] == "resource_exhausted"
    assert result.ok is False
    assert result.needs_attention


def test_resource_policy_clamps_coordinator_parallelism():
    plan = Plan(
        goal="work",
        steps=(
            PlanStep(index=1, goal="work", agent="res_clamp", depends_on=()),
        ),
        source="test",
    )
    coordinator = _coordinator(
        ScriptedEngine([]),
        plan,
        max_parallel=4,
        resource_manager=_manager(max_parallel=1),
    )
    assert coordinator._max_parallel == 1


def test_busy_resource_slot_times_out_quickly_and_blocks_step():
    calls: list[int] = []

    def behaviour(text, ctx, key):
        calls.append(1)
        return AgentResult(content="should not run")

    _make_agent("res_busy", behaviour)
    plan = Plan(
        goal="work",
        steps=(
            PlanStep(index=1, goal="work", agent="res_busy", depends_on=()),
        ),
        source="test",
    )
    manager = _manager(max_parallel=1)
    coordinator = _coordinator(
        ScriptedEngine([]),
        plan,
        resource_manager=manager,
        resource_timeout_s=0.05,
    )

    with manager.admit(timeout=0.0):
        started = time.perf_counter()
        result = coordinator.run("work")
        elapsed = time.perf_counter() - started

    assert elapsed < 2.0
    assert calls == []
    step = result.steps[0]
    assert step.blocked is True
    assert step.failure["category"] == "resource_exhausted"
    assert step.recovery["attempts"] == 1
    assert step.recovery["retry_blocked"]["retryable"] is False
    assert manager.snapshot()["concurrency"]["active"] == 0


def test_admission_slot_is_released_after_success_and_exception():
    routes: list[str] = []

    def good(text, ctx, key):
        routes.append(key)
        return AgentResult(content="done")

    def broken(text, ctx, key):
        routes.append(key)
        raise RuntimeError("specialist exploded")

    _make_agent("res_good", good)
    _make_agent("res_broken", broken)
    plan = Plan(
        goal="two sequential jobs",
        steps=(
            PlanStep(index=1, goal="good", agent="res_good"),
            PlanStep(index=2, goal="broken", agent="res_broken", depends_on=(1,)),
        ),
        source="test",
    )
    manager = _manager(max_parallel=1)
    coordinator = _coordinator(
        ScriptedEngine([]),
        plan,
        resource_manager=manager,
        resource_timeout_s=0.05,
    )

    result = coordinator.run("two sequential jobs")

    assert routes[0] == "res_good"
    assert routes[1:]
    assert set(routes[1:]) == {"res_broken"}
    assert result.steps[0].ok is True
    assert result.steps[1].ok is False
    assert "specialist exploded" in result.steps[1].error
    assert manager.snapshot()["concurrency"]["active"] == 0


def test_clamped_parallel_steps_run_serially_without_deadlock():
    active = 0
    peak = 0
    lock = threading.Lock()

    def behaviour(text, ctx, key):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return AgentResult(content=f"{key} done")

    _make_agent("res_serial_a", behaviour)
    _make_agent("res_serial_b", behaviour)
    plan = Plan(
        goal="two independent jobs",
        steps=(
            PlanStep(index=1, goal="job one", agent="res_serial_a", depends_on=()),
            PlanStep(index=2, goal="job two", agent="res_serial_b", depends_on=()),
        ),
        source="test",
    )
    coordinator = _coordinator(
        ScriptedEngine(["combined"]),
        plan,
        max_parallel=4,
        resource_manager=_manager(max_parallel=1),
        resource_timeout_s=0.05,
    )

    result = coordinator.run("two independent jobs")

    assert coordinator._max_parallel == 1
    assert peak == 1
    assert result.parallel_groups == []
    assert [step.ok for step in result.steps] == [True, True]
