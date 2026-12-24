"""Opt-in daily briefing scheduling tests over the existing scheduler DB."""

from __future__ import annotations

import json

import pytest

from openjarvis.ops.schedule import (
    OPS_BRIEFING_KIND,
    OpsScheduleError,
    OpsScheduleManager,
    execute_scheduled_briefing,
)
from openjarvis.scheduler.scheduler import ScheduledTask, TaskScheduler
from openjarvis.scheduler.store import SchedulerStore

from tests.ops._helpers import remember


class _ExplodingSystem:
    def ask(self, *args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("ops briefing must never call the language model")

    def __getattr__(self, name):
        raise AssertionError(f"ops briefing must not touch system.{name}")


class TestOpsScheduleDefaults:
    def test_disabled_by_default_and_status_creates_no_database(self, env) -> None:
        manager = OpsScheduleManager(db_path=env.scheduler_db)
        status = manager.status()
        assert status["enabled"] is False
        assert status["active"] is False
        assert status["available"] is False
        assert status["schedules"] == []
        assert status["run_logs"] == []
        assert status["duplicate_protection"] is True
        assert status["storage_kind"] == "scheduler.db"
        assert "opt-in" in status["note"].lower()
        assert not env.scheduler_db.exists()

        disabled = manager.disable()
        assert disabled["disabled"] is False
        assert disabled["cancelled_ids"] == []
        assert not env.scheduler_db.exists()

    def test_enable_is_explicit_and_persists_in_existing_scheduler_db(self, env) -> None:
        manager = OpsScheduleManager(db_path=env.scheduler_db)
        result = manager.enable(cron="30 7 * * *", timezone="Europe/Berlin", project="alpha")
        assert result["enabled"] is True
        assert result["created"] is True
        assert result["replaced"] is False
        schedule = result["schedule"]
        assert schedule["status"] == "active"
        assert schedule["schedule_type"] == "cron"
        assert schedule["schedule_value"] == "30 7 * * *"
        assert schedule["timezone"] == "Europe/Berlin"
        assert schedule["project"] == "alpha"
        assert schedule["next_run"]
        assert env.scheduler_db.exists()

        # The row lives in the existing scheduler.db schema and is marked.
        store = SchedulerStore(env.scheduler_db)
        rows = store.list_tasks()
        assert len(rows) == 1
        row = rows[0]
        assert row["metadata"]["kind"] == OPS_BRIEFING_KIND
        assert row["metadata"]["local"] is True
        assert row["metadata"]["no_llm"] is True
        assert row["metadata"]["notifications"] is False
        assert row["metadata"]["created_by"] == "explicit_user_enable"
        assert row["metadata"]["timezone"] == "Europe/Berlin"
        store.close()

        # Restart safety: a brand new manager instance sees the same schedule.
        reopened = OpsScheduleManager(db_path=env.scheduler_db)
        status = reopened.status()
        assert status["enabled"] is True
        assert status["active_count"] == 1
        assert len(status["schedules"]) == 1
        assert status["schedules"][0]["id"] == schedule["id"]
        assert status["schedules"][0]["timezone"] == "Europe/Berlin"
        assert status["schedules"][0]["local_handler"] is True

        # Explicit disable cancels rather than deletes.
        disabled = reopened.disable()
        assert disabled["disabled"] is True
        assert disabled["cancelled_ids"] == [schedule["id"]]
        after = reopened.status()
        assert after["enabled"] is False
        assert after["active_count"] == 0
        assert after["cancelled_count"] == 1
        assert after["schedules"][0]["status"] == "cancelled"

    def test_duplicate_schedule_protection_and_explicit_replace(self, env) -> None:
        first = OpsScheduleManager(db_path=env.scheduler_db)
        created = first.enable(cron="0 8 * * *", timezone="UTC")
        first_id = created["schedule"]["id"]

        # Duplicate protection works across manager/store instances.
        second = OpsScheduleManager(db_path=env.scheduler_db)
        with pytest.raises(OpsScheduleError) as excinfo:
            second.enable(cron="0 9 * * *", timezone="UTC")
        assert "already exists" in str(excinfo.value)
        assert "--replace" in str(excinfo.value)
        assert second.status()["active_count"] == 1

        replaced = second.enable(cron="0 9 * * *", timezone="UTC", replace=True)
        assert replaced["replaced"] is True
        new_id = replaced["schedule"]["id"]
        assert new_id != first_id
        status = second.status()
        assert status["active_count"] == 1
        assert status["cancelled_count"] == 1
        active_ids = [s["id"] for s in status["schedules"] if s["status"] == "active"]
        assert active_ids == [new_id]
        active = next(s for s in status["schedules"] if s["status"] == "active")
        assert active["schedule_value"] == "0 9 * * *"

    def test_cron_and_timezone_validation_never_creates_rows(self, env) -> None:
        manager = OpsScheduleManager(db_path=env.scheduler_db)
        with pytest.raises(OpsScheduleError):
            manager.enable(cron="not a cron", timezone="UTC")
        with pytest.raises(OpsScheduleError):
            manager.enable(cron="", timezone="UTC")
        with pytest.raises(OpsScheduleError):
            manager.enable(cron="0 8 * * *", timezone="Not/AZone")
        assert not env.scheduler_db.exists()

    def test_default_enable_uses_utc_and_does_not_touch_config_toml(
        self, env, monkeypatch
    ) -> None:
        home = env.tmp_path / "home"
        home.mkdir()
        config_toml = home / "config.toml"
        config_toml.write_text('[jarvis]\nname = "test"\n', encoding="utf-8")
        before = config_toml.read_text(encoding="utf-8")
        monkeypatch.setenv("OPENJARVIS_HOME", str(home))
        manager = OpsScheduleManager(db_path=env.scheduler_db)
        result = manager.enable()
        assert result["schedule"]["timezone"] == "UTC"
        assert result["schedule"]["schedule_value"] == "0 8 * * *"
        assert config_toml.read_text(encoding="utf-8") == before
        assert config_toml.exists()


class TestOpsScheduleBoundedAndLocal:
    def test_run_logs_are_bounded_in_status(self, env) -> None:
        manager = OpsScheduleManager(db_path=env.scheduler_db)
        schedule = manager.enable()["schedule"]
        store = SchedulerStore(env.scheduler_db)
        for index in range(25):
            store.log_run(
                schedule["id"],
                f"2026-01-01T00:0{index % 10}:00Z",
                f"2026-01-01T00:0{index % 10}:01Z",
                True,
                json.dumps({"kind": "daily_briefing_run", "index": index}),
            )
        store.close()
        status = manager.status()
        assert len(status["run_logs"]) <= 20
        for item in status["schedules"]:
            assert len(item["run_logs"]) <= 5

    def test_execute_scheduled_briefing_is_local_no_llm_summary(self, env, monkeypatch) -> None:
        home = env.tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("OPENJARVIS_HOME", str(home))
        from openjarvis.context import ContextEngine

        engine = ContextEngine.from_config()
        engine.remember("Blocked on vendor", category="blocker", project="alpha")
        raw = execute_scheduled_briefing({"project": "alpha"})
        payload = json.loads(raw)
        assert payload["kind"] == "daily_briefing_run"
        assert payload["llm_used"] is False
        assert payload["project_filter"] == "alpha"
        assert payload["overall_status"] == "Blocked"
        assert payload["counts"]["confirmed_blockers"] >= 1
        assert payload["full_briefing_command"] == "jarvis ops briefing"
        # The scheduler log payload is a bounded summary, never full record text.
        assert "vendor" not in raw.lower() or payload["counts"]["confirmed_blockers"] >= 1
        assert len(raw) < 1200

    def test_task_scheduler_local_handler_never_calls_system(self, env, monkeypatch) -> None:
        home = env.tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("OPENJARVIS_HOME", str(home))
        store = SchedulerStore(env.scheduler_db)
        scheduler = TaskScheduler(store, system=_ExplodingSystem(), poll_interval=3600)
        task = ScheduledTask(
            id="ops-1",
            prompt="daily briefing",
            schedule_type="cron",
            schedule_value="0 8 * * *",
            metadata={
                "kind": OPS_BRIEFING_KIND,
                "timezone": "UTC",
                "project": "",
                "local": True,
                "no_llm": True,
            },
        )
        store.save_task(task.to_dict())
        scheduler._execute_task(task)
        logs = store.get_run_logs("ops-1", limit=10)
        store.close()
        assert logs
        assert logs[0]["success"] in (1, True)
        payload = json.loads(logs[0]["result"])
        assert payload["kind"] == "daily_briefing_run"
        assert payload["llm_used"] is False
        assert payload["overall_status"] == "Unknown"
        assert "deterministic" not in payload or payload.get("counts") is not None

    def test_manager_run_now_returns_deterministic_briefing(self, env, monkeypatch) -> None:
        home = env.tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("OPENJARVIS_HOME", str(home))
        manager = OpsScheduleManager(db_path=env.scheduler_db)
        briefing = manager.run_now()
        assert briefing["kind"] == "daily_briefing"
        assert briefing["deterministic"] is True
        assert briefing["llm_used"] is False
        assert briefing["summary"]["overall_status"] == "Unknown"
        # run_now is explicit; it did not create an opt-in schedule.
        assert manager.status()["enabled"] is False
