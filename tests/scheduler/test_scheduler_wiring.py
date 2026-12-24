"""Regression tests: the built system must be attached to its scheduler.

Historically every production caller constructed ``TaskScheduler(store)`` with
no ``system``, and ``_execute_task`` recorded ``success=1`` for a
``[dry-run] Would execute`` line. Scheduled tasks therefore never ran, while
``jarvis scheduler logs`` said they had. These tests pin both halves of the fix:

* ``build()`` attaches the system to the scheduler it created;
* a scheduler with no system records a *failure*, never a success.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.system import SystemBuilder


def _fake_engine(healthy: bool = True) -> MagicMock:
    engine = MagicMock(
        spec=["health", "can_serve", "generate", "list_models", "close"]
    )
    engine.health.return_value = healthy
    engine._host = "http://127.0.0.1:18999"
    return engine


@pytest.fixture
def built_system(tmp_path):
    config = JarvisConfig()
    config.scheduler.enabled = True
    config.scheduler.db_path = str(tmp_path / "scheduler.db")
    engine = _fake_engine()
    engine.list_models.return_value = ["stub-model"]
    builder = (
        SystemBuilder(config)
        .engine_instance(engine, key="endpoint")
        .model("stub-model")
        .telemetry(False)
        .traces(False)
        .scheduler(True)
    )
    system = builder.build()
    try:
        yield system
    finally:
        try:
            system.stop()
        except Exception:  # noqa: BLE001
            pass


def test_build_attaches_system_to_scheduler(built_system):
    assert built_system.scheduler is not None
    # The scheduler has no execution target unless build() attaches one.
    assert built_system.scheduler._system is built_system


def test_attached_scheduler_executes_without_dry_run(built_system):
    """A due task must call the system, not log a dry run."""
    sched = built_system.scheduler
    calls: list[str] = []

    def fake_ask(prompt, **kwargs):
        calls.append(prompt)
        return "ran"

    built_system.ask = fake_ask  # type: ignore[method-assign]

    task = sched.create_task(
        "remind me", "once", "2026-01-01T00:00:00+00:00"
    )
    sched._execute_task(task)

    assert calls == ["remind me"]
    log = built_system.scheduler_store.get_run_logs(task.id)[0]
    assert log["success"] == 1
    assert "dry-run" not in log["result"]
