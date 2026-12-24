"""The document-memory TTL knob must be real, parseable and off by default.

It shares ``StorageConfig`` with the fact TTL because of the historical
``[memory]`` → ``[tools.storage]`` alias, so it needs its own name and its own
guards. Ageing must stay disabled unless a user asks for it.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from openjarvis.core.config import (
    HardwareInfo,
    StorageConfig,
    generate_default_toml,
    load_config,
)


def test_default_is_disabled() -> None:
    assert StorageConfig().document_ttl_days == 0.0


def test_tools_storage_section_parses(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        "[tools.storage]\ndocument_ttl_days = 12.5\n", encoding="utf-8"
    )
    cfg = load_config(path)
    assert cfg.tools.storage.document_ttl_days == 12.5
    # The backward-compatible accessor must see the same value.
    assert cfg.memory.document_ttl_days == 12.5


def test_legacy_memory_alias_parses(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[memory]\ndocument_ttl_days = 7\n", encoding="utf-8")
    cfg = load_config(path)
    assert cfg.memory.document_ttl_days == 7.0


def test_generated_template_documents_the_knob() -> None:
    parsed = tomllib.loads(generate_default_toml(HardwareInfo()))
    storage = parsed["tools"]["storage"]
    assert storage["document_ttl_days"] == 0.0


def test_rendered_template_loads_with_ageing_off(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(generate_default_toml(HardwareInfo()), encoding="utf-8")
    cfg = load_config(path)
    assert cfg.memory.document_ttl_days == 0.0


def test_fact_ttl_and_document_ttl_are_independent(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        "[memory]\nttl_days = 30.0\n[tools.storage]\ndocument_ttl_days = 2.0\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.memory.ttl_days == 30.0
    assert cfg.memory.document_ttl_days == 2.0
