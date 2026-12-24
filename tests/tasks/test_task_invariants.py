"""Invariants the verified task workflow must preserve.

Mission 11 is deterministic for its supported intents: planning, approval and
execution must not load a model, call an LLM, change routing defaults, or write
into the memory system.  These tests pin those boundaries alongside the
existing Mission 10 routing/speech suites.
"""

from __future__ import annotations

import ast
from pathlib import Path

from openjarvis.core.registry import EngineRegistry, ModelRegistry
from openjarvis.core.types import RoutingContext
from openjarvis.learning.routing.tiered_policy import TieredRouterPolicy
from openjarvis.tasks import TaskService, TaskStore


def _tasks_source_files() -> list[Path]:
    root = Path(__file__).resolve().parents[2] / "src" / "openjarvis" / "tasks"
    return sorted(root.glob("*.py"))


def test_task_package_has_no_model_network_or_memory_imports() -> None:
    forbidden = (
        "openjarvis.engine",
        "openjarvis.system",
        "openjarvis.agents",
        "openjarvis.server",
        "openjarvis.learning",
        "openjarvis.memory",
        "ollama",
        "httpx",
        "requests",
        "urllib",
    )
    for path in _tasks_source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                for prefix in forbidden:
                    assert not name.startswith(prefix), (
                        f"{path.name} imports {name!r}; deterministic tasks must "
                        f"not depend on {prefix!r}"
                    )


def test_deterministic_task_workflow_makes_no_llm_routing_or_system_calls(
    tmp_path: Path, monkeypatch
) -> None:
    import openjarvis.core.registry as registry_module
    import openjarvis.system.builder as builder_module

    def explode(*args, **kwargs):
        raise AssertionError("task workflow must not initialize a model or system")

    class _BoomBuilder:
        def __init__(self, *args, **kwargs):
            explode()

    monkeypatch.setattr(builder_module, "SystemBuilder", _BoomBuilder)
    monkeypatch.setattr(
        EngineRegistry, "create", classmethod(lambda cls, *a, **k: explode())
    )
    monkeypatch.setattr(
        ModelRegistry, "create", classmethod(lambda cls, *a, **k: explode())
    )
    monkeypatch.setattr(TieredRouterPolicy, "decide", lambda self, ctx: explode())
    assert registry_module.EngineRegistry is EngineRegistry

    service = TaskService(
        store=TaskStore(tmp_path / "tasks.db"),
        auto_recover=False,
    )
    service.plan("calculate 10*10", task_id="no-llm")
    done = service.run_task("no-llm")
    assert done["state"] == "COMPLETED"
    assert "100" in done["receipts"][0]["execution"]["result_preview"]


def test_mission10_routing_defaults_remain_unchanged() -> None:
    models = ["qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b"]
    policy = TieredRouterPolicy(models, default_model="qwen3.5:4b")
    # 2B fast lane is disabled by default.
    trivial = policy.decide(RoutingContext(query="hi", complexity_score=0.05))
    assert trivial.model == "qwen3.5:4b"
    assert trivial.tier == "default"
    # Difficulty alone never escalates to the 9B.
    hard = policy.decide(
        RoutingContext(query="prove it", complexity_score=0.95, has_reasoning=True)
    )
    assert hard.model == "qwen3.5:4b"
    # The 9B is explicit-only.
    deep = policy.decide(
        RoutingContext(query="deep dive", complexity_score=0.9, metadata={"escalate": True})
    )
    assert deep.model == "qwen3.5:9b"
    # Turning the fast lane on is explicit configuration, and only then.
    fast_policy = TieredRouterPolicy(
        models, default_model="qwen3.5:4b", fast_lane_enabled=True
    )
    assert (
        fast_policy.decide(RoutingContext(query="hi", complexity_score=0.05)).model
        == "qwen3.5:2b"
    )
