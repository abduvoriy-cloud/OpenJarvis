"""Guards for the Mission 10-14 design deliverables and the master plan.

These documents are design-only. The guards pin required sections, key
vocabulary, standing constraints, repository citations and UTF-8/no-BOM.
Nothing here claims implementation, migration or physical acceptance.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ARCH = REPO / "docs" / "architecture"

DESIGN_DOCS = (
    "UNIFIED_STREAMING_RUNTIME_DESIGN.md",
    "INTELLIGENCE_ROUTING_DESIGN.md",
    "UNIFIED_MEMORY_CONTEXT_DESIGN.md",
    "ACTION_RUNTIME_DESIGN.md",
    "SUPERVISOR_RELIABILITY_DESIGN.md",
)
MASTER_DOC = "OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md"

REQUIRED_SECTIONS = {
    "UNIFIED_STREAMING_RUNTIME_DESIGN.md": (
        "What the existing implementation does",
        "Target runtime",
        "Event-driven execution model",
        "Concurrency model",
        "Latency budget",
        "Comparison with the existing implementation",
        "Open questions",
        "Acceptance criteria",
    ),
    "INTELLIGENCE_ROUTING_DESIGN.md": (
        "Hardware and model inventory",
        "Existing routing implementation",
        "Target design: three brain roles",
        "Comparison: one model per session",
        "Measurement gates",
        "Open questions",
        "Acceptance criteria",
    ),
    "UNIFIED_MEMORY_CONTEXT_DESIGN.md": (
        "Current memory implementation",
        "Target memory layers",
        "Retrieval and ranking",
        "Context construction and token budgeting",
        "Contradiction",
        "Forgetting",
        "Memory write verification",
        "Safeguards matrix",
        "Migration dependencies",
        "Acceptance criteria",
    ),
    "ACTION_RUNTIME_DESIGN.md": (
        "Current action implementation",
        "Action Runtime target architecture",
        "Action classification and approval requirements",
        "End-to-end flow",
        "Idempotency and duplicate-action protection",
        "Failure matrix",
        "Comparison with existing implementation",
        "Acceptance criteria",
    ),
    "SUPERVISOR_RELIABILITY_DESIGN.md": (
        "Existing reliability primitives",
        "Failure classes",
        "Failure matrix",
        "Model failure recovery",
        "Audio device failure recovery",
        "Session recovery",
        "Graceful shutdown",
        "Stress scenarios",
        "Comparison with existing implementation",
        "Acceptance criteria",
    ),
}

# Required vocabulary per mission doc (key design decisions/constraints).
REQUIRED_TERMS = {
    "UNIFIED_STREAMING_RUNTIME_DESIGN.md": (
        "Voice Engine",
        "Dialogue Orchestrator",
        "Context Broker",
        "Fast Brain",
        "Deep Brain",
        "Memory Engine",
        "Action Runtime",
        "Residency Governor",
        "Task Supervisor",
        "Telemetry",
        "single source of truth",
        "cancel",
        "retry",
        "duplicate",
        "MEASURED_OFFLOAD",
    ),
    "INTELLIGENCE_ROUTING_DESIGN.md": (
        "FAST BRAIN",
        "MAIN BRAIN",
        "DEEP BRAIN",
        "qwen3.5:2b",
        "qwen3.5:4b",
        "qwen3.5:9b",
        "MEASURED_OFFLOAD",
        "arithmetic",
        "confidence",
        "escalation",
        "session-pinned",
        "keep-alive",
        "weights",
        "missing measurements",
    ),
    "UNIFIED_MEMORY_CONTEXT_DESIGN.md": (
        "Working memory",
        "Conversation memory",
        "Episodic memory",
        "Semantic memory",
        "Procedural memory",
        "User-approved persistent preferences",
        "Expiring temporary context",
        "token budget",
        "confidence",
        "source attribution",
        "contradiction",
        "forget",
        "read back",
        "prompt injection",
        "context overflow",
        "compression",
        "migration",
    ),
    "ACTION_RUNTIME_DESIGN.md": (
        "ActionRecord",
        "action_id",
        "objective",
        "execution_state",
        "permission_state",
        "result_evidence",
        "verification_result",
        "failure_reason",
        "read_only",
        "reversible",
        "state_changing",
        "high_impact",
        "idempotency",
        "verification",
        "audit trail",
        "never claim",
    ),
    "SUPERVISOR_RELIABILITY_DESIGN.md": (
        "Recoverable",
        "Retryable with re-verification",
        "Non-retryable",
        "User intervention required",
        "System integrity failure",
        "health monitoring",
        "Component Registry",
        "retry",
        "deadline",
        "resource monitoring",
        "graceful shutdown",
        "long conversation",
        "repeated interruptions",
        "model loading failures",
        "memory pressure",
        "audio device disconnection",
        "concurrent requests",
        "tool timeouts",
        "application shutdown",
    ),
}


def _read(name: str) -> str:
    path = ARCH / name
    assert path.is_file(), f"missing design deliverable: {path}"
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{name} must be UTF-8 without BOM"
    return raw.decode("utf-8")


@pytest.mark.parametrize("name", DESIGN_DOCS + (MASTER_DOC,))
def test_doc_exists_utf8_no_bom(name: str) -> None:
    _read(name)


@pytest.mark.parametrize("name", DESIGN_DOCS)
def test_mission_docs_declare_status(name: str) -> None:
    text = _read(name)
    assert "DESIGN COMPLETE — IMPLEMENTATION NOT STARTED" in text


@pytest.mark.parametrize("name", DESIGN_DOCS)
def test_required_sections_present(name: str) -> None:
    text = _read(name)
    headings = set(re.findall(r"^#{2,3}\s+(.+?)\s*$", text, re.MULTILINE))
    for section in REQUIRED_SECTIONS[name]:
        assert any(section.lower() in heading.lower() for heading in headings), (
            f"{name}: missing required section: {section}"
        )


@pytest.mark.parametrize("name", DESIGN_DOCS)
def test_required_terms_present(name: str) -> None:
    text = _read(name)
    lower = text.lower()
    missing = [term for term in REQUIRED_TERMS[name] if term.lower() not in lower]
    assert not missing, f"{name}: missing required terms: {missing}"


@pytest.mark.parametrize("name", DESIGN_DOCS + (MASTER_DOC,))
def test_cited_repository_files_exist(name: str) -> None:
    text = _read(name)
    paths = set(re.findall(r"`((?:src|docs|tests)/[A-Za-z0-9_./-]+\.(?:py|md))", text))
    assert paths, f"{name}: expected the design doc to cite source files"
    missing = sorted(p for p in paths if not (REPO / p).exists())
    assert not missing, f"{name}: cites non-existent files: {missing}"


@pytest.mark.parametrize("name", DESIGN_DOCS)
def test_standing_constraints_preserved(name: str) -> None:
    text = _read(name)
    assert "MEASURED_OFFLOAD" in text, f"{name}: must state offload constraint"
    if name != "INTELLIGENCE_ROUTING_DESIGN.md":
        assert "2b" in text.lower() or "25" in text
    assert "YELLOW" not in text or "NOT READY" in text


def test_master_plan_status_and_constraints() -> None:
    text = _read(MASTER_DOC)
    assert "ARCHITECTURE DESIGN COMPLETE — IMPLEMENTATION NOT STARTED" in text
    for term in (
        "MEASURED_OFFLOAD",
        "2b",
        "25",
        "4b",
        "9b",
        "20",
        "YELLOW — NOT READY",
        "[compression]",
        "OPEN",
        "no implementation",
    ):
        assert term.lower() in text.lower(), f"master plan missing constraint: {term}"


def test_master_plan_required_sections() -> None:
    text = _read(MASTER_DOC)
    headings = set(re.findall(r"^#{2,3}\s+(.+?)\s*$", text, re.MULTILINE))
    for section in (
        "Existing architecture",
        "Target architecture",
        "Component responsibilities",
        "Session and event contract",
        "Intelligence routing",
        "Memory and context",
        "Actions and computer interaction",
        "Supervisor and reliability",
        "Security and privacy boundaries",
        "Hardware limitations and performance objectives",
        "Migration dependencies and implementation sequence",
        "Migration matrix",
        "Acceptance test plan",
        "Final status",
    ):
        assert any(section.lower() in heading.lower() for heading in headings), (
            f"master plan: missing required section: {section}"
        )


def test_master_plan_consolidates_mission_deliverables() -> None:
    text = _read(MASTER_DOC)
    for name in DESIGN_DOCS + ("UNIFIED_SESSION_CONTRACT.md",):
        assert f"docs/architecture/{name}" in text, f"master plan must cite {name}"


def test_master_plan_migration_matrix_columns() -> None:
    text = _read(MASTER_DOC)
    start = text.index("## 12. Migration matrix")
    end = text.index("## 13.", start)
    block = text[start:end]
    header = next(
        line for line in block.splitlines() if line.startswith("| Current component")
    )
    for column in (
        "Current component",
        "Target component",
        "Required changes",
        "Dependencies",
        "Acceptance test",
    ):
        assert column in header, f"migration matrix missing column: {column}"
    rows = [line for line in block.splitlines() if line.startswith("| ") and line.count("|") >= 6]
    assert len(rows) >= 6, "migration matrix should cover the existing core components"


def test_master_plan_migration_sequence_phases() -> None:
    text = _read(MASTER_DOC)
    for phase in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7"):
        assert f"| **{phase}** |" in text, f"master plan missing phase row: {phase}"


def test_master_plan_event_and_failure_vocabulary() -> None:
    text = _read(MASTER_DOC)
    for event in (
        "SESSION_STARTED",
        "WAKE_DETECTED",
        "SPEECH_STARTED",
        "SPEECH_ENDED",
        "TRANSCRIPT_READY",
        "THINKING_STARTED",
        "FIRST_TOKEN",
        "TTS_STARTED",
        "AUDIO_STARTED",
        "INTERRUPTED",
        "ACTION_REQUESTED",
        "ACTION_COMPLETED",
        "TURN_COMPLETED",
        "TURN_FAILED",
        "SESSION_ENDED",
    ):
        assert event in text, f"master plan missing contract event: {event}"
    for cls in (
        "Recoverable",
        "Retryable with re-verification",
        "Non-retryable",
        "User intervention required",
        "System integrity failure",
    ):
        assert cls in text, f"master plan missing failure class: {cls}"
