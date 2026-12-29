"""Tests for the unified bounded resource manager."""

from __future__ import annotations

import threading
import time

import pytest

from openjarvis.system.resource_manager import (
    ResourceBusy,
    ResourceExhausted,
    ResourceManager,
    ResourcePolicy,
    get_resource_manager,
    reset_resource_manager,
)


def _manager(
    *,
    policy=None,
    cpu=None,
    memory=None,
    vram=None,
    clock=None,
    ttl=0.0,
):
    return ResourceManager(
        policy or ResourcePolicy(),
        cpu_probe=cpu,
        memory_probe=memory,
        vram_probe=vram,
        clock=clock,
        snapshot_ttl_s=ttl,
    )


def _healthy_probes():
    return {
        "cpu": lambda: {"percent": 12.5, "count": 12},
        "memory": lambda: {
            "total_mb": 16000.0,
            "available_mb": 4096.0,
            "used_mb": 11904.0,
            "percent": 75.0,
        },
        "vram": lambda: {
            "total_mb": 4096.0,
            "used_mb": 1024.0,
            "free_mb": 3072.0,
            "source": "nvidia-smi",
        },
    }


def test_policy_clamps_invalid_values_and_parses_env():
    p = ResourcePolicy(
        max_parallel=99,
        min_free_ram_mb=-5,
        target_free_ram_mb=-10,
        max_vram_used_fraction=7.0,
        moderate_vram_used_fraction=-1.0,
    )
    assert p.max_parallel == 16
    assert p.min_free_ram_mb == 0
    assert p.target_free_ram_mb == 0
    assert p.max_vram_used_fraction == 0.9
    assert p.moderate_vram_used_fraction == 0.7

    env_policy = ResourcePolicy.from_env(
        {
            "OPENJARVIS_RESOURCE_MAX_PARALLEL": "4",
            "OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB": "512",
            "OPENJARVIS_RESOURCE_TARGET_FREE_RAM_MB": "1536",
        }
    )
    assert env_policy.to_dict() == {
        "max_parallel": 4,
        "min_free_ram_mb": 512,
        "target_free_ram_mb": 1536,
        "max_vram_used_fraction": 0.9,
        "moderate_vram_used_fraction": 0.7,
    }
    bad = ResourcePolicy.from_env(
        {
            "OPENJARVIS_RESOURCE_MAX_PARALLEL": "nope",
            "OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB": "",
        }
    )
    assert bad.max_parallel == 2
    assert bad.min_free_ram_mb == 1024


def test_snapshot_aggregates_cpu_memory_vram_and_concurrency():
    probes = _healthy_probes()
    mgr = _manager(**probes)
    snap = mgr.snapshot()
    assert snap["schema_version"] == 1
    assert snap["pressure"] == "low"
    assert snap["cpu"] == {"percent": 12.5, "count": 12, "source": "psutil"}
    assert snap["memory"]["headroom"] == "ok"
    assert snap["memory"]["available_mb"] == 4096.0
    assert snap["vram"]["pressure"] == "low"
    assert snap["vram"]["used_fraction"] == 0.25
    assert snap["concurrency"] == {"active": 0, "waiting": 0, "limit": 2, "peak": 0}
    assert snap["policy"]["max_parallel"] == 2


@pytest.mark.parametrize(
    "available,expected",
    [
        (4096.0, "ok"),
        (2048.0, "ok"),
        (2047.0, "warn"),
        (1024.0, "warn"),
        (1023.0, "low"),
        (None, "unknown"),
    ],
)
def test_memory_headroom_bands(available, expected):
    probes = _healthy_probes()
    probes["memory"] = lambda: {"total_mb": 16000.0, "available_mb": available}
    snap = _manager(**probes).snapshot()
    assert snap["memory"]["headroom"] == expected
    if expected == "low":
        assert snap["pressure"] == "high"
    elif expected == "warn":
        assert snap["pressure"] == "moderate"


@pytest.mark.parametrize(
    "used,expected",
    [(0.95 * 4096.0, "high"), (0.75 * 4096.0, "moderate"), (0.2 * 4096.0, "low")],
)
def test_vram_pressure_bands(used, expected):
    probes = _healthy_probes()
    probes["vram"] = lambda: {
        "total_mb": 4096.0,
        "used_mb": used,
        "source": "nvidia-smi",
    }
    snap = _manager(**probes).snapshot()
    assert snap["vram"]["pressure"] == expected
    if expected == "high":
        assert snap["pressure"] == "high"
    elif expected == "moderate":
        assert snap["pressure"] == "moderate"


def test_probe_failures_become_unknown_not_errors():
    def boom():
        raise RuntimeError("probe failed")

    mgr = _manager(cpu=boom, memory=boom, vram=boom)
    snap = mgr.snapshot()
    assert snap["cpu"]["percent"] is None
    assert snap["memory"]["headroom"] == "unknown"
    assert snap["vram"]["pressure"] == "unknown"
    assert snap["pressure"] == "unknown"
    with mgr.admit():
        pass


def test_admission_enforces_max_parallel_and_releases_slots():
    probes = _healthy_probes()
    mgr = _manager(policy=ResourcePolicy(max_parallel=2), **probes)
    lock = threading.Lock()
    active = 0
    observed_max = 0
    barrier = threading.Barrier(4)

    def worker():
        nonlocal active, observed_max
        barrier.wait(timeout=5)
        with mgr.admit(timeout=5):
            with lock:
                active += 1
                observed_max = max(observed_max, active)
            time.sleep(0.12)
            with lock:
                active -= 1

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert observed_max <= 2
    assert observed_max == 2
    snap = mgr.snapshot()
    assert snap["concurrency"]["active"] == 0
    assert snap["concurrency"]["waiting"] == 0
    assert snap["concurrency"]["peak"] == 2


def test_admission_timeout_raises_resource_busy():
    probes = _healthy_probes()
    mgr = _manager(policy=ResourcePolicy(max_parallel=1), **probes)
    with mgr.admit():
        with pytest.raises(ResourceBusy):
            with mgr.admit(timeout=0.05):
                pass
    assert mgr.snapshot()["concurrency"]["active"] == 0


def test_low_memory_headroom_rejects_without_consuming_slot():
    probes = _healthy_probes()
    probes["memory"] = lambda: {"total_mb": 16000.0, "available_mb": 500.0}
    mgr = _manager(**probes)
    with pytest.raises(ResourceExhausted):
        with mgr.admit():
            pass
    assert mgr.snapshot()["concurrency"] == {
        "active": 0,
        "waiting": 0,
        "limit": 2,
        "peak": 0,
    }


def test_snapshot_cache_and_force_refresh():
    calls = {"n": 0}

    def cpu():
        calls["n"] += 1
        return {"percent": 1.0, "count": 4}

    probes = _healthy_probes()
    probes["cpu"] = cpu
    now = {"t": 100.0}
    mgr = _manager(clock=lambda: now["t"], ttl=5.0, **probes)
    first = mgr.snapshot()
    second = mgr.snapshot()
    assert calls["n"] == 1
    assert second["generated_at"] == first["generated_at"]
    now["t"] = 106.0
    third = mgr.snapshot()
    assert calls["n"] == 2
    assert third["generated_at"] >= first["generated_at"]
    mgr.snapshot(force=True)
    assert calls["n"] == 3


def test_singleton_returns_process_manager_and_resets():
    reset_resource_manager()
    try:
        one = get_resource_manager()
        two = get_resource_manager()
        assert one is two
        fresh = get_resource_manager(ResourcePolicy(max_parallel=5))
        assert fresh is not one
        assert fresh.policy.max_parallel == 5
    finally:
        reset_resource_manager()
