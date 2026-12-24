"""Derive each tool's declared capabilities from the canonical floor.

Phase 5 G found that 35 of 60 tools declared fewer capabilities on their
``ToolSpec`` than ``canonical_tool_capabilities`` enforces. The gate held (the
floor is authoritative), but a reader of the interface could not see that, say,
``web_search`` reaches the network at all.

This script does not invent the values: it instantiates each registered tool,
reads the floor, and inserts it into that tool's own ``ToolSpec(...)`` block.
Existing declarations are left alone, and nothing is written unless the block is
found exactly once.

    python -X utf8 scripts/declare_floor_capabilities.py            # dry run
    python -X utf8 scripts/declare_floor_capabilities.py --apply    # write
"""

from __future__ import annotations

import argparse
import inspect
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from openjarvis.agents.tool_resolver import (
    ensure_registries_populated,
    instantiate_registered_tool,
)
from openjarvis.core.registry import ToolRegistry
from openjarvis.security.capabilities import canonical_tool_capabilities

REPO = Path(__file__).resolve().parents[1]


def _values(capabilities: Any) -> List[str]:
    return sorted({getattr(cap, "value", str(cap)) for cap in capabilities or ()})


def _spec_block(source: str, name: str) -> Tuple[int, int] | None:
    """Locate the one ``ToolSpec(...)`` block whose own name is *name*.

    The tool name also appears in ``ToolResult(tool_name=...)`` and in messages,
    so the search is over ``ToolSpec(`` blocks, not over every occurrence of the
    string.
    """
    pattern = re.compile(rf'name\s*=\s*["\']{re.escape(name)}["\']')
    matches: List[Tuple[int, int]] = []
    for opening in [m.start() for m in re.finditer(r"ToolSpec\(", source)]:
        depth = 0
        closing = None
        for index in range(opening + len("ToolSpec("), len(source)):
            char = source[index]
            if char == "(":
                depth += 1
            elif char == ")":
                if depth == 0:
                    closing = index
                    break
                depth -= 1
        if closing is None:
            continue
        if pattern.search(source[opening:closing]):
            matches.append((opening, closing))
    if len(matches) != 1:
        return None
    return matches[0]


def _plan() -> Tuple[List[Dict[str, Any]], List[str]]:
    ensure_registries_populated()
    edits: List[Dict[str, Any]] = []
    skipped: List[str] = []
    for name, tool_cls in sorted(ToolRegistry.items()):
        try:
            tool = instantiate_registered_tool(
                tool_cls, name, engine=None, model="", app_config=None
            )
        except Exception as exc:
            skipped.append(f"{name}: cannot instantiate ({type(exc).__name__})")
            continue
        floor = _values(canonical_tool_capabilities(tool))
        declared = _values(tool.spec.required_capabilities)
        if not floor or declared == floor:
            continue
        if not set(declared).issubset(floor):
            skipped.append(f"{name}: declares {declared} beyond the floor {floor}")
            continue

        module = sys.modules.get(type(tool).__module__)
        file_path = Path(inspect.getsourcefile(module)).resolve() if module else None
        if file_path is None or not file_path.is_file():
            skipped.append(f"{name}: no source file for {type(tool).__module__}")
            continue
        source = file_path.read_text(encoding="utf-8")
        block = _spec_block(source, name)
        if block is None:
            skipped.append(f"{name}: could not find one ToolSpec block in {file_path.name}")
            continue
        opening, closing = block
        body = source[opening:closing]
        if "required_capabilities" in body:
            skipped.append(f"{name}: block already sets required_capabilities")
            continue
        edits.append(
            {
                "name": name,
                "file": file_path,
                "source": source,
                "floor": floor,
                "declared": declared,
                "start": opening,
                "end": closing,
            }
        )
    return edits, skipped


def _insert(plan: Dict[str, Any]) -> str:
    source = plan["source"]
    start, end = plan["start"], plan["end"]
    body = source[start:end]
    name_line = re.search(rf'name\s*=\s*["\']{re.escape(plan["name"])}["\'],', body)
    if name_line is None:
        raise SystemExit(f"name= line vanished for {plan['name']}")
    line_start = body.rfind("\n", 0, name_line.end()) + 1
    indent = body[line_start : name_line.start()]
    rendered = ",\n".join(f'"{value}"' for value in plan["floor"])
    insertion = f"\n{indent}required_capabilities=[{rendered}],"
    absolute = start + name_line.end()
    return source[:absolute] + insertion + source[absolute:]


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    edits, skipped = _plan()
    by_file: Dict[Path, List[Dict[str, Any]]] = {}
    for plan in edits:
        by_file.setdefault(plan["file"], []).append(plan)

    for plan in edits:
        print(f"{plan['name']:28} {plan['file'].name:26} {plan['floor']}")
    for note in skipped:
        print(f"SKIP {note}")

    if not args.apply:
        print(f"\n{len(edits)} edit(s) planned; re-run with --apply to write.")
        return 0

    for file_path, plans in by_file.items():
        text = file_path.read_text(encoding="utf-8")
        # Insert from the end so earlier offsets stay valid.
        for plan in sorted(plans, key=lambda item: item["start"], reverse=True):
            plan["source"] = text
            text = _insert(plan)
        file_path.write_text(text, encoding="utf-8")
        print(f"wrote {file_path.name} ({len(plans)} tool(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
