"""Channel-based confirmation for consequential tool calls.

The executor already has one confirmation gate and one broker
(:mod:`openjarvis.security.confirmation`). This module does **not** replace
them. It bridges a channel to that gate:

* the gate asks the callback; the callback sends the sender a short code and
  returns :data:`~openjarvis.security.confirmation.CONFIRMATION_DEFERRED`;
* the gate leaves the record pending and reports that nothing ran;
* the sender replies ``/approve <code>`` or ``/deny <code>``;
* an approval resolves the *same* confirmation record through the *same*
  broker and executes the exact captured tool call through the *same*
  ``ToolExecutor`` gates, with the approval redeemed single-use.

The code is bound to the channel, sender and conversation. Only the holder of
the conversation that received the code can spend it, and only once. No text
message ever authorizes an operation by itself.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from openjarvis.security.confirmation import (
    CONFIRMATION_APPROVED,
    CONFIRMATION_DEFERRED,
    ConfirmationRequest,
    confirmation_binding,
)
from openjarvis.security.pairing import normalize_code

logger = logging.getLogger(__name__)

APPROVAL_PENDING = "pending"
APPROVAL_USED = "used"
APPROVAL_DENIED = "denied"
APPROVAL_EXPIRED = "expired"

APPROVAL_APPROVED = "approved"
APPROVAL_ALREADY_USED = "already_used"
APPROVAL_NOT_AUTHORIZED = "not_authorized"
APPROVAL_UNKNOWN = "unknown_approval"
APPROVAL_RATE_LIMITED = "rate_limited"
APPROVAL_INVALID = "invalid"
APPROVAL_EXECUTION_ERROR = "execution_error"
APPROVAL_UNKNOWN_CONFIRMATION = "unknown_confirmation"

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_LENGTH = 8

DEFAULT_APPROVAL_TTL_SECONDS = 120.0
DEFAULT_MAX_PENDING = 64
DEFAULT_MAX_PER_IDENTITY = 4
DEFAULT_FAILURE_LIMIT = 8
FAILURE_WINDOW_SECONDS = 600.0


def _generate_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def _format_code(raw: str) -> str:
    return f"{raw[:4]}-{raw[4:]}" if len(raw) > 4 else raw


def _hash_code(code: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()


class ApprovalCapacityError(RuntimeError):
    """Raised when a sender has too many unanswered approval requests."""


@dataclass
class PendingApproval:
    """One operation waiting for a channel decision."""

    approval_id: str
    salt: str
    code_hash: str
    channel_type: str
    sender_id: str
    conversation_id: str
    confirmation_id: str
    tool_name: str
    target: str
    binding: str
    created_at: float
    expires_at: float
    status: str = APPROVAL_PENDING
    decided_at: float = 0.0
    #: Transient: plaintext code for the notice, never persisted or logged.
    code: str = ""
    #: Transient: the exact executor context, kept in memory only. After a
    #: restart there is no context, so an old code is refused rather than
    #: replayed against a different process state.
    context: Optional[ConfirmationRequest] = field(default=None, repr=False)

    @property
    def expires_in(self) -> float:
        return self.expires_at - time.time()

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "channel_type": self.channel_type,
            "sender_id": self.sender_id,
            "conversation_id": self.conversation_id,
            "confirmation_id": self.confirmation_id,
            "tool_name": self.tool_name,
            "target": self.target,
            "created_at": round(self.created_at, 3),
            "expires_at": round(self.expires_at, 3),
            "expires_in": round(max(0.0, self.expires_at - time.time()), 1),
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class ApprovalOutcome:
    """What the channel should be told after a decision."""

    status: str
    message: str
    approval_id: str = ""
    confirmation_id: str = ""
    result: Any = None
    evidence: str = ""

    @property
    def executed(self) -> bool:
        return self.status == APPROVAL_APPROVED


class ChannelApprovalBroker:
    """Bounded, process-local store of approvals awaiting a channel reply.

    It is deliberately not persisted: an approval that survives a restart is an
    authorization for a process that no longer exists. After a restart the code
    is unknown and is refused, which is visible and recoverable (ask again).
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_APPROVAL_TTL_SECONDS,
        max_pending: int = DEFAULT_MAX_PENDING,
        max_per_identity: int = DEFAULT_MAX_PER_IDENTITY,
        failure_limit: int = DEFAULT_FAILURE_LIMIT,
        failure_window_seconds: float = FAILURE_WINDOW_SECONDS,
        clock: Any = None,
    ) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._max_pending = max(1, int(max_pending))
        self._max_per_identity = max(1, int(max_per_identity))
        self._failure_limit = max(1, int(failure_limit))
        self._failure_window = max(1.0, float(failure_window_seconds))
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._pending: "OrderedDict[str, PendingApproval]" = OrderedDict()
        self._failures: Dict[tuple[str, str], List[float]] = {}

    # -- lifecycle ---------------------------------------------------------

    def request(
        self,
        context: ConfirmationRequest,
        *,
        channel_type: str,
        sender_id: str,
        conversation_id: str = "",
        ttl_seconds: Optional[float] = None,
    ) -> PendingApproval:
        """Capture one blocked tool call and mint a one-time reply code."""
        now = float(self._clock())
        identity = (str(channel_type or ""), str(sender_id or ""))
        with self._lock:
            self._prune_locked(now)
            active = sum(
                1
                for approval in self._pending.values()
                if approval.status == APPROVAL_PENDING
                and approval.expires_at > now
                and (approval.channel_type, approval.sender_id) == identity
            )
            if active >= self._max_per_identity:
                raise ApprovalCapacityError(
                    "There are already several operations waiting for your "
                    "approval. Approve or deny those first."
                )
            if len(self._pending) >= self._max_pending:
                self._evict_locked(now)

            raw = _generate_code()
            salt = secrets.token_hex(16)
            ttl = self._ttl if ttl_seconds is None else max(1.0, float(ttl_seconds))
            approval = PendingApproval(
                approval_id=f"apr_{secrets.token_hex(8)}",
                salt=salt,
                code_hash=_hash_code(raw, salt),
                channel_type=identity[0],
                sender_id=identity[1],
                conversation_id=str(conversation_id or ""),
                confirmation_id=context.record.confirmation_id,
                tool_name=context.record.tool_name,
                target=context.record.target,
                binding=context.record.binding,
                created_at=now,
                expires_at=now + ttl,
                code=_format_code(raw),
                context=context,
            )
            self._pending[approval.approval_id] = approval
            self._pending.move_to_end(approval.approval_id)

        logger.info(
            "Channel approval %s requested for tool %s on %s:%s",
            approval.approval_id,
            approval.tool_name,
            approval.channel_type,
            approval.sender_id,
        )
        return approval

    def notice(self, approval: PendingApproval) -> str:
        """The exact text sent to the sender. Contains no tool arguments.

        Only the redacted target from ``confirmation_target`` is shown, so a
        password typed into a browser field cannot be echoed into the chat.
        """
        seconds = max(0, int(round(approval.expires_in)))
        return (
            "Approval required before this operation runs.\n"
            f"Tool: {approval.tool_name}\n"
            f"Target: {approval.target}\n"
            f"Request: {approval.code} (expires in {seconds}s)\n"
            f"Reply `/approve {approval.code}` to run it once, or "
            f"`/deny {approval.code}` to cancel.\n"
            "Nothing has been executed yet."
        )

    def resolve(
        self,
        code: str,
        *,
        approved: bool,
        channel_type: str,
        sender_id: str,
        conversation_id: str = "",
    ) -> ApprovalOutcome:
        """Validate a reply code and, on approval, execute the exact call once."""
        normalized = normalize_code(code)
        if not normalized:
            return ApprovalOutcome(
                status=APPROVAL_INVALID,
                message="Usage: /approve <code> or /deny <code>.",
            )

        identity = (str(channel_type or ""), str(sender_id or ""))
        now = float(self._clock())
        with self._lock:
            self._prune_locked(now)
            if self._identity_locked_locked(identity, now):
                return ApprovalOutcome(
                    status=APPROVAL_RATE_LIMITED,
                    message=(
                        "Too many failed approval attempts from this sender. "
                        "Wait a few minutes and try again."
                    ),
                )

            match: Optional[PendingApproval] = None
            for approval in self._pending.values():
                if hmac.compare_digest(
                    _hash_code(normalized, approval.salt),
                    approval.code_hash,
                ):
                    match = approval
                    break

            if match is None:
                self._record_failure_locked(identity, now)
                logger.warning(
                    "Rejected unknown approval code from %s:%s",
                    identity[0],
                    identity[1],
                )
                return ApprovalOutcome(
                    status=APPROVAL_UNKNOWN,
                    message=(
                        "That approval code is not valid. It may have expired, "
                        "been used already, or been issued before a restart. "
                        "Ask again to create a new request."
                    ),
                )

            if (
                match.channel_type != identity[0]
                or match.sender_id != identity[1]
                or (
                    match.conversation_id
                    and match.conversation_id != str(conversation_id or "")
                )
            ):
                # Do not touch the legitimate user's pending record: a guess
                # from another sender must not cancel or burn it.
                self._record_failure_locked(identity, now)
                logger.warning(
                    "Rejected approval code from unauthorized %s:%s (bound to %s:%s)",
                    identity[0],
                    identity[1],
                    match.channel_type,
                    match.sender_id,
                )
                return ApprovalOutcome(
                    status=APPROVAL_NOT_AUTHORIZED,
                    message=(
                        "This approval request belongs to a different sender or "
                        "conversation. It was not approved and nothing ran."
                    ),
                    approval_id=match.approval_id,
                    confirmation_id=match.confirmation_id,
                )

            if match.status == APPROVAL_USED:
                return ApprovalOutcome(
                    status=APPROVAL_ALREADY_USED,
                    message=(
                        "That approval was already spent. Nothing else ran; ask "
                        "again if you need another operation."
                    ),
                    approval_id=match.approval_id,
                    confirmation_id=match.confirmation_id,
                )
            if match.status == APPROVAL_DENIED:
                return ApprovalOutcome(
                    status=APPROVAL_DENIED,
                    message="That operation was denied. Nothing ran.",
                    approval_id=match.approval_id,
                    confirmation_id=match.confirmation_id,
                )
            if match.status == APPROVAL_EXPIRED or now >= match.expires_at:
                match.status = APPROVAL_EXPIRED
                match.decided_at = now
                return ApprovalOutcome(
                    status=APPROVAL_EXPIRED,
                    message=(
                        "That approval request expired. Nothing ran; ask again "
                        "if you still want the operation."
                    ),
                    approval_id=match.approval_id,
                    confirmation_id=match.confirmation_id,
                )
            if match.status != APPROVAL_PENDING:
                return ApprovalOutcome(
                    status=APPROVAL_ALREADY_USED,
                    message="That approval request is closed. Nothing ran.",
                    approval_id=match.approval_id,
                    confirmation_id=match.confirmation_id,
                )

            # Reserve before doing any work. A second reply in another thread
            # sees USED and cannot execute a second copy.
            match.status = APPROVAL_USED if approved else APPROVAL_DENIED
            match.decided_at = now
            match.code = ""
            context = match.context

        if not approved:
            if context is not None:
                try:
                    context.broker.decide(
                        match.confirmation_id,
                        False,
                        reason="denied through a messaging channel",
                    )
                except Exception:  # noqa: BLE001 - report, never pretend
                    logger.exception("Could not record channel denial")
            return ApprovalOutcome(
                status=APPROVAL_DENIED,
                message=(
                    f"Denied. `{match.tool_name}` was not executed. Request "
                    f"{match.approval_id} is closed."
                ),
                approval_id=match.approval_id,
                confirmation_id=match.confirmation_id,
            )

        if context is None:
            return ApprovalOutcome(
                status=APPROVAL_UNKNOWN_CONFIRMATION,
                message=(
                    "The approval could not be completed because the request "
                    "is no longer held by this process. Nothing ran. Ask again."
                ),
                approval_id=match.approval_id,
                confirmation_id=match.confirmation_id,
            )

        return self._execute(match, context)

    def cancel(self, approval: PendingApproval, *, reason: str = "") -> None:
        """Close a request that could not be delivered or is no longer wanted."""
        with self._lock:
            if approval.status == APPROVAL_PENDING:
                approval.status = APPROVAL_EXPIRED
                approval.decided_at = float(self._clock())
                approval.code = ""
        logger.info(
            "Channel approval %s cancelled%s",
            approval.approval_id,
            f": {reason}" if reason else "",
        )

    # -- execution ---------------------------------------------------------

    def _execute(
        self,
        approval: PendingApproval,
        context: ConfirmationRequest,
    ) -> ApprovalOutcome:
        """Redeem the same record and run the exact captured tool call."""
        # A stale approval must not run against arguments that changed in
        # memory; the record binding is the authority for both.
        if confirmation_binding(context.record.tool_name, context.params) != (
            approval.binding
        ):
            return ApprovalOutcome(
                status=APPROVAL_EXECUTION_ERROR,
                message=(
                    "The approval no longer matches the stored operation. "
                    "Nothing ran; ask again."
                ),
                approval_id=approval.approval_id,
                confirmation_id=approval.confirmation_id,
            )

        try:
            record = context.broker.decide(
                approval.confirmation_id,
                True,
                reason="approved through a messaging channel",
            )
        except Exception:  # noqa: BLE001 - an error is not an approval
            logger.exception("Could not record channel approval")
            return ApprovalOutcome(
                status=APPROVAL_EXECUTION_ERROR,
                message="The approval could not be recorded. Nothing ran.",
                approval_id=approval.approval_id,
                confirmation_id=approval.confirmation_id,
            )

        if record is None:
            return ApprovalOutcome(
                status=APPROVAL_UNKNOWN_CONFIRMATION,
                message=(
                    "The confirmation is no longer known to this process "
                    "(it may have restarted). Nothing ran. Ask again."
                ),
                approval_id=approval.approval_id,
                confirmation_id=approval.confirmation_id,
            )
        if record.status != CONFIRMATION_APPROVED:
            return ApprovalOutcome(
                status=APPROVAL_EXPIRED,
                message=(
                    "The confirmation expired before it could run. Nothing ran. "
                    "Ask again if you still want the operation."
                ),
                approval_id=approval.approval_id,
                confirmation_id=approval.confirmation_id,
            )

        try:
            from openjarvis.core.execution import operation_context
            from openjarvis.tools._stubs import ToolExecutor

            executor = ToolExecutor(
                [context.tool],
                bus=context.bus,
                capability_policy=context.capability_policy,
                rate_limiter=context.rate_limiter,
                agent_id=context.agent_id,
                # The approval is redeemed through the gate itself. A second
                # interactive prompt here would be a second authorization.
                enforce_confirmation=True,
                # Redeem against the broker that issued the record. Falling
                # back to the process-wide broker would make every approval
                # from an agent that owns its own broker look unknown.
                confirmation_broker=context.broker,
            )
            with operation_context(
                task_id=context.task_id,
                project=context.project,
            ):
                result = executor.execute(context.tool_call, preapproved=record)
        except Exception as exc:  # noqa: BLE001 - report, never claim success
            logger.exception("Channel-approved execution failed")
            return ApprovalOutcome(
                status=APPROVAL_EXECUTION_ERROR,
                message=(
                    f"The approved operation could not run ({type(exc).__name__}). "
                    "Nothing is claimed to have succeeded."
                ),
                approval_id=approval.approval_id,
                confirmation_id=approval.confirmation_id,
            )

        evidence = format_execution_evidence(approval, result)
        logger.info(
            "Channel approval %s executed tool %s (success=%s)",
            approval.approval_id,
            approval.tool_name,
            getattr(result, "success", None),
        )
        return ApprovalOutcome(
            status=APPROVAL_APPROVED,
            message=evidence,
            approval_id=approval.approval_id,
            confirmation_id=approval.confirmation_id,
            result=result,
            evidence=evidence,
        )

    # -- inspection / internals -------------------------------------------

    def snapshot(self) -> List[Dict[str, Any]]:
        now = float(self._clock())
        with self._lock:
            self._prune_locked(now)
            return [item.to_public_dict() for item in self._pending.values()]

    def pending_count(self) -> int:
        now = float(self._clock())
        with self._lock:
            self._prune_locked(now)
            return sum(
                1
                for item in self._pending.values()
                if item.status == APPROVAL_PENDING and item.expires_at > now
            )

    def _identity_locked_locked(
        self,
        identity: tuple[str, str],
        now: float,
    ) -> bool:
        window = self._recent_failures_locked(identity, now)
        return len(window) >= self._failure_limit

    def _recent_failures_locked(
        self,
        identity: tuple[str, str],
        now: float,
    ) -> List[float]:
        window = self._failures.get(identity, [])
        cutoff = now - self._failure_window
        recent = [stamp for stamp in window if stamp >= cutoff]
        if recent:
            self._failures[identity] = recent
        else:
            self._failures.pop(identity, None)
        return recent

    def _record_failure_locked(
        self,
        identity: tuple[str, str],
        now: float,
    ) -> None:
        window = self._recent_failures_locked(identity, now)
        window.append(now)
        self._failures[identity] = window

    def _prune_locked(self, now: float) -> None:
        for approval in self._pending.values():
            if approval.status == APPROVAL_PENDING and now >= approval.expires_at:
                approval.status = APPROVAL_EXPIRED
                approval.decided_at = now
                approval.code = ""
        for key, approval in list(self._pending.items()):
            if approval.status != APPROVAL_PENDING and len(self._pending) > (
                self._max_pending // 2
            ):
                self._pending.pop(key, None)

    def _evict_locked(self, now: float) -> None:
        for key, approval in list(self._pending.items()):
            if approval.status != APPROVAL_PENDING or now >= approval.expires_at:
                self._pending.pop(key, None)
                if len(self._pending) < self._max_pending:
                    return
        if self._pending:
            self._pending.popitem(last=False)


def format_execution_evidence(approval: PendingApproval, result: Any) -> str:
    """Render what actually happened, including the receipt id when present."""
    success = getattr(result, "success", None) is True
    lines = [
        "Approved operation executed once.",
        f"Tool: {approval.tool_name}",
        f"Target: {approval.target}",
        f"Outcome: {'succeeded' if success else 'failed'}",
    ]
    content = str(getattr(result, "content", "") or "").strip()
    if content:
        lines.append(f"Result: {content[:600]}")
    verification = getattr(result, "verification", None)
    status = getattr(verification, "status", None)
    status_value = getattr(status, "value", status)
    if status_value:
        verifier = str(getattr(verification, "verifier", "") or "")
        lines.append(
            f"Verification: {status_value}" + (f" ({verifier})" if verifier else "")
        )
    receipt = getattr(result, "operation_receipt", None)
    receipt_id = ""
    if receipt is not None:
        receipt_id = str(
            getattr(receipt, "operation_id", "")
            or getattr(receipt, "receipt_id", "")
            or ""
        )
    if receipt_id:
        lines.append(f"Operation receipt: {receipt_id}")
    lines.append(f"Confirmation: {approval.confirmation_id}")
    lines.append(f"Request: {approval.approval_id}")
    return "\n".join(lines)


class ChannelConfirmationHandler:
    """The executor callback a channel turn installs.

    ``handle_confirmation`` captures the blocked call and sends a code. It
    returns :data:`~openjarvis.security.confirmation.CONFIRMATION_DEFERRED`, so
    the gate does not treat silence as consent.
    """

    def __init__(
        self,
        *,
        broker: ChannelApprovalBroker,
        channel_type: str,
        sender_id: str,
        conversation_id: str = "",
        send: Optional[Callable[[str], bool]] = None,
        pairing_store: Any = None,
        require_pairing: bool = True,
        enabled: bool = True,
    ) -> None:
        self._broker = broker
        self._channel_type = channel_type
        self._sender_id = sender_id
        self._conversation_id = conversation_id
        self._send = send
        self._pairing = pairing_store
        self._require_pairing = bool(require_pairing)
        self._enabled = bool(enabled)

    def __call__(self, prompt: str) -> bool:  # pragma: no cover - defensive
        # Only used if an executor ignores ``handle_confirmation``. Silence is
        # not approval.
        return False

    def handle_confirmation(self, context: ConfirmationRequest) -> Any:
        if not self._enabled:
            self._notify(
                "This action needs confirmation, but channel approvals are "
                "disabled. It was not executed."
            )
            return False

        if (
            self._require_pairing
            and self._pairing is not None
            and not self._pairing.is_paired(self._channel_type, self._sender_id)
        ):
            self._notify(
                "A consequential operation needs confirmation, but this sender "
                "is not paired with JARVIS. Nothing ran. The operator can run "
                "`jarvis channel pair` to issue a short-lived code, then reply "
                "`/pair <code>`."
            )
            logger.warning(
                "Refused unpaired channel confirmation on %s:%s",
                self._channel_type,
                self._sender_id,
            )
            return False

        try:
            pending = self._broker.request(
                context,
                channel_type=self._channel_type,
                sender_id=self._sender_id,
                conversation_id=self._conversation_id,
            )
        except ApprovalCapacityError as exc:
            self._notify(f"{exc} Nothing ran.")
            return False
        except Exception:  # noqa: BLE001 - asking failed, so nothing may run
            logger.exception("Could not create a channel approval request")
            self._notify(
                "The approval request could not be created. The operation was "
                "not executed."
            )
            return False

        notice = self._broker.notice(pending)
        if not self._notify(notice):
            self._broker.cancel(pending, reason="the approval notice was not delivered")
            return False
        return CONFIRMATION_DEFERRED

    def _notify(self, text: str) -> bool:
        if self._send is None:
            return False
        try:
            return bool(self._send(text))
        except Exception:  # noqa: BLE001 - delivery failure is not approval
            logger.exception("Could not deliver a channel approval notice")
            return False


__all__ = [
    "APPROVAL_ALREADY_USED",
    "APPROVAL_APPROVED",
    "APPROVAL_DENIED",
    "APPROVAL_EXECUTION_ERROR",
    "APPROVAL_EXPIRED",
    "APPROVAL_INVALID",
    "APPROVAL_NOT_AUTHORIZED",
    "APPROVAL_PENDING",
    "APPROVAL_RATE_LIMITED",
    "APPROVAL_UNKNOWN",
    "APPROVAL_UNKNOWN_CONFIRMATION",
    "APPROVAL_USED",
    "ApprovalCapacityError",
    "ApprovalOutcome",
    "ChannelApprovalBroker",
    "ChannelConfirmationHandler",
    "PendingApproval",
    "format_execution_evidence",
]
