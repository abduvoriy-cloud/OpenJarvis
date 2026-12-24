"""Tests for OJ-P18-M01 persisted operator heartbeat/runtime state."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.operators.manager import OperatorManager
from openjarvis.operators.types import OperatorManifest
from openjarvis.scheduler.scheduler import TaskScheduler
from openjarvis.scheduler.store import SchedulerStore


def _manifest(op_id: str = "op", **kwargs) -> OperatorManifest:
    data = {
        "id": op_id,
        "name": "Persisted Operator",
        "tools": ["think"],
        "schedule_type": "interval",
        "schedule_value": "300",
    }
    data.update(kwargs)
    return OperatorManifest(**data)


def _system_with_store(store: SchedulerStore):
    system = MagicMock()
    system.config = JarvisConfig()
    system.config.operators.rate_limit_enabled = True
    system.config.operators.rate_limit_rpm = 60
    system.config.operators.rate_limit_burst = 10
    system.bus = EventBus()
    system.capability_policy = None
    system.operator_manager = None
    scheduler = TaskScheduler(store)
    scheduler.set_system(system)
    system.scheduler = scheduler
    return system


def test_scheduler_store_operator_runtime_roundtrip(tmp_path: Path):
    store = SchedulerStore(tmp_path / "scheduler.db")
    try:
        assert store.get_operator_runtime("op") is None
        state = {
            "last_tick_at": "2026-12-24T10:00:00+00:00",
            "last_success_at": None,
            "last_error": "boom",
            "last_duration_ms": 12.5,
            "consecutive_failures": 2,
            "total_ticks": 5,
            "total_failures": 2,
        }
        store.save_operator_runtime("op", state)
        loaded = store.get_operator_runtime("op")
        assert loaded is not None
        assert loaded["operator_id"] == "op"
        assert loaded["last_error"] == "boom"
        assert loaded["consecutive_failures"] == 2
        assert loaded["total_ticks"] == 5
        assert loaded["last_duration_ms"] == 12.5
        assert set(store.list_operator_runtime()) == {"op"}

        updated = dict(state, total_ticks=6, consecutive_failures=0)
        store.save_operator_runtime("op", updated)
        loaded = store.get_operator_runtime("op")
        assert loaded is not None
        assert loaded["total_ticks"] == 6
        assert loaded["consecutive_failures"] == 0

        store.delete_operator_runtime("op")
        assert store.get_operator_runtime("op") is None
    finally:
        store.close()


def test_runtime_table_created_on_legacy_db(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE scheduled_tasks (id TEXT PRIMARY KEY, prompt TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()

    store = SchedulerStore(db_path)
    try:
        store.save_operator_runtime(
            "op", {"total_ticks": 1, "consecutive_failures": 0}
        )
        loaded = store.get_operator_runtime("op")
        assert loaded is not None
        assert loaded["total_ticks"] == 1
    finally:
        store.close()


def test_manager_restores_failures_and_degraded_health_after_restart(
    tmp_path: Path,
):
    db_path = tmp_path / "scheduler.db"
    manifest = _manifest("restart_op")
    manifest.settings = {"heartbeat_timeout_seconds": 3600}

    store1 = SchedulerStore(db_path)
    try:
        system1 = _system_with_store(store1)
        mgr1 = OperatorManager(system1)
        system1.operator_manager = mgr1
        mgr1.register(manifest)
        mgr1.activate("restart_op")
        for _ in range(3):
            mgr1.record_tick(
                "restart_op",
                False,
                error="tick exploded",
                duration_seconds=0.1,
            )
        state1 = mgr1.runtime_state("restart_op")
        assert state1["consecutive_failures"] == 3
        assert state1["total_ticks"] == 3
        assert state1["total_failures"] == 3
    finally:
        store1.close()

    # New process: new store + scheduler + manager on the same database.
    store2 = SchedulerStore(db_path)
    try:
        system2 = _system_with_store(store2)
        mgr2 = OperatorManager(system2)
        system2.operator_manager = mgr2
        mgr2.register(manifest)
        restored = mgr2.runtime_state("restart_op")
        assert restored["consecutive_failures"] == 3
        assert restored["total_ticks"] == 3
        assert restored["total_failures"] == 3
        assert restored["last_error"] == "tick exploded"
        assert restored["last_tick_at"]

        status = {entry["id"]: entry for entry in mgr2.status()}
        entry = status["restart_op"]
        assert entry["total_ticks"] == 3
        assert entry["consecutive_failures"] == 3
        assert entry["health"] == "degraded"
    finally:
        store2.close()


def test_manager_success_resets_failures_and_persists(tmp_path: Path):
    db_path = tmp_path / "scheduler.db"
    manifest = _manifest("reset_op")

    store1 = SchedulerStore(db_path)
    try:
        system1 = _system_with_store(store1)
        mgr1 = OperatorManager(system1)
        mgr1.register(manifest)
        mgr1.record_tick("reset_op", False, error="first failure")
        mgr1.record_tick("reset_op", False, error="second failure")
    finally:
        store1.close()

    store2 = SchedulerStore(db_path)
    try:
        system2 = _system_with_store(store2)
        mgr2 = OperatorManager(system2)
        mgr2.register(manifest)
        assert mgr2.runtime_state("reset_op")["consecutive_failures"] == 2
        mgr2.record_tick("reset_op", True, duration_seconds=0.25)
        state = mgr2.runtime_state("reset_op")
        assert state["consecutive_failures"] == 0
        assert state["last_error"] == ""
        assert state["total_ticks"] == 3
        assert state["total_failures"] == 2
        last_success = state["last_success_at"]
        assert last_success
        assert state["last_duration_ms"] == 250.0
    finally:
        store2.close()

    store3 = SchedulerStore(db_path)
    try:
        system3 = _system_with_store(store3)
        mgr3 = OperatorManager(system3)
        mgr3.register(manifest)
        state = mgr3.runtime_state("reset_op")
        assert state["consecutive_failures"] == 0
        assert state["total_ticks"] == 3
        assert state["last_error"] == ""
        assert state["last_success_at"] == last_success
    finally:
        store3.close()


def test_manager_runtime_state_loads_without_register(tmp_path: Path):
    db_path = tmp_path / "scheduler.db"
    store1 = SchedulerStore(db_path)
    try:
        store1.save_operator_runtime(
            "ghost",
            {
                "total_ticks": 4,
                "consecutive_failures": 1,
                "last_error": "prior",
                "last_duration_ms": 3.0,
            },
        )
    finally:
        store1.close()

    store2 = SchedulerStore(db_path)
    try:
        system2 = _system_with_store(store2)
        mgr2 = OperatorManager(system2)
        state = mgr2.runtime_state("ghost")
        assert state["total_ticks"] == 4
        assert state["consecutive_failures"] == 1
        assert state["last_error"] == "prior"
    finally:
        store2.close()


def test_persistence_error_does_not_fail_tick():
    class BrokenStore:
        def get_operator_runtime(self, operator_id):
            raise RuntimeError("db unavailable")

        def save_operator_runtime(self, operator_id, state):
            raise RuntimeError("db unavailable")

    system = SimpleNamespace(
        scheduler=SimpleNamespace(_store=BrokenStore()),
        config=None,
        capability_policy=None,
    )
    mgr = OperatorManager(system)
    mgr.register(_manifest("broken"))
    mgr.record_tick("broken", False, error="tick failed")
    state = mgr.runtime_state("broken")
    assert state["total_ticks"] == 1
    assert state["consecutive_failures"] == 1
    assert state["last_error"] == "tick failed"


def test_store_without_runtime_methods_falls_back_to_memory():
    class LegacyStore:
        pass

    system = SimpleNamespace(
        scheduler=SimpleNamespace(_store=LegacyStore()),
        config=None,
        capability_policy=None,
    )
    mgr = OperatorManager(system)
    mgr.register(_manifest("legacy"))
    mgr.record_tick("legacy", True)
    assert mgr.runtime_state("legacy")["total_ticks"] == 1


def test_malformed_persisted_runtime_is_normalized(tmp_path: Path):
    db_path = tmp_path / "scheduler.db"
    store = SchedulerStore(db_path)
    try:
        store.save_operator_runtime(
            "bad",
            {
                "last_error": 123,
                "last_duration_ms": -5,
                "consecutive_failures": -2,
                "total_ticks": "nope",
                "total_failures": 2,
            },
        )
        system = _system_with_store(store)
        mgr = OperatorManager(system)
        state = mgr.runtime_state("bad")
        assert state["consecutive_failures"] == 0
        assert state["total_ticks"] == 0
        assert state["total_failures"] == 2
        assert state["last_error"] == "123"
        assert state["last_duration_ms"] == 0.0
    finally:
        store.close()


def test_scheduler_tick_persists_failure_through_real_store(tmp_path: Path):
    db_path = tmp_path / "scheduler.db"
    store = SchedulerStore(db_path)
    try:
        system = _system_with_store(store)
        mgr = OperatorManager(system)
        system.operator_manager = mgr
        manifest = _manifest("sched_op")
        mgr.register(manifest)
        mgr.activate("sched_op")
        system.ask = MagicMock(side_effect=RuntimeError("scheduler boom"))

        task_id = "operator:sched_op"
        task_row = store.get_task(task_id)
        assert task_row is not None
        task = next(
            t for t in system.scheduler.list_tasks() if t.id == task_id
        )
        system.scheduler._execute_task(task)
        stored = store.get_operator_runtime("sched_op")
        assert stored is not None
        assert stored["total_ticks"] == 1
        assert stored["consecutive_failures"] == 1
        assert "scheduler boom" in stored["last_error"]
    finally:
        store.close()
