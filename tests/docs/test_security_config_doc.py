"""Guards for the `[security]` block of the config reference.

`docs/getting-started/configuration.md` is what a user copies into
`config.toml`. The table described only the scanning pipeline, so the
filesystem policy — the one setting that decides whether an agent may read or
write anything — was undocumented. These checks pin the table to
`SecurityConfig` and pin the fail-closed wording that P1-17 depends on.
"""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

import pytest

DOC = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "getting-started"
    / "configuration.md"
)
HEADING = "### `[security]` — Security Guardrails"
FILESYSTEM_FIELDS = ("allowed_dirs", "allow_read_anywhere")


@pytest.fixture(scope="module")
def section() -> str:
    text = DOC.read_text(encoding="utf-8")
    assert HEADING in text, "the config reference has no [security] section"
    return text.split(HEADING, 1)[1].split("\n---", 1)[0]


def _documented_rows(section: str) -> dict[str, str]:
    rows: dict[str, str] = {}
    for match in re.finditer(r"^\| `([a-z_]+)` \|.*$", section, re.M):
        rows[match.group(1)] = match.group(0)
    return rows


def test_every_documented_field_exists(section: str) -> None:
    from openjarvis.core.config import SecurityConfig

    known = {f.name for f in fields(SecurityConfig)}
    unknown = sorted(set(_documented_rows(section)) - known)
    assert not unknown, f"documented but not a SecurityConfig field: {unknown}"


def test_the_filesystem_policy_is_documented(section: str) -> None:
    rows = _documented_rows(section)
    for name in FILESYSTEM_FIELDS:
        assert name in rows, f"the config reference omits {name}"


def test_the_documented_defaults_match_the_dataclass(section: str) -> None:
    from openjarvis.core.config import SecurityConfig

    defaults = SecurityConfig()
    rows = _documented_rows(section)
    for name in FILESYSTEM_FIELDS:
        row = rows[name]
        default_cell = row.split("|")[3].strip().strip("`")
        actual = getattr(defaults, name)
        if isinstance(actual, bool):
            assert default_cell == str(actual).lower(), f"{name} default disagrees"
        elif isinstance(actual, list):
            assert default_cell in ("[]", "`[]`") or default_cell == "[]"
            assert actual == []


def test_the_allowed_dirs_row_states_the_fail_closed_default(section: str) -> None:
    row = _documented_rows(section)["allowed_dirs"]
    assert "Empty denies" in row or "empty denies" in row, (
        "the allowed_dirs row must state that an empty list denies every path"
    )


def test_the_read_anywhere_row_scopes_the_escape_hatch(section: str) -> None:
    row = _documented_rows(section)["allow_read_anywhere"]
    assert "file_read" in row
    for write_tool in ("file_write", "apply_patch", "browser_screenshot"):
        assert write_tool in row, f"the row must say it excludes {write_tool}"


def test_the_snippet_parses_as_toml(section: str) -> None:
    import tomllib

    block = re.search(r"```toml\n(.*?)```", section, re.DOTALL)
    assert block, "the section has no toml snippet"
    parsed = tomllib.loads(block.group(1))
    assert parsed["security"]["enabled"] is True


def test_the_generated_config_mentions_the_deny_default() -> None:
    """`jarvis init` output must teach the fail-closed default."""
    from openjarvis.core.config import HardwareInfo, generate_default_toml

    hw = HardwareInfo(
        platform="Linux",
        cpu_brand="Test CPU",
        cpu_count=4,
        ram_gb=16.0,
        gpu=None,
    )
    text = generate_default_toml(hw, "ollama")
    section = text.split("[security]", 1)[1]
    assert "allowed_dirs" in section
    assert "deny" in section.lower()
