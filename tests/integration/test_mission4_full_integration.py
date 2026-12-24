"""Mission 4 full-system integration E2E tests (A-J).

Every test drives the real ``jarvis`` CLI (Click ``CliRunner`` or a fresh
``python -m openjarvis.cli`` subprocess) against isolated stores rooted under
``tmp_path``.  No real user configuration, goal, task, desktop or browser
session is touched.

Coverage map:
* A - request -> context retrieval -> explainable plan
* B - plan -> explicit approval -> execution (never before approval)
* C - execution -> independent verification -> persisted receipt
* D - receipt -> verified-only goal progress
* E - goals/tasks -> Operations Center JSON + human output
* F - component publishers -> StatusReader -> ``jarvis status``/``health``
* G - desktop + browser fixture plan/safety/approval/verification
* H - restart persistence and duplicate-execution refusal (real subprocess)
* I - rejection/cancellation/failure/unverified never update goal progress
* J - cross-mission security defaults and read-only status guarantees
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig, load_config
from openjarvis.core.types import ToolCall
from openjarvis.observability.runtime_status import publish_status_record
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.browser import BrowserClickTool, BrowserNavigateTool
from openjarvis.tools.browser_safety import browser_tools_enabled
from openjarvis.tools.desktop_safety import desktop_tools_enabled
from tests.computer._helpers import activate_state_change
from tests.tools.browser_fixtures import fixture_url, install
from tests.tools.desktop_fixtures import FixtureDesktopBackend

ROOT = Path(__file__).resolve().parents[2]
SIMPLE = fixture_url("simple.html")


@pytest.fixture
def ws(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    env = {
        "OPENJARVIS_HOME": str(home),
        "OPENJARVIS_CONFIG": str(home / "config.toml"),
        "XDG_DATA_HOME": str(tmp_path / "xdg"),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    load_config.cache_clear()
    yield SimpleNamespace(
        tmp_path=tmp_path,
        home=home,
        allowed=allowed,
        goals_file=tmp_path / "goals.json",
        tasks_db=tmp_path / "tasks.db",
        scheduler_db=tmp_path / "scheduler.db",
        env=env,
    )
    load_config.cache_clear()


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------


def _invoke(ws, *args, expect: int | None = 0):
    result = CliRunner().invoke(cli, [str(a) for a in args], env=ws.env)
    if expect is not None:
        assert result.exit_code == expect, (
            f"command={args!r} exit={result.exit_code} expected={expect}\n"
            f"output={result.output}\nexception={result.exception!r}"
        )
    return result


def _json(ws, *args):
    result = _invoke(ws, *args)
    try:
        return json.loads(result.stdout)
    except Exception as exc:  # noqa: BLE001 - clearer failure than raw JSON error
        raise AssertionError(
            f"expected JSON from {args!r}; stdout={result.stdout!r} "
            f"output={result.output!r}"
        ) from exc


def _goal_args(ws):
    return [
        "--goals-file",
        str(ws.goals_file),
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
    ]


def _goals_json(ws, command: str, *args):
    return _json(ws, "goals", "--json", *_goal_args(ws), command, *args)


def _progress_json(ws, command: str, *args):
    return _json(ws, "progress", "--json", *_goal_args(ws), command, *args)


def _ops_json(ws):
    return _json(
        ws,
        "ops",
        "status",
        "--json",
        "--goals-file",
        str(ws.goals_file),
        "--db",
        str(ws.tasks_db),
        "--scheduler-db",
        str(ws.scheduler_db),
    )


def _task_run(ws, task_id: str, *, expect: int = 0, context: bool = True):
    args = ["task", "run", task_id]
    if context:
        args.append("--context")
    args += [
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    ]
    return _invoke(ws, *args, expect=expect)


def _write_plan_payload(ws, prompt: str, plan: dict) -> Path:
    plan_file = ws.tmp_path / f"{prompt}.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    return plan_file


def _plan_file_write(ws, task_id: str, *, project: str = "alpha", content: str = "mission 4 verified artifact"):
    target = ws.allowed / f"{task_id}.txt"
    plan_file = _write_plan_payload(
        ws,
        f"{task_id}-plan",
        {
            "actions": [
                {
                    "action_id": "a1",
                    "tool": "file_write",
                    "arguments": {"path": str(target), "content": content},
                    "description": "write mission 4 artifact",
                }
            ]
        },
    )
    planned = _json(
        ws,
        "task",
        "plan",
        "Write mission 4 verified artifact",
        "--id",
        task_id,
        "--project",
        project,
        "--plan",
        str(plan_file),
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    )
    return planned, target


def _verified_write_flow(ws, task_id: str, *, content: str = "mission 4 verified artifact"):
    """Drive the full plan -> approve -> run -> verify -> goal chain."""
    goal = _goals_json(ws, "create", "Ship mission 4 integration", "--project", "alpha")
    milestone = _goals_json(ws, "milestone-add", goal["id"], "--title", "Verified artifact")
    planned, target = _plan_file_write(ws, task_id, content=content)
    assert planned["state"] == "APPROVAL_REQUIRED"
    assert planned["requires_approval"] is True
    assert planned["pending_approvals"], "high-risk action must be pending approval"
    assert planned["pending_approvals"][0]["action_id"] == "a1"
    assert planned["pending_approvals"][0]["risk"] == "high"

    pre_run = _task_run(ws, task_id, expect=1, context=False)
    assert "APPROVAL_REQUIRED" in pre_run.output or "approval" in pre_run.output.lower()
    assert not target.exists(), "unapproved task must never execute"

    approved = _json(
        ws,
        "task",
        "approve",
        task_id,
        "--action",
        "a1",
        "--reason",
        "mission4 reviewed",
        "--db",
        str(ws.tasks_db),
        "--json",
    )
    assert approved["state"] == "APPROVED"
    assert not target.exists(), "approval itself must not execute the action"

    ran_result = _task_run(ws, task_id, context=True)
    ran = json.loads(ran_result.stdout)
    assert ran["state"] == "COMPLETED"
    assert ran["summary"]["verification_status"] == "verified"
    assert ran["summary"]["verified_actions"] == 1
    assert ran["summary"]["unverified_actions"] == 0
    assert target.read_text(encoding="utf-8") == content

    linked = _goals_json(
        ws, "link-task", goal["id"], task_id, "--milestone", milestone["id"]
    )
    completed = _goals_json(ws, "milestone-complete", milestone["id"], "--task", task_id)
    assert completed["verified"] is True
    assert completed["evidence_classification"] == "verified_progress"
    return SimpleNamespace(
        goal=goal,
        milestone=milestone,
        planned=planned,
        pre_run=pre_run,
        approved=approved,
        ran=ran,
        target=target,
        linked=linked,
        completed=completed,
    )


def _tree_snapshot(directory: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    if not directory.exists():
        return out
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(directory))] = (
                path.stat().st_size,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
    return out


def _subprocess_cli(ws, *args):
    env = dict(os.environ)
    env.update(ws.env)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "src")])
    return subprocess.run(
        [sys.executable, "-m", "openjarvis.cli", *[str(a) for a in args]],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )


@contextmanager
def _desktop_fixture(ws, monkeypatch):
    import openjarvis.cli.computer_cmd as computer_cmd
    from openjarvis.tools import desktop as desktop_module

    config = JarvisConfig()
    config.tools.desktop.enabled = True
    config.history.db_path = str(ws.tmp_path / "history.db")
    config.security.allowed_dirs = [str(ws.tmp_path)]
    config.security.audit_log_path = str(ws.tmp_path / "audit.db")
    config.security.rate_limit_enabled = False
    monkeypatch.setattr(computer_cmd, "load_config", lambda *a, **k: config)
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    desktop_module.set_desktop_backend(backend)
    try:
        yield backend, config
    finally:
        desktop_module.reset_desktop_backend()


def _tool_call(name: str, params: dict) -> ToolCall:
    return ToolCall(id=f"call-{name}", name=name, arguments=json.dumps(params))


def _browser_executor(tools, approve: bool) -> ToolExecutor:
    return ToolExecutor(tools, interactive=True, confirm_callback=lambda _p: approve)


# ---------------------------------------------------------------------------
# A: request -> context retrieval -> explainable plan
# ---------------------------------------------------------------------------


def test_a_request_context_plan_is_explainable_and_never_copies_context_text(ws):
    secret = "zzsecretcontextphrase"
    remembered = _json(
        ws,
        "context",
        "remember",
        f"calculate 6*7 {secret} alpha",
        "-c",
        "knowledge",
        "-p",
        "alpha",
        "--json",
    )
    record_id = remembered["record"]["id"]

    result = _invoke(
        ws,
        "task",
        "plan",
        "calculate 6*7",
        "--id",
        "m4-a",
        "--project",
        "alpha",
        "--context",
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    )
    planned = json.loads(result.stdout)

    assert planned["task_id"] == "m4-a"
    assert planned["project"] == "alpha"
    assert planned["plan_hash"], "plan must be hash-bound for later approval"
    assert planned["actions"], "plan must expose explainable actions"
    action = planned["actions"][0]
    assert action["tool"] == "calculator"
    assert action["risk"] == "low"
    assert action["risk_reason"]
    assert action["description"]
    assert action["requires_approval"] is False
    assert planned["pending_approvals"] == []
    assert planned["receipts"] == [], "planning must not execute actions"

    # Context retrieval attaches only reference metadata, never record text.
    refs = planned["context_refs"]
    assert refs, f"expected authoritative refs; summary={planned['context_summary']}"
    assert record_id in [ref["id"] for ref in refs]
    assert all(ref["provenance"] == "user_provided" for ref in refs)
    assert "authoritative reference" in " ".join(planned["context_summary"])
    assert secret not in result.stdout
    assert secret not in result.output
    assert "calculate 6*7 zzsecret" not in result.stdout

    status = _json(
        ws,
        "task",
        "status",
        "m4-a",
        "--db",
        str(ws.tasks_db),
        "--json",
    )
    assert status["state"] == "APPROVED"
    assert status["receipts"] == []


# ---------------------------------------------------------------------------
# B: plan -> explicit approval -> execution
# ---------------------------------------------------------------------------


def test_b_plan_requires_explicit_approval_then_executes_once(ws):
    flow = _verified_write_flow(ws, "m4-b")

    assert flow.planned["pending_approvals"][0]["tool"] == "file_write"
    assert flow.pre_run.exit_code == 1
    assert flow.approved["state"] == "APPROVED"

    # A second run is refused; the verified artifact is not rewritten.
    second = _task_run(ws, "m4-b", expect=1, context=False)
    assert flow.target.read_text(encoding="utf-8") == "mission 4 verified artifact"
    assert "already" in second.output.lower() or "completed" in second.output.lower()
    status = _json(
        ws, "task", "status", "m4-b", "--db", str(ws.tasks_db), "--json"
    )
    assert status["state"] == "COMPLETED"
    assert status["summary"]["verification_status"] == "verified"


# ---------------------------------------------------------------------------
# C: execution -> independent verification -> persisted receipt
# ---------------------------------------------------------------------------


def test_c_verified_receipt_persists_and_records_context_progress(ws):
    flow = _verified_write_flow(ws, "m4-c")

    receipt = _json(
        ws, "task", "receipt", "m4-c", "--db", str(ws.tasks_db), "--json"
    )
    operation = receipt["execution"]["operation_receipt"]
    assert operation["execution_status"] == "succeeded"
    assert receipt["verification"]["status"] == "verified"
    assert "a1" in json.dumps(receipt)

    human = _invoke(ws, "task", "receipt", "m4-c", "--db", str(ws.tasks_db))
    assert "file_write" in human.output
    assert "verified" in human.output.lower()

    # Verified completion with --context records verified_system provenance.
    context_status = _json(ws, "context", "status", "--json")
    assert context_status["by_provenance"].get("verified_system", 0) >= 1


# ---------------------------------------------------------------------------
# D: receipt -> verified-only goal progress
# ---------------------------------------------------------------------------


def test_d_goal_progress_updates_only_from_verified_evidence(ws):
    flow = _verified_write_flow(ws, "m4-d")
    goal_id = flow.goal["id"]
    milestone_id = flow.milestone["id"]

    evidence = flow.completed["milestone"]["completion_evidence"][0]
    assert evidence["task_id"] == "m4-d"
    assert evidence["verified"] is True
    assert evidence["verified_receipt_ids"]

    progress = _progress_json(ws, "show", goal_id)
    assert progress["evidence_classification"] == "verified_progress"
    accomplishments = progress["verified_accomplishments"]
    assert len(accomplishments) == 1
    assert accomplishments[0]["task_id"] == "m4-d"
    assert accomplishments[0]["verification_status"] == "verified"
    assert accomplishments[0]["verified_receipt_ids"]
    assert progress["milestones_completed"] == 1
    assert progress["milestones_total"] == 1

    # Faked / unverified evidence is refused and never advances progress.
    second = _goals_json(ws, "milestone-add", goal_id, "--title", "Needs proof")
    no_evidence = _invoke(
        ws,
        "goals",
        *_goal_args(ws),
        "milestone-complete",
        second["id"],
        "--json",
        expect=1,
    )
    assert "evidence" in no_evidence.output.lower()
    missing = _invoke(
        ws,
        "goals",
        *_goal_args(ws),
        "milestone-complete",
        second["id"],
        "--task",
        "task-does-not-exist",
        "--json",
        expect=1,
    )
    assert "not a verified" in missing.output.lower() or "error" in missing.output.lower()

    # A real FAILED Mission 11 task is also rejected as evidence.
    missing_file = ws.allowed / "missing-evidence.txt"
    fail_plan = _write_plan_payload(
        ws,
        "fail-evidence-plan",
        {
            "actions": [
                {
                    "action_id": "a1",
                    "tool": "file_read",
                    "arguments": {"path": str(missing_file)},
                    "description": "read missing evidence file",
                }
            ]
        },
    )
    failed_planned = _json(
        ws,
        "task",
        "plan",
        "Read missing evidence",
        "--id",
        "m4-d-fail",
        "--plan",
        str(fail_plan),
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    )
    assert failed_planned["state"] == "APPROVED"
    failed_run = _task_run(ws, "m4-d-fail", expect=1, context=False)
    failed_payload = json.loads(failed_run.stdout)
    assert failed_payload["state"] == "FAILED"
    assert failed_payload["summary"]["verification_status"] != "verified"
    refused = _invoke(
        ws,
        "goals",
        *_goal_args(ws),
        "milestone-complete",
        second["id"],
        "--task",
        "m4-d-fail",
        "--json",
        expect=1,
    )
    assert "not a verified" in refused.output.lower()
    assert "Traceback" not in refused.output

    unchanged = _progress_json(ws, "show", goal_id)
    assert unchanged["milestones_completed"] == 1
    assert unchanged["milestones_total"] == 2
    assert len(unchanged["verified_accomplishments"]) == 1
    assert unchanged["evidence_classification"] == "verified_progress"
    milestones = _goals_json(ws, "milestones", goal_id)
    by_id = {item["id"]: item for item in milestones["milestones"]}
    assert by_id[milestone_id]["status"] == "completed"
    assert by_id[second["id"]]["status"] == "pending"


# ---------------------------------------------------------------------------
# E: goals/tasks -> Operations Center
# ---------------------------------------------------------------------------


def test_e_operations_center_surfaces_goals_tasks_and_human_sections(ws):
    flow = _verified_write_flow(ws, "m4-e")
    goal_id = flow.goal["id"]

    overview = _ops_json(ws)
    counts = overview["counts"]
    assert counts["goals_available"] is True
    assert counts["goals_total"] == 1
    assert counts["goal_verified_outcomes"] == 1
    assert counts["verified_progress"] == 1
    assert counts["tasks_total"] >= 1
    assert overview["read_only"] is True
    assert overview["llm_used"] is False

    goals = overview["goals"]
    assert goals["available"] is True
    goal_items = {item["goal_id"]: item for item in goals["goals"]}
    assert goal_id in goal_items
    assert "m4-e" in (goal_items[goal_id].get("linked_task_ids") or [])
    outcomes = goals["verified_outcomes"]
    assert len(outcomes) == 1
    assert outcomes[0]["goal_id"] == goal_id
    assert outcomes[0]["task_id"] == "m4-e"
    assert outcomes[0]["classification"] == "verified_progress"
    assert "m4-e" in outcomes[0]["statement"]

    human = _invoke(
        ws,
        "ops",
        "status",
        "--goals-file",
        str(ws.goals_file),
        "--db",
        str(ws.tasks_db),
        "--scheduler-db",
        str(ws.scheduler_db),
    )
    output = human.output
    assert "GOALS" in output
    assert "GOAL VERIFIED OUTCOMES (1)" in output
    assert goal_id in output
    assert "m4-e" in output
    assert "verified_progress" in output
    assert "Goals: 1" in output
    assert "Goal verified outcomes: 1" in output


# ---------------------------------------------------------------------------
# F: component publishers -> StatusReader -> jarvis status / health
# ---------------------------------------------------------------------------


def _publish_fresh_records(home: Path) -> None:
    now = time.time()
    supervisor = {
        "schema_version": 1,
        "component": "supervisor",
        "instance_id": str(uuid.uuid4()),
        "session_nonce": "a" * 32,
        "pid": 4242,
        "status": "operational",
        "updated_at": now - 2.0,
        "sequence": 1,
        "details": {
            "state": "armed",
            "armed": True,
            "detector_available": True,
            "detector_reason": "",
            "microphone_owned": True,
            "microphone_owner": "jarvis",
            "tts_active": False,
            "last_error_category": "",
            "consecutive_failures": 0,
            "completed_turns": 3,
        },
        "provenance": {
            "source": "openjarvis.speech.wake_supervisor",
            "pid": 4242,
        },
    }
    model = {
        "schema_version": 1,
        "component": "model_runtime",
        "instance_id": str(uuid.uuid4()),
        "session_nonce": "b" * 32,
        "pid": 5151,
        "status": "operational",
        "updated_at": now - 2.0,
        "sequence": 4,
        "details": {
            "cooldown_seconds": 120.0,
            "models": [
                {
                    "model": "qwen3.5:4b",
                    "engine": "ollama",
                    "available": True,
                    "successes": 12,
                    "failures": 0,
                    "last_latency_ms": 842.1,
                    "avg_latency_ms": 910.4,
                    "last_load_ms": 0.0,
                    "avg_load_ms": 0.0,
                    "last_decode_ms_per_token": 93.5,
                    "avg_decode_ms_per_token": 91.2,
                }
            ],
        },
        "provenance": {
            "source": "openjarvis.intelligence.model_health",
            "pid": 5151,
        },
    }
    assert publish_status_record(supervisor, root=home) is not None
    assert publish_status_record(model, root=home) is not None


def test_f_component_status_flows_to_status_and_health_without_writes(ws):
    # Without any publisher every component is unknown; nothing is fabricated.
    empty = _json(ws, "status", "--json")
    assert empty["kind"] == "jarvis_status"
    assert empty["readonly"] is True
    assert empty["daemon"]["state"] == "not_running"
    assert empty["overall_status"] == "unverified"
    empty_components = {item["component_id"]: item for item in empty["components"]}
    assert set(empty_components) == {"supervisor", "recovery", "model_runtime"}
    assert all(item["status"] == "unknown" for item in empty_components.values())
    assert empty_components["recovery"]["reason"] == "no_publisher"
    assert not (ws.home / "runtime_status").exists()

    _publish_fresh_records(ws.home)
    before = _tree_snapshot(ws.home)

    status_result = _invoke(ws, "status", "--json")
    payload = json.loads(status_result.stdout)
    components = {item["component_id"]: item for item in payload["components"]}
    assert components["supervisor"]["status"] == "operational"
    assert components["supervisor"]["available"] is True
    assert components["model_runtime"]["status"] == "operational"
    assert components["model_runtime"]["available"] is True
    assert components["recovery"]["status"] == "unknown"
    assert components["recovery"]["reason"] == "no_publisher"
    # Recovery has no authorized publisher, so overall can never be healthy.
    assert payload["overall_status"] == "unverified"

    human = _invoke(ws, "status")
    assert "Runtime components" in human.output
    assert "supervisor: operational" in human.output
    assert "model_runtime: operational" in human.output
    assert "recovery: unknown" in human.output
    assert "Overall component status: unverified" in human.output

    health = _json(ws, "health", "--json")
    assert health["supervisor"]["status"] == "operational"
    assert health["recovery"]["status"] == "unknown"
    assert health["overall_status"] != "healthy"

    assert _tree_snapshot(ws.home) == before, "status/health reads must be read-only"


# ---------------------------------------------------------------------------
# G: desktop + browser fixture flows through safety/approval/verification
# ---------------------------------------------------------------------------


def test_g_desktop_plan_approval_verification_and_blocked_plan(ws, monkeypatch):
    with _desktop_fixture(ws, monkeypatch) as (backend, _config):
        planned = _json(
            ws,
            "computer",
            "plan",
            "open notepad, click Save",
            "--plan-id",
            "m4-g-desktop",
            "--json",
        )
        assert planned["plan_id"] == "m4-g-desktop"
        assert planned["status"] == "AWAITING_APPROVAL"

        refused = _invoke(
            ws, "computer", "run", "--plan-id", "m4-g-desktop", "--json", expect=1
        )
        assert "AWAITING_APPROVAL" in refused.output
        assert backend.opened_apps == []
        assert backend.actions == []

        approved = _json(
            ws,
            "computer",
            "approve",
            "m4-g-desktop",
            "--reason",
            "mission4 reviewed",
            "--json",
        )
        assert approved["status"] == "APPROVED"
        assert approved["approval"]["reason"] == "mission4 reviewed"
        assert backend.opened_apps == []
        assert backend.actions == []

        ran = _json(ws, "computer", "run", "--plan-id", "m4-g-desktop", "--json")
        assert ran["status"] == "VERIFIED"
        assert [action["status"] for action in ran["actions"]] == [
            "VERIFIED",
            "VERIFIED",
        ]
        assert backend.opened_apps == ["notepad"]
        receipt_id = ran["receipt_id"]
        receipt = _json(ws, "computer", "receipt", receipt_id, "--json")
        assert receipt["status"] == "VERIFIED"
        assert receipt["receipt_id"] == receipt_id

        # Dangerous actions are blocked before approval/execution.
        blocked = _json(
            ws, "computer", "plan", "open cmd", "--plan-id", "m4-g-blocked", "--json"
        )
        assert blocked["status"] == "BLOCKED"
        assert blocked["blocked_reasons"]
        deny = _invoke(
            ws, "computer", "approve", "m4-g-blocked", "--json", expect=1
        )
        assert "ComputerStateError" in deny.output
        _invoke(
            ws, "computer", "run", "--plan-id", "m4-g-blocked", "--json", expect=1
        )
        assert backend.opened_apps == ["notepad"]

        # Terminal verified plans refuse a second run (no auto-retry).
        again = _invoke(
            ws, "computer", "run", "--plan-id", "m4-g-desktop", "--json", expect=1
        )
        assert backend.opened_apps == ["notepad"]


def test_g_browser_fixture_confirmation_verification_and_gate(ws, monkeypatch):
    page = install(monkeypatch)

    nav = _browser_executor([BrowserNavigateTool()], approve=False).execute(
        _tool_call("browser_navigate", {"url": SIMPLE})
    )
    assert nav.success is True
    assert nav.operation_receipt.execution_status == "succeeded"
    assert nav.operation_receipt.verification_status == "verified"
    assert "confirmation" not in nav.metadata

    denied = _browser_executor([BrowserClickTool()], approve=False).execute(
        _tool_call("browser_click", {"selector": "#next"})
    )
    assert denied.success is False
    assert "denied" in denied.content
    assert page.actions == []
    assert denied.operation_receipt.execution_status == "blocked"
    assert denied.operation_receipt.confirmation_id.startswith("cfm_")

    allowed = _browser_executor([BrowserClickTool()], approve=True).execute(
        _tool_call("browser_click", {"selector": "#next"})
    )
    assert allowed.success is True
    assert [action[0] for action in page.actions] == ["click"]
    receipt = allowed.operation_receipt
    assert receipt.execution_status == "succeeded"
    assert receipt.verification_status == "verified"
    assert receipt.confirmation_id == allowed.metadata["confirmation"]["confirmation_id"]

    # Gates stay disabled unless explicitly enabled in config.
    config = JarvisConfig()
    assert browser_tools_enabled(config) is False
    assert desktop_tools_enabled(config) is False


# ---------------------------------------------------------------------------
# H: restart persistence and no duplicate execution
# ---------------------------------------------------------------------------


def test_h_restart_persistence_across_real_subprocesses(ws):
    flow = _verified_write_flow(ws, "m4-h")
    goal_id = flow.goal["id"]

    status = _subprocess_cli(
        ws, "task", "status", "m4-h", "--db", str(ws.tasks_db), "--json"
    )
    assert status.returncode == 0, status.stderr
    status_payload = json.loads(status.stdout)
    assert status_payload["state"] == "COMPLETED"
    assert status_payload["summary"]["verification_status"] == "verified"

    receipt = _subprocess_cli(
        ws, "task", "receipt", "m4-h", "--db", str(ws.tasks_db), "--json"
    )
    assert receipt.returncode == 0, receipt.stderr
    receipt_payload = json.loads(receipt.stdout)
    assert receipt_payload["execution"]["operation_receipt"]["execution_status"] == "succeeded"
    assert receipt_payload["verification"]["status"] == "verified"

    goal = _subprocess_cli(
        ws,
        "goals",
        "--json",
        "--goals-file",
        str(ws.goals_file),
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "show",
        goal_id,
    )
    assert goal.returncode == 0, goal.stderr
    goal_payload = json.loads(goal.stdout)
    assert goal_payload["progress"]["milestones_completed"] == 1
    assert goal_payload["progress"]["verified_accomplishments"][0]["task_id"] == "m4-h"

    progress = _subprocess_cli(
        ws,
        "progress",
        "--json",
        "--goals-file",
        str(ws.goals_file),
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "show",
        goal_id,
    )
    assert progress.returncode == 0, progress.stderr
    progress_payload = json.loads(progress.stdout)
    assert progress_payload["evidence_classification"] == "verified_progress"
    assert progress_payload["milestones_completed"] == 1

    ops = _subprocess_cli(
        ws,
        "ops",
        "status",
        "--json",
        "--goals-file",
        str(ws.goals_file),
        "--db",
        str(ws.tasks_db),
        "--scheduler-db",
        str(ws.scheduler_db),
    )
    assert ops.returncode == 0, ops.stderr
    ops_payload = json.loads(ops.stdout)
    assert ops_payload["counts"]["goal_verified_outcomes"] == 1
    assert ops_payload["counts"]["verified_progress"] == 1

    # Re-running the terminal task after restart is refused and changes nothing.
    again = _subprocess_cli(
        ws,
        "task",
        "run",
        "m4-h",
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    )
    assert again.returncode != 0
    assert flow.target.read_text(encoding="utf-8") == "mission 4 verified artifact"


# ---------------------------------------------------------------------------
# I: rejection / cancellation / failure / unverified outcomes
# ---------------------------------------------------------------------------


def test_i_non_verified_outcomes_never_update_goal_progress(ws, monkeypatch):
    goal = _goals_json(ws, "create", "Must only advance on proof", "--project", "alpha")
    goal_id = goal["id"]
    milestone = _goals_json(ws, "milestone-add", goal_id, "--title", "Needs verified proof")
    milestone_id = milestone["id"]

    # 1) Rejected approval.
    rejected_target = ws.allowed / "m4-i-reject.txt"
    reject_plan = _write_plan_payload(
        ws,
        "m4-i-reject-plan",
        {
            "actions": [
                {
                    "action_id": "a1",
                    "tool": "file_write",
                    "arguments": {
                        "path": str(rejected_target),
                        "content": "must not exist",
                    },
                    "description": "write rejected artifact",
                }
            ]
        },
    )
    _json(
        ws,
        "task",
        "plan",
        "Write rejected artifact",
        "--id",
        "m4-i-reject",
        "--plan",
        str(reject_plan),
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    )
    rejected = _json(
        ws,
        "task",
        "approve",
        "m4-i-reject",
        "--action",
        "a1",
        "--reject",
        "--reason",
        "operator declined",
        "--db",
        str(ws.tasks_db),
        "--json",
    )
    assert rejected["state"] == "FAILED"
    assert not rejected_target.exists()
    _task_run(ws, "m4-i-reject", expect=1, context=False)
    bad_reject = _invoke(
        ws,
        "goals",
        *_goal_args(ws),
        "milestone-complete",
        milestone_id,
        "--task",
        "m4-i-reject",
        "--json",
        expect=1,
    )
    assert "not a verified" in bad_reject.output.lower()

    # 2) Cancellation before run.
    planned_cancel = _json(
        ws,
        "task",
        "plan",
        "calculate 2+2",
        "--id",
        "m4-i-cancel",
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    )
    assert planned_cancel["state"] == "APPROVED"
    cancelled = _json(
        ws,
        "task",
        "cancel",
        "m4-i-cancel",
        "--reason",
        "operator stop",
        "--db",
        str(ws.tasks_db),
        "--json",
    )
    assert cancelled["state"] == "CANCELLED"
    _task_run(ws, "m4-i-cancel", expect=1, context=False)
    bad_cancel = _invoke(
        ws,
        "goals",
        *_goal_args(ws),
        "milestone-complete",
        milestone_id,
        "--task",
        "m4-i-cancel",
        "--json",
        expect=1,
    )
    assert "not a verified" in bad_cancel.output.lower()

    # 3) Action failure during execution.
    missing_file = ws.allowed / "m4-i-missing.txt"
    fail_plan = _write_plan_payload(
        ws,
        "m4-i-fail-plan",
        {
            "actions": [
                {
                    "action_id": "a1",
                    "tool": "file_read",
                    "arguments": {"path": str(missing_file)},
                    "description": "read missing file",
                }
            ]
        },
    )
    _json(
        ws,
        "task",
        "plan",
        "Read missing file",
        "--id",
        "m4-i-fail",
        "--plan",
        str(fail_plan),
        "--db",
        str(ws.tasks_db),
        "--allow-dir",
        str(ws.allowed),
        "--json",
    )
    failed = _task_run(ws, "m4-i-fail", expect=1, context=False)
    failed_payload = json.loads(failed.stdout)
    assert failed_payload["state"] == "FAILED"
    assert failed_payload["summary"]["verified_actions"] == 0
    assert failed_payload["summary"]["verification_status"] != "verified"
    failed_receipt = _json(
        ws, "task", "receipt", "m4-i-fail", "--db", str(ws.tasks_db), "--json"
    )
    assert failed_receipt["verification"]["status"] != "verified"
    bad_fail = _invoke(
        ws,
        "goals",
        *_goal_args(ws),
        "milestone-complete",
        milestone_id,
        "--task",
        "m4-i-fail",
        "--json",
        expect=1,
    )
    assert "not a verified" in bad_fail.output.lower()

    # 4) Desktop action whose effect cannot be observed -> UNVERIFIED, no retry.
    with _desktop_fixture(ws, monkeypatch) as (backend, _config):
        backend.on_click = None
        _json(
            ws,
            "computer",
            "plan",
            "click Save",
            "--plan-id",
            "m4-i-unverified",
            "--json",
        )
        _json(ws, "computer", "approve", "m4-i-unverified", "--json")
        unverified = _invoke(
            ws, "computer", "run", "--plan-id", "m4-i-unverified", "--json", expect=1
        )
        payload = json.loads(unverified.stdout)
        assert payload["status"] == "UNVERIFIED"
        assert payload["actions"][0]["status"] == "UNVERIFIED"
        action_count = len(backend.actions)
        _invoke(
            ws, "computer", "run", "--plan-id", "m4-i-unverified", "--json", expect=1
        )
        assert len(backend.actions) == action_count, "UNVERIFIED must not auto-retry"
        history = _json(ws, "computer", "history", "--json")
        plan_status = {
            item["plan_id"]: item["status"] for item in history["plans"]
        }
        assert plan_status["m4-i-unverified"] == "UNVERIFIED"

    # The goal still has zero verified progress.
    progress = _progress_json(ws, "show", goal_id)
    assert progress["milestones_completed"] == 0
    assert progress["verified_accomplishments"] == []
    assert progress["evidence_classification"] != "verified_progress"
    milestones = _goals_json(ws, "milestones", goal_id)
    assert milestones["milestones"][0]["status"] == "pending"


# ---------------------------------------------------------------------------
# J: cross-mission security defaults, config isolation, read-only status
# ---------------------------------------------------------------------------


def test_j_gates_fail_closed_config_is_isolated_and_status_is_truthful(ws):
    # Default gates are disabled and read-only inspection creates nothing.
    status = _json(ws, "computer", "status", "--json")
    assert status["readonly"] is True
    assert status["desktop"]["gate"]["allowed"] is False
    assert status["browser"]["gate"]["allowed"] is False
    assert status["configuration"]["present"] is False
    assert not (ws.home / "config.toml").exists()
    assert not (ws.home / "runtime_status").exists()

    # Component status starts unknown/unverified and creates no status tree.
    env_status = _json(ws, "status", "--json")
    assert env_status["overall_status"] == "unverified"
    assert all(item["status"] == "unknown" for item in env_status["components"])
    assert not (ws.home / "runtime_status").exists()

    # Enabling a gate warns explicitly and writes only the isolated config.
    config_file = ws.home / "config.toml"
    enabled = _invoke(ws, "config", "set", "tools.browser.enabled", "true")
    assert "real browser automation" in enabled.output
    assert "Written to:" in enabled.output
    assert config_file.exists()
    load_config.cache_clear()
    reloaded = load_config(create_dir=False)
    assert reloaded.tools.browser.enabled is True
    assert reloaded.tools.desktop.enabled is False
    assert (ws.home / "config.toml").resolve() == config_file.resolve()

    # Confirmation enforcement cannot be bypassed by the gate flag.
    import openjarvis.cli.computer_cmd as computer_cmd

    config_after = JarvisConfig()
    config_after.tools.browser.enabled = True
    assert browser_tools_enabled(config_after) is True
    assert desktop_tools_enabled(config_after) is False
    assert hasattr(computer_cmd, "computer")
