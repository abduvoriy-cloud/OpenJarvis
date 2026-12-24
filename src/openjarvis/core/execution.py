"""Unified execution receipts for real-world operations.

Phase 3 makes JARVIS *act*: write files, run research, drive a browser.  Every
one of those actions needs the same answer to four different questions, and
conflating them is how a system learns to lie:

* **Did the call run?**  ``execution_status`` is ``succeeded`` when the tool
  returned ``success=True``.  A returned tool is not a completed task.
* **Was the effect independently observed?**  ``verification_status`` comes
  from :func:`openjarvis.core.verification.resolve_tool_result_verification`,
  the same deny-by-default resolver every display surface already uses.  It is
  ``not_verified`` unless an executor-minted receipt proves a registered
  verifier read the effect back.
* **What was asked for?** ``requested_action`` plus input/output references.
* **Where did that knowledge come from?** ``source_provenance`` records whether
  a URL was actually retrieved, or merely appeared in a search result.

This module deliberately does **not** mint verification receipts.  It wraps the
one already minted by :mod:`openjarvis.tools._stubs` so there is a single proof
system, not two.  ``verification_receipt_id`` is the join key.

An :class:`OperationReceipt` is an ordinary frozen dataclass, so its shape is
forgeable.  Surfaces therefore read receipts from :data:`LEDGER` (which only the
tool executor writes) rather than trusting a receipt a caller attaches to a
result.  The ledger is process-local and bounded; durability is a separate,
explicit attachment (:mod:`openjarvis.core.history`) that writes the same
receipt to SQLite and never becomes a second source of truth.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import logging
import threading
import time
from typing import Any, Iterator
import uuid

from openjarvis.core.types import VerificationStatus
from openjarvis.core.verification import resolve_tool_result_verification

#: Contract generation.  A receipt minted under a different contract must not
#: be displayed as if it meant the same thing.
OPERATION_CONTRACT_ID = "openjarvis.execution.v1"

EXECUTION_SUCCEEDED = "succeeded"
EXECUTION_FAILED = "failed"
#: The step never ran because a dependency did not succeed.  A blocked step is
#: not a failure of its own agent, and it is never a success.
EXECUTION_BLOCKED = "blocked"

VERIFICATION_VERIFIED = "verified"
VERIFICATION_FAILED = "verification_failed"
VERIFICATION_NOT_VERIFIED = "not_verified"

logger = logging.getLogger(__name__)

#: Source retrieval states.  A snippet in a search response is *not* a retrieved
#: source, so it can never be quoted as if the page had been read.
SOURCE_RETRIEVED = "retrieved"
SOURCE_SEARCH_RESULT_ONLY = "search_result_only"
SOURCE_RETRIEVAL_FAILED = "retrieval_failed"

_MAX_REF = 240

#: Tool name -> operation family.  Unknown tools stay ``tool_call``: the receipt
#: reports what it knows, never a guessed category.
_OPERATION_TYPES: dict[str, str] = {
    "file_read": "filesystem_read",
    "workspace_list": "filesystem_read",
    "workspace_search": "filesystem_read",
    "workspace_read": "filesystem_read",
    "workspace_analyze": "filesystem_read",
    "file_write": "filesystem_write",
    "file_patch_preview": "filesystem_read",
    "apply_patch": "filesystem_write",
    "git_status": "git_read",
    "git_diff": "git_read",
    "git_log": "git_read",
    "git_commit": "git_commit",
    "web_search": "research",
    "http_request": "research",
    "browser_navigate": "browser",
    "browser_click": "browser",
    "browser_type": "browser",
    "browser_screenshot": "browser",
    "browser_extract": "browser",
    "desktop_activate": "desktop",
    "desktop_capture": "desktop",
    "desktop_click": "desktop",
    "desktop_context": "desktop",
    "desktop_move": "desktop",
    "desktop_screen": "desktop",
    "desktop_scroll": "desktop",
    "desktop_status": "desktop",
    "desktop_type": "desktop",
    "desktop_understand": "desktop",
    "calculator": "computation",
    "memory_manage": "memory",
    "user_profile_manage": "memory",
    "skill_manage": "memory",
}


def operation_type_for(tool_name: Any) -> str:
    """Return the operation family for *tool_name*, or ``tool_call``."""
    if not isinstance(tool_name, str):
        return "tool_call"
    if tool_name in _OPERATION_TYPES:
        return _OPERATION_TYPES[tool_name]
    if tool_name.startswith("browser_"):
        return "browser"
    if tool_name.startswith("desktop_"):
        return "desktop"
    if tool_name.startswith("git_"):
        return "git_read"
    if tool_name.startswith("kg_"):
        return "memory"
    return "tool_call"


def _safe_ref(value: Any, *, limit: int = _MAX_REF) -> str:
    """Return a short, single-line reference string, or ``""``.

    References are shown to the user and stored in receipts.  They must never
    carry file contents, credentials, or newline-separated payloads: only the
    identifier that lets a human find the artifact again.
    """
    if not isinstance(value, str):
        return ""
    text = value.strip().replace("\r", " ").replace("\n", " ")
    if not text:
        return ""
    return text[:limit]


#: Parameters that identify *what* an operation touched.  Content and payload
#: fields are deliberately absent: a receipt records the target, not the data.
_INPUT_REF_KEYS = (
    "path",
    "file_path",
    "url",
    "query",
    "expression",
    "repo",
    "repo_path",
    "command",
    "selector",
)

_OUTPUT_REF_KEYS = (
    "path",
    "url",
    "file",
    "commit",
    "commit_hash",
    "final_url",
    "title",
)


def _refs(values: Mapping[str, Any], keys: tuple[str, ...]) -> tuple[str, ...]:
    refs: list[str] = []
    for key in keys:
        ref = _safe_ref(values.get(key))
        if ref and ref not in refs:
            refs.append(ref)
    return tuple(refs)


@dataclass(frozen=True, slots=True)
class SourceProvenance:
    """Where one piece of research evidence came from.

    ``status`` is the honest part: ``retrieved`` means the bytes were fetched
    and hashed, ``search_result_only`` means a search engine mentioned the URL
    and nothing more.  A quotation is only meaningful for a retrieved source;
    callers must not fill one in from a snippet.
    """

    url: str
    status: str
    retrieved_at: float = 0.0
    content_sha256: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"url": self.url, "status": self.status}
        if self.retrieved_at:
            out["retrieved_at"] = round(self.retrieved_at, 3)
        if self.content_sha256:
            out["content_sha256"] = self.content_sha256
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass(frozen=True, slots=True)
class OperationReceipt:
    """One operations-level record, joined to the verification receipt."""

    contract_id: str
    operation_id: str
    parent_task_id: str
    project: str
    operation_type: str
    requested_action: str
    execution_status: str
    verification_status: str
    verification_receipt_id: str
    timestamp: float
    responsible: str
    tool_call_id: str
    #: The confirmation that authorised this call, when one was required. A
    #: denied or expired confirmation is still recorded: the receipt says the
    #: work was *blocked*, and this id joins it to the decision that stopped it.
    confirmation_id: str = ""
    input_refs: tuple[str, ...] = ()
    output_refs: tuple[str, ...] = ()
    evidence: tuple[tuple[str, bool], ...] = ()
    error: str = ""
    retry_history: tuple[dict[str, str], ...] = ()
    source_provenance: tuple[SourceProvenance, ...] = ()

    @property
    def verified(self) -> bool:
        """True only for an independently observed successful effect."""
        return (
            self.execution_status == EXECUTION_SUCCEEDED
            and self.verification_status == VERIFICATION_VERIFIED
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "contract_id": self.contract_id,
            "operation_id": self.operation_id,
            "parent_task_id": self.parent_task_id,
            "project": self.project,
            "type": self.operation_type,
            "requested_action": self.requested_action,
            "execution_status": self.execution_status,
            "verification_status": self.verification_status,
            "timestamp": round(self.timestamp, 3),
            "responsible": self.responsible,
            "tool_call_id": self.tool_call_id,
        }
        if self.verification_receipt_id:
            out["verification_receipt_id"] = self.verification_receipt_id
        if self.confirmation_id:
            out["confirmation_id"] = self.confirmation_id
        if self.input_refs:
            out["input_refs"] = list(self.input_refs)
        if self.output_refs:
            out["output_refs"] = list(self.output_refs)
        if self.evidence:
            out["evidence"] = dict(self.evidence)
        if self.error:
            out["error"] = self.error
        if self.retry_history:
            out["retry_history"] = [dict(item) for item in self.retry_history]
        if self.source_provenance:
            out["source_provenance"] = [item.to_dict() for item in self.source_provenance]
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "OperationReceipt":
        """Rebuild a receipt from its exported plain data.

        Used by the durable history store, which must return the *same* typed
        receipt after a restart instead of a loose dict.  Unknown keys are
        ignored.  A missing operation id or timestamp raises ``ValueError``,
        which is how the store recognises a corrupt row; every other field
        degrades to its empty form rather than inventing a value.
        """
        if not isinstance(raw, Mapping):
            raise ValueError("receipt payload is not an object")
        operation_id = raw.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id:
            raise ValueError("receipt payload has no operation_id")
        timestamp = raw.get("timestamp")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            raise ValueError("receipt payload has no timestamp")

        def _text(key: str, limit: int = 0) -> str:
            value = raw.get(key)
            return _safe_ref(value, limit=limit)

        def _strings(key: str) -> tuple[str, ...]:
            value = raw.get(key)
            if not isinstance(value, (list, tuple)):
                return ()
            out: list[str] = []
            for item in value:
                if isinstance(item, str) and item:
                    out.append(item)
            return tuple(out)

        evidence_raw = raw.get("evidence")
        evidence: tuple[tuple[str, bool], ...] = ()
        if isinstance(evidence_raw, Mapping):
            evidence = tuple(
                sorted((str(key), bool(value)) for key, value in evidence_raw.items())
            )

        retry_raw = raw.get("retry_history")
        retry_history: list[dict[str, str]] = []
        if isinstance(retry_raw, (list, tuple)):
            for item in retry_raw:
                if not isinstance(item, Mapping):
                    raise ValueError("receipt retry_history entry is not an object")
                retry_history.append(
                    {str(key): str(value) for key, value in item.items()}
                )

        provenance_raw = raw.get("source_provenance")
        provenance: list[SourceProvenance] = []
        if isinstance(provenance_raw, (list, tuple)):
            for item in provenance_raw:
                if not isinstance(item, Mapping):
                    raise ValueError("receipt source_provenance entry is not an object")
                url = _safe_ref(item.get("url"), limit=2000)
                status = _safe_ref(item.get("status"), limit=40)
                if not url or not status:
                    raise ValueError("receipt source_provenance entry is incomplete")
                retrieved_at = item.get("retrieved_at")
                provenance.append(
                    SourceProvenance(
                        url=url,
                        status=status,
                        retrieved_at=(
                            float(retrieved_at)
                            if isinstance(retrieved_at, (int, float))
                            and not isinstance(retrieved_at, bool)
                            else 0.0
                        ),
                        content_sha256=_safe_ref(item.get("content_sha256"), limit=64),
                        detail=_safe_ref(item.get("detail"), limit=200),
                    )
                )

        return cls(
            contract_id=_text("contract_id", 80) or OPERATION_CONTRACT_ID,
            operation_id=operation_id,
            parent_task_id=_text("parent_task_id", 120),
            project=_text("project", 120),
            operation_type=_text("type", 60) or _text("operation_type", 60),
            requested_action=_text("requested_action", 200),
            execution_status=_text("execution_status", 40),
            verification_status=_text("verification_status", 40),
            verification_receipt_id=_text("verification_receipt_id", 120),
            timestamp=float(timestamp),
            responsible=_text("responsible", 120),
            tool_call_id=_text("tool_call_id", 80),
            confirmation_id=_text("confirmation_id", 80),
            input_refs=_strings("input_refs"),
            output_refs=_strings("output_refs"),
            evidence=evidence,
            error=_text("error", 300),
            retry_history=tuple(retry_history),
            source_provenance=tuple(provenance),
        )


@dataclass(frozen=True, slots=True)
class OperationContext:
    """Ambient identity attached to every tool call in a request.

    Set by the coordinator (one task per orchestrated run) and by ``jarvis ask``
    (one task per request).  A tool call outside both still gets a receipt; its
    ``parent_task_id`` is empty rather than invented.
    """

    task_id: str = ""
    project: str = ""
    operation_type: str = ""
    retry_history: tuple[dict[str, str], ...] = ()


_DEFAULT_CONTEXT = OperationContext()
_CURRENT_CONTEXT: ContextVar[OperationContext] = ContextVar(
    "openjarvis_operation_context", default=_DEFAULT_CONTEXT
)


def current_operation_context() -> OperationContext:
    """Return the ambient operation context (empty when none was set)."""
    return _CURRENT_CONTEXT.get()


@contextmanager
def operation_context(
    *,
    task_id: str = "",
    project: str = "",
    operation_type: str = "",
    retry_history: tuple[dict[str, str], ...] = (),
) -> Iterator[OperationContext]:
    """Bind an operation context for the duration of the block."""
    context = OperationContext(
        task_id=_safe_ref(task_id),
        project=_safe_ref(project),
        operation_type=_safe_ref(operation_type),
        retry_history=tuple(dict(item) for item in retry_history),
    )
    token = _CURRENT_CONTEXT.set(context)
    try:
        yield context
    finally:
        _CURRENT_CONTEXT.reset(token)


def new_task_id() -> str:
    """Return a fresh task identifier for one request or orchestrated run."""
    return uuid.uuid4().hex


def _verification_status(result: Any) -> tuple[str, str, tuple[tuple[str, bool], ...]]:
    """Resolve the result's proof via the shared deny-by-default resolver."""
    try:
        resolved = resolve_tool_result_verification(result)
    except Exception:
        return VERIFICATION_NOT_VERIFIED, "", ()
    status = getattr(resolved, "status", None)
    evidence = tuple(
        sorted(
            (str(key), bool(value))
            for key, value in (getattr(resolved, "evidence", {}) or {}).items()
        )
    )
    if status is VerificationStatus.VERIFIED:
        mapped = VERIFICATION_VERIFIED
    elif status is VerificationStatus.VERIFICATION_FAILED:
        mapped = VERIFICATION_FAILED
    else:
        return VERIFICATION_NOT_VERIFIED, "", evidence
    receipt = getattr(result, "verification_receipt", None)
    receipt_id = getattr(receipt, "receipt_id", "")
    return mapped, receipt_id if isinstance(receipt_id, str) else "", evidence


def build_operation_receipt(
    result: Any,
    *,
    params: Mapping[str, Any] | None = None,
    context: OperationContext | None = None,
    source_provenance: tuple[SourceProvenance, ...] = (),
    tool_call_id: str = "",
    operation_id: str = "",
) -> OperationReceipt:
    """Build a receipt for a finished tool call.

    The caller supplies only *what it asked for*.  Execution and verification
    status are derived from the result, so a tool cannot report itself verified
    by returning a friendly object.

    ``metadata["blocked"]`` marks work that was refused before it ran - a denied
    confirmation, a denied capability.  That is recorded as ``blocked`` rather
    than ``failed``, because nothing was attempted and nothing could have had an
    effect.
    """
    ctx = context if context is not None else current_operation_context()
    params = params if isinstance(params, Mapping) else {}
    tool_name = _safe_ref(getattr(result, "tool_name", ""), limit=80)
    metadata = getattr(result, "metadata", None)
    metadata = metadata if isinstance(metadata, Mapping) else {}

    verification_status, receipt_id, evidence = _verification_status(result)
    blocked = metadata.get("blocked") is True
    if blocked:
        execution_status = EXECUTION_BLOCKED
    elif getattr(result, "success", None) is True:
        execution_status = EXECUTION_SUCCEEDED
    else:
        execution_status = EXECUTION_FAILED

    error = ""
    if execution_status != EXECUTION_SUCCEEDED:
        error = _safe_ref(getattr(result, "content", ""), limit=200)

    target = ""
    for key in _INPUT_REF_KEYS:
        target = _safe_ref(params.get(key), limit=120)
        if target:
            break
    requested_action = f"{tool_name} {target}".strip() if target else tool_name

    merged_refs: dict[str, Any] = dict(params)
    for key, value in metadata.items():
        if key not in merged_refs and isinstance(key, str):
            merged_refs[key] = value

    return OperationReceipt(
        contract_id=OPERATION_CONTRACT_ID,
        operation_id=operation_id or uuid.uuid4().hex,
        parent_task_id=ctx.task_id,
        project=ctx.project,
        operation_type=ctx.operation_type or operation_type_for(tool_name),
        requested_action=requested_action[:200],
        execution_status=execution_status,
        verification_status=verification_status,
        verification_receipt_id=receipt_id,
        timestamp=time.time(),
        responsible=f"tool:{tool_name}" if tool_name else "tool:unknown",
        tool_call_id=_safe_ref(tool_call_id, limit=80),
        confirmation_id=_safe_ref(metadata.get("confirmation_id"), limit=80),
        input_refs=_refs(merged_refs, _INPUT_REF_KEYS),
        # A preview writes nothing, so it produced no output artifact. Listing
        # the target as an output would claim an effect that never happened.
        output_refs=(
            () if metadata.get("preview") is True else _refs(merged_refs, _OUTPUT_REF_KEYS)
        ),
        evidence=evidence,
        error=error,
        retry_history=tuple(dict(item) for item in ctx.retry_history),
        source_provenance=tuple(source_provenance),
    )


def blocked_receipt(
    *,
    step_index: int,
    reason: str,
    agent: str = "",
    project: str = "",
    task_id: str = "",
) -> OperationReceipt:
    """Build a receipt for work that never ran.

    Blocked work has no tool, no effect and no proof.  Recording it keeps a
    partial run honest: the missing step is visible in the receipt list instead
    of looking like it was silently skipped.
    """
    detail = _safe_ref(reason, limit=200)
    return OperationReceipt(
        contract_id=OPERATION_CONTRACT_ID,
        operation_id=uuid.uuid4().hex,
        parent_task_id=_safe_ref(task_id),
        project=_safe_ref(project),
        operation_type="plan_step",
        requested_action=f"step {step_index}" if isinstance(step_index, int) else "step",
        execution_status=EXECUTION_BLOCKED,
        verification_status=VERIFICATION_NOT_VERIFIED,
        verification_receipt_id="",
        timestamp=time.time(),
        responsible=f"agent:{agent}" if agent else "agent:unknown",
        tool_call_id="",
        error=detail,
    )


class ExecutionLedger:
    """Bounded, thread-safe collection of operation receipts.

    Receipts are read back by task so a CLI/HTTP surface can render what
    happened without trusting anything the agent said.  Old entries are evicted
    oldest-first; the ledger is a diagnostic trail, not an audit database.
    """

    def __init__(self, limit: int = 4096) -> None:
        self._limit = max(1, int(limit))
        self._receipts: "OrderedDict[str, OperationReceipt]" = OrderedDict()
        self._lock = threading.Lock()

    def record(self, receipt: OperationReceipt) -> OperationReceipt:
        if not isinstance(receipt, OperationReceipt):
            raise TypeError("ExecutionLedger only records OperationReceipt instances")
        with self._lock:
            self._receipts[receipt.operation_id] = receipt
            self._receipts.move_to_end(receipt.operation_id)
            while len(self._receipts) > self._limit:
                self._receipts.popitem(last=False)
        return receipt

    def get(self, operation_id: str) -> OperationReceipt | None:
        with self._lock:
            return self._receipts.get(operation_id)

    def for_task(self, task_id: str, *, limit: int = 64) -> list[OperationReceipt]:
        if not isinstance(task_id, str) or not task_id:
            return []
        with self._lock:
            items = [
                receipt
                for receipt in self._receipts.values()
                if receipt.parent_task_id == task_id
            ]
        return items[-limit:]

    def recent(self, *, limit: int = 32) -> list[OperationReceipt]:
        with self._lock:
            items = list(self._receipts.values())
        return items[-limit:]

    def clear(self) -> None:
        """Drop every receipt.  Intended for tests."""
        with self._lock:
            self._receipts.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._receipts)


#: The one process-local ledger the tool executor writes to.
LEDGER = ExecutionLedger()


def record_operation(
    result: Any,
    *,
    params: Mapping[str, Any] | None = None,
    context: OperationContext | None = None,
    source_provenance: tuple[SourceProvenance, ...] = (),
    tool_call_id: str = "",
    operation_id: str = "",
    ledger: ExecutionLedger | None = None,
) -> OperationReceipt:
    """Build and record a receipt for *result*, swallowing instrumentation errors.

    Monitoring must never change what a tool reported.  A failure to record is
    logged by the caller if it matters; the result is returned unchanged.

    ``operation_id`` is supplied when the caller minted the id earlier - the
    executor does, so the confirmation record and the receipt name the same
    operation instead of two ids that only look related.
    """
    receipt = build_operation_receipt(
        result,
        params=params,
        context=context,
        source_provenance=source_provenance,
        tool_call_id=tool_call_id,
        operation_id=operation_id,
    )
    record_receipt(receipt, ledger=ledger)
    return receipt


def record_receipt(
    receipt: OperationReceipt,
    *,
    ledger: ExecutionLedger | None = None,
) -> OperationReceipt:
    """Record an already-built receipt in the ledger and durable history.

    Used by callers that mint a receipt without a tool result (blocked work).
    Persistence is best effort: the in-memory ledger is the display path, and
    a durable-history failure must not change the run's outcome.
    """
    if not isinstance(receipt, OperationReceipt):
        raise TypeError("record_receipt expects an OperationReceipt")
    (ledger or LEDGER).record(receipt)
    try:
        from openjarvis.core.history import persist_receipt

        persist_receipt(receipt)
    except Exception:
        logger.debug("Could not persist operation receipt", exc_info=True)
    return receipt


def receipts_for_task(task_id: str, *, limit: int = 64, ledger: ExecutionLedger | None = None):
    """Return recorded receipts for *task_id* (newest last)."""
    return (ledger or LEDGER).for_task(task_id, limit=limit)


def content_sha256(text: Any) -> str:
    """Return the SHA-256 of *text* encoded as UTF-8, or ``""``.

    Used by research to prove what bytes a retrieved page had, so a later claim
    can be traced to a specific fetch.
    """
    if not isinstance(text, str):
        return ""
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


__all__ = [
    "EXECUTION_BLOCKED",
    "EXECUTION_FAILED",
    "EXECUTION_SUCCEEDED",
    "ExecutionLedger",
    "LEDGER",
    "OPERATION_CONTRACT_ID",
    "OperationContext",
    "OperationReceipt",
    "SOURCE_RETRIEVAL_FAILED",
    "SOURCE_RETRIEVED",
    "SOURCE_SEARCH_RESULT_ONLY",
    "SourceProvenance",
    "VERIFICATION_FAILED",
    "VERIFICATION_NOT_VERIFIED",
    "VERIFICATION_VERIFIED",
    "blocked_receipt",
    "build_operation_receipt",
    "content_sha256",
    "current_operation_context",
    "new_task_id",
    "operation_context",
    "operation_type_for",
    "receipts_for_task",
    "record_operation",
    "record_receipt",
]
