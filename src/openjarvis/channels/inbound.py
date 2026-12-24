"""Shared inbound safeguards for every channel delivery path.

Two things must happen before any channel text reaches an agent:

* **Duplicate suppression.** Providers retry webhooks and re-deliver messages.
  The same message id must not run an operation or bill a model call twice. A
  message with no provider id is never deduplicated by content, because
  legitimate users say "ok" twice.
* **Security commands.** ``/pair``, ``/approve`` and ``/deny`` are exact,
  structured commands. They are handled here, before chat routing, so the two
  inbound paths (raw adapters and webhooks) cannot disagree about them.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

_APPROVE_COMMANDS = {"/approve", "/deny", "/reject"}


def inbound_key(
    *,
    channel_type: str,
    sender_id: str,
    conversation_id: str,
    message_id: str,
    content: str,
) -> str:
    """Build the duplicate-suppression key for one delivery.

    Provider ids are scoped to a conversation on some platforms and reused in
    test fixtures; including the conversation and a digest of the body means a
    retry (identical in all four) is dropped while a genuinely different
    message that happens to reuse an id is still processed.
    """
    digest = hashlib.sha256((content or "").encode("utf-8")).hexdigest()[:16]
    return f"{channel_type}:{conversation_id}:{sender_id}:{message_id}:{digest}"


class InboundDeduplicator:
    """Bounded, thread-safe memory of recently seen provider message ids."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 600.0,
        max_entries: int = 2048,
        clock: Any = None,
    ) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._max = max(1, int(max_entries))
        self._clock = clock or time.time
        self._seen: "OrderedDict[str, float]" = OrderedDict()
        self._lock = threading.Lock()

    def seen(self, key: str) -> bool:
        """Return True when *key* was already delivered; mark it otherwise."""
        normalized = str(key or "").strip()
        if not normalized:
            return False
        now = float(self._clock())
        with self._lock:
            cutoff = now - self._ttl
            while self._seen:
                oldest_key, stamp = next(iter(self._seen.items()))
                if stamp >= cutoff:
                    break
                self._seen.pop(oldest_key, None)
            if normalized in self._seen:
                return True
            self._seen[normalized] = now
            self._seen.move_to_end(normalized)
            while len(self._seen) > self._max:
                self._seen.popitem(last=False)
            return False


def handle_security_command(
    text: str,
    *,
    pairing: Any,
    approvals: Any,
    channel_type: str,
    sender_id: str,
    conversation_id: str = "",
    require_pairing: bool = True,
    pairing_enabled: bool = True,
    approvals_enabled: bool = True,
) -> Optional[str]:
    """Answer a pairing or approval command, or return ``None`` for chat.

    Approval requires the exact command and the exact code. Free-form text such
    as "yes" or "approve it" deliberately falls through to the agent, where it
    cannot authorize anything: only :meth:`ChannelApprovalBroker.resolve` can.
    """
    stripped = (text or "").strip()
    if not stripped.startswith("/"):
        return None
    parts = stripped.split()
    command = parts[0].lower()

    if command == "/pair":
        if not pairing_enabled or pairing is None:
            return "Pairing is disabled for this JARVIS."
        if len(parts) < 2:
            return (
                "Send the code printed by `jarvis channel pair`, for example "
                "`/pair ABCD-EFGH`. The code is short-lived and can be used once."
            )
        result = pairing.redeem(
            parts[1],
            channel_type=channel_type,
            sender_id=sender_id,
            conversation_id=conversation_id,
        )
        return result.message

    if command in _APPROVE_COMMANDS:
        if not approvals_enabled or approvals is None:
            return "Channel approvals are disabled for this JARVIS."
        if len(parts) < 2:
            return (
                "Usage: `/approve <code>` or `/deny <code>`, using the code "
                "from the approval request."
            )
        if require_pairing and pairing is not None:
            if not pairing.is_paired(channel_type, sender_id):
                return (
                    "This sender is not paired with JARVIS, so it cannot "
                    "approve operations. Nothing ran. The operator can issue a "
                    "pairing code with `jarvis channel pair`."
                )
        outcome = approvals.resolve(
            parts[1],
            approved=command == "/approve",
            channel_type=channel_type,
            sender_id=sender_id,
            conversation_id=conversation_id,
        )
        return outcome.message

    return None


__all__ = ["InboundDeduplicator", "handle_security_command", "inbound_key"]
