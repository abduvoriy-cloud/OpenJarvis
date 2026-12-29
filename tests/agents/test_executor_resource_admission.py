"""Resource Manager admission in AgentExecutor."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from openjarvis.agents.errors import FatalError, classify_error
from openjarvis.core.events import EventBus
from openjarvis.system.resource_manager import (
    ResourceBusy,
    ResourceExhausted,
    ResourceManager,
    ResourcePolicy,
)

REGISTRY_PATH = "openjarvis.core.registry.AgentRegistry.get"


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


def test_run_ephemeral_rejects_when_resources_are_low_without_running_agent():
    from openjarvis.agents.executor import AgentExecutor

    executor = AgentExecutor(
        manager=MagicMock(),
        event_bus=MagicMock(),
        resource_manager=_manager(available_mb=100.0),
        resource_timeout_s=0.05,
    )
    agent_cls = MagicMock()

    with patch(REGISTRY_PATH, return_value=agent_cls):
        with pytest.raises(ResourceExhausted):
            executor.run_ephemeral(
                agent_type="simple",
                system_prompt="prompt",
                input_text="hello",
            )

    assert agent_cls.called is False


def test_run_ephemeral_releases_slot_after_success_and_exception():
    from openjarvis.agents.executor import AgentExecutor

    manager = _manager(max_parallel=1)
    executor = AgentExecutor(
        manager=MagicMock(),
        event_bus=MagicMock(),
        resource_manager=manager,
        resource_timeout_s=0.05,
    )
    agent_cls = MagicMock()
    instance = agent_cls.return_value
    instance.run.side_effect = [
        MagicMock(content="first"),
        RuntimeError("ephemeral exploded"),
        MagicMock(content="third"),
    ]

    with patch(REGISTRY_PATH, return_value=agent_cls):
        first = executor.run_ephemeral("simple", "prompt", "one")
        with pytest.raises(RuntimeError):
            executor.run_ephemeral("simple", "prompt", "two")
        third = executor.run_ephemeral("simple", "prompt", "three")

    assert first.content == "first"
    assert third.content == "third"
    assert instance.run.call_count == 3
    assert manager.snapshot()["concurrency"]["active"] == 0


def test_managed_tick_resource_rejection_is_fatal_and_not_retried(
    tmp_path, monkeypatch
):
    from openjarvis.agents.executor import AgentExecutor
    from openjarvis.agents.manager import AgentManager

    monkeypatch.setattr("openjarvis.agents.executor.retry_delay", lambda attempt: 0)
    mgr = AgentManager(str(tmp_path / "agents.db"))
    agent = mgr.create_agent(name="low-memory", agent_type="monitor_operative")
    executor = AgentExecutor(
        mgr,
        EventBus(),
        resource_manager=_manager(available_mb=100.0),
        resource_timeout_s=0.05,
    )
    calls = 0
    original = executor._invoke_agent

    def spy(a):
        nonlocal calls
        calls += 1
        return original(a)

    monkeypatch.setattr(executor, "_invoke_agent", spy)
    try:
        executor.execute_tick(agent["id"])
        updated = mgr.get_agent(agent["id"])
    finally:
        mgr.close()

    assert calls == 1
    assert updated["status"] == "error"
    assert "ERROR: RAM headroom is below" in (updated.get("summary_memory") or "")


def test_managed_tick_busy_slot_times_out_without_retry(tmp_path, monkeypatch):
    from openjarvis.agents.executor import AgentExecutor
    from openjarvis.agents.manager import AgentManager

    monkeypatch.setattr("openjarvis.agents.executor.retry_delay", lambda attempt: 0)
    manager = _manager(max_parallel=1)
    mgr = AgentManager(str(tmp_path / "agents.db"))
    agent = mgr.create_agent(name="busy-slot", agent_type="monitor_operative")
    executor = AgentExecutor(
        mgr,
        EventBus(),
        resource_manager=manager,
        resource_timeout_s=0.05,
    )
    calls = 0
    original = executor._invoke_agent

    def spy(a):
        nonlocal calls
        calls += 1
        return original(a)

    monkeypatch.setattr(executor, "_invoke_agent", spy)
    try:
        with manager.admit(timeout=0.0):
            started = time.perf_counter()
            executor.execute_tick(agent["id"])
            elapsed = time.perf_counter() - started
        updated = mgr.get_agent(agent["id"])
    finally:
        mgr.close()

    assert elapsed < 2.0
    assert calls == 1
    assert updated["status"] == "error"
    assert "ERROR: no resource concurrency slot" in (updated.get("summary_memory") or "")
    assert manager.snapshot()["concurrency"]["active"] == 0


@pytest.mark.parametrize(
    "exc",
    [
        ResourceExhausted("RAM headroom is below the configured minimum"),
        ResourceBusy("no resource concurrency slot available before timeout"),
    ],
)
def test_classify_error_marks_resource_admission_fatal(exc):
    classified = classify_error(exc)
    assert isinstance(classified, FatalError)
    assert classified.retryable is False
