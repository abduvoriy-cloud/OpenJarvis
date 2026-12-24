"""Mission 15 models, redaction and durable store tests."""

from __future__ import annotations

import json

import pytest

from openjarvis.computer.models import (
    ActionRecord,
    ActionStatus,
    ComputerPlan,
    PlanStatus,
    PlanStep,
    Receipt,
    digest,
    redact_params,
    redact_step_params,
    redact_text_occurrences,
    typed_text_values,
)
from openjarvis.computer.planner import ComputerPlanner
from openjarvis.computer.store import (
    ComputerStore,
    format_plan,
    format_receipt,
    summarize_receipt,
)


def _type_plan(text: str = "hunter ordinary phrase", goal: str = "") -> ComputerPlan:
    planner = ComputerPlanner()
    return planner.plan(
        goal or f"type '{text}' into Name",
        plan_id="plan_redact_test",
        plan_data={
            "goal": goal or f"type '{text}' into Name",
            "steps": [
                {
                    "type": "type_text",
                    "target": "Name",
                    "params": {"text": text},
                }
            ],
        },
    )


def test_redact_params_keeps_only_length_and_digest_of_typed_text():
    redacted = redact_params({"text": "hello", "x": 5, "window_id": "hwnd:1"})
    assert "text" not in redacted
    assert redacted["text_length"] == 5
    assert redacted["text_sha256"]
    assert redacted["x"] == 5
    assert redacted["window_id"] == "hwnd:1"


def test_redact_params_masks_secret_like_keys():
    redacted = redact_params({"password": "p", "api_key": "k", "token": "t"})
    assert redacted == {
        "password": "[redacted]",
        "api_key": "[redacted]",
        "token": "[redacted]",
    }


def test_redact_step_params_keep_text_preserves_execution_copy_only():
    params = {"text": "hello world", "window_id": "hwnd:1"}
    assert redact_step_params(params)["text_length"] == 11
    assert "text" not in redact_step_params(params)
    kept = redact_step_params(params, keep_text=True)
    assert kept["text"] == "hello world"


def test_typed_text_values_recurses_and_redact_text_occurrences_is_longest_first():
    assert typed_text_values(
        {"text": "alpha", "nested": {"value": "alpha beta"}, "plain": "x"}
    ) == ["alpha", "alpha beta"]
    out = redact_text_occurrences("say alpha beta and alpha", ["alpha", "alpha beta"])
    assert "alpha" not in out
    assert "beta" not in out
    assert out == "say [redacted-text] and [redacted-text]"


def test_step_binding_is_deterministic_and_sensitive_to_target_and_params():
    step_a = PlanStep(
        index=1, action_id="a1", type="click", target="Save", params={"count": 1}
    )
    step_b = PlanStep(
        index=1, action_id="a1", type="click", target="Save", params={"count": 1}
    )
    step_c = PlanStep(
        index=1, action_id="a1", type="click", target="Cancel", params={"count": 1}
    )
    assert step_a.ensure_binding() == step_b.ensure_binding()
    assert step_a.ensure_binding() != step_c.ensure_binding()


def test_public_plan_redacts_typed_text_but_storage_copy_keeps_it():
    secret = "hunter ordinary phrase"
    plan = _type_plan(text=secret)
    public = plan.to_dict()
    dumped = json.dumps(public)
    assert secret not in dumped
    assert public["steps"][0]["params"]["text_length"] == len(secret)
    assert public["steps"][0]["params"]["text_sha256"]
    assert secret not in public["goal"]

    storage = plan.to_storage_dict()
    assert json.dumps(storage).count(secret) >= 1
    restored = ComputerPlan.from_dict(storage)
    assert restored.steps[0].params["text"] == secret
    assert restored.plan_hash == plan.plan_hash


def test_plan_hash_is_stable_and_changes_with_steps():
    plan_a = _type_plan()
    plan_b = _type_plan()
    assert plan_a.plan_hash == plan_b.plan_hash
    plan_c = ComputerPlanner().plan("open notepad", plan_id="plan_c")
    assert plan_c.plan_hash != plan_a.plan_hash
    assert (
        digest(
            {
                "goal": plan_c.goal,
                "project": plan_c.project,
                "steps": [s.binding_payload() for s in plan_c.steps],
            }
        )
        == plan_c.compute_hash()
    )


def test_plan_aggregate_properties():
    plan = ComputerPlanner().plan("open notepad, click Save", plan_id="plan_agg")
    assert plan.status == PlanStatus.AWAITING_APPROVAL.value
    assert plan.requires_approval is True
    assert plan.max_safety_level == 2
    assert plan.blocked_reasons == []

    blocked = ComputerPlanner().plan("open cmd", plan_id="plan_blocked")
    assert blocked.status == PlanStatus.BLOCKED.value
    assert blocked.max_safety_level == 3
    assert blocked.blocked_reasons


def test_store_reads_do_not_create_directories(tmp_path):
    store = ComputerStore(tmp_path / "does-not-exist")
    assert store.get_plan("plan_missing") is None
    assert store.get_receipt("rcpt_missing") is None
    assert store.find_receipt("plan_missing") is None
    assert store.list_plans() == []
    assert store.list_receipts() == []
    assert store.cancel_request("plan_missing") is None
    assert not (tmp_path / "does-not-exist").exists()


def test_store_save_get_roundtrip_is_atomic_and_redacts_listings(tmp_path):
    store = ComputerStore(tmp_path / "computer")
    secret = "hunter ordinary phrase"
    plan = _type_plan(text=secret)
    store.save_plan(plan)

    plans_dir = tmp_path / "computer" / "plans"
    files = sorted(p.name for p in plans_dir.iterdir())
    assert files == ["plan_redact_test.json"]
    assert not list(plans_dir.glob("*.tmp"))

    loaded = store.get_plan("plan_redact_test")
    assert loaded is not None
    assert loaded.steps[0].params["text"] == secret

    listing = store.list_plans()
    assert len(listing) == 1
    assert secret not in json.dumps(listing)
    assert listing[0]["step_count"] == 1

    formatted = format_plan(plan)
    assert secret not in formatted
    assert "plan_redact_test" in formatted


def test_store_rejects_unsafe_ids(tmp_path):
    store = ComputerStore(tmp_path / "computer")
    plan = _type_plan()
    plan.plan_id = "../escape"
    with pytest.raises(ValueError):
        store.save_plan(plan)
    assert store.get_plan("../escape") is None
    assert store.get_receipt("a/b") is None


def test_store_receipt_roundtrip_find_and_summary(tmp_path):
    store = ComputerStore(tmp_path / "computer")
    action = ActionRecord(
        action_id="a1",
        index=1,
        type="observe",
        target=None,
        status=ActionStatus.VERIFIED.value,
        verification={"status": "VERIFIED"},
        timestamps={"started_at": 1.0, "completed_at": 2.0, "duration_ms": 1.5},
        simulated=True,
    )
    receipt = Receipt(
        receipt_id="rcpt_test",
        run_id="run_test",
        plan_id="plan_test",
        goal="observe",
        status=PlanStatus.VERIFIED.value,
        actions=[action],
        plan_hash="abc",
        started_at=1.0,
        completed_at=2.0,
        timings_ms={"total": 2.0},
    )
    store.save_receipt(receipt)
    loaded = store.get_receipt("rcpt_test")
    assert loaded is not None
    assert loaded.to_dict()["receipt_id"] == "rcpt_test"
    assert store.find_receipt("run_test").receipt_id == "rcpt_test"
    assert store.find_receipt("plan_test").receipt_id == "rcpt_test"
    assert store.find_receipt("missing") is None
    rows = store.list_receipts()
    assert rows[0]["receipt_id"] == "rcpt_test"
    assert rows[0]["verified_actions"] == 1
    summary = summarize_receipt(receipt)
    assert summary["status"] == "VERIFIED"
    assert summary["simulated"] is True
    assert "actions" not in summary
    text = format_receipt(receipt)
    assert "rcpt_test" in text
    assert "failure:" not in text


def test_store_cancel_does_not_rewrite_executing_plan(tmp_path):
    store = ComputerStore(tmp_path / "computer")
    plan = _type_plan()
    plan.status = PlanStatus.EXECUTING.value
    store.save_plan(plan)
    marker = store.request_cancel(plan.plan_id, reason="stop now")
    assert marker["reason"] == "stop now"
    assert store.is_cancel_requested(plan.plan_id) is True
    reloaded = store.get_plan(plan.plan_id)
    assert reloaded.status == PlanStatus.EXECUTING.value
