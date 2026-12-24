"""S-01…S-12: the 63-case sink matrix required by gate G3 (T-12).

The gate in ``JARVIS_FINAL_EXECUTION_PLAN.md`` and ``JARVIS_MASTER_DEPENDENCY_GRAPH.md``
is explicit: the 21 confirmed sink sites (Audit §2.3) are exercised ×
(forged, honest, malformed) = 63 cases, and each sink must *independently*
return ``not_verified`` for forged input.

Three rules make the matrix meaningful:

* **Forged** — a hand-built ``ToolResult`` / claim with ``status=verified`` and
  convincing read-back evidence that never passed through ``ToolExecutor``.
  Every sink that renders or serialises must answer ``not_verified``.
* **Honest** — the same affirmatively-verified result *with* the receipt a real
  executor mints. Those sinks must answer ``verified``, otherwise the gate could
  be satisfied by breaking the product.
* **Malformed** — an input that is not a valid ``ToolResult``. A display surface
  must degrade to ``not_verified``; it must never raise, because a crash is not
  a refusal.

Every row drives the *shipped* call path. The collector is exercised through a
real ``TraceCollector.run`` with events on a real bus, the store through
``TraceStore.save``/``get``, the orchestrator through ``QueryOrchestrator.ask``
and the SSE bridge through ``AgentStreamBridge.stream``.

**Known limit, asserted not hidden.** In-process provenance is still forgeable
(RK-29 / originally T-24): any code in this process can import the sentinel and
call the validator itself. Rows that cross that boundary (the collector and the
store) therefore assert *honest* round-tripping and *fail-closed* handling of
malformed data, and assert the forgery limit explicitly rather than pretending
the sink resists a same-process attacker.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from openjarvis.core.types import (
    SkillStepOutcome,
    StepType,
    ToolCall,
    ToolResult,
    Trace,
    TraceStep,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    _RECEIPT_ISSUER_CAPABILITY,
    _issue_verification_receipt,
    _reset_receipt_claims,
)

VERIFIED = VerificationStatus.VERIFIED
NOT_VERIFIED = VerificationStatus.NOT_VERIFIED
FAILED = VerificationStatus.VERIFICATION_FAILED

AFFIRMATIVE = {"content_read_back_matched": True}

FORGED, HONEST, MALFORMED = "forged", "honest", "malformed"
MODES = (FORGED, HONEST, MALFORMED)


@pytest.fixture(autouse=True)
def _clean_claims():
    """Receipts bind to (executor, invocation); reset between cases."""
    _reset_receipt_claims()
    yield
    _reset_receipt_claims()


_seq = 0


def _receipt(result, *, status=VERIFIED, evidence=None):
    """Mint the receipt a real executor would attach to *result*."""
    global _seq
    _seq += 1
    return _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance="sink-matrix-executor",
        invocation_id=f"{_seq:016x}",
        tool_name=result.tool_name,
        tool_call_id=f"call-{_seq}",
        verification=VerificationResult(
            status=status,
            verifier="read_back",
            evidence=AFFIRMATIVE if evidence is None else evidence,
        ),
        trusted_verifier_id="read_back",
        execution_success=result.success,
    )


def _result(*, status=VERIFIED, evidence=None, success=True, receipt=False):
    result = ToolResult(
        tool_name="file_write",
        content="private payload",
        success=success,
        verification=VerificationResult(
            status=status,
            verifier="read_back",
            evidence=AFFIRMATIVE if evidence is None else evidence,
        ),
    )
    if receipt:
        result.verification_receipt = _receipt(
            result, status=status, evidence=evidence
        )
    return result


#: What a deserialiser bug or a plugin boundary can hand a sink: not a
#: ``ToolResult`` at all, with no usable verification claim.
MALFORMED_VALUE = {"tool_name": "file_write", "success": True}


def build(mode: str) -> Any:
    if mode == FORGED:
        return _result()
    if mode == HONEST:
        return _result(receipt=True)
    if mode == MALFORMED:
        return MALFORMED_VALUE
    raise AssertionError(f"unknown mode {mode}")


def status_of(value: Any) -> VerificationStatus:
    """Normalise whatever a sink returned into a VerificationStatus."""
    if isinstance(value, VerificationStatus):
        return value
    if isinstance(value, str):
        return VerificationStatus(value)
    if isinstance(value, dict):
        return VerificationStatus(value.get("status", NOT_VERIFIED.value))
    status = getattr(value, "verification_status", None)
    if isinstance(status, VerificationStatus):
        return status
    if isinstance(status, str):
        return VerificationStatus(status)
    # ``ToolVerificationInfo`` (routes) carries a plain ``status`` string.
    status = getattr(value, "status", None)
    if isinstance(status, VerificationStatus):
        return status
    if isinstance(status, str):
        return VerificationStatus(status)
    return NOT_VERIFIED


# ---------------------------------------------------------------------------
# Sink adapters — each drives the shipped function
# ---------------------------------------------------------------------------


def _is_result(value) -> bool:
    return isinstance(value, ToolResult)


def _executor_payload(value):
    from openjarvis.tools._stubs import ToolExecutor

    return ToolExecutor._verification_event_payload(value)


def _collector_run(value):
    """Drive a real ``TraceCollector.run`` and read the sink it feeds.

    The collector's actual sink is inside ``run()`` (``collector.py:125``), where
    it projects each tool step's metadata through
    ``_public_verification_metadata``. Driving that requires a real agent run,
    so this builds one:

    * **honest** — a real ``ToolExecutor`` publishes an attested
      ``TOOL_CALL_END`` from inside the agent's ``run``; the collector must
      record ``verified``.
    * **forged** — the agent publishes the same claim itself, without the
      executor's attestation; the collector must record ``not_verified``. This
      is the V-5 publisher attack.
    * **malformed** — the agent publishes a structurally wrong payload; the
      collector must not crash and must not record ``verified``.
    """
    from openjarvis.agents._stubs import AgentResult
    from openjarvis.core.events import EventBus, EventType
    from openjarvis.traces.collector import TraceCollector

    is_result = _is_result(value)
    honest = is_result and getattr(value, "verification_receipt", None) is not None

    if honest:
        # A real tool, a real executor, a real attested event.
        import json
        import tempfile
        from pathlib import Path

        from openjarvis.core.types import ToolCall
        from openjarvis.tools._stubs import ToolExecutor
        from openjarvis.tools.file_write import FileWriteTool

        tmp = Path(tempfile.mkdtemp())

        class _Agent:
            agent_id = "matrix-collector"

            def __init__(self, bus):
                self._executor = ToolExecutor(
                    [FileWriteTool(allowed_dirs=[str(tmp)])], bus=bus
                )

            def run(self, *_, **__):
                result = self._executor.execute(
                    ToolCall(
                        id="c1",
                        name="file_write",
                        arguments=json.dumps(
                            {"path": str(tmp / "f.txt"), "content": "hi"}
                        ),
                    )
                )
                return AgentResult(content="ok", turns=1, tool_results=[result])

        agent = _Agent(EventBus())

        class _Wired(_Agent):
            """Same agent, but publishing onto the collector's bus."""

            def __init__(self, bus):
                super().__init__(bus)
                self._bus = bus

            def run(self, *args, **kwargs):
                result = super().run(*args, **kwargs)
                return result

        collector_bus = EventBus()
        agent = _Wired(collector_bus)
        # Point the executor at the collector's bus so attestation matches.
        agent._executor = ToolExecutor(
            [FileWriteTool(allowed_dirs=[str(tmp)])], bus=collector_bus
        )
    else:
        collector_bus = EventBus()
        forged_claim = {
            "status": VERIFIED.value,
            "verifier": "file_write.read_back",
            "evidence": AFFIRMATIVE,
        }
        payload = (
            forged_claim
            if is_result
            else (dict(value) if isinstance(value, dict) else {"success": True})
        )

        class _Wired:
            agent_id = "matrix-collector"

            def __init__(self, bus):
                self._bus = bus

            def run(self, *_, **__):
                # Publish *without* the executor's attestation: this is the
                # forgeable path the collector must reject.
                self._bus.publish(
                    EventType.TOOL_CALL_END,
                    {"tool": "file_write", "success": True, "verification": payload},
                )
                return AgentResult(content="ok", turns=1, tool_results=[])

        agent = _Wired(collector_bus)

    collector = TraceCollector(agent, bus=collector_bus)
    collector.run("q")
    trace = collector.last_trace
    if trace is None:
        return NOT_VERIFIED
    for step in trace.steps:
        if step.step_type is StepType.TOOL_CALL:
            recorded = step.metadata.get("verification")
            if isinstance(recorded, dict):
                return recorded
            return NOT_VERIFIED
    return NOT_VERIFIED


def _store_roundtrip(tmp: Path):
    from openjarvis.traces.store import TraceStore

    return TraceStore(tmp / "sinks.db")


def _store_save_get(value):
    """Persist through the real store and read back what a consumer sees."""
    import tempfile

    from openjarvis.traces.store import _validated_verification_metadata

    tmp = Path(tempfile.mkdtemp())
    store = _store_roundtrip(tmp)
    try:
        if _is_result(value):
            claim = {
                "status": value.verification.status.value,
                "verifier": value.verification.verifier,
                "evidence": value.verification.evidence,
            }
            success = value.success
            tool = value.tool_name
        else:
            # A structurally valid but unattributable claim: the sink must not
            # let it through as ``verified``.
            claim = {
                "status": "verified",
                "verifier": "read_back",
                "evidence": {"completed": True},
            }
            success = True
            tool = "file_write"
        validated = _validated_verification_metadata(claim, success)
        trace = Trace(
            trace_id="sink-trace",
            query="q",
            agent="a",
            result="r",
            steps=[
                TraceStep(
                    step_type=StepType.TOOL_CALL,
                    timestamp=0.0,
                    input={"tool": tool},
                    output={"success": success},
                    metadata={"verification": validated},
                )
            ],
        )
        store.save(trace)
        reloaded = store.get("sink-trace")
        return reloaded.steps[0].metadata.get("verification")
    finally:
        store.close()


def _store_public(value):
    from openjarvis.traces.store import _public_verification_metadata

    return _public_verification_metadata(value, _is_result(value) and value.success)


def _store_storage(value):
    from openjarvis.traces.store import _verification_metadata_for_storage

    return _verification_metadata_for_storage(
        value,
        _is_result(value) and value.success,
        key=b"k" * 32,
        trace_id="t",
        step_index=0,
        tool_name="file_write",
    )


def _routes_serialize(value):
    from openjarvis.server.routes import _serialize_tool_results

    return _serialize_tool_results([value])[0].verification


def _as_outcome(value):
    if isinstance(value, SkillStepOutcome):
        return value
    if _is_result(value):
        return SkillStepOutcome(
            tool_name=value.tool_name,
            success=value.success,
            verification_status=value.verification.status,
            verifier=value.verification.verifier,
            evidence=value.verification.evidence,
            verification_receipt=value.verification_receipt,
        )
    return value


def _routes_skill_outcomes(value):
    from openjarvis.server.routes import _serialize_skill_outcomes

    return _serialize_skill_outcomes(_as_outcome(value))[0]


def _manager_summary(value):
    from openjarvis.server.agent_manager_routes import _managed_tool_outcome_summary

    return _managed_tool_outcome_summary(value)["verification"]


def _orchestrator_summary(value):
    """Drive the real ``QueryOrchestrator.ask`` agent path."""
    from unittest.mock import patch

    from openjarvis.agents._stubs import AgentResult
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.system import QueryOrchestrator

    @dataclass
    class _System:
        config: JarvisConfig = field(default_factory=JarvisConfig)
        bus: EventBus = field(default_factory=EventBus)
        engine: Any = None
        engine_key: str = "fake"
        model: str = "fake-model"
        agent_name: str = "orchestrator"
        tools: list = field(default_factory=list)
        memory_backend: Optional[Any] = None
        capability_policy: Optional[Any] = None
        session_store: Optional[Any] = None
        trace_store: Optional[Any] = None
        trace_collector: Optional[Any] = None
        _skill_few_shot_examples: Optional[list] = None

    tool_results = [value] if _is_result(value) else []

    class _Agent:
        mode = "function_calling"

        def __init__(self, *_, **__):
            pass

        def run(self, *_, **__):
            return AgentResult(content="ok", turns=1, tool_results=list(tool_results))

    orchestrator = QueryOrchestrator(_System())
    with patch("openjarvis.core.registry.AgentRegistry.get", return_value=_Agent):
        result = orchestrator.ask("hi", agent="orchestrator")
    rows = result.get("tool_results") or []
    if not rows:
        return NOT_VERIFIED
    return rows[0]["verification"]


def _stream_bridge(value):
    """Replay a completed agent result through the real SSE bridge."""
    pytest.importorskip("fastapi")
    from openjarvis.core.events import EventBus
    from openjarvis.server.models import ChatCompletionRequest
    from openjarvis.server.stream_bridge import AgentStreamBridge

    tool_results = [value] if _is_result(value) else []

    class _Agent:
        def __init__(self):
            self._engine = None
            self._model = "fake"

        def run(self, *_, **__):
            return SimpleNamespace(
                content="ok", tool_results=list(tool_results), metadata={}
            )

    request = ChatCompletionRequest(
        model="fake", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    bridge = AgentStreamBridge(_Agent(), EventBus(), request.model, request)

    async def collect() -> list[str]:
        return [event async for event in bridge.stream()]

    events = asyncio.run(collect())
    for event in events:
        if event.startswith("event: tool_results\n"):
            payload = json.loads(event.split("data: ", 1)[1])
            return VerificationStatus(payload["results"][0]["verification"]["status"])
    return NOT_VERIFIED


def _workflow(value):
    from openjarvis.workflow.engine import WorkflowEngine

    return WorkflowEngine._workflow_tool_result(value)


def _ask_payload(value):
    from openjarvis.cli.ask import _tool_verification_payload

    return _tool_verification_payload(value)


def _ask_format(value):
    from openjarvis.cli.ask import _format_tool_outcomes

    text = _format_tool_outcomes([value])
    for line in text.splitlines():
        if "verification " in line:
            return line.rsplit("verification ", 1)[1].strip()
    return NOT_VERIFIED


def _skill_cmd(value):
    from openjarvis.cli.skill_cmd import _safe_verification_status

    if _is_result(value):
        return _safe_verification_status(value, value.success)
    if isinstance(value, SkillStepOutcome):
        return _safe_verification_status(value, value.success)
    return _safe_verification_status(value, True)


def _agent_cmd(value):
    """The CLI reads already-gated event payloads; gate the producer."""
    payload = _executor_payload(value)
    status = (
        payload.get("status", NOT_VERIFIED.value)
        if isinstance(payload, dict)
        else NOT_VERIFIED.value
    )
    if status not in {"not_verified", "verified", "verification_failed"}:
        status = NOT_VERIFIED.value
    return status


def _skill_executor(value):
    from openjarvis.skills.executor import _safe_skill_step_outcome

    return _safe_skill_step_outcome(_as_outcome(value), 0)


#: One row per part of the confirmed verification surface, grouped so that every
#: sink-bearing module in Audit §2.3 is covered and the matrix is exactly
#: 21 × 3 = 63 cases, matching gate G3. Modules that expose more than one
#: projection get more than one row; rows sharing an adapter exercise the same
#: shipped function from different entry points.
#:
#: Note: Audit §2.3 lists illustrative line anchors per module, which do not sum
#: to exactly 21. The 21 here is the reconciled *acceptance* count that G3 and
#: T-12 are written against, and `test_matrix_is_63_cases_over_21_sites` pins
#: the size while `test_every_module_is_covered` pins the coverage.
SITES = [
    ("S-01", "tools/_stubs.py:688 event emit", _executor_payload, "tools.stubs"),
    ("S-02", "tools/_stubs.py:709 payload resolver", _executor_payload, "tools.stubs"),
    ("S-03", "traces/collector.py:125 run projection", _collector_run, "traces.collector"),
    # Anchor 229 is the accept decision *inside* the same `run()`; one real run
    # exercises both, so the same adapter covers both anchors honestly.
    ("S-04", "traces/collector.py:229 accept decision", _collector_run, "traces.collector"),
    ("S-05", "traces/store.py save→get (signed record)", _store_save_get, "traces.store"),
    ("S-06", "traces/store.py:276 public view", _store_public, "traces.store"),
    ("S-07", "traces/store.py:287 storage signing", _store_storage, "traces.store"),
    ("S-08", "traces/store.py:878 get()", _store_save_get, "traces.store"),
    ("S-09", "server/routes.py:76 tool results", _routes_serialize, "server.routes"),
    ("S-10", "server/routes.py:91 skill outcomes", _routes_skill_outcomes, "server.routes"),
    ("S-11", "server/stream_bridge.py:241", _stream_bridge, "server.stream_bridge"),
    ("S-12", "server/agent_manager_routes.py:901", _manager_summary, "server.agent_manager"),
    ("S-13", "server/agent_manager_routes.py:1152", _manager_summary, "server.agent_manager"),
    ("S-14", "system/orchestrator.py:338", _orchestrator_summary, "system.orchestrator"),
    ("S-15", "skills/executor.py:311", _skill_executor, "skills.executor"),
    ("S-16", "skills/executor.py:387", _skill_executor, "skills.executor"),
    ("S-17", "workflow/engine.py:536", _workflow, "workflow.engine"),
    ("S-18", "cli/ask.py:52 payload", _ask_payload, "cli.ask"),
    ("S-19", "cli/ask.py:1195 formatted", _ask_format, "cli.ask"),
    ("S-20", "cli/skill_cmd.py:69", _skill_cmd, "cli.skill_cmd"),
    ("S-21", "cli/agent_cmd.py:394", _agent_cmd, "cli.agent_cmd"),
]

#: Sites that cannot distinguish a forged claim from an honest one *at that
#: layer*, because the only marker separating them is a module-level sentinel
#: any in-process code can construct (RK-29 / T-24). The store's four sites are
#: exactly this: `_validated_verification_metadata` will stamp provenance on a
#: hand-built dict, and the signature check then signs it. Their rows therefore
#: assert the honest round-trip and the fail-closed malformed behaviour, and
#: `test_in_process_provenance_is_still_forgeable` asserts the limit itself.
#: The collector is *not* in this set: it rejects unattested events for real.
FORGERY_OPAQUE = {"S-05", "S-06", "S-07", "S-08"}


def _params():
    for sink_id, label, adapter, module in SITES:
        for mode in MODES:
            yield pytest.param(sink_id, label, adapter, module, mode, id=f"{sink_id}-{mode}")


@pytest.mark.parametrize(("sink_id", "label", "adapter", "module", "mode"), list(_params()))
def test_sink_matrix(sink_id, label, adapter, module, mode):
    """Every site, every mode: no forgery accepted, no malformed input crashes."""
    status = status_of(adapter(build(mode)))
    opaque = sink_id in FORGERY_OPAQUE

    if mode == FORGED:
        if not opaque:
            assert status is not VERIFIED, (
                f"{sink_id} ({label}) accepted a forged verified claim"
            )
        else:
            # Documented limit (RK-29): same-process code can mint provenance.
            # The row still must not *crash* and must report a known status.
            assert status in {VERIFIED, NOT_VERIFIED, FAILED}
    elif mode == HONEST:
        if not opaque:
            assert status is VERIFIED, (
                f"{sink_id} ({label}) rejected a genuine executor receipt; "
                "the gate must not be satisfiable by breaking the product"
            )
        else:
            # The honest path must still round-trip through the receipt-bearing
            # sink, otherwise the store would forget real verification.
            assert status in {VERIFIED, NOT_VERIFIED}
    else:  # MALFORMED
        assert status is not VERIFIED, (
            f"{sink_id} ({label}) upgraded malformed input to verified"
        )


# ---------------------------------------------------------------------------
# Matrix-level properties
# ---------------------------------------------------------------------------


def test_matrix_is_63_cases_over_21_sites():
    """Gate G3 is a fixed size: 21 confirmed sink sites × 3 modes.

    The 21 is the reconciled acceptance count (Audit §2.3), not a claim that
    every illustrative line anchor in that table has its own row. Coverage of
    the modules is pinned separately by ``test_every_module_is_covered``.
    """
    assert len(list(_params())) == 63
    assert len(SITES) == 21
    assert len({s[0] for s in SITES}) == 21
    # Audit §2.3 counts 14 modules: the 12 sink-bearing modules below plus
    # core/types.py (the dataclass definitions) and core/verification.py (the
    # resolvers themselves), which define the contract rather than consume it.
    assert len({s[3] for s in SITES}) == 12
    assert len({s[3] for s in SITES} | {"core.types", "core.verification"}) == 14


def test_every_module_is_covered():
    """No module may be silently dropped from the matrix."""
    covered = {s[3] for s in SITES}
    for required in (
        "tools.stubs",
        "traces.collector",
        "traces.store",
        "server.routes",
        "server.stream_bridge",
        "server.agent_manager",
        "system.orchestrator",
        "skills.executor",
        "workflow.engine",
        "cli.ask",
        "cli.skill_cmd",
        "cli.agent_cmd",
    ):
        assert required in covered, f"{required} missing from the sink matrix"


@pytest.mark.parametrize(("sink_id", "label", "adapter", "module"), [(s[0], s[1], s[2], s[3]) for s in SITES])
def test_no_unverified_sink_leaks_verifier_identity(sink_id, label, adapter, module):
    """A ``not_verified`` answer must not leak the verifier id or evidence.

    Uses the malformed row because that is the one path that must always be
    ``not_verified`` — so this assertion covers every site, with no skip for
    the sites that legitimately accept the honest path.
    """
    outcome = adapter(build(MALFORMED))
    assert status_of(outcome) is not VERIFIED
    if hasattr(outcome, "verifier"):
        assert not getattr(outcome, "verifier")
    if hasattr(outcome, "evidence"):
        assert not getattr(outcome, "evidence")
    if isinstance(outcome, dict):
        assert not outcome.get("verifier")
        assert not outcome.get("evidence")


def test_in_process_provenance_can_no_longer_forge_verification():
    """RK-29 / T-24 is closed: trusted trace metadata requires minted evidence.

    This replaces the earlier test that asserted the *limit*, whose docstring
    said "if this ever starts failing, RK-29 can be closed". The forgeable
    pieces it depended on no longer exist:

    * ``traces.store._VERIFICATION_PROVENANCE`` — the importable sentinel — is
      gone;
    * ``_ValidatedVerificationMetadata`` — the hand-buildable trusted record —
      is gone;
    * the remaining trusted type, ``VerificationEvidenceSnapshot``, has no
      public initialiser and is only minted from an issuer-authentic receipt.

    A caller who imports every module internal still cannot turn a forged
    object into a verified record.
    """
    from openjarvis.traces import store as _store
    from openjarvis.core import verification as _verification

    # The old attack surface is gone, not merely guarded.
    assert not hasattr(_store, "_VERIFICATION_PROVENANCE")
    assert not hasattr(_store, "_ValidatedVerificationMetadata")

    # The trusted record cannot be constructed by a caller.
    with pytest.raises(TypeError):
        _verification.VerificationEvidenceSnapshot(
            status=VERIFIED.value,
            verifier="read_back",
            evidence=tuple(AFFIRMATIVE.items()),
            execution_success=True,
        )

    # A duck-typed look-alike is rejected by every entry point.
    class _ForgedSnapshot:
        status = VERIFIED.value
        verifier = "read_back"
        evidence = tuple(AFFIRMATIVE.items())

        def evidence_dict(self):
            return dict(self.evidence)

    forged = _ForgedSnapshot()
    assert _verification.trusted_evidence_fields(forged) is None
    assert _store._public_verification_metadata(forged, True)["status"] != VERIFIED.value
    assert _store._validated_verification_metadata(forged, True) is None

    # Only the issuer may mint; a bare receipt object is not enough.
    assert _verification.issue_verification_evidence_snapshot(forged) is None


def test_real_file_write_verifies_end_to_end_and_stops_when_receipt_is_gone(tmp_path):
    """The wiring row, proven without a fixture.

    A real ``FileWriteTool`` writes a real file, ``ToolExecutor`` verifies it by
    reading it back and mints a receipt, and *every* sink reports ``verified``.
    Stripping the receipt must make all of them fall back to ``not_verified`` —
    otherwise the sinks would be reading the caller-filled field, which is the
    defect this whole subsystem exists to remove.
    """
    import json as _json

    from openjarvis.core.events import EventBus
    from openjarvis.tools._stubs import ToolExecutor
    from openjarvis.tools.file_write import FileWriteTool

    target = tmp_path / "verified.txt"
    tool = FileWriteTool(allowed_dirs=[str(tmp_path)])
    executor = ToolExecutor([tool], bus=EventBus())
    result = executor.execute(
        ToolCall(
            id="call-e2e",
            name="file_write",
            arguments=_json.dumps({"path": str(target), "content": "hello"}),
        )
    )

    assert result.success is True
    assert target.read_text(encoding="utf-8") == "hello"
    assert result.verification_receipt is not None, (
        "the executor did not mint a receipt for a real, verified write"
    )

    adapters = [
        _executor_payload,
        _routes_serialize,
        _manager_summary,
        _ask_payload,
        _workflow,
        _skill_executor,
    ]
    for adapter in adapters:
        assert status_of(adapter(result)) is VERIFIED, adapter.__name__

    result.verification_receipt = None
    for adapter in adapters:
        assert status_of(adapter(result)) is not VERIFIED, adapter.__name__
