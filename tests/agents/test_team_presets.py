"""Tests for Agent Center team presets and parallel cross-check receipts."""

from __future__ import annotations

import json
import threading
import time

import pytest

from openjarvis.agents.manager import AgentManager
from openjarvis.agents import team_presets as tp
from openjarvis.templates.agent_templates import discover_templates


def test_ten_roles_and_all_builtin_templates_are_mapped():
    roles = tp.list_roles()
    assert len(roles) == 10
    assert [role["id"] for role in roles] == [
        "main",
        "research",
        "coding",
        "browser",
        "computer",
        "memory",
        "planning",
        "security",
        "monitoring",
        "knowledge",
    ]
    assert len({role["id"] for role in roles}) == 10
    assert len({role["name"] for role in roles}) == 10

    discovered = {tpl.name for tpl in discover_templates()}
    mapped = set()
    for role_id in [role["id"] for role in roles]:
        role = tp.get_role(role_id)
        mapped.add(role.primary_template)
        mapped.update(role.supporting_templates)
        template = tp.load_role_template(role_id)
        assert template.name == role.primary_template
        assert tp.resolved_role_tools(role_id), role_id
    assert mapped == discovered


def test_presets_reference_valid_roles_and_full_team_has_all_ten():
    presets = tp.list_presets()
    assert len(presets) >= 5
    role_ids = {role.id for role in tp._ROLES}
    for preset in presets:
        assert preset["role_ids"], preset["id"]
        assert set(preset["role_ids"]) <= role_ids
        assert len(preset["role_ids"]) == len(set(preset["role_ids"]))
        assert preset["verifier_role_id"] in preset["role_ids"]
        assert preset["max_parallel"] >= 1

    full = tp.get_preset("full-ecosystem")
    assert len(full.role_ids) == 10
    assert set(full.role_ids) == role_ids


def test_catalog_is_json_serialisable_and_has_template_tools():
    catalog = tp.get_team_catalog()
    json.dumps(catalog)
    roles = {role["id"]: role for role in catalog["roles"]}
    assert "browser_navigate" in roles["browser"]["tools"]
    assert "desktop_screen" in roles["computer"]["tools"]
    assert "memory_store" in roles["memory"]["tools"]
    assert "file_read" in roles["coding"]["tools"]
    assert catalog["presets"][0]["id"] == "full-ecosystem"


def test_build_team_plan_clamps_parallelism_and_validates_ids():
    plan = tp.build_team_plan(
        "personal-assistant", "Prepare my day", role_ids=["main", "planning"], max_parallel=99
    )
    assert plan["role_count"] == 2
    assert plan["max_parallel"] == 2
    assert plan["roles"][0]["role"]["id"] == "main"
    assert plan["roles"][1]["role"]["id"] == "planning"
    assert "system_prompt" not in plan["roles"][0]

    one = tp.build_team_plan("personal-assistant", "Prepare my day", max_parallel=0)
    assert one["max_parallel"] == 1

    with pytest.raises(KeyError):
        tp.build_team_plan("does-not-exist", "task")
    with pytest.raises(KeyError):
        tp.build_team_plan("personal-assistant", "task", role_ids=["nope"])


def test_build_role_tasks_includes_role_prompt_and_verifier_note():
    tasks = tp.build_role_tasks(
        "research-squad", "Verify the release notes", role_ids=["main", "knowledge"]
    )
    assert [task.role.id for task in tasks] == ["main", "knowledge"]
    assert tasks[1].is_verifier_role is True
    assert "Verify the release notes" in tasks[1].prompt
    assert "cross-check" in tasks[1].prompt.lower()
    assert tasks[1].team_id == tasks[0].team_id


def test_run_team_executes_roles_in_parallel_and_records_overlap():
    roles = ("main", "planning", "browser")
    barrier = threading.Barrier(len(roles), timeout=5)
    seen_threads = []
    lock = threading.Lock()

    def executor(role_task):
        with lock:
            seen_threads.append(threading.current_thread().name)
        barrier.wait()
        time.sleep(0.06)
        return {"output": f"{role_task.role.id} ready for {role_task.task}"}

    receipt = tp.run_team(
        "personal-assistant",
        "Draft the plan",
        executor,
        role_ids=roles,
        max_parallel=3,
        team_id="team-parallel-test",
    )

    assert receipt["status"] == "passed"
    assert receipt["team_id"] == "team-parallel-test"
    assert receipt["preset"]["id"] == "personal-assistant"
    assert receipt["max_parallel"] == 3
    assert receipt["parallel_groups"] == [list(roles)]
    assert receipt["overlap_observed"] is True
    assert receipt["wall_ms"] + 5.0 < receipt["sum_role_ms"]
    assert [r["role_id"] for r in receipt["roles"]] == list(roles)
    assert all(r["status"] == "completed" for r in receipt["roles"])
    assert receipt["verification"]["kind"] == "structural"
    assert receipt["verification"]["independent"] is False
    assert receipt["verification"]["status"] == "passed"
    assert len(seen_threads) == 3
    assert len(set(seen_threads)) == 3
    json.dumps(receipt)


def test_run_team_max_parallel_one_is_serial():
    active = 0
    max_active = 0
    lock = threading.Lock()

    def executor(role_task):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return f"{role_task.role.id} done"

    receipt = tp.run_team(
        "personal-assistant",
        "Serialize",
        executor,
        role_ids=["main", "planning"],
        max_parallel=1,
    )
    assert max_active == 1
    assert receipt["max_parallel"] == 1
    assert receipt["overlap_observed"] is False
    assert receipt["parallel_groups"] == [["main"], ["planning"]]
    assert receipt["status"] == "passed"


def test_run_team_isolates_role_failure_and_marks_partial():
    def executor(role_task):
        if role_task.role.id == "research":
            raise RuntimeError("source backend offline")
        return f"{role_task.role.id} contribution"

    receipt = tp.run_team(
        "research-squad",
        "Compare options",
        executor,
        role_ids=["main", "research", "knowledge"],
        max_parallel=3,
    )
    assert receipt["status"] == "partial"
    assert receipt["summary"]["roles_completed"] == 2
    assert receipt["summary"]["roles_failed"] == 1
    failed = [r for r in receipt["roles"] if r["status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["role_id"] == "research"
    assert "source backend offline" in failed[0]["error"]
    assert receipt["verification"]["status"] == "failed"
    assert any("research" in issue for issue in receipt["verification"]["issues"])


def test_run_team_marks_empty_output_and_all_failed():
    empty_receipt = tp.run_team(
        "personal-assistant",
        "Empty test",
        lambda role_task: {"output": "   "},
        role_ids=["main"],
    )
    assert empty_receipt["status"] == "partial"
    assert empty_receipt["summary"]["roles_empty"] == 1
    assert empty_receipt["roles"][0]["status"] == "empty"
    assert empty_receipt["verification"]["status"] == "failed"

    failed_receipt = tp.run_team(
        "personal-assistant",
        "Fail test",
        lambda role_task: (_ for _ in ()).throw(ValueError("boom")),
        role_ids=["main", "planning"],
        max_parallel=2,
    )
    assert failed_receipt["status"] == "failed"
    assert failed_receipt["summary"]["roles_failed"] == 2
    assert failed_receipt["summary"]["roles_completed"] == 0


def test_run_team_uses_independent_verifier_and_parses_json():
    verifier_calls = []

    def executor(role_task):
        return {"output": f"claim from {role_task.role.id}", "sources": ["doc"]}

    def verifier(vt):
        verifier_calls.append(vt)
        assert "Original task" in vt.prompt
        assert "main" in vt.prompt and "knowledge" in vt.prompt
        assert [o["role_id"] for o in vt.role_outputs] == ["main", "knowledge"]
        return '{"status": "passed", "summary": "coherent", "issues": []}'

    receipt = tp.run_team(
        "personal-assistant",
        "Cross-check me",
        executor,
        verifier=verifier,
        role_ids=["main", "knowledge"],
        max_parallel=2,
    )
    assert len(verifier_calls) == 1
    assert receipt["status"] == "passed"
    assert receipt["verification"]["kind"] == "executor"
    assert receipt["verification"]["independent"] is True
    assert receipt["verification"]["summary"] == "coherent"
    assert receipt["verification"]["issues"] == []


def test_run_team_verifier_rejection_or_error_marks_partial():
    def executor(role_task):
        return f"answer from {role_task.role.id}"

    rejected = tp.run_team(
        "personal-assistant",
        "Find the flaw",
        executor,
        verifier=lambda vt: {"status": "failed", "summary": "contradiction", "issues": ["A != B"]},
        role_ids=["main", "knowledge"],
    )
    assert rejected["status"] == "partial"
    assert rejected["verification"]["status"] == "failed"
    assert rejected["verification"]["issues"] == ["A != B"]

    def broken_verifier(vt):
        raise RuntimeError("verifier unavailable")

    broken = tp.run_team(
        "personal-assistant",
        "Find the flaw",
        executor,
        verifier=broken_verifier,
        role_ids=["main", "knowledge"],
    )
    assert broken["status"] == "partial"
    assert broken["verification"]["status"] == "failed"
    assert "verifier failed" in broken["verification"]["issues"][0]

    prose = tp.run_team(
        "personal-assistant",
        "Prose verdict",
        executor,
        verifier=lambda vt: "looks fine to me",
        role_ids=["main", "knowledge"],
    )
    assert prose["verification"]["status"] == "passed"
    assert prose["verification"]["summary"] == "looks fine to me"

    unlabelled = tp.run_team(
        "personal-assistant",
        "No verdict field",
        executor,
        verifier=lambda vt: {"summary": "not sure"},
        role_ids=["main", "knowledge"],
    )
    assert unlabelled["verification"]["status"] == "partial"
    assert unlabelled["status"] == "partial"


def test_run_team_rejects_non_callable_executor():
    with pytest.raises(TypeError):
        tp.run_team("personal-assistant", "task", "not-callable")  # type: ignore[arg-type]


def test_instantiate_team_preset_creates_managed_agents(tmp_path):
    mgr = AgentManager(db_path=str(tmp_path / "agents.db"))
    try:
        result = tp.instantiate_team_preset(
            mgr,
            "engineering-squad",
            name_prefix="Sprint",
            task="Audit the release",
            role_ids=["main", "coding", "browser"],
            overrides={"model": "test-model", "team": {"sprint": 7}},
        )
        assert result["team_id"].startswith("team-")
        assert result["summary"]["agents_created"] == 3
        assert [a["name"] for a in result["agents"]] == [
            "Sprint - Main Orchestrator",
            "Sprint - Coding Engineer",
            "Sprint - Browser Operator",
        ]
        for agent in result["agents"]:
            cfg = agent["config"]
            assert cfg["team_id"] == result["team_id"]
            assert cfg["team_preset"] == "engineering-squad"
            assert cfg["team"]["id"] == result["team_id"]
            assert cfg["team"]["sprint"] == 7
            assert cfg["model"] == "test-model"
            assert cfg["instruction"] == "Audit the release"
            assert "Audit the release" in cfg["system_prompt"]
        browser_agent = result["agents"][2]
        assert "browser_navigate" in browser_agent["config"]["tools"]
        assert browser_agent["config"]["team"]["role_id"] == "browser"
        assert browser_agent["config"]["team"]["is_verifier"] is False
        assert len(mgr.list_agents()) == 3
    finally:
        mgr.close()


def test_instantiate_team_rolls_back_created_agents_on_failure():
    class FailingManager:
        def __init__(self):
            self.created = []
            self.archived = []

        def create_agent(self, name, agent_type="monitor_operative", config=None):
            if len(self.created) == 2:
                raise RuntimeError("db full")
            agent = {"id": f"a{len(self.created)}", "name": name, "agent_type": agent_type, "config": config}
            self.created.append(agent)
            return agent

        def delete_agent(self, agent_id):
            self.archived.append(agent_id)

    mgr = FailingManager()
    with pytest.raises(RuntimeError):
        tp.instantiate_team_preset(
            mgr, "personal-assistant", role_ids=["main", "planning", "browser"]
        )
    assert [a["id"] for a in mgr.created] == ["a0", "a1"]
    assert mgr.archived == ["a0", "a1"]


def test_unknown_preset_and_role_raise_key_error():
    with pytest.raises(KeyError):
        tp.get_preset("missing")
    with pytest.raises(KeyError):
        tp.get_role("missing")
    with pytest.raises(KeyError):
        tp.instantiate_team_preset(object(), "missing")
    with pytest.raises(KeyError):
        tp.run_team("personal-assistant", "task", lambda rt: "ok", role_ids=["missing"])