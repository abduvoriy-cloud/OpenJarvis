"""Guards for `docs/architecture/memory.md` (P3-3).

The page documented only the retrieval primitive in `tools/storage/` while
`memory/` — which is what most users mean by "memory" — was described nowhere.
Worse, the two subsystems share the `[memory]` config section (an alias onto
`StorageConfig`), so a reader could not tell which fields apply to which.

These tests keep the corrected page honest. They check the parts that can rot
silently: the package split, the config keys in the example block, the trust
tiers, and the CLI commands. They deliberately do not assert prose — that would
only pin the current wording.
"""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parents[2] / "docs" / "architecture" / "memory.md"


@pytest.fixture(scope="module")
def text() -> str:
    return DOC.read_text(encoding="utf-8")


def test_the_page_names_both_subsystems(text: str) -> None:
    """A page called "memory" that documents one of two memories is the bug."""
    assert "Part 1 - The storage and retrieval primitive" in text
    assert "Part 2 - Automatic long-term memory" in text
    # Both real package paths, not just the friendly names.
    assert "openjarvis/memory/" in text
    assert "openjarvis/tools/storage/" in text


def test_the_two_subsystems_are_not_described_as_one_feature(text: str) -> None:
    """The old page opened by defining `MemoryBackend` as *the* memory system."""
    first_paragraph = text.split("---", 1)[0]
    assert "two unrelated subsystems" in first_paragraph.lower()


class TestConfigKeys:
    """Every key in the `[memory]` block must be a real `StorageConfig` field."""

    TOML_BLOCK_RE = re.compile(r"```toml\n(.*?)```", re.DOTALL)

    def _memory_block(self, text: str) -> str:
        for block in self.TOML_BLOCK_RE.findall(text):
            if block.lstrip().startswith("[memory]"):
                return block
        raise AssertionError("no [memory] toml block in docs/architecture/memory.md")

    def test_the_documented_keys_exist(self, text: str) -> None:
        from openjarvis.core.config import StorageConfig

        known = {f.name for f in fields(StorageConfig)}
        block = self._memory_block(text)
        keys = {
            line.split("=", 1)[0].strip()
            for line in block.splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        }
        assert keys, "the [memory] block has no keys"
        unknown = sorted(keys - known)
        assert not unknown, (
            f"{unknown} are documented under [memory] but are not StorageConfig "
            "fields, so the example cannot be copied into config.toml"
        )

    def test_facts_path_is_documented(self, text: str) -> None:
        """It is a real knob and the one a user needs to move the store."""
        from openjarvis.core.config import StorageConfig

        assert "facts_path" in {f.name for f in fields(StorageConfig)}
        assert "facts_path" in self._memory_block(text)

    def test_the_facts_only_keys_are_all_present(self, text: str) -> None:
        block = self._memory_block(text)
        for key in ("enabled", "backend", "extraction_model", "max_facts"):
            assert key in block, f"[memory] example omits {key}"


class TestTrustTiers:
    """The table's recallability must match `Fact.trusted_for_recall`."""

    @staticmethod
    def _documented_tiers(text: str) -> dict[str, bool]:
        rows = re.findall(r"^\| `([^`]*)`[^|]*\|[^|]*\|\s*\*\*(yes|no)\*\*", text, re.M)
        return {tier: answer == "yes" for tier, answer in rows}

    def test_the_table_covers_every_tier(self, text: str) -> None:
        from openjarvis.memory.store import (
            TRUST_AUTO,
            TRUST_TRUSTED,
            TRUST_UNTRUSTED,
        )

        documented = self._documented_tiers(text)
        expected = {TRUST_AUTO: True, TRUST_TRUSTED: True, TRUST_UNTRUSTED: False}
        for tier, recallable in expected.items():
            assert tier in documented, f"the trust table omits {tier!r}"
            assert documented[tier] is recallable, (
                f"the table says {tier!r} is recallable={documented[tier]}"
            )

    def test_equals_the_code(self, text: str) -> None:
        from openjarvis.memory.store import Fact

        for tier, documented in self._documented_tiers(text).items():
            assert Fact(text="x", trust=tier).trusted_for_recall is documented, tier

    def test_a_blank_tier_is_not_recallable(self, text: str) -> None:
        """The "legacy" row says no; the dataclass default must agree."""
        from openjarvis.memory.store import Fact

        assert Fact(text="x").trusted_for_recall is False
        assert '`""` (legacy)' in text or "legacy" in text


class TestCliCommands:
    """Only document fact commands for facts, and only real commands at all."""

    def test_every_documented_memory_command_exists(self, text: str) -> None:
        from click.testing import CliRunner

        from openjarvis.cli.memory_cmd import memory as memory_group

        names = set(memory_group.commands)
        documented = set(re.findall(r"jarvis memory ([a-z][a-z-]*)", text))
        assert documented, "the page documents no `jarvis memory` command"
        unknown = sorted(documented - names)
        assert not unknown, f"documented but not registered: {unknown}"
        # A smoke call, so a command that exists but crashes at import is caught.
        for name in ("list", "trust", "clear"):
            result = CliRunner().invoke(memory_group, [name, "--help"])
            assert result.exit_code == 0, result.output

    def test_stats_is_not_presented_as_a_fact_command(self, text: str) -> None:
        """`stats` reports documents from the retrieval backend, not facts."""
        assert "`jarvis memory stats` is not about facts" in text


class TestBlockingRule:
    """The page claims only severe findings skip an exchange -- check it."""

    def test_the_documented_severity_matches_the_code(self, text: str) -> None:
        from openjarvis.memory.service import _BLOCKING_THREAT_LEVELS

        assert _BLOCKING_THREAT_LEVELS == {"high", "critical"}
        assert "high or critical" in text.lower()

    def test_a_medium_finding_does_not_block_the_exchange(self) -> None:
        from types import SimpleNamespace

        from openjarvis.memory.service import MemoryService

        medium = SimpleNamespace(
            is_clean=False,
            findings=["role_hijack"],
            threat_level=SimpleNamespace(value="medium"),
        )
        assert MemoryService._blocks_exchange(medium) is False
        assert MemoryService._flagged(medium) is True

        critical = SimpleNamespace(
            is_clean=False,
            findings=["exfiltrate"],
            threat_level=SimpleNamespace(value="critical"),
        )
        assert MemoryService._blocks_exchange(critical) is True


class TestLifecycleSection:
    """The ageing/erasure section must describe the code, not aspiration."""

    @pytest.fixture()
    def lifecycle(self, text: str) -> str:
        marker = "### Lifecycle: ageing and erasure"
        assert marker in text, "the page does not document the memory lifecycle"
        return text.split(marker, 1)[1]

    def test_ttl_days_is_a_real_config_field(self, lifecycle: str) -> None:
        from openjarvis.core.config import StorageConfig

        assert "ttl_days" in {f.name for f in fields(StorageConfig)}
        assert "ttl_days" in lifecycle

    def test_ttl_days_is_in_the_copyable_example(self, text: str) -> None:
        """A reader copying the `[memory]` block must get the TTL knob."""
        assert "ttl_days" in TestConfigKeys()._memory_block(text)

    def test_zero_disables_ageing_in_both_doc_and_code(self, lifecycle: str) -> None:
        from openjarvis.core.config import StorageConfig

        assert StorageConfig().ttl_days == 0.0
        assert "disables ageing" in lifecycle

    @staticmethod
    def _outcomes(lifecycle: str) -> dict[str, str]:
        """Parse the Aging table's condition → outcome cells."""
        rows = re.findall(r"^\|\s*(.+?)\s*\|\s*(.*?)\s*\|", lifecycle, re.M)
        outcomes = {}
        for condition, outcome in rows:
            if "expired" in outcome and "**" in outcome:
                outcomes["expired"] = condition
            elif outcome.strip() == "kept":
                outcomes.setdefault("kept", [])
                outcomes["kept"].append(condition)
        return outcomes

    def test_the_tier_table_matches_the_code(self, lifecycle: str) -> None:
        outcomes = self._outcomes(lifecycle)
        expired = outcomes.get("expired", "")
        kept = " | ".join(outcomes.get("kept", []))
        assert '`trust = "auto"`' in expired, (
            f"the ageing table does not say auto facts expire; it says: {expired!r}"
        )
        assert '`trust = "trusted"`' in kept, "trusted facts must be documented as kept"
        assert '`trust = "untrusted"`' in kept, (
            "untrusted facts must be documented as kept"
        )
        assert "created_at <= 0" in kept, "unknown-age facts must be documented as kept"

    def test_the_documented_commands_exist(self, lifecycle: str) -> None:
        from openjarvis.cli.memory_cmd import memory as memory_group

        names = set(memory_group.commands)
        for command in ("forget", "expire"):
            assert command in names, f"`memory {command}` is not registered"
            assert f"jarvis memory {command}" in lifecycle

    def test_forget_and_expire_are_not_agent_tools(self, lifecycle: str) -> None:
        """The page claims a model cannot delete memory. Verify no such tool.

        The registry is cleared before each test, so an empty registry would
        pass vacuously; this scans the tool sources for a registered name
        instead, which is true whether or not the modules are imported yet.
        """
        import re

        tools_dir = Path(__file__).resolve().parents[2] / "src" / "openjarvis" / "tools"
        offenders = []
        for source in tools_dir.rglob("*.py"):
            body = source.read_text(encoding="utf-8", errors="replace")
            if "@ToolRegistry.register" not in body:
                continue
            for name in re.findall(r'@ToolRegistry\.register\(\s*["\']([^"\']+)', body):
                if "forget" in name or "expire" in name:
                    offenders.append(f"{source.name}:{name}")
        assert not offenders, f"memory deletion is exposed as an agent tool: {offenders}"
        assert "human-only" in lifecycle.lower()

    def test_the_expiry_tiers_match_the_code(self, tmp_path) -> None:
        """A `trusted` or `untrusted` fact must survive ageing; `auto` must not."""
        import json

        from openjarvis.memory.store import (
            TRUST_AUTO,
            TRUST_TRUSTED,
            TRUST_UNTRUSTED,
            LocalFactStore,
        )

        now = 1_800_000_000.0
        day = 86400.0
        path = tmp_path / "facts.jsonl"
        path.write_text(
            "".join(
                json.dumps(
                    {"text": t, "source": "auto", "created_at": a, "trust": trust}
                )
                + "\n"
                for t, trust, a in (
                    ("old auto", TRUST_AUTO, now - 90 * day),
                    ("old trusted", TRUST_TRUSTED, now - 90 * day),
                    ("old untrusted", TRUST_UNTRUSTED, now - 90 * day),
                    ("ageless auto", TRUST_AUTO, 0.0),
                )
            ),
            encoding="utf-8",
        )

        expired = LocalFactStore(path).expire(ttl_seconds=30 * day, now=now)

        assert [f.text for f in expired] == ["old auto"]
        remaining = {f.text for f in LocalFactStore(path).list()}
        assert remaining == {"old trusted", "old untrusted", "ageless auto"}

    def test_a_blank_forget_query_is_refused(self, lifecycle: str, tmp_path) -> None:
        from openjarvis.memory.store import LocalFactStore

        store = LocalFactStore(tmp_path / "facts.jsonl")
        store.add("I live in Berlin")
        with pytest.raises(ValueError):
            store.forget("   ")
        assert store.count() == 1
        assert "blank or whitespace-only query raises" in lifecycle

    def test_the_age_column_is_documented(self, lifecycle: str) -> None:
        """`jarvis memory list` gained an Age column; the page must say so."""
        from openjarvis.cli import memory_cmd

        assert hasattr(memory_cmd, "_age_label")
        assert memory_cmd._age_label(0.0) == "?"
        assert "`Age` column" in lifecycle
        # The unknown-age rendering must be shown, not just described.
        assert "`?`" in lifecycle
