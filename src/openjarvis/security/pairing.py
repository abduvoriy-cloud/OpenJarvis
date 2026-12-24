"""Out-of-band pairing for messaging identities.

Chatting through a channel proves only that *somebody* holds a phone number.
It does not prove that the person is the operator who owns this JARVIS, so a
channel message must never be able to grant itself authority over consequential
actions. Pairing closes that gap with a short code that travels out of band:

1. the operator runs ``jarvis channel pair --channel-type <type> --sender <id>``
   on the machine that runs JARVIS;
2. that command prints a short-lived code **locally** and stores only its
   salted hash;
3. the person in the channel sends ``/pair <code>``;
4. the code is accepted only from the exact channel, sender and (when supplied)
   conversation the operator named, exactly once, before it expires.

Nothing in this module logs or persists a plaintext code. Challenges are
hashed, expired on use, and rate limited; identities are persisted so a paired
user stays paired across restarts. Failed attempts are attributed to the
*sender*, not to a guessed challenge, so an attacker cannot burn a legitimate
user's code by guessing it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PAIRING_PENDING = "pending"
PAIRING_PAIRED = "paired"
PAIRING_EXPIRED = "expired"
PAIRING_USED = "used"
PAIRING_LOCKED = "locked"
PAIRING_RATE_LIMITED = "rate_limited"
PAIRING_INVALID = "invalid"
PAIRING_DISABLED = "disabled"

#: Unambiguous alphabet: no 0/O or 1/I confusion when a human retypes a code.
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_LENGTH = 8

DEFAULT_TTL_SECONDS = 300.0
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_ISSUE_LIMIT = 5
DEFAULT_FAILURE_LIMIT = 10
RATE_WINDOW_SECONDS = 600.0
MAX_CHALLENGES = 64

STORAGE_VERSION = 1


def normalize_code(code: Any) -> str:
    """Return the canonical form of a typed pairing code.

    Humans paste codes with dashes, spaces and mixed case; the digest is over
    this canonical form. Only ASCII letters and digits are kept.
    """
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def _hash_code(code: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()


def _format_code(raw: str) -> str:
    return f"{raw[:4]}-{raw[4:]}" if len(raw) > 4 else raw


def _generate_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


@dataclass(frozen=True, slots=True)
class PairingChallenge:
    """One short-lived, single-use invitation to pair an identity."""

    challenge_id: str
    channel_type: str
    sender_id: str
    conversation_id: str
    label: str
    salt: str
    code_hash: str
    created_at: float
    expires_at: float
    attempts: int = 0
    status: str = PAIRING_PENDING

    @property
    def expires_in(self) -> float:
        return self.expires_at - time.time()

    def to_public_dict(self) -> Dict[str, Any]:
        """Safe representation: never includes the salt or the code hash."""
        return {
            "challenge_id": self.challenge_id,
            "channel_type": self.channel_type,
            "sender_id": self.sender_id,
            "conversation_id": self.conversation_id,
            "label": self.label,
            "created_at": round(self.created_at, 3),
            "expires_at": round(self.expires_at, 3),
            "expires_in": round(max(0.0, self.expires_at - time.time()), 1),
            "attempts": self.attempts,
            "status": self.status,
        }

    def _to_storage(self) -> Dict[str, Any]:
        return {
            "challenge_id": self.challenge_id,
            "channel_type": self.channel_type,
            "sender_id": self.sender_id,
            "conversation_id": self.conversation_id,
            "label": self.label,
            "salt": self.salt,
            "code_hash": self.code_hash,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "attempts": self.attempts,
            "status": self.status,
        }

    @classmethod
    def _from_storage(cls, raw: Dict[str, Any]) -> "PairingChallenge":
        return cls(
            challenge_id=str(raw.get("challenge_id", "")),
            channel_type=str(raw.get("channel_type", "")),
            sender_id=str(raw.get("sender_id", "")),
            conversation_id=str(raw.get("conversation_id", "")),
            label=str(raw.get("label", "")),
            salt=str(raw.get("salt", "")),
            code_hash=str(raw.get("code_hash", "")),
            created_at=float(raw.get("created_at", 0.0) or 0.0),
            expires_at=float(raw.get("expires_at", 0.0) or 0.0),
            attempts=int(raw.get("attempts", 0) or 0),
            status=str(raw.get("status", PAIRING_PENDING)),
        )


@dataclass(frozen=True, slots=True)
class PairedIdentity:
    """A verified mapping from a channel identity to this JARVIS."""

    channel_type: str
    sender_id: str
    conversation_id: str
    label: str
    paired_at: float
    challenge_id: str = ""

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "channel_type": self.channel_type,
            "sender_id": self.sender_id,
            "conversation_id": self.conversation_id,
            "label": self.label,
            "paired_at": round(self.paired_at, 3),
        }


@dataclass(frozen=True, slots=True)
class PairingResult:
    """Outcome of issuing or redeeming a pairing challenge."""

    status: str
    message: str
    challenge_id: str = ""
    #: Plaintext code, only ever set on a successful ``issue()``. It is printed
    #: by the local CLI and never written to disk or to a log.
    code: str = ""
    attempts_remaining: int = -1
    identity: Optional[PairedIdentity] = None

    @property
    def paired(self) -> bool:
        return self.status == PAIRING_PAIRED


def default_pairing_path() -> Path:
    """Return the persisted pairing store for this installation."""
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "channels" / "pairing.json"


class PairingStore:
    """Issues, validates and revokes pairing challenges.

    The store persists *hashed* challenges and verified identities. It reloads
    from disk before every operation so a challenge issued by ``jarvis channel
    pair`` in one process is redeemable by an already-running server in another.
    """

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        issue_limit: int = DEFAULT_ISSUE_LIMIT,
        failure_limit: int = DEFAULT_FAILURE_LIMIT,
        rate_window_seconds: float = RATE_WINDOW_SECONDS,
        max_challenges: int = MAX_CHALLENGES,
        clock: Any = None,
        persist: bool = True,
    ) -> None:
        self._path = Path(path) if path is not None else default_pairing_path()
        self._ttl = max(1.0, float(ttl_seconds))
        self._max_attempts = max(1, int(max_attempts))
        self._issue_limit = max(1, int(issue_limit))
        self._failure_limit = max(1, int(failure_limit))
        self._rate_window = max(1.0, float(rate_window_seconds))
        self._max_challenges = max(1, int(max_challenges))
        self._clock = clock or time.time
        self._persist = bool(persist)
        self._lock = threading.Lock()
        self._challenges: "OrderedDict[str, PairingChallenge]" = OrderedDict()
        self._identities: Dict[Tuple[str, str], PairedIdentity] = {}
        self._issue_times: Dict[Tuple[str, str], List[float]] = {}
        self._failure_times: Dict[Tuple[str, str], List[float]] = {}
        self._loaded_mtime: int = -1
        self._load_locked()

    # -- public API --------------------------------------------------------

    def issue(
        self,
        *,
        channel_type: str,
        sender_id: str,
        conversation_id: str = "",
        label: str = "",
        ttl_seconds: Optional[float] = None,
    ) -> PairingResult:
        """Create a challenge and return its plaintext code exactly once."""
        channel_type = str(channel_type or "").strip()
        sender_id = str(sender_id or "").strip()
        if not channel_type or not sender_id:
            return PairingResult(
                status=PAIRING_INVALID,
                message="A channel type and sender id are required.",
            )

        identity_key = (channel_type, sender_id)
        now = float(self._clock())
        with self._lock:
            self._sync_locked()
            self._prune_locked(now)

            if len(self._recent_locked(self._issue_times, identity_key, now)) >= (
                self._issue_limit
            ):
                return PairingResult(
                    status=PAIRING_RATE_LIMITED,
                    message=(
                        "Too many pairing codes were issued for this sender. "
                        "Wait a few minutes and try again."
                    ),
                )
            if len(self._recent_locked(self._failure_times, identity_key, now)) >= (
                self._failure_limit
            ):
                return PairingResult(
                    status=PAIRING_RATE_LIMITED,
                    message=(
                        "Too many failed pairing attempts from this sender. "
                        "Wait a few minutes and try again."
                    ),
                )

            raw = _generate_code()
            salt = secrets.token_hex(16)
            ttl = self._ttl if ttl_seconds is None else max(1.0, float(ttl_seconds))
            challenge = PairingChallenge(
                challenge_id=f"pair_{secrets.token_hex(8)}",
                channel_type=channel_type,
                sender_id=sender_id,
                conversation_id=str(conversation_id or ""),
                label=str(label or "")[:80],
                salt=salt,
                code_hash=_hash_code(raw, salt),
                created_at=now,
                expires_at=now + ttl,
            )
            self._challenges[challenge.challenge_id] = challenge
            self._challenges.move_to_end(challenge.challenge_id)
            self._issue_times.setdefault(identity_key, []).append(now)
            self._prune_locked(now)
            self._save_locked()

        display = _format_code(raw)
        logger.info(
            "Issued pairing challenge %s for %s:%s (expires in %.0fs)",
            challenge.challenge_id,
            channel_type,
            sender_id,
            ttl,
        )
        return PairingResult(
            status=PAIRING_PENDING,
            message=(
                f"Pairing code {display} is valid for {int(ttl)}s. "
                f"Send `/pair {display}` from {channel_type}:{sender_id}."
            ),
            challenge_id=challenge.challenge_id,
            code=display,
        )

    def redeem(
        self,
        code: str,
        *,
        channel_type: str,
        sender_id: str,
        conversation_id: str = "",
    ) -> PairingResult:
        """Consume *code* for one identity, exactly once, before it expires."""
        channel_type = str(channel_type or "").strip()
        sender_id = str(sender_id or "").strip()
        conversation_id = str(conversation_id or "")
        normalized = normalize_code(code)
        if not normalized:
            return PairingResult(
                status=PAIRING_INVALID,
                message="Send the pairing code shown by `jarvis channel pair`.",
            )

        identity_key = (channel_type, sender_id)
        now = float(self._clock())
        with self._lock:
            self._sync_locked()
            self._prune_locked(now)

            if len(self._recent_locked(self._failure_times, identity_key, now)) >= (
                self._failure_limit
            ):
                return PairingResult(
                    status=PAIRING_RATE_LIMITED,
                    message=(
                        "Too many failed pairing attempts from this sender. "
                        "Wait a few minutes and try again."
                    ),
                )

            match: Optional[PairingChallenge] = None
            for challenge in self._challenges.values():
                if not challenge.code_hash or not challenge.salt:
                    continue
                candidate = _hash_code(normalized, challenge.salt)
                if hmac.compare_digest(candidate, challenge.code_hash):
                    match = challenge
                    break

            if match is None:
                remaining = self._record_failure_locked(identity_key, now)
                logger.warning(
                    "Rejected pairing code for %s:%s (invalid)",
                    channel_type,
                    sender_id,
                )
                return PairingResult(
                    status=PAIRING_INVALID,
                    message=(
                        "That pairing code is not valid. Check the code printed "
                        "by `jarvis channel pair` and try again."
                        + (
                            f" {remaining} attempt(s) left before this sender is "
                            "temporarily locked."
                            if remaining >= 0
                            else ""
                        )
                    ),
                    attempts_remaining=remaining,
                )

            # The code is bound to the identity the operator named. A correct
            # code from somebody else is still a failed attempt for *them*, and
            # it must not burn the legitimate user's challenge.
            if (
                match.channel_type != channel_type
                or match.sender_id != sender_id
                or (match.conversation_id and match.conversation_id != conversation_id)
            ):
                remaining = self._record_failure_locked(identity_key, now)
                logger.warning(
                    "Rejected pairing code for %s:%s (identity mismatch)",
                    channel_type,
                    sender_id,
                )
                return PairingResult(
                    status=PAIRING_INVALID,
                    message=(
                        "That pairing code is not valid for this conversation. "
                        "It can only be used by the sender it was issued to."
                    ),
                    attempts_remaining=remaining,
                )

            if match.status == PAIRING_USED:
                logger.warning(
                    "Rejected replayed pairing code for %s:%s", channel_type, sender_id
                )
                return PairingResult(
                    status=PAIRING_USED,
                    message=(
                        "That pairing code was already used. Ask the operator to "
                        "issue a new one."
                    ),
                    challenge_id=match.challenge_id,
                )
            if match.status == PAIRING_LOCKED:
                return PairingResult(
                    status=PAIRING_LOCKED,
                    message=(
                        "That pairing challenge was locked after too many failed "
                        "attempts. Ask the operator to issue a new code."
                    ),
                    challenge_id=match.challenge_id,
                )
            if match.status == PAIRING_EXPIRED:
                return PairingResult(
                    status=PAIRING_EXPIRED,
                    message=(
                        "That pairing code expired. Ask the operator to issue a "
                        "new one."
                    ),
                    challenge_id=match.challenge_id,
                )
            if now >= match.expires_at:
                expired = replace(match, status=PAIRING_EXPIRED, attempts=0)
                self._challenges[match.challenge_id] = expired
                self._save_locked()
                return PairingResult(
                    status=PAIRING_EXPIRED,
                    message=(
                        "That pairing code expired. Ask the operator to issue a "
                        "new one."
                    ),
                    challenge_id=match.challenge_id,
                )

            identity = PairedIdentity(
                channel_type=channel_type,
                sender_id=sender_id,
                conversation_id=conversation_id,
                label=match.label,
                paired_at=now,
                challenge_id=match.challenge_id,
            )
            self._identities[identity_key] = identity
            self._challenges[match.challenge_id] = replace(
                match,
                status=PAIRING_USED,
                attempts=self._max_attempts,
            )
            self._failure_times.pop(identity_key, None)
            self._save_locked()

        logger.info("Paired %s:%s", channel_type, sender_id)
        return PairingResult(
            status=PAIRING_PAIRED,
            message=(
                f"Paired. {channel_type}:{sender_id} can now approve operations "
                "from this conversation."
            ),
            challenge_id=identity.challenge_id,
            identity=identity,
        )

    def is_paired(self, channel_type: str, sender_id: str) -> bool:
        key = (str(channel_type or ""), str(sender_id or ""))
        with self._lock:
            self._sync_locked()
            return key in self._identities

    def get(self, channel_type: str, sender_id: str) -> Optional[PairedIdentity]:
        key = (str(channel_type or ""), str(sender_id or ""))
        with self._lock:
            self._sync_locked()
            return self._identities.get(key)

    def list_paired(self) -> List[Dict[str, Any]]:
        with self._lock:
            self._sync_locked()
            identities = sorted(
                self._identities.values(),
                key=lambda item: (item.channel_type, item.sender_id),
            )
            return [identity.to_public_dict() for identity in identities]

    def revoke(self, channel_type: str, sender_id: str) -> bool:
        key = (str(channel_type or ""), str(sender_id or ""))
        with self._lock:
            self._sync_locked()
            removed = self._identities.pop(key, None) is not None
            if removed:
                self._save_locked()
        if removed:
            logger.info("Revoked pairing for %s:%s", channel_type, sender_id)
        return removed

    def pending(self) -> List[Dict[str, Any]]:
        now = float(self._clock())
        with self._lock:
            self._sync_locked()
            self._prune_locked(now)
            return [
                challenge.to_public_dict()
                for challenge in self._challenges.values()
                if challenge.status == PAIRING_PENDING and challenge.expires_at > now
            ]

    def snapshot(self) -> Dict[str, Any]:
        """Diagnostics for ``jarvis channel status``; contains no secrets."""
        with self._lock:
            self._sync_locked()
            return {
                "path": str(self._path),
                "paired": len(self._identities),
                "pending": sum(
                    1
                    for challenge in self._challenges.values()
                    if challenge.status == PAIRING_PENDING
                ),
            }

    # -- persistence -------------------------------------------------------

    def _sync_locked(self) -> None:
        if not self._persist:
            return
        try:
            mtime = self._path.stat().st_mtime_ns
        except OSError:
            return
        if mtime == self._loaded_mtime:
            return
        self._load_locked()

    def _load_locked(self) -> None:
        self._challenges = OrderedDict()
        self._identities = {}
        self._loaded_mtime = -1
        if not self._persist:
            return
        try:
            stat = self._path.stat()
            raw = self._path.read_text(encoding="utf-8")
        except OSError:
            return
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            logger.warning(
                "Pairing store %s is not valid JSON; treating it as empty so "
                "unverified identities cannot be trusted",
                self._path,
            )
            self._loaded_mtime = stat.st_mtime_ns
            return

        challenges = data.get("challenges") if isinstance(data, dict) else None
        if isinstance(challenges, list):
            for item in challenges:
                if not isinstance(item, dict):
                    continue
                try:
                    challenge = PairingChallenge._from_storage(item)
                except (TypeError, ValueError):
                    continue
                if challenge.challenge_id:
                    self._challenges[challenge.challenge_id] = challenge
        identities = data.get("identities") if isinstance(data, dict) else None
        if isinstance(identities, list):
            for item in identities:
                if not isinstance(item, dict):
                    continue
                channel_type = str(item.get("channel_type", ""))
                sender_id = str(item.get("sender_id", ""))
                if not channel_type or not sender_id:
                    continue
                self._identities[(channel_type, sender_id)] = PairedIdentity(
                    channel_type=channel_type,
                    sender_id=sender_id,
                    conversation_id=str(item.get("conversation_id", "")),
                    label=str(item.get("label", "")),
                    paired_at=float(item.get("paired_at", 0.0) or 0.0),
                    challenge_id=str(item.get("challenge_id", "")),
                )
        self._loaded_mtime = stat.st_mtime_ns
        self._prune_locked(float(self._clock()), save=False)

    def _save_locked(self) -> None:
        if not self._persist:
            return
        payload = {
            "version": STORAGE_VERSION,
            "challenges": [
                challenge._to_storage() for challenge in self._challenges.values()
            ],
            "identities": [
                {
                    "channel_type": identity.channel_type,
                    "sender_id": identity.sender_id,
                    "conversation_id": identity.conversation_id,
                    "label": identity.label,
                    "paired_at": identity.paired_at,
                    "challenge_id": identity.challenge_id,
                }
                for identity in self._identities.values()
            ],
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(self._path.name + ".tmp")
            tmp.write_text(
                json.dumps(payload, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self._path)
            self._loaded_mtime = self._path.stat().st_mtime_ns
        except OSError:
            logger.exception("Could not persist the pairing store at %s", self._path)

    # -- internals ---------------------------------------------------------

    def _prune_locked(self, now: float, *, save: bool = False) -> None:
        changed = False
        for key, challenge in list(self._challenges.items()):
            if challenge.status == PAIRING_PENDING and now >= challenge.expires_at:
                self._challenges[key] = replace(challenge, status=PAIRING_EXPIRED)
                changed = True
        # Keep settled records only as long as they are useful for replay
        # detection, then trim from the oldest end.
        if len(self._challenges) > self._max_challenges:
            excess = len(self._challenges) - self._max_challenges
            for key in list(self._challenges):
                if excess <= 0:
                    break
                challenge = self._challenges[key]
                if challenge.status == PAIRING_PENDING and challenge.expires_at > now:
                    continue
                self._challenges.pop(key, None)
                excess -= 1
            while len(self._challenges) > self._max_challenges:
                self._challenges.popitem(last=False)
            changed = True
        if changed and save:
            self._save_locked()

    def _recent_locked(
        self,
        buckets: Dict[Tuple[str, str], List[float]],
        key: Tuple[str, str],
        now: float,
    ) -> List[float]:
        window = buckets.get(key, [])
        cutoff = now - self._rate_window
        recent = [stamp for stamp in window if stamp >= cutoff]
        if recent:
            buckets[key] = recent
        else:
            buckets.pop(key, None)
        return recent

    def _record_failure_locked(self, key: Tuple[str, str], now: float) -> int:
        window = self._recent_locked(self._failure_times, key, now)
        window.append(now)
        self._failure_times[key] = window
        return max(0, self._failure_limit - len(window))


__all__ = [
    "DEFAULT_TTL_SECONDS",
    "PAIRING_DISABLED",
    "PAIRING_EXPIRED",
    "PAIRING_INVALID",
    "PAIRING_LOCKED",
    "PAIRING_PAIRED",
    "PAIRING_PENDING",
    "PAIRING_RATE_LIMITED",
    "PAIRING_USED",
    "PairedIdentity",
    "PairingChallenge",
    "PairingResult",
    "PairingStore",
    "default_pairing_path",
    "normalize_code",
]
