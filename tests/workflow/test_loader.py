"""Tests for TOML workflow discovery and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from openjarvis.workflow.loader import discover_workflows


def _definition(name: str) -> str:
    return "\n".join(
        [
            "[workflow]",
            f'name = "{name}"',
            "[[workflow.nodes]]",
            'id = "answer"',
            'type = "transform"',
            'transform = "input"',
            "",
        ]
    )


def test_discover_workflows_loads_toml_in_stable_name_order(tmp_path: Path) -> None:
    (tmp_path / "zeta.toml").write_text(
        _definition("zeta"),
        encoding="utf-8",
    )
    (tmp_path / "alpha.toml").write_text(
        _definition("alpha"),
        encoding="utf-8",
    )

    workflows = discover_workflows(tmp_path)

    assert list(workflows) == ["alpha", "zeta"]
    assert workflows["alpha"].nodes[0].id == "answer"


def test_discover_missing_directory_is_empty(tmp_path: Path) -> None:
    assert discover_workflows(tmp_path / "missing") == {}


def test_discover_duplicate_workflow_names_fails_closed(tmp_path: Path) -> None:
    for name in ("first.toml", "second.toml"):
        (tmp_path / name).write_text(
            _definition("same"),
            encoding="utf-8",
        )

    with pytest.raises(ValueError, match="Duplicate workflow name"):
        discover_workflows(tmp_path)


def test_discover_rejects_file_as_directory(tmp_path: Path) -> None:
    not_a_dir = tmp_path / "workflows.toml"
    not_a_dir.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="not a directory"):
        discover_workflows(not_a_dir)
