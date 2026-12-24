"""Single-use confirmation records for consequential tool calls.

The executor already had a confirmation *gate*: a tool declaring
``requires_confirmation`` is refused unless an interactive callback approves it.
That gate answers "did somebody say yes?" and nothing else. It does not answer
the four questions a real authorization needs:

* **which** action and target were approved,
* **when** the approval stops being valid,
* whether it was **already used** for an earlier call,
* and what happens to the **record** when the answer is no.

This module supplies those as one immutable record and one broker, and the
executor consults it at the existing gate. It is deliberately not a second
architecture: there is still one place that asks, one callback shape
(``str -> bool``), and one configuration flag (``security.enforce_tool_confirmation``).

The record is bound to a digest of the tool name and its full arguments, so an
approval for ``browser_click {"selector": "#buy"}`` cannot be replayed for
``browser_click {"selector": "#delete"}``. The digest is what is compared; the
human-readable target is stored for the audit trail, with credential-shaped
values redacted.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Mapping, Optional, Tuple

CONFIRMATION_PENDING = "pending"
CONFIRMATION_APPROVED = "approved"
CONFIRMATION_DENIED = "denied"
CONFIRMATION_EXPIRED = "expired"
CONFIRMATION_USED = "used"
#: Enforcement was turned off by the operator. Recorded so a sensitive call
#: that ran unasked leaves a trace instead of vanishing.
CONFIRMATION_SKIPPED = "skipped"
#: A channel handler has asked the human and is still waiting. The gate leaves
#: the record pending and reports that nothing ran; only the approval layer may
#: later decide and redeem it.
CONFIRMATION_DEFERRED = "deferred"

RISK_CONSEQUENTIAL = "consequential"
RISK_READ = "read"

DEFAULT_TTL_SECONDS = 300.0
MAX_RECORDS = 1024

#: Argument names whose *values* are never copied into the audit target.
_SECRET_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
)

#: Arguments that describe what an action acts on, in display order.
_TARGET_KEYS = (
    "url",
    "selector",
    "target",
    "element",
    "query",
    "text",
    "path",
    "command",
    "code",
    "sql",
)


def _is_secret_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(part in lowered for part in _SECRET_KEY_PARTS)


#: Values that name a credential-shaped *field*. Typing into one of these is a
#: credential action even though the argument is generically called ``text``.
_SECRET_VALUE_PARTS = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "api-key",
    "apikey",
    "api_key",
    "cvv",
    "cvc",
    "card-number",
    "card_number",
    "otp",
    "pin",
)


def _names_a_credential_field(value: Any) -> bool:
    lowered = str(value or "").lower()
    return any(part in lowered for part in _SECRET_VALUE_PARTS)


def _typed_text_is_a_credential(params: Mapping[str, Any]) -> bool:
    """True when the arguments type into a credential-shaped field.

    ``browser_type`` calls its payload ``text``, so the key alone cannot say
    whether it is a message or a password. The field it targets can, and a value
    typed into a password box must not be stored in an audit record.
    """
    return any(
        _names_a_credential_field(params.get(key))
        for key in ("selector", "target", "element", "query", "name", "field")
    )


def canonical_arguments(params: Any) -> str:
    """Return a stable JSON form of the arguments a confirmation binds to.

    ``_taint`` is an internal transport key, not part of the action, so it is
    excluded. Sorting and compact separators make the digest independent of
    dictionary insertion order.
    """
    if not isinstance(params, Mapping):
        return "{}"
    clean = {str(key): value for key, value in params.items() if key != "_taint"}
    return json.dumps(clean, sort_keys=True, default=str, separators=(",", ":"))


def confirmation_binding(tool_name: Any, params: Any = None) -> str:
    """Digest of *(tool, arguments)* - the identity a confirmation approves."""
    payload = f"{tool_name or ''}\x00{canonical_arguments(params)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def confirmation_target(params: Any = None) -> str:
    """Human-readable description of the target, for the audit trail.

    Credential-shaped values are replaced, because the target is displayed and
    persisted; the binding digest still covers them, so nothing is lost from
    the security check.
    """
    if not isinstance(params, Mapping):
        return "no arguments"
    parts: List[str] = []
    seen: set[str] = set()
    typed_secret = _typed_text_is_a_credential(params)
    for key in _TARGET_KEYS:
        if key not in params:
            continue
        value = params.get(key)
        if value in (None, ""):
            continue
        seen.add(key)
        secret = _is_secret_key(key) or (key == "text" and typed_secret)
        shown = "[redacted]" if secret else str(value)
        parts.append(f"{key}={shown[:120]}")
    if not parts:
        names = sorted(str(key) for key in params if key != "_taint")
        if not names:
            return "no arguments"
        return f"args={','.join(names[:6])}"
    return " ".join(parts)[:200]


def risk_category(tool_name: Any, *, consequential: bool) -> str:
    """Classify an action. The tool's own declaration decides."""
    return RISK_CONSEQUENTIAL if consequential else RISK_READ


@dataclass(frozen=True, slots=True)
class ConfirmationRecord:
    """One authorization decision, bound to one exact action and target."""

    confirmation_id: str
    parent_task_id: str
    operation_id: str
    tool_name: str
    action: str
    target: str
    binding: str
    risk: str
    created_at: float
    expires_at: float
    status: str
    decided_at: float = 0.0
    used_at: float = 0.0
    reason: str = ""

    @property
    def expires_in(self) -> float:
        """Seconds until expiry; negative once it has passed."""
        return self.expires_at - time.time()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "confirmation_id": self.confirmation_id,
            "parent_task_id": self.parent_task_id,
            "operation_id": self.operation_id,
            "tool_name": self.tool_name,
            "action": self.action,
            "target": self.target,
            "risk": self.risk,
            "created_at": round(self.created_at, 3),
            "expires_at": round(self.expires_at, 3),
            "status": self.status,
            "decided_at": round(self.decided_at, 3),
            "used_at": round(self.used_at, 3),
            "reason": self.reason,
        }


#: Actionable explanations for every refusal reason ``consume`` can return.
REFUSAL_MESSAGES = {
    "unknown_confirmation": "the confirmation id is unknown; ask again",
    "already_used": "this approval was already used for an earlier call",
    "denied": "confirmation was denied",
    "expired": "the confirmation expired before the action ran",
    "not_approved": "the confirmation was never approved",
    "action_changed": "the tool changed after approval",
    "target_changed": "the arguments changed after approval",
}


class ConfirmationBroker:
    """Issues and validates single-use confirmation records.

    A broker is process-local and bounded. It deliberately does not persist: a
    pending question that survives a restart is a question nobody is waiting to
    answer. The *outcome* of a confirmation that reached execution is carried on
    the operation receipt, which is what durable history stores.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_records: int = MAX_RECORDS,
        clock: Any = None,
    ) -> None:
        self._ttl = max(0.0, float(ttl_seconds))
        self._max = max(1, int(max_records))
        self._clock = clock or time.time
        self._records: "OrderedDict[str, ConfirmationRecord]" = OrderedDict()
        self._lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------

    def request(
        self,
        *,
        tool_name: str,
        params: Any = None,
        parent_task_id: str = "",
        operation_id: str = "",
        risk: str = RISK_CONSEQUENTIAL,
    ) -> ConfirmationRecord:
        """Open a pending confirmation for one exact action and target."""
        now = float(self._clock())
        record = ConfirmationRecord(
            confirmation_id=f"cfm_{uuid.uuid4().hex}",
            parent_task_id=str(parent_task_id or "")[:120],
            operation_id=str(operation_id or "")[:80],
            tool_name=str(tool_name or "")[:80],
            action=str(tool_name or "")[:80],
            target=confirmation_target(params),
            binding=confirmation_binding(tool_name, params),
            risk=str(risk or RISK_CONSEQUENTIAL)[:40],
            created_at=now,
            expires_at=now + self._ttl,
            status=CONFIRMATION_PENDING,
        )
        with self._lock:
            self._records[record.confirmation_id] = record
            self._records.move_to_end(record.confirmation_id)
            self._prune_locked(now)
        return record

    def decide(
        self,
        confirmation_id: str,
        approved: bool,
        *,
        reason: str = "",
    ) -> Optional[ConfirmationRecord]:
        """Record the operator's answer. Never revives a settled record."""
        now = float(self._clock())
        with self._lock:
            record = self._records.get(confirmation_id)
            if record is None:
                return None
            if record.status != CONFIRMATION_PENDING:
                return record
            if now >= record.expires_at:
                updated = replace(
                    record,
                    status=CONFIRMATION_EXPIRED,
                    decided_at=now,
                    reason=reason or "expired before a decision",
                )
            else:
                updated = replace(
                    record,
                    status=CONFIRMATION_APPROVED if approved else CONFIRMATION_DENIED,
                    decided_at=now,
                    reason=str(reason or "")[:200],
                )
            self._records[confirmation_id] = updated
            return updated

    def record_skipped(
        self,
        *,
        tool_name: str,
        params: Any = None,
        parent_task_id: str = "",
        operation_id: str = "",
        reason: str = "",
    ) -> ConfirmationRecord:
        """Record a sensitive call that ran because enforcement was disabled."""
        now = float(self._clock())
        record = ConfirmationRecord(
            confirmation_id=f"cfm_{uuid.uuid4().hex}",
            parent_task_id=str(parent_task_id or "")[:120],
            operation_id=str(operation_id or "")[:80],
            tool_name=str(tool_name or "")[:80],
            action=str(tool_name or "")[:80],
            target=confirmation_target(params),
            binding=confirmation_binding(tool_name, params),
            risk=RISK_CONSEQUENTIAL,
            created_at=now,
            expires_at=now,
            status=CONFIRMATION_SKIPPED,
            decided_at=now,
            used_at=now,
            reason=str(reason or "confirmation enforcement disabled")[:200],
        )
        with self._lock:
            self._records[record.confirmation_id] = record
            self._records.move_to_end(record.confirmation_id)
            self._prune_locked(now)
        return record

    def consume(
        self,
        confirmation_id: str,
        *,
        tool_name: str,
        params: Any = None,
    ) -> Tuple[Optional[ConfirmationRecord], str]:
        """Redeem an approval for one call.

        Returns ``(record, reason)``. ``reason`` is empty only when the record
        authorises *this exact* action and target. A non-empty reason is a
        refusal, never a warning.
        """
        now = float(self._clock())
        with self._lock:
            record = self._records.get(confirmation_id)
            if record is None:
                return None, "unknown_confirmation"
            if record.status == CONFIRMATION_USED:
                return record, "already_used"
            if record.status == CONFIRMATION_DENIED:
                return record, "denied"
            if record.status == CONFIRMATION_EXPIRED:
                return record, "expired"
            if record.status == CONFIRMATION_SKIPPED:
                return record, "skipped"
            if record.status == CONFIRMATION_PENDING:
                return record, "not_approved"
            if now >= record.expires_at:
                expired = replace(
                    record,
                    status=CONFIRMATION_EXPIRED,
                    reason="expired before use",
                )
                self._records[confirmation_id] = expired
                return expired, "expired"
            if str(tool_name or "") != record.tool_name:
                return record, "action_changed"
            if confirmation_binding(tool_name, params) != record.binding:
                return record, "target_changed"
            used = replace(record, status=CONFIRMATION_USED, used_at=now)
            self._records[confirmation_id] = used
            return used, ""

    # -- inspection --------------------------------------------------------

    def get(self, confirmation_id: str) -> Optional[ConfirmationRecord]:
        with self._lock:
            return self._records.get(confirmation_id)

    def snapshot(self, *, limit: int = 64) -> List[Dict[str, Any]]:
        """Return the most recent records, newest last."""
        with self._lock:
            records = list(self._records.values())[-max(1, int(limit)) :]
        return [record.to_dict() for record in records]

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)

    # -- internals ---------------------------------------------------------

    def _prune_locked(self, now: float) -> None:
        """Keep the store bounded; settled records are evicted first.

        A live pending record is the last thing dropped, but it is still
        dropped when nothing else is left. An unanswered question is not
        evidence - and losing it makes ``consume`` return
        ``unknown_confirmation``, which is a refusal, so eviction can never
        turn into an approval.
        """
        if len(self._records) <= self._max:
            return
        for key in list(self._records):
            if len(self._records) <= self._max:
                break
            record = self._records[key]
            if record.status == CONFIRMATION_PENDING and record.expires_at > now:
                continue
            self._records.pop(key, None)
        for key in list(self._records):
            if len(self._records) <= self._max:
                break
            self._records.pop(key, None)


@dataclass(frozen=True, slots=True)
class ConfirmationRequest:
    """One pending confirmation, captured at the executor gate.

    A synchronous callback only needs the prompt string. A channel has to carry
    the request outside the turn (send a code, wait for a later message), so it
    needs the exact tool, arguments, broker and security context that produced
    the record. Capturing them here keeps deferred execution on the *same*
    executor gates instead of a parallel path.
    """

    record: "ConfirmationRecord"
    prompt: str
    broker: "ConfirmationBroker"
    tool: Any
    tool_call: Any
    params: Dict[str, Any]
    operation_id: str
    task_id: str
    project: str
    bus: Any = None
    capability_policy: Any = None
    rate_limiter: Any = None
    agent_id: str = ""


_BROKER = ConfirmationBroker()


def current_broker() -> ConfirmationBroker:
    """Return the process-wide broker the executor uses by default."""
    return _BROKER


def reset_confirmations() -> None:
    """Replace the process-wide broker. Test isolation, and nothing else."""
    global _BROKER
    _BROKER = ConfirmationBroker()


__all__ = [
    "CONFIRMATION_APPROVED",
    "CONFIRMATION_DEFERRED",
    "CONFIRMATION_DENIED",
    "CONFIRMATION_EXPIRED",
    "CONFIRMATION_PENDING",
    "CONFIRMATION_SKIPPED",
    "CONFIRMATION_USED",
    "ConfirmationBroker",
    "ConfirmationRecord",
    "ConfirmationRequest",
    "DEFAULT_TTL_SECONDS",
    "MAX_RECORDS",
    "REFUSAL_MESSAGES",
    "RISK_CONSEQUENTIAL",
    "RISK_READ",
    "canonical_arguments",
    "confirmation_binding",
    "confirmation_target",
    "current_broker",
    "reset_confirmations",
    "risk_category",
]
