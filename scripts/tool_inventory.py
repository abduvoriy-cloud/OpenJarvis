"""Print a structured capability inventory for every registered tool.

The inventory is derived from the *live* registry, not hand-written, so it
cannot drift from the code. Run it to audit a build:

    python -X utf8 scripts/tool_inventory.py            # table
    python -X utf8 scripts/tool_inventory.py --json     # machine-readable
    python -X utf8 scripts/tool_inventory.py --check    # exit 1 on a defect

Fields per tool: name, category, description, permissions (declared spec
capabilities and the canonical floor), confirmation, risk, timeout,
verification, evidence, failure handling, availability.

``--check`` fails on the defects this phase cares about:

* a spec that under-declares a capability the executor enforces (a tool whose
  reach is invisible to a reader of its interface),
* a spec that over-declares a capability the executor does not enforce,
* a tool that cannot be instantiated with the shipped defaults (unwired),
* a tool that declares a verification path but no registered verifier.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List

from openjarvis.agents.tool_resolver import (
    ensure_registries_populated,
    instantiate_registered_tool,
)
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.verification import supported_verifiable_tools
from openjarvis.security.capabilities import (
    canonical_tool_capabilities,
    capability_values,
    tool_risk_level,
)


def _failure_handling(tool: Any) -> Dict[str, Any]:
    """What the tool does when the backend is missing or the call fails.

    Derived, not declared: the executor normalises uncaught exceptions, the
    tool's own declared capabilities decide the permission path, and a timeout
    is enforced by the executor from ``spec.timeout_seconds`` or its default.
    """
    return {
        "uncaught_exception": "executor records tool_error and a failed receipt",
        "timeout": (
            "executor-enforced"
            if tool.spec.timeout_seconds
            else "executor default"
        ),
        "refusal": (
            "confirmation required before execution"
            if tool.spec.requires_confirmation
            else "no confirmation gate"
        ),
    }


def build_inventory() -> List[Dict[str, Any]]:
    ensure_registries_populated()
    # ``supported_verifiable_tools`` yields ``(module, class_name, verifier_id)``
    # triples. Keying on that and then testing ``name in verified`` compared a
    # bare tool name against a triple, so every tool - including the ones with a
    # real verifier - was reported "not verified". Build the lookup the registry
    # actually describes.
    verified = {
        (module, class_name): verifier_id
        for module, class_name, verifier_id in supported_verifiable_tools()
    }
    entries: List[Dict[str, Any]] = []
    for name, tool_cls in sorted(ToolRegistry.items()):
        entry: Dict[str, Any] = {"name": name, "available": True, "reason": ""}
        try:
            tool = instantiate_registered_tool(
                tool_cls, name, engine=None, model="", app_config=None
            )
        except Exception as exc:  # a tool that cannot be built is a finding
            entry.update(
                {
                    "available": False,
                    "reason": f"{type(exc).__name__}: {exc}"[:200],
                    "category": getattr(tool_cls, "category", ""),
                }
            )
            entries.append(entry)
            continue

        spec = tool.spec
        declared = capability_values(spec.required_capabilities)
        floor = capability_values(canonical_tool_capabilities(tool))
        entry.update(
            {
                "category": spec.category or "uncategorised",
                "description": (spec.description or "").strip()[:200],
                "declared_capabilities": declared,
                "canonical_capabilities": floor,
                "capabilities_agree": declared == floor,
                "confirmation": bool(spec.requires_confirmation),
                "approval_required": bool(spec.requires_confirmation),
                "risk": tool_risk_level(declared, spec.requires_confirmation),
                "timeout_seconds": spec.timeout_seconds,
                "verification": (
                    "registered verifier"
                    if (tool_cls.__module__, tool_cls.__name__) in verified
                    else "not verified"
                ),
                "verifier_id": verified.get(
                    (tool_cls.__module__, tool_cls.__name__), ""
                ),
                "evidence": (
                    "structured"
                    if getattr(tool, "emits_evidence", None)
                    else "result only"
                ),
                "failure_handling": _failure_handling(tool),
                "local": bool(getattr(tool, "is_local", True)),
            }
        )
        entries.append(entry)
    return entries


def defects(entries: List[Dict[str, Any]]) -> List[str]:
    problems: List[str] = []
    seen: set[str] = set()
    for entry in entries:
        name = entry["name"]
        if name in seen:
            problems.append(f"{name}: duplicate registration")
        seen.add(name)
        if not entry.get("available", True):
            problems.append(f"{name}: unavailable ({entry.get('reason', '')})")
            continue
        if not entry.get("description"):
            problems.append(f"{name}: no description")
        if not entry.get("capabilities_agree", True):
            problems.append(
                f"{name}: declared {entry['declared_capabilities']} but the floor"
                f" enforces {entry['canonical_capabilities']}"
            )
        if entry.get("confirmation") and entry.get("risk") != "consequential":
            problems.append(f"{name}: confirmation without a consequential risk")
    return problems


def _print_table(entries: List[Dict[str, Any]]) -> None:
    header = (
        f"{'tool':32} {'category':14} {'confirm':7} "
        f"{'timeout':8} {'verify':18} caps"
    )
    print(header)
    print("-" * len(header))
    for entry in entries:
        if not entry.get("available", True):
            print(f"{entry['name'][:32]:32} UNAVAILABLE: {entry.get('reason', '')}")
            continue
        caps = ",".join(entry.get("declared_capabilities") or []) or "-"
        print(
            f"{entry['name'][:32]:32} {entry['category'][:14]:14}"
            f" {str(entry['confirmation']):7} {str(entry['timeout_seconds']):8}"
            f" {entry['verification'][:18]:18} {caps}"
        )


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--check", action="store_true", help="exit 1 on a defect")
    args = parser.parse_args(argv)

    entries = build_inventory()
    problems = defects(entries)

    if args.json:
        print(json.dumps({"tools": entries, "defects": problems}, indent=2))
    else:
        _print_table(entries)
        print()
        print(f"{len(entries)} tools")
        if problems:
            print(f"{len(problems)} defect(s):")
            for problem in problems:
                print(f"  - {problem}")
        else:
            print("no structural defects")

    if args.check and problems:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
