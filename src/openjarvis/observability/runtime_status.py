"""Mission 7H read-only runtime status snapshot transport (v1).

This module is the observability-side implementation of the approved
per-component atomic JSON status snapshot direction described in
``docs/architecture/MISSION_7H1_STATUS_SPECIFICATION.md``.

It deliberately contains **no automatic publisher**: no runtime component
calls :func:`publish_status_record` today (Mission 7H U-2/U-3/U-4 remain
approval-dependent).  What is implemented here:

* a strict, bounded v1 schema validator (unknown keys, duplicate keys,
  non-finite numbers, oversized files/strings/collections, depth, BOM and
  malformed UTF-8 all fail closed);
* a per-component redaction allowlist;
* a bounded, read-only reader with freshness, identity/component match,
  reparse-point refusal and multi-record ambiguity handling;
* an explicit-call atomic writer helper used only by tests / future approved
  owners (same-directory ``.tmp-*`` + atomic replace, writer lock); and
* a read-only provider adapter for :class:`HealthSnapshotBuilder`.

The reader never creates, deletes, repairs, polls, imports, executes or
normalizes anything, never calls an inference engine or model registry, and
never treats file presence as health.  Failure always maps to ``UNKNOWN``
(except a valid fresh ``model_runtime`` record with no observations, which is
``UNVERIFIED``).
"""

from __future__ import annotations

import json
import math
import os
import re
import stat
import threading
import time
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

from openjarvis.core.paths import get_config_dir
from openjarvis.observability.redaction import redact_text

STATUS_SCHEMA_VERSION = 1
STATUS_DIR_PARTS = ("runtime_status", "v1")

COMPONENT_SUPERVISOR = "supervisor"
COMPONENT_RECOVERY = "recovery"
COMPONENT_MODEL_RUNTIME = "model_runtime"
COMPONENTS = (COMPONENT_SUPERVISOR, COMPONENT_RECOVERY, COMPONENT_MODEL_RUNTIME)

STATUS_OPERATIONAL = "operational"
STATUS_DEGRADED = "degraded"
STATUS_FAILED = "failed"
STATUS_STOPPED = "stopped"
STATUS_UNKNOWN = "unknown"
STATUS_UNVERIFIED = "unverified"
STATUS_VALUES = frozenset(
    {
        STATUS_OPERATIONAL,
        STATUS_DEGRADED,
        STATUS_FAILED,
        STATUS_STOPPED,
        STATUS_UNKNOWN,
        STATUS_UNVERIFIED,
    }
)

#: Approved v1 provenance source per component.  ``recovery`` has no
#: authorized publisher in schema version 1, so any recovery record is invalid.
SOURCE_BY_COMPONENT: dict[str, Optional[str]] = {
    COMPONENT_SUPERVISOR: "openjarvis.speech.wake_supervisor",
    COMPONENT_RECOVERY: None,
    COMPONENT_MODEL_RUNTIME: "openjarvis.intelligence.model_health",
}

#: Provisional v1 limits (specification Section 1.3 / U-5; not yet approved).
MAX_FILE_BYTES = 65_536
MAX_JSON_DEPTH = 4
MAX_STRING = 256
MAX_MODEL_STRING = 160
MAX_ENGINE_STRING = 80
MAX_LIST_ITEMS = 50
MAX_DIRECTORY_ENTRIES = 128

#: Provisional freshness thresholds (specification Section 3.2 / U-1).
#: No heartbeat or automatic publisher is enabled; values are starting points.
STALE_AFTER_SECONDS: dict[str, Optional[float]] = {
    COMPONENT_SUPERVISOR: 90.0,
    COMPONENT_RECOVERY: None,
    COMPONENT_MODEL_RUNTIME: 120.0,
}
FUTURE_SKEW_TOLERANCE_SECONDS = 5.0

_TOP_LEVEL_KEYS = frozenset(
    {
        "schema_version",
        "component",
        "instance_id",
        "session_nonce",
        "pid",
        "status",
        "updated_at",
        "sequence",
        "details",
        "provenance",
    }
)
_PROVENANCE_KEYS = frozenset({"source", "pid"})
_NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
_TMP_PREFIX = ".tmp-"
_REPARSE_POINT_FLAG = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

_SUPERVISOR_STRING_LIMITS = {
    "state": 64,
    "detector_reason": 160,
    "microphone_owner": 80,
    "last_error_category": 80,
}
_SUPERVISOR_BOOL_KEYS = frozenset(
    {"armed", "detector_available", "microphone_owned", "tts_active"}
)
_SUPERVISOR_INT_KEYS = frozenset({"consecutive_failures", "completed_turns"})
_SUPERVISOR_KEYS = frozenset(
    set(_SUPERVISOR_STRING_LIMITS)
    | _SUPERVISOR_BOOL_KEYS
    | _SUPERVISOR_INT_KEYS
)

_MODEL_ENTRY_KEYS = frozenset(
    {
        "model",
        "engine",
        "available",
        "successes",
        "failures",
        "last_latency_ms",
        "avg_latency_ms",
        "last_load_ms",
        "avg_load_ms",
        "last_decode_ms_per_token",
        "avg_decode_ms_per_token",
        "last_error",
    }
)
_MODEL_ENTRY_INT_KEYS = frozenset({"successes", "failures"})
_MODEL_ENTRY_NUMBER_KEYS = frozenset(
    {
        "last_latency_ms",
        "avg_latency_ms",
        "last_load_ms",
        "avg_load_ms",
        "last_decode_ms_per_token",
        "avg_decode_ms_per_token",
    }
)


class StatusValidationError(ValueError):
    """Raised when a runtime status record fails v1 validation.

    The message is a short machine-readable reason code; raw file content is
    never included.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def status_root(*, root: Optional[str | Path] = None) -> Path:
    """Return ``<config root>/runtime_status/v1`` without creating it."""
    base = Path(root) if root is not None else get_config_dir()
    return base.joinpath(*STATUS_DIR_PARTS)


def component_directory(
    component: str, *, root: Optional[str | Path] = None
) -> Path:
    if component not in COMPONENTS:
        raise ValueError(f"unknown runtime status component: {component!r}")
    return status_root(root=root) / component


# ---------------------------------------------------------------------------
# Strict parsing / validation
# ---------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(float(value))
    return False


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise StatusValidationError("duplicate_key")
        out[key] = value
    return out


def _reject_non_finite(token: str) -> Any:
    raise StatusValidationError("non_finite_number")


def _container_depth(value: Any, depth: int = 0) -> int:
    """Return the deepest container nesting level (scalars are 0)."""
    if isinstance(value, Mapping):
        next_depth = depth + 1
        if next_depth > MAX_JSON_DEPTH:
            return next_depth
        deepest = next_depth
        for item in value.values():
            deepest = max(deepest, _container_depth(item, next_depth))
        return deepest
    if isinstance(value, list):
        next_depth = depth + 1
        if next_depth > MAX_JSON_DEPTH:
            return next_depth
        deepest = next_depth
        for item in value:
            deepest = max(deepest, _container_depth(item, next_depth))
        return deepest
    return depth


def _validate_bounded_string(
    value: Any, *, max_length: int = MAX_STRING, allow_empty: bool = True
) -> str:
    if not isinstance(value, str):
        raise StatusValidationError("invalid_string_type")
    if not allow_empty and not value:
        raise StatusValidationError("empty_string")
    if len(value) > max_length:
        raise StatusValidationError("string_too_long")
    if "\x00" in value:
        raise StatusValidationError("invalid_string_char")
    return value


def _validate_supervisor_details(details: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in details.items():
        if key not in _SUPERVISOR_KEYS:
            raise StatusValidationError("unknown_detail_key")
        if key in _SUPERVISOR_STRING_LIMITS:
            out[key] = _validate_bounded_string(
                value, max_length=_SUPERVISOR_STRING_LIMITS[key]
            )
        elif key in _SUPERVISOR_BOOL_KEYS:
            if not isinstance(value, bool):
                raise StatusValidationError("invalid_detail_type")
            out[key] = value
        else:  # non-negative integer counters
            if not _is_int(value) or value < 0:
                raise StatusValidationError("invalid_detail_type")
            out[key] = int(value)
    return out


def _validate_model_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, Mapping):
        raise StatusValidationError("invalid_model_entry")
    for key in entry:
        if key not in _MODEL_ENTRY_KEYS:
            raise StatusValidationError("unknown_model_entry_key")
    if "model" not in entry or "engine" not in entry:
        raise StatusValidationError("missing_model_entry_field")
    out: dict[str, Any] = {
        "model": _validate_bounded_string(
            entry["model"], max_length=MAX_MODEL_STRING, allow_empty=False
        ),
        "engine": _validate_bounded_string(
            entry["engine"], max_length=MAX_ENGINE_STRING
        ),
    }
    if "available" in entry:
        available = entry["available"]
        if available is not None and not isinstance(available, bool):
            raise StatusValidationError("invalid_detail_type")
        out["available"] = available
    for key in _MODEL_ENTRY_INT_KEYS:
        if key in entry:
            value = entry[key]
            if not _is_int(value) or value < 0:
                raise StatusValidationError("invalid_detail_type")
            out[key] = int(value)
    for key in _MODEL_ENTRY_NUMBER_KEYS:
        if key in entry:
            value = entry[key]
            if not _is_number(value) or float(value) < 0.0:
                raise StatusValidationError("invalid_detail_type")
            out[key] = value
    if "last_error" in entry:
        out["last_error"] = _validate_bounded_string(
            entry["last_error"], max_length=160
        )
    return out


def _validate_model_details(details: Mapping[str, Any]) -> dict[str, Any]:
    for key in details:
        if key not in {"cooldown_seconds", "models"}:
            raise StatusValidationError("unknown_detail_key")
    out: dict[str, Any] = {}
    if "cooldown_seconds" in details:
        value = details["cooldown_seconds"]
        if not _is_number(value) or float(value) < 0.0:
            raise StatusValidationError("invalid_detail_type")
        out["cooldown_seconds"] = value
    if "models" in details:
        models = details["models"]
        if not isinstance(models, list):
            raise StatusValidationError("invalid_detail_type")
        if len(models) > MAX_LIST_ITEMS:
            raise StatusValidationError("list_too_long")
        out["models"] = [_validate_model_entry(item) for item in models]
    return out


def _validate_details(component: str, details: Any) -> dict[str, Any]:
    if not isinstance(details, Mapping):
        raise StatusValidationError("invalid_details_type")
    if component == COMPONENT_SUPERVISOR:
        return _validate_supervisor_details(details)
    if component == COMPONENT_MODEL_RUNTIME:
        return _validate_model_details(details)
    # recovery: empty allowlist in v1
    for _key in details:
        raise StatusValidationError("unknown_detail_key")
    return {}


def _validate_canonical_uuid(value: Any) -> str:
    if not isinstance(value, str):
        raise StatusValidationError("invalid_instance_id")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise StatusValidationError("invalid_instance_id") from None
    if str(parsed) != value:
        raise StatusValidationError("invalid_instance_id")
    return value


def validate_status_record(
    record: Any,
    *,
    component: Optional[str] = None,
    expected_instance_id: Optional[str] = None,
) -> dict[str, Any]:
    """Validate one decoded v1 record and return a sanitized copy.

    Raises :class:`StatusValidationError` with a short reason code on any
    violation.  No value is defaulted and no unknown key is accepted.
    """
    if not isinstance(record, Mapping):
        raise StatusValidationError("not_object")
    if _container_depth(record) > MAX_JSON_DEPTH:
        raise StatusValidationError("depth_exceeded")
    keys = set(record.keys())
    if keys - _TOP_LEVEL_KEYS:
        raise StatusValidationError("unknown_field")
    if _TOP_LEVEL_KEYS - keys:
        raise StatusValidationError("missing_field")

    version = record["schema_version"]
    if not _is_int(version):
        raise StatusValidationError("invalid_schema_version")
    if version != STATUS_SCHEMA_VERSION:
        raise StatusValidationError("unsupported_schema_version")

    record_component = record["component"]
    if not isinstance(record_component, str) or record_component not in COMPONENTS:
        raise StatusValidationError("invalid_component")
    if component is not None and record_component != component:
        raise StatusValidationError("component_mismatch")

    instance_id = _validate_canonical_uuid(record["instance_id"])
    if expected_instance_id is not None and instance_id != expected_instance_id:
        raise StatusValidationError("instance_mismatch")

    nonce = record["session_nonce"]
    if not isinstance(nonce, str) or not _NONCE_RE.fullmatch(nonce):
        raise StatusValidationError("invalid_session_nonce")

    pid = record["pid"]
    if not _is_int(pid) or pid <= 0:
        raise StatusValidationError("invalid_pid")

    status_value = record["status"]
    if not isinstance(status_value, str) or status_value not in STATUS_VALUES:
        raise StatusValidationError("invalid_status")

    updated_at = record["updated_at"]
    if not _is_number(updated_at) or float(updated_at) <= 0.0:
        raise StatusValidationError("invalid_updated_at")

    sequence = record["sequence"]
    if not _is_int(sequence) or sequence < 0:
        raise StatusValidationError("invalid_sequence")

    details = _validate_details(record_component, record["details"])

    provenance = record["provenance"]
    if not isinstance(provenance, Mapping):
        raise StatusValidationError("invalid_provenance")
    if set(provenance.keys()) != _PROVENANCE_KEYS:
        raise StatusValidationError("invalid_provenance")
    expected_source = SOURCE_BY_COMPONENT[record_component]
    if expected_source is None:
        raise StatusValidationError("provenance_not_authorized")
    source = provenance["source"]
    if not isinstance(source, str) or source != expected_source:
        raise StatusValidationError("invalid_provenance_source")
    provenance_pid = provenance["pid"]
    if not _is_int(provenance_pid) or provenance_pid != pid:
        raise StatusValidationError("provenance_pid_mismatch")

    return {
        "schema_version": STATUS_SCHEMA_VERSION,
        "component": record_component,
        "instance_id": instance_id,
        "session_nonce": nonce,
        "pid": int(pid),
        "status": status_value,
        "updated_at": float(updated_at),
        "sequence": int(sequence),
        "details": details,
        "provenance": {"source": source, "pid": int(pid)},
    }


def parse_status_bytes(
    data: bytes,
    *,
    component: Optional[str] = None,
    expected_instance_id: Optional[str] = None,
) -> dict[str, Any]:
    """Strictly decode and validate UTF-8 JSON status bytes."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise StatusValidationError("invalid_bytes")
    raw = bytes(data)
    if len(raw) > MAX_FILE_BYTES:
        raise StatusValidationError("file_too_large")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise StatusValidationError("bom_not_allowed")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise StatusValidationError("invalid_utf8") from None
    try:
        decoded = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except StatusValidationError:
        raise
    except (ValueError, TypeError):
        raise StatusValidationError("invalid_json") from None
    return validate_status_record(
        decoded,
        component=component,
        expected_instance_id=expected_instance_id,
    )


# ---------------------------------------------------------------------------
# Freshness / redacted details
# ---------------------------------------------------------------------------


def freshness_reason(
    record: Mapping[str, Any], *, now: float, component: str
) -> Optional[str]:
    """Return a failure reason code, or ``None`` when the record is fresh."""
    stale_after = STALE_AFTER_SECONDS.get(component)
    if stale_after is None:
        return "stale"
    updated_at = record.get("updated_at")
    if not _is_number(updated_at):
        return "invalid_updated_at"
    age = float(now) - float(updated_at)
    if age < -FUTURE_SKEW_TOLERANCE_SECONDS:
        return "future_timestamp"
    if age > float(stale_after):
        return "stale"
    return None


def _redact_supervisor_details(details: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in details.items():
        if key in _SUPERVISOR_STRING_LIMITS:
            out[key] = redact_text(value, max_length=_SUPERVISOR_STRING_LIMITS[key])
        else:
            out[key] = value
    return out


def _redact_model_details(details: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "cooldown_seconds" in details:
        out["cooldown_seconds"] = details["cooldown_seconds"]
    if "models" in details:
        models: list[dict[str, Any]] = []
        for entry in details["models"]:
            safe = dict(entry)
            safe["model"] = redact_text(entry["model"], max_length=MAX_MODEL_STRING)
            safe["engine"] = redact_text(entry["engine"], max_length=MAX_ENGINE_STRING)
            if "last_error" in entry:
                safe["last_error"] = redact_text(entry["last_error"], max_length=160)
            models.append(safe)
        out["models"] = models
    return out


def _redact_details(component: str, details: Mapping[str, Any]) -> dict[str, Any]:
    if component == COMPONENT_SUPERVISOR:
        return _redact_supervisor_details(details)
    if component == COMPONENT_MODEL_RUNTIME:
        return _redact_model_details(details)
    return {}


# ---------------------------------------------------------------------------
# Bounded read-only reader
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RuntimeStatusRead:
    """Result of one bounded, read-only status observation."""

    component: str
    available: bool
    status: str
    detail: str
    source: str
    details: Mapping[str, Any]
    instance_id: str = ""
    updated_at: Optional[float] = None
    sequence: Optional[int] = None
    reason: str = ""
    candidate_count: int = 0

    def to_provider_value(self) -> dict[str, Any]:
        """Mapping accepted by ``snapshot._component_from_value``."""
        return {
            "status": self.status,
            "detail": self.detail,
            "source": self.source,
            "details": dict(self.details),
        }


def _is_reparse_or_link(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    if attributes & _REPARSE_POINT_FLAG:
        return True
    try:
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
    except OSError:
        return True
    return False


def _path_chain_has_reparse(parts: list[Path]) -> bool:
    for path in parts:
        try:
            os.lstat(path)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if _is_reparse_or_link(path):
            return True
    return False


def _read_bounded_bytes(path: Path) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        chunks: list[bytes] = []
        remaining = MAX_FILE_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(8192, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _unknown(
    component: str,
    reason: str,
    detail: str,
    *,
    candidate_count: int = 0,
) -> RuntimeStatusRead:
    return RuntimeStatusRead(
        component=component,
        available=False,
        status=STATUS_UNKNOWN,
        detail=redact_text(detail, max_length=240),
        source="runtime_status",
        details={},
        reason=reason,
        candidate_count=candidate_count,
    )


def _success(component: str, record: Mapping[str, Any]) -> RuntimeStatusRead:
    details = _redact_details(component, record["details"])
    status_value = record["status"]
    detail = "fresh runtime status record"
    if component == COMPONENT_MODEL_RUNTIME and not details.get("models"):
        status_value = STATUS_UNVERIFIED
        detail = "valid model_runtime record reports no observations (unverified)"
    return RuntimeStatusRead(
        component=component,
        available=True,
        status=status_value,
        detail=detail,
        source="runtime_status",
        details=details,
        instance_id=record["instance_id"],
        updated_at=float(record["updated_at"]),
        sequence=int(record["sequence"]),
        reason="",
        candidate_count=1,
    )


def read_component_status(
    component: str,
    *,
    root: Optional[str | Path] = None,
    now: Optional[float] = None,
) -> RuntimeStatusRead:
    """Read one component's status once, bounded and strictly read-only.

    Never creates, deletes, rewrites or polls anything.  Any missing,
    malformed, stale, ambiguous, oversized, reparse-point or unreadable state
    fails closed to ``UNKNOWN``.
    """
    if component not in COMPONENTS:
        return _unknown("", "unknown_component", "unknown runtime status component")
    if SOURCE_BY_COMPONENT.get(component) is None:
        # No publisher is authorized for recovery in v1.
        return _unknown(
            component,
            "no_publisher",
            "no runtime status publisher is authorized for recovery in v1",
        )
    if component == COMPONENT_RECOVERY:
        return _unknown(
            component,
            "no_publisher",
            "no runtime status publisher is authorized for recovery in v1",
        )

    timestamp = float(now) if now is not None else time.time()
    base = Path(root) if root is not None else get_config_dir()
    root_dir = base.joinpath(*STATUS_DIR_PARTS)
    directory = root_dir / component

    chain = [base / STATUS_DIR_PARTS[0], root_dir, directory]
    for path in chain:
        try:
            os.lstat(path)
        except FileNotFoundError:
            return _unknown(
                component,
                "missing",
                "runtime status directory is not present (status unknown)",
            )
        except OSError:
            return _unknown(
                component, "unreadable", "runtime status directory is unreadable"
            )
        if _is_reparse_or_link(path):
            return _unknown(
                component,
                "reparse_point",
                "runtime status directory is a reparse point/link (refused)",
            )

    try:
        directory_info = os.lstat(directory)
    except OSError:
        return _unknown(component, "unreadable", "runtime status directory unreadable")
    if not stat.S_ISDIR(directory_info.st_mode):
        return _unknown(
            component, "not_a_directory", "runtime status component path is not a directory"
        )

    try:
        entries: list[str] = []
        with os.scandir(directory) as scan:
            for entry in scan:
                entries.append(entry.name)
                if len(entries) > MAX_DIRECTORY_ENTRIES:
                    return _unknown(
                        component,
                        "directory_limit",
                        "runtime status directory exceeds the bounded entry limit",
                    )
    except PermissionError:
        return _unknown(
            component, "permission_denied", "runtime status directory permission denied"
        )
    except OSError:
        return _unknown(
            component, "unreadable", "runtime status directory could not be read"
        )

    candidates: list[tuple[str, Path, str]] = []
    for name in sorted(entries):
        if name.startswith(_TMP_PREFIX):
            continue  # temporary files are never records
        if not name.endswith(".json"):
            continue
        stem = name[: -len(".json")]
        try:
            canonical = _validate_canonical_uuid(stem)
        except StatusValidationError:
            candidates.append((name, directory / name, "invalid_filename"))
            continue
        candidates.append((name, directory / name, canonical))

    fresh: list[tuple[Path, dict[str, Any], int]] = []
    reasons: list[str] = []
    valid_candidate_count = 0
    for name, path, stem in candidates:
        if stem == "invalid_filename":
            reasons.append("invalid_filename")
            continue
        try:
            info = os.lstat(path)
        except OSError:
            reasons.append("unreadable")
            continue
        if _is_reparse_or_link(path):
            reasons.append("reparse_point")
            continue
        if not stat.S_ISREG(info.st_mode):
            reasons.append("not_a_regular_file")
            continue
        if info.st_size > MAX_FILE_BYTES:
            reasons.append("file_too_large")
            continue
        try:
            raw = _read_bounded_bytes(path)
        except PermissionError:
            reasons.append("permission_denied")
            continue
        except OSError:
            reasons.append("unreadable")
            continue
        if len(raw) > MAX_FILE_BYTES:
            reasons.append("file_too_large")
            continue
        try:
            record = parse_status_bytes(
                raw, component=component, expected_instance_id=stem
            )
        except StatusValidationError as exc:
            reasons.append(exc.reason)
            continue
        reason = freshness_reason(record, now=timestamp, component=component)
        if reason is not None:
            reasons.append(reason)
            continue
        valid_candidate_count += 1
        fresh.append((path, record, 0))

    if len(fresh) > 1:
        return _unknown(
            component,
            "ambiguous",
            f"{len(fresh)} fresh runtime status records found (ambiguous ownership; status unknown)",
            candidate_count=len(fresh),
        )
    if len(fresh) == 1:
        return _success(component, fresh[0][1])

    if reasons:
        # Report the most informative fail-closed reason without file content.
        priority = (
            "stale",
            "future_timestamp",
            "file_too_large",
            "depth_exceeded",
            "duplicate_key",
            "invalid_json",
            "unsupported_schema_version",
            "component_mismatch",
            "provenance_not_authorized",
            "reparse_point",
            "permission_denied",
        )
        chosen = next((item for item in priority if item in reasons), reasons[0])
        detail_map = {
            "stale": "runtime status record is stale (last-known values are historical; status unknown)",
            "future_timestamp": "runtime status record timestamp is in the future beyond tolerance (status unknown)",
            "file_too_large": "runtime status record exceeds the bounded size limit (status unknown)",
            "depth_exceeded": "runtime status record exceeds the bounded JSON depth limit (status unknown)",
            "duplicate_key": "runtime status record contains duplicate keys (status unknown)",
            "invalid_json": "runtime status record is not valid JSON (status unknown)",
            "unsupported_schema_version": "runtime status record schema version is unsupported (status unknown)",
            "component_mismatch": "runtime status record component does not match its directory (status unknown)",
            "provenance_not_authorized": "runtime status record provenance is not authorized (status unknown)",
            "reparse_point": "runtime status record is a reparse point/link (refused; status unknown)",
            "permission_denied": "runtime status record is not readable (status unknown)",
        }
        return _unknown(
            component,
            chosen,
            detail_map.get(chosen, "no valid fresh runtime status record (status unknown)"),
            candidate_count=len(candidates),
        )
    return _unknown(
        component,
        "missing_record",
        "no runtime status record is present (status unknown)",
        candidate_count=len(candidates),
    )


def read_all_runtime_status(
    *, root: Optional[str | Path] = None, now: Optional[float] = None
) -> dict[str, RuntimeStatusRead]:
    """Read all v1 components once on demand (no polling)."""
    return {
        component: read_component_status(component, root=root, now=now)
        for component in COMPONENTS
    }


def runtime_status_provider(
    component: str,
    *,
    root: Optional[str | Path] = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Read-only provider adapter returning a builder-compatible mapping."""
    return read_component_status(component, root=root, now=now).to_provider_value()


# ---------------------------------------------------------------------------
# Explicit-call atomic writer helper (no automatic publisher is wired)
# ---------------------------------------------------------------------------

_PROCESS_GUARD = threading.Lock()


@contextmanager
def _writer_lock(component: str, timeout_seconds: float = 1.0) -> Iterator[bool]:
    """Best-effort single-writer guard with a bounded acquisition timeout.

    In-process publication is serialized with a lock.  On Windows a named
    mutex scoped to the current logon session/component adds cross-process
    coordination.  Failure to acquire within the timeout yields ``False`` so
    the caller skips publication and leaves the previous snapshot intact.
    """
    if not _PROCESS_GUARD.acquire(timeout=timeout_seconds):
        yield False
        return
    mutex_handle: Any = None
    release_mutex: Any = None
    close_handle: Any = None
    try:
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CreateMutexW.restype = wintypes.HANDLE
                kernel32.CreateMutexW.argtypes = [
                    wintypes.LPVOID,
                    wintypes.BOOL,
                    wintypes.LPCWSTR,
                ]
                kernel32.WaitForSingleObject.argtypes = [
                    wintypes.HANDLE,
                    wintypes.DWORD,
                ]
                kernel32.WaitForSingleObject.restype = wintypes.DWORD
                kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
                kernel32.ReleaseMutex.restype = wintypes.BOOL
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                name = f"Local\\OpenJarvisRuntimeStatusV1-{component}"
                mutex_handle = kernel32.CreateMutexW(None, False, name)
                if not mutex_handle:
                    yield False
                    return
                wait = kernel32.WaitForSingleObject(
                    mutex_handle, max(0, int(timeout_seconds * 1000))
                )
                if wait not in (0x00000000, 0x00000080):
                    yield False
                    return
                release_mutex = kernel32.ReleaseMutex
                close_handle = kernel32.CloseHandle
            except Exception:  # noqa: BLE001 - platform helper unavailable
                mutex_handle = None
                release_mutex = None
                close_handle = None
        yield True
    finally:
        if mutex_handle and close_handle is not None:
            try:
                if release_mutex is not None:
                    release_mutex(mutex_handle)
                close_handle(mutex_handle)
            except Exception:  # noqa: BLE001 - never mask caller result
                pass
        _PROCESS_GUARD.release()


def _ensure_private_directory(path: Path) -> None:
    """Create a directory if missing with current-user-only permissions."""
    if path.exists():
        return
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        # Best-effort restrictive ACL for the current user only via icacls.
        try:
            import subprocess

            user = os.environ.get("USERNAME") or ""
            if user:
                subprocess.run(
                    [
                        "icacls",
                        str(path),
                        "/inheritance:r",
                        "/grant:r",
                        f"{user}:(OI)(CI)F",
                    ],
                    check=False,
                    capture_output=True,
                    timeout=5,
                )
        except Exception:  # noqa: BLE001 - explicit best-effort only
            pass


def encode_status_record(record: Mapping[str, Any]) -> bytes:
    """Validate and encode one record as compact UTF-8 JSON bytes."""
    validated = validate_status_record(record)
    return json.dumps(
        validated,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def publish_status_record(
    record: Mapping[str, Any],
    *,
    root: Optional[str | Path] = None,
    lock_timeout_seconds: float = 1.0,
) -> Optional[Path]:
    """Explicit-call atomic publication helper (not wired to any runtime).

    Writes a complete validated record to a same-directory ``.tmp-*`` file,
    fsyncs best effort, closes it, then atomically replaces
    ``<component>/<instance_id>.json``.  If the writer lock cannot be
    acquired or validation/replacement fails, the previous snapshot is left
    intact and ``None`` is returned (or the error propagates for invalid
    input).  No automatic publisher calls this function.
    """
    component = str(record.get("component", ""))
    if component not in COMPONENTS:
        raise StatusValidationError("invalid_component")
    if SOURCE_BY_COMPONENT.get(component) is None:
        raise StatusValidationError("provenance_not_authorized")
    payload = encode_status_record(record)
    if len(payload) > MAX_FILE_BYTES:
        raise StatusValidationError("file_too_large")
    validated = validate_status_record(record)
    instance_id = validated["instance_id"]
    pid = validated["pid"]

    base = Path(root) if root is not None else get_config_dir()
    root_dir = base.joinpath(*STATUS_DIR_PARTS)
    directory = root_dir / component
    for path in [base / STATUS_DIR_PARTS[0], root_dir, directory]:
        if path.exists() and _is_reparse_or_link(path):
            raise OSError("refusing to publish through a reparse point/link")

    with _writer_lock(component, timeout_seconds=lock_timeout_seconds) as acquired:
        if not acquired:
            return None
        _ensure_private_directory(base / STATUS_DIR_PARTS[0])
        _ensure_private_directory(root_dir)
        _ensure_private_directory(directory)
        final_path = directory / f"{instance_id}.json"
        if final_path.exists() and _is_reparse_or_link(final_path):
            raise OSError("refusing to replace a reparse point/link")
        random_part = uuid.uuid4().hex[:12]
        temp_path = directory / (
            f"{_TMP_PREFIX}{component}-{instance_id}-{pid}-{random_part}.json"
        )
        fd = os.open(
            str(temp_path),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            0o600,
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                try:
                    handle.flush()
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            os.replace(str(temp_path), str(final_path))
        except Exception:
            try:
                if temp_path.exists():
                    temp_path.unlink()
            except OSError:
                pass
            raise
        return final_path


__all__ = [
    "COMPONENTS",
    "COMPONENT_MODEL_RUNTIME",
    "COMPONENT_RECOVERY",
    "COMPONENT_SUPERVISOR",
    "FUTURE_SKEW_TOLERANCE_SECONDS",
    "MAX_DIRECTORY_ENTRIES",
    "MAX_FILE_BYTES",
    "MAX_JSON_DEPTH",
    "MAX_LIST_ITEMS",
    "MAX_STRING",
    "RuntimeStatusRead",
    "SOURCE_BY_COMPONENT",
    "STALE_AFTER_SECONDS",
    "STATUS_DEGRADED",
    "STATUS_FAILED",
    "STATUS_OPERATIONAL",
    "STATUS_SCHEMA_VERSION",
    "STATUS_STOPPED",
    "STATUS_UNKNOWN",
    "STATUS_UNVERIFIED",
    "STATUS_VALUES",
    "StatusValidationError",
    "component_directory",
    "encode_status_record",
    "freshness_reason",
    "parse_status_bytes",
    "publish_status_record",
    "read_all_runtime_status",
    "read_component_status",
    "runtime_status_provider",
    "status_root",
    "validate_status_record",
]
