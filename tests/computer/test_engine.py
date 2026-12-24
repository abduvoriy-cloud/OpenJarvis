"""Mission 15 execution engine tests against the deterministic fixture.

These are mocked-fixture contract tests, not proof of a real screen: the
backend is ``FixtureDesktopBackend`` and every assertion checks engine
behavior, grounding, approval, verification, cancellation and receipt safety.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from openjarvis.computer.models import (
    ActionStatus,
    ComputerAccessDisabled,
    ComputerError,
    ComputerStateError,
    PlanStatus,
)
from tests.computer._helpers import activate_state_change, desktop_config, make_engine
from tests.tools.desktop_fixtures import FixtureDesktopBackend


def test_observe_windows_inspect_through_engine(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    assert engine.backend_capability()["available"] is True

    observed = engine.observe(include_ocr=True)
    assert observed["observed_at"] > 0
    assert len(observed["observed"]["windows"]) == 3
    assert observed["simulated"] is True

    windows = engine.windows()
    assert windows["observed"]["count"] == 3

    inspected = engine.inspect("Calculator")
    assert inspected["observed"]["window"]["window_id"] == "hwnd:202"


def test_open_app_plan_run_verified_and_receipt_persisted(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    plan = engine.plan("open notepad", plan_id="plan_open")
    assert plan.status == PlanStatus.PLANNED.value
    assert store.get_plan("plan_open") is not None

    receipt = engine.run("plan_open")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert backend.opened_apps == ["notepad"]
    assert receipt.plan_id == "plan_open"
    assert receipt.plan_hash == plan.plan_hash
    assert len(receipt.actions) == 1
    action = receipt.actions[0]
    assert action.type == "open_app"
    assert action.status == ActionStatus.VERIFIED.value
    assert action.verification["status"] == "VERIFIED"
    assert action.failure_reason == ""
    assert action.simulated is True
    payload = action.to_dict()
    for key in (
        "action_id",
        "target",
        "type",
        "grounding",
        "preconditions",
        "result",
        "postconditions",
        "verification",
        "timestamp",
        "timestamps",
        "failure_reason",
    ):
        assert key in payload
    for key in ("observe", "grounding", "action", "verification", "wait", "total"):
        assert key in receipt.timings_ms
    assert receipt.summary["verified_actions"] == 1
    assert receipt.summary["total_actions"] == 1
    assert receipt.limitations
    assert receipt.final_observation["window_count"] == 4
    assert "elements" not in receipt.final_observation

    stored_receipt = engine.get_receipt(receipt.receipt_id)
    assert stored_receipt is not None
    assert stored_receipt.status == PlanStatus.VERIFIED.value
    assert engine.find_receipt(receipt.run_id).receipt_id == receipt.receipt_id
    assert engine.get_plan("plan_open").status == PlanStatus.VERIFIED.value
    assert engine.get_plan("plan_open").last_receipt_id == receipt.receipt_id
    history = engine.history()
    assert history["plans"][0]["plan_id"] == "plan_open"
    assert history["receipts"][0]["receipt_id"] == receipt.receipt_id
    receipt_files = list(store.receipts_dir.glob("*.json"))
    assert len(receipt_files) == 1


def test_plan_persist_false_is_not_written(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    plan = engine.plan("open notepad", plan_id="plan_mem", persist=False)
    assert plan.plan_id == "plan_mem"
    assert store.get_plan("plan_mem") is None
    assert engine.get_plan("plan_mem") is None


def test_plan_without_approval_requires_approval_and_never_auto_approves(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    engine, _, store = make_engine(tmp_path, backend=backend)

    plan = engine.plan("open notepad, click Save", plan_id="plan_need_approval")
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    assert plan.requires_approval is True

    with pytest.raises(ComputerStateError):
        engine.run("plan_need_approval")
    assert backend.opened_apps == []
    assert backend.actions == []
    reloaded = store.get_plan("plan_need_approval")
    assert reloaded.status == PlanStatus.AWAITING_APPROVAL.value

    approved = engine.approve(
        "plan_need_approval", approver="tester", reason="reviewed step list"
    )
    assert approved.status == PlanStatus.APPROVED.value
    assert approved.approval["approver"] == "tester"
    assert approved.approval["plan_hash"] == plan.plan_hash
    assert approved.approval["binding"] == plan.plan_hash
    assert approved.approval["approval_id"]

    receipt = engine.run("plan_need_approval")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert [a.status for a in receipt.actions] == ["VERIFIED", "VERIFIED"]
    assert backend.opened_apps == ["notepad"]
    assert receipt.actions[1].requires_approval is True
    assert (
        receipt.actions[1].approval["approval_id"] == approved.approval["approval_id"]
    )
    assert receipt.actions[0].approval is None


def test_rejected_plan_never_executes(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("open notepad, click Save", plan_id="plan_reject")

    rejected = engine.reject("plan_reject", approver="tester", reason="not now")
    assert rejected.status == PlanStatus.CANCELLED.value
    assert rejected.approval is None
    assert "rejected by tester" in rejected.failure_reason
    assert any("rejected" in note.lower() for note in rejected.notes)

    with pytest.raises(ComputerStateError):
        engine.run("plan_reject")
    assert backend.actions == []
    assert backend.opened_apps == []


def test_blocked_plan_cannot_be_approved_or_run(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    for plan_id, goal in (
        ("plan_cmd", "open cmd"),
        ("plan_pay", "click Pay now"),
        ("plan_delete", "click Delete"),
        ("plan_shortcut", "press ctrl+alt+delete"),
        ("plan_password", "type ordinary into Password"),
    ):
        plan = engine.plan(goal, plan_id=plan_id)
        assert plan.status == PlanStatus.BLOCKED.value
        with pytest.raises(ComputerStateError):
            engine.approve(plan_id)
        with pytest.raises(ComputerStateError):
            engine.run(plan_id)
    assert backend.actions == []
    assert backend.opened_apps == []


def test_tampered_plan_hash_is_blocked_and_refused(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    engine.plan("open notepad", plan_id="plan_tamper")
    path = store.plans_dir / "plan_tamper.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["steps"][0]["target"] = "calc"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ComputerStateError):
        engine.run("plan_tamper")
    assert backend.opened_apps == []
    assert store.get_plan("plan_tamper").status == PlanStatus.BLOCKED.value
    with pytest.raises(ComputerStateError):
        engine.approve("plan_tamper")


def test_tampered_step_binding_is_blocked_and_refused(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    engine.plan("open notepad", plan_id="plan_binding")
    path = store.plans_dir / "plan_binding.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["steps"][0]["binding"] = "0" * 32
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ComputerStateError):
        engine.run("plan_binding")
    assert backend.opened_apps == []
    assert store.get_plan("plan_binding").status == PlanStatus.BLOCKED.value


def test_approval_not_bound_to_plan_hash_requires_fresh_approval(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    engine, _, store = make_engine(tmp_path, backend=backend)
    engine.plan("click Save", plan_id="plan_bind")
    engine.approve("plan_bind")
    plan = store.get_plan("plan_bind")
    plan.approval["plan_hash"] = "wrong-hash"
    store.save_plan(plan)

    with pytest.raises(ComputerStateError):
        engine.run("plan_bind")
    reloaded = store.get_plan("plan_bind")
    assert reloaded.status == PlanStatus.AWAITING_APPROVAL.value
    assert reloaded.approval is None
    assert backend.actions == []


def test_duplicate_run_is_refused_and_no_second_receipt(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    engine.plan("open notepad", plan_id="plan_once")
    first = engine.run("plan_once")
    assert first.status == PlanStatus.VERIFIED.value
    with pytest.raises(ComputerStateError):
        engine.run("plan_once")
    assert len(list(store.receipts_dir.glob("*.json"))) == 1
    assert backend.opened_apps == ["notepad"]


def test_interrupted_executing_plan_becomes_unverified_and_is_not_resumed(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    plan = engine.plan("open notepad", plan_id="plan_crash")
    plan.status = PlanStatus.EXECUTING.value
    store.save_plan(plan)

    with pytest.raises(ComputerStateError):
        engine.run("plan_crash")
    reloaded = store.get_plan("plan_crash")
    assert reloaded.status == PlanStatus.UNVERIFIED.value
    assert "interrupted" in reloaded.failure_reason
    assert backend.actions == []
    with pytest.raises(ComputerStateError):
        engine.run("plan_crash")


def test_grounding_ambiguity_fails_without_sending_input(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "click Cancel",
        plan_id="plan_ambig",
        plan_data={
            "goal": "click Cancel",
            "steps": [{"type": "click", "target": "Cancel"}],
        },
    )
    receipt = engine.run("plan_ambig")
    assert receipt.status == PlanStatus.FAILED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.FAILED.value
    assert action.grounding["code"] == "ambiguous_target"
    assert action.grounding["match_count"] == 2
    assert action.result["executed"] is False
    assert backend.actions == []


def test_missing_target_fails_grounding(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("click Does Not Exist", plan_id="plan_missing")
    receipt = engine.run("plan_missing")
    assert receipt.status == PlanStatus.FAILED.value
    assert receipt.actions[0].grounding["code"] == "not_found"
    assert backend.actions == []


def test_element_id_grounding_and_verified_click(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "structured click by element id",
        plan_id="plan_elid",
        plan_data={
            "goal": "structured click by element id",
            "steps": [
                {
                    "type": "click",
                    "element_id": "hwnd:101:e2",
                    "description": "Click Cancel in Settings",
                }
            ],
        },
    )
    receipt = engine.run("plan_elid")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.grounding["element_id"] == "hwnd:101:e2"
    assert action.grounding["source"] == "uia"
    assert action.verification["evidence"]["state_read_back_matched"] is True
    assert backend.actions == [("click", 240, 115, "left", 1)]


def test_unobserved_state_change_is_unverified_and_stops_plan(tmp_path):
    backend = FixtureDesktopBackend()
    # No on_click hook: the fixture click succeeds but nothing observable
    # changes, so the independent verifier must refuse to call it verified.
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "click Save then observe",
        plan_id="plan_unverified",
        plan_data={
            "goal": "click Save then observe",
            "steps": [
                {"type": "click", "target": "Save"},
                {"type": "observe"},
            ],
        },
    )
    engine.approve("plan_unverified")
    receipt = engine.run("plan_unverified")
    assert receipt.status == PlanStatus.UNVERIFIED.value
    assert [a.status for a in receipt.actions] == ["UNVERIFIED", "CANCELLED"]
    assert receipt.actions[1].result["executed"] is False
    assert "not executed" in receipt.actions[1].failure_reason
    assert (
        receipt.actions[0].verification["evidence"]["state_read_back_matched"] is False
    )


def test_failure_stops_plan_and_skips_remaining_actions(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "open notepad then click missing then observe",
        plan_id="plan_failure",
        plan_data={
            "goal": "open notepad then click missing then observe",
            "steps": [
                {"type": "open_app", "target": "notepad"},
                {"type": "click", "target": "Does Not Exist"},
                {"type": "observe"},
            ],
        },
    )
    receipt = engine.run("plan_failure")
    assert receipt.status == PlanStatus.FAILED.value
    assert [a.status for a in receipt.actions] == [
        "VERIFIED",
        "FAILED",
        "CANCELLED",
    ]
    assert receipt.actions[1].failure_reason
    assert receipt.actions[2].result["executed"] is False
    assert "earlier action" in receipt.actions[2].failure_reason


def test_type_text_verified_and_never_leaks_into_receipt_or_public_plan(tmp_path):
    backend = FixtureDesktopBackend()
    backend.active_field = "nameField"
    engine, _, store = make_engine(tmp_path, backend=backend)
    secret = "hello fixture text"
    engine.plan(f"type '{secret}' into Name", plan_id="plan_type")
    receipt = engine.run("plan_type")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.type == "type_text"
    assert action.grounding["element_id"] == "hwnd:101:e3"
    assert action.result["text_length"] == len(secret)
    assert action.result["evidence"]["text_length"] == len(secret)
    assert backend.typed == [secret]

    receipt_json = json.dumps(receipt.to_dict())
    assert secret not in receipt_json
    assert secret not in receipt.goal
    assert "[redacted-text]" in receipt.goal
    stored_receipt = (store.receipts_dir / f"{receipt.receipt_id}.json").read_text(
        encoding="utf-8"
    )
    assert secret not in stored_receipt

    public_plan = json.dumps(engine.get_plan("plan_type").to_dict())
    assert secret not in public_plan
    listing = json.dumps(store.list_plans())
    assert secret not in listing
    # Persisted executable plan still retains the ordinary text internally.
    raw_plan = store.get_plan_raw("plan_type")
    assert raw_plan["steps"][0]["params"]["text"] == secret


def test_type_text_blocked_targets_and_credential_text(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    for plan_id, step in (
        ("plan_pw", {"type": "type_text", "target": "Password", "text": "ordinary"}),
        (
            "plan_cred",
            {"type": "type_text", "target": "Name", "text": "password=hunter2"},
        ),
    ):
        plan = engine.plan(
            "typed blocked demo",
            plan_id=plan_id,
            plan_data={"goal": "typed blocked demo", "steps": [step]},
        )
        assert plan.status == PlanStatus.BLOCKED.value
        with pytest.raises(ComputerStateError):
            engine.run(plan_id)
    assert backend.typed == []


def test_scroll_verified_with_state_change_and_unverified_without(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend, click=False, scroll=True)
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("scroll down 3", plan_id="plan_scroll_ok")
    receipt = engine.run("plan_scroll_ok")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert backend.actions[-1] == ("scroll", None, None, "down", 3)

    backend2 = FixtureDesktopBackend()
    engine2, _, _ = make_engine(tmp_path / "second", backend=backend2)
    engine2.plan("scroll down 3", plan_id="plan_scroll_plain")
    receipt2 = engine2.run("plan_scroll_plain")
    assert receipt2.status == PlanStatus.UNVERIFIED.value
    assert receipt2.actions[0].verification["status"] == "UNVERIFIED"


def test_focus_app_verified_and_missing_window_fails(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("focus Calculator", plan_id="plan_focus")
    receipt = engine.run("plan_focus")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert any(
        window.get("window_id") == "hwnd:202" and window.get("foreground")
        for window in backend.state["windows"]
    )

    engine.plan("focus Missing Window", plan_id="plan_focus_missing")
    missing = engine.run("plan_focus_missing")
    assert missing.status == PlanStatus.FAILED.value
    assert missing.actions[0].grounding["code"] == "not_found"


def test_focus_security_window_plan_is_blocked(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    plan = engine.plan("focus Windows Security", plan_id="plan_sec")
    assert plan.status == PlanStatus.BLOCKED.value
    with pytest.raises(ComputerStateError):
        engine.run("plan_sec")


class _StaleOnceBackend(FixtureDesktopBackend):
    """First observation is stale/incomplete for hwnd:101; later ones are fresh."""

    def __init__(self):
        super().__init__()
        self.stale_served = False

    def observe(self, **kwargs):
        data = super().observe(**kwargs)
        if not self.stale_served:
            self.stale_served = True
            window = data["windows"][0]
            window["elements"] = [
                element
                for element in window["elements"]
                if element.get("name") != "Cancel"
            ]
        return data


class _AlwaysStaleBackend(FixtureDesktopBackend):
    """Every observation is stale: Cancel is absent from hwnd:101."""

    def observe(self, **kwargs):
        data = super().observe(**kwargs)
        window = data["windows"][0]
        window["elements"] = [
            element for element in window["elements"] if element.get("name") != "Cancel"
        ]
        return data


class _ReorderedFirstBackend(FixtureDesktopBackend):
    """First observation reindexes hwnd:101: e2 is Save instead of Cancel."""

    def __init__(self):
        super().__init__()
        self.reordered = False

    def observe(self, **kwargs):
        data = super().observe(**kwargs)
        if not self.reordered:
            self.reordered = True
            elements = data["windows"][0]["elements"]
            elements[0], elements[1] = elements[1], elements[0]
        return data


class _FocusLostOnceBackend(FixtureDesktopBackend):
    """First observation has no focused element; the retry observation does."""

    def __init__(self):
        super().__init__()
        self.focus_restored = False

    def observe(self, **kwargs):
        data = super().observe(**kwargs)
        if not self.focus_restored:
            self.focus_restored = True
            data["focused"] = None
        return data


class _NoFocusedBackend(FixtureDesktopBackend):
    """No observation ever reports a focused element."""

    def observe(self, **kwargs):
        data = super().observe(**kwargs)
        data["focused"] = None
        return data


def test_stale_element_id_reobserves_and_recovers_without_changing_plan_hash(tmp_path):
    backend = _StaleOnceBackend()
    activate_state_change(backend)
    engine, _, _ = make_engine(tmp_path, backend=backend)
    plan = engine.plan(
        "click Cancel by element id",
        plan_id="plan_stale_recover",
        plan_data={
            "goal": "click Cancel by element id",
            "steps": [
                {
                    "type": "click",
                    "element_id": "hwnd:101:e2",
                    "window_id": "hwnd:101",
                    "target": "Cancel",
                }
            ],
        },
    )
    plan_hash = plan.plan_hash
    receipt = engine.run("plan_stale_recover")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.grounding["element_id"] == "hwnd:101:e2"
    assert action.grounding["attempts"] == 2
    assert action.grounding["retries"] == 1
    assert action.grounding["max_attempts"] == 3
    assert action.grounding["retry_enabled"] is True
    assert action.grounding["retry_policy"] == "bounded_reobserve"
    assert action.grounding["reobserved"] is True
    reasons = action.grounding["retry_reasons"]
    assert len(reasons) == 1
    assert reasons[0]["attempt"] == 1
    assert reasons[0]["code"] == "stale_element_id"
    assert reasons[0]["stage"] == "grounding"
    assert backend.actions == [("click", 240, 115, "left", 1)]
    assert engine.get_plan("plan_stale_recover").plan_hash == plan_hash


def test_reindexed_identity_is_never_clicked_and_retry_recovers(tmp_path):
    backend = _ReorderedFirstBackend()
    activate_state_change(backend)
    engine, _, _ = make_engine(tmp_path, backend=backend)
    plan = engine.plan(
        "click Cancel safely",
        plan_id="plan_reindexed",
        plan_data={
            "goal": "click Cancel safely",
            "steps": [
                {
                    "type": "click",
                    "element_id": "hwnd:101:e2",
                    "window_id": "hwnd:101",
                    "target": "Cancel",
                }
            ],
        },
    )
    plan_hash = plan.plan_hash
    receipt = engine.run("plan_reindexed")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.grounding["attempts"] == 2
    assert action.grounding["retries"] == 1
    reasons = action.grounding["retry_reasons"]
    assert len(reasons) == 1
    assert reasons[0]["stage"] == "tool_action"
    assert reasons[0]["code"] == "stale_element_id"
    # Never clicked Save at (140, 115); only the freshly grounded Cancel.
    assert backend.actions == [("click", 240, 115, "left", 1)]
    assert ("click", 140, 115, "left", 1) not in backend.actions
    assert engine.get_plan("plan_reindexed").plan_hash == plan_hash


def test_exhausted_stale_grounding_is_blocked_not_verified_and_bounded(tmp_path):
    backend = _AlwaysStaleBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    plan = engine.plan(
        "click Cancel by stale element id",
        plan_id="plan_stale_blocked",
        plan_data={
            "goal": "click Cancel by stale element id",
            "steps": [
                {
                    "type": "click",
                    "element_id": "hwnd:101:e2",
                    "window_id": "hwnd:101",
                    "target": "Cancel",
                }
            ],
        },
    )
    plan_hash = plan.plan_hash
    receipt = engine.run("plan_stale_blocked")
    assert receipt.status == PlanStatus.BLOCKED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.BLOCKED.value
    assert action.grounding["ok"] is False
    assert action.grounding["code"] == "stale_element_id"
    assert action.grounding["attempts"] == 3
    assert action.grounding["retries"] == 2
    assert action.grounding["max_attempts"] == 3
    assert action.grounding["reobserved"] is True
    reasons = action.grounding["retry_reasons"]
    assert len(reasons) == 2
    assert all(reason["code"] == "stale_element_id" for reason in reasons)
    assert all(reason["stage"] == "grounding" for reason in reasons)
    assert action.result["executed"] is False
    assert action.postconditions
    assert all(item["status"] == "not_verified" for item in action.postconditions)
    assert backend.actions == []
    # Three bounded grounding attempts plus the final audit observation.
    assert backend.observations == 4
    assert engine.get_plan("plan_stale_blocked").plan_hash == plan_hash


def test_focused_type_precheck_retries_transient_focus_loss(tmp_path):
    backend = _FocusLostOnceBackend()
    backend.active_field = "focused"
    engine, _, _ = make_engine(tmp_path, backend=backend)
    secret_text = "fixture focus text"
    engine.plan(
        "type into focused field",
        plan_id="plan_focus_retry",
        plan_data={
            "goal": "type into focused field",
            "steps": [{"type": "type_text", "text": secret_text}],
        },
    )
    receipt = engine.run("plan_focus_retry")
    assert receipt.status == PlanStatus.VERIFIED.value
    action = receipt.actions[0]
    assert action.grounding["attempts"] == 2
    assert action.grounding["retries"] == 1
    assert action.grounding["reobserved"] is True
    reasons = action.grounding["retry_reasons"]
    assert len(reasons) == 1
    assert reasons[0]["code"] == "focus_lost"
    assert reasons[0]["stage"] == "focus_precheck"
    assert backend.typed == [secret_text]
    assert secret_text not in json.dumps(receipt.to_dict())


def test_focus_precheck_exhaustion_is_blocked_without_typing(tmp_path):
    backend = _NoFocusedBackend()
    backend.active_field = "focused"
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "type into focused field",
        plan_id="plan_no_focus",
        plan_data={
            "goal": "type into focused field",
            "steps": [{"type": "type_text", "text": "fixture focus text"}],
        },
    )
    receipt = engine.run("plan_no_focus")
    assert receipt.status == PlanStatus.BLOCKED.value
    action = receipt.actions[0]
    assert action.status == ActionStatus.BLOCKED.value
    assert action.grounding["ok"] is False
    assert action.grounding["code"] == "focus_lost"
    assert action.grounding["attempts"] == 3
    assert action.grounding["retries"] == 2
    assert len(action.grounding["retry_reasons"]) == 2
    assert action.result["executed"] is False
    assert action.postconditions
    assert all(item["status"] == "not_verified" for item in action.postconditions)
    assert backend.typed == []


def test_navigate_menu_verified_and_blocked_menu(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "open notepad then navigate File",
        plan_id="plan_menu",
        plan_data={
            "goal": "open notepad then navigate File",
            "steps": [
                {"type": "open_app", "target": "notepad"},
                {"type": "navigate_menu", "target": ["File"]},
            ],
        },
    )
    receipt = engine.run("plan_menu")
    assert receipt.status == PlanStatus.VERIFIED.value
    menu_action = receipt.actions[1]
    assert menu_action.type == "navigate_menu"
    assert menu_action.result["menu_items"][0]["label"] == "File"
    assert menu_action.verification["evidence"]["state_read_back_matched"] is True
    # File click resolves to the freshly opened Notepad window.
    assert [a for a in backend.actions if a[0] == "click"]

    engine.plan("menu File > Delete", plan_id="plan_menu_blocked")
    assert engine.get_plan("plan_menu_blocked").status == PlanStatus.BLOCKED.value
    with pytest.raises(ComputerStateError):
        engine.run("plan_menu_blocked")


def test_keyboard_shortcut_verified_requires_state_change_and_approves_ctrl_s(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend, click=False, shortcut=True)
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("press ctrl+c", plan_id="plan_copy")
    receipt = engine.run("plan_copy")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert backend.shortcuts == ["ctrl+c"]
    assert receipt.actions[0].result["shortcut"] == "ctrl+c"

    backend_nohook = FixtureDesktopBackend()
    engine2, _, _ = make_engine(tmp_path / "nochange", backend=backend_nohook)
    engine2.plan("press ctrl+c", plan_id="plan_copy_plain")
    receipt2 = engine2.run("plan_copy_plain")
    assert receipt2.status == PlanStatus.UNVERIFIED.value
    assert receipt2.actions[0].result["changed"] is False

    engine.plan("press ctrl+s", plan_id="plan_save_key")
    assert engine.get_plan("plan_save_key").status == PlanStatus.AWAITING_APPROVAL.value
    with pytest.raises(ComputerStateError):
        engine.run("plan_save_key")
    assert "ctrl+s" not in backend.shortcuts


def test_wait_for_change_verified_with_threaded_mutation_and_timeout(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("wait 2s", plan_id="plan_wait")

    def _mutate() -> None:
        time.sleep(0.15)
        backend.state["windows"][0]["title"] = "Changed while waiting"

    thread = threading.Thread(target=_mutate, daemon=True)
    thread.start()
    receipt = engine.run("plan_wait")
    thread.join(timeout=2.0)
    assert receipt.status == PlanStatus.VERIFIED.value
    assert receipt.actions[0].result["changed"] is True
    assert receipt.timings_ms["wait"] >= 0

    backend2 = FixtureDesktopBackend()
    engine2, _, _ = make_engine(tmp_path / "timeout", backend=backend2)
    engine2.plan(
        "wait short",
        plan_id="plan_wait_short",
        plan_data={
            "goal": "wait short",
            "steps": [{"type": "wait_for_change", "seconds": 0.15}],
        },
    )
    timeout = engine2.run("plan_wait_short")
    assert timeout.status == PlanStatus.UNVERIFIED.value
    assert timeout.actions[0].result["timed_out"] is True


def test_cancel_before_run_and_mid_run(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    engine, _, store = make_engine(tmp_path, backend=backend)

    engine.plan("open notepad", plan_id="plan_cancel_pre")
    cancelled = engine.cancel("plan_cancel_pre", reason="operator cancel")
    assert cancelled.status == PlanStatus.CANCELLED.value
    with pytest.raises(ComputerStateError):
        engine.run("plan_cancel_pre")
    assert backend.opened_apps == []

    engine.plan(
        "click Save then open notepad",
        plan_id="plan_cancel_mid",
        plan_data={
            "goal": "click Save then open notepad",
            "steps": [
                {"type": "click", "target": "Save"},
                {"type": "open_app", "target": "notepad"},
            ],
        },
    )
    engine.approve("plan_cancel_mid")

    def _cancel_after_click(b, x, y):
        # mutate observed state AND request cancellation
        b.state["windows"][0]["title"] = "Changed during click"
        store.request_cancel("plan_cancel_mid", reason="mid-run cancel")

    backend.on_click = _cancel_after_click
    receipt = engine.run("plan_cancel_mid")
    assert receipt.status == PlanStatus.CANCELLED.value
    assert [a.status for a in receipt.actions] == ["VERIFIED", "CANCELLED"]
    assert receipt.actions[1].result["executed"] is False
    assert "cancelled before execution" in receipt.actions[1].failure_reason
    assert receipt.cancellation["reason"] == "mid-run cancel"
    assert backend.opened_apps == []
    assert store.get_plan("plan_cancel_mid").status == PlanStatus.CANCELLED.value


def test_engine_cancel_while_executing_only_requests_marker(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    plan = engine.plan("open notepad", plan_id="plan_exec")
    plan.status = PlanStatus.EXECUTING.value
    store.save_plan(plan)

    returned = engine.cancel("plan_exec", reason="please stop")
    assert returned.status == PlanStatus.EXECUTING.value
    assert store.is_cancel_requested("plan_exec") is True
    assert store.get_plan("plan_exec").status == PlanStatus.EXECUTING.value


def test_engine_reject_while_executing_is_refused(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    plan = engine.plan("open notepad", plan_id="plan_exec2")
    plan.status = PlanStatus.EXECUTING.value
    store.save_plan(plan)
    with pytest.raises(ComputerStateError):
        engine.reject("plan_exec2")


def test_observe_plan_with_ocr_never_stores_ocr_text(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, store = make_engine(tmp_path, backend=backend)
    engine.plan("observe screen with ocr", plan_id="plan_ocr")
    receipt = engine.run("plan_ocr")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert receipt.actions[0].result["ocr_available"] is True
    assert receipt.actions[0].result["ocr_line_count"] == 3
    stored = (store.receipts_dir / f"{receipt.receipt_id}.json").read_text(
        encoding="utf-8"
    )
    for text in (
        "Welcome to the fixture desktop",
        "Error: the file could not be found.",
        "Settings and preferences",
    ):
        assert text not in stored
        assert text not in json.dumps(receipt.to_dict())


def test_windows_and_inspect_plans_verify(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan("list windows", plan_id="plan_windows")
    receipt = engine.run("plan_windows")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert receipt.actions[0].result["window_count"] == 3

    engine.plan("inspect Calculator", plan_id="plan_inspect")
    inspected = engine.run("plan_inspect")
    assert inspected.status == PlanStatus.VERIFIED.value
    assert inspected.actions[0].result["window_title"] == "Calculator"
    assert inspected.actions[0].result["field_count"] == 1


def test_plan_requires_enabled_desktop_and_available_backend(tmp_path):
    backend = FixtureDesktopBackend()
    disabled, _, _ = make_engine(
        tmp_path, backend=backend, config=desktop_config(enabled=False)
    )
    with pytest.raises(ComputerAccessDisabled):
        disabled.observe()
    disabled.plan("open notepad", plan_id="plan_disabled")
    with pytest.raises(ComputerAccessDisabled):
        disabled.run("plan_disabled")

    unavailable_backend = FixtureDesktopBackend(unavailable_reason="backend down")
    unavailable, _, _ = make_engine(tmp_path, backend=unavailable_backend)
    with pytest.raises(ComputerError):
        unavailable.observe()
    plan = unavailable.plan("open notepad", plan_id="plan_unavailable")
    assert plan.status == PlanStatus.PLANNED.value
    with pytest.raises(ComputerError):
        unavailable.run("plan_unavailable")


def test_engine_delegates_store_lists_and_missing_plan_errors(tmp_path):
    backend = FixtureDesktopBackend()
    engine, _, _ = make_engine(tmp_path, backend=backend)
    assert engine.list_plans() == []
    assert engine.list_receipts() == []
    assert engine.history() == {"plans": [], "receipts": []}
    with pytest.raises(ComputerStateError):
        engine.run("plan_missing")
    with pytest.raises(ComputerStateError):
        engine.approve("plan_missing")


def test_multi_action_plan_records_every_primitive_and_timings(tmp_path):
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    backend.active_field = "nameField"
    engine, _, _ = make_engine(tmp_path, backend=backend)
    engine.plan(
        "observe, open notepad, focus Calculator, navigate File",
        plan_id="plan_multi",
        plan_data={
            "goal": "observe, open notepad, focus Calculator, navigate File",
            "steps": [
                {"type": "observe"},
                {"type": "open_app", "target": "notepad"},
                {"type": "focus_app", "target": "Calculator"},
                {"type": "navigate_menu", "target": ["File"]},
            ],
        },
    )
    receipt = engine.run("plan_multi")
    assert receipt.status == PlanStatus.VERIFIED.value
    assert [a.type for a in receipt.actions] == [
        "observe",
        "open_app",
        "focus_app",
        "navigate_menu",
    ]
    assert all(a.status == ActionStatus.VERIFIED.value for a in receipt.actions)
    assert all(a.preconditions and a.postconditions for a in receipt.actions)
    assert receipt.timings_ms["total"] >= 0
    loaded = engine.get_receipt(receipt.receipt_id)
    assert loaded is not None
    assert loaded.to_dict() == receipt.to_dict()
