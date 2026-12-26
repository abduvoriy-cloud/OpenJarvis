"""The API server must run due TaskScheduler work (digest, reminders, alarms)."""

from __future__ import annotations

import importlib
from types import SimpleNamespace

serve_module = importlib.import_module("openjarvis.cli.serve")
scheduler_module = importlib.import_module("openjarvis.scheduler.scheduler")
store_module = importlib.import_module("openjarvis.scheduler.store")


def _config(*, digest_enabled: bool = False, scheduler_enabled: bool = False):
    return SimpleNamespace(
        digest=SimpleNamespace(enabled=digest_enabled),
        scheduler=SimpleNamespace(
            enabled=scheduler_enabled,
            db_path="",
            poll_interval=30,
        ),
    )


def test_task_scheduler_starts_when_digest_enabled(monkeypatch) -> None:
    started = {}

    class FakeStore:
        def __init__(self, db_path: str) -> None:
            started["db_path"] = db_path

        def close(self) -> None:
            started["closed"] = True

    class FakeScheduler:
        def __init__(self, store, system=None, *, poll_interval=60, bus=None) -> None:
            started["store"] = store
            started["system"] = system
            started["poll_interval"] = poll_interval
            started["bus"] = bus

        def start(self) -> None:
            started["started"] = True

    monkeypatch.setattr(store_module, "SchedulerStore", FakeStore)
    monkeypatch.setattr(scheduler_module, "TaskScheduler", FakeScheduler)

    system = object()
    bus = object()
    scheduler, store = serve_module._start_task_scheduler(
        _config(digest_enabled=True), system, bus
    )

    assert scheduler is not None
    assert store is not None
    assert started["started"] is True
    assert started["system"] is system
    assert started["bus"] is bus
    assert started["poll_interval"] == 30
    assert started["db_path"].endswith("scheduler.db")


def test_task_scheduler_starts_when_scheduler_enabled(monkeypatch) -> None:
    started = []

    class FakeStore:
        def __init__(self, db_path: str) -> None:
            pass

        def close(self) -> None:
            pass

    class FakeScheduler:
        def __init__(self, store, system=None, *, poll_interval=60, bus=None) -> None:
            pass

        def start(self) -> None:
            started.append(True)

    monkeypatch.setattr(store_module, "SchedulerStore", FakeStore)
    monkeypatch.setattr(scheduler_module, "TaskScheduler", FakeScheduler)

    scheduler, store = serve_module._start_task_scheduler(
        _config(scheduler_enabled=True)
    )

    assert scheduler is not None
    assert store is not None
    assert started == [True]


def test_task_scheduler_stays_off_when_nothing_is_scheduled(monkeypatch) -> None:
    class Boom:
        def __init__(self, *args, **kwargs) -> None:
            raise AssertionError("must not open the scheduler store")

    monkeypatch.setattr(store_module, "SchedulerStore", Boom)

    assert serve_module._start_task_scheduler(_config()) == (None, None)


def test_task_scheduler_init_failure_never_blocks_boot(monkeypatch) -> None:
    closed = []

    class FakeStore:
        def __init__(self, db_path: str) -> None:
            pass

        def close(self) -> None:
            closed.append(True)

    class FakeScheduler:
        def __init__(self, store, system=None, *, poll_interval=60, bus=None) -> None:
            pass

        def start(self) -> None:
            raise RuntimeError("boom")

    monkeypatch.setattr(store_module, "SchedulerStore", FakeStore)
    monkeypatch.setattr(scheduler_module, "TaskScheduler", FakeScheduler)

    assert serve_module._start_task_scheduler(_config(digest_enabled=True)) == (
        None,
        None,
    )
    assert closed == [True]
