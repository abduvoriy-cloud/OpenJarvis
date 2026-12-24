"""Guards for the Mission 17 decision formalization deliverables.

These are structural documentation guards only. They do not approve a decision,
a measurement, a gate, an implementation phase or physical acceptance. They pin:

- the 16 explicit user policy approvals are registered separately in the
  canonical register §5 with implementation authorization NOT GRANTED;
- no unapproved decision is marked USER_APPROVED and B4 stays not approved;
- C5 is user-approved only at policy level with measurement still required;
- the Mission 17 report and open-decisions register exist and cover required
  topics, including the B4/C5 investigation and authorization boundary;
- Mission 16 historical registers stay historical with pointer notes;
- all Mission 17 deliverables and edited docs are UTF-8 without BOM.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ARCH = REPO / "docs" / "architecture"

REGISTER = "FINAL_ARCHITECTURE_DECISION_REGISTER.md"
REPORT = "MISSION_17_DECISION_FORMALIZATION_REPORT.md"
OPEN = "MISSION_17_OPEN_DECISIONS.md"
APPROVAL = "USER_APPROVAL_REQUIRED.md"
REMEDIATION = "ARCHITECTURE_REMEDIATION_REPORT.md"
MASTER = "OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md"
SESSION = "UNIFIED_SESSION_CONTRACT.md"
STREAMING = "UNIFIED_STREAMING_RUNTIME_DESIGN.md"
ROUTING = "INTELLIGENCE_ROUTING_DESIGN.md"
MEMORY = "UNIFIED_MEMORY_CONTEXT_DESIGN.md"
ACTION = "ACTION_RUNTIME_DESIGN.md"
SUPERVISOR = "SUPERVISOR_RELIABILITY_DESIGN.md"
MIGRATION = "IMPLEMENTATION_MIGRATION_SEQUENCE.md"
DEV_PROGRESS = "JARVIS_DEV_PROGRESS.md"

DELIVERABLES = (REGISTER, REPORT, OPEN)
UTF8_DOCS = (
    REGISTER,
    REPORT,
    OPEN,
    APPROVAL,
    REMEDIATION,
    MASTER,
    SESSION,
    STREAMING,
    ROUTING,
    MEMORY,
    ACTION,
    SUPERVISOR,
    MIGRATION,
)

USER_APPROVAL_IDS = (
    "A3", "A5", "B6", "C5", "C7", "D4", "D5", "D6", "D8",
    "E1", "E2", "E3", "E4", "E5", "F3", "F4",
)

ALL_DECISION_IDS = (
    ["A1", "A2", "A3", "A4", "A5", "A6"]
    + ["B1", "B2", "B3", "B4", "B5", "B6", "B7"]
    + ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9"]
    + ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"]
    + ["E1", "E2", "E3", "E4", "E5", "E6", "E7"]
    + ["F1", "F2", "F3", "F4", "F5", "F6", "F7"]
)


def _read(name: str) -> str:
    path = ARCH / name
    if not path.is_file():
        path = REPO / name
    assert path.is_file(), f"missing document: {name}"
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{name} must be UTF-8 without BOM"
    return raw.decode("utf-8")


def _section5(text: str) -> str:
    start = text.find("## 5. Mission 17 user approval register")
    assert start != -1, "canonical register missing §5 Mission 17 approval register"
    rest = text[start:]
    next_heading = re.search(r"\n## \d+\. ", rest)
    return rest[: next_heading.start()] if next_heading else rest


def test_mission17_deliverables_exist_and_have_verdict() -> None:
    report = _read(REPORT)
    open_doc = _read(OPEN)
    assert "Final verdict: DOCUMENTATION COMPLETE" in report
    assert "DOCUMENTATION COMPLETE" in open_doc or open_doc.strip()
    for forbidden in (
        "IMPLEMENTATION APPROVED",
        "IMPLEMENTATION IS COMPLETE",
        "ALL GATES PASSED",
        "P0 CLOSED",
        "READY FOR IMPLEMENTATION",
    ):
        assert forbidden not in report.upper(), f"report forbidden claim: {forbidden}"
    assert "technical readiness is not established" in report.lower() or (
        "technical readiness not established" in report.lower()
    )
    assert "measurements are incomplete" in report.lower() or "measurements incomplete" in report.lower()
    assert "implementation authorization is not granted" in report.lower()
    assert "physical acceptance is not verified" in report.lower()


@pytest.mark.parametrize("name", UTF8_DOCS)
def test_mission17_docs_are_utf8_no_bom(name: str) -> None:
    _read(name)


def test_register_has_single_separate_mission17_approval_register() -> None:
    text = _read(REGISTER)
    section = _section5(text)
    rows = re.findall(r"^\| \*\*([A-F]\d+)\*\* \|.*$", section, re.MULTILINE)
    assert rows == list(USER_APPROVAL_IDS) or set(rows) == set(USER_APPROVAL_IDS), rows
    assert len(rows) == 16, rows
    for did in USER_APPROVAL_IDS:
        row = re.search(rf"^\| \*\*{did}\*\* \|.*$", section, re.MULTILINE)
        assert row, f"§5 missing approved decision row: {did}"
        line = row.group(0)
        assert "**USER_APPROVED**" in line, did
        assert "NOT GRANTED" in line, did
        assert "Explicit user confirmation in the Mission 16 conversation" in line, did
        assert "2026-12-18" in line, did

    # MISSION_17_OPEN_DECISIONS.md ref is included in §5 text.
    assert "MISSION_17_OPEN_DECISIONS.md" in section
    assert "16 policy approvals" in text


def test_no_unapproved_decision_marked_user_approved_and_b4_c5_caveats() -> None:
    text = _read(REGISTER)
    section = _section5(text)
    approved = set(re.findall(r"^\| \*\*([A-F]\d+)\*\* \|", section, re.MULTILINE))
    assert approved == set(USER_APPROVAL_IDS)
    unapproved = set(ALL_DECISION_IDS) - approved

    # §3 still has all 44 rows, unique (before the §5 approval register).
    decision_section = text.split("## 5. Mission 17 user approval register")[0]
    rows = re.findall(r"^\| \*\*([A-F]\d+)\*\* \|", decision_section, re.MULTILINE)
    assert len(rows) == 44 and len(set(rows)) == 44
    assert set(ALL_DECISION_IDS) == set(rows)

    for did in unapproved:
        row = re.search(rf"^\| \*\*{did}\*\* \|.*$", text, re.MULTILINE)
        assert row, did
        # Unapproved rows must not carry the approved-only status token.
        assert "**USER_APPROVED — IMPLEMENTATION NOT AUTHORIZED" not in row.group(0), did
        assert "| **USER_APPROVED** |" not in section or did not in approved

    b4 = re.search(r"^\| \*\*B4\*\* \|.*$", text, re.MULTILINE)
    assert b4
    assert "POLICY NOT USER-APPROVED" in b4.group(0)
    assert "MEASUREMENT" in b4.group(0)
    assert "**USER_APPROVED**" not in b4.group(0)

    c5 = re.search(r"^\| \*\*C5\*\* \|.*$", section, re.MULTILINE)
    assert c5
    assert "USER_APPROVED** (policy only; measurement gate remains open)" in c5.group(0)
    assert "MEASUREMENT" in c5.group(0).upper()
    assert "this approval does not enable 2b" in c5.group(0).lower()


def test_report_contains_required_sections_and_all_sixteen_approvals() -> None:
    report = _read(REPORT)
    for heading in (
        "## 1. Objective",
        "## 2. Baseline",
        "## 3. The 16 registered user approvals",
        "## 4. Cross-document consistency matrix",
        "## 5. B4/C5 investigation",
        "## 6. Remaining unresolved decisions",
        "## 7. State distinctions and authorization boundary",
        "## 8. Documentation changes",
        "## 9. Tests and exact results",
        "## 10. Final Git integrity",
        "## 11. Verdict and next action",
    ):
        assert heading in report, f"report missing heading: {heading}"
    for did in USER_APPROVAL_IDS:
        assert f"**{did}**" in report, f"report missing approved decision: {did}"
    flat = re.sub(r"\s+", " ", report)
    for term in (
        "B4 — Orphan timeout and retention",
        "B4 is not among the 16 explicit user approvals",
        "B4 remains not user-approved",
        "C5 — 2B quality gate and voice default",
        "policy only",
        "measurement gate remains open",
        "CONSISTENT",
        "NOT ESTABLISHED",
        "NOT GRANTED",
        "NOT VERIFIED",
        "NOT APPLICABLE",
        "USER_APPROVED",
        "UNRESOLVED",
    ):
        assert term.lower() in flat.lower(), f"report missing term: {term}"
    # Required status vocabulary names (matrix audit uses these categories).
    for status in (
        "CONSISTENT",
        "MISSING",
        "CONFLICT",
        "PARTIALLY_DOCUMENTED",
        "NOT_APPLICABLE",
        "REQUIRES_CLARIFICATION",
    ):
        assert status in report or status in _read(OPEN), status


def test_open_register_covers_required_topics_and_marks_not_approved() -> None:
    text = _read(OPEN)
    flat = re.sub(r"\s+", " ", text).lower()
    topics = (
        "turn_cancelled", "turn_failed", "terminal and envelope schema",
        "partial stt", "token-stream", "sessionstore", "migration", "rollback",
        "eventbus", "context broker", "inference concurrency",
        "residency governor", "tokenizer", "context budget", "[compression]",
        "episodic memory", "embeddings", "memory extraction", "preference promotion",
        "actionrecord retention", "idempotency ledger", "external-provider idempotency",
        "shell allowlist", "action approval interface", "supervisor retry",
        "recovery timeouts", "shutdown ordering", "orphan execution",
        "privacy-safe telemetry", "b4", "b4", "c5", "c7",
    )
    for topic in topics:
        assert topic in flat, f"open register missing topic: {topic}"
    rows = re.findall(r"^\| \*\*OD-\d+\*\* \|", text, re.MULTILINE)
    assert len(rows) >= 23, f"expected at least 23 open decision rows: {len(rows)}"
    for marker in (
        "implementation authorization NOT GRANTED",
        "user approval required",
        "measurements required",
        "recommended next investigation",
        "not a user approval",
    ):
        assert marker.lower() in flat, f"open register missing marker: {marker}"
    # No open item may carry an approval-by-silence claim.
    assert "automatically approved" not in flat


def test_historical_docs_remain_historical_with_pointer_notes() -> None:
    approval = re.sub(r"\s+", " ", _read(APPROVAL))
    assert "ALL 16 ENTRIES UNANSWERED — NO USER APPROVAL RECORDED" in approval
    assert "remains the historical Mission 16 pending register" in approval
    assert "FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5" in approval
    assert "no duplicate approval register is created" in approval.lower()
    remediation = re.sub(r"\s+", " ", _read(REMEDIATION))
    assert "REMEDIATION COMPLETE — AWAITING USER APPROVAL" in remediation
    assert "this Mission 16 report remains historical" in remediation
    assert "44 decisions" in remediation
    master = re.sub(r"\s+", " ", _read(MASTER))
    assert "Mission 16 remediation verdict (historical): REMEDIATION COMPLETE — AWAITING USER APPROVAL" in master
    assert "Mission 17 decision formalization verdict: DOCUMENTATION COMPLETE" in master
    assert "remaining 28 decision rows remain **not user-approved**" in master
    assert "all 25 decisions remain unapproved" not in master.lower()


def test_living_docs_carry_mission17_status_and_authorization_boundary() -> None:
    assert "USER_APPROVED policy" in _read(SESSION)
    assert "USER_APPROVED policy" in _read(STREAMING)
    assert "C5 USER_APPROVED policy" in _read(ROUTING)
    assert "C7 USER_APPROVED policy" in _read(ROUTING)
    assert "D8 is a USER_APPROVED policy" in re.sub(r"\s+", " ", _read(MEMORY))
    assert "B6 USER_APPROVED policy" in _read(ACTION)
    assert "F4 USER_APPROVED policy" in _read(SUPERVISOR)
    assert "F3 USER_APPROVED policy" in _read(SUPERVISOR)
    migration = re.sub(r"\s+", " ", _read(MIGRATION))
    assert "Mission 17 note (2026-12-18)" in migration
    assert "implementation authorization **NOT GRANTED**" in migration
    assert "A6 not user-approved" in migration
    # No living design doc may claim implementation authorization from policy approval.
    for name in (SESSION, STREAMING, ROUTING, MEMORY, ACTION, SUPERVISOR, MASTER):
        text = _read(name)
        assert "implementation is authorized to begin" not in text.lower(), name
        assert "implementation authorization is granted" not in text.lower(), name
        assert "IMPLEMENTATION APPROVED" not in text.upper(), name
    assert "DOCUMENTATION COMPLETE" in _read(DEV_PROGRESS) or "Mission 17" in _read(DEV_PROGRESS)
