"""Phase 4 E: one reduction, two surfaces, no second opinion.

The CLI and HTTP must not each decide what a run did. Both call
``summarise_orchestration``, and these tests pin that: the same agent metadata
produces byte-identical orchestration payloads, the server route is a thin
alias, and the terminal renderer shows the fields a script or a person needs
(task, project, progress, receipts, failures, errors, limitations) without ever
presenting executed work as verified.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.cli.ask import _format_orchestration
from openjarvis.core.execution import LEDGER, OperationReceipt, record_receipt
from openjarvis.orchestration.summary import summarise_orchestration
from openjarvis.server.routes import _orchestration_metadata

_METADATA = {
    "orchestration": {
        "task_id": "5f0c6a1d9e2b4c7a8d3e1f2a4b5c6d7e",
        "project": "alpha",
        "verified": False,
        "degraded": False,
        "needs_attention": [
            "step 2 blocked: depends on step 1, which dropped its tool: the "
            "answer it left is unverified prose, not a result to build on"
        ],
        "plan": {
            "source": "model",
            "notes": "planner fell back to one step per clause",
            "steps": [
                {"step": 1, "goal": "Read note.txt", "agent": "native_react", "kind": "general"},
                {
                    "step": 2,
                    "goal": "Quote it",
                    "agent": "native_react",
                    "kind": "general",
                    "depends_on": [1],
                },
            ],
        },
        "steps": [
            {
                "step": {"step": 1, "goal": "Read note.txt"},
                "agent": "native_react",
                "model": "qwen3.5:2b",
                "verified_tools": 0,
                "failed_tools": 1,
                "unverified_tools": 0,
                "recovered": True,
                "abandoned_tool": True,
                "blocked": False,
                "error": "",
                "tool_error": "",
                "prior_failure": "file_read: Access denied",
                "failure": {},
                "recovery": {
                    "attempts": 2,
                    "recovered": True,
                    "initial_failure": {
                        "category": "permission_denied",
                        "message": "file_read is not permitted here.",
                        "retry_safety": "unsafe",
                        "retryable": False,
                        "correlation_id": "5f0c6a1d9e2b4c7a8d3e1f2a4b5c6d7e/step1",
                    },
                },
                "correlation_id": "5f0c6a1d9e2b4c7a8d3e1f2a4b5c6d7e/step1",
                "memory": {"used": False},
            },
            {
                "step": {"step": 2, "goal": "Quote it"},
                "agent": "",
                "model": "",
                "verified_tools": 0,
                "failed_tools": 0,
                "unverified_tools": 0,
                "blocked": True,
                "error": (
                    "depends on step 1, which dropped its tool: the answer it "
                    "left is unverified prose, not a result to build on"
                ),
                "failure": {
                    "category": "dependency_failed",
                    "message": "depends on step 1",
                    "retryable": False,
                },
                "recovery": {},
                "correlation_id": "5f0c6a1d9e2b4c7a8d3e1f2a4b5c6d7e/step2",
            },
        ],
        "synthesis": {
            "checked": True,
            "consistent": False,
            "conflicts": ["178378"],
            "verified_values": ["178377"],
            "withheld": True,
        },
        "research_quality": {
            "checked": True,
            "usable": [
                {
                    "url": "https://www.britannica.com/topic/Berlin-Wall",
                    "status": "retrieved",
                    "host": "britannica.com",
                    "kind": "secondary",
                    "term_coverage": 1.0,
                    "matched_terms": ["berlin", "wall"],
                }
            ],
            "rejected": [
                {
                    "url": "https://recipes.example.com/cake",
                    "status": "retrieved",
                    "host": "recipes.example.com",
                    "kind": "unknown",
                    "term_coverage": 0.0,
                    "rejected": "mentions none of the question's terms (berlin, wall)",
                }
            ],
            "claims": [
                {
                    "claim": "The Berlin Wall fell on 9 November 1989.",
                    "verification": "supported",
                    "source_url": "https://www.britannica.com/topic/Berlin-Wall",
                    "passage_ref": "paragraph 2",
                    "term_coverage": 1.0,
                }
            ],
            "claim_status": {"supported": 1},
            "withheld_from_synthesis": ["Chocolate cake is best baked at 180 degrees."],
        },
        "unavailable_agents": {
            "opencode": "the `opencode` CLI is not on PATH",
            "advisors": "hybrid local+cloud bench harness; needs a cloud provider",
        },
    },
    "memory": {"used": False, "resolution": "global", "latency_ms": 0.01},
}

#: The run whose receipts the executor would have recorded in the ledger.
_TASK_ID = _METADATA["orchestration"]["task_id"]


@pytest.fixture(autouse=True)
def _receipts_in_the_ledger():
    """Record the run's receipts the way the executor does: in the ledger.

    ``summarise_orchestration`` reads receipts by ``task_id`` from the process
    ledger, never from a dict the agent attached to its own answer. A fixture
    that merely put a ``receipts`` list in the metadata would prove nothing, so
    these are real ``OperationReceipt`` objects recorded under the run's id.
    """
    for receipt in (
        OperationReceipt(
            contract_id="openjarvis.execution.v1",
            operation_id="op-parity-succeeded",
            parent_task_id=_TASK_ID,
            project="alpha",
            operation_type="read",
            requested_action="file_read note.txt",
            execution_status="succeeded",
            verification_status="verification_failed",
            verification_receipt_id="v-1",
            timestamp=1796995200.0,
            responsible="tool:file_read",
            tool_call_id="call-1",
            evidence=(("content_read_back_matched", False),),
        ),
        OperationReceipt(
            contract_id="openjarvis.execution.v1",
            operation_id="op-parity-blocked",
            parent_task_id=_TASK_ID,
            project="alpha",
            operation_type="step",
            requested_action="step 2",
            execution_status="blocked",
            verification_status="not_verified",
            verification_receipt_id="",
            timestamp=1796995201.0,
            responsible="coordinator",
            tool_call_id="",
            error="dependency did not succeed",
        ),
    ):
        record_receipt(receipt, ledger=LEDGER)
    yield


def test_the_server_route_is_the_shared_reduction_not_a_second_opinion():
    assert _orchestration_metadata(_METADATA) == summarise_orchestration(_METADATA)


def test_cli_json_and_http_payload_are_byte_identical():
    summary = summarise_orchestration(_METADATA)
    http_payload = _orchestration_metadata(_METADATA)
    assert json.dumps(summary, sort_keys=True) == json.dumps(http_payload, sort_keys=True)


def test_both_surfaces_carry_every_field_a_caller_needs():
    summary = summarise_orchestration(_METADATA)
    for key in (
        "task_id",
        "project",
        "plan",
        "progress",
        "steps",
        "receipts",
        "receipts_summary",
        "failures",
        "errors",
        "limitations",
    ):
        assert key in summary, key
    step = summary["steps"][0]
    for key in ("step", "agent", "blocked", "error", "failure", "recovery", "correlation_id"):
        assert key in step, key
    assert summary["receipts_summary"]["execution"] == {
        "succeeded": 1,
        "blocked": 1,
    }
    assert summary["receipts_summary"]["verification"] == {
        "verification_failed": 1,
        "not_verified": 1,
    }


def test_executed_work_is_never_rendered_as_verified():
    """The receipt says execution succeeded and verification failed; so must the text."""
    summary = summarise_orchestration(_METADATA)
    text = _format_orchestration(summary)

    assert "verification_failed" in text
    assert "Evidence: FAILED" in text
    assert "verified" not in text.split("Evidence:", 1)[1].splitlines()[0].lower()
    # A blocked step is not attributed to the specialist that never ran, and it
    # still names the dependency that stopped it.
    assert "2. unassigned (after step 1) — blocked:" in text
    assert "Recovered" not in text


def test_the_terminal_shows_identity_progress_receipts_failures_and_limitations():
    summary = summarise_orchestration(_METADATA)
    text = _format_orchestration(summary)

    assert f"Run {summary['task_id']} (project: alpha)" in text
    assert "Progress: 2 step(s) — 0 completed, 1 blocked, 1 failed (partial)" in text
    assert "Receipts: 2 operation receipt(s)" in text
    assert "execution blocked 1, succeeded 1" in text
    assert "verification not_verified 1, verification_failed 1" in text
    assert "Failures: permission_denied x1, dependency_failed x1" not in text
    assert "Failures: dependency_failed x1, permission_denied x1" in text
    assert "1 recovered" in text
    assert "Limitations:" in text
    assert "step 2 was not attempted" in text
    assert "1 source(s) did not address the question" in text


def test_the_terminal_names_the_recovered_failure_in_the_error_list():
    summary = summarise_orchestration(_METADATA)
    text = _format_orchestration(summary)

    assert "Errors:" in text
    assert "step 1: file_read is not permitted here. (recovered)" in text
    assert "step 2: depends on step 1" in text


def test_both_surfaces_agree_on_what_is_unresolved():
    from openjarvis.orchestration.summary import unresolved_reason

    summary = summarise_orchestration(_METADATA)
    reason = unresolved_reason(summary)
    # The earliest broken step is named, and its real failure (a tool call that
    # did not run) is what makes the later step blocked. Reporting the cause is
    # more useful than reporting the symptom.
    assert reason == "step 1 had 1 failed tool call(s)"
    assert summary["steps"][1]["blocked"] is True
    assert "dropped its tool" in summary["steps"][1]["error"]
    # The CLI turns this into a non-zero exit and the same sentence on stderr;
    # the server sends the identical summary. One reason, not two policies.
    assert _orchestration_metadata(_METADATA) == summary


def test_a_clean_run_still_shows_the_fields_without_warnings():
    metadata = {
        "orchestration": {
            "task_id": "abc",
            "project": "",
            "verified": True,
            "needs_attention": [],
            "plan": {"source": "model", "steps": [{"step": 1, "goal": "g", "agent": "a", "kind": "general"}]},
            "steps": [
                {
                    "step": {"step": 1},
                    "agent": "a",
                    "verified_tools": 1,
                    "failed_tools": 0,
                    "unverified_tools": 0,
                }
            ],
        }
    }
    summary = summarise_orchestration(metadata)
    assert summary["progress"] == {
        "total": 1,
        "completed": 1,
        "blocked": 0,
        "failed": 0,
        "partial": False,
    }
    text = _format_orchestration(summary)
    assert "Evidence: tool calls verified" in text
    assert "Limitations:" not in text
    assert "Failures:" not in text
    assert "Progress: 1 step(s) — 1 completed" in text
