"""Server exposure tests for the orchestration metadata block."""

from __future__ import annotations

import asyncio
import json

import pytest

from openjarvis.server.routes import _orchestration_metadata
from openjarvis.server.models import ChatCompletionResponse


def test_missing_block_is_none():
    assert _orchestration_metadata({}) is None
    assert _orchestration_metadata(None) is None
    assert _orchestration_metadata("nope") is None
    assert _orchestration_metadata({"orchestration": "bad"}) is None


def test_synthesis_conflict_is_exposed_to_the_client():
    metadata = {
        "orchestration": {
            "verified": True,
            "needs_attention": [],
            "plan": {"source": "model", "steps": []},
            "steps": [
                {
                    "step": {"step": 1},
                    "verified_tools": 2,
                    "failed_tools": 0,
                    "unverified_tools": 0,
                }
            ],
            "synthesis": {
                "checked": True,
                "consistent": False,
                "conflicts": ["14,208"],
                "verified_values": ["1776", "3552"],
                "withheld": True,
            },
        }
    }
    summary = _orchestration_metadata(metadata)

    assert summary["tool_evidence"] == "verified"
    assert summary["synthesis"] == {
        "consistent": False,
        "conflicts": ["14,208"],
        "verified_values": ["1776", "3552"],
        "withheld": True,
    }


def test_block_is_reduced_to_plain_summary():
    metadata = {
        "orchestration": {
            "verified": False,
            "needs_attention": ["step 2 failed"],
            "plan": {
                "source": "model",
                "steps": [
                    {"step": 1, "goal": "research", "agent": "native_react", "kind": "research", "acceptance": "internal"}
                ],
            },
            "steps": [
                {
                    "step": {"step": 1, "goal": "research"},
                    "agent": "native_react",
                    "model": "qwen3.5:2b",
                    "verified_tools": 2,
                    "failed_tools": 1,
                    "unverified_tools": 1,
                    "recovered": True,
                    "error": "boom",
                    "tool_error": "file_write: Access denied",
                    "routing": {"rejected": ["secret-internal"]},
                    "content": "long internal text",
                }
            ],
        }
    }
    summary = _orchestration_metadata(metadata)
    assert summary == {
        # "ok" = every step completed; evidence is graded separately because a
        # failed tool call still means the outcome was not proven.
        "ok": False,
        "tool_evidence": "failed",
        "verified_tools": 2,
        "failed_tools": 1,
        "unverified_tools": 1,
        "needs_attention": ["step 2 failed"],
        # Partial completion as numbers: one step, failed, so the run is
        # incomplete rather than merely unverified.
        "progress": {
            "total": 1,
            "completed": 0,
            "blocked": 0,
            "failed": 1,
            "partial": True,
        },
        "plan": {
            "source": "model",
            "steps": [
                {"step": 1, "goal": "research", "agent": "native_react", "kind": "research"}
            ],
        },
        "steps": [
            {
                "step": 1,
                "agent": "native_react",
                "model": "qwen3.5:2b",
                "verified_tools": 2,
                "failed_tools": 1,
                "unverified_tools": 1,
                "recovered": True,
                "blocked": False,
                "cancelled": False,
                "reassigned_from": "",
                "prior_failure": "",
                "abandoned_tool": False,
                "claimed_tools": [],
                "memory": {},
                "error": "boom",
                "tool_error": "file_write: Access denied",
                "failure": {},
                "recovery": {},
                "correlation_id": "",
            }
        ],
        "errors": [
            {
                "step": 1,
                "message": "boom",
                "category": "",
                "correlation_id": "",
            }
        ],
        "limitations": ["step 1 failed: boom"],
    }


def test_plain_chat_turn_reports_no_tool_evidence_not_verified():
    """A tool-free answer must not advertise verification it never obtained."""
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "needs_attention": [],
                "plan": {"source": "model", "steps": [{"step": 1, "goal": "g", "agent": "native_react", "kind": "general"}]},
                "steps": [{"step": {"step": 1}, "agent": "native_react", "model": "m"}],
            }
        }
    )
    assert summary["tool_evidence"] == "none"
    assert summary["verified_tools"] == 0
    assert summary["unverified_tools"] == 0


def test_failed_verification_outranks_unverified():
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "steps": [
                    {"step": {"step": 1}, "agent": "a", "verified_tools": 0, "failed_tools": 1, "unverified_tools": 3}
                ],
            }
        }
    )
    assert summary["tool_evidence"] == "failed"
    assert summary["ok"] is True  # steps completed...
    assert summary["failed_tools"] == 1  # ...but the evidence says failed


def test_all_verified_tools_grade_verified():
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "steps": [
                    {"step": {"step": 1}, "agent": "a", "verified_tools": 2, "failed_tools": 0, "unverified_tools": 0}
                ],
            }
        }
    )
    assert summary["tool_evidence"] == "verified"
    assert summary["ok"] is True


def test_degraded_flag_is_preserved():
    summary = _orchestration_metadata({"orchestration": {"verified": False, "degraded": True}})
    assert summary["degraded"] is True


def test_plan_note_explains_a_fallback():
    """``source: fallback`` alone cannot be told apart from a broken planner."""
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "plan": {
                    "source": "fallback",
                    "notes": "model did not return a valid plan; single-step plan",
                    "steps": [],
                },
            }
        }
    )
    assert summary["plan"]["source"] == "fallback"
    assert summary["plan"]["notes"].startswith("model did not return")


def test_plan_note_is_bounded():
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "plan": {"source": "fallback", "notes": "x" * 5000, "steps": []},
            }
        }
    )
    assert len(summary["plan"]["notes"]) == 200


def test_response_model_accepts_the_block():
    response = ChatCompletionResponse(
        model="qwen3.5:2b",
        orchestration={"ok": True, "needs_attention": [], "steps": []},
    )
    payload = response.model_dump()
    assert payload["orchestration"]["ok"] is True


def test_response_model_omits_block_by_default():
    payload = ChatCompletionResponse(model="m").model_dump()
    assert payload["orchestration"] is None


def _collect_stream(monkeypatch, response) -> list[dict]:
    """Run the SSE handler with *response* substituted and decode its payloads."""
    pytest.importorskip("fastapi")
    from openjarvis.server.models import ChatCompletionRequest, ChatMessage
    from openjarvis.server.routes import _handle_agent_stream

    monkeypatch.setattr(
        "openjarvis.server.routes._handle_agent",
        lambda *a, **k: response,
    )
    req = ChatCompletionRequest(
        model="test-model",
        messages=[ChatMessage(role="user", content="hi")],
        stream=True,
    )

    async def run() -> list[dict]:
        streaming = await _handle_agent_stream(object(), "test-model", req)
        payloads = []
        async for raw in streaming.body_iterator:
            for line in raw.splitlines():
                if not line.startswith("data: "):
                    continue
                data = line[len("data: "):]
                if data == "[DONE]":
                    continue
                payloads.append(json.loads(data))
        return payloads

    return asyncio.run(run())


def test_streaming_finish_chunk_carries_orchestration(monkeypatch):
    block = {
        "ok": True,
        "needs_attention": [],
        "plan": {"source": "model", "steps": [{"step": 1, "goal": "g", "agent": "native_react", "kind": "general"}]},
        "steps": [
            {
                "step": 1,
                "agent": "native_react",
                "model": "qwen3.5:2b",
                "verified_tools": 0,
                "failed_tools": 0,
                "unverified_tools": 0,
                "recovered": False,
                "error": "",
            }
        ],
    }
    response = ChatCompletionResponse(model="test-model", orchestration=block)
    payloads = _collect_stream(monkeypatch, response)
    carriers = [p for p in payloads if "orchestration" in p]
    assert carriers, "the streamed URL is what the GUI uses; it dropped the block"
    assert carriers[0]["choices"][0]["finish_reason"] == "stop"
    assert carriers[0]["orchestration"]["plan"]["source"] == "model"


def test_streaming_without_orchestration_omits_the_key(monkeypatch):
    response = ChatCompletionResponse(model="test-model")
    payloads = _collect_stream(monkeypatch, response)
    assert not [p for p in payloads if "orchestration" in p]

def test_blocked_and_reassigned_steps_are_surfaced():
    """A blocked step never ran; a reassigned step changed owner.

    Both facts change how the run should be read, so the client must receive
    them instead of a generic failure line.
    """
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": False,
                "steps": [
                    {
                        "step": {"step": 1},
                        "agent": "reassign_good",
                        "reassigned_from": "reassign_bad",
                        "recovered": True,
                    },
                    {
                        "step": {"step": 2},
                        "agent": "",
                        "blocked": True,
                        "error": "depends on step 1, which did not succeed",
                    },
                ],
            }
        }
    )
    steps = summary["steps"]
    assert steps[0]["reassigned_from"] == "reassign_bad"
    assert steps[0]["blocked"] is False
    assert steps[1]["blocked"] is True
    assert "depends on step 1" in steps[1]["error"]


def test_abandoned_tool_recovery_is_surfaced_to_the_client():
    """`recovered: true` alone made an abandoned tool look like a repair."""
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "steps": [
                    {
                        "step": {"step": 1},
                        "agent": "simple",
                        "recovered": True,
                        "abandoned_tool": True,
                        "prior_failure": "calculator: Unknown tool: calculator",
                    }
                ],
            }
        }
    )
    step = summary["steps"][0]
    assert step["abandoned_tool"] is True
    assert "Unknown tool" in step["prior_failure"]


def test_prior_failure_is_bounded():
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "steps": [{"step": {"step": 1}, "agent": "a", "prior_failure": "x" * 5000}],
            }
        }
    )
    assert len(summary["steps"][0]["prior_failure"]) == 200


def test_parallel_groups_and_conflicts_are_surfaced_and_bounded():
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": False,
                "parallel_groups": [[1, 2], [3], ["x"], [4, 5, 6]],
                "conflicts": ["/tmp/report.md: step 1 wrote 10 bytes, step 2 wrote 999 bytes"],
            }
        }
    )
    # A single-step group is not concurrency, so it is dropped.
    assert summary["parallel_groups"] == [[1, 2], [4, 5, 6]]
    assert "/tmp/report.md" in summary["conflicts"][0]


def test_parallel_groups_are_absent_when_the_run_was_serial():
    summary = _orchestration_metadata({"orchestration": {"verified": True, "parallel_groups": []}})
    assert "parallel_groups" not in summary
    assert "conflicts" not in summary


def test_a_score_filtered_recall_is_visible_not_indistinguishable_from_a_miss():
    """A positive `context_min_score` can remove everything; say so.

    Otherwise the X-Ray shows an unused memory row for both "nothing matched" and
    "everything matched but was below your threshold" - two different problems.
    """
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "steps": [
                    {
                        "step": {"step": 1},
                        "memory": {"used": False, "dropped": 2, "query": "turn"},
                    }
                ],
            }
        }
    )
    assert summary["steps"][0]["memory"] == {
        "used": False,
        "query": "turn",
        "dropped": 2,
    }


def test_a_budget_truncated_recall_is_visible_not_indistinguishable_from_a_miss():
    """Capacity is not relevance: a trimmed recall must say so.

    Two matches and a budget that fits one otherwise reports "1 document" with
    no hint that a second existed, and an evicted fact is invisible entirely.
    """
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "steps": [
                    {
                        "step": {"step": 1},
                        "memory": {
                            "used": True,
                            "results": 1,
                            "dropped_by_budget": 2,
                            "facts_dropped": 1,
                        },
                    }
                ],
            }
        }
    )
    assert summary["steps"][0]["memory"] == {
        "used": True,
        "results": 1,
        "dropped_by_budget": 2,
        "facts_dropped": 1,
    }


def test_claimed_tools_are_exposed_and_bounded():
    """A tool the prose names but never ran must reach the X-Ray, bounded."""
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "steps": [
                    {
                        "step": {"step": 1},
                        "claimed_tools": [f"tool{i}" for i in range(20)] + [None, 7],
                    }
                ],
            }
        }
    )
    assert summary["steps"][0]["claimed_tools"] == [f"tool{i}" for i in range(5)]


def test_unavailable_agents_are_exposed_with_their_reason():
    """Withholding an agent is only honest if the user can see why."""
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "unavailable_agents": {"minions": "needs a cloud provider"},
            }
        }
    )
    assert summary["unavailable_agents"] == [
        {"agent": "minions", "reason": "needs a cloud provider"}
    ]


def test_unavailable_agents_are_bounded_and_optional():
    assert "unavailable_agents" not in _orchestration_metadata(
        {"orchestration": {"verified": True}}
    )
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "unavailable_agents": {f"a{i:02d}": "r" * 500 for i in range(20)},
            }
        }
    )
    assert len(summary["unavailable_agents"]) == 8
    assert len(summary["unavailable_agents"][0]["reason"]) == 120
    # The cap must keep the same agents every call, otherwise the "why" changes
    # turn to turn for no reason.
    assert [row["agent"] for row in summary["unavailable_agents"]] == [
        f"a{i:02d}" for i in range(8)
    ]


def test_needs_attention_is_bounded():
    """A prose tool name can put a paragraph into ``needs_attention``.

    The UI renders these verbatim, so one runaway entry could fill the footer.
    """
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": False,
                "needs_attention": ["x" * 5000] * 20,
            }
        }
    )
    assert len(summary["needs_attention"]) == 8
    assert all(len(item) <= 300 for item in summary["needs_attention"])


def test_a_prose_tool_name_is_truncated_in_tool_results():
    """``tool_name`` is a display field; it must stay a plausible length."""
    from openjarvis.core.types import ToolResult
    from openjarvis.server.routes import _serialize_tool_results

    prose = "skill_calculator(expression=\"4821*37\")` or just the name if it is " * 5
    serialized = _serialize_tool_results(
        [ToolResult(tool_name=prose, content="Unknown tool", success=False)]
    )

    assert len(serialized[0].tool_name) == 80
    assert serialized[0].success is False


def test_a_step_that_dropped_its_tool_withholds_the_verified_grade():
    """Live, a 2-step run graded "verified" although one step was prose.

    The calculator receipt came from the other step, so counting tool calls alone
    missed the unproven step entirely.
    """
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "verified": True,
                "steps": [
                    {
                        "step": {"step": 1},
                        "agent": "simple",
                        "verified_tools": 0,
                        "recovered": True,
                        "abandoned_tool": True,
                    },
                    {
                        "step": {"step": 2},
                        "agent": "native_react",
                        "verified_tools": 2,
                    },
                ],
            }
        }
    )
    assert summary["tool_evidence"] == "unverified"
    assert summary["abandoned_steps"] == 1
    # The receipt that *did* exist is still reported truthfully.
    assert summary["verified_tools"] == 2


def test_a_failed_tool_outranks_an_abandoned_one():
    summary = _orchestration_metadata(
        {
            "orchestration": {
                "steps": [
                    {"step": {"step": 1}, "abandoned_tool": True},
                    {"step": {"step": 2}, "failed_tools": 1},
                ]
            }
        }
    )
    assert summary["tool_evidence"] == "failed"
    assert summary["abandoned_steps"] == 1


def test_no_abandoned_key_when_every_step_kept_its_tool():
    summary = _orchestration_metadata(
        {"orchestration": {"steps": [{"step": {"step": 1}, "verified_tools": 1}]}}
    )
    assert summary["tool_evidence"] == "verified"
    assert "abandoned_steps" not in summary
