"""Per-verifier health derived from real verification outcomes.

Why this exists
---------------
``supported_verifiable_tools()`` answers *which* tools can prove their effect.
It cannot answer whether a verifier is currently working: a read-back that
raises, times out, or keeps reporting a mismatch looks exactly like a healthy
one until the next call. ``jarvis doctor`` therefore needs observed outcomes,
not a capability list.

What this module deliberately is **not**
----------------------------------------
* It is **not** a second verifier registry. The list of verifiers, their ids and
  their classes all come from :mod:`openjarvis.core.verification`'s
  ``_TRUSTED_BUILTIN_VERIFIERS`` / ``expected_verifier_registrations()``.
* It is **not** a proof of health. A verifier is never ``HEALTHY`` on
  registration alone; it needs several recently *observed* affirmative
  outcomes. No records means ``UNKNOWN``.
* It is **not** on the critical path. Recording appends to an in-memory list and
  at most rewrites one small snapshot per process every few seconds. Every
  failure is swallowed: monitoring cannot change a tool's result.

Durability
----------
``jarvis doctor`` runs in a different process from the assistant, so in-memory
counters would always read as ``UNKNOWN``. Outcomes are stored per process in
``<OPENJARVIS_HOME>/verifier_health/<pid>.json``. No locking is needed because
each process owns its file; doctor merges every snapshot it can read. A
snapshot that is malformed, truncated or hand-edited is ignored per record, not
trusted wholesale, so forged data cannot manufacture a ``HEALTHY`` verdict.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

#: Default bound on a single verifier call, used by ``ToolExecutor``.
#:
#: Defined here so the executor and the health report cannot disagree about the
#: value that is actually in force.
DEFAULT_VERIFICATION_TIMEOUT = 30.0

#: How far back "recent" reaches. Older outcomes are shown as history only.
WINDOW_SECONDS = 24 * 60 * 60

#: A ``HEALTHY`` verdict needs this many observed affirmative outcomes.
MIN_HEALTHY_SAMPLES = 3

#: Bounded per-verifier history, so one busy verifier cannot grow the file.
MAX_RECORDS_PER_VERIFIER = 50

#: Snapshot bookkeeping. Writes are throttled well above any tool-call rate.
_FLUSH_INTERVAL_SECONDS = 5.0
_SNAPSHOT_RETENTION_SECONDS = 7 * 24 * 60 * 60
_MAX_SNAPSHOT_FILES = 64
_SNAPSHOT_VERSION = 1

_OUTCOMES = ("verified", "mismatch", "error", "timeout", "no_evidence")


class VerifierState:
    """The five states ``jarvis doctor`` may report."""

    HEALTHY = "HEALTHY"
    MISSING = "MISSING"
    FAILING = "FAILING"
    TIMEOUT = "TIMEOUT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class VerifierHealth:
    """Observed health for one audited verifier."""

    verifier_id: str
    module: str
    class_name: str
    state: str
    timeout: Optional[float]
    timeout_source: str  # "observed" | "default" | "none"
    samples: int
    verified: int
    failed: int  # mismatched + errored + timed_out
    mismatched: int
    errored: int
    timed_out: int
    no_evidence: int
    last_outcome_at: Optional[float]
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_lock = threading.Lock()
_records: Dict[str, List[Dict[str, Any]]] = {}
_dirty = False
_last_flush = 0.0


# -- Recording ---------------------------------------------------------------


def record_verifier_outcome(
    verifier_id: Any,
    outcome: str,
    *,
    timeout: Optional[float] = None,
) -> None:
    """Record one observed verifier outcome. Never raises.

    Called from :class:`~openjarvis.tools._stubs.ToolExecutor` *after* the tool
    result is final. It is monitoring, so it must not be able to alter that
    result, and it must not block: the snapshot write is throttled and all I/O
    errors are swallowed.
    """
    global _dirty
    if not isinstance(verifier_id, str) or not verifier_id:
        return
    if outcome not in _OUTCOMES:
        return
    safe_timeout: Optional[float]
    if timeout is None:
        safe_timeout = None
    elif isinstance(timeout, (int, float)) and not isinstance(timeout, bool):
        safe_timeout = float(timeout)
    else:
        return

    try:
        with _lock:
            history = _records.setdefault(verifier_id, [])
            history.append(
                {"t": time.time(), "o": outcome, "timeout": safe_timeout}
            )
            del history[:-MAX_RECORDS_PER_VERIFIER]
            _dirty = True
        flush_verifier_health()
    except Exception:  # pragma: no cover - monitoring must never fail a call
        logger.debug("Could not record verifier outcome", exc_info=True)


def flush_verifier_health(*, force: bool = False) -> None:
    """Write this process's bounded snapshot, at most once per interval.

    ``force`` bypasses the throttle (used at interpreter exit and by tests).
    """
    global _dirty, _last_flush
    with _lock:
        if not _dirty:
            return
        now = time.monotonic()
        if not force and (now - _last_flush) < _FLUSH_INTERVAL_SECONDS:
            return
        payload = {
            verifier_id: [dict(record) for record in history]
            for verifier_id, history in _records.items()
        }
        _dirty = False
        _last_flush = now

    try:
        _write_snapshot(payload)
    except Exception:  # pragma: no cover - a read-only home must stay usable
        logger.debug("Verifier health snapshot write failed", exc_info=True)


def reset_verifier_health(*, remove_snapshots: bool = False) -> None:
    """Clear in-memory history. Intended for tests.

    ``remove_snapshots`` also deletes this process's snapshot file and is only
    safe because tests run against a throwaway ``OPENJARVIS_HOME``. It never
    touches another process's snapshot.
    """
    global _dirty, _last_flush
    with _lock:
        _records.clear()
        _dirty = False
        _last_flush = 0.0
    if not remove_snapshots:
        return
    try:
        (_snapshot_dir() / f"{os.getpid()}.json").unlink(missing_ok=True)
    except Exception:  # pragma: no cover - best effort
        logger.debug("Could not remove verifier health snapshot", exc_info=True)


atexit.register(lambda: flush_verifier_health(force=True))


# -- Snapshot storage --------------------------------------------------------


def _snapshot_dir() -> Path:
    # Imported lazily: ``OPENJARVIS_HOME`` may change between tests, and
    # ``core.paths`` must be asked at call time, not bound at import time.
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "verifier_health"


def _write_snapshot(payload: Dict[str, List[Dict[str, Any]]]) -> None:
    directory = _snapshot_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{os.getpid()}.json"
    temporary = directory / f".{os.getpid()}.tmp"
    document = {
        "version": _SNAPSHOT_VERSION,
        "pid": os.getpid(),
        "verifiers": payload,
    }
    temporary.write_text(json.dumps(document), encoding="utf-8")
    os.replace(temporary, target)
    _prune_snapshots(directory)


def _prune_snapshots(directory: Path) -> None:
    """Bound the snapshot directory. Best effort; never raises."""
    try:
        candidates = [
            path
            for path in directory.glob("*.json")
            if path.stem.isdigit()
        ]
    except OSError:
        return

    cutoff = time.time() - _SNAPSHOT_RETENTION_SECONDS
    alive: List[Tuple[float, Path]] = []
    for path in candidates:
        try:
            modified = path.stat().st_mtime
        except OSError:
            continue
        if modified < cutoff:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        alive.append((modified, path))

    if len(alive) > _MAX_SNAPSHOT_FILES:
        alive.sort()
        for _modified, path in alive[: len(alive) - _MAX_SNAPSHOT_FILES]:
            try:
                path.unlink()
            except OSError:
                pass


def _clean_history(raw: Any, *, now: float) -> List[Dict[str, Any]]:
    """Sanitize persisted records. Unknown or malformed entries are dropped."""
    if not isinstance(raw, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for item in raw[-MAX_RECORDS_PER_VERIFIER:]:
        if not isinstance(item, dict):
            continue
        outcome = item.get("o")
        if outcome not in _OUTCOMES:
            continue
        timestamp = item.get("t")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            continue
        timestamp = float(timestamp)
        if timestamp <= 0 or timestamp > now + 300:
            # A future timestamp is not evidence; it is a broken or forged file.
            continue
        timeout = item.get("timeout")
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
                timeout = None
            elif timeout < 0:
                timeout = None
            else:
                timeout = float(timeout)
        cleaned.append({"t": timestamp, "o": outcome, "timeout": timeout})
    return cleaned


def _read_snapshots() -> Dict[str, List[Dict[str, Any]]]:
    merged: Dict[str, List[Dict[str, Any]]] = {}
    try:
        directory = _snapshot_dir()
    except Exception:  # pragma: no cover - a bad home must not break doctor
        return merged
    if not directory.is_dir():
        return merged

    now = time.time()
    for path in sorted(directory.glob("*.json")):
        if not path.stem.isdigit():
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(document, dict) or document.get("version") != _SNAPSHOT_VERSION:
            continue
        verifiers = document.get("verifiers")
        if not isinstance(verifiers, dict):
            continue
        for verifier_id, raw_history in verifiers.items():
            if not isinstance(verifier_id, str) or not verifier_id:
                continue
            cleaned = _clean_history(raw_history, now=now)
            if cleaned:
                merged.setdefault(verifier_id, []).extend(cleaned)
    return merged


def _observed_records() -> Dict[str, List[Dict[str, Any]]]:
    """Merge every readable snapshot with this process's in-memory history.

    A verifier this process has recorded is taken from memory, which is always
    at least as new as this process's own snapshot file. That avoids counting
    the same outcomes twice.
    """
    merged = _read_snapshots()
    with _lock:
        local = {
            verifier_id: [dict(record) for record in history]
            for verifier_id, history in _records.items()
        }
    for verifier_id, history in local.items():
        merged[verifier_id] = history
    # Merging per-process snapshots by filename (pid) order would make the
    # "latest outcome" an artefact of pid numbering: an old mismatch from
    # a high-pid process could shadow a newer recovery written by a
    # low-pid one, keeping doctor at FAILING long after the verifier
    # recovered. Health classification follows history[-1], so the merge
    # must be chronological.
    for history in merged.values():
        history.sort(key=lambda record: record["t"])
    return merged


# -- Reporting ---------------------------------------------------------------


def _classify(
    *,
    registered: bool,
    history: List[Dict[str, Any]],
) -> Tuple[str, str]:
    """Return ``(state, detail)`` for one verifier.

    The state follows the *latest* observed outcome, so a verifier that
    recovered is not condemned by an old timeout, and one that just failed is
    not hidden behind old successes.
    """
    if not registered:
        return VerifierState.MISSING, "no trusted verifier is registered"

    if not history:
        return (
            VerifierState.UNKNOWN,
            "no verification outcome recorded in the last 24h",
        )

    last = history[-1]
    outcome = last["o"]
    if outcome == "timeout":
        bound = last.get("timeout")
        bound_text = "inline" if bound is None else f"{float(bound):g}s"
        return VerifierState.TIMEOUT, f"last check timed out (bound {bound_text})"
    if outcome == "error":
        return VerifierState.FAILING, "last check raised an error"
    if outcome == "no_evidence":
        return VerifierState.FAILING, "last check returned no usable evidence"
    if outcome == "mismatch":
        return (
            VerifierState.FAILING,
            "last check disagreed with the tool",
        )

    verified = sum(1 for record in history if record["o"] == "verified")
    if verified >= MIN_HEALTHY_SAMPLES:
        return (
            VerifierState.HEALTHY,
            f"{verified} verified outcome(s) in the last 24h",
        )
    return (
        VerifierState.UNKNOWN,
        f"only {verified} verified outcome(s); {MIN_HEALTHY_SAMPLES} needed",
    )


def _health_row(
    *,
    module: str,
    class_name: str,
    verifier_id: str,
    registered: bool,
    history: List[Dict[str, Any]],
) -> VerifierHealth:
    window_start = time.time() - WINDOW_SECONDS
    recent = [record for record in history if record["t"] >= window_start]
    state, detail = _classify(registered=registered, history=recent)

    last = recent[-1] if recent else None
    if last is not None:
        timeout = last.get("timeout")
        timeout_source = "observed"
    elif registered:
        timeout = DEFAULT_VERIFICATION_TIMEOUT
        timeout_source = "default"
    else:
        timeout = None
        timeout_source = "none"

    mismatched = sum(1 for record in recent if record["o"] == "mismatch")
    errored = sum(1 for record in recent if record["o"] == "error")
    timed_out = sum(1 for record in recent if record["o"] == "timeout")
    no_evidence = sum(1 for record in recent if record["o"] == "no_evidence")
    verified = sum(1 for record in recent if record["o"] == "verified")

    return VerifierHealth(
        verifier_id=verifier_id,
        module=module,
        class_name=class_name,
        state=state,
        timeout=timeout,
        timeout_source=timeout_source,
        samples=len(recent),
        verified=verified,
        failed=mismatched + errored + timed_out,
        mismatched=mismatched,
        errored=errored,
        timed_out=timed_out,
        no_evidence=no_evidence,
        last_outcome_at=(last["t"] if last is not None else None),
        detail=detail,
    )


def verifier_health_report() -> Tuple[VerifierHealth, ...]:
    """Return observed health for every expected and registered verifier.

    Read-only: it never writes a snapshot and never creates a directory, so
    ``jarvis doctor`` cannot modify the user's state.
    """
    from openjarvis.core.verification import (
        _TRUSTED_BUILTIN_VERIFIERS,
        expected_verifier_registrations,
        verifier_registration_problems,
    )

    observed = _observed_records()
    problems = verifier_registration_problems()

    registered_by_identity = {
        (tool_type.__module__, tool_type.__name__): verifier_id
        for tool_type, (verifier_id, _implementation) in list(
            _TRUSTED_BUILTIN_VERIFIERS.items()
        )
    }

    rows: List[VerifierHealth] = []
    seen: set[Tuple[str, str]] = set()

    for module, class_name, expected_id in expected_verifier_registrations():
        identity = (module, class_name)
        seen.add(identity)
        # "Registered" means the class *the module exposes right now* is
        # trusted. A stale duplicate class object (a reloaded tool module
        # leaves one behind in the registry) must not answer this question:
        # that would let a registration gap hide behind an obsolete entry and
        # report UNKNOWN instead of MISSING.
        live = getattr(sys.modules.get(module), class_name, None)
        registration = _TRUSTED_BUILTIN_VERIFIERS.get(live)
        verifier_id = registration[0] if registration is not None else None
        registered = verifier_id is not None
        row = _health_row(
            module=module,
            class_name=class_name,
            verifier_id=verifier_id
            or expected_id
            or registered_by_identity.get(identity)
            or f"{module}.{class_name}",
            registered=registered,
            history=observed.get(verifier_id or "", []),
        )
        if not registered:
            problem = next(
                (
                    entry
                    for entry in problems
                    if entry.startswith(f"{module}.{class_name}")
                ),
                "",
            )
            row = VerifierHealth(
                **{
                    **row.to_dict(),
                    "detail": problem or row.detail,
                }
            )
        rows.append(row)

    for identity, verifier_id in registered_by_identity.items():
        if identity in seen:
            continue
        rows.append(
            _health_row(
                module=identity[0],
                class_name=identity[1],
                verifier_id=verifier_id,
                registered=True,
                history=observed.get(verifier_id, []),
            )
        )

    rows.sort(key=lambda row: row.verifier_id)
    return tuple(rows)


def summarize_verifier_health(
    rows: Optional[Tuple[VerifierHealth, ...]] = None,
) -> Dict[str, int]:
    """Return counts per state, for a one-line doctor summary."""
    if rows is None:
        rows = verifier_health_report()
    summary = {
        VerifierState.HEALTHY: 0,
        VerifierState.FAILING: 0,
        VerifierState.TIMEOUT: 0,
        VerifierState.MISSING: 0,
        VerifierState.UNKNOWN: 0,
    }
    for row in rows:
        summary[row.state] = summary.get(row.state, 0) + 1
    return summary
