"""Shared verification normalization.

``content_read_back_matched`` is produced by FileWriteTool only after it reads
the written file and compares the contents with the requested write.
``content_read_back_matched=False`` means verification failed. ``completed``
describes whether verification completed: false alone is not verified, and
true alone does not prove that the requested outcome succeeded.

An affirmative claim therefore requires the producing tool's own outcome
signal — ``content_read_back_matched`` — to be exactly ``True``. ``completed``
alone is insufficient: it records that a check ran, not that it succeeded.

Verification receipts (Phase 1a)
--------------------------------
``normalize_verification_result`` sanitises whatever a caller *supplies*. That
is necessary but not sufficient: a hand-built ``ToolResult`` carries whatever
``verification`` its author chose, so every display surface that trusted the
in-memory field could be made to print "verified" without any tool running.

A :class:`VerificationReceipt` is the missing provenance. It can only be minted
by the tool executor, and it records *that this executor ran this tool and its
registered verifier returned this outcome*. ``resolve_verification`` is the
deny-by-default reader: it returns ``VERIFIED`` only for a receipt this module
actually minted (identity-checked against the issuer's own record), bound to the
result being inspected, and ``NOT_VERIFIED`` otherwise.

Because the receipt is an ordinary dataclass, its *shape* is forgeable: any
caller can construct one with plausible fields. Authenticity therefore comes
from issuer-side identity, not from the field values — see
``_ISSUED_RECEIPTS``.

The receipt deliberately excludes ``trace_id``/``step_index`` (they do not
exist when a tool runs) and ``signature`` (that is a storage concern, handled
by ``traces.store``).
"""

from __future__ import annotations

import logging
import sys
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from types import MethodType
from typing import Any

from openjarvis.core.types import (
    _SAFE_VERIFICATION_EVIDENCE_KEYS,
    AFFIRMATIVE_OUTCOME_KEYS,
    VerificationResult,
    VerificationStatus,
)

logger = logging.getLogger(__name__)

#: Historical name kept for the file-write path and for existing tests/readers.
_AFFIRMATIVE_OUTCOME_KEY = "content_read_back_matched"


def affirmative_outcome(evidence: Mapping[str, Any] | None) -> bool | None:
    """Classify a verification evidence map by its outcome signals.

    Returns ``True`` when at least one declared outcome key is ``True`` and none
    is ``False``; ``False`` when any declared outcome key is ``False``; ``None``
    when the map carries no outcome key at all (so a bare ``completed`` claim
    can never be mistaken for proof).
    """
    if not isinstance(evidence, Mapping):
        return None
    present = [key for key in AFFIRMATIVE_OUTCOME_KEYS if key in evidence]
    if not present:
        return None
    if any(evidence[key] is False for key in present):
        return False
    if any(evidence[key] is True for key in present):
        return True
    return None

#: Fixed identifier for the receipt contract. A receipt minted under a
#: different contract generation must never be accepted.
RECEIPT_CONTRACT_ID = "openjarvis.verification.v1"

#: Version of the receipt layout. Bumped whenever a field changes.
RECEIPT_VERSION = 1

#: Capability object required to mint a receipt. Module-private by convention;
#: see the honesty note in the design document — same-process code can import
#: it, so this is a guard against accidental misuse, not against a hostile
#: process that already runs arbitrary Python.
_RECEIPT_ISSUER_CAPABILITY = object()

#: Bounded record of which receipt claimed which execution. Used to detect a
#: *second, different* receipt claiming the same invocation (replay), while
#: still allowing the same receipt to be resolved by several surfaces.
_CLAIMED_INVOCATIONS: "OrderedDict[tuple[str, str], str]" = OrderedDict()
_CLAIMED_INVOCATIONS_LIMIT = 4096
_CLAIM_LOCK = threading.Lock()

#: Identities of receipts this module actually minted, keyed by ``receipt_id``.
#: A receipt is a plain frozen dataclass, so it is trivially constructible by
#: any code that imports it. Shape validation alone cannot distinguish such a
#: forgery from an issued receipt, so resolution also requires that the object
#: be *the very object* this module returned from
#: ``_issue_verification_receipt``. Identity (not equality) is deliberate: a
#: copy of a genuine receipt proves nothing about who minted it. Receipts never
#: cross a process or a serialization boundary, so an in-process table is
#: sufficient. Bounded like the claim table to keep memory flat.
_ISSUED_RECEIPTS: "OrderedDict[str, VerificationReceipt]" = OrderedDict()
_ISSUED_RECEIPTS_LIMIT = 4096


@dataclass(frozen=True, slots=True)
class VerificationReceipt:
    """Proof that a specific executor ran a specific tool and got an outcome.

    Construct this only through ``_issue_verification_receipt``. The dataclass
    is frozen so a receipt handed to a display surface cannot be rewritten in
    place.
    """

    receipt_version: int
    contract_id: str
    receipt_id: str
    executor_instance: str
    invocation_id: str
    tool_name: str
    tool_call_id: str
    issued_at: float
    status: VerificationStatus
    verifier: str
    #: Sorted ``(key, bool)`` pairs, allowlisted keys only, so equality is
    #: order-insensitive and the value is hashable/immutable.
    evidence: tuple[tuple[str, bool], ...]
    execution_success: bool

    def evidence_dict(self) -> dict[str, bool]:
        """Return the evidence as a fresh mutable mapping."""
        return dict(self.evidence)


#: Sentinel marking a :class:`VerificationEvidenceSnapshot` that this module
#: minted. Same honesty boundary as ``_RECEIPT_ISSUER_CAPABILITY``: it stops
#: accidental reconstruction and casual forgery, not code that already runs
#: arbitrary Python in this process.
_EVIDENCE_SNAPSHOT_CAPABILITY = object()


@dataclass(frozen=True, slots=True, init=False)
class VerificationEvidenceSnapshot:
    """A minted, immutable copy of a receipt's affirmative evidence.

    This is the **only** object ``traces.store`` will accept as proof that a
    tool-affirming status is authentic. It exists because the previous bridge
    — the module-global ``_VERIFICATION_PROVENANCE`` sentinel in
    ``traces.store`` — was forgeable: any caller could import that object,
    hand-build the neighbouring dataclass, and have the trace store *sign* the
    forgery with its own HMAC key (RK-29 / T-24).

    Unlike a receipt, a snapshot is deliberately **not** bound to a process
    identity or an invocation. It only carries the fields a trace row needs
    (status, verifier, evidence, execution success). The per-trace authenticity
    is supplied later by the store's HMAC, which is keyed per database — so a
    snapshot is portable across processes while a forged one still cannot
    produce a valid signature.
    """

    status: str
    verifier: str
    evidence: tuple[tuple[str, bool], ...]
    execution_success: bool
    #: The tool this evidence is about. Trace rows and public metadata must
    #: match it, so evidence minted for one tool cannot certify another.
    tool_name: str

    def evidence_dict(self) -> dict[str, bool]:
        """Return the evidence as a fresh mutable mapping."""
        return dict(self.evidence)


def issue_verification_evidence_snapshot(
    receipt: Any,
) -> VerificationEvidenceSnapshot | None:
    """Mint a trusted evidence snapshot from an issuer-authentic *receipt*.

    Returns ``None`` for anything that is not a receipt this module minted.
    That is the whole point: the caller does not get to supply a status.
    """
    if not isinstance(receipt, VerificationReceipt):
        return None
    if not _is_issued_receipt(receipt):
        return None

    snapshot = object.__new__(VerificationEvidenceSnapshot)
    object.__setattr__(snapshot, "status", receipt.status.value)
    object.__setattr__(snapshot, "verifier", receipt.verifier)
    object.__setattr__(snapshot, "evidence", tuple(receipt.evidence))
    object.__setattr__(snapshot, "execution_success", receipt.execution_success)
    object.__setattr__(snapshot, "tool_name", receipt.tool_name)
    return snapshot


def trusted_evidence_fields(
    snapshot: Any,
    *,
    expected_tool_name: str | None = None,
) -> tuple[str, str, dict[str, bool]] | None:
    """Return ``(status, verifier, evidence)`` for a minted *snapshot*.

    ``None`` for every other object type, including a hand-built one with the
    same attributes, and ``None`` when *expected_tool_name* is supplied and
    does not match the tool the evidence was minted for.
    """
    if not isinstance(snapshot, VerificationEvidenceSnapshot):
        return None
    if expected_tool_name is not None and snapshot.tool_name != expected_tool_name:
        return None
    return snapshot.status, snapshot.verifier, snapshot.evidence_dict()


def _bounded_evidence(evidence: Any) -> tuple[tuple[str, bool], ...] | None:
    """Return allowlisted, boolean-valued evidence as sorted pairs."""
    if not isinstance(evidence, Mapping):
        return None
    try:
        items = [
            (key, value)
            for key, value in evidence.items()
            if type(key) is str
            and key in _SAFE_VERIFICATION_EVIDENCE_KEYS
            and type(value) is bool
        ]
    except Exception:
        return None
    return tuple(sorted(items))


def _issue_verification_receipt(
    *,
    _capability: object,
    executor_instance: str,
    invocation_id: str,
    tool_name: str,
    tool_call_id: str,
    verification: Any,
    trusted_verifier_id: str | None,
    execution_success: Any,
) -> VerificationReceipt | None:
    """Mint a receipt for a trusted verifier outcome, or return ``None``.

    ``None`` is the correct answer for anything that must not carry a receipt:
    an untrusted verifier, a non-affirmative outcome, or a malformed executor
    identity. Callers must treat ``None`` as "not verified".
    """
    if _capability is not _RECEIPT_ISSUER_CAPABILITY:
        raise RuntimeError(
            "Verification receipts may only be issued by the tool executor"
        )
    if not isinstance(trusted_verifier_id, str) or not trusted_verifier_id:
        return None
    if not isinstance(executor_instance, str) or not executor_instance:
        return None
    if not isinstance(invocation_id, str) or not invocation_id:
        return None
    if not isinstance(tool_name, str) or not tool_name:
        return None
    if execution_success is not True:
        return None

    try:
        normalized = normalize_verification_result(
            verification,
            execution_success=execution_success,
        )
    except Exception:
        return None

    # Only a trusted verifier identity may sign a receipt, and only for an
    # outcome it actually produced. This is the single gate that keeps the
    # "any non-empty verifier string" hole out of the receipt path.
    if normalized.verifier != trusted_verifier_id:
        return None
    if normalized.status not in (
        VerificationStatus.VERIFIED,
        VerificationStatus.VERIFICATION_FAILED,
    ):
        return None

    evidence = _bounded_evidence(normalized.evidence)
    if evidence is None:
        return None
    if (
        normalized.status == VerificationStatus.VERIFIED
        and affirmative_outcome(dict(evidence)) is not True
    ):
        return None

    receipt = VerificationReceipt(
        receipt_version=RECEIPT_VERSION,
        contract_id=RECEIPT_CONTRACT_ID,
        receipt_id=uuid.uuid4().hex,
        executor_instance=executor_instance,
        invocation_id=invocation_id,
        tool_name=tool_name,
        tool_call_id=tool_call_id if isinstance(tool_call_id, str) else "",
        issued_at=time.time(),
        status=normalized.status,
        verifier=normalized.verifier,
        evidence=evidence,
        execution_success=True,
    )
    _record_issued_receipt(receipt)
    return receipt


def _record_issued_receipt(receipt: VerificationReceipt) -> None:
    """Remember *receipt* as genuinely minted by this module.

    Resolution requires identity with the recorded object, so a structurally
    identical forgery (same fields, different object) is still rejected.
    """
    with _CLAIM_LOCK:
        _ISSUED_RECEIPTS[receipt.receipt_id] = receipt
        _ISSUED_RECEIPTS.move_to_end(receipt.receipt_id)
        while len(_ISSUED_RECEIPTS) > _ISSUED_RECEIPTS_LIMIT:
            _ISSUED_RECEIPTS.popitem(last=False)


def _is_issued_receipt(receipt: Any) -> bool:
    """Return whether *receipt* is the exact object this module minted."""
    if not isinstance(receipt, VerificationReceipt):
        return False
    receipt_id = receipt.receipt_id
    if not isinstance(receipt_id, str) or not receipt_id:
        return False
    with _CLAIM_LOCK:
        issued = _ISSUED_RECEIPTS.get(receipt_id)
    return issued is receipt


def _claim_invocation(receipt: VerificationReceipt) -> bool:
    """Record that *receipt* owns its invocation. False means a replay.

    Returning ``True`` for a repeat of the *same* receipt keeps repeated
    resolution safe (routes, CLI and traces may all read one result). A
    *different* receipt claiming the same ``(executor_instance,
    invocation_id)`` is a replay and must fail closed.
    """
    key = (receipt.executor_instance, receipt.invocation_id)
    with _CLAIM_LOCK:
        existing = _CLAIMED_INVOCATIONS.get(key)
        if existing is not None and existing != receipt.receipt_id:
            return False
        _CLAIMED_INVOCATIONS[key] = receipt.receipt_id
        _CLAIMED_INVOCATIONS.move_to_end(key)
        while len(_CLAIMED_INVOCATIONS) > _CLAIMED_INVOCATIONS_LIMIT:
            _CLAIMED_INVOCATIONS.popitem(last=False)
    return True


def _reset_receipt_claims() -> None:
    """Clear the replay record. Intended for tests only."""
    with _CLAIM_LOCK:
        _CLAIMED_INVOCATIONS.clear()


def _reset_issued_receipts() -> None:
    """Forget which receipts were minted. Intended for tests only."""
    with _CLAIM_LOCK:
        _ISSUED_RECEIPTS.clear()


def _receipt_rejection_reason(
    result: Any,
    receipt: Any,
) -> str:
    """Return a short machine-readable reason, or ``""`` when acceptable."""
    if receipt is None:
        return "missing_receipt"
    if not isinstance(receipt, VerificationReceipt):
        return "not_a_receipt"
    if receipt.receipt_version != RECEIPT_VERSION:
        return "unsupported_version"
    if receipt.contract_id != RECEIPT_CONTRACT_ID:
        return "contract_mismatch"
    if not isinstance(receipt.receipt_id, str) or not receipt.receipt_id:
        return "missing_receipt_id"
    if not isinstance(receipt.executor_instance, str) or not receipt.executor_instance:
        return "missing_executor"
    if not isinstance(receipt.invocation_id, str) or not receipt.invocation_id:
        return "missing_invocation"
    if not isinstance(receipt.tool_name, str) or not receipt.tool_name:
        return "missing_tool_name"
    if not isinstance(receipt.verifier, str) or not receipt.verifier:
        return "missing_verifier"
    if not isinstance(receipt.status, VerificationStatus):
        return "bad_status"
    if type(receipt.execution_success) is not bool:
        return "bad_execution_success"
    if not isinstance(receipt.evidence, tuple):
        return "bad_evidence"
    # Authenticity: shape-valid is not enough. Only an object this module
    # actually minted may claim an outcome. Checked before the invocation
    # claim below so a forgery can never occupy a real invocation's slot.
    if not _is_issued_receipt(receipt):
        return "not_issued"

    # --- binding to the result being inspected -------------------------------
    if not isinstance(result, VerificationResult) and not hasattr(
        result, "success"
    ):
        return "bad_result"
    result_tool_name = getattr(result, "tool_name", None)
    if not isinstance(result_tool_name, str) or result_tool_name != receipt.tool_name:
        return "tool_name_mismatch"
    result_success = getattr(result, "success", None)
    if type(result_success) is not bool:
        return "bad_result_success"
    if result_success is not receipt.execution_success:
        return "execution_success_mismatch"
    return ""


def _claimed_negative_outcome(
    result: Any,
    execution_success: Any = None,
) -> VerificationResult:
    """Return a claimed ``verification_failed`` outcome, or ``not_verified``.

    Preserving a negative outcome needs no receipt: a tool reporting that its
    own verification failed is a *downgrade*, never an escalation, and hiding
    it would mask a real failure. Only affirmative claims require provenance,
    so this deliberately never returns ``VERIFIED``.
    """
    try:
        verification = getattr(result, "verification", None)
        if isinstance(verification, VerificationResult):
            success = (
                execution_success
                if execution_success is not None
                else getattr(result, "success", None)
            )
            normalized = normalize_verification_result(
                verification,
                execution_success=success,
            )
            if normalized.status == VerificationStatus.VERIFICATION_FAILED:
                return normalized
    except Exception:
        return VerificationResult()
    return VerificationResult()


def resolve_verification(
    result: Any,
    *,
    receipt: VerificationReceipt | None = None,
    execution_success: Any = None,
) -> VerificationResult:
    """Deny-by-default verification resolver (Phase 1a contract).

    Returns ``VERIFIED`` **only** when *receipt* is a valid, bound receipt for
    *result*. Every rejection — missing, malformed, wrong generation, wrong
    tool, wrong success signal, replayed, or raising — yields
    ``NOT_VERIFIED`` with empty evidence.

    A claimed ``verification_failed`` is preserved without a receipt: a tool
    reporting its own failure is a downgrade, not an escalation, and dropping
    it would hide a real failure. Affirmative claims always need provenance.

    ``result.verification`` is otherwise ignored: it is the caller-supplied
    field this contract exists to stop trusting.
    """
    try:
        reason = _receipt_rejection_reason(result, receipt)
        if reason:
            return _claimed_negative_outcome(result, execution_success)

        assert receipt is not None  # narrowed by _receipt_rejection_reason

        if not _claim_invocation(receipt):
            return _claimed_negative_outcome(result, execution_success)

        success = (
            execution_success
            if execution_success is not None
            else getattr(result, "success", None)
        )
        # The receipt attests one success value; a caller cannot re-check it
        # against a different one.
        if success is not receipt.execution_success:
            return VerificationResult()

        normalized = normalize_verification_result(
            {
                "status": receipt.status,
                "verifier": receipt.verifier,
                "evidence": dict(receipt.evidence),
            },
            execution_success=receipt.execution_success,
        )
        if normalized.status != receipt.status:
            return VerificationResult()
        if normalized.verifier != receipt.verifier:
            return VerificationResult()
        if dict(normalized.evidence) != dict(receipt.evidence):
            return VerificationResult()
        if (
            normalized.status == VerificationStatus.VERIFIED
            and affirmative_outcome(dict(receipt.evidence)) is not True
        ):
            return VerificationResult()
        return normalized
    except Exception:
        return VerificationResult()


def resolve_tool_result_verification(result: Any) -> VerificationResult:
    """Resolve a ``ToolResult`` against the receipt it carries, if any.

    This is the entry point every display and persistence surface should use.
    It is deliberately a thin wrapper so the deny-by-default rule lives in one
    place.
    """
    try:
        receipt = getattr(result, "verification_receipt", None)
    except Exception:
        return VerificationResult()
    return resolve_verification(result, receipt=receipt)


def resolve_verification_fields(
    *,
    status: Any,
    verifier: Any,
    evidence: Any,
    execution_success: Any,
    receipt: Any = None,
    tool_name: Any = None,
) -> VerificationResult:
    """Resolve a flattened claim (status/verifier/evidence) plus its receipt.

    ``SkillStepOutcome`` and the CLI report carry the three verification fields
    directly instead of a ``ToolResult``, so they need the same deny-by-default
    treatment without inventing a second rule. Negative outcomes are preserved
    (they are downgrades, and discarding them would hide a real failure);
    affirmative ones require a bound receipt.
    """
    try:
        if not isinstance(status, VerificationStatus):
            return VerificationResult()
        normalized = normalize_verification_result(
            VerificationResult(
                status=status,
                verifier=verifier,
                evidence=evidence,
            ),
            execution_success=execution_success is True,
        )
        if normalized.status != VerificationStatus.VERIFIED:
            return normalized
        if not isinstance(tool_name, str) or not tool_name:
            return VerificationResult()
        binding = _ReceiptBindingTarget(
            success=execution_success is True,
            tool_name=tool_name,
        )
        resolved = resolve_verification(binding, receipt=receipt)
        if resolved.status != VerificationStatus.VERIFIED:
            return VerificationResult()
        if resolved.verifier != normalized.verifier:
            return VerificationResult()
        if dict(resolved.evidence) != dict(normalized.evidence):
            return VerificationResult()
        return normalized
    except Exception:
        return VerificationResult()


class _ReceiptBindingTarget:
    """Minimal binding target exposing the two attributes receipts bind to."""

    __slots__ = ("success", "tool_name")

    def __init__(self, *, success: bool, tool_name: str) -> None:
        self.success = success
        self.tool_name = tool_name


_TRUSTED_BUILTIN_VERIFIERS: dict[type, tuple[str, Any]] = {}

#: Verifier ids that *attempted* to register, keyed by class identity.
#:
#: Recorded before validation so a failed or skipped registration is still
#: visible to diagnostics. This is not a second registry: the trusted registry
#: above remains the only thing the executor consults.
_EXPECTED_VERIFIERS: dict[tuple[str, str], str] = {}

_TRUSTED_BUILTIN_CLASSES = {
    ("openjarvis.tools.file_write", "FileWriteTool"),
    ("openjarvis.tools.apply_patch", "ApplyPatchTool"),
    ("openjarvis.tools.calculator", "CalculatorTool"),
    ("openjarvis.tools.file_read", "FileReadTool"),
    ("openjarvis.tools.workspace_list", "WorkspaceListTool"),
    ("openjarvis.tools.workspace_search", "WorkspaceSearchTool"),
    ("openjarvis.tools.workspace_read", "WorkspaceReadTool"),
    ("openjarvis.tools.workspace_analyze", "WorkspaceAnalyzeTool"),
    ("openjarvis.tools.http_request", "HttpRequestTool"),
    ("openjarvis.tools.memory_manage", "MemoryManageTool"),
    ("openjarvis.tools.reminder_tools", "ReminderCreateTool"),
    ("openjarvis.tools.reminder_tools", "ReminderCancelTool"),
    ("openjarvis.tools.git_tool", "GitCommitTool"),
    ("openjarvis.tools.user_profile_manage", "UserProfileManageTool"),
    ("openjarvis.tools.skill_manage", "SkillManageTool"),
    ("openjarvis.tools.knowledge_tools", "KGAddEntityTool"),
    ("openjarvis.tools.knowledge_tools", "KGAddRelationTool"),
    ("openjarvis.tools.proactive_tools", "QueueActionTool"),
    ("openjarvis.tools.proactive_tools", "RecordDecisionTool"),
    ("openjarvis.tools.browser", "BrowserNavigateTool"),
    ("openjarvis.tools.browser", "BrowserExtractTool"),
    ("openjarvis.tools.browser", "BrowserClickTool"),
    ("openjarvis.tools.browser", "BrowserTypeTool"),
    ("openjarvis.tools.browser", "BrowserScreenshotTool"),
    ("openjarvis.tools.browser_intelligence", "BrowserOpenTool"),
    ("openjarvis.tools.browser_intelligence", "BrowserReadTool"),
    ("openjarvis.tools.browser_intelligence", "BrowserSearchTool"),
    ("openjarvis.tools.browser_intelligence", "BrowserFillTool"),
    ("openjarvis.tools.desktop", "DesktopCaptureTool"),
    ("openjarvis.tools.desktop", "DesktopScreenTool"),
    ("openjarvis.tools.desktop", "DesktopUnderstandTool"),
    ("openjarvis.tools.desktop", "DesktopContextTool"),
    ("openjarvis.tools.desktop", "DesktopClickTool"),
    ("openjarvis.tools.desktop", "DesktopTypeTool"),
    ("openjarvis.tools.desktop", "DesktopScrollTool"),
    ("openjarvis.tools.desktop", "DesktopMoveTool"),
    ("openjarvis.tools.desktop", "DesktopActivateTool"),
    ("openjarvis.tools.shell_exec", "ShellExecTool"),
    ("openjarvis.tools.code_interpreter", "CodeInterpreterTool"),
    ("openjarvis.tools.docker_shell_exec", "DockerShellExecTool"),
}


def _verifier_registration_error(
    tool_type: type,
    method_name: str,
    verifier_id: str,
) -> str | None:
    """Return a precise reason why *tool_type* may not register, or ``None``.

    The message names the exact condition that failed.  The previous generic
    message made a startup crash impossible to diagnose from the terminal.
    """
    module = sys.modules.get(tool_type.__module__)
    identity = (tool_type.__module__, tool_type.__name__)
    if module is None:
        return (
            f"module {tool_type.__module__!r} is not imported; "
            f"{tool_type.__name__} is not an imported built-in tool"
        )
    if identity not in _TRUSTED_BUILTIN_CLASSES:
        return (
            f"{tool_type.__module__}.{tool_type.__name__} is not on the audited "
            "built-in allowlist (imported as a different package path?)"
        )
    if getattr(module, tool_type.__name__, None) is not tool_type:
        return (
            f"{tool_type.__module__}.{tool_type.__name__} is not the class object "
            "attached to its module (stale duplicate import)"
        )
    if not isinstance(verifier_id, str) or not verifier_id:
        return f"verifier id {verifier_id!r} is not a non-empty string"
    return None


def _register_builtin_verifier(
    tool_type: type,
    method_name: str,
    verifier_id: str,
) -> None:
    # Record the *intent* before validation. If registration fails, or the
    # module never imports at all, ``jarvis doctor`` can still name the verifier
    # that should exist instead of silently omitting it.
    #
    # Only an audited class may contribute an expected verifier. A class that
    # is rejected below (not on the allowlist, stale duplicate import) must not
    # leave a phantom entry behind: ``verifier_health_report`` would then list
    # a MISSING verifier for a tool that is never supposed to have one, and any
    # rejected attempt anywhere in the process would pollute that report.
    identity = (tool_type.__module__, tool_type.__name__)
    if (
        isinstance(verifier_id, str)
        and verifier_id
        and identity in _TRUSTED_BUILTIN_CLASSES
    ):
        _EXPECTED_VERIFIERS.setdefault(identity, verifier_id)
    problem = _verifier_registration_error(tool_type, method_name, verifier_id)
    if problem is not None:
        raise ValueError(
            "Only an imported built-in tool can register a verifier: " + problem
        )
    implementation = getattr(tool_type, method_name, None)
    if not callable(implementation):
        raise ValueError("Registered verifier method must be callable")
    existing = _TRUSTED_BUILTIN_VERIFIERS.get(tool_type)
    if existing is not None:
        if existing == (verifier_id, implementation):
            # Importing the same module twice must not be fatal.
            return
        raise ValueError("Built-in verifier is already registered")
    _TRUSTED_BUILTIN_VERIFIERS[tool_type] = (verifier_id, implementation)


#: Non-fatal registration problems, newest last.  A tool that failed to
#: register a verifier is *not* trusted: its results stay ``NOT_VERIFIED``.
_VERIFIER_REGISTRATION_PROBLEMS: list[str] = []


def _register_builtin_verifier_safely(
    tool_type: type,
    method_name: str,
    verifier_id: str,
) -> None:
    """Import-time registration that never takes the process down.

    Module import must not be able to kill the application: on Windows the
    desktop shell starts ``jarvis serve`` as a sidecar, so a raised ValueError
    at import time is a dead app with a one-line traceback.  A tool that cannot
    prove its identity simply never becomes verifiable -- which fails closed --
    and the reason is recorded for ``jarvis doctor`` and the tests.
    """
    try:
        _register_builtin_verifier(tool_type, method_name, verifier_id)
    except ValueError as exc:
        problem = f"{tool_type.__module__}.{tool_type.__name__}: {exc}"
        if problem not in _VERIFIER_REGISTRATION_PROBLEMS:
            _VERIFIER_REGISTRATION_PROBLEMS.append(problem)
            logger.warning("Built-in verifier not registered: %s", problem)


def verifier_registration_problems() -> tuple[str, ...]:
    """Return the recorded non-fatal verifier registration failures."""
    return tuple(_VERIFIER_REGISTRATION_PROBLEMS)


def supported_verifiable_tools() -> tuple[tuple[str, str, str], ...]:
    """Return ``(module, class name, verifier id)`` for each trusted verifier.

    This is the single answer to "which tools can produce a ``VERIFIED``
    outcome". It is derived from the same registry the executor consults, so a
    diagnostic can never advertise a capability the executor would refuse.
    """
    return tuple(
        sorted(
            {
                (
                    tool_type.__module__,
                    tool_type.__name__,
                    verifier_id,
                )
                for tool_type, (verifier_id, _implementation) in list(
                    _TRUSTED_BUILTIN_VERIFIERS.items()
                )
            }
        )
    )


def expected_verifier_registrations() -> tuple[tuple[str, str, str], ...]:
    """Return ``(module, class name, verifier id)`` for every audited verifier.

    Unlike :func:`supported_verifiable_tools`, this includes tools whose
    registration never ran -- a module that failed to import, for example. The
    id is ``""`` when the intent was never recorded, in which case a diagnostic
    labels the row by class name. It is derived from the same registration call
    sites, so it cannot drift into a second allowlist.
    """
    rows: dict[tuple[str, str], str] = dict(_EXPECTED_VERIFIERS)
    for identity in _TRUSTED_BUILTIN_CLASSES:
        rows.setdefault(identity, "")
    return tuple(
        sorted((module, name, verifier_id) for (module, name), verifier_id in rows.items())
    )


def _trusted_builtin_verifier_identity(
    tool: Any,
    method_name: str,
    invoked_verifier: Any,
) -> str | None:
    registration = _TRUSTED_BUILTIN_VERIFIERS.get(type(tool))
    if registration is None:
        return None
    verifier_id, implementation = registration
    if (
        getattr(type(tool), method_name, None) is not implementation
        or not isinstance(invoked_verifier, MethodType)
        or invoked_verifier.__self__ is not tool
        or invoked_verifier.__func__ is not implementation
    ):
        return None
    return verifier_id


def normalize_verification_result(
    value: Any,
    *,
    execution_success: Any,
) -> VerificationResult:
    """Return a fresh, bounded verification result, failing closed if invalid."""
    if isinstance(value, VerificationResult):
        try:
            raw_status = value.status
            raw_verifier = value.verifier
            raw_evidence = value.evidence
        except Exception:
            return VerificationResult()
        if not isinstance(raw_status, VerificationStatus):
            return VerificationResult()
    elif isinstance(value, Mapping):
        try:
            raw_status = value.get("status")
            raw_verifier = value.get("verifier")
            raw_evidence = value.get("evidence")
        except Exception:
            return VerificationResult()
    else:
        return VerificationResult()

    if isinstance(value, Mapping):
        try:
            status = VerificationStatus(raw_status)
        except (TypeError, ValueError):
            return VerificationResult()
    else:
        status = raw_status

    if status == VerificationStatus.NOT_VERIFIED:
        return VerificationResult()

    if not isinstance(raw_verifier, str) or not raw_verifier.strip():
        return VerificationResult()
    if not isinstance(raw_evidence, Mapping):
        return VerificationResult()

    try:
        evidence = dict(raw_evidence)
    except Exception:
        return VerificationResult()

    # Keep only declared, boolean-valued evidence keys. A verifier may attach
    # richer diagnostics alongside the outcome signal (a file path, a count, a
    # safety flag); those must never reach model-facing output, but they also
    # must not erase a genuine outcome. Rejecting the whole map here let a
    # harmless extra key downgrade a real read-back match to "not verified".
    safe_evidence = {
        key: value
        for key, value in evidence.items()
        if type(key) is str
        and key in _SAFE_VERIFICATION_EVIDENCE_KEYS
        and type(value) is bool
    }
    if status == VerificationStatus.VERIFICATION_FAILED:
        return VerificationResult(
            status=status,
            verifier=raw_verifier,
            evidence=safe_evidence,
        )

    outcome = affirmative_outcome(safe_evidence)
    if outcome is False:
        return VerificationResult(
            status=VerificationStatus.VERIFICATION_FAILED,
            verifier=raw_verifier,
            evidence=safe_evidence,
        )

    if safe_evidence.get("completed") is False:
        return VerificationResult()

    if execution_success is not True or outcome is not True:
        return VerificationResult()

    return VerificationResult(
        status=VerificationStatus.VERIFIED,
        verifier=raw_verifier,
        evidence=safe_evidence,
    )


def _receipt_count(value: Any) -> int:
    """Return a non-negative integer count; booleans and junk are zero."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


def verification_claim_allowed(*, verified_tools: Any) -> bool:
    """The single rule linking receipt status to the final answer's wording.

    A final answer may describe work as verified or confirmed only when at
    least one tool call carried a trusted receipt that resolved to
    ``VERIFIED``. Zero verified calls - unverified prose, a failed check, or a
    hand-built result whose receipt was refused - never permits the claim.
    Truthy non-integers (``True``, ``"1"``) do not count as a receipt.
    """
    return _receipt_count(verified_tools) > 0


def verification_status_label(
    *,
    verified_tools: Any = 0,
    failed_tools: Any = 0,
    unverified_tools: Any = 0,
    abandoned_steps: Any = 0,
) -> str:
    """Return the honest evidence grade: ``failed``/``unverified``/``verified``/``none``.

    The order matches the shared summary: a failure outranks an unproven
    success, and any unproven or abandoned step withholds the verified grade.
    """
    if _receipt_count(failed_tools):
        return "failed"
    if _receipt_count(unverified_tools) or _receipt_count(abandoned_steps):
        return "unverified"
    if _receipt_count(verified_tools):
        return "verified"
    return "none"
