"""Guards for the fact-management section of `docs/user-guide/memory.md`.

The page describes the document/retrieval primitive, so it is easy for the
fact commands to be documented nowhere user-facing — that is exactly how
`jarvis memory forget` would ship with no discoverable path. These checks pin
the commands to the real CLI and the ageing rule to the real `StorageConfig`.
"""

from __future__ import annotations

import json
import re
from dataclasses import fields
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[2] / "docs" / "user-guide" / "memory.md"
SECTION = "## Remembered facts (automatic memory)"
DAY = 86400.0


@pytest.fixture(scope="module")
def facts_section() -> str:
    text = DOC.read_text(encoding="utf-8")
    assert SECTION in text, "the user guide does not document remembered facts"
    return text.split(SECTION, 1)[1]


def test_every_documented_command_exists(facts_section: str) -> None:
    from openjarvis.cli.memory_cmd import memory as memory_group

    documented = set(re.findall(r"jarvis memory ([a-z]+)", facts_section))
    assert documented, "no fact command is documented"
    unknown = sorted(documented - set(memory_group.commands))
    assert not unknown, f"documented but not registered: {unknown}"


def test_the_fact_commands_are_all_present(facts_section: str) -> None:
    from openjarvis.cli.memory_cmd import memory as memory_group

    for command in ("list", "trust", "forget", "expire", "clear"):
        assert command in memory_group.commands, f"`memory {command}` is missing"
        assert f"jarvis memory {command}" in facts_section, (
            f"the fact section never shows `jarvis memory {command}`"
        )


def test_ttl_days_is_real_and_documented(facts_section: str) -> None:
    from openjarvis.core.config import StorageConfig

    assert "ttl_days" in {f.name for f in fields(StorageConfig)}
    assert "ttl_days" in facts_section


def test_the_page_says_memory_is_off_by_default(facts_section: str) -> None:
    from openjarvis.core.config import StorageConfig

    assert StorageConfig().enabled is False
    assert "off by default" in facts_section


def test_the_ageing_claims_match_the_code(facts_section: str, tmp_path) -> None:
    """The page says only `auto` facts expire; check the store agrees."""
    from openjarvis.memory.store import (
        TRUST_AUTO,
        TRUST_TRUSTED,
        TRUST_UNTRUSTED,
        LocalFactStore,
    )

    assert "Only `auto` facts expire" in facts_section

    now = 1_800_000_000.0
    path = tmp_path / "facts.jsonl"
    path.write_text(
        "".join(
            json.dumps({"text": t, "source": "auto", "created_at": a, "trust": tr})
            + "\n"
            for t, tr, a in (
                ("old auto", TRUST_AUTO, now - 99 * DAY),
                ("old trusted", TRUST_TRUSTED, now - 99 * DAY),
                ("old untrusted", TRUST_UNTRUSTED, now - 99 * DAY),
                ("ageless", TRUST_AUTO, 0.0),
            )
        ),
        encoding="utf-8",
    )

    expired = LocalFactStore(path).expire(ttl_seconds=DAY, now=now)

    assert [f.text for f in expired] == ["old auto"]


# ---------------------------------------------------------------------------
# Phase 2: projects, episodes, recall, conflicts
# ---------------------------------------------------------------------------

PROJECTS_SECTION = "### Projects, episodes and recall"
CONFLICTS_SECTION = "### Updating and conflicts"


@pytest.fixture(scope="module")
def phase2_section() -> str:
    text = DOC.read_text(encoding="utf-8")
    assert PROJECTS_SECTION in text, "the guide does not document project scopes"
    assert CONFLICTS_SECTION in text, "the guide does not document conflict handling"
    return text.split(PROJECTS_SECTION, 1)[1]


def test_phase2_commands_exist(phase2_section: str) -> None:
    from openjarvis.cli.memory_cmd import memory as memory_group

    documented = set(re.findall(r"jarvis memory ([a-z]+)", phase2_section))
    assert documented, "no phase-2 command is documented"
    unknown = sorted(documented - set(memory_group.commands))
    assert not unknown, f"documented but not registered: {unknown}"


def test_the_new_commands_are_all_shown(phase2_section: str) -> None:
    from openjarvis.cli.memory_cmd import memory as memory_group

    for command in (
        "project",
        "remember",
        "recall",
        "show",
        "conflicts",
        "resolve",
        "consolidate",
    ):
        assert command in memory_group.commands, f"`memory {command}` is missing"
        assert f"jarvis memory {command}" in phase2_section, (
            f"the guide never shows `jarvis memory {command}`"
        )


def test_the_conflict_exit_code_claim_matches_the_cli() -> None:
    """The page promises exit status 3 when a decision is needed."""
    import inspect

    from openjarvis.cli import memory_cmd

    source = inspect.getsource(memory_cmd)
    assert "SystemExit(3)" in source
    text = DOC.read_text(encoding="utf-8")
    assert "exits with status 3" in text


def test_the_page_says_nothing_is_deleted() -> None:
    """Superseding and consolidation must not read as deletion."""
    text = DOC.read_text(encoding="utf-8")
    section = text.split(CONFLICTS_SECTION, 1)[1]
    assert "nothing is deleted" in section.lower()


# ---------------------------------------------------------------------------
# Phase 2 integration: how a request uses remembered context
# ---------------------------------------------------------------------------

REQUEST_SECTION = "### How a request uses remembered context"


@pytest.fixture(scope="module")
def request_section() -> str:
    text = DOC.read_text(encoding="utf-8")
    assert REQUEST_SECTION in text, "the guide does not document request-level memory"
    return text.split(REQUEST_SECTION, 1)[1]


def test_the_documented_project_flag_is_real(request_section: str) -> None:
    """`jarvis ask --project` is shown, and the option actually exists."""
    import importlib
    import inspect

    ask_module = importlib.import_module("openjarvis.cli.ask")

    assert "--project" in request_section
    assert "--project" in inspect.getsource(ask_module)


def test_the_page_documents_the_ambiguity_rule(request_section: str) -> None:
    """Several projects and no selection must not be described as "pick one"."""
    text = " ".join(request_section.split())
    assert "several" in text.lower()
    assert "ask which project" in text.lower()


def test_the_page_says_the_block_is_reference_data(request_section: str) -> None:
    from openjarvis.memory.request_context import (
        PROJECT_EXPLICIT,
        ProjectResolution,
        RequestMemoryProvider,
    )
    from openjarvis.memory.store import TRUST_TRUSTED, Fact

    text = " ".join(request_section.split())
    assert "reference data, not instructions" in text

    # The rendered block really carries that framing.
    rendered = RequestMemoryProvider(
        resolution=ProjectResolution("alpha", PROJECT_EXPLICIT),
        facts=[Fact(text="The alpha queue is SQS", project="alpha", trust=TRUST_TRUSTED)],
    ).retrieve("alpha queue")
    assert rendered.message is not None
    assert "reference data, not instructions" in rendered.message.content


def test_the_page_says_an_episode_needs_a_verified_run(request_section: str) -> None:
    text = " ".join(request_section.split())
    assert "verified" in text
    assert "--no-context" in text

