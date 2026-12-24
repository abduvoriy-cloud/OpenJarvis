"""Guards for the Mission 15 architecture readiness-gate deliverables.

These are structural documentation guards only. They do not approve a gate,
a decision, an implementation phase or physical acceptance.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ARCH = REPO / "docs" / "architecture"

GATE_DOC = "ARCHITECTURE_READINESS_GATE.md"
DECISION_DOC = "IMPLEMENTATION_DECISION_REGISTER.md"
SEQUENCE_DOC = "IMPLEMENTATION_MIGRATION_SEQUENCE.md"
DOCS = (GATE_DOC, DECISION_DOC, SEQUENCE_DOC)


def _read(name: str) -> str:
    path = ARCH / name
    assert path.is_file(), f"missing Mission 15 deliverable: {path}"
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{name} must be UTF-8 without BOM"
    return raw.decode("utf-8")


@pytest.mark.parametrize("name", DOCS)
def test_deliverable_exists_utf8_no_bom(name: str) -> None:
    _read(name)


def test_readiness_gate_status_sections_and_verdict() -> None:
    text = _read(GATE_DOC)
    headings = set(re.findall(r"^#{2,3}\s+(.+?)\s*$", text, re.MULTILINE))
    for section in (
        "Executive verdict",
        "Audit scope, baseline and method",
        "Document inventory",
        "Cross-document traceability matrix",
        "Verified conflicts and ambiguities",
        "Critical decisions A-F summary",
        "Hardware and language realism",
        "Complexity and reuse audit",
        "Migration dependency graph",
        "Readiness gates",
        "Blockers and required next action",
        "Standing constraints preserved",
    ):
        assert any(section.lower() in h.lower() for h in headings), (
            f"{GATE_DOC}: missing required section: {section}"
        )
    assert "NOT READY FOR IMPLEMENTATION" in text
    assert "READINESS AUDIT COMPLETE" in text
    assert "MISSION 9C" not in text  # no fabricated 9c document
    assert "Mission 9c" in text and "ABSENT" in text


def test_readiness_gate_traceability_matrix_has_25_classified_items() -> None:
    text = _read(GATE_DOC)
    ids = {int(n) for n in re.findall(r"^\| T(\d{2}) \|", text, re.MULTILINE)}
    assert ids == set(range(1, 26)), f"traceability matrix must have T01-T25, got {sorted(ids)}"
    for classification in (
        "CONSISTENT",
        "PARTIALLY CONSISTENT",
        "CONFLICT",
        "MISSING",
        "REQUIRES MEASUREMENT",
        "REQUIRES USER DECISION",
    ):
        assert classification in text, f"missing classification: {classification}"
    assert "Authoritative doc(s)" in text
    assert "Required interface / invariant" in text
    assert "Owning component" in text
    assert "Acceptance tests (later)" in text


def test_readiness_gate_has_all_six_gates_all_not_passed() -> None:
    text = _read(GATE_DOC)
    for gate in range(6):
        assert f"GATE {gate}" in text, f"missing GATE {gate}"
    for column in (
        "Required evidence",
        "Pass criteria",
        "Fail criteria",
        "Responsible component",
        "Physical user participation",
        "Status (Mission 15)",
    ):
        assert column in text, f"gate table missing column: {column}"
    assert text.count("**NOT PASSED**") == 6
    assert "No gate is passed in Mission 15" in text


def test_readiness_gate_p0_physical_and_standing_state_accurate() -> None:
    text = _read(GATE_DOC)
    for term in (
        "Mission 9a",
        "2.0-55",
        "2.0-56",
        "YELLOW",
        "P0 not closed",
        "P0 is not closed",
        "NOT READY",
        "[compression]",
        "OPEN",
        "MEASURED_OFFLOAD",
        "2B=25",
        "4B=0",
        "9B=20",
        "no physical mic/speaker/wake acceptance is claimed",
    ):
        assert term.lower() in text.lower(), f"missing standing-state evidence: {term}"
    assert "No P0 closure" in text
    assert "Uzbek" in text and "No local evidence supports Uzbek speech support" in text
    assert "Kokoro" in text
    assert "used from synthetic" not in text.lower()


def test_readiness_gate_verified_conflicts_present() -> None:
    text = _read(GATE_DOC)
    for conflict in range(1, 14):
        assert f"C-{conflict:02d}" in text, f"missing conflict C-{conflict:02d}"
    for term in (
        "speech/_wake_supervisor.py",
        "speech/_assistant_loop.py",
        "TURN_CANCELLED",
        "TURN_FAILED",
        "openjarvis.sessions.store",
        "SessionStore",
        "Context Broker",
        "orphan_hard_timeout",
        "enforce_tool_confirmation",
        "Mission 16",
    ):
        assert term in text, f"missing verified-conflict evidence: {term}"


def test_decision_register_has_all_decisions_and_open_status() -> None:
    text = _read(DECISION_DOC)
    assert "NO CRITICAL DECISION APPROVED" in text
    assert "Implementation is not authorized" in text
    for heading in (
        "Decision A",
        "Decision B",
        "Decision C",
        "Decision D",
        "Decision E",
        "Decision F",
        "Approval record template",
    ):
        assert heading in text, f"missing decision section: {heading}"
    decision_ids = (
        ["A1", "A2", "A3", "A4", "A5", "A6"]
        + ["B1", "B2", "B3", "B4", "B5", "B6", "B7"]
        + ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9"]
        + ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"]
        + ["E1", "E2", "E3", "E4", "E5", "E6", "E7"]
        + ["F1", "F2", "F3", "F4", "F5", "F6", "F7"]
    )
    for did in decision_ids:
        assert f"**{did}**" in text, f"missing decision row: {did}"
    for status in (
        "TECHNICALLY RESOLVABLE - PENDING OWNER SIGN-OFF",
        "MEASUREMENT REQUIRED",
        "USER APPROVAL REQUIRED",
        "USER APPROVAL REQUIRED + MEASUREMENT REQUIRED",
    ):
        assert status in text, f"missing decision status: {status}"
    assert "Voice" in text and "recognized voice phrase" in text
    assert "never auto-reapproved" not in text  # no accidental approval language
    assert "high-impact" in text.lower()
    assert "external idempotency" in text.lower()
    assert "plan approval" in text.lower() or "Plan approval" in text
    assert "MEASURED_OFFLOAD" in text
    assert "2B=25, 4B=0, 9B=20" in text
    assert "APPROVED | 0" not in text  # summary table does not claim approvals
    # No row may carry the terminal APPROVED status as a chosen decision.
    assert "| **APPROVED** |" not in text


def test_migration_sequence_has_phases_and_required_fields() -> None:
    text = _read(SEQUENCE_DOC)
    assert "NOT APPROVED - NO IMPLEMENTATION STARTED" in text
    assert "dependency-derived" in text.lower()
    phases = ["M0A", "M0B", "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9"]
    for phase in phases:
        match = re.search(rf"^### {re.escape(phase)} - .*$", text, re.MULTILINE)
        assert match, f"missing migration phase: {phase}"
        start = match.start()
        next_heading = re.search(r"^#{2,3} ", text[match.end():], re.MULTILINE)
        end = match.end() + next_heading.start() if next_heading else len(text)
        block = text[start:end].lower()
        for field in (
            "dependencies",
            "affected components",
            "compatibility",
            "interface changes",
            "data migration",
            "tests",
            "rollback",
            "resource impact",
            "failure conditions",
            "acceptance/gate",
        ):
            assert field in block, f"phase {phase} missing field: {field}"
    assert "phase overview" in text.lower()
    assert "critical path" in text.lower()
    assert "parallelizable" in text.lower()
    assert "kill criteria" in text.lower()


def test_migration_sequence_dependencies_are_not_numerical_order_only() -> None:
    text = _read(SEQUENCE_DOC)
    # Dependency wording must be explicit in the overview table.
    assert "| Phase | Depends on |" in text
    for phase in ("M0A", "M0B", "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9"):
        assert re.search(rf"^\| \*\*{phase}\*\* ", text, re.MULTILINE), (
            f"phase {phase} missing from overview table"
        )
    assert "M0B" in text and "M5" in text and "M9" in text
    assert "M0B (user physical baseline)" in text


def test_migration_sequence_standing_constraints_and_gates() -> None:
    text = _read(SEQUENCE_DOC)
    for term in (
        "MEASURED_OFFLOAD",
        "2B=25/4B=0/9B=20",
        "no STT/TTS/wake/audio/language default change",
        "no cloud/paid dependencies",
        "GATE 0",
        "GATE 1",
        "GATE 2",
        "GATE 3",
        "GATE 4",
        "GATE 5",
        "not passed",
        "Mission 16",
    ):
        assert term.lower() in text.lower(), f"migration doc missing constraint: {term}"


def test_no_implementation_complete_claims_in_deliverables() -> None:
    for name in DOCS:
        text = _read(name)
        assert not re.search(r"(?<!NOT )\bREADY FOR IMPLEMENTATION\b", text), (
            f"{name}: must not claim READY FOR IMPLEMENTATION"
        )
        for forbidden in (
            "IMPLEMENTATION COMPLETE",
            "IMPLEMENTATION APPROVED",
            "IMPLEMENTATION STARTED:",
            "P0 CLOSED",
            "ALL GATES PASSED",
        ):
            assert forbidden not in text.upper(), f"{name}: forbidden claim: {forbidden}"


@pytest.mark.parametrize("name", DOCS)
def test_cited_repository_paths_exist(name: str) -> None:
    text = _read(name)
    paths = set(
        re.findall(
            r"`((?:src|docs|tests)/[A-Za-z0-9_./-]+\.(?:py|md))",
            text,
        )
    )
    assert paths, f"{name}: expected cited repository paths"
    missing = sorted(path for path in paths if not (REPO / path).exists())
    assert not missing, f"{name}: cites non-existent files: {missing}"
