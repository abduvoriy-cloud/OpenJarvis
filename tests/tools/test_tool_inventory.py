"""Phase 5 G: the tool inventory is checked, not just printed.

``scripts/tool_inventory.py`` derives a capability record for every registered
tool from the live registry. These tests keep that record honest: a tool may not
advertise reach the dispatcher does not enforce, may not hide reach the
dispatcher *does* enforce, and may not sit in the registry in a state where it
cannot be built.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from openjarvis.agents.tool_resolver import (
    ensure_registries_populated,
    instantiate_registered_tool,
)
from openjarvis.core.registry import ToolRegistry
from openjarvis.security.capabilities import (
    Capability,
    canonical_tool_capabilities,
    tool_risk_level,
)
from openjarvis.tools._stubs import ToolSpec

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "tool_inventory.py"


def _load_inventory_module():
    spec = importlib.util.spec_from_file_location("tool_inventory", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _tools():
    ensure_registries_populated()
    return {
        name: instantiate_registered_tool(
            cls, name, engine=None, model="", app_config=None
        )
        for name, cls in ToolRegistry.items()
    }


def _values(capabilities) -> set[str]:
    return {getattr(cap, "value", str(cap)) for cap in capabilities or ()}


def test_every_registered_tool_can_be_instantiated():
    """A registry entry that cannot be built is advertised and unusable."""
    failures = []
    for name, cls in ToolRegistry.items():
        try:
            instantiate_registered_tool(
                cls, name, engine=None, model="", app_config=None
            )
        except Exception as exc:
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
    assert failures == []


def test_every_spec_declares_exactly_what_the_floor_enforces():
    """Both directions are defects, and both were real before this phase.

    Under-declaring hid a tool's reach from anyone reading its interface (35 of
    60 tools reached further than they admitted). Over-declaring would claim a
    gate that the dispatcher does not enforce.
    """
    mismatches = []
    for name, tool in _tools().items():
        declared = _values(tool.spec.required_capabilities)
        enforced = _values(canonical_tool_capabilities(tool))
        if declared != enforced:
            mismatches.append(
                f"{name}: declared {sorted(declared)} != floor {sorted(enforced)}"
            )
    assert mismatches == []


def test_every_tool_describes_itself():
    """An undescribed tool cannot be selected correctly by a model or a person."""
    for name, tool in _tools().items():
        assert isinstance(tool.spec, ToolSpec), name
        assert tool.spec.description and tool.spec.description.strip(), name
        assert tool.spec.category, name
        assert tool.spec.name == name, name


def test_no_tool_is_registered_twice():
    names = [name for name, _ in ToolRegistry.items()]
    assert len(names) == len(set(names))


def test_capabilities_are_from_the_shared_vocabulary():
    """A typo in a capability string must not silently grant nothing."""
    known = {capability.value for capability in Capability}
    for name, tool in _tools().items():
        for value in _values(tool.spec.required_capabilities):
            assert value in known, f"{name} declares unknown capability {value!r}"


def test_destructive_or_executing_tools_declare_their_reach():
    """Spot-check the tools where a wrong declaration would matter most."""
    tools = _tools()
    expectations = {
        "shell_exec": {"code:execute"},
        "code_interpreter": {"code:execute"},
        "repl": {"code:execute"},
        "file_read": {"file:read"},
        "web_search": {"network:fetch"},
        "http_request": {"network:fetch"},
        "memory_store": {"memory:write"},
    }
    for name, expected in expectations.items():
        tool = tools.get(name)
        if tool is None:
            continue
        assert expected <= _values(tool.spec.required_capabilities), name


def test_the_inventory_reports_no_defects():
    """The script's own verdict is part of the suite, so it cannot rot."""
    module = _load_inventory_module()
    entries = module.build_inventory()
    assert entries, "the inventory must find the registry's tools"
    assert module.defects(entries) == []
    assert all(entry.get("available", True) for entry in entries)


def test_the_inventory_marks_nothing_as_verified_without_a_verifier():
    """Deny-by-default: a tool with no registered verifier says so."""
    module = _load_inventory_module()
    entries = {entry["name"]: entry for entry in module.build_inventory()}
    for name, entry in entries.items():
        if entry.get("verification") == "registered verifier":
            continue
        assert entry.get("verification") == "not verified", name
        assert entry.get("risk") in {"read", "consequential"}, name


def test_inventory_risk_reflects_capability_reach_and_approval():
    """Risk is not just a copy of ``requires_confirmation``.

    A file writer or shell executor without a confirmation gate is still
    consequential because its declared capability can change state, while a
    read-only network tool with no gate is a read.
    """
    module = _load_inventory_module()
    entries = {entry["name"]: entry for entry in module.build_inventory()}
    for name, entry in entries.items():
        assert entry["risk"] == tool_risk_level(
            entry["declared_capabilities"], entry["approval_required"]
        ), name
        assert entry["approval_required"] is entry["confirmation"], name

    assert entries["file_write"]["risk"] == "consequential"
    assert entries["file_write"]["approval_required"] is False
    assert entries["apply_patch"]["risk"] == "consequential"
    assert entries["shell_exec"]["risk"] == "consequential"
    assert entries["code_interpreter"]["approval_required"] is True
    assert entries["calculator"]["risk"] == "read"
    assert entries["file_read"]["risk"] == "read"
    assert entries["web_search"]["risk"] == "read"
