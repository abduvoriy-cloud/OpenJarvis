"""Regression tests for streaming completed agent responses."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from openjarvis.agents._stubs import AgentResult  # noqa: E402
from openjarvis.core.events import EventBus  # noqa: E402
from openjarvis.core.types import (  # noqa: E402
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.server.models import ChatCompletionRequest  # noqa: E402
from openjarvis.server.stream_bridge import AgentStreamBridge  # noqa: E402


def _streamed_content(events: list[str]) -> str:
    """Join assistant content from OpenAI-compatible data chunks."""
    content = []
    for event in events:
        if not event.startswith("data: {"):
            continue
        payload = json.loads(event.removeprefix("data: ").strip())
        choices = payload.get("choices")
        if choices and choices[0]["delta"].get("content"):
            content.append(choices[0]["delta"]["content"])
    return "".join(content)


def test_stream_replays_grounded_agent_result_without_second_inference():
    from openjarvis.core.types import VerificationResult
    from openjarvis.core.verification import (
        _RECEIPT_ISSUER_CAPABILITY,
        _issue_verification_receipt,
    )

    grounded_content = "My name is Jarvis. The tool reports 72 degrees."
    verified_result = ToolResult(
        tool_name="weather",
        content="72 degrees",
        success=True,
        verification=VerificationResult(
            status=VerificationStatus.VERIFIED,
            verifier="read_back",
            evidence={
                "completed": True,
                "content_read_back_matched": True,
                "secret_count": 12345,
                "file_path_safe": True,
            },
        ),
    )
    # Only an executor-minted receipt can surface as "verified" through the
    # bridge; the ``verification`` field above is what a forgery would claim.
    verified_result.verification_receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="test-executor-stream-bridge",
        invocation_id="0000000000000001",
        tool_name="weather",
        tool_call_id="test-call",
        verification=verified_result.verification,
        trusted_verifier_id="read_back",
        execution_success=True,
    )
    assert verified_result.verification_receipt is not None

    agent = MagicMock()
    agent._model = "configured-model"
    agent.run.return_value = AgentResult(
        content=grounded_content,
        tool_results=[verified_result],
        metadata={"prompt_tokens": 10, "completion_tokens": 12, "total_tokens": 22},
    )

    async def ungrounded_replay(*args, **kwargs):
        raise AssertionError("stream_full must not run after agent.run")
        yield  # pragma: no cover

    agent._engine.stream_full = ungrounded_replay
    request = ChatCompletionRequest(
        model="requested-model",
        messages=[{"role": "user", "content": "Who are you, and what's outside?"}],
        stream=True,
    )
    bridge = AgentStreamBridge(agent, EventBus(), request.model, request)

    async def collect_events() -> list[str]:
        return [event async for event in bridge.stream()]

    events = asyncio.run(collect_events())

    assert _streamed_content(events) == grounded_content
    assert any(event.startswith("event: tool_results\n") for event in events)
    tool_results_event = next(
        event for event in events if event.startswith("event: tool_results\n")
    )
    tool_result = json.loads(tool_results_event.split("data: ", 1)[1])["results"][0]
    assert tool_result["success"] is True
    assert tool_result["output"] == "72 degrees"
    assert tool_result["verification"] == {
        "status": "verified",
        "verifier": "read_back",
        "evidence": {"completed": True, "content_read_back_matched": True},
    }
    assert "secret_count" not in tool_results_event
    assert "file_path_safe" not in tool_results_event
    agent.run.assert_called_once()
    assert agent._model == "configured-model"


def test_replay_delay_is_capped_so_long_answers_do_not_stall_the_stream(monkeypatch):
    """The replayed answer must not add unbounded latency after ``agent.run``.

    The agent has already finished when the bridge replays its content, so the
    per-word sleep is pure client wait. A flat 12 ms/word cost 7.2 s on a
    600-word answer and 18 s at 1500; the cap keeps the typewriter feel for
    short replies while bounding long ones.
    """
    answer = " ".join(f"w{i}" for i in range(600))
    agent = MagicMock()
    agent._model = "m"
    agent.run.return_value = AgentResult(
        content=answer,
        tool_results=[],
        metadata={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    )
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    bridge = AgentStreamBridge(agent, EventBus(), request.model, request)

    sleeps: list[float] = []
    real_sleep = asyncio.sleep

    async def record_sleep(delay, *args, **kwargs):
        sleeps.append(delay)
        return await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", record_sleep)

    async def collect() -> list[str]:
        return [event async for event in bridge.stream()]

    events = asyncio.run(collect())

    assert _streamed_content(events) == answer
    # 600 words previously slept 600 * 0.012 = 7.2 s (one sleep per word).
    assert sum(sleeps) <= 0.4, f"replay delay not capped: {sum(sleeps):.2f}s"
    assert max(sleeps) < 0.012


def test_short_answer_keeps_the_typewriter_cadence(monkeypatch):
    """Capping must not flatten short answers — they keep the 12 ms step."""
    answer = " ".join(f"w{i}" for i in range(10))
    agent = MagicMock()
    agent._model = "m"
    agent.run.return_value = AgentResult(
        content=answer,
        tool_results=[],
        metadata={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    )
    request = ChatCompletionRequest(
        model="m", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    bridge = AgentStreamBridge(agent, EventBus(), request.model, request)

    sleeps: list[float] = []
    real_sleep = asyncio.sleep

    async def record_sleep(delay, *args, **kwargs):
        sleeps.append(delay)
        return await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", record_sleep)

    async def collect() -> list[str]:
        return [event async for event in bridge.stream()]

    events = asyncio.run(collect())

    assert _streamed_content(events) == answer
    # One sleep between each pair of words: 9 for 10 words, all at 12 ms.
    assert len(sleeps) == len(answer.split(" ")) - 1
    assert all(abs(s - 0.012) < 1e-9 for s in sleeps)


def test_tool_call_start_serializes_arguments_for_sse_without_mutating_event():
    bridge = object.__new__(AgentStreamBridge)
    event_data = {
        "tool": "web_search",
        "arguments": {"query": "python"},
        "agent": "agent-1",
    }

    event = bridge._format_named_event("tool_call_start", event_data)
    payload = json.loads(event.split("data: ", 1)[1])

    assert payload["arguments"] == '{"query": "python"}'
    assert event_data["arguments"] == {"query": "python"}


def test_tool_call_start_preserves_already_serialized_arguments():
    bridge = object.__new__(AgentStreamBridge)

    event = bridge._format_named_event(
        "tool_call_start",
        {"tool": "web_search", "arguments": '{"query":"python"}'},
    )
    payload = json.loads(event.split("data: ", 1)[1])

    assert payload["arguments"] == '{"query":"python"}'


def test_stream_bridge_error_chunk_is_sanitized():
    marker = "RAW_STREAM_BRIDGE_MARKER /secret/path"
    agent = MagicMock()
    agent._model = "configured-model"
    agent.run.side_effect = RuntimeError(marker)
    request = ChatCompletionRequest(
        model="requested-model",
        messages=[{"role": "user", "content": "hi"}],
        stream=True,
    )
    bridge = AgentStreamBridge(
        agent=agent,
        bus=EventBus(),
        model="requested-model",
        request=request,
    )

    async def collect():
        return [event async for event in bridge.stream()]

    events = asyncio.run(collect())
    text = "".join(events)
    assert marker not in text
    assert "The request failed. Check the server logs for details." in text
    assert _streamed_content(events).startswith("Sorry, an error occurred:")
