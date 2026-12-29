"""Verifier health: evidence-based states, bounded and read-only.

The defect these prevent: a capability list that looks like a health check. A
registered verifier that raises, times out or keeps disagreeing is invisible
until the next call, so ``jarvis doctor`` must report *observed* outcomes and
must say ``UNKNOWN`` when there are none. It must also never turn a snapshot on
disk into proof: the file is user-writable, so malformed or forged records are
dropped per entry.
"""

from __future__ import annotations

import json
import time

import pytest

from openjarvis.core import verifier_health
from openjarvis.core.verifier_health import (
    DEFAULT_VERIFICATION_TIMEOUT,
    MAX_RECORDS_PER_VERIFIER,
    MIN_HEALTHY_SAMPLES,
    VerifierState,
    flush_verifier_health,
    record_verifier_outcome,
    reset_verifier_health,
    verifier_health_report,
)


def _row(verifier_id: str):
    return next(
        row for row in verifier_health_report() if row.verifier_id == verifier_id
    )


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


# -- Evidence rules ----------------------------------------------------------


def test_registration_alone_is_unknown(home):
    """A registered verifier with no observed run is never HEALTHY."""
    import openjarvis.tools  # noqa: F401 - triggers verifier registration

    row = _row("file_write.read_back")
    assert row.state == VerifierState.UNKNOWN
    assert row.samples == 0
    assert row.timeout == DEFAULT_VERIFICATION_TIMEOUT
    assert row.timeout_source == "default"


def test_one_verified_outcome_is_not_enough(home):
    import openjarvis.tools  # noqa: F401

    record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)
    record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.UNKNOWN
    assert row.verified == 2
    assert str(MIN_HEALTHY_SAMPLES) in row.detail


def test_enough_verified_outcomes_are_healthy(home):
    import openjarvis.tools  # noqa: F401

    for _ in range(MIN_HEALTHY_SAMPLES):
        record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.HEALTHY
    assert row.verified == MIN_HEALTHY_SAMPLES
    assert row.failed == 0


def test_an_error_is_failing(home):
    import openjarvis.tools  # noqa: F401

    record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)
    record_verifier_outcome("file_write.read_back", "error", timeout=30.0)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.FAILING
    assert row.errored == 1
    assert row.failed == 1


def test_a_mismatch_counts_as_failed(home):
    import openjarvis.tools  # noqa: F401

    record_verifier_outcome("file_write.read_back", "mismatch", timeout=30.0)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.FAILING
    assert row.mismatched == 1
    assert row.failed == 1


def test_a_timeout_is_its_own_state_and_reports_the_bound(home):
    import openjarvis.tools  # noqa: F401

    record_verifier_outcome("file_write.read_back", "timeout", timeout=0.05)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.TIMEOUT
    assert row.timed_out == 1
    assert row.failed == 1
    assert row.timeout == pytest.approx(0.05)
    assert row.timeout_source == "observed"
    assert "0.05s" in row.detail


def test_an_inline_timeout_is_reported_as_inline(home):
    import openjarvis.tools  # noqa: F401

    record_verifier_outcome("file_write.read_back", "verified", timeout=None)

    row = _row("file_write.read_back")
    assert row.timeout is None
    assert row.timeout_source == "observed"


def test_recovery_is_graded_by_the_latest_outcome(home):
    """An old timeout must not condemn a verifier that works now."""
    import openjarvis.tools  # noqa: F401

    record_verifier_outcome("file_write.read_back", "timeout", timeout=0.05)
    for _ in range(MIN_HEALTHY_SAMPLES):
        record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.HEALTHY
    assert row.timed_out == 1  # still visible, not hidden


def test_a_registration_gap_is_missing(home, monkeypatch):
    import openjarvis.tools
    from openjarvis.core.verification import _TRUSTED_BUILTIN_VERIFIERS
    from openjarvis.tools.file_write import FileWriteTool

    monkeypatch.delitem(_TRUSTED_BUILTIN_VERIFIERS, FileWriteTool)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.MISSING
    assert row.timeout is None
    assert row.timeout_source == "none"


# -- Bounded, non-blocking recording ----------------------------------------


def test_snapshot_writes_are_throttled(home, monkeypatch):
    """Recording must not rewrite the file on every tool call."""
    import openjarvis.tools  # noqa: F401

    calls = []
    monkeypatch.setattr(
        verifier_health,
        "_write_snapshot",
        lambda payload: calls.append(payload),
    )

    for _ in range(10):
        record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)

    assert len(calls) == 1, calls
    flush_verifier_health(force=True)
    assert len(calls) == 2


def test_recording_never_raises_when_the_home_is_unwritable(home, monkeypatch):
    import openjarvis.tools  # noqa: F401

    def boom(payload):
        raise OSError("read-only home")

    monkeypatch.setattr(verifier_health, "_write_snapshot", boom)

    record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)
    assert _row("file_write.read_back").verified == 1


def test_history_is_bounded(home):
    import openjarvis.tools  # noqa: F401

    for _ in range(MAX_RECORDS_PER_VERIFIER + 20):
        record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)

    assert len(verifier_health._records["file_write.read_back"]) == (
        MAX_RECORDS_PER_VERIFIER
    )


def test_unknown_outcomes_and_ids_are_ignored(home):
    import openjarvis.tools  # noqa: F401

    record_verifier_outcome("", "verified")
    record_verifier_outcome(None, "verified")
    record_verifier_outcome("file_write.read_back", "exploded")

    assert verifier_health._records == {}


# -- Cross-process snapshots -------------------------------------------------


def test_snapshot_round_trip_without_memory(home):
    import openjarvis.tools  # noqa: F401

    for _ in range(MIN_HEALTHY_SAMPLES):
        record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)
    flush_verifier_health(force=True)

    # Simulate a different process: drop in-memory history, keep the file.
    reset_verifier_health(remove_snapshots=False)

    row = _row("file_write.read_back")
    assert row.state == VerifierState.HEALTHY
    assert row.verified == MIN_HEALTHY_SAMPLES


def test_two_process_snapshots_are_merged(home):
    import openjarvis.tools  # noqa: F401

    directory = home / "verifier_health"
    directory.mkdir(parents=True)
    now = time.time()
    for pid in (111111, 222222):
        (directory / f"{pid}.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "pid": pid,
                    "verifiers": {
                        "file_write.read_back": [
                            {"t": now, "o": "verified", "timeout": 30.0},
                            {"t": now, "o": "verified", "timeout": 30.0},
                        ]
                    },
                }
            ),
            encoding="utf-8",
        )

    row = _row("file_write.read_back")
    assert row.verified == 4
    assert row.state == VerifierState.HEALTHY



def test_newer_low_pid_recovery_is_not_shadowed_by_old_high_pid_mismatch(home):
    """Merged history must be chronological, not pid-ordered.

    Filename order (pid numeric) previously decided which outcome counted
    as "latest": a newer verified outcome from a low-pid process was
    shadowed by an older mismatch from a high-pid process, so doctor kept
    reporting FAILING after the verifier had recovered.
    """
    import openjarvis.tools  # noqa: F401

    directory = home / "verifier_health"
    directory.mkdir(parents=True)
    now = time.time()
    # High pid, OLD mismatch.
    (directory / "999999.json").write_text(
        json.dumps({"version": 1, "pid": 999999, "verifiers": {
            "file_write.read_back": [{"t": now - 3600, "o": "mismatch", "timeout": 30.0}],
        }}),
        encoding="utf-8",
    )
    # Low pid, NEWER verified outcomes (recovery).
    (directory / "111111.json").write_text(
        json.dumps({"version": 1, "pid": 111111, "verifiers": {
            "file_write.read_back": [
                {"t": now - 60, "o": "verified", "timeout": 30.0},
                {"t": now - 30, "o": "verified", "timeout": 30.0},
                {"t": now, "o": "verified", "timeout": 30.0},
            ],
        }}),
        encoding="utf-8",
    )

    row = _row("file_write.read_back")
    assert row.state == VerifierState.HEALTHY
    assert row.verified == 3
    assert row.failed == 1

def test_malformed_and_forged_snapshots_are_ignored(home):
    import openjarvis.tools  # noqa: F401

    directory = home / "verifier_health"
    directory.mkdir(parents=True)
    now = time.time()
    (directory / "900001.json").write_text("{not json", encoding="utf-8")
    (directory / "900002.json").write_text(
        json.dumps(
            {
                "version": 1,
                "verifiers": {
                    "file_write.read_back": [
                        {"t": now, "o": "verified", "timeout": 30.0},
                        "not a record",
                        {"t": now + 10_000, "o": "verified", "timeout": 30.0},
                        {"t": -1, "o": "verified", "timeout": 30.0},
                        {"t": now, "o": "exploded", "timeout": 30.0},
                        {"t": now, "o": "verified", "timeout": "x"},
                    ],
                    "not-a-verifier": [{"t": now, "o": "verified"}],
                },
            }
        ),
        encoding="utf-8",
    )

    row = _row("file_write.read_back")
    # Two forged future/past entries and one unknown outcome are dropped; the
    # malformed timeout is sanitized to None rather than trusted as a bound.
    assert row.verified == 2
    assert row.state == VerifierState.UNKNOWN
    assert row.timeout is None


def test_old_records_fall_out_of_the_window(home):
    import openjarvis.tools  # noqa: F401

    directory = home / "verifier_health"
    directory.mkdir(parents=True)
    stale = time.time() - verifier_health.WINDOW_SECONDS - 60
    (directory / "900003.json").write_text(
        json.dumps(
            {
                "version": 1,
                "verifiers": {
                    "file_write.read_back": [
                        {"t": stale, "o": "verified", "timeout": 30.0}
                        for _ in range(5)
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    row = _row("file_write.read_back")
    assert row.samples == 0
    assert row.state == VerifierState.UNKNOWN


# -- Read-only ---------------------------------------------------------------


def test_reporting_never_creates_state(tmp_path, monkeypatch):
    """``jarvis doctor`` must not modify the user's home just by looking."""
    home = tmp_path / "fresh-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    import openjarvis.tools  # noqa: F401

    verifier_health_report()

    assert not (home / "verifier_health").exists()
