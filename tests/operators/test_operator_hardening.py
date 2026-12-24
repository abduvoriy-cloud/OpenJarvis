"""Tests for OJ-P16-M01 operator runtime hardening.

Covers capability-policy enforcement, per-operator tick rate limiting,
heartbeat/health classification, scheduler integration and CLI surfaces.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Dict, List, Optional
from unittest.mock import MagicMock

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.core.events import EventBus
from openjarvis.operators.manager import (
    OperatorCapabilityError,
    OperatorManager,
    OperatorRateLimited,
)
from openjarvis.operators.types import OperatorManifest
from openjarvis.scheduler.scheduler import ScheduledTask, TaskScheduler
from openjarvis.security.capabilities import CapabilityPolicy


class FakeSchedulerStore:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict] = {}
        self._runs: List[Dict] = []

    def save_task(self, task_dict: Dict) -> None:
        self._tasks[task_dict["id"]] = task_dict

    def get_task(self, task_id: str) -> Optional[Dict]:
        return self._tasks.get(task_id)

    def update_task(self, task_dict: Dict) -> None:
        self._tasks[task_dict["id"]] = task_dict

    def list_tasks(self, *, status=None) -> List[Dict]:
        tasks = list(self._tasks.values())
        if status:
            tasks = [t for t in tasks if t.get("status") == status]
        return tasks

    def get_due_tasks(self, now: str) -> List[Dict]:
        return []

    def log_run(self, **kwargs) -> None:
        self._runs.append(kwargs)

    def get_run_logs(self, task_id: str, limit: int = 10) -> List[Dict]:
        return [r for r in self._runs if r.get("task_id") == task_id][:limit]


def _make_system(
    *,
    with_scheduler: bool = True,
    policy: Optional[CapabilityPolicy] = None,
):
    system = MagicMock()
    system.config = JarvisConfig()
    system.config.operators.rate_limit_enabled = True
    system.config.operators.rate_limit_rpm = 60
    system.config.operators.rate_limit_burst = 10
    system.bus = EventBus()
    system.capability_policy = policy
    system.operator_manager = None
    system.telemetry = None
    system.telemetry_store = None
    if with_scheduler:
        store = FakeSchedulerStore()
        scheduler = TaskScheduler(store)
        scheduler.set_system(system)
        system.scheduler = scheduler
        system._test_store = store
        system._test_scheduler = scheduler
    else:
        system.scheduler = None
    return system


# -- Capability policy -------------------------------------------------------


class TestOperatorCapabilities:
    def test_denied_required_capability_blocks_activate(self):
        policy = CapabilityPolicy(default_deny=True)
        system = _make_system(policy=policy)
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="net_op",
                name="Net",
                tools=["web_search"],
                required_capabilities=["network:fetch"],
            )
        )
        with pytest.raises(OperatorCapabilityError, match="network:fetch"):
            mgr.activate("net_op")
        assert system._test_store.get_task("operator:net_op") is None

    def test_granted_required_capability_allows_activate(self):
        policy = CapabilityPolicy(default_deny=True)
        policy.grant("operator:net_op", "network:fetch")
        system = _make_system(policy=policy)
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="net_op",
                name="Net",
                tools=["web_search"],
                required_capabilities=["network:fetch"],
            )
        )
        assert mgr.activate("net_op") == "operator:net_op"

    def test_undeclared_tool_capability_is_rejected(self):
        system = _make_system()
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="mismatch",
                name="Mismatch",
                tools=["web_search", "memory_store"],
                required_capabilities=["memory:read", "memory:write"],
            )
        )
        result = mgr.evaluate_capabilities("mismatch")
        assert result["ok"] is False
        assert "web_search" in result["denied_tools"]
        assert set(result["allowed_tools"]) == {"memory_store"}
        with pytest.raises(OperatorCapabilityError, match="undeclared"):
            mgr.run_once("mismatch")

    def test_policy_denied_tool_blocks_run_once_without_calling_ask(self):
        policy = CapabilityPolicy(default_deny=True)
        policy.grant("operator:op", "memory:read")
        system = _make_system(policy=policy, with_scheduler=False)
        system.ask = MagicMock(return_value="should not run")
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="op",
                name="Op",
                tools=["web_search"],
                required_capabilities=["network:fetch"],
            )
        )
        with pytest.raises(OperatorCapabilityError):
            mgr.run_once("op")
        system.ask.assert_not_called()
        assert mgr.runtime_state("op")["total_ticks"] == 0

    def test_policy_allows_legacy_operator_without_capabilities(self):
        policy = CapabilityPolicy()  # open by default
        system = _make_system(policy=policy, with_scheduler=False)
        system.ask = MagicMock(return_value="ok")
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(id="legacy", name="Legacy", tools=["think"])
        )
        assert mgr.run_once("legacy") == "ok"

    def test_scheduler_tick_refused_when_capability_denied(self):
        policy = CapabilityPolicy(default_deny=True)
        system = _make_system(policy=policy)
        system.ask = MagicMock(return_value="never")
        mgr = OperatorManager(system)
        system.operator_manager = mgr
        mgr.register(
            OperatorManifest(
                id="blocked",
                name="Blocked",
                tools=["web_search"],
                schedule_type="interval",
                schedule_value="300",
            )
        )
        task = ScheduledTask(
            id="operator:blocked",
            prompt="[OPERATOR TICK] Execute.",
            schedule_type="interval",
            schedule_value="300",
            agent="operative",
            tools="web_search",
            metadata={"operator_id": "blocked", "system_prompt": "x"},
        )
        system._test_store.save_task(task.to_dict())
        system._test_scheduler._execute_task(task)

        system.ask.assert_not_called()
        run = system._test_store.get_run_logs("operator:blocked")[0]
        assert run["success"] in (0, False)
        assert "capability denied" in run["error"]
        state = mgr.runtime_state("blocked")
        assert state["total_failures"] == 1
        assert "capability denied" in state["last_error"]

    def test_scheduler_tick_fails_closed_for_unregistered_operator(self):
        system = _make_system()
        system.ask = MagicMock(return_value="never")
        mgr = OperatorManager(system)
        system.operator_manager = mgr
        task = ScheduledTask(
            id="operator:ghost",
            prompt="[OPERATOR TICK] Execute.",
            schedule_type="interval",
            schedule_value="300",
            agent="operative",
            tools="think",
            metadata={"operator_id": "ghost"},
        )
        system._test_store.save_task(task.to_dict())
        system._test_scheduler._execute_task(task)
        system.ask.assert_not_called()
        run = system._test_store.get_run_logs("operator:ghost")[0]
        assert run["success"] in (0, False)
        assert "not registered" in run["error"]


# -- Rate limiting -----------------------------------------------------------


class TestOperatorRateLimiting:
    def test_rate_limit_blocks_after_burst(self):
        system = _make_system(with_scheduler=False)
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="throttled",
                name="Throttled",
                settings={"rate_limit_rpm": 60, "rate_limit_burst": 2},
            )
        )
        mgr.check_rate_limit("throttled")
        mgr.check_rate_limit("throttled")
        with pytest.raises(OperatorRateLimited) as excinfo:
            mgr.check_rate_limit("throttled")
        assert excinfo.value.operator_id == "throttled"
        assert excinfo.value.retry_after > 0

    def test_rate_limit_disabled_allows_many_checks(self):
        system = _make_system(with_scheduler=False)
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="free",
                name="Free",
                settings={"rate_limit_enabled": False, "rate_limit_burst": 1},
            )
        )
        for _ in range(25):
            mgr.check_rate_limit("free")

    def test_run_once_is_throttled_before_ask(self):
        system = _make_system(with_scheduler=False)
        system.ask = MagicMock(return_value="ok")
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="once",
                name="Once",
                settings={"rate_limit_rpm": 60, "rate_limit_burst": 1},
            )
        )
        assert mgr.run_once("once") == "ok"
        with pytest.raises(OperatorRateLimited):
            mgr.run_once("once")
        assert system.ask.call_count == 1

    def test_scheduler_tick_rate_limited_logs_failure(self):
        system = _make_system()
        system.ask = MagicMock(return_value="never")
        mgr = OperatorManager(system)
        system.operator_manager = mgr
        mgr.register(
            OperatorManifest(
                id="sched",
                name="Sched",
                tools=["think"],
                settings={"rate_limit_burst": 1},
            )
        )
        mgr.check_rate_limit("sched")  # consume the only token
        task = ScheduledTask(
            id="operator:sched",
            prompt="[OPERATOR TICK] Execute.",
            schedule_type="interval",
            schedule_value="300",
            agent="operative",
            tools="think",
            metadata={"operator_id": "sched"},
        )
        system._test_store.save_task(task.to_dict())
        system._test_scheduler._execute_task(task)
        system.ask.assert_not_called()
        run = system._test_store.get_run_logs("operator:sched")[0]
        assert run["success"] in (0, False)
        assert "rate limited" in run["error"]
        assert mgr.runtime_state("sched")["total_failures"] == 1


# -- Health / heartbeat ------------------------------------------------------


class TestOperatorHealth:
    def test_record_tick_success_and_failure_counters(self):
        system = _make_system(with_scheduler=False)
        mgr = OperatorManager(system)
        mgr.register(OperatorManifest(id="h", name="H"))

        mgr.record_tick("h", False, error="boom", duration_seconds=0.25)
        state = mgr.runtime_state("h")
        assert state["consecutive_failures"] == 1
        assert state["total_failures"] == 1
        assert state["last_error"] == "boom"
        assert state["last_duration_ms"] == 250.0

        mgr.record_tick("h", True, duration_seconds=0.1)
        state = mgr.runtime_state("h")
        assert state["consecutive_failures"] == 0
        assert state["total_failures"] == 1
        assert state["total_ticks"] == 2
        assert state["last_error"] == ""
        assert state["last_success_at"] is not None

    def test_status_health_pending_before_first_tick(self):
        system = _make_system()
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="p", name="P", schedule_type="interval", schedule_value="300"
            )
        )
        mgr.activate("p")
        entry = mgr.status()[0]
        assert entry["health"] == "pending"
        assert entry["status"] == "active"

    def test_status_health_stalled_on_old_last_run(self):
        system = _make_system()
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="stale",
                name="Stale",
                schedule_type="interval",
                schedule_value="60",
            )
        )
        mgr.activate("stale")
        task = system._test_store.get_task("operator:stale")
        task["last_run"] = (
            datetime.now(timezone.utc) - timedelta(hours=2)
        ).isoformat()
        system._test_store.update_task(task)
        entry = mgr.status()[0]
        assert entry["health"] == "stalled"

    def test_status_health_degraded_after_consecutive_failures(self):
        system = _make_system()
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="deg",
                name="Degraded",
                schedule_type="interval",
                schedule_value="300",
                settings={"unhealthy_after_failures": 2},
            )
        )
        mgr.activate("deg")
        mgr.record_tick("deg", False, error="e1")
        mgr.record_tick("deg", False, error="e2")
        entry = mgr.status()[0]
        assert entry["health"] == "degraded"
        assert entry["consecutive_failures"] == 2
        assert entry["last_error"] == "e2"

    def test_scheduler_records_tick_health_and_status_healthy(self):
        system = _make_system()
        system.ask = MagicMock(return_value="Tick result")
        mgr = OperatorManager(system)
        system.operator_manager = mgr
        mgr.register(
            OperatorManifest(
                id="okop",
                name="Ok",
                tools=["think"],
                schedule_type="interval",
                schedule_value="300",
            )
        )
        mgr.activate("okop")
        task = ScheduledTask.from_dict(system._test_store.get_task("operator:okop"))
        system._test_scheduler._execute_task(task)

        state = mgr.runtime_state("okop")
        assert state["total_ticks"] == 1
        assert state["last_success_at"] is not None
        entry = mgr.status()[0]
        assert entry["health"] == "healthy"
        assert entry["last_error"] == ""

    def test_scheduler_logs_dict_ask_result_as_text(self):
        system = _make_system()
        system.ask = MagicMock(return_value={"content": "dict tick result"})
        mgr = OperatorManager(system)
        system.operator_manager = mgr
        mgr.register(
            OperatorManifest(
                id="dictop",
                name="Dict",
                tools=["think"],
                schedule_type="interval",
                schedule_value="300",
            )
        )
        task_id = mgr.activate("dictop")
        task = ScheduledTask.from_dict(system._test_store.get_task(task_id))
        system._test_scheduler._execute_task(task)
        run = system._test_store.get_run_logs(task_id)[0]
        assert run["success"] in (1, True)
        assert run["result"] == "dict tick result"
        assert mgr.runtime_state("dictop")["consecutive_failures"] == 0

    def test_heartbeat_alarm_resets_after_fresh_success(self):
        system = _make_system()
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="fresh",
                name="Fresh",
                schedule_type="interval",
                schedule_value="300",
            )
        )
        mgr.activate("fresh")
        mgr.record_tick("fresh", False, error="old")
        mgr.record_tick("fresh", False, error="old2")
        mgr.record_tick("fresh", False, error="old3")
        assert mgr.status()[0]["health"] == "degraded"
        mgr.record_tick("fresh", True)
        assert mgr.status()[0]["health"] == "healthy"


# -- Metrics -----------------------------------------------------------------


class TestOperatorMetrics:
    def test_collect_metrics_selects_declared_fields(self):
        summary = SimpleNamespace(
            total_calls=7,
            total_tokens=100,
            total_cost=0.5,
            total_latency=1.2,
            total_energy_joules=0.0,
            avg_throughput_tok_per_sec=0.0,
            avg_gpu_utilization_pct=0.0,
            avg_energy_per_output_token_joules=0.0,
            avg_throughput_per_watt=0.0,
            total_prefill_energy_joules=0.0,
            total_decode_energy_joules=0.0,
            avg_mean_itl_ms=0.0,
            avg_median_itl_ms=0.0,
            avg_p95_itl_ms=0.0,
        )
        system = _make_system(with_scheduler=False)
        system.telemetry = SimpleNamespace(summary=lambda **kw: summary)
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="m",
                name="M",
                metrics=["total_calls", "total_tokens", "unknown_metric"],
            )
        )
        data = mgr.collect_metrics("m")
        assert data == {"total_calls": 7, "total_tokens": 100}

    def test_collect_metrics_opens_aggregator_from_telemetry_db(self, tmp_path):
        from openjarvis.telemetry.store import TelemetryStore

        db_path = tmp_path / "telemetry.db"
        store = TelemetryStore(db_path)
        store.close()

        system = _make_system(with_scheduler=False)
        system.config.telemetry.db_path = str(db_path)
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="m2", name="M2", metrics=["total_calls", "total_tokens"]
            )
        )
        data = mgr.collect_metrics("m2")
        assert set(data) == {"total_calls", "total_tokens"}
        assert data["total_calls"] == 0


# -- CLI ---------------------------------------------------------------------


class TestOperatorCliHardening:
    def _invoke(self, args, monkeypatch=None):
        from click.testing import CliRunner

        from openjarvis.cli.operators_cmd import operators

        runner = CliRunner()
        return runner.invoke(operators, args)

    def test_status_command_prints_health(self):
        from openjarvis.cli import operators_cmd

        system = _make_system()
        mgr = OperatorManager(system)
        mgr.register(
            OperatorManifest(
                id="cli_op", name="CLI", schedule_type="interval", schedule_value="60"
            )
        )
        mgr.activate("cli_op")
        mgr.record_tick("cli_op", False, error="cli failure")
        original = operators_cmd._build_system_with_operators
        operators_cmd._build_system_with_operators = lambda: (system, mgr)
        try:
            result = self._invoke(["status"])
        finally:
            operators_cmd._build_system_with_operators = original
        out = result.output + (
            getattr(result, "stderr", "") if getattr(result, "stderr", None) else ""
        )
        assert result.exit_code == 0
        assert "cli_op" in out
        assert "healthy" in out
        assert "cli failure" in out

    def test_logs_command_reads_scheduler_store(self, tmp_path):
        from openjarvis.core.config import JarvisConfig

        db_path = tmp_path / "scheduler.db"
        from openjarvis.scheduler.store import SchedulerStore

        store = SchedulerStore(db_path)
        store.log_run(
            task_id="operator:logop",
            started_at="2026-12-24T00:00:00+00:00",
            finished_at="2026-12-24T00:00:01+00:00",
            success=True,
            result="log line result",
            error="",
        )
        store.close()

        cfg = JarvisConfig()
        cfg.scheduler.db_path = str(db_path)
        import openjarvis.core.config as config_mod

        original_load = config_mod.load_config
        config_mod.load_config = lambda *a, **kw: cfg
        try:
            result = self._invoke(["logs", "logop"])
        finally:
            config_mod.load_config = original_load
        out = result.output + (
            getattr(result, "stderr", "") if getattr(result, "stderr", None) else ""
        )
        assert result.exit_code == 0
        assert "log line result" in out

    def test_metrics_command_prints_json(self):
        from openjarvis.cli import operators_cmd

        system = _make_system(with_scheduler=False)
        mgr = OperatorManager(system)
        mgr.register(OperatorManifest(id="met", name="Met", metrics=["total_calls"]))
        mgr.collect_metrics = MagicMock(return_value={"total_calls": 3})
        original = operators_cmd._build_system_with_operators
        operators_cmd._build_system_with_operators = lambda: (system, mgr)
        try:
            result = self._invoke(["metrics", "met"])
        finally:
            operators_cmd._build_system_with_operators = original
        assert result.exit_code == 0
        assert '"total_calls": 3' in result.output


class TestOperatorsConfigHardening:
    def test_new_config_defaults(self):
        cfg = JarvisConfig().operators
        assert cfg.rate_limit_enabled is True
        assert cfg.rate_limit_rpm == 30
        assert cfg.rate_limit_burst == 3
        assert cfg.heartbeat_timeout_seconds == 3600
        assert cfg.unhealthy_after_failures == 3
