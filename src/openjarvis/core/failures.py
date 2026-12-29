"""Structured failure classification and retry safety.

Phase 3 reported failures as free text: a step carried ``error`` and the UI
printed it.  That is honest but not actionable, and it gave the retry logic no
way to answer the only question that matters before a second attempt: *could
this call have already changed something?*

Every failure is classified into one category, with a stable message and an
explicit retry safety verdict.  The verdict is derived from the operation, not
from the error text: retrying a failed read is harmless, retrying a failed
write may duplicate it.  Anything not positively known to be read-only is
``unknown`` and is **not** retried automatically.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional

# -- categories -------------------------------------------------------------

CATEGORY_TIMEOUT = "timeout"
CATEGORY_INVALID_INPUT = "invalid_input"
CATEGORY_PERMISSION_DENIED = "permission_denied"
CATEGORY_TOOL_UNAVAILABLE = "tool_unavailable"
CATEGORY_RESOURCE_EXHAUSTED = "resource_exhausted"
CATEGORY_VERIFICATION_MISMATCH = "verification_mismatch"
CATEGORY_DEPENDENCY_FAILED = "dependency_failed"
CATEGORY_PROCESS_INTERRUPTED = "process_interrupted"
CATEGORY_TOOL_ERROR = "tool_error"
CATEGORY_UNKNOWN = "unknown"

CATEGORIES = (
    CATEGORY_TIMEOUT,
    CATEGORY_INVALID_INPUT,
    CATEGORY_PERMISSION_DENIED,
    CATEGORY_TOOL_UNAVAILABLE,
    CATEGORY_RESOURCE_EXHAUSTED,
    CATEGORY_VERIFICATION_MISMATCH,
    CATEGORY_DEPENDENCY_FAILED,
    CATEGORY_PROCESS_INTERRUPTED,
    CATEGORY_TOOL_ERROR,
    CATEGORY_UNKNOWN,
)

# -- retry safety -----------------------------------------------------------

RETRY_SAFE = "safe"
RETRY_UNSAFE = "unsafe"
RETRY_UNKNOWN = "unknown"

#: Operations whose entire contract is to read.  Retrying one cannot duplicate
#: an effect, so a failure here is safe to attempt again.  This is an allowlist
#: on purpose: a new tool is unsafe until someone states otherwise.
READ_ONLY_TOOLS = frozenset(
    {
        "calculator",
        "file_read",
        "web_search",
        "retrieval",
        "knowledge_search",
        "think",
        "weather",
        "fx_macro",
        "pdf_tool",
        "db_query",
    }
)

#: Tools that can change something outside the process, listed so a prose tool
#: name ("Use the calculator tool") cannot accidentally match a read-only
#: substring rule while the real target is a writer.
WRITING_TOOLS = frozenset(
    {
        "file_write",
        "apply_patch",
        "git",
        "shell_exec",
        "docker_shell_exec",
        "browser",
        "http_request",
        "code_interpreter",
        "image_tool",
        "text_to_speech",
        "reminder_tools",
        "agent_tools",
    }
)

_TIMEOUT_PATTERNS = ("timed out", "timeout", "time out")
_PERMISSION_PATTERNS = (
    "permission denied",
    "access denied",
    "not permitted",
    "not allowed",
    "requires confirmation",
    "confirmation refused",
    "user declined",
    "denied by policy",
    "outside allowed",
    "allowed_dirs",
    "blocked by policy",
)
_UNAVAILABLE_PATTERNS = (
    "unknown tool",
    "tool not found",
    "no such tool",
    "not installed",
    "is not registered",
    "unavailable",
    "requires playwright",
    "install the browser extra",
    "not available in this build",
)
_RESOURCE_PATTERNS = (
    "resourceexhausted",
    "resourcebusy",
    "resource exhausted",
    "resource busy",
    "no resource concurrency slot",
    "ram headroom is below",
)
_INVALID_PATTERNS = (
    "invalid argument",
    "invalid input",
    "missing required",
    "required argument",
    "could not parse",
    "parse error",
    "bad request",
    "validation error",
    "unexpected keyword",
    "expects a",
)
_INTERRUPTED_PATTERNS = (
    "interrupted",
    "cancelled",
    "canceled",
    "shutting down",
    "process exited",
)


def _contains(text: str, patterns: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(pattern in lowered for pattern in patterns)


def _normalise_tool(tool_name: str) -> str:
    return re.sub(r"[^a-z0-9_]+", " ", (tool_name or "").lower()).strip()


def retry_safety_for(tool_name: str) -> str:
    """Return ``safe``/``unsafe``/``unknown`` for the operation named.

    An exact registry name wins.  Otherwise a known writer mentioned in the
    text makes the operation unsafe before a known reader is considered: a
    prose name such as "the file_write tool, not calculator" must not read as
    a calculator call.
    """
    name = (tool_name or "").strip().lower()
    if name in READ_ONLY_TOOLS:
        return RETRY_SAFE
    if name in WRITING_TOOLS:
        return RETRY_UNSAFE
    padded = f" {_normalise_tool(name)} "
    for writer in WRITING_TOOLS:
        if f" {writer} " in padded:
            return RETRY_UNSAFE
    for reader in READ_ONLY_TOOLS:
        if f" {reader} " in padded:
            return RETRY_SAFE
    return RETRY_UNKNOWN


@dataclass(frozen=True, slots=True)
class Failure:
    """One classified failure, with a verdict a retry loop can act on."""

    category: str
    message: str
    retry_safety: str
    retryable: bool
    detail: str = ""
    correlation_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "category": self.category,
            "message": self.message,
            "retry_safety": self.retry_safety,
            "retryable": self.retryable,
        }
        if self.detail:
            out["detail"] = self.detail
        if self.correlation_id:
            out["correlation_id"] = self.correlation_id
        return out


def correlation_id(
    *,
    task_id: str = "",
    step_index: Optional[int] = None,
    operation_id: str = "",
) -> str:
    """Return the stable ``task/step/operation`` correlation id.

    The format is deliberately readable in a log line: ``task`` is the
    orchestrated run (or ``untasked``), ``stepN`` identifies the plan step,
    and the final segment is the operation receipt id when one exists.  No
    value is invented; absent parts are omitted.
    """
    task = task_id.strip() if isinstance(task_id, str) and task_id.strip() else "untasked"
    parts = [task]
    if isinstance(step_index, int) and step_index > 0:
        parts.append(f"step{step_index}")
    if isinstance(operation_id, str) and operation_id:
        parts.append(operation_id)
    return "/".join(parts)


def _message(category: str, tool: str, detail: str, safety: str) -> str:
    subject = tool or "the operation"
    if category == CATEGORY_TIMEOUT:
        if safety == RETRY_SAFE:
            return (
                f"{subject} timed out; retrying is safe because it has no "
                "side effects."
            )
        return (
            f"{subject} timed out. Its effect is unknown, so it was not retried "
            "automatically; check the target before trying again."
        )
    if category == CATEGORY_PERMISSION_DENIED:
        return (
            f"{subject} was denied by policy. Grant access or choose a "
            "permitted path."
        )
    if category == CATEGORY_TOOL_UNAVAILABLE:
        return (
            f"{subject} is not available in this build. Install or enable it, "
            "or use a different tool."
        )
    if category == CATEGORY_RESOURCE_EXHAUSTED:
        return (
            f"{subject} could not start because system resources are "
            "exhausted. Wait for active work to finish or free RAM."
        )
    if category == CATEGORY_INVALID_INPUT:
        return f"{subject} rejected its input. Fix the arguments before retrying."
    if category == CATEGORY_VERIFICATION_MISMATCH:
        return (
            f"{subject} ran but independent verification disagreed. The effect "
            "may be partial; inspect it before retrying."
        )
    if category == CATEGORY_DEPENDENCY_FAILED:
        return (
            f"{subject} was not attempted because a dependency did not finish. "
            "Resolve the dependency first."
        )
    if category == CATEGORY_PROCESS_INTERRUPTED:
        return (
            f"{subject} was interrupted before it reported a result. Its effect "
            "is unknown; inspect the target before retrying."
        )
    if detail:
        return f"{subject} failed: {detail}"
    return f"{subject} failed."


def classify_failure(
    *,
    error: str = "",
    tool_name: str = "",
    execution_status: str = "",
    verification_status: str = "",
    blocked: bool = False,
    timed_out: bool = False,
    category_hint: str = "",
    correlation: str = "",
) -> Optional[Failure]:
    """Classify one failed operation, or return None when it did not fail.

    ``category_hint`` is accepted only from an internal caller that knows more
    than the text does (for example the coordinator knows a step was blocked).
    A recognized hint is still subject to the same retry-safety rules.
    """
    error = error if isinstance(error, str) else str(error or "")
    detail = error.strip()[:300]
    safety = retry_safety_for(tool_name)

    if blocked:
        category = CATEGORY_DEPENDENCY_FAILED
    elif category_hint in CATEGORIES:
        category = category_hint
    elif _contains(detail, _RESOURCE_PATTERNS):
        category = CATEGORY_RESOURCE_EXHAUSTED
    elif timed_out or _contains(detail, _TIMEOUT_PATTERNS):
        category = CATEGORY_TIMEOUT
    elif verification_status == "verification_failed":
        category = CATEGORY_VERIFICATION_MISMATCH
    elif _contains(detail, _PERMISSION_PATTERNS):
        category = CATEGORY_PERMISSION_DENIED
    elif _contains(detail, _UNAVAILABLE_PATTERNS):
        category = CATEGORY_TOOL_UNAVAILABLE
    elif _contains(detail, _INTERRUPTED_PATTERNS):
        category = CATEGORY_PROCESS_INTERRUPTED
    elif _contains(detail, _INVALID_PATTERNS):
        category = CATEGORY_INVALID_INPUT
    elif execution_status == "failed":
        category = CATEGORY_TOOL_ERROR
    elif error:
        category = CATEGORY_UNKNOWN
    else:
        return None

    retryable = _is_retryable(category, safety)
    return Failure(
        category=category,
        message=_message(category, tool_name.strip(), detail, safety),
        retry_safety=safety,
        retryable=retryable,
        detail=detail,
        correlation_id=correlation,
    )


def _is_retryable(category: str, safety: str) -> bool:
    if safety != RETRY_SAFE:
        # Retrying something that may have already had an effect can duplicate
        # it. "unknown" is treated exactly as strictly as "unsafe".
        return False
    if category in (
        CATEGORY_TIMEOUT,
        CATEGORY_INVALID_INPUT,
        CATEGORY_TOOL_ERROR,
    ):
        return True
    # A failed verification on a *read-only* operation is retryable: the
    # first attempt left no external effect, and recomputing is the point.
    if category == CATEGORY_VERIFICATION_MISMATCH:
        return True
    return False


def may_retry(failure: Optional[Failure]) -> bool:
    """Whether an automatic second attempt is allowed.

    Only an explicitly safe, explicitly retryable failure qualifies.  A
    missing classification is a no.
    """
    if not isinstance(failure, Failure):
        return False
    return failure.retryable and failure.retry_safety == RETRY_SAFE


#: Categories where the tool provably never ran, so a corrective retry cannot
#: duplicate an external effect.
_NO_EFFECT_CATEGORIES = frozenset(
    {
        CATEGORY_INVALID_INPUT,
        CATEGORY_TOOL_UNAVAILABLE,
        CATEGORY_RESOURCE_EXHAUSTED,
        CATEGORY_PERMISSION_DENIED,
    }
)


def retry_can_duplicate_effect(failure: Optional[Failure]) -> bool:
    """Whether a second attempt could repeat an effect that may already exist.

    This is the coordinator's retry gate, deliberately narrower than
    :func:`may_retry`: a failed *read* is safe to retry, a call that never ran
    (unknown tool, invalid arguments, denied by policy) is safe because there
    was no effect, and everything else - timeouts, interrupted work, write
    failures, mismatched verification - may have changed something already.
    """
    if not isinstance(failure, Failure):
        return False
    if failure.retry_safety == RETRY_SAFE:
        return False
    if failure.category in _NO_EFFECT_CATEGORIES:
        return False
    return True


def _tool_from_receipt(receipt: Mapping[str, Any]) -> str:
    action = receipt.get("requested_action")
    if isinstance(action, str) and action.strip():
        return action.strip().split(" ", 1)[0]
    responsible = receipt.get("responsible")
    if isinstance(responsible, str) and responsible.startswith("tool:"):
        return responsible[5:]
    return ""


def classify_receipt(receipt: Any) -> Optional[Failure]:
    """Classify a receipt dict or object without trusting caller-supplied proof."""
    if isinstance(receipt, Mapping):
        execution = str(receipt.get("execution_status", ""))
        verification = str(receipt.get("verification_status", ""))
        error = str(receipt.get("error", "") or "")
        tool_name = _tool_from_receipt(receipt)
        parent = str(receipt.get("parent_task_id", "") or "")
        operation = str(receipt.get("operation_id", "") or "")
    else:
        execution = str(getattr(receipt, "execution_status", ""))
        verification = str(getattr(receipt, "verification_status", ""))
        error = str(getattr(receipt, "error", "") or "")
        action = str(getattr(receipt, "requested_action", "") or "")
        tool_name = action.split(" ", 1)[0] if action else ""
        parent = str(getattr(receipt, "parent_task_id", "") or "")
        operation = str(getattr(receipt, "operation_id", "") or "")

    if execution != "failed" and verification != "verification_failed" and not error:
        return None
    return classify_failure(
        error=error,
        tool_name=tool_name,
        execution_status=execution,
        verification_status=verification,
        correlation=correlation_id(task_id=parent, operation_id=operation),
    )


__all__ = [
    "CATEGORIES",
    "CATEGORY_DEPENDENCY_FAILED",
    "CATEGORY_INVALID_INPUT",
    "CATEGORY_PERMISSION_DENIED",
    "CATEGORY_PROCESS_INTERRUPTED",
    "CATEGORY_RESOURCE_EXHAUSTED",
    "CATEGORY_TIMEOUT",
    "CATEGORY_TOOL_ERROR",
    "CATEGORY_TOOL_UNAVAILABLE",
    "CATEGORY_UNKNOWN",
    "CATEGORY_VERIFICATION_MISMATCH",
    "Failure",
    "READ_ONLY_TOOLS",
    "RETRY_SAFE",
    "RETRY_UNKNOWN",
    "RETRY_UNSAFE",
    "WRITING_TOOLS",
    "classify_failure",
    "classify_receipt",
    "correlation_id",
    "may_retry",
    "retry_can_duplicate_effect",
    "retry_safety_for",
]
