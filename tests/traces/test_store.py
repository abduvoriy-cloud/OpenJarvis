"""Tests for the trace SQLite store."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import StepType, Trace, TraceStep, VerificationStatus
from openjarvis.traces.store import TraceStore


def _minted_snapshot(claim, success):
    """Mint genuine trusted metadata through the real receipt issuer.

    The store only accepts issuer-minted evidence (RK-29 / T-24). A fixture
    built from a dict would exercise the forgeable path the product now
    rejects, so it would not describe a genuine outcome.
    """
    from openjarvis.core.verification import (
        _RECEIPT_ISSUER_CAPABILITY,
        _issue_verification_receipt,
        issue_verification_evidence_snapshot,
    )

    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="store-suite",
        invocation_id="0000000000000abc",
        tool_name="file_write",
        tool_call_id="c-store",
        verification=claim,
        trusted_verifier_id=claim["verifier"],
        execution_success=success,
    )
    snapshot = issue_verification_evidence_snapshot(receipt)
    assert snapshot is not None, "fixture failed to mint a genuine outcome"
    return snapshot


def _make_trace(
    query: str = "test query",
    agent: str = "orchestrator",
    model: str = "qwen3:8b",
    engine: str = "ollama",
    outcome: str | None = None,
    feedback: float | None = None,
    num_steps: int = 2,
) -> Trace:
    """Helper to create a trace with steps."""
    now = time.time()
    steps = []
    for i in range(num_steps):
        steps.append(
            TraceStep(
                step_type=StepType.GENERATE if i % 2 == 0 else StepType.TOOL_CALL,
                timestamp=now + i * 0.1,
                duration_seconds=0.1 * (i + 1),
                input={"model": model} if i % 2 == 0 else {"tool": "calculator"},
                output={"tokens": 50} if i % 2 == 0 else {"success": True},
            )
        )
    trace = Trace(
        query=query,
        agent=agent,
        model=model,
        engine=engine,
        result="test result",
        outcome=outcome,
        feedback=feedback,
        started_at=now,
        ended_at=now + 1.0,
        total_tokens=100,
        total_latency_seconds=1.0,
        steps=steps,
    )
    return trace


class TestTraceStore:
    def test_creates_tables(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        assert store.count() == 0
        store.close()

    def test_expands_user_in_db_path(
        self,
        tmp_path: Path,
        monkeypatch,
    ) -> None:
        home = tmp_path / "home"
        cwd = tmp_path / "cwd"
        cwd.mkdir()
        # Path.expanduser reads HOME on POSIX and USERPROFILE on Windows.
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.chdir(cwd)

        store = TraceStore("~/.openjarvis/traces.db")
        store.close()

        assert (home / ".openjarvis" / "traces.db").exists()
        assert not (cwd / "~").exists()

    def test_save_and_get(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace()
        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        assert retrieved.trace_id == trace.trace_id
        assert retrieved.query == "test query"
        assert retrieved.model == "qwen3:8b"
        assert retrieved.engine == "ollama"
        assert len(retrieved.steps) == 2
        assert retrieved.steps[0].step_type == StepType.GENERATE
        assert retrieved.steps[1].step_type == StepType.TOOL_CALL
        store.close()

    def test_get_nonexistent(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        assert store.get("nonexistent") is None
        store.close()

    def test_count(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        store.save(_make_trace(query="q1"))
        store.save(_make_trace(query="q2"))
        store.save(_make_trace(query="q3"))
        assert store.count() == 3
        store.close()

    def test_concurrent_saves_are_serialized(self, tmp_path: Path) -> None:
        """Concurrent trace writes must not be lost on the shared connection."""
        from concurrent.futures import ThreadPoolExecutor

        store = TraceStore(tmp_path / "test.db")
        traces = []
        for i in range(64):
            trace = _make_trace(query=f"q{i}")
            trace.trace_id = f"trace-{i}"
            traces.append(trace)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(store.save, trace) for trace in traces]
            for future in futures:
                future.result()

        assert store.count() == len(traces)
        store.close()

    def test_list_traces_no_filter(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        store.save(_make_trace(query="q1"))
        store.save(_make_trace(query="q2"))
        traces = store.list_traces()
        assert len(traces) == 2
        store.close()

    def test_list_traces_filter_agent(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        store.save(_make_trace(agent="simple"))
        store.save(_make_trace(agent="orchestrator"))
        store.save(_make_trace(agent="simple"))
        traces = store.list_traces(agent="simple")
        assert len(traces) == 2
        assert all(t.agent == "simple" for t in traces)
        store.close()

    def test_list_traces_filter_model(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        store.save(_make_trace(model="qwen3:8b"))
        store.save(_make_trace(model="llama3:70b"))
        traces = store.list_traces(model="llama3:70b")
        assert len(traces) == 1
        assert traces[0].model == "llama3:70b"
        store.close()

    def test_list_traces_filter_outcome(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        store.save(_make_trace(outcome="success"))
        store.save(_make_trace(outcome="failure"))
        store.save(_make_trace(outcome="success"))
        traces = store.list_traces(outcome="success")
        assert len(traces) == 2
        store.close()

    def test_list_traces_time_range(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        now = time.time()
        t1 = _make_trace(query="old")
        t1.started_at = now - 3600  # 1 hour ago
        t2 = _make_trace(query="recent")
        t2.started_at = now
        store.save(t1)
        store.save(t2)
        traces = store.list_traces(since=now - 60)
        assert len(traces) == 1
        assert traces[0].query == "recent"
        store.close()

    def test_list_traces_limit(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        for i in range(10):
            store.save(_make_trace(query=f"q{i}"))
        traces = store.list_traces(limit=3)
        assert len(traces) == 3
        store.close()

    def test_bus_subscription(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        bus = EventBus()
        store.subscribe_to_bus(bus)

        trace = _make_trace()
        bus.publish(EventType.TRACE_COMPLETE, {"trace": trace})

        assert store.count() == 1
        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        assert retrieved.query == trace.query
        store.close()

    def test_step_data_roundtrip(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=3)
        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        assert len(retrieved.steps) == 3
        for orig, retr in zip(trace.steps, retrieved.steps):
            assert orig.step_type == retr.step_type
            assert orig.input == retr.input
            assert orig.output == retr.output
        store.close()

    def test_tool_payloads_are_removed_from_all_saved_trace_paths(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        secret_argument = "sk-test-api-key-987654321"
        secret_output = "private-tool-output-987654321"
        trace.query = f"write this key: {secret_argument}"
        trace.result = f"Tool returned {secret_output}"
        trace.messages = [
            {"role": "tool", "content": secret_output},
            {"role": "assistant", "tool_calls": [{"arguments": secret_argument}]},
        ]
        trace.metadata = {"raw_tool_data": secret_output}
        trace.steps[0].output = {
            "content": f"Calling with {secret_argument}",
            "tool_calls": [{"arguments": secret_argument}],
            "tool_results": [secret_output],
            "tokens": 10,
        }
        tool_step.input = {
            "tool": "file_write",
            "arguments": {"api_key": secret_argument},
        }
        tool_step.output = {
            "success": True,
            "result": secret_output,
        }

        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        assert retrieved.trace_id == trace.trace_id
        assert retrieved.started_at == trace.started_at
        assert retrieved.query == "write this key: [redacted]"
        assert retrieved.result == "Tool returned [redacted]"
        assert retrieved.messages == []
        assert retrieved.metadata == {"raw_tool_data": "[redacted]"}
        saved_tool_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert saved_tool_step.input == {"tool": "file_write"}
        assert saved_tool_step.output == {"success": True}
        assert saved_tool_step.metadata["verification"]["status"] == (
            VerificationStatus.NOT_VERIFIED.value
        )

        raw_rows = store._conn.execute(
            "SELECT query, result, metadata, messages FROM traces "
            "UNION ALL SELECT input, output, metadata, '' FROM trace_steps"
        ).fetchall()
        serialized = repr(raw_rows)
        assert secret_argument not in serialized
        assert secret_output not in serialized
        store.close()

    def test_tool_messages_are_scrubbed_without_tool_steps(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=1)
        secret_argument = "tool-argument-secret-7654321"
        secret_output = "tool-output-secret-7654321"
        trace.result = f"Final: {secret_output}"
        trace.messages = [
            {
                "role": "assistant",
                "tool_calls": [{"arguments": secret_argument}],
            },
            {"role": "tool", "content": secret_output},
        ]
        trace.steps[0].output.update(
            {
                "tool_calls": [{"arguments": secret_argument}],
                "tool_results": [secret_output],
            }
        )

        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        assert retrieved.messages == []
        assert retrieved.result == "Final: [redacted]"
        assert "tool_calls" not in retrieved.steps[0].output
        assert "tool_results" not in retrieved.steps[0].output
        assert secret_argument not in repr(retrieved)
        assert secret_output not in repr(retrieved)
        store.close()

    def test_legacy_tool_payloads_are_scrubbed_without_losing_trace(
        self,
        tmp_path: Path,
    ) -> None:
        db_path = tmp_path / "legacy.db"
        store = TraceStore(db_path)
        trace = _make_trace(num_steps=2)
        store.save(trace)
        secret_argument = "legacy-secret-argument-98765"
        secret_output = "legacy-private-output-98765"
        store._conn.execute(
            "UPDATE traces SET result = ?, metadata = ?, messages = ? "
            "WHERE trace_id = ?",
            (
                f"result: {secret_output}",
                json.dumps({"secret": secret_output}),
                json.dumps([{"role": "tool", "content": secret_output}]),
                trace.trace_id,
            ),
        )
        store._conn.execute(
            "UPDATE trace_steps SET input = ?, output = ?, metadata = ? "
            "WHERE trace_id = ? AND step_type = ?",
            (
                json.dumps(
                    {"tool": "file_write", "arguments": secret_argument}
                ),
                json.dumps({"success": True, "result": secret_output}),
                json.dumps(
                    {
                        "verification": {
                            "status": VerificationStatus.VERIFIED.value,
                            "verifier": "file_write.read_back",
                            "evidence": {"content_read_back_matched": True},
                            "_trace_provenance": "trace_collector_v1",
                        }
                    }
                ),
                trace.trace_id,
                StepType.TOOL_CALL.value,
            ),
        )
        store._conn.commit()
        store.close()

        reopened = TraceStore(db_path)
        retrieved = reopened.get(trace.trace_id)
        assert retrieved is not None
        assert retrieved.trace_id == trace.trace_id
        assert retrieved.result == "result: [redacted]"
        assert retrieved.metadata == {"secret": "[redacted]"}
        assert retrieved.messages == []
        tool_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert tool_step.input == {"tool": "file_write"}
        assert tool_step.output == {"success": True}
        assert tool_step.metadata["verification"]["status"] == (
            VerificationStatus.NOT_VERIFIED.value
        )
        assert tool_step.metadata["verification"]["evidence"] == {}
        rows = reopened._conn.execute(
            "SELECT query, result, metadata, messages FROM traces "
            "UNION ALL SELECT input, output, metadata, '' FROM trace_steps"
        ).fetchall()
        serialized = repr(rows)
        assert secret_argument not in serialized
        assert secret_output not in serialized
        assert reopened.count() == 1
        reopened.close()

    def test_malformed_legacy_tool_record_loads_fail_closed(
        self,
        tmp_path: Path,
    ) -> None:
        db_path = tmp_path / "malformed.db"
        store = TraceStore(db_path)
        trace = _make_trace(num_steps=2)
        store.save(trace)
        store._conn.execute(
            "UPDATE trace_steps SET input = '{', output = '{', metadata = '{' "
            "WHERE trace_id = ? AND step_type = ?",
            (trace.trace_id, StepType.TOOL_CALL.value),
        )
        store._conn.commit()
        store.close()

        reopened = TraceStore(db_path)
        loaded = reopened.get(trace.trace_id)
        assert loaded is not None
        tool_step = next(
            s for s in loaded.steps if s.step_type == StepType.TOOL_CALL
        )
        assert tool_step.input == {"tool": ""}
        assert tool_step.output == {"success": False}
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        assert reopened.count() == 1
        reopened.close()

    def test_legacy_tool_messages_without_tool_steps_are_scrubbed(
        self,
        tmp_path: Path,
    ) -> None:
        db_path = tmp_path / "legacy-messages.db"
        store = TraceStore(db_path)
        trace = _make_trace(num_steps=1)
        secret_argument = "legacy-message-argument-12345"
        secret_output = "legacy-message-output-12345"
        store.save(trace)
        store._conn.execute(
            "UPDATE traces SET result = ?, messages = ? WHERE trace_id = ?",
            (
                f"result: {secret_output}",
                json.dumps(
                    [
                        {
                            "role": "assistant",
                            "tool_calls": [{"arguments": secret_argument}],
                        },
                        {"role": "tool", "content": secret_output},
                    ]
                ),
                trace.trace_id,
            ),
        )
        store._conn.execute(
            "UPDATE trace_steps SET output = ? WHERE trace_id = ?",
            (
                json.dumps(
                    {
                        "content": f"tool args {secret_argument}",
                        "tool_calls": [{"arguments": secret_argument}],
                        "tool_results": [secret_output],
                    }
                ),
                trace.trace_id,
            ),
        )
        store._conn.commit()
        store.close()

        reopened = TraceStore(db_path)
        loaded = reopened.get(trace.trace_id)
        assert loaded is not None
        assert loaded.messages == []
        assert loaded.result == "result: [redacted]"
        assert "tool_calls" not in loaded.steps[0].output
        assert "tool_results" not in loaded.steps[0].output
        serialized = repr(
            reopened._conn.execute(
                "SELECT result, messages FROM traces "
                "UNION ALL SELECT input, output FROM trace_steps"
            ).fetchall()
        )
        assert secret_argument not in serialized
        assert secret_output not in serialized
        reopened.close()

    def test_legacy_tool_step_loads_as_not_verified(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        store.save(trace)
        store._conn.execute(
            "UPDATE trace_steps SET metadata = '{}' "
            "WHERE trace_id = ? AND step_type = ?",
            (trace.trace_id, StepType.TOOL_CALL.value),
        )
        store._conn.commit()

        retrieved = store.get(trace.trace_id)

        assert retrieved is not None
        tool_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        store.close()

    def test_save_filters_invalid_verification_metadata(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        tool_step.metadata["verification"] = {
            "status": VerificationStatus.VERIFIED.value,
            "evidence": {"secret": "PRIVATE_EVIDENCE"},
        }

        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        saved_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert saved_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        assert "PRIVATE_EVIDENCE" not in repr(saved_step.metadata["verification"])
        store.close()

    def test_direct_verified_trace_requires_collector_provenance(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        tool_step.metadata["verification"] = {
            "status": VerificationStatus.VERIFIED.value,
            "evidence": {"completed": True},
        }

        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        saved_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert saved_step.output["success"] is True
        assert saved_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        store.close()

    def test_direct_verified_trace_with_verifier_still_requires_provenance(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        tool_step.metadata["verification"] = {
            "status": VerificationStatus.VERIFIED.value,
            "verifier": "untrusted.claim",
            "evidence": {"content_read_back_matched": True},
            "_trace_provenance": "trace_collector_v1",
        }

        store.save(trace)

        raw_metadata = store._conn.execute(
            "SELECT metadata FROM trace_steps WHERE trace_id = ? AND step_type = ?",
            (trace.trace_id, StepType.TOOL_CALL.value),
        ).fetchone()
        assert raw_metadata is not None
        assert "_trace_provenance" not in json.loads(raw_metadata[0])["verification"]
        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        saved_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert saved_step.metadata["verification"]["status"] == (
            VerificationStatus.NOT_VERIFIED.value
        )
        assert "verifier" not in saved_step.metadata["verification"]
        store.close()

    def test_not_verified_is_not_upgraded_by_affirmative_evidence(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        tool_step = next(s for s in trace.steps if s.step_type == StepType.TOOL_CALL)
        tool_step.metadata["verification"] = {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "verifier": "untrusted.claim",
            "evidence": {"content_read_back_matched": True},
        }

        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        saved_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert saved_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        store.close()

    def test_get_rejects_verified_metadata_without_provenance_marker(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        store.save(trace)
        metadata = {
            "verification": {
                "status": VerificationStatus.VERIFIED.value,
                "evidence": {"content_read_back_matched": True},
            }
        }
        store._conn.execute(
            "UPDATE trace_steps SET metadata = ? "
            "WHERE trace_id = ? AND step_type = ?",
            (
                json.dumps(metadata),
                trace.trace_id,
                StepType.TOOL_CALL.value,
            ),
        )
        store._conn.commit()

        retrieved = store.get(trace.trace_id)

        assert retrieved is not None
        tool_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {"content_read_back_matched": True},
        }
        store.close()

    def test_get_downgrades_verified_metadata_with_plaintext_provenance(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        store.save(trace)
        metadata = {
            "verification": {
                "status": VerificationStatus.VERIFIED.value,
                "evidence": {"content_read_back_matched": True},
                "_trace_provenance": "trace_collector_v1",
            }
        }
        store._conn.execute(
            "UPDATE trace_steps SET metadata = ? "
            "WHERE trace_id = ? AND step_type = ?",
            (
                json.dumps(metadata),
                trace.trace_id,
                StepType.TOOL_CALL.value,
            ),
        )
        store._conn.commit()

        retrieved = store.get(trace.trace_id)

        assert retrieved is not None
        tool_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert tool_step.output["success"] is True
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {"content_read_back_matched": True},
        }
        assert "_trace_provenance" not in repr(tool_step.metadata)
        store.close()

    def test_get_rejects_invalid_verification_provenance_marker(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        store.save(trace)
        metadata = {
            "verification": {
                "status": VerificationStatus.VERIFIED.value,
                "evidence": {"content_read_back_matched": True},
                "_trace_provenance": "invalid",
            }
        }
        store._conn.execute(
            "UPDATE trace_steps SET metadata = ? "
            "WHERE trace_id = ? AND step_type = ?",
            (
                json.dumps(metadata),
                trace.trace_id,
                StepType.TOOL_CALL.value,
            ),
        )
        store._conn.commit()

        retrieved = store.get(trace.trace_id)

        assert retrieved is not None
        tool_step = next(
            s for s in retrieved.steps if s.step_type == StepType.TOOL_CALL
        )
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {"content_read_back_matched": True},
        }
        assert "_trace_provenance" not in tool_step.metadata["verification"]
        store.close()

    def test_get_fails_closed_for_deep_malformed_json(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=2)
        store.save(trace)
        malformed_metadata = "[" * 5000 + "0" + "]" * 5000
        store._conn.execute(
            "UPDATE trace_steps SET metadata = ? "
            "WHERE trace_id = ? AND step_type = ?",
            (
                malformed_metadata,
                trace.trace_id,
                StepType.TOOL_CALL.value,
            ),
        )
        store._conn.commit()

        retrieved = store.get(trace.trace_id)

        assert retrieved is not None
        tool_step = next(
            step for step in retrieved.steps if step.step_type == StepType.TOOL_CALL
        )
        assert tool_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {},
        }
        store.close()

    def test_signed_verification_cannot_be_replayed_to_another_trace(
        self,
        tmp_path: Path,
    ) -> None:
        store = TraceStore(tmp_path / "test.db")
        first = _make_trace(num_steps=2)
        first.trace_id = "first-trace"
        first_tool_step = next(
            step for step in first.steps if step.step_type == StepType.TOOL_CALL
        )
        first_tool_step.input = {"tool": "file_write"}
        first_tool_step.output = {"success": True}
        first_tool_step.metadata = {
            "verification": _minted_snapshot(
                {
                    "status": VerificationStatus.VERIFIED.value,
                    "verifier": "file_write.read_back",
                    "evidence": {"content_read_back_matched": True},
                },
                True,
            )
        }
        store.save(first)

        signed_metadata = store._conn.execute(
            "SELECT metadata FROM trace_steps WHERE trace_id = ? AND step_type = ?",
            ("first-trace", StepType.TOOL_CALL.value),
        ).fetchone()
        assert signed_metadata is not None
        signed_verification = json.loads(signed_metadata[0])["verification"]

        second = _make_trace(num_steps=2)
        second.trace_id = "second-trace"
        second_tool_step = next(
            step for step in second.steps if step.step_type == StepType.TOOL_CALL
        )
        second_tool_step.input = {"tool": "file_write"}
        second_tool_step.output = {"success": True}
        store.save(second)

        second_metadata = store._conn.execute(
            "SELECT metadata FROM trace_steps WHERE trace_id = ? AND step_type = ?",
            ("second-trace", StepType.TOOL_CALL.value),
        ).fetchone()
        assert second_metadata is not None
        metadata = json.loads(second_metadata[0])
        metadata["verification"] = signed_verification
        store._conn.execute(
            "UPDATE trace_steps SET metadata = ? "
            "WHERE trace_id = ? AND step_type = ?",
            (
                json.dumps(metadata),
                "second-trace",
                StepType.TOOL_CALL.value,
            ),
        )
        store._conn.commit()

        retrieved = store.get("second-trace")
        assert retrieved is not None
        retrieved_step = next(
            step for step in retrieved.steps if step.step_type == StepType.TOOL_CALL
        )
        assert retrieved_step.metadata["verification"] == {
            "status": VerificationStatus.NOT_VERIFIED.value,
            "evidence": {"content_read_back_matched": True},
        }
        store.close()

    def test_close_and_reopen(self, tmp_path: Path) -> None:
        db_path = tmp_path / "test.db"
        store = TraceStore(db_path)
        store.save(_make_trace())
        store.close()

        store2 = TraceStore(db_path)
        assert store2.count() == 1
        store2.close()

    def test_metadata_roundtrip(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace()
        trace.metadata = {"key": "value", "nested": [1, 2, 3]}
        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        assert retrieved.metadata["key"] == "value"
        assert retrieved.metadata["nested"] == [1, 2, 3]
        store.close()

    def test_failed_step_write_rolls_back_the_whole_trace(
        self, tmp_path: Path
    ) -> None:
        """A save that fails partway must not leave a partial trace behind.

        Without a transaction boundary the header and the steps written before
        the failure stayed committed, so the database held a trace that looked
        complete but had lost steps — and the connection stayed mid-transaction.
        """
        db_path = tmp_path / "test.db"
        store = TraceStore(db_path)
        now = time.time()
        trace = Trace(
            trace_id="partial-trace",
            query="q",
            agent="a",
            model="m",
            engine="e",
            steps=[
                TraceStep(
                    step_type=StepType.GENERATE, timestamp=now, output={"ok": True}
                ),
                # A set is not JSON-serialisable: the second step raises.
                TraceStep(
                    step_type=StepType.GENERATE, timestamp=now, output={"bad": {1, 2}}
                ),
            ],
        )

        with pytest.raises(TypeError):
            store.save(trace)

        assert store.get("partial-trace") is None
        step_rows = store._conn.execute(
            "SELECT COUNT(*) FROM trace_steps WHERE trace_id = ?",
            ("partial-trace",),
        ).fetchone()[0]
        assert step_rows == 0
        assert store._conn.in_transaction is False
        store.close()

    def test_foreign_keys_are_enforced(self, tmp_path: Path) -> None:
        """The declared step->trace FK must actually be enforced.

        SQLite ignores FOREIGN KEY constraints unless the per-connection
        pragma is enabled, so the schema alone silently permitted orphan steps.
        """
        import sqlite3

        store = TraceStore(tmp_path / "test.db")
        assert store._conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1

        with pytest.raises(sqlite3.IntegrityError):
            store._conn.execute(
                "INSERT INTO trace_steps (trace_id, step_index, step_type) "
                "VALUES ('no-such-trace', 0, 'generate')"
            )
        store._conn.rollback()
        store.close()

    def test_bytes_in_step_output_saved_as_base64(self, tmp_path: Path) -> None:
        # Binary values in non-tool step output are stored as base64 text.
        # Tool-call payloads are intentionally scrubbed by the privacy filter.
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace(num_steps=1)
        trace.steps[0].output = {
            "signature": b"\x01\x02sig",
            "nested": {"blob": bytearray(b"\x03")},
        }
        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        output = retrieved.steps[0].output
        assert output["signature"] == "AQJzaWc="
        assert output["nested"]["blob"] == "Aw=="
        store.close()

    def test_bytes_in_metadata_and_messages(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        # Avoid a TOOL_CALL step: tool-bearing traces are privacy-scrubbed and
        # their alternate message copies are intentionally dropped.
        trace = _make_trace(num_steps=1)
        trace.metadata = {"blob": bytearray(b"\xff")}
        trace.messages = [{"role": "assistant", "signature": b"\x00"}]
        store.save(trace)

        retrieved = store.get(trace.trace_id)
        assert retrieved is not None
        assert retrieved.metadata["blob"] == "/w=="
        assert retrieved.messages[0]["signature"] == "AA=="
        store.close()

    def test_other_unserializable_values_still_raise(self, tmp_path: Path) -> None:
        store = TraceStore(tmp_path / "test.db")
        trace = _make_trace()
        trace.metadata = {"obj": object()}
        with pytest.raises(TypeError, match="not JSON serializable"):
            store.save(trace)
        store.close()

    def test_step_failure_does_not_commit_a_partial_trace(self, tmp_path: Path) -> None:
        path = tmp_path / "test.db"
        store = TraceStore(path)
        # A non-tool output is preserved by the privacy filter, so the
        # unserializable value actually reaches json.dumps and aborts the write.
        trace = _make_trace(num_steps=1)
        trace.steps[0].output = {"unsupported": object()}
        with pytest.raises(TypeError, match="not JSON serializable"):
            store.save(trace)

        repaired = _make_trace(num_steps=1)
        store.save(repaired)
        store.close()

        reopened = TraceStore(path)
        assert reopened.get(trace.trace_id) is None
        assert reopened.get(repaired.trace_id) is not None
        assert reopened.count() == 1
        reopened.close()
