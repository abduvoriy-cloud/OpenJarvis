"""The shared orchestration summary and its unresolved-work rule.

These are the two judgements every surface depends on: what evidence grade a
run earned, and whether it left work unresolved. They are tested here rather
than only through the server so the CLI cannot drift from the UI.
"""

from __future__ import annotations

from openjarvis.orchestration.summary import (
    memory_provenance,
    request_memory_provenance,
    summarise_orchestration,
    unresolved_reason,
)


def _metadata(*steps, verified=True, degraded=False, needs_attention=()):
    block = {
        "verified": verified,
        "steps": list(steps),
        "needs_attention": list(needs_attention),
        "plan": {"source": "model", "steps": []},
    }
    if degraded:
        block["degraded"] = True
    return {"orchestration": block}


def test_no_orchestration_block_is_none():
    assert summarise_orchestration(None) is None
    assert summarise_orchestration({}) is None
    assert summarise_orchestration({"orchestration": "bad"}) is None


def test_tool_free_answer_grades_none_even_when_ok():
    summary = summarise_orchestration(_metadata({"step": {"step": 1}, "agent": "simple"}))
    assert summary["ok"] is True
    assert summary["tool_evidence"] == "none"
    assert summary["verified_tools"] == 0


def test_receipts_grade_verified():
    summary = summarise_orchestration(
        _metadata({"step": {"step": 1}, "verified_tools": 2, "failed_tools": 0})
    )
    assert summary["tool_evidence"] == "verified"
    assert summary["verified_tools"] == 2


def test_any_unverified_call_withholds_the_verified_grade():
    # One step with a receipt cannot cover another step that ran without one.
    summary = summarise_orchestration(
        _metadata(
            {"step": {"step": 1}, "verified_tools": 2},
            {"step": {"step": 2}, "unverified_tools": 1},
        )
    )
    assert summary["tool_evidence"] == "unverified"


def test_failed_tool_beats_unverified():
    summary = summarise_orchestration(
        _metadata(
            {"step": {"step": 1}, "unverified_tools": 1, "failed_tools": 1},
        )
    )
    assert summary["tool_evidence"] == "failed"


def test_abandoned_tool_withholds_verified():
    summary = summarise_orchestration(
        _metadata({"step": {"step": 1}, "verified_tools": 1, "abandoned_tool": True})
    )
    assert summary["tool_evidence"] == "unverified"
    assert summary["abandoned_steps"] == 1


def test_abandoned_tool_is_unresolved_with_the_real_reason():
    # A step that dropped its tool did not do what was asked, even though it
    # answered. The reason is the original tool failure, not the fact that the
    # prose was unverified.
    summary = summarise_orchestration(
        _metadata(
            {
                "step": {"step": 1},
                "abandoned_tool": True,
                "prior_failure": "file_read: Access denied: no allowed directories are configured.",
            },
            needs_attention=["step 1 recovered without using a tool"],
        )
    )
    reason = unresolved_reason(summary)
    assert reason.startswith("step 1 abandoned its tool")
    assert "Access denied" in reason
    assert "unverified" not in reason


def test_blocked_step_is_unresolved_but_not_reported_as_failed():
    summary = summarise_orchestration(
        _metadata(
            {"step": {"step": 2}, "agent": "", "blocked": True, "error": "depends on step 1"},
            verified=False,
        )
    )
    assert unresolved_reason(summary).startswith("step 2 blocked")
    assert "failed" not in unresolved_reason(summary)


def test_step_error_is_unresolved():
    summary = summarise_orchestration(
        _metadata({"step": {"step": 1}, "error": "RuntimeError: boom"}, verified=False)
    )
    assert unresolved_reason(summary) == "step 1 failed: RuntimeError: boom"


def test_failed_tool_call_is_unresolved():
    summary = summarise_orchestration(
        _metadata({"step": {"step": 1}, "failed_tools": 2}, verified=False)
    )
    assert unresolved_reason(summary) == "step 1 had 2 failed tool call(s)"


def test_a_withheld_synthesis_is_exposed_but_resolved():
    metadata = _metadata({"step": {"step": 1}, "verified_tools": 2})
    metadata["orchestration"]["synthesis"] = {
        "checked": True,
        "consistent": False,
        "conflicts": ["14,208"],
        "verified_values": ["1776", "3552"],
        "withheld": True,
    }
    summary = summarise_orchestration(metadata)

    # The grade is still "verified": the calls were correct. The model's answer
    # was withheld and replaced with the verified values, so the run resolved.
    assert summary["tool_evidence"] == "verified"
    assert summary["synthesis"]["consistent"] is False
    assert summary["synthesis"]["withheld"] is True
    assert summary["synthesis"]["conflicts"] == ["14,208"]
    assert unresolved_reason(summary) == ""


def test_an_unwithheld_synthesis_conflict_is_unresolved():
    """Legacy/other producers: an ungrounded conflicting answer is not resolved."""
    metadata = _metadata({"step": {"step": 1}, "verified_tools": 2})
    metadata["orchestration"]["synthesis"] = {
        "checked": True,
        "consistent": False,
        "conflicts": ["14,208"],
        "verified_values": ["1776", "3552"],
    }
    summary = summarise_orchestration(metadata)
    reason = unresolved_reason(summary)
    assert reason.startswith("the final answer states 14,208")
    assert "1776" in reason and "3552" in reason


def test_a_consistent_synthesis_is_exposed_but_not_unresolved():
    metadata = _metadata({"step": {"step": 1}, "verified_tools": 2})
    metadata["orchestration"]["synthesis"] = {
        "checked": True,
        "consistent": True,
        "conflicts": [],
        "verified_values": ["1776", "3552"],
    }
    summary = summarise_orchestration(metadata)
    assert summary["synthesis"]["consistent"] is True
    assert unresolved_reason(summary) == ""


def test_an_unchecked_run_has_no_synthesis_block():
    summary = summarise_orchestration(_metadata({"step": {"step": 1}}))
    assert "synthesis" not in summary


def test_degraded_run_is_unresolved():
    summary = summarise_orchestration({"orchestration": {"degraded": True}})
    assert summary["degraded"] is True
    assert unresolved_reason(summary) == "orchestration degraded to a direct answer"


def test_unverified_only_work_is_not_unresolved():
    # The work finished; it simply was not proven. Treating this as failure
    # teaches the user that the exit code is noise.
    summary = summarise_orchestration(
        _metadata(
            {"step": {"step": 1}, "unverified_tools": 1},
            needs_attention=["step 1 ran 1 tool call(s) with no independent verification"],
        )
    )
    assert unresolved_reason(summary) == ""
    assert summary["tool_evidence"] == "unverified"


def test_memory_provenance_drops_content():
    raw = {
        "used": True,
        "results": 2,
        "facts": 1,
        "content": "my private note",
        "text": "also private",
        "query": "step",
    }
    reduced = memory_provenance(raw)
    assert reduced == {"used": True, "results": 2, "facts": 1, "query": "step"}
    assert "content" not in reduced


def test_request_memory_provenance_reports_scope_counts_and_latency():
    raw = {
        "used": True,
        "project": "alpha",
        "resolution": "explicit",
        "facts": 2,
        "episodes": 1,
        "documents": 0,
        "tokens": 0,
        "withheld": 1,
        "conflicts": 0,
        "latency_ms": 1.23456,
        "candidates": [],
        "content": "private event text",
    }

    reduced = request_memory_provenance(raw)

    assert reduced["used"] is True
    assert reduced["project"] == "alpha"
    assert reduced["resolution"] == "explicit"
    assert reduced["facts"] == 2
    assert reduced["episodes"] == 1
    assert reduced["withheld"] == 1
    assert reduced["latency_ms"] == 1.235
    assert "content" not in reduced
    assert "documents" not in reduced  # zero counts are omitted, not faked


def test_request_memory_provenance_names_ambiguity():
    reduced = request_memory_provenance(
        {
            "used": True,
            "project": "",
            "resolution": "ambiguous",
            "candidates": ["alpha", "beta"],
            "latency_ms": 0.5,
        }
    )
    assert reduced["resolution"] == "ambiguous"
    assert reduced["candidates"] == ["alpha", "beta"]


def test_summary_includes_request_memory_and_episode_flag():
    metadata = _metadata({"step": {"step": 1}, "agent": "simple"})
    metadata["memory"] = {
        "used": True,
        "project": "alpha",
        "resolution": "single",
        "facts": 2,
        "latency_ms": 2.5,
    }
    metadata["memory_episode"] = {"recorded": True}

    summary = summarise_orchestration(metadata)

    assert summary["memory"]["project"] == "alpha"
    assert summary["memory"]["latency_ms"] == 2.5
    assert summary["memory_episode"] == {"recorded": True}



def test_progress_reports_blocked_and_failed_as_partial():
    steps = [
        {"step": {"step": 1}, "agent": "a"},
        {"step": {"step": 2}, "agent": "b", "blocked": True, "error": "dependency"},
        {"step": {"step": 3}, "agent": "c", "error": "raised"},
    ]
    summary = summarise_orchestration(_metadata(*steps, verified=False))
    assert summary["progress"] == {
        "total": 3,
        "completed": 1,
        "blocked": 1,
        "failed": 1,
        "partial": True,
    }


def test_cancelled_step_is_unresolved_but_neither_blocked_nor_failed():
    steps = [
        {"step": {"step": 1}, "agent": "a"},
        {
            "step": {"step": 2},
            "agent": "",
            "cancelled": True,
            "error": "run cancelled",
        },
    ]
    summary = summarise_orchestration(_metadata(*steps, verified=False))
    assert summary["steps"][1]["cancelled"] is True
    assert summary["progress"] == {
        "total": 2,
        "completed": 1,
        "blocked": 0,
        "failed": 0,
        "partial": True,
        "cancelled": 1,
    }
    reason = unresolved_reason(summary)
    assert reason.startswith("step 2 cancelled")
    assert "blocked" not in reason
    assert "failed" not in reason
    assert any("step 2 was cancelled before it ran" in item for item in summary["limitations"])


def test_timeout_fallback_is_preserved_in_the_plain_recovery_summary():
    summary = summarise_orchestration(
        _metadata(
            {
                "step": {"step": 1},
                "agent": "a",
                "recovered": True,
                "recovery": {
                    "attempts": 2,
                    "recovered": True,
                    "timeout_fallback": {
                        "from": "qwen3.5:2b",
                        "to": "qwen3.5:9b",
                        "reason": "timeout before any tool call returned",
                    },
                },
            }
        )
    )
    recovery = summary["steps"][0]["recovery"]
    assert recovery["timeout_fallback"] == {
        "from": "qwen3.5:2b",
        "to": "qwen3.5:9b",
    }


def test_receipts_are_joined_by_task_id_from_the_ledger():
    from openjarvis.core.execution import LEDGER, operation_context
    from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus

    LEDGER.clear()
    try:
        with operation_context(task_id="summary-task", project="alpha"):
            from openjarvis.core.execution import record_operation

            record_operation(
                ToolResult(
                    tool_name="calculator",
                    content="42",
                    success=True,
                    verification=VerificationResult(
                        status=VerificationStatus.VERIFIED,
                        verifier="calculator.recompute",
                        evidence={"recomputed_value_matched": True},
                    ),
                ),
                params={"expression": "6*7"},
            )

        block = {
            "verified": True,
            "task_id": "summary-task",
            "project": "alpha",
            "steps": [{"step": {"step": 1}, "agent": "math"}],
            "needs_attention": [],
            "plan": {"source": "model", "steps": []},
        }
        summary = summarise_orchestration({"orchestration": block})
        # The caller-supplied VERIFIED claim has no receipt, so the tool call is
        # recorded as succeeded-but-unverified. The receipt still exists.
        assert summary["task_id"] == "summary-task"
        assert summary["project"] == "alpha"
        assert summary["receipts_summary"]["total"] == 1
        assert summary["receipts"][0]["type"] == "computation"
        assert summary["receipts"][0]["verification_status"] == "not_verified"
        assert summary["receipts"][0]["project"] == "alpha"
    finally:
        LEDGER.clear()


def test_task_without_receipts_adds_no_receipt_block():
    block = {
        "verified": True,
        "task_id": "no-such-task",
        "steps": [],
        "needs_attention": [],
        "plan": {"source": "model", "steps": []},
    }
    summary = summarise_orchestration({"orchestration": block})
    assert "receipts" not in summary


def test_measured_timings_and_step_latency_reach_every_surface():
    """Latency is exposed as measured numbers, bounded to the known stages."""
    block = {
        "verified": True,
        "steps": [
            {
                "step": {"step": 1, "goal": "work"},
                "agent": "native_react",
                "duration_ms": 12.3456,
            }
        ],
        "needs_attention": [],
        "plan": {"source": "model", "steps": []},
        "timings": {
            "plan_ms": 1.5,
            "steps_ms": 10.25,
            "synthesis_ms": 0.5,
            "total_ms": 12.25,
            "smuggled": 999,
        },
    }

    summary = summarise_orchestration({"orchestration": block})

    assert summary["timings"] == {
        "plan_ms": 1.5,
        "steps_ms": 10.25,
        "synthesis_ms": 0.5,
        "total_ms": 12.25,
    }
    assert summary["steps"][0]["duration_ms"] == 12.346


def test_malformed_timings_are_dropped_rather_than_trusted():
    block = {
        "verified": True,
        "steps": [],
        "needs_attention": [],
        "plan": {"source": "model", "steps": []},
        "timings": {"plan_ms": "fast", "total_ms": True},
    }

    summary = summarise_orchestration({"orchestration": block})

    assert "timings" not in summary
