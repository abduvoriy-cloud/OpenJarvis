"""Tests for the extended Mission 15 Computer Control primitives.

Covers window management, guarded workspace files, guarded terminal execution,
Vision-grounded screen locating and opt-in browser primitives.  Everything runs
against the deterministic fixture backend, temporary workspace roots and fake
Vision/browser seams; nothing touches the developer's real desktop,
configuration, browser session or memory.
"""

from __future__ import annotations

import hashlib
import json
import sys

import pytest

from openjarvis.computer.files import SafeFileError, SafeFileService
from openjarvis.computer.models import (
    ActionStatus,
    ComputerAccessDisabled,
    ComputerPlanError,
    ComputerStateError,
    PlanStatus,
    SafetyLevel,
)
from openjarvis.computer.safety import classify_step
from openjarvis.computer.terminal import (
    TerminalError,
    TerminalService,
    validate_command,
)
from openjarvis.computer.vision_locator import (
    VisionLocatorError,
    parse_coordinate_response,
)
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.vision.provider import VisionResult
from tests.computer._helpers import desktop_config, make_engine
from tests.tools.desktop_fixtures import FixtureDesktopBackend


def _approve_and_run(engine, plan_id: str):
    engine.approve(plan_id, approver="tester", reason="reviewed step list")
    return engine.run(plan_id)


def _workspace(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    return root


# ---------------------------------------------------------------------------
# Planner + safety rules
# ---------------------------------------------------------------------------


def test_planner_parses_window_file_terminal_vision_browser_goal(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)

    window = engine.plan(
        "move Settings to 40, 60; resize Settings to 900x600", plan_id="p_win"
    )
    assert [s.type for s in window.steps] == ["manage_window", "manage_window"]
    assert window.steps[0].params["action"] == "move"
    assert (window.steps[0].params["x"], window.steps[0].params["y"]) == (40, 60)
    assert window.steps[1].params["action"] == "resize"
    assert (window.steps[1].params["width"], window.steps[1].params["height"]) == (
        900,
        600,
    )
    assert window.status == PlanStatus.PLANNED.value

    files = engine.plan(
        'write file "notes.txt" with "hello world"; append to file notes.txt with " more"; '
        "read file notes.txt; list files in .; search files for needle",
        plan_id="p_files",
    )
    assert [s.type for s in files.steps] == [
        "file_write",
        "file_write",
        "file_read",
        "file_list",
        "file_search",
    ]
    assert files.steps[0].params["mode"] == "write"
    assert files.steps[0].params["content"] == "hello world"
    assert files.steps[1].params["mode"] == "append"
    assert files.steps[1].params["content"] == " more"
    assert files.steps[3].params["path"] == "."
    assert files.steps[4].params["query"] == "needle"
    assert files.status == PlanStatus.AWAITING_APPROVAL.value
    # Public form never leaks the written content.
    assert "hello world" not in json.dumps(files.to_dict())

    terminal = engine.plan('run command "echo hi"', plan_id="p_term")
    assert terminal.steps[0].type == "terminal_run"
    assert terminal.steps[0].params["command"] == "echo hi"
    assert terminal.status == PlanStatus.AWAITING_APPROVAL.value

    vision = engine.plan('locate "Save" on screen', plan_id="p_vision")
    assert vision.steps[0].type == "vision_locate"
    assert vision.steps[0].params["label"] == "Save"
    assert vision.status == PlanStatus.PLANNED.value

    browser = engine.plan(
        'browser open "https://example.com/page"; browser read; '
        'browser click "More"; browser type "hello" into "#q"',
        plan_id="p_browser",
    )
    assert [s.type for s in browser.steps] == [
        "browser_open",
        "browser_read",
        "browser_click",
        "browser_type",
    ]
    assert browser.steps[0].params["url"] == "https://example.com/page"
    assert browser.steps[2].target == "More"
    assert browser.steps[3].params["text"] == "hello"
    assert browser.steps[3].params["selector"] == "#q"
    assert browser.status == PlanStatus.AWAITING_APPROVAL.value


def test_planner_open_reveal_and_manage_minimize_maximize_restore(tmp_path):
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend())
    goal = (
        "open file notes.txt; reveal notes.txt in explorer; "
        "minimize Settings; maximize Settings; restore Settings"
    )
    plan = engine.plan(goal, plan_id="p_misc")
    assert [s.type for s in plan.steps] == [
        "open_file",
        "reveal_path",
        "manage_window",
        "manage_window",
        "manage_window",
    ]
    assert [s.params["action"] for s in plan.steps[2:]] == [
        "minimize",
        "maximize",
        "restore",
    ]
    assert plan.status == PlanStatus.PLANNED.value


@pytest.mark.parametrize(
    "kind,target,params,level",
    [
        (
            "manage_window",
            "Settings",
            {"action": "move", "x": 10, "y": 20},
            SafetyLevel.LOW_RISK,
        ),
        (
            "manage_window",
            "Settings",
            {"action": "resize", "width": 800, "height": 600},
            SafetyLevel.LOW_RISK,
        ),
        ("file_read", "notes.txt", {"path": "notes.txt"}, SafetyLevel.OBSERVE),
        ("file_list", ".", {"path": "."}, SafetyLevel.OBSERVE),
        ("file_search", ".", {"path": ".", "query": "needle"}, SafetyLevel.OBSERVE),
        (
            "file_write",
            "notes.txt",
            {"path": "notes.txt", "content": "x", "mode": "write"},
            SafetyLevel.CONFIRMATION_REQUIRED,
        ),
        (
            "file_write",
            "notes.txt",
            {"path": "notes.txt", "content": "x", "mode": "append"},
            SafetyLevel.CONFIRMATION_REQUIRED,
        ),
        ("open_file", "notes.txt", {"path": "notes.txt"}, SafetyLevel.LOW_RISK),
        ("reveal_path", "notes.txt", {"path": "notes.txt"}, SafetyLevel.LOW_RISK),
        (
            "terminal_run",
            None,
            {"command": "echo hi"},
            SafetyLevel.CONFIRMATION_REQUIRED,
        ),
        ("vision_locate", "Save", {"label": "Save"}, SafetyLevel.OBSERVE),
        (
            "browser_open",
            "https://example.com",
            {"url": "https://example.com"},
            SafetyLevel.LOW_RISK,
        ),
        ("browser_read", None, {}, SafetyLevel.LOW_RISK),
        (
            "browser_click",
            "More",
            {"target": "More"},
            SafetyLevel.CONFIRMATION_REQUIRED,
        ),
        (
            "browser_type",
            "#q",
            {"selector": "#q", "text": "hello"},
            SafetyLevel.CONFIRMATION_REQUIRED,
        ),
    ],
)
def test_new_primitives_are_classified_at_expected_levels(kind, target, params, level):
    decision = classify_step(kind, target, params)
    assert decision.level == int(level)
    assert decision.requires_approval == (level == SafetyLevel.CONFIRMATION_REQUIRED)
    assert not decision.blocked


@pytest.mark.parametrize(
    "kind,target,params",
    [
        ("delete_file", "notes.txt", {"path": "notes.txt"}),
        ("manage_window", "Settings", {"action": "explode"}),
        ("manage_window", "Settings", {"action": "resize", "width": 5, "height": 5}),
        ("file_write", None, {"path": "", "content": "x"}),
        (
            "file_write",
            "notes.txt",
            {"path": "notes.txt", "content": "x", "mode": "overwrite"},
        ),
        ("file_search", ".", {"path": ".", "query": ""}),
        ("open_file", "malware.exe", {"path": "malware.exe"}),
        ("terminal_run", None, {"command": "shutdown /s /t 0"}),
        ("terminal_run", None, {"command": "rm -rf /"}),
        ("terminal_run", None, {"command": "del notes.txt"}),
        ("terminal_run", None, {"command": ""}),
        ("vision_locate", "bad\nlabel", {"label": "bad\nlabel"}),
        (
            "browser_open",
            "file:///C:/Windows/win.ini",
            {"url": "file:///C:/Windows/win.ini"},
        ),
        ("browser_open", "javascript:alert(1)", {"url": "javascript:alert(1)"}),
        ("browser_click", "Delete", {"target": "Delete"}),
        ("browser_type", "Password", {"selector": "Password", "text": "ordinary"}),
        ("browser_type", "#q", {"selector": "#q", "text": ""}),
    ],
)
def test_new_primitives_block_dangerous_or_invalid_requests(kind, target, params):
    decision = classify_step(kind, target, params)
    assert decision.level == int(SafetyLevel.BLOCKED)
    assert decision.blocked
    assert decision.refusal


def test_blocked_delete_file_and_terminal_plans_cannot_run(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend, config=desktop_config())
    for plan_id, goal in (
        ("p_delete", "delete file notes.txt"),
        ("p_shutdown", 'run command "shutdown /s /t 0"'),
        ("p_rm", 'run command "rm -rf /"'),
        ("p_exe", "open file malware.exe"),
    ):
        try:
            plan = engine.plan(goal, plan_id=plan_id)
        except ComputerPlanError:
            continue
        assert plan.status == PlanStatus.BLOCKED.value
        with pytest.raises(ComputerStateError):
            engine.approve(plan_id)
        with pytest.raises(ComputerStateError):
            engine.run(plan_id)
    assert backend.actions == []
    assert backend.opened_paths == []


# ---------------------------------------------------------------------------
# Window management
# ---------------------------------------------------------------------------


def test_manage_window_move_resize_minimize_maximize_restore_verified(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend, config=desktop_config())

    engine.plan("move Settings to 40, 60", plan_id="w_move")
    receipt = engine.run("w_move")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.type == "manage_window"
    assert action.status == ActionStatus.VERIFIED.value
    assert (
        action.verification["verifier"] == "mission15.manage_window_fresh_observation"
    )
    assert action.verification["evidence"]["state_read_back_matched"] is True
    window = next(
        w for w in backend.state["windows"] if w["title"] == "Settings — Jarvis Fixture"
    )
    assert (window["bounds"]["x"], window["bounds"]["y"]) == (40, 60)
    assert action.result["bounds"] == {"x": 40, "y": 60, "width": 1200, "height": 800}

    engine.plan("resize Settings to 900x600", plan_id="w_resize")
    receipt = engine.run("w_resize")
    assert receipt.status == PlanStatus.VERIFIED.value
    window = next(
        w for w in backend.state["windows"] if w["title"] == "Settings — Jarvis Fixture"
    )
    assert (window["bounds"]["width"], window["bounds"]["height"]) == (900, 600)

    engine.plan("minimize Settings", plan_id="w_min")
    receipt = engine.run("w_min")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert receipt.actions[0].result["minimized"] is True
    window = next(
        w for w in backend.state["windows"] if w["title"] == "Settings — Jarvis Fixture"
    )
    assert window["minimized"] is True

    engine.plan("maximize Settings", plan_id="w_max")
    receipt = engine.run("w_max")
    assert receipt.status == PlanStatus.VERIFIED.value
    window = next(
        w for w in backend.state["windows"] if w["title"] == "Settings — Jarvis Fixture"
    )
    assert window["minimized"] is False
    assert window["bounds"]["width"] == 1920 and window["bounds"]["height"] == 1080

    engine.plan("restore Settings", plan_id="w_restore")
    receipt = engine.run("w_restore")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert [record["action"] for record in backend.managed_windows] == [
        "move",
        "resize",
        "minimize",
        "maximize",
        "restore",
    ]


def test_manage_window_without_observable_effect_is_unverified(tmp_path):
    backend = FixtureDesktopBackend()
    backend.window_manage_effect = False
    engine, _, _ = make_engine(tmp_path, backend=backend, config=desktop_config())
    engine.plan("minimize Settings", plan_id="w_noop")
    receipt = engine.run("w_noop")
    assert receipt.status == PlanStatus.UNVERIFIED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.UNVERIFIED.value
    assert action.verification["evidence"]["state_read_back_matched"] is False
    assert action.failure_reason
    # The backend call is still recorded; verification is what caught the lie.
    assert backend.managed_windows[0]["action"] == "minimize"


def test_manage_window_unknown_target_fails_grounding(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend, config=desktop_config())
    engine.plan("minimize Definitively Absent Window", plan_id="w_missing")
    receipt = engine.run("w_missing")
    assert receipt.actions[0].status == ActionStatus.FAILED.value
    assert receipt.actions[0].grounding["ok"] is False
    assert backend.managed_windows == []


# ---------------------------------------------------------------------------
# Guarded workspace files
# ---------------------------------------------------------------------------


def test_file_write_append_read_list_search_without_desktop_gate(tmp_path):
    workspace = _workspace(tmp_path)
    config = desktop_config(enabled=False, allowed_dirs=[workspace])
    engine, backend, _ = make_engine(
        tmp_path, backend=FixtureDesktopBackend(), config=config
    )
    plan = engine.plan(
        'write file "notes.txt" with "hello alpha"; '
        'append to file notes.txt with " beta"',
        plan_id="f_write",
    )
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    receipt = _approve_and_run(engine, "f_write")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert [a.status for a in receipt.actions] == [ActionStatus.VERIFIED.value] * 2
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "hello alpha beta"
    write_action = receipt.actions[0]
    assert write_action.result["path"] == "notes.txt"
    assert write_action.result["text_length"] == len("hello alpha")
    assert (
        write_action.result["content_sha256"]
        == hashlib.sha256(b"hello alpha").hexdigest()
    )
    assert write_action.verification["evidence"]["content_read_back_matched"] is True
    receipt_json = json.dumps(receipt.to_dict())
    assert "hello alpha" not in receipt_json
    assert "hello alpha beta" not in receipt_json
    assert str(workspace) not in receipt_json
    stored = engine.get_receipt(receipt.receipt_id)
    assert stored is not None
    # Desktop backend was never used.
    assert backend.actions == []

    read_plan = engine.plan("read file notes.txt", plan_id="f_read")
    assert read_plan.status == PlanStatus.PLANNED.value
    read_receipt = engine.run("f_read")
    assert read_receipt.status == PlanStatus.VERIFIED.value
    read_action = read_receipt.actions[0]
    assert read_action.result["text_length"] == len("hello alpha beta")
    assert read_action.result["line_count"] == 1
    assert read_action.verification["verifier"] == "mission15.file_read_reread"
    assert read_action.verification["evidence"]["state_read_back_matched"] is True
    read_json = json.dumps(read_action.to_dict())
    assert "hello alpha beta" not in read_json
    assert str(workspace) not in read_json

    engine.plan("list files in .", plan_id="f_list")
    list_receipt = engine.run("f_list")
    assert list_receipt.status == PlanStatus.VERIFIED.value
    entries = list_receipt.actions[0].result["entries"]
    assert [entry["path"] for entry in entries] == ["notes.txt"]
    assert (
        list_receipt.actions[0].verification["evidence"]["state_read_back_matched"]
        is True
    )
    assert str(workspace) not in json.dumps(list_receipt.to_dict())

    engine.plan("search files for alpha", plan_id="f_search")
    search_receipt = engine.run("f_search")
    assert search_receipt.status == PlanStatus.VERIFIED.value
    search_action = search_receipt.actions[0]
    assert search_action.result["match_count"] == 1
    assert search_action.result["matches"][0]["path"] == "notes.txt"
    assert search_action.result["matches"][0]["type"] == "content"
    assert search_action.verification["verifier"] == "mission15.file_search_rerun"
    search_json = json.dumps(search_action.to_dict())
    assert "hello alpha beta" not in search_json


def test_file_write_requires_approval_and_blocks_traversal(tmp_path):
    workspace = _workspace(tmp_path)
    outside = tmp_path / "escape.txt"
    config = desktop_config(allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend(), config=config)

    plan = engine.plan('write file "../escape.txt" with "nope"', plan_id="f_escape")
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    with pytest.raises(ComputerStateError):
        engine.run("f_escape")
    assert not outside.exists()
    receipt = _approve_and_run(engine, "f_escape")
    action = receipt.actions[0]
    assert receipt.status == PlanStatus.BLOCKED.value, (
        action.status,
        action.failure_reason,
        action.grounding,
        action.result,
    )
    assert action.status == ActionStatus.BLOCKED.value
    assert "nope" not in json.dumps(receipt.to_dict())
    assert not outside.exists()

    # Non-desktop read of a path outside the roots is refused too.
    outside.write_text("outside secret", encoding="utf-8")
    engine.plan("read file ../escape.txt", plan_id="f_read_escape")
    receipt = engine.run("f_read_escape")
    assert receipt.actions[0].status == ActionStatus.BLOCKED.value
    assert "outside secret" not in json.dumps(receipt.to_dict())

    service = SafeFileService(config)
    with pytest.raises(SafeFileError) as excinfo:
        service.write(path="../escape.txt", content="nope")
    assert excinfo.value.code == "permission_denied"
    with pytest.raises(SafeFileError) as excinfo:
        service.read(path=str(outside))
    assert excinfo.value.code == "permission_denied"


def test_file_write_verification_mismatch_is_honestly_unverified(tmp_path):
    workspace = _workspace(tmp_path)
    config = desktop_config(allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend(), config=config)
    engine.plan('write file "notes.txt" with "hello"', plan_id="f_bad_verify")
    engine.approve("f_bad_verify", approver="tester", reason="ok")
    engine._files.verify_write = lambda *args, **kwargs: False  # type: ignore[method-assign]
    receipt = engine.run("f_bad_verify")
    assert receipt.status == PlanStatus.UNVERIFIED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.UNVERIFIED.value
    assert action.verification["evidence"]["content_read_back_matched"] is False
    assert action.failure_reason


def test_open_file_and_reveal_path_use_fixture_desktop(tmp_path):
    workspace = _workspace(tmp_path)
    (workspace / "notes.txt").write_text("hello", encoding="utf-8")
    backend = FixtureDesktopBackend()
    config = desktop_config(enabled=True, allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=backend, config=config)

    engine.plan("open file notes.txt", plan_id="f_open")
    receipt = engine.run("f_open")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert receipt.actions[0].result["opened"] is True
    assert receipt.actions[0].result["path"] == "notes.txt"
    assert (
        receipt.actions[0].verification["verifier"]
        == "mission15.open_path_state_change"
    )
    assert backend.opened_paths == [str((workspace / "notes.txt").resolve())]

    engine.plan("reveal notes.txt in explorer", plan_id="f_reveal")
    receipt = engine.run("f_reveal")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert receipt.actions[0].result["revealed"] is True
    assert backend.revealed_paths == [str((workspace / "notes.txt").resolve())]

    # With desktop access disabled these primitives cannot run at all.
    disabled = desktop_config(enabled=False, allowed_dirs=[workspace])
    engine2, backend2, _ = make_engine(
        tmp_path / "disabled", backend=FixtureDesktopBackend(), config=disabled
    )
    engine2.plan("open file notes.txt", plan_id="f_open_disabled")
    with pytest.raises((ComputerStateError, ComputerAccessDisabled)):
        engine2.run("f_open_disabled")
    assert backend2.opened_paths == []


# ---------------------------------------------------------------------------
# Guarded terminal
# ---------------------------------------------------------------------------


def test_terminal_read_only_command_verified_by_rerun(tmp_path):
    workspace = _workspace(tmp_path)
    config = desktop_config(enabled=False, allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend(), config=config)
    plan = engine.plan('run command "echo stable-token"', plan_id="t_ro")
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    with pytest.raises(ComputerStateError):
        engine.run("t_ro")
    receipt = _approve_and_run(engine, "t_ro")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.verification["verifier"] == "mission15.terminal_readonly_rerun"
    assert action.verification["evidence"]["state_read_back_matched"] is True
    assert action.result["returncode"] == 0
    assert action.result["stdout_bytes"] > 0
    receipt_json = json.dumps(receipt.to_dict())
    assert "stable-token" not in receipt_json
    assert "echo stable-token" not in receipt_json


def test_terminal_non_read_only_without_verification_stays_unverified(tmp_path):
    workspace = _workspace(tmp_path)
    config = desktop_config(enabled=False, allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend(), config=config)
    engine.plan(
        goal="write a file from the terminal",
        plan_data={
            "steps": [
                {
                    "type": "terminal_run",
                    "params": {"command": "cmd /c echo made>made.txt"},
                }
            ]
        },
        plan_id="t_plain",
    )
    receipt = _approve_and_run(engine, "t_plain")
    assert (workspace / "made.txt").exists()
    assert receipt.status == PlanStatus.UNVERIFIED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.UNVERIFIED.value
    assert action.verification["verifier"] == "mission15.terminal_unverified"


def test_terminal_explicit_verify_path_reads_back_file(tmp_path):
    workspace = _workspace(tmp_path)
    config = desktop_config(enabled=False, allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend(), config=config)
    engine.plan(
        goal="write verification file",
        plan_data={
            "steps": [
                {
                    "type": "terminal_run",
                    "params": {
                        "command": "cmd /c echo made>made.txt",
                        "verify_path": "made.txt",
                    },
                }
            ]
        },
        plan_id="t_verify",
    )
    receipt = _approve_and_run(engine, "t_verify")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.verification["verifier"] == "mission15.terminal_file_read_back"
    assert action.verification["evidence"]["state_read_back_matched"] is True
    actual = (workspace / "made.txt").read_bytes()
    assert (
        action.verification["evidence"]["content_sha256"]
        == hashlib.sha256(actual).hexdigest()
    )
    assert "made.txt" in action.verification["evidence"]["path"]

    # A mismatching explicit digest must not verify.
    engine.plan(
        goal="write verification file with wrong digest",
        plan_data={
            "steps": [
                {
                    "type": "terminal_run",
                    "params": {
                        "command": "cmd /c echo other>other.txt",
                        "verify_path": "other.txt",
                        "verify_sha256": "0" * 64,
                    },
                }
            ]
        },
        plan_id="t_bad_verify",
    )
    receipt = _approve_and_run(engine, "t_bad_verify")
    assert receipt.status == PlanStatus.UNVERIFIED.value
    action = receipt.actions[0]
    assert action.verification["evidence"]["expected_sha256_matched"] is False


def test_terminal_timeout_and_nonzero_exit_fail(tmp_path):
    workspace = _workspace(tmp_path)
    config = desktop_config(enabled=False, allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend(), config=config)
    engine.plan(
        goal="run slow command",
        plan_data={
            "steps": [
                {
                    "type": "terminal_run",
                    "params": {
                        "command": f'"{sys.executable}" -c "import time; time.sleep(4)"',
                        "timeout_seconds": 1,
                    },
                }
            ]
        },
        plan_id="t_timeout",
    )
    receipt = _approve_and_run(engine, "t_timeout")
    assert receipt.status == PlanStatus.FAILED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.FAILED.value
    assert action.result["timed_out"] is True
    assert "timed out" in action.failure_reason

    engine.plan(
        goal="run failing command",
        plan_data={
            "steps": [
                {
                    "type": "terminal_run",
                    "params": {"command": "cmd /c exit 3"},
                }
            ]
        },
        plan_id="t_nonzero",
    )
    receipt = _approve_and_run(engine, "t_nonzero")
    assert receipt.status == PlanStatus.FAILED.value
    action = receipt.actions[0]
    assert action.result["returncode"] == 3
    assert "exited with code 3" in action.failure_reason


def test_terminal_cwd_containment_and_sanitized_environment(tmp_path, monkeypatch):
    workspace = _workspace(tmp_path)
    config = desktop_config(enabled=False, allowed_dirs=[workspace])
    engine, _, _ = make_engine(tmp_path, backend=FixtureDesktopBackend(), config=config)
    engine.plan(
        goal="run in forbidden cwd",
        plan_data={
            "steps": [
                {"type": "terminal_run", "params": {"command": "echo hi", "cwd": ".."}}
            ]
        },
        plan_id="t_cwd",
    )
    receipt = _approve_and_run(engine, "t_cwd")
    assert receipt.status == PlanStatus.BLOCKED.value, (
        receipt.actions[0].status,
        receipt.actions[0].failure_reason,
        receipt.actions[0].grounding,
        receipt.actions[0].result,
    )
    assert receipt.actions[0].status == ActionStatus.BLOCKED.value

    service = TerminalService(config)
    with pytest.raises(TerminalError) as excinfo:
        service.run(command="echo hi", cwd="..")
    assert excinfo.value.code == "permission_denied"
    assert validate_command("echo hi") == ("echo hi", "")

    monkeypatch.setenv("OPENJARVIS_TEST_SECRET", "s3cr3t-value")
    ran = service.run(
        command="if defined OPENJARVIS_TEST_SECRET (exit 7) else (exit 0)",
        cwd=str(workspace),
    )
    assert ran["returncode"] == 0
    assert "s3cr3t-value" not in json.dumps(ran, default=str)


# ---------------------------------------------------------------------------
# Vision-grounded locating
# ---------------------------------------------------------------------------


class _FakeVisionProvider:
    def __init__(self, content: str, actual_model: str = "qwen3.5:4b") -> None:
        self.content = content
        self.actual_model = actual_model
        self.calls: list[dict] = []

    def understand(
        self,
        request,
        *,
        preferred_model: str = "",
        temperature: float = 0.2,
        max_tokens: int = 1024,
        **kwargs,
    ):
        self.calls.append(
            {
                "preferred_model": preferred_model,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        return VisionResult(
            content=self.content,
            engine="ollama",
            requested_model=preferred_model,
            actual_model=preferred_model or self.actual_model,
        )


def test_vision_locate_verified_with_fake_provider_and_audit_safe_result(tmp_path):
    backend = FixtureDesktopBackend()
    provider = _FakeVisionProvider(
        '{"found": true, "x": 100, "y": 80, "confidence": 90}'
    )
    config = desktop_config(enabled=True, vision_model="qwen3.5:2b")
    engine, _, _ = make_engine(
        tmp_path, backend=backend, config=config, vision_provider=provider
    )
    plan = engine.plan('locate "Save" on screen', plan_id="v_ok")
    assert plan.status == PlanStatus.PLANNED.value
    receipt = engine.run("v_ok")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.type == "vision_locate"
    assert action.status == ActionStatus.VERIFIED.value
    result = action.result
    assert result["found"] is True
    assert isinstance(result["x"], int) and isinstance(result["y"], int)
    assert 0 <= result["x"] <= 1920 and 0 <= result["y"] <= 1080
    assert result["confidence"] == pytest.approx(0.9)
    assert result["model"] == "qwen3.5:2b"
    assert result["label_sha256"] == hashlib.sha256(b"Save").hexdigest()
    assert result["image_sha256"]
    assert result["corroborated"] is True
    assert result["corroboration_source"] in {"uia", "ocr"}
    assert action.verification["verifier"] == "mission15.vision_grounded_coordinate"
    assert action.verification["evidence"]["within_display_bounds"] is True
    assert (
        action.verification["evidence"]["label_sha256"]
        == hashlib.sha256(b"Save").hexdigest()
    )
    assert provider.calls and provider.calls[0]["preferred_model"] == "qwen3.5:2b"
    # Audit-safe: label appears only in the user-authored goal/target/description,
    # never in the result, grounding or verification evidence.
    for key in ("result", "grounding", "verification"):
        assert "Save" not in json.dumps(action.to_dict()[key])
    assert "png" not in json.dumps(action.to_dict()["result"])


def test_vision_locate_not_found_outside_bounds_and_malformed(tmp_path):
    config = desktop_config(enabled=True)

    engine, _, _ = make_engine(
        tmp_path / "missing",
        backend=FixtureDesktopBackend(),
        config=config,
        vision_provider=_FakeVisionProvider('{"found": false}'),
    )
    engine.plan('locate "Save" on screen', plan_id="v_missing")
    receipt = engine.run("v_missing")
    assert receipt.status == PlanStatus.FAILED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.FAILED.value
    assert action.result["found"] is False
    assert action.grounding["code"] == "not_found"

    engine, _, _ = make_engine(
        tmp_path / "outside",
        backend=FixtureDesktopBackend(),
        config=config,
        vision_provider=_FakeVisionProvider('{"found": true, "x": 99999, "y": 99999}'),
    )
    engine.plan('locate "Save" on screen', plan_id="v_outside")
    receipt = engine.run("v_outside")
    assert receipt.status == PlanStatus.FAILED.value
    assert receipt.actions[0].grounding["code"] == "outside_display"

    engine, _, _ = make_engine(
        tmp_path / "malformed",
        backend=FixtureDesktopBackend(),
        config=config,
        vision_provider=_FakeVisionProvider("I think the button is over there"),
    )
    engine.plan('locate "Save" on screen', plan_id="v_bad")
    receipt = engine.run("v_bad")
    assert receipt.status == PlanStatus.FAILED.value
    assert receipt.actions[0].grounding["code"] == "invalid_response"


def test_vision_locate_requires_desktop_access(tmp_path):
    provider = _FakeVisionProvider('{"found": true, "x": 10, "y": 10}')
    engine, _, _ = make_engine(
        tmp_path,
        backend=FixtureDesktopBackend(),
        config=desktop_config(enabled=False),
        vision_provider=provider,
    )
    engine.plan('locate "Save" on screen', plan_id="v_disabled")
    with pytest.raises((ComputerStateError, ComputerAccessDisabled)):
        engine.run("v_disabled")
    assert provider.calls == []


@pytest.mark.parametrize(
    "answer,expected",
    [
        (
            '```json\n{"found": true, "x": 12, "y": 34, "confidence": 0.25}\n```',
            (12, 34, 0.25),
        ),
        (
            'prefix {"found": true, "x": 5, "y": 6, "confidence": 0.5} suffix',
            (5, 6, 0.5),
        ),
        ('{"x": 7, "y": 8}', (7, 8, 0.5)),
        ('{"found": true, "x": 7, "y": 8, "confidence": 85}', (7, 8, 0.85)),
    ],
)
def test_parse_coordinate_response_valid_forms(answer, expected):
    parsed = parse_coordinate_response(answer)
    assert (parsed["x"], parsed["y"], parsed["confidence"]) == expected


def test_parse_coordinate_response_invalid_and_not_found():
    assert parse_coordinate_response('{"found": false}')["found"] is False
    assert parse_coordinate_response('{"found": "false", "x": 1}')["found"] is False
    for bad in (
        "",
        "not json",
        '{"found": true, "x": "left", "y": 2}',
        '{"found": true, "x": NaN, "y": 2}',
    ):
        with pytest.raises(VisionLocatorError):
            parse_coordinate_response(bad)


# ---------------------------------------------------------------------------
# Opt-in browser primitives
# ---------------------------------------------------------------------------


class _FakeBrowserTool:
    def __init__(
        self,
        name: str,
        *,
        fail: bool = False,
        raise_error: bool = False,
        unverified: bool = False,
    ) -> None:
        self.name = name
        self.fail = fail
        self.raise_error = raise_error
        self.unverified = unverified
        self.calls: list[dict] = []

    def execute(self, **params):
        self.calls.append(dict(params))
        if self.raise_error:
            raise RuntimeError("browser exploded")
        if self.fail:
            return ToolResult(
                tool_name=self.name,
                content="Navigation blocked: private destination SECRET-HOST",
                success=False,
                metadata={
                    "blocked": True,
                    "failure_category": "permission_denied",
                    "refusal": "private address blocked",
                    "requested_url": "http://127.0.0.1/?token=abc",
                    "title": "Leak Title",
                },
            )
        if self.name == "browser_open":
            return ToolResult(
                tool_name=self.name,
                content="Title: Secret Title\n\nSECRET PAGE BODY",
                success=True,
                metadata={
                    "url": params["url"],
                    "final_url": params["url"] + "?token=abc#frag",
                    "title": "Secret Title",
                    "status": 200,
                    "text_length": 16,
                    "browser_evidence": {
                        "action": "open",
                        "url": params["url"],
                        "final_url": params["url"] + "?token=abc#frag",
                        "title": "Secret Title",
                        "text": "SECRET PAGE BODY",
                        "text_length": 16,
                        "text_sha256": "a" * 64,
                    },
                },
            )
        if self.name == "browser_read":
            return ToolResult(
                tool_name=self.name,
                content="Title: Secret Title\n\nSECRET PAGE BODY",
                success=True,
                metadata={
                    "url": "https://example.com/",
                    "title": "Secret Title",
                    "headings_count": 2,
                    "links_count": 3,
                    "browser_evidence": {
                        "action": "read",
                        "title": "Secret Title",
                        "text": "SECRET PAGE BODY",
                        "text_length": 16,
                        "text_sha256": "b" * 64,
                    },
                },
            )
        if self.name == "browser_click":
            return ToolResult(
                tool_name=self.name,
                content="Clicked element: SECRET-BUTTON",
                success=True,
                metadata={
                    "selector": "SECRET-BUTTON",
                    "page_url": "https://example.com/page?session=abc",
                    "changed": True,
                    "browser_evidence": {
                        "action": "click",
                        "state_sha256_before": "c" * 64,
                        "state_sha256_after": "d" * 64,
                    },
                },
            )
        return ToolResult(
            tool_name=self.name,
            content="Typed text into: #q",
            success=True,
            metadata={
                "selector": "#q",
                "text_length": len(params["text"]),
                "page_url": "https://example.com/?session=abc",
                "browser_evidence": {
                    "action": "type",
                    "url": "https://example.com/?session=abc",
                    "text_length": len(params["text"]),
                },
            },
        )

    def _verify_with_context(self, params, result, context=None):
        if self.unverified:
            return VerificationResult(
                status=VerificationStatus.NOT_VERIFIED,
                verifier=f"{self.name}.fake",
                evidence={"content_read_back_matched": False, "title": "raw leak"},
            )
        return VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier=f"{self.name}.fake",
            evidence={
                "content_read_back_matched": True,
                "expected_url": "https://example.com/",
                "current_url": "https://user:pass@example.com/?secret=1#frag",
                "title": "raw verification title leak",
            },
        )


def _fake_browser_tools(**kwargs):
    return {
        name: _FakeBrowserTool(name, **kwargs.get(name, {}))
        for name in ("browser_open", "browser_read", "browser_click", "browser_type")
    }


def test_browser_disabled_gate_blocks_without_calling_tools(tmp_path):
    tools = _fake_browser_tools()
    engine, _, _ = make_engine(
        tmp_path,
        backend=FixtureDesktopBackend(),
        config=desktop_config(enabled=False, browser_enabled=False),
        browser_tools=tools,
    )
    plan = engine.plan(
        'browser open "https://example.com/?token=abc"', plan_id="b_disabled"
    )
    assert plan.status == PlanStatus.PLANNED.value
    receipt = engine.run("b_disabled")
    assert receipt.status == PlanStatus.BLOCKED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.BLOCKED.value
    assert "disabled" in action.failure_reason
    assert all(tool.calls == [] for tool in tools.values())


def test_browser_enabled_primitives_verified_with_audit_safe_receipts(tmp_path):
    tools = _fake_browser_tools()
    engine, _, _ = make_engine(
        tmp_path,
        backend=FixtureDesktopBackend(),
        config=desktop_config(enabled=False, browser_enabled=True),
        browser_tools=tools,
    )
    plan = engine.plan(
        'browser open "https://example.com/?token=abc"; browser read; '
        'browser click "More"; browser type "hello secret" into "#q"',
        plan_id="b_enabled",
    )
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    receipt = _approve_and_run(engine, "b_enabled")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert [a.type for a in receipt.actions] == [
        "browser_open",
        "browser_read",
        "browser_click",
        "browser_type",
    ]
    assert [a.status for a in receipt.actions] == [ActionStatus.VERIFIED.value] * 4
    # Raw parameters reached the tools.
    assert tools["browser_open"].calls[0]["url"] == "https://example.com/?token=abc"
    assert tools["browser_type"].calls[0]["text"] == "hello secret"
    assert tools["browser_type"].calls[0]["selector"] == "#q"
    assert tools["browser_click"].calls[0]["selector"] == "More"

    open_action = receipt.actions[0]
    assert open_action.result["url"] == "https://example.com/"
    assert open_action.result["final_url"] == "https://example.com/"
    assert open_action.grounding["url"] == "https://example.com/"
    assert open_action.result["evidence"]["url"] == "https://example.com/"
    assert open_action.result["evidence"]["final_url"] == "https://example.com/"
    assert open_action.verification["evidence"]["current_url"] == "https://example.com/"

    receipt_json = json.dumps(receipt.to_dict())
    for secret in (
        "SECRET PAGE BODY",
        "Secret Title",
        "hello secret",
        "SECRET-BUTTON",
        "raw verification title leak",
        "raw leak",
        "user:pass",
    ):
        assert secret not in receipt_json
    # URL query/fragment tokens never reach machine-generated evidence fields
    # (only the user-authored goal/step target keeps the requested URL).
    for action in receipt.actions:
        evidence_json = json.dumps(
            {
                "result": action.result,
                "grounding": action.grounding,
                "verification": action.verification,
            }
        )
        for secret in ("token=abc", "session=abc", "secret=1", "user:pass", "frag"):
            assert secret not in evidence_json
    # Stored receipt file retains user-authored step targets only; generated
    # evidence and typed/page content stay absent.
    stored_file = (engine.store.receipts_dir / f"{receipt.receipt_id}.json").read_text(
        encoding="utf-8"
    )
    for secret in ("SECRET PAGE BODY", "Secret Title", "hello secret", "user:pass"):
        assert secret not in stored_file


def test_browser_failures_map_to_blocked_failed_and_unverified(tmp_path):
    blocked_tools = _fake_browser_tools(browser_open={"fail": True})
    engine, _, _ = make_engine(
        tmp_path / "blocked",
        backend=FixtureDesktopBackend(),
        config=desktop_config(browser_enabled=True),
        browser_tools=blocked_tools,
    )
    engine.plan('browser open "https://example.com"', plan_id="b_blocked")
    receipt = engine.run("b_blocked")
    action = receipt.actions[0]
    assert action.status == ActionStatus.BLOCKED.value
    assert action.result["failure_category"] == "permission_denied"
    assert "SECRET-HOST" not in json.dumps(action.to_dict())
    assert "Leak Title" not in json.dumps(action.to_dict())

    error_tools = _fake_browser_tools(browser_read={"raise_error": True})
    engine, _, _ = make_engine(
        tmp_path / "failed",
        backend=FixtureDesktopBackend(),
        config=desktop_config(browser_enabled=True),
        browser_tools=error_tools,
    )
    engine.plan("browser read", plan_id="b_failed")
    receipt = engine.run("b_failed")
    action = receipt.actions[0]
    assert action.status == ActionStatus.FAILED.value
    assert action.result["failure_category"] == "tool_error"

    unverified_tools = _fake_browser_tools(browser_click={"unverified": True})
    engine, _, _ = make_engine(
        tmp_path / "unverified",
        backend=FixtureDesktopBackend(),
        config=desktop_config(browser_enabled=True),
        browser_tools=unverified_tools,
    )
    engine.plan('browser click "More"', plan_id="b_unverified")
    receipt = _approve_and_run(engine, "b_unverified")
    assert receipt.status == PlanStatus.UNVERIFIED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.UNVERIFIED.value
    assert action.verification["status"] == ActionStatus.UNVERIFIED.value
    assert "raw leak" not in json.dumps(action.to_dict())
