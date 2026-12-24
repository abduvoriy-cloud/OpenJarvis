"""``jarvis doctor`` must report which tools can actually prove their effect.

The check is derived from the executor's own trust registry, so the report
cannot drift from reality. These cases pin the happy path, the JSON surface, and
the two fail-closed branches (empty registry, recorded registration problems).
"""

from __future__ import annotations

import json

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.cli.doctor_cmd import _check_verification_capability
from openjarvis.core import verification


def test_reports_the_registered_verifiers():
    result = _check_verification_capability()

    supported = verification.supported_verifiable_tools()
    assert supported, "no trusted verifier registered in this environment"
    assert result.status == "ok"
    assert f"{len(supported)} tools" in result.message

    details = result.details or ""
    for _module, _name, verifier_id in supported:
        assert verifier_id in details


def test_doctor_json_includes_the_capability_row():
    result = CliRunner().invoke(cli, ["doctor", "--json"])
    assert result.exit_code == 0, result.output

    rows = {row["name"]: row for row in json.loads(result.output)}
    assert "Tool verification" in rows
    row = rows["Tool verification"]
    assert row["status"] == "ok"
    assert "can prove their effect" in row["message"]


def test_an_empty_registry_fails_closed(monkeypatch):
    monkeypatch.setattr(
        verification, "supported_verifiable_tools", lambda: ()
    )

    result = _check_verification_capability()

    assert result.status == "fail"
    assert "No trusted verifier" in result.message


def test_recorded_registration_problems_are_a_warning(monkeypatch):
    monkeypatch.setattr(
        verification,
        "verifier_registration_problems",
        lambda: ("kg_add_entity: module not imported",),
    )

    result = _check_verification_capability()

    assert result.status == "warn"
    assert "registration problem" in result.message
    assert "kg_add_entity" in (result.details or "")
