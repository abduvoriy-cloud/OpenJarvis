"""Resource Manager admission for team preset execution."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager

from openjarvis.agents import team_presets as tp
from openjarvis.system.resource_manager import (
    ResourceBusy,
    ResourceManager,
    ResourcePolicy,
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


class _RejectAfterManager:
    """Allow the first N admissions, then reject like a busy manager."""

    def __init__(self, allowed: int):
        self.policy = ResourcePolicy(max_parallel=2)
        self._allowed = allowed
        self._calls = 0
        self._lock = threading.Lock()

    @contextmanager
    def admit(self, *, timeout=None):
        with self._lock:
            self._calls += 1
            call = self._calls
        if call > self._allowed:
            raise ResourceBusy("no resource concurrency slot available before timeout")
        yield None


def test_run_team_clamps_workers_and_admits_each_role_call():
    manager = _manager(max_parallel=1)
    active = 0
    peak = 0
    lock = threading.Lock()

    def executor(role_task):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return f"{role_task.role.id} done"

    receipt = tp.run_team(
        "personal-assistant",
        "Serialize through resources",
        executor,
        role_ids=["main", "planning"],
        max_parallel=3,
        resource_manager=manager,
        resource_timeout_s=0.05,
    )

    assert receipt["max_parallel"] == 1
    assert receipt["status"] == "passed"
    assert receipt["overlap_observed"] is False
    assert receipt["parallel_groups"] == [["main"], ["planning"]]
    assert peak == 1
    assert manager.snapshot()["concurrency"]["active"] == 0


def test_run_team_marks_roles_failed_when_resource_admission_rejects():
    manager = _manager(available_mb=100.0)
    calls: list[str] = []

    def executor(role_task):
        calls.append(role_task.role.id)
        return f"{role_task.role.id} should not run"

    receipt = tp.run_team(
        "personal-assistant",
        "Low memory",
        executor,
        role_ids=["main", "planning"],
        max_parallel=2,
        resource_manager=manager,
        resource_timeout_s=0.05,
    )

    assert calls == []
    assert receipt["status"] == "failed"
    assert all(role["status"] == "failed" for role in receipt["roles"])
    assert all("ResourceExhausted" in role["error"] for role in receipt["roles"])
    assert all(
        role["metadata"]["failure_category"] == "resource_exhausted"
        for role in receipt["roles"]
    )
    assert receipt["verification"]["status"] == "failed"


def test_run_team_verifier_resource_rejection_is_reported():
    manager = _RejectAfterManager(allowed=2)

    def executor(role_task):
        return f"{role_task.role.id} contribution"

    def verifier(verifier_task):
        return '{"status":"passed","summary":"ok","issues":[]}'

    receipt = tp.run_team(
        "personal-assistant",
        "Cross-check under pressure",
        executor,
        verifier=verifier,
        role_ids=["main", "planning"],
        max_parallel=2,
        resource_manager=manager,
        resource_timeout_s=0.05,
    )

    assert [role["status"] for role in receipt["roles"]] == ["completed", "completed"]
    assert receipt["verification"]["status"] == "failed"
    assert "ResourceBusy" in receipt["verification"]["summary"]
    assert receipt["status"] == "partial"
