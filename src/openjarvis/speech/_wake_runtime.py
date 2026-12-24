"""Cross-process status and control for a running wake-word session.

``jarvis wake assist`` runs in one terminal, but the user needs to see and
control it from another terminal (``jarvis wake status``, ``pause``, ``resume``,
``stop``).  A microphone is process-local, so the status is published as a
small JSON file under the OpenJarvis home and commands are written to a second
file that the running session polls.

What is deliberately **not** stored here
----------------------------------------
No audio, no transcript text, no session token and no credentials.  The state
file carries stage names, microphone ownership, device labels and the heartbeat
needed to tell a live session from a stale one.  Event messages that can
contain user speech (``heard``, ``reply``) are never copied into the file.

The runtime is import-safe: it imports no audio library and opens no device.
The heartbeat thread only rewrites the status file and forwards a control
request to an optional callback (used to stop TTS playback promptly).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from openjarvis.core.paths import get_config_dir

#: Files live under ``<openjarvis-home>/run/``.
STATE_FILENAME = "wake-session.json"
CONTROL_FILENAME = "wake-control.json"
LOCK_FILENAME = "wake-session.lock"

#: A session with no heartbeat for this long is treated as dead.  The runtime
#: refreshes its heartbeat every ``DEFAULT_HEARTBEAT_INTERVAL`` seconds, so this
#: tolerates a few missed writes without showing a dead process as live.
DEFAULT_STALE_AFTER_SECONDS = 6.0
DEFAULT_HEARTBEAT_INTERVAL = 1.0
DEFAULT_CONTROL_POLL_INTERVAL = 0.2

#: States that mean the process is no longer serving voice mode.
TERMINAL_STATES = frozenset({"stopped", "disarmed"})

#: Only these fields may ever be persisted.  This is a privacy boundary, not a
#: convenience: an event handler that accidentally passes ``transcript=...``
#: must not be able to write user speech to disk.
ALLOWED_FIELDS = frozenset(
    {
        "version",
        "session_id",
        "pid",
        "started_at",
        "updated_at",
        "ended_at",
        "state",
        "paused",
        "microphone",
        "microphone_owner",
        "last_event",
        "last_error",
        # True when the listener stopped because it could not listen (a busy,
        # missing or denied microphone, or a detector that would not load).
        # That is a limitation reported as DEGRADED, not an ERROR/FAILED turn.
        "degraded",
        "end_reason",
        "device",
        "model",
        "keep_awake",
        "keep_awake_note",
        "wakes",
        "turns_completed",
        "conversation_turns",
        "stop_commands",
        "exit_commands",
        "failures",
        "empty_captures",
        "empty_transcriptions",
        "input_gaps",
        # Always-ready lifecycle and measured startup/response durations.
        # All values are enumerated tokens, booleans or numbers -- still no
        # field that can carry speech, a transcript, a prompt or a reply.
        "runtime_state",
        "init_ms",
        "warmup_ms",
        "tts_init_ms",
        "stt_init_ms",
        "model_init_ms",
        "startup_ms",
        "greeting_spoken",
        "warmup_completed",
        "first_response_ms",
        "subsequent_response_ms",
        "response_count",
        "standby_reactivation_ms",
        # Mission 10: truthful split timing for the non-blocking fast startup.
        "wake_detector_ready_ms",
        "microphone_ready_ms",
        "listening_ready_ms",
        "model_ready_ms",
        "usable_wake_ms",
    }
)

CONTROL_COMMANDS = frozenset({"pause", "resume", "stop"})

#: Events that correspond one-to-one with a persisted live counter.  Applied in
#: :meth:`WakeSessionRuntime.apply_event`; the remaining counters are published
#: from ``LoopStats`` when the session ends.
_EVENT_COUNTERS = {
    "wake": "wakes",
    "stop": "stop_commands",
    "exit": "exit_commands",
}


def runtime_dir() -> Path:
    """Directory for per-user runtime state files."""
    return get_config_dir() / "run"


def state_path(directory: Optional[Path] = None) -> Path:
    base = Path(directory) if directory is not None else runtime_dir()
    return base / STATE_FILENAME


def control_path(directory: Optional[Path] = None) -> Path:
    base = Path(directory) if directory is not None else runtime_dir()
    return base / CONTROL_FILENAME


def lock_path(directory: Optional[Path] = None) -> Path:
    base = Path(directory) if directory is not None else runtime_dir()
    return base / LOCK_FILENAME


class WakeSessionExists(RuntimeError):
    """A live wake session (another process) already owns the runtime files."""

    def __init__(self, existing: Optional[dict[str, Any]] = None) -> None:
        self.existing = dict(existing or {})
        pid = self.existing.get("pid", "unknown")
        super().__init__(f"another wake session is already running (PID {pid})")


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)


def _read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        raw = path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError, PermissionError):
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def _pid_alive(pid: Any) -> bool:
    """Best-effort read-only liveness check that never signals the process."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.GetExitCodeProcess.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ulong),
            ]
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return int(code.value) == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 - an unavailable probe must not crash status
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def read_session_state(directory: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Return the last persisted session state, or ``None``."""
    return _read_json(state_path(directory))


def live_session_from_state(
    state: Optional[dict[str, Any]],
    *,
    now: Optional[float] = None,
    stale_after: float = DEFAULT_STALE_AFTER_SECONDS,
    pid_alive: Optional[Callable[[Any], bool]] = None,
) -> Optional[dict[str, Any]]:
    """Return *state* when it describes a currently running session."""
    if not isinstance(state, dict):
        return None
    if str(state.get("state") or "") in TERMINAL_STATES:
        return None
    try:
        updated_at = float(state.get("updated_at") or 0.0)
    except (TypeError, ValueError):
        return None
    current = time.time() if now is None else float(now)
    if updated_at <= 0.0 or current - updated_at > stale_after:
        return None
    check = _pid_alive if pid_alive is None else pid_alive
    if not check(state.get("pid")):
        return None
    return state


def get_live_session(directory: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """The live wake session, if any.  Reads one small file; opens no device."""
    return live_session_from_state(read_session_state(directory))


def write_control_request(
    command: str,
    *,
    session_id: str,
    pid: int,
    directory: Optional[Path] = None,
) -> Path:
    """Ask the identified live session to pause, resume or stop."""
    if command not in CONTROL_COMMANDS:
        raise ValueError(f"unknown wake control command: {command!r}")
    path = control_path(directory)
    payload = {
        "request_id": uuid.uuid4().hex,
        "command": command,
        "target_session": str(session_id),
        "target_pid": int(pid),
        "created_at": time.time(),
    }
    _atomic_write_json(path, payload)
    return path


def clear_control_request(directory: Optional[Path] = None) -> None:
    try:
        control_path(directory).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _status_reason(message: str) -> str:
    """Short reason for the persisted status file: never exception detail.

    Failure events carry a user-facing message that may embed exception text
    (file paths, decoder output, engine replies). The status file is read by
    another process and is telemetry, so keep only the leading reason token and
    drop anything after a colon. The live console still shows the full text.
    """
    text = "".join(ch for ch in str(message or "") if ch.isprintable())[:200]
    head = text.split(":", 1)[0].strip()
    return (head or text)[:120]


def runtime_state_for_event(kind: str, message: str) -> Optional[str]:
    """Map an event to the mission's truthful lifecycle state name.

    The legacy lowercase ``state`` field is kept for existing status readers;
    ``runtime_state`` is the explicit always-ready vocabulary. It is derived
    from facts, never from a timer or a decorative animation.
    """
    safe_message = "".join(
        ch for ch in str(message or "") if ch.isprintable()
    )[:200]
    if kind == "ready":
        return "STANDBY"
    if kind == "detector_ready":
        return "INITIALIZING"
    if kind == "listening_ready":
        return "LISTENING_READY"
    if kind == "listening":
        return "LISTENING" if "microphone open" in safe_message else "STANDBY"
    if kind in ("wake", "mic_closed", "conversation", "conversation_open"):
        return "LISTENING"
    if kind in ("audio", "speech", "stt"):
        return "TRANSCRIBING"
    if kind in ("heard", "llm"):
        return "THINKING"
    if kind in ("tts", "response", "reply", "playback", "greeting"):
        return "SPEAKING"
    if kind in ("standby", "exit", "paused", "resumed"):
        return "STANDBY"
    if kind == "stop":
        return (
            "STANDBY"
            if "returning to wake standby" in safe_message
            else "SHUTTING_DOWN"
        )
    if kind == "degraded":
        return "DEGRADED"
    if kind in ("failed", "disarmed"):
        return "ERROR"
    if kind == "stopped":
        return "SHUTTING_DOWN"
    return None


def _event_state_fields(kind: str, message: str) -> dict[str, Any]:
    """Map an AssistantLoop event to persisted status fields.

    The message is only used for a short, privacy-safe reason on failures and
    for distinguishing the two microphone-open ``listening`` events.  Transcript
    events are never mapped.
    """
    safe_message = "".join(
        ch for ch in str(message or "") if ch.isprintable()
    )[:200]
    if kind == "ready":
        # ``ready`` is emitted immediately before the wake listener opens its
        # stream, and the loop only ever leaves that state by closing the
        # stream (a wake, a failure, or a stop). Reporting the microphone as
        # open here is what lets a second terminal see that wake standby is
        # actually listening.
        return {
            "state": "listening",
            "degraded": False,
            "microphone": "open",
            "microphone_owner": "wake-listener",
            "last_event": "ready",
        }
    if kind == "detector_ready":
        return {
            "state": "starting",
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "detector_ready",
        }
    if kind == "listening_ready":
        return {
            "state": "listening",
            "degraded": False,
            "microphone": "open",
            "microphone_owner": "wake-listener",
            "last_event": "listening_ready",
        }
    if kind == "listening":
        if "microphone open" in safe_message:
            return {
                "state": "conversation",
                "microphone": "open",
                "microphone_owner": "wake-command",
                "last_event": "listening",
            }
        return {
            "state": "listening",
            "microphone": "open",
            "microphone_owner": "wake-listener",
            "last_event": "listening",
        }
    if kind == "wake":
        return {
            "state": "processing",
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "wake",
        }
    if kind == "mic_closed":
        return {
            "state": "processing",
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "mic_closed",
        }
    if kind in ("conversation", "conversation_open"):
        return {"state": "conversation", "last_event": "conversation"}
    if kind == "paused":
        return {
            "state": "paused",
            "paused": True,
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "paused",
        }
    if kind == "resumed":
        return {
            "state": "listening",
            "paused": False,
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "resumed",
        }
    if kind in ("tts", "playback", "response", "reply", "llm"):
        return {"state": "speaking", "last_event": kind}
    if kind in ("audio", "speech", "stt", "heard"):
        # The capture has finished by the time these events arrive, so the
        # command microphone is no longer held even if the status file still
        # said "open" from the listening cue that preceded the capture.
        return {
            "state": "processing",
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": kind,
        }
    if kind == "standby":
        return {
            "state": "listening",
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "standby",
        }
    if kind == "stop":
        return {"state": "stopping", "last_event": "stop"}
    if kind == "exit":
        return {"state": "conversation", "last_event": "exit"}
    if kind == "degraded":
        # The listener is alive but cannot use its input. A busy/held/missing
        # microphone is a limitation to report honestly as DEGRADED, not a
        # crash: the persisted flag lets status probes tell the two apart even
        # after the session closes (``stopped`` keeps the flag).
        return {
            "state": "degraded",
            "degraded": True,
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "degraded",
            "last_error": _status_reason(message),
        }
    if kind == "disarmed":
        return {
            "state": "disarmed",
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "disarmed",
            "last_error": _status_reason(message),
        }
    if kind == "failed":
        return {
            "state": "error",
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "failed",
            "last_error": _status_reason(message),
        }
    if kind == "stopped":
        return {
            "state": "stopped",
            "paused": False,
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "stopped",
        }
    return {"last_event": kind[:40] if kind else ""}


class WakeSessionRuntime:
    """Publishes one session's status and consumes pause/resume/stop requests.

    The heartbeat thread is daemonised and is always joined by :meth:`finish`;
    it only writes the status file and invokes the optional control callback.
    """

    def __init__(
        self,
        *,
        session_id: Optional[str] = None,
        pid: Optional[int] = None,
        directory: Optional[Path] = None,
        clock: Callable[[], float] = time.time,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
        control_poll_interval: float = DEFAULT_CONTROL_POLL_INTERVAL,
        start_heartbeat: bool = True,
    ) -> None:
        self.session_id = session_id or uuid.uuid4().hex
        self.pid = os.getpid() if pid is None else int(pid)
        self.directory = Path(directory) if directory is not None else runtime_dir()
        self._clock = clock
        self._heartbeat_interval = max(0.05, float(heartbeat_interval))
        self._control_poll_interval = max(0.02, float(control_poll_interval))
        self._start_heartbeat = bool(start_heartbeat)
        self._lock = threading.RLock()
        self._paused = False
        self._stop = False
        self._last_request_id = ""
        self._last_control_poll = 0.0
        self._last_heartbeat_write = 0.0
        self._control_callback: Optional[Callable[[str], None]] = None
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._heartbeat_stop = threading.Event()
        self._started = False
        self._finished = False
        self.last_persist_error = ""
        now = self._clock()
        self._state: dict[str, Any] = {
            "version": 1,
            "session_id": self.session_id,
            "pid": self.pid,
            "started_at": now,
            "updated_at": now,
            "state": "starting",
            "runtime_state": "INITIALIZING",
            "paused": False,
            "microphone": "closed",
            "microphone_owner": "",
            "last_event": "",
            "last_error": "",
            "degraded": False,
            "end_reason": "",
            "device": "",
            "model": "",
            "keep_awake": False,
            "keep_awake_note": "",
            "wakes": 0,
            "turns_completed": 0,
            "conversation_turns": 0,
            "stop_commands": 0,
            "exit_commands": 0,
            "failures": 0,
            "empty_captures": 0,
            "empty_transcriptions": 0,
            "input_gaps": 0,
            "init_ms": None,
            "warmup_ms": None,
            "tts_init_ms": None,
            "stt_init_ms": None,
            "model_init_ms": None,
            "startup_ms": None,
            "greeting_spoken": None,
            "warmup_completed": None,
            "first_response_ms": None,
            "subsequent_response_ms": None,
            "response_count": 0,
            "standby_reactivation_ms": None,
            "wake_detector_ready_ms": None,
            "microphone_ready_ms": None,
            "listening_ready_ms": None,
            "model_ready_ms": None,
            "usable_wake_ms": None,
        }

    # -- lifecycle ---------------------------------------------------------

    def _acquire_lock_locked(self) -> None:
        """Take exclusive ownership for this live session.

        Two ``jarvis wake assist`` processes used to run at once on the same
        machine, share one microphone and overwrite each other's status file.
        The lock file makes the second start fail cleanly instead; a lock left
        by a dead process is reclaimed.
        """
        path = lock_path(self.directory)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "session_id": self.session_id,
            "pid": self.pid,
            "started_at": self._clock(),
        }
        for _attempt in range(3):
            try:
                fd = os.open(
                    str(path),
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o600,
                )
            except FileExistsError:
                existing = _read_json(path)
                existing_pid = existing.get("pid") if isinstance(existing, dict) else None
                # Same process (a previous runtime object in tests or a
                # restarted helper) may take over; a different live process
                # may not.
                if existing_pid == self.pid or not _pid_alive(existing_pid):
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    continue
                raise WakeSessionExists(existing if isinstance(existing, dict) else {})
            except OSError as exc:
                raise RuntimeError(f"could not create wake session lock: {exc}") from exc
            try:
                os.write(
                    fd,
                    json.dumps(payload, sort_keys=True).encode("utf-8"),
                )
            finally:
                os.close(fd)
            return
        existing = _read_json(path)
        raise WakeSessionExists(existing if isinstance(existing, dict) else {})

    def _release_lock(self) -> None:
        path = lock_path(self.directory)
        existing = _read_json(path)
        if not isinstance(existing, dict):
            return
        # Only the owning session may remove the lock: a replaced stale
        # session finishing late must not release the new owner's lock.
        if str(existing.get("session_id") or "") != self.session_id:
            return
        try:
            path.unlink()
        except OSError:
            pass

    def _other_live_owner_locked(self) -> Optional[dict[str, Any]]:
        existing = _read_json(state_path(self.directory))
        if not isinstance(existing, dict):
            return None
        if str(existing.get("session_id") or "") == self.session_id:
            return None
        if existing.get("pid") == self.pid:
            # Same process: a new session object legitimately replaces the
            # previous one (sequential tests and in-process restarts).
            return None
        if str(existing.get("state") or "") in TERMINAL_STATES:
            return None
        if not _pid_alive(existing.get("pid")):
            return None
        return existing

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._acquire_lock_locked()
            self._started = True
            # A request left over from a previous session must never be applied
            # to this new one.
            clear_control_request(self.directory)
            self._state["updated_at"] = self._clock()
            self._write_state_locked()
        if self._start_heartbeat:
            thread = threading.Thread(
                target=self._heartbeat_loop,
                name=f"wake-status-{self.pid}",
                daemon=True,
            )
            self._heartbeat_thread = thread
            thread.start()

    def finish(self, *, reason: str = "") -> None:
        self._heartbeat_stop.set()
        thread = self._heartbeat_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(1.0, self._control_poll_interval * 5))
        with self._lock:
            if self._finished:
                return
            self._finished = True
            now = self._clock()
            self._state.update(
                {
                    "updated_at": now,
                    "ended_at": now,
                    "state": "stopped",
                    "runtime_state": "SHUTTING_DOWN",
                    "paused": False,
                    "microphone": "closed",
                    "microphone_owner": "",
                    "end_reason": str(reason or "")[:120],
                }
            )
            self._write_state_locked()
            self._release_lock()

    def _write_state_locked(self) -> None:
        # Never clobber another live process's status file: a second/stale
        # runtime that was refused the lock must stay invisible.
        if self._other_live_owner_locked() is not None:
            self.last_persist_error = "another wake session owns the status file"
            return
        filtered = {
            key: value for key, value in self._state.items() if key in ALLOWED_FIELDS
        }
        try:
            _atomic_write_json(state_path(self.directory), filtered)
            self.last_persist_error = ""
        except OSError as exc:
            # Status persistence must never break voice mode.
            self.last_persist_error = f"{type(exc).__name__}: {exc}"

    def _heartbeat_loop(self) -> None:
        while not self._heartbeat_stop.wait(self._control_poll_interval):
            try:
                self.poll_control()
            except Exception:  # noqa: BLE001 - status/control must never crash
                pass
            try:
                self.heartbeat_if_due()
            except Exception:  # noqa: BLE001
                pass

    def heartbeat_if_due(self) -> None:
        with self._lock:
            if self._finished:
                return
            now = self._clock()
            if now - self._last_heartbeat_write < self._heartbeat_interval:
                return
            self._last_heartbeat_write = now
            self._state["updated_at"] = now
            self._write_state_locked()

    # -- state -------------------------------------------------------------

    def update(self, **fields: Any) -> None:
        with self._lock:
            if self._finished:
                return
            for key, value in fields.items():
                if key in ALLOWED_FIELDS:
                    self._state[key] = value
            self._state["updated_at"] = self._clock()
            self._write_state_locked()

    def apply_event(self, kind: str, message: str) -> None:
        fields = _event_state_fields(kind, message)
        runtime_state = runtime_state_for_event(kind, message)
        if runtime_state is not None:
            fields["runtime_state"] = runtime_state
        self.update(**fields)
        # Keep the live counters visible while the session is still running;
        # the final summary is republished from LoopStats on exit.
        counter = _EVENT_COUNTERS.get(kind)
        if counter:
            self.increment(counter)

    def increment(self, field: str, amount: int = 1) -> None:
        """Bump a persisted counter, e.g. ``wakes`` on a wake event."""
        if field not in ALLOWED_FIELDS:
            return
        with self._lock:
            if self._finished:
                return
            try:
                current = int(self._state.get(field, 0) or 0)
            except (TypeError, ValueError):
                current = 0
            self._state[field] = current + int(amount)
            self._state["updated_at"] = self._clock()
            self._write_state_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {k: v for k, v in self._state.items() if k in ALLOWED_FIELDS}

    # -- control -----------------------------------------------------------

    def set_control_callback(self, callback: Optional[Callable[[str], None]]) -> None:
        """Called when pause/stop arrives, so playback can be interrupted."""
        with self._lock:
            self._control_callback = callback

    def poll_control(self) -> Optional[str]:
        """Read a pending command for this session once.  Returns the command."""
        with self._lock:
            if self._finished:
                return None
            now = self._clock()
            # Main-thread callbacks run every audio frame; the heartbeat thread
            # polls on its own interval.  Throttle file reads to avoid turning
            # 80 ms detector frames into JSON reads.
            if now - self._last_control_poll < min(0.05, self._control_poll_interval):
                return None
            self._last_control_poll = now
            request = _read_json(control_path(self.directory))
            if not request:
                return None
            request_id = str(request.get("request_id") or "")
            if not request_id or request_id == self._last_request_id:
                return None
            target_session = str(request.get("target_session") or "")
            target_pid = request.get("target_pid")
            if target_session != self.session_id and target_pid != self.pid:
                return None
            command = str(request.get("command") or "")
            if command not in CONTROL_COMMANDS:
                return None
            self._last_request_id = request_id
            if command == "pause":
                self._paused = True
            elif command == "resume":
                self._paused = False
            elif command == "stop":
                self._stop = True
            callback = self._control_callback
            self._state["updated_at"] = self._clock()
            self._write_state_locked()
        if callback is not None:
            try:
                callback(command)
            except Exception:  # noqa: BLE001 - a broken callback cannot block control
                pass
        return command

    @property
    def pause_is_requested(self) -> bool:
        with self._lock:
            return self._paused

    @property
    def stop_is_requested(self) -> bool:
        with self._lock:
            return self._stop

    def stop_requested(self) -> bool:
        self.poll_control()
        return self.stop_is_requested

    def pause_requested(self) -> bool:
        self.poll_control()
        return self.pause_is_requested


__all__ = [
    "ALLOWED_FIELDS",
    "CONTROL_COMMANDS",
    "CONTROL_FILENAME",
    "DEFAULT_CONTROL_POLL_INTERVAL",
    "DEFAULT_HEARTBEAT_INTERVAL",
    "DEFAULT_STALE_AFTER_SECONDS",
    "LOCK_FILENAME",
    "STATE_FILENAME",
    "TERMINAL_STATES",
    "WakeSessionExists",
    "WakeSessionRuntime",
    "clear_control_request",
    "control_path",
    "get_live_session",
    "live_session_from_state",
    "lock_path",
    "read_session_state",
    "runtime_dir",
    "runtime_state_for_event",
    "state_path",
    "write_control_request",
]
