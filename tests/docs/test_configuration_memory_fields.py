"""Guards for the automatic-fact-memory block of the config reference.

`docs/getting-started/configuration.md` is the page a user copies from. It
documented `[tools.storage]` but none of the fact-memory fields, so
`enabled`/`max_facts`/`facts_path`/`ttl_days` were discoverable only by reading
the source. These checks pin the table to `StorageConfig`.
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
HEADING = "#### Automatic fact memory (`[memory]`)"
FACT_FIELDS = ("enabled", "backend", "extraction_model", "max_facts", "facts_path", "ttl_days")


@pytest.fixture(scope="module")
def section() -> str:
    text = DOC.read_text(encoding="utf-8")
    assert HEADING in text, "the config reference has no fact-memory subsection"
    return text.split(HEADING, 1)[1].split("\n---", 1)[0]


def test_every_documented_field_exists(section: str) -> None:
    from openjarvis.core.config import StorageConfig

    known = {f.name for f in fields(StorageConfig)}
    documented = set(re.findall(r"^\| `([a-z_]+)` \|", section, re.M))
    assert documented, "the fact-memory table documents nothing"
    unknown = sorted(documented - known)
    assert not unknown, f"documented but not a StorageConfig field: {unknown}"


def test_every_fact_field_is_documented(section: str) -> None:
    from openjarvis.core.config import StorageConfig

    documented = set(re.findall(r"^\| `([a-z_]+)` \|", section, re.M))
    for name in FACT_FIELDS:
        assert name in {f.name for f in fields(StorageConfig)}, f"{name} is not real"
        assert name in documented, f"the config reference omits {name}"


def test_the_documented_defaults_match_the_dataclass(section: str) -> None:
    from openjarvis.core.config import StorageConfig

    defaults = StorageConfig()
    for name in FACT_FIELDS:
        row = re.search(rf"^\| `{name}` \|[^|]*\| `([^`]*)` \|", section, re.M)
        assert row, f"no default cell for {name}"
        documented = row.group(1)
        actual = getattr(defaults, name)
        if isinstance(actual, bool):
            assert documented == str(actual).lower(), f"{name} default disagrees"
        elif isinstance(actual, int):
            assert documented == str(actual), f"{name} default disagrees"
        elif isinstance(actual, float):
            assert float(documented) == actual, f"{name} default disagrees"


def test_the_ttl_row_states_the_fail_safe(section: str) -> None:
    """The row must say which tiers survive ageing, not just the number."""
    row = re.search(r"^\| `ttl_days` .*$", section, re.M)
    assert row, "no ttl_days row"
    assert "trusted" in row.group(0) and "never expired" in row.group(0)


def test_the_snippet_parses_as_toml(section: str) -> None:
    import tomllib

    block = re.search(r"```toml\n(.*?)```", section, re.DOTALL)
    assert block, "the subsection has no toml snippet"
    parsed = tomllib.loads(block.group(1))
    assert "memory" in parsed
    assert parsed["memory"]["ttl_days"] == 0.0
    assert parsed["memory"]["enabled"] is False
