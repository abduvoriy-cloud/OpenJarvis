"""Model health: real observations, tri-state availability, bounded filtering."""

from __future__ import annotations

import pytest

from openjarvis.intelligence.model_health import (
    ModelHealthRegistry,
    reset_default_registry,
)
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.orchestration.router import ModelRouter, TaskRequirements


class _Clock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def _model(model_id: str, *, params: float = 2.0) -> ModelCapabilities:
    return ModelCapabilities(
        model_id=model_id,
        engine_key="ollama",
        local=True,
        context_length=8192,
        parameter_count_b=params,
        supports_tools=True,
        source="probe",
    )


def test_no_observations_means_no_claim_and_no_filtering():
    registry = ModelHealthRegistry()
    models = [_model("a"), _model("b")]
    assert registry.status("a") is None
    result = registry.filter(models)
    assert [m.model_id for m in result.candidates] == ["a", "b"]
    assert result.dropped == []


def test_a_successful_call_is_available_and_records_measured_latency():
    registry = ModelHealthRegistry()
    registry.observe("a", engine_key="ollama", latency_ms=250.0, ok=True)
    assert registry.status("a", "ollama") is True
    health = registry.health("a", "ollama")
    assert health is not None
    assert health.successes == 1
    assert health.avg_latency_ms == pytest.approx(250.0)
    assert registry.latencies()[("a", "ollama")] == pytest.approx(250.0)


def test_latency_is_a_moving_average_not_the_last_sample():
    registry = ModelHealthRegistry()
    registry.observe("a", latency_ms=100.0)
    registry.observe("a", latency_ms=200.0)
    health = registry.health("a")
    # alpha 0.3 -> 0.3*200 + 0.7*100
    assert health.avg_latency_ms == pytest.approx(130.0)
    assert health.last_latency_ms == pytest.approx(200.0)


def test_a_recent_failure_marks_unavailable_but_only_for_the_cooldown():
    clock = _Clock()
    registry = ModelHealthRegistry(cooldown_seconds=60.0, clock=clock)
    registry.observe("a", latency_ms=10.0, ok=False, error="connection refused")
    assert registry.status("a") is False

    clock.now += 30.0
    assert registry.status("a") is False

    clock.now += 31.0  # past the cooldown
    assert registry.status("a") is None  # retryable, not "healthy"


def test_a_success_after_a_failure_restores_availability():
    clock = _Clock()
    registry = ModelHealthRegistry(cooldown_seconds=60.0, clock=clock)
    registry.observe("a", ok=False, error="timeout")
    registry.observe("a", latency_ms=40.0, ok=True)
    assert registry.status("a") is True


def test_filter_drops_a_failed_model_when_another_candidate_exists():
    clock = _Clock()
    registry = ModelHealthRegistry(cooldown_seconds=60.0, clock=clock)
    registry.observe("a", ok=False, error="timeout")
    registry.observe("b", latency_ms=80.0, ok=True)
    result = registry.filter([_model("a"), _model("b")])
    assert [m.model_id for m in result.candidates] == ["b"]
    assert result.dropped and result.dropped[0]["model"] == "a"
    assert result.forced_through is False


def test_filter_never_reports_no_model_because_of_one_transient_failure():
    clock = _Clock()
    registry = ModelHealthRegistry(cooldown_seconds=60.0, clock=clock)
    registry.observe("a", ok=False, error="timeout")
    result = registry.filter([_model("a")])
    assert [m.model_id for m in result.candidates] == ["a"]
    assert result.forced_through is True
    assert result.to_dict()["forced_through_when_all_unavailable"] is True


def test_unknown_models_are_kept_even_next_to_a_failed_one():
    clock = _Clock()
    registry = ModelHealthRegistry(cooldown_seconds=60.0, clock=clock)
    registry.observe("a", ok=False, error="timeout")
    result = registry.filter([_model("a"), _model("never_called")])
    assert [m.model_id for m in result.candidates] == ["never_called"]


def test_observe_outcomes_skips_steps_that_never_reached_a_model():
    registry = ModelHealthRegistry()

    class _Outcome:
        def __init__(self, model_id: str, ok: bool, duration_ms: float) -> None:
            self.model_id = model_id
            self.error = "" if ok else "agent raised"
            self.duration_ms = duration_ms

        def ok(self) -> bool:  # pragma: no cover - interface parity
            return not self.error

    recorded = registry.observe_outcomes(
        [_Outcome("", True, 5.0), _Outcome("a", True, 42.0), _Outcome("b", False, 9.0)],
        engine_key="ollama",
        success=lambda outcome: not outcome.error,
    )
    assert recorded == 2
    assert registry.status("a", "ollama") is True
    assert registry.status("b", "ollama") is False


def test_snapshot_is_json_shaped_and_labeled():
    registry = ModelHealthRegistry()
    registry.observe("a", engine_key="ollama", latency_ms=12.5, ok=True)
    snapshot = registry.snapshot()
    assert snapshot["cooldown_seconds"] > 0
    entry = snapshot["models"][0]
    assert entry["model"] == "a"
    assert entry["available"] is True
    assert entry["avg_latency_ms"] == pytest.approx(12.5)


def test_empty_model_ids_are_ignored_rather_than_tracked_as_an_unknown_model():
    registry = ModelHealthRegistry()
    assert registry.observe("") is None
    assert registry.snapshot()["models"] == []


def test_the_router_prefers_measured_speed_over_the_size_proxy():
    router = ModelRouter()
    big = _model("big", params=30.0)
    small = _model("small", params=1.0)
    requirements = TaskRequirements(prefer="speed")

    # Without measurements the proxy picks the small model.
    assert router.route(requirements, [big, small]).model_id == "small"

    # With measurements, a 1B model taking 4s loses to a 30B model taking 50ms.
    decision = router.route(
        requirements,
        [big, small],
        latency_ms={("big", "ollama"): 50.0, ("small", "ollama"): 4000.0},
    )
    assert decision.model_id == "big"
    assert any("source:" in reason for reason in decision.reasons)


def test_the_default_registry_can_be_reset():
    from openjarvis.intelligence.model_health import get_default_registry

    get_default_registry().observe("temp", ok=True)
    assert get_default_registry().status("temp") is True
    reset_default_registry()
    assert get_default_registry().status("temp") is None


def _foreign_snapshot(home, pid: int, models: list[dict]) -> None:
    import json
    import time

    directory = home / "model_health"
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "pid": pid,
        "written_at": time.time(),
        "models": models,
    }
    (directory / f"{pid}.json").write_text(json.dumps(payload), encoding="utf-8")


def test_observations_persist_across_processes(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys

    from openjarvis.intelligence.model_health import get_default_registry

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    env = dict(os.environ)
    env["OPENJARVIS_HOME"] = str(home)
    script = (
        "from openjarvis.intelligence.model_health import ModelHealthRegistry\n"
        "r = ModelHealthRegistry(persist=True)\n"
        "r.observe('qwen3.5:4b', engine_key='ollama', latency_ms=123.0, ok=True)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script], env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr
    snapshot = get_default_registry().snapshot()
    entry = next(m for m in snapshot["models"] if m["model"] == "qwen3.5:4b")
    assert entry["available"] is True
    assert entry["successes"] == 1
    assert entry["engine"] == "ollama"
    assert entry["avg_latency_ms"] == pytest.approx(123.0)


def test_default_registry_writes_own_snapshot_and_reset_removes_it(tmp_path, monkeypatch):
    import json
    import os

    from openjarvis.intelligence.model_health import get_default_registry

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    registry = get_default_registry()
    registry.observe("persisted-model", engine_key="ollama", latency_ms=50.0, ok=True)
    path = tmp_path / "model_health" / f"{os.getpid()}.json"
    assert path.is_file()
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["version"] == 1
    assert document["models"][0]["model_id"] == "persisted-model"
    reset_default_registry(remove_snapshots=True)
    assert not path.exists()
    assert get_default_registry().status("persisted-model") is None


def test_snapshots_merge_latest_state_and_ignore_malformed_records(
    tmp_path, monkeypatch
):
    import time

    from openjarvis.intelligence.model_health import get_default_registry

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    now = time.time()
    _foreign_snapshot(
        tmp_path,
        424242,
        [
            {
                "model_id": "shared",
                "engine_key": "ollama",
                "successes": 2,
                "failures": 0,
                "last_ok_at": now - 60.0,
                "last_failure_at": 0.0,
                "last_error": "",
                "last_latency_ms": 100.0,
                "avg_latency_ms": 90.0,
                "last_load_ms": 0.0,
                "avg_load_ms": 0.0,
                "last_decode_ms_per_token": 0.0,
                "avg_decode_ms_per_token": 0.0,
            }
        ],
    )
    _foreign_snapshot(
        tmp_path,
        515151,
        [
            {
                "model_id": "shared",
                "engine_key": "ollama",
                "successes": 0,
                "failures": 1,
                "last_ok_at": 0.0,
                "last_failure_at": now - 10.0,
                "last_error": "connection refused",
                "last_latency_ms": 30.0,
                "avg_latency_ms": 30.0,
                "last_load_ms": 0.0,
                "avg_load_ms": 0.0,
                "last_decode_ms_per_token": 0.0,
                "avg_decode_ms_per_token": 0.0,
            }
        ],
    )
    # A malformed file and a forged future timestamp must add no evidence.
    directory = tmp_path / "model_health"
    (directory / "777777.json").write_text("{not json", encoding="utf-8")
    _foreign_snapshot(
        tmp_path,
        888888,
        [
            {
                "model_id": "forged",
                "engine_key": "ollama",
                "successes": 9,
                "failures": 0,
                "last_ok_at": now + 99999.0,
                "last_failure_at": 0.0,
                "last_error": "",
                "last_latency_ms": 1.0,
                "avg_latency_ms": 1.0,
                "last_load_ms": 0.0,
                "avg_load_ms": 0.0,
                "last_decode_ms_per_token": 0.0,
                "avg_decode_ms_per_token": 0.0,
            }
        ],
    )
    registry = get_default_registry()
    snapshot = registry.snapshot()
    by_model = {entry["model"]: entry for entry in snapshot["models"]}
    assert "forged" not in by_model
    shared = by_model["shared"]
    assert shared["successes"] == 2
    assert shared["failures"] == 1
    assert shared["available"] is False
    assert shared["last_error"] == "connection refused"
    assert registry.status("shared", "ollama") is False
    filtered = registry.filter([_model("shared"), _model("fresh")])
    assert [m.model_id for m in filtered.candidates] == ["fresh"]


def test_persisted_observations_reach_performance_summary(tmp_path, monkeypatch):
    import time

    from openjarvis.intelligence.model_health import get_default_registry
    from openjarvis.observability.performance import build_performance_summary

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    now = time.time()
    _foreign_snapshot(
        tmp_path,
        424243,
        [
            {
                "model_id": "qwen3.5:4b",
                "engine_key": "ollama",
                "successes": 2,
                "failures": 0,
                "last_ok_at": now - 5.0,
                "last_failure_at": 0.0,
                "last_error": "",
                "last_latency_ms": 1000.0,
                "avg_latency_ms": 1000.0,
                "last_load_ms": 0.0,
                "avg_load_ms": 0.0,
                "last_decode_ms_per_token": 0.0,
                "avg_decode_ms_per_token": 0.0,
            }
        ],
    )
    summary = build_performance_summary(
        tmp_path / "telemetry.db",
        model_health_registry=get_default_registry(),
    )
    assert summary.model_availability == "available"
    assert summary.models[0]["model_id"] == "qwen3.5:4b"


def test_persisted_failure_errors_are_redacted(tmp_path, monkeypatch):
    import os

    from openjarvis.intelligence.model_health import get_default_registry

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    registry = get_default_registry()
    registry.observe(
        "noisy",
        engine_key="ollama",
        latency_ms=5.0,
        ok=False,
        error="request failed: api_key=sk-live-SUPERSECRETSECRET123456 password=hunter2",
    )
    snapshot = registry.snapshot()
    entry = next(m for m in snapshot["models"] if m["model"] == "noisy")
    assert "SUPERSECRET" not in entry["last_error"]
    assert "hunter2" not in entry["last_error"]
    raw = (
        tmp_path / "model_health" / f"{os.getpid()}.json"
    ).read_text(encoding="utf-8")
    assert "SUPERSECRET" not in raw
    assert "hunter2" not in raw
