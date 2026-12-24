"""``jarvis doctor`` per-verifier health reporting.

Doctor is the operator's surface, so it must show each verifier separately, the
bound actually in force, and recent failure counts. The adversarial cases check
the two ways this could lie: calling an unobserved verifier healthy, and
writing to the user's home merely by looking.
"""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.cli.doctor_cmd import _check_verifier_health_rows
from openjarvis.core import verification
from openjarvis.core.verifier_health import (
    MIN_HEALTHY_SAMPLES,
    record_verifier_outcome,
)


def _verifier_rows(payload):
    return {
        row["name"]: row
        for row in payload
        if row["name"].startswith("Verifier: ")
    }


def test_one_row_per_registered_verifier(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    result = CliRunner().invoke(cli, ["doctor", "--json"])
    assert result.exit_code == 0, result.output

    rows = _verifier_rows(json.loads(result.output))
    supported = verification.supported_verifiable_tools()
    # Module reloads in other suites can create duplicate class identities with
    # the same (module, name) identity; the report collapses those by identity.
    assert len(rows) == len({(module, name) for module, name, _ in supported})
    for _module, _name, verifier_id in supported:
        assert f"Verifier: {verifier_id}" in rows


def test_unobserved_verifiers_are_unknown_never_healthy(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    result = CliRunner().invoke(cli, ["doctor", "--json"])
    payload = json.loads(result.output)

    rows = _verifier_rows(payload)
    assert rows
    for row in rows.values():
        assert row["message"].startswith("UNKNOWN")
        assert row["status"] == "warn"
        assert "timeout=30s (default)" in row["message"]
        assert "failed=0" in row["message"]


def test_recorded_successes_report_healthy(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    for _ in range(MIN_HEALTHY_SAMPLES):
        record_verifier_outcome("file_write.read_back", "verified", timeout=30.0)

    result = CliRunner().invoke(cli, ["doctor", "--json"])
    payload = json.loads(result.output)
    row = _verifier_rows(payload)["Verifier: file_write.read_back"]

    assert row["status"] == "ok"
    assert row["message"].startswith("HEALTHY")
    assert f"verified={MIN_HEALTHY_SAMPLES}" in row["message"]
    assert "timeout=30s (observed)" in row["message"]


def test_a_timeout_reports_failing_state_and_bound(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    record_verifier_outcome("file_write.read_back", "timeout", timeout=0.05)

    result = CliRunner().invoke(cli, ["doctor", "--json"])
    row = _verifier_rows(json.loads(result.output))["Verifier: file_write.read_back"]

    assert row["status"] == "fail"
    assert row["message"].startswith("TIMEOUT")
    assert "timeout=0.05s (observed)" in row["message"]
    assert "failed=1" in row["message"]


def test_doctor_reads_without_creating_state(tmp_path, monkeypatch):
    home = tmp_path / "fresh-home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))

    result = CliRunner().invoke(cli, ["doctor", "--json"])
    assert result.exit_code == 0
    assert not (home / "verifier_health").exists()


def test_a_registration_gap_is_reported_as_failing(monkeypatch):
    import openjarvis.tools
    from openjarvis.core.verification import _TRUSTED_BUILTIN_VERIFIERS
    from openjarvis.tools.file_write import FileWriteTool

    # A reloaded module can leave more than one class object for the same
    # identity; remove every one of them.
    doomed = [
        key
        for key in _TRUSTED_BUILTIN_VERIFIERS
        if (key.__module__, key.__name__)
        == (FileWriteTool.__module__, FileWriteTool.__name__)
    ]
    assert doomed
    for key in doomed:
        monkeypatch.delitem(_TRUSTED_BUILTIN_VERIFIERS, key)

    rows = {row.name: row for row in _check_verifier_health_rows()}
    missing = rows["Verifier: file_write.read_back"]
    assert missing.status == "fail"
    assert missing.message.startswith("MISSING")
    assert "timeout=n/a" in missing.message


def test_every_verifier_id_is_fully_visible_in_the_text_table(tmp_path, monkeypatch):
    """A row whose name is truncated cannot identify its verifier.

    ``reminder_create`` and ``reminder_cancel`` (and the other long ids) are
    indistinguishable if the table drops the id after ``Verifier:``, which is
    what happens when the name column wraps.
    """
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    result = CliRunner().invoke(cli, ["doctor"])
    assert result.exit_code == 0, result.output

    for _module, _name, verifier_id in verification.supported_verifiable_tools():
        row_name = f"Verifier: {verifier_id}"
        assert row_name in result.output, row_name


def test_health_rows_survive_an_unreadable_home(tmp_path, monkeypatch):
    """A home that cannot be resolved must warn, not crash the doctor."""
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        "openjarvis.core.paths.get_config_dir",
        lambda: (_ for _ in ()).throw(OSError("unreadable home")),
    )

    rows = _check_verifier_health_rows()
    assert rows
    assert all(row.status == "warn" for row in rows)
