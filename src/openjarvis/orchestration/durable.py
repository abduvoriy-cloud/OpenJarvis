"""Durable checkpoints for orchestrated plans.

The coordinator already owns planning, dependency scheduling, delegation,
verification grading and synthesis.  This module lets that same execution path
checkpoint its progress in :class:`~openjarvis.workflow.state.WorkflowRunStore`
without introducing a second orchestration engine.

Persisted tool evidence is deliberately *not* trusted on restore.  Verification
receipts are process-bound proof objects, so they never cross the serialization
boundary.  A restored ``ToolResult`` therefore carries no receipt and any
affirmative verification claim is downgraded to ``not_verified``; negative
outcomes are preserved because they are downgrades, not escalations.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from typing import Any

from openjarvis.core.types import (
    SkillStepOutcome,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    resolve_tool_result_verification,
    resolve_verification_fields,
)
from openjarvis.orchestration.planner import Plan, PlanStep
from openjarvis.workflow.graph import WorkflowGraph
from openjarvis.workflow.state import WorkflowStateError
from openjarvis.workflow.types import NodeType, WorkflowEdge, WorkflowNode

#: Run name used for orchestrated runs in the shared workflow state store.
ORCHESTRATION_WORKFLOW_NAME = "orchestration"

_DURABLE_ENV = "JARVIS_DURABLE_ORCHESTRATION"


def durable_orchestration_enabled() -> bool:
    """Whether JarvisAgent opts into durable orchestration by default."""
    raw = os.environ.get(_DURABLE_ENV, "")
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def step_node_id(index: int) -> str:
    """Stable node id for one plan step in the durable store."""
    return f"step-{int(index)}"


def node_step_index(node_id: str) -> int | None:
    """Inverse of :func:`step_node_id`, or ``None`` for an unrelated id."""
    if not isinstance(node_id, str) or not node_id.startswith("step-"):
        return None
    suffix = node_id[len("step-") :]
    if not suffix.isdigit():
        return None
    value = int(suffix)
    return value if value >= 1 else None


def plan_graph(plan: Plan) -> WorkflowGraph:
    """Build the persisted DAG definition for a coordinator plan.

    The graph is used as the store's definition/fingerprint record and step
    inventory; execution still stays with the coordinator's scheduler, which
    has semantics (fallback relaxation, bounded retries, reassignment) that a
    generic workflow graph does not model.
    """
    graph = WorkflowGraph(ORCHESTRATION_WORKFLOW_NAME)
    for step in plan.steps:
        graph.add_node(
            WorkflowNode(
                id=step_node_id(step.index),
                node_type=NodeType.AGENT,
                agent=step.agent,
                config={
                    "step": int(step.index),
                    "goal": step.goal,
                    "kind": step.kind,
                    "acceptance": step.acceptance,
                    "depends_on": (
                        list(step.depends_on)
                        if step.depends_on is not None
                        else None
                    ),
                },
            )
        )
    for step in plan.steps:
        target = step_node_id(step.index)
        for dependency in sorted(set(step.dependencies)):
            source = step_node_id(dependency)
            if graph.get_node(source) is None:
                raise WorkflowStateError(
                    f"Plan step {step.index} depends on missing step {dependency}"
                )
            graph.add_edge(WorkflowEdge(source=source, target=target))
    valid, reason = graph.validate()
    if not valid:
        raise WorkflowStateError(f"Orchestration plan is not a valid DAG: {reason}")
    return graph


def plan_from_run(run: Mapping[str, Any]) -> tuple[Plan, WorkflowGraph]:
    """Reconstruct the exact plan and graph recorded for a persisted run."""
    try:
        definition = json.loads(run.get("definition_json") or "{}")
    except (TypeError, ValueError) as exc:
        raise WorkflowStateError(
            f"Saved orchestration plan is corrupt: {exc}"
        ) from exc
    if not isinstance(definition, Mapping):
        raise WorkflowStateError("Saved orchestration plan is corrupt: not an object")
    if definition.get("name") != ORCHESTRATION_WORKFLOW_NAME:
        raise WorkflowStateError(
            "Saved run is not a durable orchestration run: "
            f"{definition.get('name')!r}"
        )
    raw_nodes = definition.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise WorkflowStateError("Saved orchestration plan has no steps")
    steps: list[PlanStep] = []
    for raw in raw_nodes:
        if not isinstance(raw, Mapping):
            raise WorkflowStateError("Saved orchestration step is corrupt")
        config = raw.get("config")
        if not isinstance(config, Mapping):
            raise WorkflowStateError("Saved orchestration step has no config")
        try:
            index = int(config.get("step"))
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(
                "Saved orchestration step has an invalid index"
            ) from exc
        goal = config.get("goal")
        if not isinstance(goal, str):
            raise WorkflowStateError(
                f"Saved orchestration step {index} has an invalid goal"
            )
        depends = config.get("depends_on")
        if depends is None:
            depends_on: tuple[int, ...] | None = None
        elif isinstance(depends, list) and all(
            isinstance(item, int) and not isinstance(item, bool) for item in depends
        ):
            depends_on = tuple(depends)
        else:
            raise WorkflowStateError(
                f"Saved orchestration step {index} has invalid dependencies"
            )
        steps.append(
            PlanStep(
                index=index,
                goal=goal,
                agent=str(raw.get("agent") or config.get("agent") or ""),
                kind=str(config.get("kind") or "general"),
                acceptance=str(config.get("acceptance") or ""),
                depends_on=depends_on,
            )
        )
    steps.sort(key=lambda item: item.index)
    indexes = [step.index for step in steps]
    if indexes != list(range(1, len(steps) + 1)):
        raise WorkflowStateError(
            "Saved orchestration plan has non-contiguous step indexes"
        )
    try:
        context = json.loads(run.get("context_json") or "{}")
    except (TypeError, ValueError) as exc:
        raise WorkflowStateError(
            f"Saved orchestration context is corrupt: {exc}"
        ) from exc
    if not isinstance(context, Mapping):
        context = {}
    goal = run.get("initial_input")
    if not isinstance(goal, str):
        goal = ""
    plan = Plan(
        goal=goal,
        steps=tuple(steps),
        source=str(context.get("plan_source") or "fallback"),
        notes=str(context.get("plan_notes") or ""),
    )
    return plan, plan_graph(plan)


# -- checkpoint serialization -------------------------------------------------


def _json_safe(value: Any, *, depth: int = 0) -> Any:
    """Convert an arbitrary metadata value into a bounded JSON-safe shape."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if depth >= 12:
        return str(value)
    if isinstance(value, Mapping):
        return {
            str(key): _json_safe(item, depth=depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item, depth=depth + 1) for item in value]
    return str(value)


def _safe_mapping(value: Any) -> dict[str, Any]:
    safe = _json_safe(value)
    return safe if isinstance(safe, dict) else {}


def _safe_list(value: Any) -> list[Any]:
    safe = _json_safe(value)
    return safe if isinstance(safe, list) else []


def _verification_payload(verification: Any) -> dict[str, Any]:
    """Serialize an already-resolved verification result.

    Callers must project through ``core.verification`` first so an in-memory
    claim that carries no executor receipt never reaches the checkpoint as
    ``verified`` with a verifier name attached (T-82 / S-12).
    """
    if isinstance(verification, VerificationResult):
        status = verification.status
        if not isinstance(status, VerificationStatus):
            return {
                "status": VerificationStatus.NOT_VERIFIED.value,
                "verifier": "",
                "evidence": {},
            }
        return {
            "status": status.value,
            "verifier": str(verification.verifier or ""),
            "evidence": _safe_mapping(verification.evidence),
        }
    return {
        "status": VerificationStatus.NOT_VERIFIED.value,
        "verifier": "",
        "evidence": {},
    }


def _skill_outcome_payload(outcome: Any) -> dict[str, Any]:
    if not isinstance(outcome, SkillStepOutcome):
        return {}
    verification = resolve_verification_fields(
        status=outcome.verification_status,
        verifier=outcome.verifier,
        evidence=outcome.evidence,
        execution_success=outcome.success,
        receipt=getattr(outcome, "verification_receipt", None),
        tool_name=outcome.tool_name,
    )
    return {
        "tool_name": str(outcome.tool_name or ""),
        "success": bool(outcome.success),
        "verification": _verification_payload(verification),
        "children": [
            _skill_outcome_payload(child)
            for child in (outcome.children or [])
            if isinstance(child, SkillStepOutcome)
        ],
    }


def serialize_tool_result(result: Any) -> dict[str, Any]:
    """Serialize one ``ToolResult`` without its process-bound receipts.

    Verification receipts and operation receipts are intentionally omitted:
    they cannot be valid in another process and must never be reconstructed
    from stored shape alone. The verification fields are projected through
    the resolver, so a hand-built or forged ``verified`` claim is written as
    ``not_verified`` with no verifier identity.
    """
    return {
        "tool_name": str(getattr(result, "tool_name", "") or ""),
        "content": str(getattr(result, "content", "") or ""),
        "success": bool(getattr(result, "success", False) is True),
        "usage": _safe_mapping(getattr(result, "usage", {})),
        "cost_usd": _safe_float(getattr(result, "cost_usd", 0.0)),
        "latency_seconds": _safe_float(getattr(result, "latency_seconds", 0.0)),
        "metadata": _safe_mapping(getattr(result, "metadata", {})),
        "verification": _verification_payload(
            resolve_tool_result_verification(result)
        ),
        "skill_outcomes": [
            payload
            for payload in (
                _skill_outcome_payload(item)
                for item in (getattr(result, "skill_outcomes", None) or [])
                if isinstance(item, SkillStepOutcome)
            )
            if payload
        ],
        # Stored explicitly as null so readers can see persistence never
        # carries provenance. Restore never invents a receipt.
        "verification_receipt": None,
        "operation_receipt": None,
    }


def _safe_float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _restore_verification(payload: Any) -> VerificationResult:
    """Restore only negative verification; affirmative claims are downgraded.

    A serialized ``VERIFIED`` claim has no in-process receipt behind it, so
    treating it as verified would let a database row manufacture proof.
    ``verification_failed`` is preserved because reporting a failure that was
    recorded is a downgrade, never an escalation.
    """
    if not isinstance(payload, Mapping):
        return VerificationResult()
    status = payload.get("status")
    if status == VerificationStatus.VERIFICATION_FAILED.value or (
        isinstance(status, VerificationStatus)
        and status == VerificationStatus.VERIFICATION_FAILED
    ):
        raw_evidence = payload.get("evidence")
        evidence: dict[str, bool | int] = {}
        if isinstance(raw_evidence, Mapping):
            for key, value in raw_evidence.items():
                if isinstance(key, str) and type(value) in {bool, int}:
                    evidence[key] = value
        verifier = payload.get("verifier")
        return VerificationResult(
            status=VerificationStatus.VERIFICATION_FAILED,
            verifier=verifier if isinstance(verifier, str) else "",
            evidence=evidence,
        )
    return VerificationResult()


def _restore_skill_outcomes(payload: Any, *, depth: int = 0) -> list[SkillStepOutcome]:
    if not isinstance(payload, list) or depth >= 8:
        return []
    outcomes: list[SkillStepOutcome] = []
    for item in payload:
        if not isinstance(item, Mapping):
            continue
        verification = _restore_verification(item.get("verification"))
        evidence = {
            key: value
            for key, value in (verification.evidence or {}).items()
            if isinstance(value, bool)
        }
        outcomes.append(
            SkillStepOutcome(
                tool_name=str(item.get("tool_name") or ""),
                success=bool(item.get("success", False) is True),
                verification_status=verification.status,
                verifier=verification.verifier,
                evidence=evidence,
                children=_restore_skill_outcomes(
                    item.get("children"), depth=depth + 1
                ),
                verification_receipt=None,
            )
        )
    return outcomes


def restore_tool_result(payload: Any) -> ToolResult:
    """Rebuild a ``ToolResult`` from a checkpoint with no trusted receipt."""
    if not isinstance(payload, Mapping):
        raise WorkflowStateError("Saved tool result is corrupt: not an object")
    usage = payload.get("usage")
    metadata = payload.get("metadata")
    return ToolResult(
        tool_name=str(payload.get("tool_name") or ""),
        content=str(payload.get("content") or ""),
        success=payload.get("success") is True,
        usage=dict(usage) if isinstance(usage, Mapping) else {},
        cost_usd=_safe_float(payload.get("cost_usd")),
        latency_seconds=_safe_float(payload.get("latency_seconds")),
        metadata=dict(metadata) if isinstance(metadata, Mapping) else {},
        verification=_restore_verification(payload.get("verification")),
        skill_outcomes=_restore_skill_outcomes(payload.get("skill_outcomes")),
        verification_receipt=None,
        operation_receipt=None,
    )


def serialize_outcome_metadata(outcome: Any) -> dict[str, Any]:
    """Persist everything needed to reconstruct a step outcome except tools.

    Tool results live in the store's dedicated ``tool_results_json`` column.
    The counts/verified values recorded here are historical audit data only;
    restoration deliberately recomputes them from the restored tool results.
    """
    routing = getattr(outcome, "routing", None)
    return {
        "agent": str(getattr(outcome, "agent", "") or ""),
        "model_id": str(getattr(outcome, "model_id", "") or ""),
        "actual_models": [
            str(item)
            for item in (getattr(outcome, "actual_models", None) or [])
        ],
        "vision_inference_succeeded": bool(
            getattr(outcome, "vision_inference_succeeded", False)
        ),
        "recorded_counts": {
            "verified": int(getattr(outcome, "verified", 0) or 0),
            "failed": int(getattr(outcome, "failed", 0) or 0),
            "unverified": int(getattr(outcome, "unverified", 0) or 0),
        },
        "recovered": bool(getattr(outcome, "recovered", False)),
        "error": str(getattr(outcome, "error", "") or ""),
        "tool_error": str(getattr(outcome, "tool_error", "") or ""),
        "reassigned_from": str(getattr(outcome, "reassigned_from", "") or ""),
        "prior_failure": str(getattr(outcome, "prior_failure", "") or ""),
        "abandoned_tool": bool(getattr(outcome, "abandoned_tool", False)),
        "claimed_tools": [
            str(item) for item in (getattr(outcome, "claimed_tools", None) or [])
        ],
        "escalated_from": str(getattr(outcome, "escalated_from", "") or ""),
        "escalated_to": str(getattr(outcome, "escalated_to", "") or ""),
        "verified_values_at_execution": _safe_list(
            getattr(outcome, "verified_values", None) or []
        ),
        "memory": _safe_mapping(getattr(outcome, "memory", {})),
        "routing": _safe_mapping(routing) if isinstance(routing, Mapping) else None,
        "usage": _safe_mapping(getattr(outcome, "usage", {})),
        "perf": _safe_mapping(getattr(outcome, "perf", {})),
        "failure": _safe_mapping(getattr(outcome, "failure", {})),
        "recovery": _safe_mapping(getattr(outcome, "recovery", {})),
        "correlation_id": str(getattr(outcome, "correlation_id", "") or ""),
        "duration_ms": _safe_float(getattr(outcome, "duration_ms", 0.0)),
        "relaxed_dependencies": [
            int(item)
            for item in (getattr(outcome, "relaxed_dependencies", None) or [])
            if isinstance(item, int) and not isinstance(item, bool)
        ],
    }


def _load_json_field(raw: Any, *, label: str, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise WorkflowStateError(f"Saved {label} is corrupt: {exc}") from exc
    return parsed


def restore_step_outcome(step: PlanStep, row: Mapping[str, Any]) -> Any:
    """Rebuild a completed ``StepOutcome`` from a persisted step row.

    Counts and ``verified_values`` are left at zero/empty here; the coordinator
    recomputes them with the deny-by-default verifier after reconstruction.
    """
    from openjarvis.orchestration.coordinator import StepOutcome

    metadata = _load_json_field(
        row.get("metadata_json"), label="orchestration step metadata", default={}
    )
    if not isinstance(metadata, Mapping):
        raise WorkflowStateError("Saved orchestration step metadata is not an object")
    raw_tool_results = _load_json_field(
        row.get("tool_results_json"), label="orchestration tool results", default=[]
    )
    if not isinstance(raw_tool_results, list):
        raise WorkflowStateError("Saved orchestration tool results are not a list")
    tool_results = [restore_tool_result(item) for item in raw_tool_results]
    content = row.get("raw_output")
    if not isinstance(content, str) or not content:
        content = str(row.get("output_text") or "")
    routing = metadata.get("routing")
    duration_ms = metadata.get("duration_ms")
    if not isinstance(duration_ms, (int, float)) or isinstance(duration_ms, bool):
        duration_ms = _safe_float(row.get("duration_seconds")) * 1000.0
    return StepOutcome(
        step=step,
        agent=str(metadata.get("agent") or ""),
        model_id=str(metadata.get("model_id") or ""),
        actual_models=[
            str(item)
            for item in (metadata.get("actual_models") or [])
            if isinstance(item, str)
        ],
        vision_inference_succeeded=bool(
            metadata.get("vision_inference_succeeded", False)
        ),
        content=content,
        verified=0,
        failed=0,
        unverified=0,
        recovered=bool(metadata.get("recovered", False)),
        error=str(row.get("error") or metadata.get("error") or ""),
        tool_error=str(metadata.get("tool_error") or ""),
        blocked=False,
        reassigned_from=str(metadata.get("reassigned_from") or ""),
        prior_failure=str(metadata.get("prior_failure") or ""),
        abandoned_tool=bool(metadata.get("abandoned_tool", False)),
        claimed_tools=[
            str(item)
            for item in (metadata.get("claimed_tools") or [])
            if isinstance(item, str)
        ],
        escalated_from=str(metadata.get("escalated_from") or ""),
        escalated_to=str(metadata.get("escalated_to") or ""),
        verified_values=[],
        memory=_safe_mapping(metadata.get("memory")),
        routing=dict(routing) if isinstance(routing, Mapping) else None,
        usage=_safe_mapping(metadata.get("usage")),
        perf=_safe_mapping(metadata.get("perf")),
        tool_results=tool_results,
        failure=_safe_mapping(metadata.get("failure")),
        recovery=_safe_mapping(metadata.get("recovery")),
        correlation_id=str(metadata.get("correlation_id") or ""),
        duration_ms=_safe_float(duration_ms),
        relaxed_dependencies=[
            int(item)
            for item in (metadata.get("relaxed_dependencies") or [])
            if isinstance(item, int) and not isinstance(item, bool)
        ],
    )


def restore_blocked_outcome(step: PlanStep, row: Mapping[str, Any]) -> Any:
    """Rebuild a blocked step outcome from its persisted row."""
    from openjarvis.orchestration.coordinator import StepOutcome, _annotate_failure

    reason = str(row.get("error") or "step was blocked")
    outcome = StepOutcome(
        step=step,
        agent="",
        content=str(row.get("raw_output") or row.get("output_text") or ""),
        error=reason,
        blocked=True,
    )
    return _annotate_failure(outcome)


__all__ = [
    "ORCHESTRATION_WORKFLOW_NAME",
    "durable_orchestration_enabled",
    "node_step_index",
    "plan_from_run",
    "plan_graph",
    "restore_blocked_outcome",
    "restore_step_outcome",
    "restore_tool_result",
    "serialize_outcome_metadata",
    "serialize_tool_result",
    "step_node_id",
]
