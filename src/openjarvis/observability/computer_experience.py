"""User-visible presentation for computer intelligence and operation receipts.

Mission 9.4 makes the existing computer-task lifecycle, receipts, capabilities,
permissions and backend availability understandable to a human without
inventing any new state.  Every value rendered here is copied from an existing
orchestration result, receipt, tool spec, configuration field or read-only
backend capability probe:

* Task states are limited to the nine real orchestration states
  (``PLANNED, AUTHORIZATION_REQUIRED, AUTHORIZED, RUNNING, VERIFYING,
  VERIFIED, BLOCKED, FAILED, UNKNOWN``).  A missing, corrupt or unrecognized
  state is reported as ``UNKNOWN`` with an explanation, never defaulted to a
  success state.
* External text (page/file/OCR/window content) is never included.  Only the
  fact that content existed and its length are shown.
* Free-text fields pass through :func:`openjarvis.observability.redaction.redact_text`.
* No telemetry, progress percentage or verification is synthesised.  There is
  no progress estimate anywhere in this module.
* This module does not write any runtime status file.  Mission 7H approved
  per-component atomic JSON status snapshots as the direction; the read-only
  v1 validator/reader lives in ``observability/runtime_status.py`` while no
  automatic publisher is authorized, and this presentation layer never creates
  a competing status transport.  It reads live configuration and read-only
  capability probes plus the existing ``history.db`` through ``readonly_query``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from openjarvis.observability.readonly import (
    READONLY_STATUS_OK,
    readonly_query,
)
from openjarvis.observability.redaction import redact_text

#: The nine required computer-task lifecycle states (Mission 9.0/9.4).
REQUIRED_TASK_STATES: tuple[str, ...] = (
    "PLANNED",
    "AUTHORIZATION_REQUIRED",
    "AUTHORIZED",
    "RUNNING",
    "VERIFYING",
    "VERIFIED",
    "BLOCKED",
    "FAILED",
    "UNKNOWN",
)

TASK_STATE_EXPLANATIONS: dict[str, str] = {
    "PLANNED": "A plan exists. Nothing has been authorized, executed or verified yet.",
    "AUTHORIZATION_REQUIRED": (
        "Waiting for explicit user approval for the gated action; nothing changed yet."
    ),
    "AUTHORIZED": (
        "Approval was recorded for this specific action. Execution has not started and"
        " the effect is not yet known."
    ),
    "RUNNING": "A step is executing now. No outcome or verification exists yet.",
    "VERIFYING": (
        "Execution returned a result; independent verification has not finished."
    ),
    "VERIFIED": (
        "Every planned step executed and was independently verified. This is the only"
        " state that means the task succeeded."
    ),
    "BLOCKED": (
        "Stopped safely by a capability, permission, ambiguity, dependency or policy"
        " guard. The guarded action was not completed; no unverified retry was made."
    ),
    "FAILED": "An executed action reported failure or failed verification.",
    "UNKNOWN": (
        "The outcome could not be determined or independently verified. Jarvis does"
        " not auto-resume an UNKNOWN task."
    ),
}

FAILURE_EXPLANATIONS: dict[str, str] = {
    "timeout": "The action did not finish within its timeout.",
    "invalid_input": "The tool rejected its input as invalid; the action did not run.",
    "permission_denied": (
        "A permission, capability or safety policy refused the action."
    ),
    "tool_unavailable": (
        "The required backend or optional dependency is not available on this host."
    ),
    "verification_mismatch": (
        "The action ran, but reading the effect back did not match what was expected."
    ),
    "dependency_failed": (
        "A prerequisite step failed, so this step did not run."
    ),
    "process_interrupted": (
        "The process was interrupted before the outcome was confirmed."
    ),
    "tool_error": "The tool raised an error while executing.",
    "unknown": "No reliable classification was available for the failure.",
}

_EXECUTION_KNOWN = frozenset({"succeeded", "failed", "blocked"})
_VERIFICATION_KNOWN = frozenset({"verified", "verification_failed", "not_verified"})

#: Keys copied from provenance/confirmation metadata.  Everything else is
#: deliberately dropped so page/file/OCR content or arguments cannot leak.
_SAFE_PROVENANCE_KEYS = ("backend", "tool", "method", "source_kind", "source", "url")
_SAFE_CONFIRMATION_KEYS = ("confirmation_id", "status", "decision", "reason")


def explain_task_state(state: Any) -> str:
    """Plain-language meaning of a lifecycle state; unknown input -> UNKNOWN."""
    normalized = _normalize_state(state)
    if normalized is None:
        return TASK_STATE_EXPLANATIONS["UNKNOWN"]
    return TASK_STATE_EXPLANATIONS[normalized]


def explain_failure(category: Any, error: Any = "") -> str:
    """Explain a classified failure without echoing unbounded/raw text."""
    key = str(category or "").strip().lower()
    explanation = FAILURE_EXPLANATIONS.get(
        key, "No reliable classification was available for the failure."
    )
    safe_error = redact_text(error, max_length=200) if error else ""
    if safe_error:
        return f"{explanation} Detail: {safe_error}"
    return explanation


def _enum_value(value: Any) -> str:
    if hasattr(value, "value") and not isinstance(value, (str, bytes)):
        value = getattr(value, "value")
    return str(value) if value is not None else ""


def _normalize_state(value: Any) -> Optional[str]:
    """Return an exact required state, or ``None`` when the data is not one."""
    text = _enum_value(value).strip()
    if text in REQUIRED_TASK_STATES:
        return text
    return None


def _as_mapping(payload: Any) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        return dict(payload)
    to_dict = getattr(payload, "to_dict", None)
    if callable(to_dict):
        produced = to_dict()
        if isinstance(produced, Mapping):
            return dict(produced)
    return {}


#: Command-line style secret flags can appear in a tool's requested action
#: (for example ``workspace_read x --token abc``).  ``redact_text`` catches
#: ``token=...`` assignments; this covers the ``--flag value`` form too.
_CLI_SECRET_RE = re.compile(
    r"(?i)(--?(?:password|passwd|pwd|token|secret|api[-_]?key|authorization|"
    r"credential|bearer)\s+)([^\s'\"]+)"
)


def _bounded(value: Any, limit: int = 200) -> str:
    text = redact_text(value, max_length=limit)
    return _CLI_SECRET_RE.sub(lambda m: f"{m.group(1)}[REDACTED]", text)


def _safe_provenance(raw: Any) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    if not isinstance(raw, (list, tuple)):
        return items
    for entry in raw[:10]:
        if not isinstance(entry, Mapping):
            continue
        safe: dict[str, str] = {}
        for key in _SAFE_PROVENANCE_KEYS:
            if key in entry and entry[key] is not None:
                text = _bounded(entry[key], limit=200)
                if text:
                    safe[key] = text
        if safe:
            items.append(safe)
    return items


def _safe_confirmation(raw: Any) -> Optional[dict[str, str]]:
    if not isinstance(raw, Mapping):
        return None
    safe: dict[str, str] = {}
    for key in _SAFE_CONFIRMATION_KEYS:
        value = raw.get(key)
        if value is None or value == "":
            continue
        text = _bounded(value, limit=120)
        if key == "confirmation_id" and text:
            # Show only the short identity, matching the chat receipt display.
            text = text[:12]
        if text:
            safe[key] = text
    return safe or None


def summarize_receipt(receipt: Any) -> dict[str, Any]:
    """Turn a receipt (object or dict) into a redacted presentation record."""
    raw = _as_mapping(receipt)
    execution = _enum_value(raw.get("execution_status")).strip()
    verification = _enum_value(raw.get("verification_status")).strip()
    execution_display = execution if execution in _EXECUTION_KNOWN else "unknown"
    verification_display = (
        verification if verification in _VERIFICATION_KNOWN else "unknown"
    )

    if execution_display == "succeeded" and verification_display == "verified":
        state = "verified"
    elif execution_display == "succeeded" and verification_display == "verification_failed":
        state = "verification_failed"
    elif execution_display == "succeeded" and verification_display == "not_verified":
        state = "executed_not_verified"
    elif execution_display == "blocked":
        state = "blocked"
    elif execution_display == "failed":
        state = "failed"
    elif (
        execution_display == "succeeded"
        and verification_display == "unknown"
    ):
        # Execution returned but verification data is absent/corrupt.
        state = "unknown"
    else:
        state = "unknown"

    state_explanations = {
        "verified": "Executed and independently verified.",
        "executed_not_verified": (
            "Executed and returned success, but no independent check confirmed the effect."
        ),
        "verification_failed": (
            "Executed, but independent verification reported a mismatch/failure."
        ),
        "blocked": "Blocked before completion; the guarded operation did not succeed.",
        "failed": "Executed and reported failure.",
        "unknown": (
            "Receipt lacks a complete recognized execution/verification outcome;"
            " treated as UNKNOWN."
        ),
    }

    failure_category = _bounded(raw.get("failure_category"), limit=80)
    error = _bounded(raw.get("error"), limit=200)
    operation_id = _bounded(raw.get("operation_id"), limit=120)
    confirmation_id = _bounded(raw.get("confirmation_id"), limit=120)[:12]

    out: dict[str, Any] = {
        "operation_id": operation_id,
        "operation_id_short": operation_id[:8],
        "parent_task_id": _bounded(raw.get("parent_task_id"), limit=120),
        "operation_type": _bounded(raw.get("operation_type"), limit=80),
        "requested_action": _bounded(raw.get("requested_action"), limit=200),
        "execution_status": execution_display,
        "verification_status": verification_display,
        "verification_receipt_id": _bounded(
            raw.get("verification_receipt_id"), limit=120
        ),
        "confirmation_id": confirmation_id,
        "failure_category": failure_category,
        "error": error,
        "presentation_state": state,
        "state_explanation": state_explanations[state],
        "failure_explanation": (
            explain_failure(failure_category, error)
            if (
                failure_category
                or error
                or state in {"failed", "verification_failed", "blocked", "unknown"}
            )
            else ""
        ),
        "provenance": _safe_provenance(raw.get("source_provenance")),
    }
    confirmation = raw.get("confirmation")
    if isinstance(confirmation, Mapping):
        out["confirmation"] = _safe_confirmation(confirmation) or {}
    return out


def format_receipt_lines(summary: Mapping[str, Any]) -> list[str]:
    """Render one summarized receipt as user-visible lines."""
    short = summary.get("operation_id_short") or "?"
    state = summary.get("presentation_state") or "unknown"
    action = summary.get("requested_action") or summary.get("operation_type") or "operation"
    lines = [f"Op {short} [{state}] {action}"]
    lines.append(f"  Meaning: {summary.get('state_explanation', '')}")
    if summary.get("confirmation_id"):
        lines.append(f"  Confirmation: {summary['confirmation_id']}")
    if summary.get("verification_receipt_id"):
        lines.append(
            f"  Verification receipt: {summary['verification_receipt_id']}"
        )
    if summary.get("failure_explanation"):
        lines.append(f"  Failure: {summary['failure_explanation']}")
    provenance = summary.get("provenance") or []
    if provenance:
        rendered = "; ".join(
            ", ".join(f"{k}={v}" for k, v in item.items()) for item in provenance[:4]
        )
        lines.append(f"  Provenance: {rendered}")
    return lines


def format_receipts(receipts: Sequence[Any]) -> str:
    """Render receipt objects/dicts as redacted user-visible text."""
    if not receipts:
        return "No operation receipts."
    lines: list[str] = []
    for receipt in receipts:
        if isinstance(receipt, Mapping) and "presentation_state" in receipt:
            summary = dict(receipt)
        else:
            summary = summarize_receipt(receipt)
        lines.extend(format_receipt_lines(summary))
    return "\n".join(lines)


def summarize_task(payload: Any) -> dict[str, Any]:
    """Build a redacted, JSON-safe lifecycle summary from orchestration data."""
    raw = _as_mapping(payload)
    raw_state = raw.get("state", raw.get("task_state"))
    state = _normalize_state(raw_state)
    unknown_reasons: list[str] = []

    if state is None:
        shown_state = "UNKNOWN"
        if raw_state is None or _enum_value(raw_state).strip() == "":
            unknown_reasons.append(
                "The task payload carries no lifecycle state; reported as UNKNOWN."
            )
        else:
            unknown_reasons.append(
                "The task state "
                f"{_bounded(_enum_value(raw_state), limit=60)!r} is not one of the nine"
                " orchestration states; reported as UNKNOWN."
            )
    else:
        shown_state = state

    completion_raw = raw.get("completion")
    completion = dict(completion_raw) if isinstance(completion_raw, Mapping) else {}
    completion_state_raw = completion.get("state")
    completion_state = _normalize_state(completion_state_raw)
    if completion_state is not None and completion_state != shown_state:
        unknown_reasons.append(
            "Completion state "
            f"{completion_state} disagrees with task state {shown_state};"
            " the disagreement is reported, not hidden."
        )
    if completion_state is None and completion_state_raw not in (None, ""):
        unknown_reasons.append(
            "Completion state is unrecognized; it was not used to claim success."
        )

    if shown_state == "UNKNOWN":
        detail = _bounded(
            completion.get("summary") or completion.get("blocked_reason") or "", limit=240
        )
        if detail:
            unknown_reasons.append(detail)
        else:
            unknown_reasons.append(TASK_STATE_EXPLANATIONS["UNKNOWN"])

    # Never inherit a verified flag from a payload that is not VERIFIED.
    claimed_verified = completion.get("verified") is True
    verified = bool(shown_state == "VERIFIED" and claimed_verified)
    if shown_state == "VERIFIED" and not claimed_verified:
        unknown_reasons.append(
            "Task state is VERIFIED but the completion report does not mark it"
            " verified; verified is shown as false."
        )
    if claimed_verified and shown_state != "VERIFIED":
        unknown_reasons.append(
            "Completion report claims verified, but the task state is"
            f" {shown_state}; verified is shown as false."
        )

    steps_out: list[dict[str, Any]] = []
    external_content_seen = False
    stale_seen = False
    raw_steps = raw.get("steps")
    if isinstance(raw_steps, (list, tuple)):
        for index, step in enumerate(raw_steps):
            if not isinstance(step, Mapping):
                continue
            step_state = _normalize_state(step.get("state"))
            if step_state is None:
                step_state = "UNKNOWN"
                unknown_reasons.append(
                    f"Step {index + 1} has no recognized state; shown as UNKNOWN."
                )
            preview = step.get("content_preview")
            preview_len = len(preview) if isinstance(preview, str) else 0
            if preview_len:
                external_content_seen = True
            stale = bool(step.get("stale_observation"))
            if stale:
                stale_seen = True
            failure_category = _bounded(step.get("failure_category"), limit=80)
            error = _bounded(step.get("error"), limit=200)
            evidence = step.get("evidence")
            evidence_keys = (
                sorted(_bounded(key, limit=60) for key in evidence.keys())
                if isinstance(evidence, Mapping)
                else []
            )
            step_summary: dict[str, Any] = {
                "index": step.get("index", index + 1),
                "step_id": _bounded(step.get("step_id"), limit=80),
                "capability": _bounded(step.get("capability"), limit=80),
                "tool": _bounded(step.get("tool"), limit=80),
                "state": step_state,
                "state_explanation": TASK_STATE_EXPLANATIONS[step_state],
                "execution_status": _bounded(step.get("execution_status"), limit=40)
                or "not_run",
                "verification_status": _bounded(
                    step.get("verification_status"), limit=40
                )
                or "not_run",
                "verifier": _bounded(step.get("verifier"), limit=80),
                "error": error,
                "failure_category": failure_category,
                "failure_explanation": (
                    explain_failure(failure_category, error)
                    if (failure_category or error)
                    else ""
                ),
                "confirmation": _safe_confirmation(step.get("confirmation")),
                "stale_observation": stale,
                "external_output_withheld": preview_len > 0,
                "external_output_chars": preview_len,
                "untrusted_output": bool(step.get("untrusted_output")),
                "expected_active_window": _bounded(
                    step.get("expected_active_window"), limit=120
                ),
                "evidence_keys": evidence_keys,
                "has_receipt": step.get("receipt") is not None,
            }
            if step_state == "UNKNOWN":
                reason = error or _bounded(step.get("verification_status"), limit=40)
                unknown_reasons.append(
                    f"Step {step_summary['index']} outcome is UNKNOWN"
                    + (f": {reason}" if reason else ".")
                )
            steps_out.append(step_summary)

    if stale_seen:
        unknown_reasons.append(
            "At least one step used a stale observation; its evidence may not"
            " describe the current screen."
        )

    transitions_out: list[dict[str, Any]] = []
    raw_transitions = raw.get("transitions")
    if isinstance(raw_transitions, (list, tuple)):
        for item in raw_transitions:
            if not isinstance(item, Mapping):
                continue
            t_state = _normalize_state(item.get("state")) or "UNKNOWN"
            transitions_out.append(
                {
                    "state": t_state,
                    "reason": _bounded(item.get("reason"), limit=200),
                    "timestamp": item.get("timestamp")
                    if isinstance(item.get("timestamp"), (int, float))
                    else None,
                }
            )

    receipts_raw = raw.get("receipts")
    receipts_out: list[dict[str, Any]] = []
    if isinstance(receipts_raw, (list, tuple)):
        for item in receipts_raw:
            summary = summarize_receipt(item)
            if summary["presentation_state"] == "unknown":
                unknown_reasons.append(
                    f"Receipt {summary.get('operation_id_short') or '?'} has an"
                    " incomplete/unknown execution or verification outcome."
                )
            receipts_out.append(summary)

    observations_raw = raw.get("observations")
    observations_count = (
        len(observations_raw) if isinstance(observations_raw, (list, tuple)) else 0
    )

    out: dict[str, Any] = {
        "task_id": _bounded(raw.get("task_id"), limit=120),
        "goal": _bounded(raw.get("goal"), limit=240),
        "state": shown_state,
        "state_explanation": TASK_STATE_EXPLANATIONS[shown_state],
        "verified": verified,
        "completion": {
            "state": completion_state or ("UNKNOWN" if completion_state_raw else ""),
            "summary": _bounded(completion.get("summary"), limit=300),
            "blocked_reason": _bounded(completion.get("blocked_reason"), limit=240),
            "verification_summary": _bounded(
                completion.get("verification_summary"), limit=240
            ),
            "steps_total": _int_or_zero(completion.get("steps_total")),
            "steps_completed": _int_or_zero(completion.get("steps_completed")),
            "steps_verified": _int_or_zero(completion.get("steps_verified")),
            "steps_blocked": _int_or_zero(completion.get("steps_blocked")),
            "steps_failed": _int_or_zero(completion.get("steps_failed")),
            "steps_unknown": _int_or_zero(completion.get("steps_unknown")),
            "untrusted_content_used_for_control": bool(
                completion.get("untrusted_content_used_for_control")
            ),
        },
        "steps": steps_out,
        "transitions": transitions_out,
        "receipts": receipts_out,
        "observations_count": observations_count,
        "external_content_withheld": external_content_seen,
        "unknown_reasons": _dedupe(unknown_reasons),
        "states": list(REQUIRED_TASK_STATES),
    }
    return out


def _int_or_zero(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _dedupe(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def format_task_summary(summary: Mapping[str, Any]) -> str:
    """Render a summarized task lifecycle for terminal display."""
    lines: list[str] = []
    task_id = summary.get("task_id") or "(no task id)"
    lines.append(f"Task {task_id}")
    goal = summary.get("goal")
    if goal:
        lines.append(f"Goal: {goal}")
    state = summary.get("state") or "UNKNOWN"
    lines.append(f"State: {state} - {summary.get('state_explanation', '')}")
    lines.append(f"Verified: {'yes' if summary.get('verified') else 'no'}")
    completion = summary.get("completion") or {}
    if completion.get("summary"):
        lines.append(f"Summary: {completion['summary']}")
    if completion.get("blocked_reason"):
        lines.append(f"Blocked reason: {completion['blocked_reason']}")
    if completion.get("verification_summary"):
        lines.append(f"Verification: {completion['verification_summary']}")
    if completion.get("steps_total"):
        lines.append(
            "Steps: {total} total, {done} completed, {ver} verified, {blk} blocked,"
            " {fail} failed, {unk} unknown".format(
                total=completion.get("steps_total", 0),
                done=completion.get("steps_completed", 0),
                ver=completion.get("steps_verified", 0),
                blk=completion.get("steps_blocked", 0),
                fail=completion.get("steps_failed", 0),
                unk=completion.get("steps_unknown", 0),
            )
        )
    if completion.get("untrusted_content_used_for_control"):
        lines.append(
            "Safety: untrusted external content was used for control in this run."
        )

    steps = summary.get("steps") or []
    if steps:
        lines.append("Steps:")
        for step in steps:
            lines.append(
                f"  {step.get('index')}. [{step.get('state')}]"
                f" {step.get('capability') or '?'} via {step.get('tool') or '?'}"
                f" (execution {step.get('execution_status')},"
                f" verification {step.get('verification_status')})"
            )
            lines.append(f"     Meaning: {step.get('state_explanation', '')}")
            if step.get("error"):
                lines.append(f"     Failure: {step.get('failure_explanation')}")
            confirmation = step.get("confirmation")
            if isinstance(confirmation, Mapping) and confirmation:
                cid = confirmation.get("confirmation_id", "")
                cstatus = confirmation.get("status", "")
                lines.append(
                    "     Confirmation:"
                    f" {cid or 'recorded'}{' (' + cstatus + ')' if cstatus else ''}"
                )
            if step.get("stale_observation"):
                lines.append("     Observation: stale (may not match current screen)")
            if step.get("external_output_withheld"):
                lines.append(
                    "     Output: external content withheld"
                    f" ({step.get('external_output_chars', 0)} chars)"
                )

    transitions = summary.get("transitions") or []
    if transitions:
        lines.append("Lifecycle transitions:")
        for item in transitions:
            lines.append(
                f"  {item.get('state')}: {item.get('reason') or '(no reason recorded)'}"
            )

    receipts = summary.get("receipts") or []
    if receipts:
        lines.append("Operation receipts:")
        for receipt in receipts:
            for line in format_receipt_lines(receipt):
                lines.append(f"  {line}")

    if summary.get("observations_count"):
        lines.append(
            f"Observations recorded: {summary['observations_count']} (content withheld)"
        )

    unknown_reasons = summary.get("unknown_reasons") or []
    if unknown_reasons:
        lines.append("UNKNOWN / unresolved explanations:")
        for reason in unknown_reasons:
            lines.append(f"  - {reason}")
    return "\n".join(lines)


def format_task_payload(payload: Any) -> str:
    """Convenience wrapper: orchestration payload -> user-visible text."""
    return format_task_summary(summarize_task(payload))


def read_recent_receipts(history_db: Any, *, limit: int = 20) -> dict[str, Any]:
    """Read recent operation receipts from ``history.db`` strictly read-only."""
    bounded_limit = max(1, min(int(limit), 200))
    rows, status, detail = readonly_query(
        history_db,
        """
        SELECT operation_id, parent_task_id, project, operation_type,
               responsible, execution_status, verification_status,
               verification_receipt_id, requested_action, error,
               failure_category, timestamp
        FROM operation_receipts
        ORDER BY timestamp DESC
        LIMIT ?
        """,
        (bounded_limit,),
        limit=bounded_limit,
    )
    receipts = [summarize_receipt(dict(row)) for row in rows]
    return {
        "readonly": True,
        "status": status,
        "detail": detail,
        "receipts": receipts,
    }


def format_receipt_listing(payload: Mapping[str, Any]) -> str:
    lines = ["Operation receipts (read-only)"]
    status = payload.get("status")
    if status != READONLY_STATUS_OK:
        lines.append(f"Source: {status or 'unknown'}")
        detail = payload.get("detail")
        if detail:
            lines.append(f"Detail: {detail}")
        if status == "not_present":
            lines.append("No operation receipts recorded yet.")
        return "\n".join(lines)
    receipts = payload.get("receipts") or []
    if not receipts:
        lines.append("No operation receipts recorded.")
        return "\n".join(lines)
    for receipt in receipts:
        lines.extend(format_receipt_lines(receipt))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Capability / permission / backend availability (read-only)
# ---------------------------------------------------------------------------


def _config_gate(category: str, config: Any) -> dict[str, Any]:
    tools_cfg = getattr(config, "tools", None)
    if category == "browser":
        enabled = bool(getattr(getattr(tools_cfg, "browser", None), "enabled", False))
        return {
            "section": "tools.browser",
            "key": "enabled",
            "value": enabled,
            "allowed": enabled,
            "note": (
                "browser tools are allowed for a run"
                if enabled
                else "browser tools are opt-in and disabled by default"
            ),
        }
    if category == "desktop":
        enabled = bool(getattr(getattr(tools_cfg, "desktop", None), "enabled", False))
        return {
            "section": "tools.desktop",
            "key": "enabled",
            "value": enabled,
            "allowed": enabled,
            "note": (
                "desktop tools are allowed for a run"
                if enabled
                else "desktop tools are opt-in and disabled by default"
            ),
        }
    return {
        "section": "",
        "key": "",
        "value": True,
        "allowed": True,
        "note": "not gated by a computer-access section",
    }


def collect_tool_capability_rows(
    config: Any,
    *,
    categories: Sequence[str] = ("desktop", "browser"),
) -> list[dict[str, Any]]:
    """Read tool specs and report required capabilities and confirmation needs."""
    try:
        import openjarvis.tools  # noqa: F401  (triggers registration)
        from openjarvis.core.registry import ToolRegistry
    except Exception as exc:  # noqa: BLE001 - inspection must not crash
        return [
            {
                "error": _bounded(f"{type(exc).__name__}: {exc}", limit=160),
            }
        ]

    enforce_confirmation = bool(
        getattr(
            getattr(config, "security", None),
            "enforce_tool_confirmation",
            True,
        )
    )
    wanted = set(categories)
    rows: list[dict[str, Any]] = []
    for key in sorted(ToolRegistry.keys()):
        try:
            entry = ToolRegistry.get(key)
            # Read only declarative spec metadata. Constructing arbitrary tools
            # can read global configuration or allocate runtime resources,
            # which a read-only status view must never trigger.
            instance = entry.__new__(entry) if isinstance(entry, type) else entry
            spec = getattr(instance, "spec", None)
        except Exception:
            continue
        if spec is None:
            continue
        category = str(getattr(spec, "category", "") or "")
        if category not in wanted:
            continue
        capabilities = [
            _bounded(cap, limit=60)
            for cap in (getattr(spec, "required_capabilities", None) or [])
            if str(cap).strip()
        ]
        requires_confirmation = bool(
            getattr(spec, "requires_confirmation", False)
        )
        rows.append(
            {
                "name": _bounded(getattr(spec, "name", key) or key, limit=80),
                "category": category,
                "description": _bounded(getattr(spec, "description", ""), limit=200),
                "required_capabilities": sorted(set(capabilities)),
                "requires_confirmation": requires_confirmation,
                "confirmation_enforced": enforce_confirmation,
                "confirmation_effect": (
                    "explicit approval required before each call"
                    if requires_confirmation and enforce_confirmation
                    else "confirmation disabled globally (security.enforce_tool_confirmation = false)"
                    if requires_confirmation
                    else "no confirmation gate declared"
                ),
                "config_gate": _config_gate(category, config),
            }
        )
    return rows


def collect_computer_status(config: Any) -> dict[str, Any]:
    """Read-only view of computer config, capability gates and backend status.

    Creates no files and starts no browser or desktop capture.  The backend
    probes only report static availability facts.
    """
    tools_cfg = getattr(config, "tools", None)
    desktop_cfg = getattr(tools_cfg, "desktop", None)
    browser_cfg = getattr(tools_cfg, "browser", None)

    desktop_backend: dict[str, Any]
    try:
        from openjarvis.tools.desktop import get_desktop_backend

        capability = get_desktop_backend().capability()
        if not isinstance(capability, Mapping):
            capability = {}
        simulated = bool(capability.get("simulated"))
        desktop_backend = {
            "backend": _bounded(capability.get("backend", "unknown"), limit=80)
            or "unknown",
            "available": bool(capability.get("available")),
            "ocr_available": bool(capability.get("ocr_available")),
            "simulated": simulated,
            "mode": "simulated fixture (no real desktop accessed)"
            if simulated
            else "real backend",
            "platform": _bounded(capability.get("platform", ""), limit=40),
            "reason": _bounded(capability.get("reason", ""), limit=200),
            "status": "reported",
        }
    except Exception as exc:  # noqa: BLE001 - report UNKNOWN, never healthy
        desktop_backend = {
            "backend": "unknown",
            "available": False,
            "ocr_available": False,
            "simulated": False,
            "mode": "unknown",
            "platform": "",
            "reason": _bounded(f"{type(exc).__name__}: {exc}", limit=200),
            "status": "unknown",
        }

    browser_backend: dict[str, Any]
    try:
        from openjarvis.tools.browser import browser_capability

        capability = browser_capability()
        if not isinstance(capability, Mapping):
            capability = {}
        simulated = bool(capability.get("simulated"))
        browser_backend = {
            "backend": _bounded(capability.get("backend", "unknown"), limit=80)
            or "unknown",
            "available": bool(capability.get("available")),
            "initialized": bool(capability.get("initialized")),
            "simulated": simulated,
            "mode": "simulated fixture (no real browser accessed)"
            if simulated
            else "real backend",
            "reason": _bounded(capability.get("reason", ""), limit=200),
            "status": "reported",
        }
    except Exception as exc:  # noqa: BLE001 - report UNKNOWN, never healthy
        browser_backend = {
            "backend": "unknown",
            "available": False,
            "initialized": False,
            "simulated": False,
            "mode": "unknown",
            "reason": _bounded(f"{type(exc).__name__}: {exc}", limit=200),
            "status": "unknown",
        }

    enforce_confirmation = bool(
        getattr(
            getattr(config, "security", None),
            "enforce_tool_confirmation",
            True,
        )
    )

    configuration: dict[str, Any] = {
        "path": "",
        "present": False,
        "status": "unknown",
        "detail": "Configuration source could not be determined.",
    }
    try:
        config_path = getattr(config, "_config_path", None)
        if config_path is None:
            from openjarvis.core.paths import get_config_path

            config_path = get_config_path()
        config_path = Path(config_path)
        present = config_path.is_file()
        configuration = {
            "path": _bounded(str(config_path), limit=300),
            "present": present,
            "status": "loaded" if present else "missing",
            "detail": (
                "Configuration file loaded."
                if present
                else "No config file exists at this path; built-in defaults are in"
                " effect and nothing was created."
            ),
        }
    except Exception as exc:  # noqa: BLE001 - represent missing source safely
        configuration["detail"] = _bounded(
            f"Configuration source unavailable: {type(exc).__name__}: {exc}",
            limit=200,
        )

    return {
        "readonly": True,
        "configuration": configuration,
        "desktop": {
            "config": {
                "enabled": bool(getattr(desktop_cfg, "enabled", False)),
                "max_width": getattr(desktop_cfg, "max_width", None),
                "max_height": getattr(desktop_cfg, "max_height", None),
                "timeout_seconds": getattr(desktop_cfg, "timeout_seconds", None),
                "allow_ocr": bool(getattr(desktop_cfg, "allow_ocr", True)),
            },
            "gate": _config_gate("desktop", config),
            "backend": desktop_backend,
        },
        "browser": {
            "config": {
                "enabled": bool(getattr(browser_cfg, "enabled", False)),
                "headless": bool(getattr(browser_cfg, "headless", True)),
                "timeout_ms": getattr(browser_cfg, "timeout_ms", None),
                "viewport_width": getattr(browser_cfg, "viewport_width", None),
                "viewport_height": getattr(browser_cfg, "viewport_height", None),
                "search_url_configured": bool(
                    getattr(browser_cfg, "search_url_template", "")
                ),
            },
            "gate": _config_gate("browser", config),
            "backend": browser_backend,
        },
        "confirmation": {
            "enforced": enforce_confirmation,
            "prompt_default": "deny",
            "single_use": True,
            "note": (
                "Consequential tools require explicit approval; a missing,"
                " denied or expired answer refuses the call."
                if enforce_confirmation
                else "security.enforce_tool_confirmation is false: tools that"
                " declare confirmation run without prompting and record a skipped"
                " confirmation."
            ),
        },
        "tools": collect_tool_capability_rows(config),
        "task_states": list(REQUIRED_TASK_STATES),
        "status_transport": {
            "approved_direction": (
                "per-component atomic JSON status snapshots (Mission 7H Option A)"
            ),
            "implemented": False,
            "detail": (
                "No runtime status publisher exists yet (the Mission 7H"
                " read-only v1 validator/reader is implemented; publishers remain"
                " unauthorized). This view is derived from live configuration and"
                " read-only backend capability probes; it writes no status file and"
                " is not a competing transport."
            ),
        },
    }


def format_computer_status(status: Mapping[str, Any]) -> str:
    """Render the status mapping as plain terminal text."""
    lines = ["Computer intelligence status (read-only)"]
    configuration = status.get("configuration") or {}
    if configuration.get("status") == "loaded":
        lines.append(
            f"Configuration: loaded from {configuration.get('path', '')}".rstrip()
        )
    elif configuration.get("status") == "missing":
        lines.append(
            f"Configuration: missing at {configuration.get('path', '')}"
            " (defaults in use; nothing was created)".replace("  ", " ").rstrip()
        )
    elif configuration.get("detail"):
        lines.append(f"Configuration: {configuration['detail']}")
    desktop = status.get("desktop") or {}
    d_cfg = desktop.get("config") or {}
    d_back = desktop.get("backend") or {}
    lines.append(
        "Desktop access: "
        + ("enabled" if d_cfg.get("enabled") else "disabled")
        + " ([tools.desktop].enabled = "
        + ("true" if d_cfg.get("enabled") else "false")
        + ")"
    )
    lines.append(
        "Desktop backend: {backend}; available: {avail}; OCR available: {ocr};"
        " mode: {mode}".format(
            backend=d_back.get("backend", "unknown"),
            avail="yes" if d_back.get("available") else "no",
            ocr="yes" if d_back.get("ocr_available") else "no",
            mode=d_back.get("mode", "unknown"),
        )
    )
    if d_back.get("reason"):
        lines.append(f"  Reason: {d_back['reason']}")
    lines.append(
        "Desktop limits: {w}x{h}; OCR configured: {ocr}; timeout: {timeout}s".format(
            w=d_cfg.get("max_width"),
            h=d_cfg.get("max_height"),
            ocr="enabled" if d_cfg.get("allow_ocr") else "disabled",
            timeout=d_cfg.get("timeout_seconds"),
        )
    )

    browser = status.get("browser") or {}
    b_cfg = browser.get("config") or {}
    b_back = browser.get("backend") or {}
    lines.append(
        "Browser access: "
        + ("enabled" if b_cfg.get("enabled") else "disabled")
        + " ([tools.browser].enabled = "
        + ("true" if b_cfg.get("enabled") else "false")
        + ")"
    )
    lines.append(
        "Browser backend: {backend}; available: {avail}; initialized: {init};"
        " mode: {mode}".format(
            backend=b_back.get("backend", "unknown"),
            avail="yes" if b_back.get("available") else "no",
            init="yes" if b_back.get("initialized") else "no",
            mode=b_back.get("mode", "unknown"),
        )
    )
    if b_back.get("reason"):
        lines.append(f"  Reason: {b_back['reason']}")
    lines.append(
        "Browser settings: headless={headless}; timeout={timeout}ms;"
        " viewport={w}x{h}; search template configured={search}".format(
            headless="yes" if b_cfg.get("headless") else "no",
            timeout=b_cfg.get("timeout_ms"),
            w=b_cfg.get("viewport_width"),
            h=b_cfg.get("viewport_height"),
            search="yes" if b_cfg.get("search_url_configured") else "no",
        )
    )

    confirmation = status.get("confirmation") or {}
    lines.append(
        "Confirmation: enforced={enforced}; default answer={default};"
        " single-use={single}".format(
            enforced="yes" if confirmation.get("enforced") else "no",
            default=confirmation.get("prompt_default", "deny"),
            single="yes" if confirmation.get("single_use") else "no",
        )
    )
    lines.append(f"  {confirmation.get('note', '')}")

    tools = status.get("tools") or []
    if tools:
        lines.append("Computer tools:")
        for row in tools:
            if "error" in row:
                lines.append(f"  - tool registry unavailable: {row['error']}")
                continue
            caps = ", ".join(row.get("required_capabilities") or []) or "none"
            gate = row.get("config_gate") or {}
            lines.append(
                f"  - {row.get('name')} [{row.get('category')}]: capabilities"
                f" {caps}; requires_confirmation="
                f"{'yes' if row.get('requires_confirmation') else 'no'};"
                f" config gate={'allowed' if gate.get('allowed') else 'disabled'}"
            )

    lines.append(
        "Task states: " + ", ".join(status.get("task_states") or REQUIRED_TASK_STATES)
    )
    transport = status.get("status_transport") or {}
    lines.append(
        "Status transport: {direction}; implemented={implemented}".format(
            direction=transport.get("approved_direction", "unknown"),
            implemented="yes" if transport.get("implemented") else "no",
        )
    )
    if transport.get("detail"):
        lines.append(f"  {transport['detail']}")
    return "\n".join(lines)


__all__ = [
    "FAILURE_EXPLANATIONS",
    "REQUIRED_TASK_STATES",
    "TASK_STATE_EXPLANATIONS",
    "collect_computer_status",
    "collect_tool_capability_rows",
    "explain_failure",
    "explain_task_state",
    "format_computer_status",
    "format_receipt_lines",
    "format_receipt_listing",
    "format_receipts",
    "format_task_payload",
    "format_task_summary",
    "read_recent_receipts",
    "summarize_receipt",
    "summarize_task",
]
