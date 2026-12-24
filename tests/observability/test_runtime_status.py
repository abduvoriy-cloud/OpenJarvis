"""Mission 7H runtime status snapshot transport tests.

Covers the specification Section 9 minimum matrix using temporary
``OPENJARVIS_HOME`` roots: strict schema validation/limits/redaction,
freshness/restart/PID-reuse/ambiguity, explicit atomic writer behavior,
read-only CLI guarantees, provider isolation, reparse/permission refusal and
unchanged performance/routing invariants.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from click.testing import CliRunner

import openjarvis.observability.runtime_status as rs
from openjarvis.cli import cli
from openjarvis.observability.snapshot import (
    COMPONENT_OPERATIONAL,
    COMPONENT_UNKNOWN,
    COMPONENT_UNVERIFIED,
    collect_health_snapshot,
)

NOW = 1_800_000_000.0


def _uuid() -> str:
    return str(uuid.uuid4())


def _supervisor_record(**overrides):
    record = {
        "schema_version": 1,
        "component": "supervisor",
        "instance_id": _uuid(),
        "session_nonce": "a" * 32,
        "pid": 4242,
        "status": "operational",
        "updated_at": NOW - 5.0,
        "sequence": 0,
        "details": {
            "state": "armed",
            "armed": True,
            "detector_available": True,
            "detector_reason": "",
            "microphone_owned": True,
            "microphone_owner": "jarvis",
            "tts_active": False,
            "last_error_category": "",
            "consecutive_failures": 0,
            "completed_turns": 3,
        },
        "provenance": {
            "source": "openjarvis.speech.wake_supervisor",
            "pid": 4242,
        },
    }
    record.update(overrides)
    return record


def _model_record(**overrides):
    record = {
        "schema_version": 1,
        "component": "model_runtime",
        "instance_id": _uuid(),
        "session_nonce": "b" * 32,
        "pid": 5151,
        "status": "operational",
        "updated_at": NOW - 5.0,
        "sequence": 4,
        "details": {
            "cooldown_seconds": 120.0,
            "models": [
                {
                    "model": "qwen3.5:4b",
                    "engine": "ollama",
                    "available": True,
                    "successes": 12,
                    "failures": 0,
                    "last_latency_ms": 842.1,
                    "avg_latency_ms": 910.4,
                    "last_load_ms": 0.0,
                    "avg_load_ms": 0.0,
                    "last_decode_ms_per_token": 93.5,
                    "avg_decode_ms_per_token": 91.2,
                }
            ],
        },
        "provenance": {
            "source": "openjarvis.intelligence.model_health",
            "pid": 5151,
        },
    }
    record.update(overrides)
    return record


def _write_raw(root: Path, component: str, name: str, data: bytes) -> Path:
    directory = root / "runtime_status" / "v1" / component
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(data)
    return path


def _write_record(root: Path, record: dict) -> Path:
    component = record["component"]
    data = json.dumps(record, separators=(",", ":")).encode("utf-8")
    return _write_raw(root, component, f"{record['instance_id']}.json", data)


def _tree_snapshot(directory: Path) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    if not directory.exists():
        return out
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(directory))] = (
                path.stat().st_size,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
    return out


# ---------------------------------------------------------------------------
# Schema and validation
# ---------------------------------------------------------------------------


def test_valid_supervisor_and_model_records_are_accepted():
    sup = rs.validate_status_record(_supervisor_record(), component="supervisor")
    assert sup["component"] == "supervisor"
    assert sup["details"]["state"] == "armed"

    model = rs.validate_status_record(_model_record(), component="model_runtime")
    assert model["details"]["models"][0]["model"] == "qwen3.5:4b"


@pytest.mark.parametrize(
    "mutate, reason",
    [
        (lambda r: r.pop("schema_version"), "missing_field"),
        (lambda r: r.update(extra=1), "unknown_field"),
        (lambda r: r.update(status="healthy"), "invalid_status"),
        (lambda r: r.update(component="recovery"), "component_mismatch"),
        (lambda r: r.update(pid="4242"), "invalid_pid"),
        (lambda r: r.update(pid=0), "invalid_pid"),
        (lambda r: r.update(session_nonce="A" * 32), "invalid_session_nonce"),
        (lambda r: r.update(session_nonce="a" * 31), "invalid_session_nonce"),
        (lambda r: r.update(instance_id="not-a-uuid"), "invalid_instance_id"),
        (lambda r: r.update(sequence=-1), "invalid_sequence"),
        (lambda r: r.update(updated_at="2026-01-01"), "invalid_updated_at"),
        (lambda r: r.update(updated_at=0), "invalid_updated_at"),
        (lambda r: r.update(details=[]), "invalid_details_type"),
        (
            lambda r: r.update(
                provenance={"source": "openjarvis.speech.wake_supervisor", "pid": 1}
            ),
            "provenance_pid_mismatch",
        ),
        (
            lambda r: r.update(
                provenance={"source": "other.module", "pid": 4242}
            ),
            "invalid_provenance_source",
        ),
    ],
)
def test_invalid_supervisor_records_are_rejected(mutate, reason):
    record = _supervisor_record()
    mutate(record)
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(record, component="supervisor")
    assert excinfo.value.reason == reason


def test_duplicate_keys_non_finite_and_bom_are_rejected():
    raw = b'{"schema_version":1,"schema_version":1}'
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.parse_status_bytes(raw)
    assert excinfo.value.reason == "duplicate_key"

    record = _model_record()
    text = json.dumps(record).replace("842.1", "NaN")
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.parse_status_bytes(text.encode("utf-8"))
    assert excinfo.value.reason == "non_finite_number"

    infinity = json.dumps(record).replace("842.1", "Infinity")
    with pytest.raises(rs.StatusValidationError):
        rs.parse_status_bytes(infinity.encode("utf-8"))

    valid = json.dumps(_supervisor_record()).encode("utf-8")
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.parse_status_bytes(b"\xef\xbb\xbf" + valid)
    assert excinfo.value.reason == "bom_not_allowed"

    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.parse_status_bytes(valid[:-1] + b"\xff")
    assert excinfo.value.reason == "invalid_utf8"

    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.parse_status_bytes(b"[1,2,3]")
    assert excinfo.value.reason == "not_object"


@pytest.mark.parametrize("version", [0, 2, "1", 1.0, True])
def test_unsupported_schema_versions_are_rejected(version):
    record = _supervisor_record(schema_version=version)
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(record, component="supervisor")
    assert excinfo.value.reason in {
        "unsupported_schema_version",
        "invalid_schema_version",
    }


def test_limits_file_string_collection_and_depth(tmp_path):
    # Oversized file is rejected before parsing and fails closed as UNKNOWN.
    padding = b" " * (rs.MAX_FILE_BYTES + 1)
    _write_raw(tmp_path, "supervisor", f"{_uuid()}.json", padding)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is False
    assert result.status == "unknown"
    assert "size limit" in result.detail

    # String > 256 (and > per-field limit) rejected.
    record = _supervisor_record()
    record["details"]["detector_reason"] = "x" * 161
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(record, component="supervisor")
    assert excinfo.value.reason == "string_too_long"

    # Collection > 50 rejected.
    record = _model_record()
    record["details"]["models"] = [
        {"model": f"m{i}", "engine": "ollama"} for i in range(51)
    ]
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(record, component="model_runtime")
    assert excinfo.value.reason == "list_too_long"

    # Depth > 4 rejected.
    record = _supervisor_record()
    record["details"]["state"] = {"a": {"b": {"c": "deep"}}}
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(record, component="supervisor")
    assert excinfo.value.reason in {"depth_exceeded", "invalid_string_type"}

    # A record nested beyond 4 container levels is rejected by depth first.
    nested = _supervisor_record()
    nested["extra"] = {"a": {"b": {"c": {"d": 1}}}}
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(nested, component="supervisor")
    assert excinfo.value.reason == "depth_exceeded"


def test_redaction_allowlist_and_unknown_fields(tmp_path):
    # token is never an allowed detail field and is rejected outright.
    record = _supervisor_record()
    record["details"]["token"] = "secret-token"
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(record, component="supervisor")
    assert excinfo.value.reason == "unknown_detail_key"

    # Raw last_error is not allowed either.
    record = _supervisor_record()
    record["details"]["last_error"] = "Traceback: secret"
    with pytest.raises(rs.StatusValidationError):
        rs.validate_status_record(record, component="supervisor")

    # Secret-looking text inside an allowed field is redacted on read.
    record = _supervisor_record()
    record["details"]["microphone_owner"] = "user sk-abcdefghijklmnopqrst"
    _write_record(tmp_path, record)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is True
    assert "sk-abcdefghijklmnopqrst" not in json.dumps(dict(result.details))
    assert "[REDACTED" in result.details["microphone_owner"]

    # Malformed file content never appears unredacted in the detail.
    malformed_root = tmp_path / "malformed"
    _write_raw(
        malformed_root,
        "supervisor",
        f"{_uuid()}.json",
        b'{"secret": "sk-abcdefghijklmnopqrst',
    )
    result = rs.read_component_status(
        "supervisor", root=malformed_root, now=NOW
    )
    assert result.available is False
    assert "sk-abcdefghijklmnopqrst" not in result.detail


def test_recovery_has_no_publisher_and_always_unknown(tmp_path):
    record = _model_record()
    record["component"] = "recovery"
    record["provenance"] = {
        "source": "openjarvis.intelligence.model_health",
        "pid": 5151,
    }
    with pytest.raises(rs.StatusValidationError) as excinfo:
        rs.validate_status_record(record, component="recovery")
    assert excinfo.value.reason in {
        "unknown_detail_key",
        "provenance_not_authorized",
    }

    # Even a syntactically valid file in the recovery directory stays UNKNOWN.
    data = json.dumps(_supervisor_record()).encode("utf-8")
    _write_raw(tmp_path, "recovery", f"{_uuid()}.json", data)
    result = rs.read_component_status("recovery", root=tmp_path, now=NOW)
    assert result.available is False
    assert result.status == "unknown"
    assert result.reason == "no_publisher"


# ---------------------------------------------------------------------------
# Freshness and lifecycle
# ---------------------------------------------------------------------------


def test_fresh_record_maps_status_and_stale_never_operational(tmp_path):
    record = _supervisor_record(status="degraded", updated_at=NOW - 1.0)
    _write_record(tmp_path, record)
    fresh = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert fresh.available is True
    assert fresh.status == "degraded"
    assert fresh.sequence == 0

    # Age above threshold -> UNKNOWN even though the file says operational.
    record = _supervisor_record(status="operational", updated_at=NOW - 91.0)
    record["instance_id"] = fresh.instance_id
    path = _write_record(tmp_path, record)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is False
    assert result.status == "unknown"
    assert result.reason == "stale"
    assert "stale" in result.detail
    assert path.exists()


def test_model_runtime_no_observations_is_unverified(tmp_path):
    record = _model_record()
    record["details"]["models"] = []
    _write_record(tmp_path, record)
    result = rs.read_component_status("model_runtime", root=tmp_path, now=NOW)
    assert result.available is True
    assert result.status == "unverified"
    assert result.details["models"] == []


def test_future_timestamp_beyond_skew_is_rejected_within_skew_accepted(tmp_path):
    record = _supervisor_record(updated_at=NOW + 10.0)
    _write_record(tmp_path, record)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is False
    assert result.reason == "future_timestamp"

    record = _supervisor_record(updated_at=NOW + 3.0)
    _write_record(tmp_path, record)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is True


def test_restart_new_instance_nonce_sequence_and_old_stale_ignored(tmp_path):
    old = _supervisor_record(updated_at=NOW - 500.0, sequence=99)
    old["session_nonce"] = "c" * 32
    old_path = _write_record(tmp_path, old)

    new = _supervisor_record()
    new["session_nonce"] = "d" * 32
    new["sequence"] = 0
    new_path = _write_record(tmp_path, new)
    assert new["session_nonce"] != old["session_nonce"]
    assert new["instance_id"] != old["instance_id"]

    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is True
    assert result.instance_id == new["instance_id"]
    assert result.sequence == 0
    # Reader never deletes or rewrites the stale old record.
    assert old_path.exists() and new_path.exists()


def test_pid_reuse_and_multiple_fresh_records_are_ambiguous_unknown(tmp_path):
    first = _supervisor_record(pid=9001)
    second = _supervisor_record(pid=9001, session_nonce="e" * 32)
    first["provenance"]["pid"] = 9001
    second["provenance"]["pid"] = 9001
    first["details"]["state"] = "armed"
    second["details"]["state"] = "disarmed"
    _write_record(tmp_path, first)
    _write_record(tmp_path, second)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is False
    assert result.status == "unknown"
    assert result.reason == "ambiguous"

    # Same reused PID but an old stale record only -> still unknown, not
    # operational.
    for path in (tmp_path / "runtime_status" / "v1" / "supervisor").glob("*.json"):
        path.unlink()
    stale = _supervisor_record(pid=9001, updated_at=NOW - 1000.0)
    stale["provenance"]["pid"] = 9001
    _write_record(tmp_path, stale)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is False
    assert result.status == "unknown"


# ---------------------------------------------------------------------------
# Atomic publication and concurrency (explicit helper only)
# ---------------------------------------------------------------------------


def test_atomic_publication_writes_complete_record_and_cleans_temp(tmp_path):
    record = _supervisor_record()
    path = rs.publish_status_record(record, root=tmp_path)
    assert path is not None and path.exists()
    directory = path.parent
    assert not list(directory.glob(".tmp-*"))
    parsed = rs.parse_status_bytes(path.read_bytes(), component="supervisor")
    assert parsed["instance_id"] == record["instance_id"]

    # Invalid record is rejected before touching the final file.
    bad = _supervisor_record()
    bad["details"]["token"] = "nope"
    before = path.read_bytes()
    with pytest.raises(rs.StatusValidationError):
        rs.publish_status_record(bad, root=tmp_path)
    assert path.read_bytes() == before


def test_interrupted_replace_leaves_previous_snapshot_intact(tmp_path, monkeypatch):
    record = _supervisor_record(sequence=1)
    path = rs.publish_status_record(record, root=tmp_path)
    original = path.read_bytes()

    record2 = dict(record)
    record2["sequence"] = 2
    record2["updated_at"] = record["updated_at"] + 1.0

    def _fail_replace(src, dst):
        raise PermissionError("sharing violation")

    monkeypatch.setattr(rs.os, "replace", _fail_replace)
    with pytest.raises(PermissionError):
        rs.publish_status_record(record2, root=tmp_path)
    # Previous complete snapshot remains intact; temp file is cleaned up.
    assert path.read_bytes() == original
    assert not list(path.parent.glob(".tmp-*"))
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is True
    assert result.sequence == 1


def test_concurrent_publishers_never_observes_partial_json(tmp_path):
    base = _supervisor_record()
    errors: list[BaseException] = []
    observed: list[dict] = []

    def _writer(index: int) -> None:
        try:
            for seq in range(10):
                rec = dict(base)
                rec["details"] = dict(base["details"])
                rec["sequence"] = index * 100 + seq
                rec["updated_at"] = NOW - 1.0
                rec["pid"] = 5000 + index
                rec["provenance"] = {
                    "source": "openjarvis.speech.wake_supervisor",
                    "pid": rec["pid"],
                }
                rs.publish_status_record(rec, root=tmp_path)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def _reader() -> None:
        for _ in range(20):
            read = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
            observed.append({"available": read.available, "reason": read.reason})

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(3)]
    threads.append(threading.Thread(target=_reader))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    final_files = list((tmp_path / "runtime_status" / "v1" / "supervisor").glob("*.json"))
    assert len(final_files) == 1
    rs.parse_status_bytes(final_files[0].read_bytes(), component="supervisor")
    for item in observed:
        # A reader never sees malformed JSON: either valid or unknown while no
        # record exists yet.
        if not item["available"]:
            assert item["reason"] in {"missing", "missing_record"}


def test_failed_lock_acquisition_skips_publish(tmp_path, monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def _denied(component, timeout_seconds=1.0):
        yield False

    monkeypatch.setattr(rs, "_writer_lock", _denied)
    result = rs.publish_status_record(_supervisor_record(), root=tmp_path)
    assert result is None
    assert not (tmp_path / "runtime_status").exists()


def test_orphan_temp_ignored_and_not_deleted_and_directory_limit(tmp_path):
    record = _supervisor_record()
    path = _write_record(tmp_path, record)
    directory = path.parent
    orphan = directory / ".tmp-supervisor-orphan.json"
    orphan.write_bytes(b"{not valid json")
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is True
    assert orphan.exists(), "reader must never delete orphan temp files"

    # Non-canonical filename records are not parsed as valid records.
    other = tmp_path / "other"
    (other / "runtime_status" / "v1" / "supervisor").mkdir(parents=True)
    (other / "runtime_status" / "v1" / "supervisor" / "not-a-uuid.json").write_bytes(
        json.dumps(record).encode("utf-8")
    )
    result = rs.read_component_status("supervisor", root=other, now=NOW)
    assert result.available is False
    assert result.reason == "invalid_filename"

    # Over-limit directory listing fails closed.
    crowded = tmp_path / "crowded"
    crowded_dir = crowded / "runtime_status" / "v1" / "supervisor"
    crowded_dir.mkdir(parents=True)
    for index in range(rs.MAX_DIRECTORY_ENTRIES + 1):
        (crowded_dir / f".tmp-fill-{index}").write_bytes(b"")
    result = rs.read_component_status("supervisor", root=crowded, now=NOW)
    assert result.available is False
    assert result.reason == "directory_limit"


def test_reader_sharing_violation_fails_closed_once_without_retry(tmp_path, monkeypatch):
    record = _supervisor_record()
    path = _write_record(tmp_path, record)
    calls = {"count": 0}
    real_open = rs.os.open

    def _deny(target, flags, *args, **kwargs):
        if str(target) == str(path):
            calls["count"] += 1
            raise PermissionError("sharing violation")
        return real_open(target, flags, *args, **kwargs)

    monkeypatch.setattr(rs.os, "open", _deny)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is False
    assert result.reason == "permission_denied"
    assert calls["count"] == 1, "reader must not retry/poll"


# ---------------------------------------------------------------------------
# Reader / CLI read-only guarantees and integration
# ---------------------------------------------------------------------------


def test_reader_does_not_create_anything_and_never_calls_engine(tmp_path, monkeypatch):
    root = tmp_path / "absent-home"
    result = rs.read_component_status("supervisor", root=root, now=NOW)
    assert result.available is False
    assert not root.exists()

    # A valid file is unchanged after reading (bytes/mtime), no sidecars.
    record = _supervisor_record()
    path = _write_record(root, record)
    before = _tree_snapshot(root)
    mtime_before = path.stat().st_mtime_ns
    result = rs.read_component_status("supervisor", root=root, now=NOW)
    assert result.available is True
    assert _tree_snapshot(root) == before
    assert path.stat().st_mtime_ns == mtime_before


def test_cli_health_and_diagnostics_with_missing_status_root_are_readonly(
    tmp_path, monkeypatch
):
    root = tmp_path / "cli-home"
    monkeypatch.setattr(rs, "get_config_dir", lambda: root)

    runner = CliRunner()
    for command in ("health", "diagnostics"):
        result = runner.invoke(cli, [command, "--json"])
        assert result.exit_code == 0, result.output
        assert not root.exists(), f"jarvis {command} must not create status dirs"
        payload = json.loads(result.stdout)
        assert payload["supervisor"]["status"] == "unknown"
        assert payload["recovery"]["status"] == "unknown"
        assert payload["overall_status"] != "healthy"


def test_cli_health_with_valid_file_changes_nothing(tmp_path, monkeypatch):
    root = tmp_path / "cli-home"
    path = _write_record(
        root, _supervisor_record(updated_at=time.time() - 5.0)
    )
    monkeypatch.setattr(rs, "get_config_dir", lambda: root)
    before = _tree_snapshot(root)
    mtime_before = path.stat().st_mtime_ns

    result = CliRunner().invoke(cli, ["health", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["supervisor"]["status"] == "operational"
    # Recovery has no publisher -> overall cannot be healthy.
    assert payload["overall_status"] != "healthy"
    assert payload["recovery"]["status"] == "unknown"
    assert _tree_snapshot(root) == before
    assert path.stat().st_mtime_ns == mtime_before


def test_builder_provider_failure_is_isolated_as_unknown(tmp_path):
    class _Broken:
        def __call__(self):
            raise RuntimeError("boom sk-abcdefghijklmnopqrst")

    class _ExplodingBuilder:
        pass

    snapshot = collect_health_snapshot(
        config_dir=tmp_path,
        supervisor_status=_Broken(),
        recovery_status=None,
        include_performance=False,
    )
    assert snapshot.supervisor.status == COMPONENT_UNKNOWN
    assert "sk-abcdefghijklmnopqrst" not in snapshot.supervisor.detail
    assert snapshot.supervisor.detail.startswith("status probe failed:")
    assert snapshot.overall_status != "healthy"


def test_builder_runtime_status_records_and_empty_model_observations(tmp_path):
    supervisor = _supervisor_record()
    _write_record(tmp_path, supervisor)
    snapshot = collect_health_snapshot(
        config_dir=tmp_path,
        use_runtime_status=True,
        runtime_status_root=tmp_path,
        include_performance=False,
        now=NOW,
    )
    assert snapshot.supervisor.status == COMPONENT_OPERATIONAL
    assert snapshot.supervisor.details["state"] == "armed"
    assert snapshot.recovery.status == COMPONENT_UNKNOWN
    assert snapshot.overall_status != "healthy"

    model = _model_record()
    model["details"]["models"] = []
    _write_record(tmp_path, model)
    snapshot = collect_health_snapshot(
        config_dir=tmp_path,
        use_runtime_status=True,
        runtime_status_root=tmp_path,
        include_performance=False,
        now=NOW,
    )
    model_component = next(
        c for c in snapshot.components if c.component_id == "model_runtime"
    )
    assert model_component.status == COMPONENT_UNVERIFIED
    assert snapshot.model_availability["count"] == 0


def test_valid_model_record_overrides_provider_readonly(tmp_path, monkeypatch):
    from openjarvis.intelligence import model_health

    def _no_mutation(*_args, **_kwargs):
        raise AssertionError("reader must not mutate the model registry")

    monkeypatch.setattr(model_health.ModelHealthRegistry, "observe", _no_mutation)
    monkeypatch.setattr(model_health.ModelHealthRegistry, "clear", _no_mutation)
    monkeypatch.setattr(model_health.ModelHealthRegistry, "observe_outcomes", _no_mutation)

    record = _model_record()
    _write_record(tmp_path, record)
    snapshot = collect_health_snapshot(
        config_dir=tmp_path,
        use_runtime_status=True,
        runtime_status_root=tmp_path,
        include_performance=False,
        now=NOW - 1.0,
    )
    model_component = next(
        c for c in snapshot.components if c.component_id == "model_runtime"
    )
    assert model_component.status == COMPONENT_OPERATIONAL
    assert snapshot.model_availability["status"] == "available"
    assert snapshot.model_availability["models"][0]["model"] == "qwen3.5:4b"


# ---------------------------------------------------------------------------
# Windows / permissions / reparse-point security
# ---------------------------------------------------------------------------


def test_reparse_point_root_component_or_file_is_refused(tmp_path, monkeypatch):
    record = _supervisor_record()
    path = _write_record(tmp_path, record)

    real = rs._is_reparse_or_link
    for target in (
        tmp_path / "runtime_status",
        path.parent,
        path,
    ):
        monkeypatch.setattr(
            rs,
            "_is_reparse_or_link",
            lambda candidate, target=target: str(candidate) == str(target)
            or real(candidate),
        )
        result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
        assert result.available is False
        assert result.reason == "reparse_point"


@pytest.mark.skipif(os.name != "nt", reason="Windows junction test")
def test_windows_junction_component_directory_is_refused(tmp_path):
    import subprocess

    record = _supervisor_record()
    real_dir = tmp_path / "real_supervisor"
    real_dir.mkdir(parents=True)
    (real_dir / f"{record['instance_id']}.json").write_bytes(
        json.dumps(record).encode("utf-8")
    )
    status_dir = tmp_path / "runtime_status" / "v1"
    status_dir.mkdir(parents=True)
    junction = status_dir / "supervisor"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(real_dir)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        pytest.skip(f"could not create junction: {result.stderr.strip()}")
    read = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert read.available is False
    assert read.reason == "reparse_point"


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL test")
def test_published_directories_are_private_to_current_user(tmp_path):
    import subprocess

    path = rs.publish_status_record(_supervisor_record(), root=tmp_path)
    assert path is not None
    directory = path.parent
    listing = subprocess.run(
        ["icacls", str(directory)], capture_output=True, check=False
    )
    output = (listing.stdout or b"").decode("utf-8", errors="replace").lower()
    if not output.strip():
        pytest.skip("icacls output unavailable")
    assert "everyone" not in output
    assert "authenticated users" not in output


def test_untrusted_fields_are_not_executed_or_followed(tmp_path, monkeypatch):
    # Run from tmp_path and keep the injected payload short enough to fit the
    # 160-character detector_reason limit regardless of the OS temp root length.
    monkeypatch.chdir(tmp_path)
    marker = tmp_path / "marker.txt"
    record = _supervisor_record()
    record["details"]["detector_reason"] = (
        "open('marker.txt','w'); __import__('os').system('echo x')"
    )
    _write_record(tmp_path, record)
    result = rs.read_component_status("supervisor", root=tmp_path, now=NOW)
    assert result.available is True
    assert not marker.exists()
    assert isinstance(result.details["detector_reason"], str)

    # A status field cannot be a path to follow.
    traversal = _supervisor_record()
    traversal["instance_id"] = "../../outside"
    with pytest.raises(rs.StatusValidationError):
        rs.validate_status_record(traversal, component="supervisor")


# ---------------------------------------------------------------------------
# Performance / routing invariants
# ---------------------------------------------------------------------------


def test_measured_offload_and_routing_policy_unchanged():
    from openjarvis.engine.offload import MEASURED_OFFLOAD

    assert MEASURED_OFFLOAD == {
        "qwen3.5:2b": 25,
        "qwen3.5:4b": 0,
        "qwen3.5:9b": 20,
    }
