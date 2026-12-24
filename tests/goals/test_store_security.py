"""Durable store guarantees: atomic writes, backup/recovery, migration, integrity."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from openjarvis.goals import (
    SCHEMA_VERSION,
    GoalService,
    GoalStore,
    GoalStoreError,
    GoalValidationError,
    default_goals_path,
)


class TestStoreDefaultsAndIsolation:
    def test_missing_store_reads_empty_document_without_creating_file(self, tmp_path: Path) -> None:
        store = GoalStore(tmp_path / "goals.json")
        assert store.exists() is False
        document = store.read()
        assert document["schema_version"] == SCHEMA_VERSION
        assert document["goals"] == {}
        assert document["audit"] == []
        assert store.exists() is False

    def test_isolated_temp_paths_are_used(self, tmp_path: Path) -> None:
        store = GoalStore(tmp_path / "nested" / "goals.json")
        with store.transaction() as document:
            document["goals"]["goal_x"] = {"id": "goal_x", "title": "x"}
        assert store.path == tmp_path / "nested" / "goals.json"
        assert store.path.exists()
        assert store.read()["goals"]["goal_x"]["title"] == "x"

    def test_default_path_follows_openjarvis_home(self, monkeypatch, tmp_path: Path) -> None:
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("OPENJARVIS_HOME", str(home))
        path = default_goals_path()
        assert path == home / "goals.json"


class TestAtomicWritethrough:
    def test_transaction_flushes_on_exit_and_leaves_no_temp_files(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        store = GoalStore(path)
        with store.transaction() as document:
            document["goals"]["goal_1"] = {"id": "goal_1", "title": "First"}
        assert json.loads(path.read_text(encoding="utf-8"))["goals"]["goal_1"]["title"] == "First"
        leftovers = [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
        assert leftovers == []

    def test_exception_inside_transaction_does_not_flush(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        store = GoalStore(path)
        with store.transaction() as document:
            document["goals"]["goal_1"] = {"id": "goal_1"}
        with pytest.raises(RuntimeError):
            with store.transaction() as document:
                document["goals"]["goal_2"] = {"id": "goal_2"}
                raise RuntimeError("abort")
        assert set(store.read()["goals"]) == {"goal_1"}

    def test_previous_document_becomes_backup(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        store = GoalStore(path)
        with store.transaction() as document:
            document["goals"]["goal_1"] = {"id": "goal_1", "title": "one"}
        assert not store.backup_path.exists()
        with store.transaction() as document:
            document["goals"]["goal_2"] = {"id": "goal_2", "title": "two"}
        assert store.backup_path.exists()
        backup = json.loads(store.backup_path.read_text(encoding="utf-8"))
        assert set(backup["goals"]) == {"goal_1"}
        current = store.read()
        assert set(current["goals"]) == {"goal_1", "goal_2"}

    def test_explicit_backup_writes_copy(self, tmp_path: Path) -> None:
        store = GoalStore(tmp_path / "goals.json")
        with store.transaction() as document:
            document["goals"]["goal_1"] = {"id": "goal_1"}
        destination = tmp_path / "snapshots" / "goals-backup.json"
        written = store.backup(destination)
        assert Path(written) == destination
        assert json.loads(destination.read_text(encoding="utf-8"))["goals"]["goal_1"]["id"] == "goal_1"
        auto = Path(store.backup())
        assert auto.exists()
        assert auto.name.startswith("goals.json.backup-")


class TestCorruptionRecovery:
    def test_corrupt_primary_recovers_from_backup_and_preserves_corrupt_file(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "goals.json"
        store = GoalStore(path)
        with store.transaction() as document:
            document["goals"]["goal_1"] = {"id": "goal_1", "title": "good"}
        with store.transaction() as document:
            document["goals"]["goal_2"] = {"id": "goal_2", "title": "newer"}
        assert store.backup_path.exists()
        path.write_text("{broken json", encoding="utf-8")
        recovered = store.read()
        assert set(recovered["goals"]) == {"goal_1"}
        # Reading never overwrites the corrupt primary document.
        assert path.read_text(encoding="utf-8") == "{broken json"

    def test_corrupt_primary_without_backup_raises_and_stays_untouched(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "goals.json"
        path.write_text("not json at all", encoding="utf-8")
        store = GoalStore(path)
        with pytest.raises(GoalStoreError, match="not valid JSON"):
            store.read()
        assert path.read_text(encoding="utf-8") == "not json at all"

    def test_non_object_json_is_treated_as_corrupt(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        path.write_text("[1, 2, 3]", encoding="utf-8")
        with pytest.raises(GoalStoreError):
            GoalStore(path).read()


class TestMigration:
    def test_older_document_is_migrated_additively_on_read(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        path.write_text(
            json.dumps({"schema_version": 0, "goals": {"goal_1": {"id": "goal_1"}}, "future": {"keep": True}}),
            encoding="utf-8",
        )
        store = GoalStore(path)
        document = store.read()
        assert document["schema_version"] == SCHEMA_VERSION
        assert document["migrated_from"] == 0
        assert document["future"] == {"keep": True}
        assert set(document["goals"]) == {"goal_1"}
        assert document["milestones"] == {}
        assert document["audit"] == []

    def test_missing_sections_and_audit_are_filled(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        path.write_text(json.dumps({"goals": {}, "milestones": []}), encoding="utf-8")
        document = GoalStore(path).read()
        assert isinstance(document["milestones"], dict)
        assert isinstance(document["audit"], list)
        assert document["schema_version"] == SCHEMA_VERSION

    def test_explicit_migrate_persists_current_version(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        path.write_text(
            json.dumps({"schema_version": 0, "goals": {"goal_1": {"id": "goal_1"}}}),
            encoding="utf-8",
        )
        store = GoalStore(path)
        result = store.migrate()
        assert result["schema_version"] == SCHEMA_VERSION
        assert result["sections"]["goals"] == 1
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        assert on_disk["schema_version"] == SCHEMA_VERSION
        assert "goal_1" in on_disk["goals"]

    def test_unknown_future_schema_is_preserved_not_downgraded(self, tmp_path: Path) -> None:
        path = tmp_path / "goals.json"
        path.write_text(
            json.dumps({"schema_version": 99, "goals": {}, "future_section": {"x": 1}}),
            encoding="utf-8",
        )
        document = GoalStore(path).read()
        assert document["schema_version"] == 99
        assert document["future_section"] == {"x": 1}


class TestConcurrencyAndIntegrity:
    def test_concurrent_transactions_do_not_lose_updates(self, tmp_path: Path) -> None:
        store = GoalStore(tmp_path / "goals.json")
        errors: list[BaseException] = []

        def worker(index: int) -> None:
            try:
                with store.transaction() as document:
                    document["goals"][f"goal_{index}"] = {"id": f"goal_{index}"}
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert set(store.read()["goals"]) == {f"goal_{i}" for i in range(8)}

    def test_persisted_records_keep_referential_integrity(self, env) -> None:
        goal = env.make_goal(title="Integrity goal", project_slugs=["demo"])
        milestone = env.service.add_milestone(goal["id"], title="Integrity milestone")
        proposal = env.service.propose_decomposition(goal["id"])
        accepted = env.service.accept_proposal(proposal["id"])
        plan = env.service.propose_daily_plan(available_minutes=60)
        session = env.service.start_focus(goal_id=goal["id"], milestone_id=milestone["id"])
        env.service.finish_focus(session["id"], outcome="noted")
        event = env.service.record_progress(goal["id"], note="A note")["progress_event"]
        document = env.store.read()
        goal_ids = set(document["goals"])
        milestone_ids = set(document["milestones"])
        assert set(accepted["milestone_ids"]) <= milestone_ids
        for item in document["milestones"].values():
            assert item["goal_id"] in goal_ids
        for item in document["proposals"].values():
            assert item["goal_id"] in goal_ids
        for item in document["daily_plans"].values():
            for plan_item in item["items"]:
                if plan_item.get("goal_id"):
                    assert plan_item["goal_id"] in goal_ids
                if plan_item.get("milestone_id"):
                    assert plan_item["milestone_id"] in milestone_ids
        assert document["progress_events"][event["id"]]["goal_id"] in goal_ids
        for item in document["focus_sessions"].values():
            if item.get("goal_id"):
                assert item["goal_id"] in goal_ids
        assert document["goals"][goal["id"]]["task_ids"] == []
        assert plan["id"] in document["daily_plans"]

    def test_ids_are_stable_and_unique_across_mutations(self, env) -> None:
        ids = set()
        for index in range(5):
            goal = env.make_goal(title=f"Goal {index}")
            assert goal["id"] not in ids
            ids.add(goal["id"])
            env.service.update_goal(goal["id"], priority=2)
            assert env.service.get_goal(goal["id"])["goal_id"] == goal["id"]

    def test_task_links_and_proposals_never_duplicate_task_records(self, env) -> None:
        goal = env.make_goal(title="No duplicate tasks", project_slugs=["demo"])
        task = env.pending_task(task_id="task_unique_1", project="demo")
        env.service.link_task(goal["id"], task["task_id"])
        tasks_after_link = env.task_service.list_tasks()
        assert [item["task_id"] for item in tasks_after_link].count("task_unique_1") == 1
        outline = {
            "milestones": [
                {
                    "title": "Milestone",
                    "tasks": [
                        {
                            "key": "t1",
                            "title": "Calculate",
                            "description": "Calculate 2 plus 2 with calculator",
                            "plan": {
                                "actions": [
                                    {
                                        "action_id": "a1",
                                        "tool": "calculator",
                                        "arguments": {"expression": "2 + 2"},
                                    }
                                ]
                            },
                        }
                    ],
                }
            ]
        }
        proposal = env.service.propose_decomposition(goal["id"], outline)
        accepted = env.service.accept_proposal(proposal["id"])
        all_ids = [item["task_id"] for item in env.task_service.list_tasks()]
        assert len(all_ids) == len(set(all_ids))
        assert accepted["task_ids"][0] in all_ids
        assert accepted["task_ids"][0] != "task_unique_1"

    def test_invalid_task_link_does_not_mutate_goal(self, env) -> None:
        goal = env.make_goal(title="Untouched goal")
        before = json.dumps(env.store.read(), sort_keys=True)
        with pytest.raises(GoalValidationError):
            env.service.link_task(goal["id"], "task_missing")
        assert json.dumps(env.store.read(), sort_keys=True) == before
