"""Guards for the Mission 16 architecture remediation deliverables.

These are structural documentation guards only. They do not approve a decision,
a gate, an implementation phase or physical acceptance. They pin:

- every C-01..C-13 conflict has a disposition in the remediation report;
- no fabricated user approval or measurement is recorded;
- one authoritative shared-contract definition exists (master plan §3.1);
- every Mission 9a physical requirement is visible in the checklist;
- implementation stays blocked while approval/measurement/physical blockers
  remain;
- migration dependencies and rollback are explicit;
- all Mission 16 deliverables and edited design docs are UTF-8 without BOM.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ARCH = REPO / "docs" / "architecture"
MISSION16_TESTS = Path(__file__).resolve()

REPORT = "ARCHITECTURE_REMEDIATION_REPORT.md"
DECISION = "FINAL_ARCHITECTURE_DECISION_REGISTER.md"
APPROVAL = "USER_APPROVAL_REQUIRED.md"
PHYSICAL = "PHYSICAL_ACCEPTANCE_CHECKLIST.md"
DELIVERABLES = (REPORT, DECISION, APPROVAL, PHYSICAL)

MASTER = "OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md"
SESSION = "UNIFIED_SESSION_CONTRACT.md"
STREAMING = "UNIFIED_STREAMING_RUNTIME_DESIGN.md"
MEMORY = "UNIFIED_MEMORY_CONTEXT_DESIGN.md"
ACTION = "ACTION_RUNTIME_DESIGN.md"
SUPERVISOR = "SUPERVISOR_RELIABILITY_DESIGN.md"

EDITED_DESIGN_DOCS = (MASTER, SESSION, STREAMING, MEMORY, ACTION, SUPERVISOR)

ALL_DECISION_IDS = (
    ["A1", "A2", "A3", "A4", "A5", "A6"]
    + ["B1", "B2", "B3", "B4", "B5", "B6", "B7"]
    + ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9"]
    + ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"]
    + ["E1", "E2", "E3", "E4", "E5", "E6", "E7"]
    + ["F1", "F2", "F3", "F4", "F5", "F6", "F7"]
)
TECHNICALLY_RESOLVED_IDS = (
    "A1", "A2", "A4", "A6", "B1", "B2", "B4", "B7", "C2", "C3", "C6", "C9",
    "D1", "D3", "D7", "E6", "E7", "F1", "F2", "F5", "F6", "F7",
)
MEASUREMENT_IDS = ("B3", "B4", "B5", "C1", "C4", "C5", "C8", "D2")
USER_APPROVAL_IDS = (
    "A3", "A5", "B6", "C5", "C7", "D4", "D5", "D6", "D8",
    "E1", "E2", "E3", "E4", "E5", "F3", "F4",
)


def _read(name: str) -> str:
    path = ARCH / name
    assert path.is_file(), f"missing Mission 16 document: {path}"
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{name} must be UTF-8 without BOM"
    return raw.decode("utf-8")


def _row(text: str, decision_id: str) -> str:
    match = re.search(
        rf"^\| \*\*{re.escape(decision_id)}\*\* \|.*$", text, re.MULTILINE
    )
    assert match, f"missing decision row: {decision_id}"
    return match.group(0)


@pytest.mark.parametrize("name", DELIVERABLES)
def test_deliverables_exist_utf8_no_bom_and_no_forbidden_claims(name: str) -> None:
    text = _read(name)
    assert text.strip(), f"{name}: empty document"
    upper = text.upper()
    for forbidden in (
        "IMPLEMENTATION COMPLETE",
        "IMPLEMENTATION APPROVED",
        "ALL GATES PASSED",
        "P0 CLOSED",
        "READY FOR IMPLEMENTATION",
    ):
        assert forbidden not in upper, f"{name}: forbidden claim: {forbidden}"
    assert "| **APPROVED** |" not in text, f"{name}: must not mark a row APPROVED"
    assert "APPROVED | 0" not in text


@pytest.mark.parametrize("name", EDITED_DESIGN_DOCS)
def test_edited_design_docs_utf8_no_bom(name: str) -> None:
    _read(name)


def test_report_has_all_eleven_required_parts() -> None:
    text = _read(REPORT)
    assert "REMEDIATION COMPLETE — AWAITING USER APPROVAL" in text
    headings = re.findall(r"^## (\d+)\. (.+?)$", text, re.MULTILINE)
    numbers = [int(n) for n, _ in headings]
    assert numbers == list(range(1, 12)), f"expected 11 numbered sections: {headings}"
    joined = " ".join(title.lower() for _, title in headings)
    for expected in (
        "git status",
        "conflicts resolved",
        "conflicts still open",
        "decisions technically finalized",
        "decisions awaiting measurements",
        "decisions awaiting user approval",
        "physical acceptance checklist",
        "documents changed",
        "tests and exact results",
        "remaining blockers",
        "exact next action",
    ):
        assert expected in joined, f"report missing required part: {expected}"
    assert "initial" in headings[0][1].lower() and "final" in headings[0][1].lower()
    assert "TO BE FILLED" not in text, "report still contains a placeholder"


def test_every_conflict_c01_to_c13_has_a_disposition() -> None:
    text = _read(REPORT)
    for number in range(1, 14):
        cid = f"C-{number:02d}"
        assert re.search(rf"^\| \*\*{cid}\*\* \| .+ \| .+ \| .+ \|", text, re.MULTILINE), (
            f"report missing C conflict disposition row: {cid}"
        )
    assert "Conflicts resolved (C-01–C-13)" in text
    assert "Conflicts still open" in text
    # Truthful evidence gaps must stay recorded, not fabricated.
    for term in (
        "ABSENT",
        "YELLOW — NOT READY",
        "2.0-55",
        "2.0-56",
        "All items are **PENDING",
        "No C-item is silently approved, measured",
        "GATE 0–5 remain **NOT PASSED**",
    ):
        assert term in text, f"report missing truthful blocker/evidence term: {term}"
    assert "Mission 9c architecture review documents are ABSENT" in text


def test_decision_register_covers_all_decisions_without_approval() -> None:
    text = _read(DECISION)
    assert "no user approval recorded" in text.lower()
    assert "Implementation is not authorized" in text
    for did in ALL_DECISION_IDS:
        _row(text, did)
    for did in TECHNICALLY_RESOLVED_IDS:
        assert "PROPOSED FINAL" in _row(text, did), f"{did} should be proposed final"
    assert "| **APPROVED** |" not in text
    for status in (
        "AWAITING USER APPROVAL — NOT APPROVED",
        "MEASUREMENT REQUIRED — VALUE UNRESOLVED",
        "MEASUREMENT REQUIRED + USER APPROVAL — NOT APPROVED",
    ):
        assert status in text, f"decision register missing status: {status}"
    for did in MEASUREMENT_IDS:
        row = _row(text, did)
        assert "MEASUREMENT" in row, f"{did} must remain measurement-dependent"
    for did in USER_APPROVAL_IDS:
        row = _row(text, did)
        assert "USER APPROVAL" in row, f"{did} must remain user-approval dependent"
        assert "AWAITING USER APPROVAL" in row or "NOT APPROVED" in row
        assert "NOT APPROVED" in row
    assert "MEASURED_OFFLOAD" in text
    assert "2B=25, 4B=0, 9B=20" in text
    assert "Voice loop remains **YELLOW — NOT READY**" in text
    assert "`[compression]`" in text and "OPEN" in text


def test_measurement_protocols_are_defined_without_invented_values() -> None:
    raw = _read(DECISION)
    flat = re.sub(r"\s+", " ", raw)
    for entry in (
        "B3 — Fence latency",
        "B4 — Orphan timeout and retention",
        "B5 — Deadlines and cleanup grace",
        "C1 — Inference concurrency",
        "C4 — Swap and headroom thresholds",
        "C5 — 2B quality gate and voice baseline",
        "C8 — Overload queue thresholds",
        "D2 — Tokenizer and context budget",
        "C-12 — Uzbek/mixed-language validation",
        "C-13 — Routing/quality measurement set",
    ):
        assert entry in flat, f"decision register missing protocol: {entry}"
    for term in (
        "none was executed in Mission 16",
        "no numeric default is invented",
        "values unresolved",
        "unresolved",
        "unresolved `orphan_hard_timeout` and retention",
    ):
        assert term.lower() in flat.lower(), f"protocol guard missing: {term}"
    assert "No row is approved in Mission 16" in flat
    # No fabricated measurement claim: the register must not claim a result date
    # or assert a measured value for unresolved thresholds.
    assert "measured on" not in flat.lower()


def test_approval_register_has_all_sixteen_entries_with_required_fields() -> None:
    text = _read(APPROVAL)
    assert "ALL 16 ENTRIES UNANSWERED — NO USER APPROVAL RECORDED" in text
    entries = re.findall(r"^### (\d+)\. ([A-F]\d) — ", text, re.MULTILINE)
    assert [int(n) for n, _ in entries] == list(range(1, 17)), entries
    assert {did for _, did in entries} == set(USER_APPROVAL_IDS), entries
    for did in USER_APPROVAL_IDS:
        match = re.search(rf"^### \d+\. {did} — .*$", text, re.MULTILINE)
        assert match, f"approval register missing entry: {did}"
        next_heading = re.search(
            r"^### \d+\. |^## ", text[match.end() + 1:], re.MULTILINE
        )
        end = match.end() + 1 + next_heading.start() if next_heading else len(text)
        block = text[match.start():end]
        for field in (
            "**Exact decision:**",
            "**Recommended option:**",
            "**Alternatives:**",
            "**Advantages/risks:**",
            "**Impact:**",
            "**Reversibility:**",
            "**Consequence if pending:**",
        ):
            assert field in block, f"approval entry {did} missing field: {field}"
    assert text.count("**PENDING — NOT APPROVED**") >= len(USER_APPROVAL_IDS)
    assert "No entry above is approved" in text
    assert "| APPROVED |" not in text


def test_physical_checklist_has_every_mission9a_requirement() -> None:
    text = re.sub(r"\s+", " ", _read(PHYSICAL))
    assert "ALL ITEMS PENDING — NOT RUN IN MISSION 16" in text
    for item in (
        "Wake calibration",
        "Six wake trials",
        "Four STT phrases",
        "Physical voice-turn baseline",
        "Wake/STT acceptance",
        "Barge-in and audio contention",
        "Playback quality",
        "STT candidate comparison",
        "Optional repeated 4B GPU measurement",
    ):
        assert item.lower() in text.lower(), f"checklist missing item: {item}"
    for term in (
        "2.0-55",
        "2.0-56",
        "Hey Jarvis",
        "Jarvis",
        "What is the capital of France?",
        "And what is the capital of Germany?",
        "Hey Jarvis, what is the capital of France?",
        "Stop talking",
        "voice_calibrate.py",
        "voice_calib",
        "OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md",
        "HF_HUB_OFFLINE=1",
        "exit code 2",
        "threshold 0.5",
        "5 seconds",
        "User participation required:** **Yes",
        "Prohibited claims:**",
        "P0 is not closed",
        "YELLOW — NOT READY",
        "2.0-55 and 2.0-56 are still **OPEN**",
        "calibration scores are evidence for a future",
        "real voice turn/session",
        "private test data",
    ):
        assert term.lower() in text.lower(), f"checklist missing term: {term}"
    for did in ("wake", "stt", "barge", "playback", "candidate", "4b"):
        assert did in text.lower()
    assert "mission 16 did not execute" in text.lower()


def test_one_authoritative_shared_contract_definition() -> None:
    master = re.sub(r"\s+", " ", _read(MASTER))
    assert "### 3.1 Ownership arbitration — authoritative shared contracts (Mission 16)" in master
    assert "single arbitration point for shared contracts" in master
    assert "### 3.2 Canonical component names (C-05)" in master
    for contract in (
        "Session identity",
        "Turn identity and sequence",
        "Event schema",
        "Cancellation",
        "Fencing",
        "Resource ownership",
        "Audio leases",
        "Inference admission",
        "Model residency",
        "Context ownership",
        "Memory lifecycle",
        "ActionRecord",
        "Idempotency",
        "High-impact authorization",
        "Supervisor",
        "Recovery",
        "Shutdown",
        "Telemetry privacy",
    ):
        assert f"| {contract} |" in master, f"master plan arbitration missing: {contract}"
    # Affected design docs point back to the single arbitration instead of
    # defining a competing ownership table.
    session = re.sub(r"\s+", " ", _read(SESSION))
    memory = re.sub(r"\s+", " ", _read(MEMORY))
    assert "Mission 16 ownership arbitration (master plan §3.1)" in session
    assert "Master plan §4.1" in session or "master plan §4.1" in session
    assert "Mission 16 ownership arbitration (master plan §3.1)" in memory
    # C-01 citation correction must be present, not the old misattribution.
    for doc_name in (MASTER, STREAMING, SUPERVISOR):
        text = re.sub(r"\s+", " ", _read(doc_name))
        assert "`speech/_wake_supervisor.py`" in text, doc_name
        assert "`speech/_assistant_loop.py`" in text, doc_name
        assert "_assistant_loop.py` `WakeSupervisor`" not in text, doc_name
    streaming = re.sub(r"\s+", " ", _read(STREAMING))
    assert "deprecated shorthand" in streaming
    supervisor = re.sub(r"\s+", " ", _read(SUPERVISOR))
    assert "legacy alias: Session actor" in supervisor
    assert "not the global supervisor" in supervisor


def test_migration_dependencies_and_rollback_are_explicit() -> None:
    master = _read(MASTER)
    assert "### 4.1 Canonical session store, migration and rollback (C-03 / A6)" in master
    for term in (
        "sessions/session.py",
        "server/session_store.py",
        "(channel_type, sender_id)",
        "dry-run",
        "backup",
        "off-by-default adapter flag",
        "session_store_adapter",
        "Rollback",
        "Idempotent",
        "no data loss",
        "conflict",
    ):
        assert term.lower() in master.lower(), f"master migration/rollback missing: {term}"
    assert "IMPLEMENTATION_MIGRATION_SEQUENCE.md" in master
    assert "M0A–M9" in master
    assert "authoritative dependency-derived start order" in master
    assert "communication aliases only" in master
    assert "no duplicate admission, Context Broker, Action Runtime or Task Supervisor skeleton" in master or (
        "No separate admission/Context Broker/Action Runtime/supervisor skeleton implementation" in master
    )
    # Dependencies cannot be inferred from numeric phase order.
    assert "P1" in master and "M1" in master and "M2" in master
    assert "M3" in master and "M4" in master and "M7" in master and "M8" in master


def test_implementation_remains_unauthorized_while_blockers_remain() -> None:
    report = _read(REPORT)
    decision = _read(DECISION)
    approval = _read(APPROVAL)
    master = _read(MASTER)
    assert "REMEDIATION COMPLETE — AWAITING USER APPROVAL" in report
    assert "Implementation remains blocked" in report
    assert "no user approval, measurement" in report.lower()
    assert "GATE 0–5 remain **NOT PASSED**" in report
    assert "No C-item is silently approved, measured" in report
    assert "All 16 user-approval decisions remain pending" in report
    assert "not user-approved" in report
    action = _read(ACTION)
    assert (
        "This is not user-approved and implementation remains blocked" in action
        or "awaiting explicit user/security approval" in action
        or ("E5 USER_APPROVED" in action and "implementation NOT AUTHORIZED" in action)
    )
    assert "no user approval recorded" in decision.lower()
    assert "No entry above is approved" in approval
    assert "Implementation remains blocked" in approval or "not an approval" in approval
    assert "No gate passes" in master
    assert "GATE 0–5 remain **NOT PASSED**" in master
    assert "implementation is not authorized" in master.lower()
    flat_master = master.replace("\n", " ")
    assert (
        "remaining 28 decision rows remain **not user-approved**" in flat_master
        or "all 25 decisions remain unapproved" in flat_master
    )
    # Mission 15 gate remains truthful and unchanged.
    gate = _read("ARCHITECTURE_READINESS_GATE.md")
    assert gate.count("**NOT PASSED**") == 6
    assert "No gate is passed in Mission 15" in gate
    assert "NOT READY FOR IMPLEMENTATION" in gate
    assert "Mission 9c" in gate and "ABSENT" in gate


def test_mission16_guard_file_is_utf8_no_bom() -> None:
    raw = MISSION16_TESTS.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    raw.decode("utf-8")
