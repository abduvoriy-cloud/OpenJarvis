"""Guards for `docs/architecture/UNIFIED_SESSION_CONTRACT.md` (Mission 9b).

The unified session contract is a design-only deliverable. A design document
that drifts from the source files it cites, or silently drops one of the 15
required events, stops being a contract. These tests pin the inventory and the
required sections without asserting prose. Nothing here claims the contract is
implemented.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "architecture" / "UNIFIED_SESSION_CONTRACT.md"

REQUIRED_EVENTS = (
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
)

REQUIRED_SECTIONS = (
    "Current-state findings",
    "Target session architecture",
    "Event schema",
    "Cancellation and deadline design",
    "Concurrency and resource ownership",
    "Security and privacy",
    "Failure scenarios",
    "Migration dependencies",
    "Acceptance criteria",
)


@pytest.fixture(scope="module")
def raw() -> bytes:
    assert DOC.is_file(), f"missing design deliverable: {DOC}"
    return DOC.read_bytes()


@pytest.fixture(scope="module")
def text(raw: bytes) -> str:
    return raw.decode("utf-8")


def test_doc_is_utf8_without_bom(raw: bytes) -> None:
    assert not raw.startswith(b"\xef\xbb\xbf"), "doc must be UTF-8 without BOM"


def test_doc_declares_design_complete_implementation_not_started(text: str) -> None:
    assert "DESIGN COMPLETE" in text
    assert "IMPLEMENTATION NOT STARTED" in text


def test_required_sections_present(text: str) -> None:
    headings = set(re.findall(r"^#{2,3}\s+(.+?)\s*$", text, re.MULTILINE))
    for section in REQUIRED_SECTIONS:
        assert any(section.lower() in heading.lower() for heading in headings), (
            f"missing required section: {section}"
        )


def test_all_fifteen_events_have_schema_rows(text: str) -> None:
    start = text.index("### 3.2 The 15 events")
    end = text.index("### 3.3", start)
    block = text[start:end]
    rows = {
        line.split("`")[1]: line
        for line in block.splitlines()
        if line.startswith("| `") and line.count("`") >= 2
    }
    for event in REQUIRED_EVENTS:
        assert event in rows, f"missing event table row: {event}"
        # Producer, consumers and 4 schema/behavior columns at minimum.
        assert rows[event].count("|") >= 8, f"incomplete row for {event}"


def test_cancellation_scopes_and_stages_documented(text: str) -> None:
    for scope in (
        "User interruption",
        "Turn cancellation",
        "Session cancellation",
        "System shutdown",
    ):
        assert scope in text, f"missing cancellation scope: {scope}"
    for stage in (
        "Audio capture",
        "STT",
        "LLM inference",
        "TTS synthesis",
        "Audio playback",
        "Memory retrieval",
        "Tool execution",
    ):
        assert stage in text, f"missing cancellation stage: {stage}"


def test_referenced_repository_files_exist(text: str) -> None:
    paths = set(re.findall(r"`((?:src|docs|tests)/[A-Za-z0-9_./-]+\.(?:py|md))", text))
    assert paths, "expected the design doc to cite source files"
    missing = sorted(p for p in paths if not (REPO / p).exists())
    assert not missing, f"doc cites non-existent files: {missing}"
