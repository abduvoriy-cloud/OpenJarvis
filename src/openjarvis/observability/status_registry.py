"""Runtime component status registry for honest readiness reporting.

Why this exists
---------------
``jarvis doctor`` could only say "UNKNOWN" for runtime components because no
process published what it actually observed. This module is the single place
where component state is written and read:

* :data:`READY` - the component is operational and was observed just now.
* :data:`STANDBY` - intentionally not running / optional feature not active.
* :data:`DEGRADED` - running with a limitation (e.g. optional dependency missing).
* :data:`FAILED` - required capability was probed and is broken/unreachable.
* :data:`UNKNOWN` - no fresh evidence (never published, invalid, or stale).

Honesty rules
-------------
* A status is valid only for its ``ttl``. Once expired, reading it returns
  ``UNKNOWN`` with a stale reason - a dead publisher can never look green.
* Missing, unreadable, malformed or oversized records fail closed as
  ``UNKNOWN``; they never raise to the caller.
* No component is auto-marked ``READY`` from configuration alone. Probes
  measure real state and a failed probe is isolated from other components.
* Reasons and detail values are credential-redacted and bounded. No paths,
  user data or secrets are stored.
* The whole publisher is disabled with ``OPENJARVIS_STATUS_PUBLISHER=0`` so
  doctor/API fall back to the previous behaviour without code changes.

Scope boundary
--------------
This is deliberately separate from :mod:`openjarvis.observability.runtime_status`
(Mission 7H, the strict read-only ``runtime_status/v1`` transport for
``supervisor`` / ``recovery`` / ``model_runtime``) and from
:mod:`openjarvis.observability.snapshot` (the read-only health snapshot). Those
surfaces are not modified or imported here. This registry writes its own
per-component files under ``<OPENJARVIS_HOME>/status/registry/<name>.json`` so
existing ``status/browser_automation.json`` and
``status/computer_intelligence.json`` files are never touched.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from openjarvis.observability.redaction import redact_text

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
REGISTRY_DIR_PARTS = ("status", "registry")

READY = "READY"
STANDBY = "STANDBY"
DEGRADED = "DEGRADED"
FAILED = "FAILED"
UNKNOWN = "UNKNOWN"
STATES = frozenset({READY, STANDBY, DEGRADED, FAILED, UNKNOWN})
STATE_ORDER = (READY, STANDBY, DEGRADED, FAILED, UNKNOWN)

#: Canonical components exposed by the API/GUI and checked by doctor.
COMPONENTS: tuple[str, ...] = (
    "api",
    "ollama",
    "gui",
    "wake",
    "memory",
    "browser",
    "vision",
)

DEFAULT_TTL = 120.0
HEARTBEAT_TTL = 30.0
MAX_TTL = 86_400.0
MAX_FILE_BYTES = 32_768
MAX_REASON = 240
MAX_DETAIL_VALUE = 120
MAX_DETAIL_ITEMS = 8
FUTURE_SKEW_SECONDS = 5.0
REFRESH_MIN_INTERVAL = 5.0
_VISION_CACHE_SECONDS = 300.0
#: Failures are transient (cold PowerShell/WinRT under load), so only a
#: short reuse window prevents repeated slow probes in one doctor run.
_VISION_NEGATIVE_CACHE_SECONDS = 15.0
#: Match openjarvis.vision.ocr.ocr_languages' 15 s cold-start budget.
_VISION_TIMEOUT = 15.0
_OLLAMA_TIMEOUT = 0.8
_WAKE_STATE_TTL = 300.0

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_DETAIL_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
_INSECURE_DETAIL_MARKERS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "cookie",
)
_DISABLE_VALUES = frozenset({"0", "false", "off", "no", "disabled", "none"})

_refresh_lock = threading.Lock()
_last_refresh: Optional[float] = None
_vision_lock = threading.Lock()
_vision_cache: Optional[tuple[float, tuple[str, str, dict[str, Any]]]] = None


@dataclass(frozen=True)
class ComponentStatus:
    """One component's status record as exposed to API, doctor and GUI."""

    name: str
    state: str
    reason: str
    updated_at: Optional[float]
    ttl: float
    details: tuple[tuple[str, str], ...] = ()
    stale: bool = False

    def age_seconds(self, now: Optional[float] = None) -> Optional[float]:
        if self.updated_at is None or not math.isfinite(self.updated_at):
            return None
        return max(0.0, (time.time() if now is None else float(now)) - self.updated_at)

    def to_dict(self, now: Optional[float] = None) -> dict[str, Any]:
        age = self.age_seconds(now)
        return {
            "name": self.name,
            "state": self.state,
            "reason": self.reason,
            "updated_at": self.updated_at,
            "ttl": self.ttl,
            "age_seconds": None if age is None else round(age, 1),
            "stale": self.stale,
            "details": {key: value for key, value in self.details},
        }


# -- Environment / storage ----------------------------------------------------


def publisher_enabled() -> bool:
    """Feature flag: set ``OPENJARVIS_STATUS_PUBLISHER=0`` to disable writes."""
    raw = os.environ.get("OPENJARVIS_STATUS_PUBLISHER", "").strip().lower()
    return raw not in _DISABLE_VALUES


def registry_dir() -> Path:
    """Return the registry directory path without creating it.

    Imported lazily because ``OPENJARVIS_HOME`` can change between tests and
    ``core.paths`` must be asked at call time, not bound at import time.
    """
    from openjarvis.core.paths import get_config_dir

    return get_config_dir().joinpath(*REGISTRY_DIR_PARTS)


def _validate_name(name: Any) -> str:
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise ValueError(f"invalid component name: {name!r}")
    return name


def _validate_state(state: Any) -> str:
    if not isinstance(state, str):
        raise ValueError("status state must be a string")
    normalized = state.strip().upper()
    if normalized not in STATES:
        raise ValueError(f"invalid status state: {state!r}")
    return normalized


def _validate_ttl(ttl: Any) -> float:
    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)):
        raise ValueError("status ttl must be a number")
    value = float(ttl)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("status ttl must be a positive finite number")
    return min(value, MAX_TTL)


def _sanitize_reason(reason: Any) -> str:
    return redact_text(reason if reason is not None else "", max_length=MAX_REASON)


def _sanitize_details(details: Any) -> tuple[tuple[str, str], ...]:
    if not isinstance(details, Mapping):
        return ()
    cleaned: dict[str, str] = {}
    for key, value in details.items():
        if len(cleaned) >= MAX_DETAIL_ITEMS:
            break
        if not isinstance(key, str) or not _DETAIL_KEY_RE.match(key):
            continue
        if any(marker in key for marker in _INSECURE_DETAIL_MARKERS):
            continue
        if isinstance(value, bool):
            cleaned[key] = "true" if value else "false"
        elif isinstance(value, int) and not isinstance(value, bool):
            cleaned[key] = str(value)
        elif isinstance(value, float):
            cleaned[key] = str(round(value, 2)) if math.isfinite(value) else "0"
        elif isinstance(value, str):
            cleaned[key] = redact_text(value, max_length=MAX_DETAIL_VALUE)
        else:
            continue
    return tuple(sorted(cleaned.items()))


def _record_path(name: str, directory: Optional[Path] = None) -> Path:
    base = Path(directory) if directory is not None else registry_dir()
    return base / f"{name}.json"


# -- Publishing ---------------------------------------------------------------


def publish_component(
    name: str,
    state: str,
    reason: str = "",
    *,
    ttl: float = DEFAULT_TTL,
    details: Optional[Mapping[str, Any]] = None,
    now: Optional[float] = None,
) -> Optional[ComponentStatus]:
    """Publish one component status atomically. Never raises on I/O failure.

    Invalid programmer input (bad name/state/ttl) raises ``ValueError``. Write
    failures are logged at debug level and return ``None`` so a probe/publisher
    can never fail the request or CLI that triggered it.
    """
    safe_name = _validate_name(name)
    safe_state = _validate_state(state)
    safe_ttl = _validate_ttl(ttl)
    if not publisher_enabled():
        return None
    timestamp = float(time.time() if now is None else now)
    status = ComponentStatus(
        name=safe_name,
        state=safe_state,
        reason=_sanitize_reason(reason),
        updated_at=timestamp,
        ttl=safe_ttl,
        details=_sanitize_details(details),
    )
    payload = {
        "schema_version": SCHEMA_VERSION,
        "name": safe_name,
        "state": safe_state,
        "reason": status.reason,
        "updated_at": timestamp,
        "ttl": safe_ttl,
        "details": {key: value for key, value in status.details},
    }
    directory = registry_dir()
    target = _record_path(safe_name, directory)
    temporary = directory / f".{safe_name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=True, sort_keys=True)
        os.replace(temporary, target)
    except Exception:  # noqa: BLE001 - status must never break the caller
        logger.debug("Could not publish status for %s", safe_name, exc_info=True)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return None
    return status


def clear_component(name: str) -> bool:
    """Remove one component record. Best effort; returns whether it is gone."""
    safe_name = _validate_name(name)
    try:
        _record_path(safe_name).unlink(missing_ok=True)
        return True
    except Exception:  # noqa: BLE001
        logger.debug("Could not clear status for %s", safe_name, exc_info=True)
        return False


# -- Reading ------------------------------------------------------------------


def _invalid(name: str, reason: str, ttl: float = DEFAULT_TTL) -> ComponentStatus:
    return ComponentStatus(
        name=name,
        state=UNKNOWN,
        reason=_sanitize_reason(f"invalid status record: {reason}"),
        updated_at=None,
        ttl=ttl,
    )


def _parse_record(name: str, path: Path, now: float) -> ComponentStatus:
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return ComponentStatus(
            name=name,
            state=UNKNOWN,
            reason="no status published",
            updated_at=None,
            ttl=DEFAULT_TTL,
        )
    except OSError:
        return _invalid(name, "unreadable file")
    if size > MAX_FILE_BYTES:
        return _invalid(name, "file too large")
    try:
        raw = path.read_text(encoding="utf-8")
        record = json.loads(raw)
    except (OSError, ValueError, UnicodeError):
        return _invalid(name, "malformed json")
    if not isinstance(record, dict):
        return _invalid(name, "not an object")
    if record.get("schema_version") != SCHEMA_VERSION:
        return _invalid(name, "unsupported schema")
    if record.get("name") != name:
        return _invalid(name, "component name mismatch")

    try:
        state = _validate_state(record.get("state"))
        ttl = _validate_ttl(record.get("ttl"))
    except ValueError as exc:
        return _invalid(name, str(exc))
    updated_at = record.get("updated_at")
    if (
        isinstance(updated_at, bool)
        or not isinstance(updated_at, (int, float))
        or not math.isfinite(float(updated_at))
        or float(updated_at) <= 0
    ):
        return _invalid(name, "invalid timestamp")
    timestamp = float(updated_at)
    if timestamp > now + FUTURE_SKEW_SECONDS:
        return _invalid(name, "timestamp is in the future")

    reason = _sanitize_reason(record.get("reason", ""))
    details = _sanitize_details(record.get("details"))
    status = ComponentStatus(
        name=name,
        state=state,
        reason=reason,
        updated_at=timestamp,
        ttl=ttl,
        details=details,
    )
    age = max(0.0, now - timestamp)
    if age > ttl:
        return ComponentStatus(
            name=name,
            state=UNKNOWN,
            reason=_sanitize_reason(
                f"stale: last update {age:.0f}s ago exceeds ttl {ttl:g}s"
            ),
            updated_at=timestamp,
            ttl=ttl,
            details=details,
            stale=True,
        )
    return status


def read_component(
    name: str,
    *,
    now: Optional[float] = None,
    directory: Optional[Path] = None,
) -> ComponentStatus:
    """Read one component status. Read-only: never creates the directory."""
    safe_name = _validate_name(name)
    timestamp = float(time.time() if now is None else now)
    return _parse_record(safe_name, _record_path(safe_name, directory), timestamp)


def _discover_extra_names(directory: Path, known: Iterable[str]) -> list[str]:
    seen = set(known)
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    extras = []
    for entry in entries:
        if not entry.is_file() or entry.suffix != ".json":
            continue
        stem = entry.stem
        if stem in seen or not _NAME_RE.match(stem):
            continue
        extras.append(stem)
    return sorted(extras)


def collect_statuses(
    *,
    now: Optional[float] = None,
    names: Optional[Iterable[str]] = None,
    directory: Optional[Path] = None,
) -> list[ComponentStatus]:
    """Return statuses for the requested names (default: all known records)."""
    timestamp = float(time.time() if now is None else now)
    base = Path(directory) if directory is not None else registry_dir()
    if names is not None:
        ordered = [_validate_name(name) for name in names]
    else:
        ordered = list(COMPONENTS)
        ordered.extend(_discover_extra_names(base, ordered))
    return [
        _parse_record(name, _record_path(name, base), timestamp) for name in ordered
    ]


def overall_state(statuses: Iterable[ComponentStatus]) -> str:
    """Conservative overall aggregation - never green when anything is unknown."""
    states = [status.state for status in statuses]
    if not states:
        return UNKNOWN
    if FAILED in states:
        return FAILED
    if DEGRADED in states:
        return DEGRADED
    if UNKNOWN in states:
        return UNKNOWN
    if READY in states:
        return READY
    return STANDBY


def status_snapshot(
    *,
    now: Optional[float] = None,
    names: Optional[Iterable[str]] = None,
) -> dict[str, Any]:
    """Read-only snapshot for ``/v1/status`` and doctor."""
    timestamp = float(time.time() if now is None else now)
    statuses = collect_statuses(now=timestamp, names=names)
    summary = {state: 0 for state in STATE_ORDER}
    for status in statuses:
        summary[status.state] = summary.get(status.state, 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": timestamp,
        "publisher_enabled": publisher_enabled(),
        "overall": overall_state(statuses),
        "summary": summary,
        "components": [status.to_dict(timestamp) for status in statuses],
    }


# -- Probes -------------------------------------------------------------------
# Every probe returns ``(state, reason, details)`` and never raises; a broken
# probe becomes ``UNKNOWN`` evidence instead of crashing its caller.


def _ollama_host(config: Any) -> str:
    host = ""
    if config is not None:
        engine_cfg = getattr(config, "engine", None)
        ollama_cfg = getattr(engine_cfg, "ollama", None)
        configured = getattr(ollama_cfg, "host", "") if ollama_cfg else ""
        if isinstance(configured, str):
            host = configured.strip()
    if not host:
        host = os.environ.get("OLLAMA_HOST", "").strip() or "http://localhost:11434"
    if not host.startswith(("http://", "https://")):
        host = "http://" + host
    return host.rstrip("/")


def probe_ollama(
    config: Any = None,
    *,
    now: Optional[float] = None,
    timeout: float = _OLLAMA_TIMEOUT,
) -> tuple[str, str, dict[str, Any]]:
    """Probe the configured Ollama endpoint (local only)."""
    host = _ollama_host(config)
    try:
        from openjarvis.core._network import endpoint_is_loopback

        if not endpoint_is_loopback(host):
            return (
                UNKNOWN,
                "non-local Ollama endpoint not probed by status registry",
                {},
            )
    except Exception:  # noqa: BLE001 - probe must never raise
        return UNKNOWN, "Ollama endpoint safety check failed", {}
    url = f"{host}/api/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310
            raw = response.read(4096)
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        reason = getattr(exc, "reason", None)
        detail = type(reason).__name__ if reason is not None else type(exc).__name__
        return FAILED, f"Ollama unreachable ({detail})", {}
    if not isinstance(payload, dict):
        return DEGRADED, "Ollama returned an unexpected response", {}
    version = payload.get("version")
    details: dict[str, Any] = {}
    if isinstance(version, str) and version:
        details["version"] = version
    return READY, "Ollama responded to a live probe", details


def probe_memory(
    config: Any = None,
    *,
    now: Optional[float] = None,
) -> tuple[str, str, dict[str, Any]]:
    """Report memory configuration honestly: disabled service is STANDBY."""
    storage = None
    if config is not None:
        tools = getattr(config, "tools", None)
        storage = getattr(tools, "storage", None) if tools is not None else None
        if storage is None:
            storage = getattr(config, "memory", None)
    if storage is None:
        return UNKNOWN, "memory configuration unavailable", {}
    enabled = bool(getattr(storage, "enabled", False))
    backend = getattr(storage, "backend", "") or "local"
    db_path = getattr(storage, "db_path", "")
    db_exists = bool(db_path) and Path(str(db_path)).exists()
    details = {"backend": str(backend), "db_exists": db_exists}
    if enabled:
        return READY, "automatic memory service enabled", details
    return STANDBY, "automatic memory service disabled in configuration", details


def probe_browser(
    config: Any = None,
    *,
    now: Optional[float] = None,
) -> tuple[str, str, dict[str, Any]]:
    """Report whether browser automation can run, without launching one."""
    try:
        from openjarvis.tools.browser import browser_capability

        report = browser_capability()
    except Exception as exc:  # noqa: BLE001
        return UNKNOWN, f"browser capability probe failed ({type(exc).__name__})", {}
    if not isinstance(report, Mapping):
        return UNKNOWN, "browser capability probe returned no report", {}
    available = bool(report.get("available"))
    initialized = bool(report.get("initialized"))
    backend = report.get("backend", "")
    details = {
        "backend": str(backend) if isinstance(backend, str) else "",
        "available": available,
        "initialized": initialized,
    }
    if available and initialized:
        return READY, "Playwright browser session is initialized", details
    if available:
        return STANDBY, "Playwright installed; no browser session initialized", details
    return (
        DEGRADED,
        "Playwright is not installed; browser automation unavailable",
        details,
    )


def reset_status_cache() -> None:
    """Clear probe/refresh caches. Intended for tests."""
    global _last_refresh, _vision_cache
    with _refresh_lock:
        _last_refresh = None
    with _vision_lock:
        _vision_cache = None


def probe_vision(
    config: Any = None,
    *,
    now: Optional[float] = None,
    timeout: float = _VISION_TIMEOUT,
    use_cache: bool = True,
) -> tuple[str, str, dict[str, Any]]:
    """Report Windows OCR availability (cached: PowerShell probe is slow)."""
    global _vision_cache
    timestamp = float(time.time() if now is None else now)
    if use_cache:
        with _vision_lock:
            cached = _vision_cache
            if cached is not None:
                ttl = (
                    _VISION_CACHE_SECONDS
                    if cached[1][0] == READY
                    else _VISION_NEGATIVE_CACHE_SECONDS
                )
                if (timestamp - cached[0]) < ttl:
                    state, reason, details = cached[1]
                    return state, reason, dict(details)
    try:
        from openjarvis.vision.ocr import ocr_languages

        result = ocr_languages(timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        outcome = (
            UNKNOWN,
            f"OCR probe failed ({type(exc).__name__})",
            {},
        )
    else:
        if not isinstance(result, Mapping):
            outcome = (UNKNOWN, "OCR probe returned no report", {})
        elif bool(result.get("available")):
            languages = result.get("languages") or []
            count = len(languages) if isinstance(languages, list) else 0
            outcome = (
                READY,
                f"Windows OCR available ({count} language(s))",
                {"languages": count},
            )
        else:
            reason_text = _sanitize_reason(result.get("reason") or "not available")
            outcome = (DEGRADED, f"Windows OCR unavailable: {reason_text}", {})
    if use_cache:
        with _vision_lock:
            _vision_cache = (timestamp, outcome)
    state, reason, details = outcome
    return state, reason, dict(details)


def _pid_alive(pid: Any) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return int(code.value) == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


#: Runtime states of a live (alive, serving voice) wake listener. The
#: always-ready runtime reports the phase it is in -- warming up, listening,
#: transcribing, thinking, speaking -- and all of them mean "running", not
#: "standby" (the legacy READY-only check mislabelled a live listener as
#: STANDBY while it was actually listening).
_WAKE_RUNNING_STATES = frozenset(
    {
        "READY",
        "OPERATIONAL",
        "ACTIVE",
        "INITIALIZING",
        "LISTENING_READY",
        "MODEL_READY",
        "LISTENING",
        "TRANSCRIBING",
        "THINKING",
        "SPEAKING",
    }
)


def probe_wake(
    config: Any = None,
    *,
    now: Optional[float] = None,
    state_path: Optional[Path] = None,
) -> tuple[str, str, dict[str, Any]]:
    """Read the wake listener's own session record and check its process."""
    timestamp = float(time.time() if now is None else now)
    path = Path(state_path) if state_path is not None else None
    if path is None:
        try:
            from openjarvis.core.paths import get_config_dir

            path = get_config_dir() / "run" / "wake-session.json"
        except Exception:  # noqa: BLE001
            return UNKNOWN, "wake state path unavailable", {}
    if not path.exists():
        return UNKNOWN, "no wake session record found", {}
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return UNKNOWN, "wake session record is unreadable", {}
    if not isinstance(record, dict):
        return UNKNOWN, "wake session record is invalid", {}
    pid = record.get("pid")
    runtime_state = str(record.get("runtime_state") or "").strip().upper()
    listener_state = str(record.get("state") or "").strip().lower()
    updated_at = record.get("updated_at")
    degraded = (
        record.get("degraded") is True
        or runtime_state == "DEGRADED"
        or listener_state == "degraded"
    )
    degraded_reason = ""
    raw_reason = record.get("last_error")
    if degraded and isinstance(raw_reason, str) and raw_reason.strip():
        # The persisted reason is already shortened by the runtime; strip
        # control characters and cap it again for display.
        degraded_reason = "".join(
            ch for ch in raw_reason if ch.isprintable()
        ).strip()[:120]
    details: dict[str, Any] = {
        "pid": pid if isinstance(pid, int) and not isinstance(pid, bool) else 0,
        "runtime_state": runtime_state,
        "state": listener_state,
        "degraded": degraded,
    }
    if isinstance(updated_at, (int, float)) and not isinstance(updated_at, bool):
        age = timestamp - float(updated_at)
        if math.isfinite(age) and age >= 0:
            details["state_age_seconds"] = int(age)
    if degraded:
        # A busy/held/missing microphone (or an unavailable detector) is a
        # limitation, not a crash: the wake component is degraded. This is
        # reported before the liveness check because our own CLI ends the
        # session cleanly on the same condition, and the persisted degraded
        # flag is the record of why the last session stopped listening.
        if degraded_reason:
            details["degraded_reason"] = degraded_reason
            return (
                DEGRADED,
                f"wake listener is degraded ({degraded_reason})",
                details,
            )
        return DEGRADED, "wake listener is degraded", details
    if not _pid_alive(pid):
        return STANDBY, "wake listener is not running", details
    if runtime_state in {"ERROR", "FAILED"} or listener_state in {"error", "failed"}:
        return FAILED, "wake listener reported a failure", details
    if runtime_state in _WAKE_RUNNING_STATES or (
        not runtime_state and listener_state == "listening"
    ):
        label = listener_state or runtime_state.lower() or "active"
        return READY, f"wake listener is running ({label})", details
    return (
        STANDBY,
        f"wake listener is running ({runtime_state or listener_state or 'standby'})",
        details,
    )


ProbeFn = Callable[..., tuple[str, str, dict[str, Any]]]

_DEFAULT_PROBES: dict[str, ProbeFn] = {
    "ollama": probe_ollama,
    "wake": probe_wake,
    "memory": probe_memory,
    "browser": probe_browser,
    "vision": probe_vision,
}


def refresh_runtime_status(
    config: Any = None,
    *,
    now: Optional[float] = None,
    force: bool = False,
    min_interval: float = REFRESH_MIN_INTERVAL,
    probes: Optional[Mapping[str, ProbeFn]] = None,
) -> dict[str, ComponentStatus]:
    """Run each probe, publish its result, and return published statuses.

    Failure isolation: one raising probe is recorded as ``UNKNOWN`` evidence
    and the remaining probes still run. Result order follows ``COMPONENTS``
    minus the request-driven ``api``/``gui`` heartbeats.
    """
    if not publisher_enabled():
        return {}
    timestamp = float(time.time() if now is None else now)
    global _last_refresh
    with _refresh_lock:
        if (
            not force
            and _last_refresh is not None
            and (timestamp - _last_refresh) < min_interval
        ):
            return {}
        _last_refresh = timestamp

    probe_map = dict(_DEFAULT_PROBES if probes is None else probes)
    results: dict[str, ComponentStatus] = {}
    for name in COMPONENTS:
        probe = probe_map.get(name)
        if probe is None:
            continue
        try:
            outcome = probe(config=config, now=timestamp)
            state, reason, details = outcome
        except Exception as exc:  # noqa: BLE001 - isolate every publisher
            state, reason, details = (
                UNKNOWN,
                f"probe failed ({type(exc).__name__})",
                {},
            )
        try:
            published = publish_component(
                name,
                state,
                reason,
                ttl=DEFAULT_TTL,
                details=details,
                now=timestamp,
            )
        except Exception:  # noqa: BLE001
            logger.debug("Status publish failed for %s", name, exc_info=True)
            published = None
        if published is not None:
            results[name] = published
    return results


def publish_heartbeat(
    name: str,
    reason: str,
    *,
    ttl: float = HEARTBEAT_TTL,
    details: Optional[Mapping[str, Any]] = None,
    now: Optional[float] = None,
) -> Optional[ComponentStatus]:
    """Publish a request-driven liveness heartbeat (``api`` / ``gui``)."""
    return publish_component(
        name,
        READY,
        reason,
        ttl=ttl,
        details=details,
        now=now,
    )


__all__ = [
    "COMPONENTS",
    "DEFAULT_TTL",
    "DEGRADED",
    "FAILED",
    "HEARTBEAT_TTL",
    "READY",
    "REGISTRY_DIR_PARTS",
    "SCHEMA_VERSION",
    "STANDBY",
    "STATES",
    "UNKNOWN",
    "ComponentStatus",
    "clear_component",
    "collect_statuses",
    "overall_state",
    "probe_browser",
    "probe_memory",
    "probe_ollama",
    "probe_vision",
    "probe_wake",
    "publish_component",
    "publish_heartbeat",
    "publisher_enabled",
    "read_component",
    "refresh_runtime_status",
    "registry_dir",
    "reset_status_cache",
    "status_snapshot",
]
