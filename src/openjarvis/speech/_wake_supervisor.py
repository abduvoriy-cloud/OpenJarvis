"""Bounded supervision for an armed wake-word listener.

The supervisor sits above :class:`VoiceSessionManager` and decides what to do
when a stage fails. Its contract is intentionally narrow:

* **No automatic re-arming.** A failure moves the session to ``ERROR`` and the
  supervisor stops. Only an explicit user arm restarts anything.
* **No mic reactivation on its own.** The supervisor never calls ``arm()``.
* **Bounded retry** for *transient* failures inside a single turn, with
  exponential backoff and a hard cap; then it disarms and reports why.
* **No infinite loops.** Every loop is bounded by a configured attempt count.

This is a policy object, not a thread. It runs on the caller's thread so the
whole system stays deterministic and a crashed listener cannot silently revive
itself in a daemon thread.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

from openjarvis.speech._audio_device import is_transient_audio_open_error
from openjarvis.speech._voice_session import (
    SessionError,
    VoiceSessionManager,
    WakeState,
)

#: Failure categories the supervisor distinguishes.
TRANSIENT = "transient"  # worth one bounded retry (e.g. device hiccup)
PERMANENT = "permanent"  # do not retry (detector unavailable, bad config)


class RecoveryOutcome(str, Enum):
    """Result of one supervised turn."""

    COMPLETED = "completed"
    RETRIED_OK = "retried_ok"
    DISARMED = "disarmed"
    REJECTED = "rejected"


@dataclass
class SupervisorConfig:
    """Bounded-recovery policy. Defaults are deliberately small."""

    max_attempts_per_turn: int = 2
    base_backoff_seconds: float = 0.25
    max_backoff_seconds: float = 2.0
    #: Consecutive failed turns before the supervisor gives up and disarms.
    max_consecutive_failures: int = 3


@dataclass
class SupervisorStatus:
    """Snapshot for ``jarvis wake status``. Read-only, never touches audio."""

    state: str
    token: Optional[str]
    detector_available: bool
    detector_reason: str
    microphone_owned: bool
    microphone_owner: Optional[str]
    tts_active: bool
    last_error: str
    last_error_category: str
    consecutive_failures: int
    completed_turns: int
    armed: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "armed": self.armed,
            "token": self.token,
            "detector_available": self.detector_available,
            "detector_reason": self.detector_reason,
            "microphone_owned": self.microphone_owned,
            "microphone_owner": self.microphone_owner,
            "tts_active": self.tts_active,
            "last_error": self.last_error,
            "last_error_category": self.last_error_category,
            "consecutive_failures": self.consecutive_failures,
            "completed_turns": self.completed_turns,
        }


class WakeSupervisor:
    """Runs turns with bounded retry; never re-arms by itself.

    Parameters
    ----------
    manager:
        The armed session manager.
    config:
        Retry policy.
    guard:
        Device guard, used **only** to report ownership in status. The
        supervisor never acquires or releases the device directly -- capture
        owns that lifecycle.
    half_duplex:
        Used only to report whether TTS is active.
    detector_available / detector_reason:
        Reported by the Phase 3 probe. When unavailable, the supervisor refuses
        to run turns and says why, instead of capturing audio for a detector
        that cannot fire.
    sleeper:
        Injected so backoff is testable without real delays.
    cancel_requested:
        Optional predicate reporting a user pause/stop request. A
        ``CaptureCancelled`` while it is true is a deliberate hold, not a
        failure: the session is restored quietly with the same token and no
        strike is recorded.
    """

    def __init__(
        self,
        *,
        manager: VoiceSessionManager,
        config: Optional[SupervisorConfig] = None,
        guard: object = None,
        half_duplex: object = None,
        detector_available: bool = True,
        detector_reason: str = "",
        sleeper: Callable[[float], None] = time.sleep,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._manager = manager
        self._config = config or SupervisorConfig()
        self._guard = guard
        self._half_duplex = half_duplex
        self._detector_available = detector_available
        self._detector_reason = detector_reason
        self._sleep = sleeper
        self._cancel_requested = cancel_requested
        self._consecutive_failures = 0
        self._last_outcome: Optional[RecoveryOutcome] = None

    # -- reporting ---------------------------------------------------------

    def status(self) -> SupervisorStatus:
        snapshot = self._manager.snapshot()
        owner = None
        if self._guard is not None:
            owner = getattr(self._guard, "owner", None)
        return SupervisorStatus(
            state=snapshot.state.value,
            token=snapshot.token,
            detector_available=self._detector_available,
            detector_reason=self._detector_reason,
            microphone_owned=owner is not None,
            microphone_owner=owner,
            tts_active=bool(
                self._half_duplex is not None
                and getattr(self._half_duplex, "is_speaking", False)
            ),
            last_error=snapshot.last_error,
            last_error_category=snapshot.last_error_category,
            consecutive_failures=self._consecutive_failures,
            completed_turns=snapshot.completed_count,
            armed=snapshot.is_armed,
        )

    # -- supervised turn ---------------------------------------------------

    def run_turn(self, *, token: object) -> tuple[RecoveryOutcome, str]:
        """Run one turn, retrying only transient failures.

        Returns ``(outcome, text)``. Never re-arms, never restarts the mic.
        """
        if not self._detector_available:
            # Nothing to listen for; fail closed without opening the device.
            self._manager.disarm(reason="error")
            return RecoveryOutcome.DISARMED, self._detector_reason

        last_error: Optional[BaseException] = None

        for attempt in range(1, self._config.max_attempts_per_turn + 1):
            try:
                text = self._manager.run_turn(token=token)
            except SessionError:
                # Stale token / not armed: retrying cannot help.
                self._consecutive_failures += 1
                # A stale token means the user disarmed: leave it alone. But a
                # session sitting in ``ERROR`` is a failure this policy owns, so
                # the three-strike threshold must still be applied -- otherwise
                # the loop would keep listening and rejecting forever.
                if (
                    self._manager.state is WakeState.ERROR
                    and self._consecutive_failures
                    >= self._config.max_consecutive_failures
                ):
                    self._manager.disarm(reason="error")
                    self._last_outcome = RecoveryOutcome.DISARMED
                    return RecoveryOutcome.DISARMED, self._manager.snapshot().last_error
                self._last_outcome = RecoveryOutcome.REJECTED
                return RecoveryOutcome.REJECTED, ""
            except Exception as exc:  # noqa: BLE001 - classified below
                last_error = exc
                # A pause/stop cancels capture deliberately. Restore the same
                # session without counting a strike or retrying; the loop parks
                # or exits based on the same request.
                if type(exc).__name__ == "CaptureCancelled" and self._user_cancelled():
                    self._manager.recover_after_transient()
                    self._last_outcome = RecoveryOutcome.COMPLETED
                    return RecoveryOutcome.COMPLETED, ""
                category = _classify(exc)
                if (
                    category == PERMANENT
                    or attempt >= self._config.max_attempts_per_turn
                    or not self._may_retry_whole_turn()
                ):
                    break
                # The manager moved to ERROR on the failure. Restore the SAME
                # session so the retry is meaningful; if that is impossible the
                # session is already gone and retrying would be a lie.
                if not self._manager.recover_after_transient():
                    break
                self._sleep(self._backoff(attempt))
                continue
            else:
                self._consecutive_failures = 0
                self._last_outcome = (
                    RecoveryOutcome.COMPLETED
                    if attempt == 1
                    else RecoveryOutcome.RETRIED_OK
                )
                return self._last_outcome, text

        # Exhausted attempts (or permanent failure).
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._config.max_consecutive_failures:
            # Bounded give-up: disarm and stop. No automatic re-arm.
            self._manager.disarm(reason="error")
            self._last_outcome = RecoveryOutcome.DISARMED
            return RecoveryOutcome.DISARMED, str(last_error or "")

        # Still under the threshold: put the *same* session back into a
        # listenable state. The failure left it in ``ERROR``, which no work path
        # accepts, so without this the user would have to re-arm by hand after
        # every hiccup -- and the documented three-strike policy would never be
        # reached, because the loop could not listen for strike two.
        #
        # This is not "self-healing": the token is unchanged, no new session is
        # created, and a session the user disarmed cannot be recovered.
        if not self._manager.recover_after_transient():
            self._manager.disarm(reason="error")
            self._last_outcome = RecoveryOutcome.DISARMED
            return RecoveryOutcome.DISARMED, str(last_error or "")

        self._last_outcome = RecoveryOutcome.REJECTED
        return RecoveryOutcome.REJECTED, str(last_error or "")

    def _user_cancelled(self) -> bool:
        if self._cancel_requested is None:
            return False
        try:
            return bool(self._cancel_requested())
        except Exception:  # noqa: BLE001 - a broken predicate is not a cancel
            return False

    def _may_retry_whole_turn(self) -> bool:
        """Whether a transient failure happened before audio was consumed.

        A supervised retry re-runs the whole turn, which re-opens the
        microphone and records a fresh utterance. That is right when opening
        capture failed (device hiccup, half-duplex tail, another owner) -- the
        user has not been heard yet. Once capture succeeded, the audio (and
        later the model's reply) has been consumed: retrying would silently
        wait for a second recording of the same question, ask the engine twice,
        or replay a partially spoken answer. Those failures still recover at
        the session level (same token, back to ARMED, bounded strikes); they
        just do not repeat the whole turn.
        """
        timing = getattr(self._manager, "last_turn_timing", None)
        stage = str(getattr(timing, "error_stage", "") or "")
        return stage in ("", "audio")

    def _backoff(self, attempt: int) -> float:
        delay = self._config.base_backoff_seconds * (2 ** (attempt - 1))
        return min(delay, self._config.max_backoff_seconds)

    @property
    def is_given_up(self) -> bool:
        """True when the session is in the non-recoverable report state.

        A deliberate disarm (the documented give-up) leaves the session in
        ``DISARMED`` -- that is a clean stop, not a given-up error, and callers
        rely on the difference. ``ERROR`` means the last attempt failed.
        """
        return self._manager.state is WakeState.ERROR

    @property
    def last_outcome(self) -> Optional[RecoveryOutcome]:
        return self._last_outcome


def _classify(exc: BaseException) -> str:
    """Transient vs permanent. Conservative: unknown errors are permanent."""
    name = type(exc).__name__
    if name in {"AudioDeviceUnavailable", "PlaybackInProgress"}:
        # Another owner or playback: retrying after backoff can succeed.
        return TRANSIENT
    if name in {"CaptureCancelled"}:
        return PERMANENT  # the session is gone; retrying would resurrect it
    if isinstance(exc, (OSError, TimeoutError)):
        return TRANSIENT
    # PortAudio reports a microphone held by another application as a
    # ``PortAudioError`` (not an OSError). Treat busy/unavailable opens as
    # transient so the bounded supervisor retry can recover; bad device
    # indices/formats remain permanent.
    if is_transient_audio_open_error(exc):
        return TRANSIENT
    return PERMANENT


__all__ = [
    "PERMANENT",
    "TRANSIENT",
    "RecoveryOutcome",
    "SupervisorConfig",
    "SupervisorStatus",
    "WakeSupervisor",
]
