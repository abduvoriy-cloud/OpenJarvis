"""Generate and check the advertised tool capability/contract matrix.

The matrix is derived from the live metadata sources, not hand-written:

* ``build_tools_list()`` supplies the advertised surface (the same data behind
  ``GET /v1/tools``);
* the tool registry supplies every registered tool's spec, canonical capability
  floor, confirmation requirement, and JSON Schema;
* the channel registry supplies the channel adapters advertised as picker
  entries.

Usage::

    python -X utf8 scripts/tool_contract_matrix.py
    python -X utf8 scripts/tool_contract_matrix.py --json
    python -X utf8 scripts/tool_contract_matrix.py --markdown
    python -X utf8 scripts/tool_contract_matrix.py --markdown --output PATH
    python -X utf8 scripts/tool_contract_matrix.py --check

``--check`` exits non-zero when any advertised row is missing a capability
classification, a schema contract is malformed, risk and approval disagree, or
an advertised row cannot be reconciled with a tool/channel in the registries.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping

from openjarvis.agents.tool_resolver import (
    ensure_registries_populated,
    instantiate_registered_tool,
)
from openjarvis.core.registry import ChannelRegistry, ToolRegistry
from openjarvis.security.capabilities import (
    ADVERTISED_SURFACE_CAPABILITIES,
    canonical_tool_capabilities,
    capability_values,
    tool_risk_level,
)
from openjarvis.server.agent_manager_routes import (
    _BROWSER_SUB_TOOLS,
    _DESKTOP_SUB_TOOLS,
    build_tools_list,
)

_JSON_TYPES = {"string", "number", "integer", "boolean", "array", "object", "null"}
_SCHEMA_KEYS = {
    "$defs",
    "$id",
    "$ref",
    "$schema",
    "additionalProperties",
    "allOf",
    "anyOf",
    "const",
    "default",
    "definitions",
    "description",
    "enum",
    "examples",
    "exclusiveMaximum",
    "exclusiveMinimum",
    "format",
    "items",
    "maxItems",
    "maxLength",
    "maximum",
    "minItems",
    "minLength",
    "minimum",
    "not",
    "oneOf",
    "pattern",
    "properties",
    "required",
    "title",
    "type",
    "uniqueItems",
}
_NUMERIC_BOUNDS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum")


def _schema_errors(
    schema: Any,
    *,
    path: str = "parameters",
    parent_properties: Mapping[str, Any] | None = None,
    errors: List[str] | None = None,
) -> List[str]:
    """Validate the subset of JSON Schema the tool interface relies on.

    This is intentionally structural and dependency-free. It verifies that a
    tool advertises a valid object schema: known keywords/types, property
    definitions with valid types, required names that exist, and coherent
    combinator alternatives. It is not a general JSON Schema implementation.
    """
    if errors is None:
        errors = []
    if not isinstance(schema, dict):
        errors.append(f"{path}: schema must be an object, got {type(schema).__name__}")
        return errors

    for key in sorted(set(schema) - _SCHEMA_KEYS):
        errors.append(f"{path}: unknown schema keyword {key!r}")

    type_value = schema.get("type")
    if type_value is not None:
        declared_types = type_value if isinstance(type_value, list) else [type_value]
        if not declared_types or not all(
            isinstance(item, str) and item in _JSON_TYPES for item in declared_types
        ):
            errors.append(f"{path}: invalid type {type_value!r}")

    if "enum" in schema:
        enum = schema["enum"]
        if not isinstance(enum, list) or not enum:
            errors.append(f"{path}: enum must be a non-empty list")

    for bound in _NUMERIC_BOUNDS:
        if bound in schema and (
            isinstance(schema[bound], bool)
            or not isinstance(schema[bound], (int, float))
        ):
            errors.append(f"{path}: {bound} must be a number")
    if all(
        isinstance(schema.get(key), (int, float))
        and not isinstance(schema.get(key), bool)
        for key in ("minimum", "maximum")
    ):
        if schema["minimum"] > schema["maximum"]:
            errors.append(f"{path}: minimum is greater than maximum")

    properties = schema.get("properties")
    property_names: set[str] | None = None
    if properties is not None:
        if not isinstance(properties, dict):
            errors.append(f"{path}.properties: must be an object")
        else:
            property_names = set(properties)
            for name, definition in properties.items():
                if not isinstance(name, str) or not name:
                    errors.append(
                        f"{path}.properties: property names must be non-empty strings"
                    )
                    continue
                if not isinstance(definition, dict):
                    errors.append(
                        f"{path}.properties.{name}: property schema must be an object"
                    )
                    continue
                _schema_errors(
                    definition,
                    path=f"{path}.properties.{name}",
                    errors=errors,
                )

    if "required" in schema:
        required = schema["required"]
        if not isinstance(required, list) or not all(
            isinstance(name, str) and name for name in required
        ):
            errors.append(f"{path}.required: must be a list of non-empty strings")
        else:
            if len(set(required)) != len(required):
                errors.append(f"{path}.required: duplicate names")
            effective_properties = (
                property_names if property_names is not None else parent_properties
            )
            if effective_properties is not None:
                missing = sorted(
                    name for name in required if name not in effective_properties
                )
                if missing:
                    errors.append(
                        f"{path}.required: names missing from properties: {missing}"
                    )

    additional = schema.get("additionalProperties")
    if additional is not None and not isinstance(additional, (bool, dict)):
        errors.append(f"{path}.additionalProperties: must be a boolean or schema")
    elif isinstance(additional, dict):
        _schema_errors(additional, path=f"{path}.additionalProperties", errors=errors)

    if "items" in schema:
        items = schema["items"]
        if isinstance(items, dict):
            _schema_errors(items, path=f"{path}.items", errors=errors)
        elif not isinstance(items, list) or not all(
            isinstance(item, dict) for item in items
        ):
            errors.append(f"{path}.items: must be a schema object or list of schemas")
        else:
            for index, item in enumerate(items):
                _schema_errors(item, path=f"{path}.items[{index}]", errors=errors)

    for combinator in ("anyOf", "oneOf", "allOf"):
        if combinator not in schema:
            continue
        alternatives = schema[combinator]
        if not isinstance(alternatives, list) or not alternatives:
            errors.append(f"{path}.{combinator}: must be a non-empty list")
            continue
        for index, alternative in enumerate(alternatives):
            _schema_errors(
                alternative,
                path=f"{path}.{combinator}[{index}]",
                parent_properties=property_names,
                errors=errors,
            )

    return errors


def validate_tool_schema(schema: Any) -> List[str]:
    """Return schema contract errors for a ToolSpec ``parameters`` object."""
    errors = _schema_errors(schema)
    if isinstance(schema, dict) and schema.get("type") != "object":
        errors.append(
            "parameters: top-level type must be 'object', got "
            f"{schema.get('type')!r}"
        )
    return errors


def _schema_sha256(schema: Any) -> str:
    canonical = json.dumps(
        schema,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _registry_records() -> Dict[str, Dict[str, Any]]:
    records: Dict[str, Dict[str, Any]] = {}
    for name, tool_cls in sorted(ToolRegistry.items()):
        try:
            tool = instantiate_registered_tool(
                tool_cls, name, engine=None, model="", app_config=None
            )
        except Exception as exc:
            records[name] = {
                "name": name,
                "available": False,
                "reason": f"{type(exc).__name__}: {exc}"[:200],
            }
            continue
        spec = tool.spec
        declared = capability_values(spec.required_capabilities)
        canonical = capability_values(canonical_tool_capabilities(tool))
        errors = validate_tool_schema(spec.parameters)
        parameters = spec.parameters if isinstance(spec.parameters, dict) else {}
        required = parameters.get("required")
        properties = parameters.get("properties")
        records[name] = {
            "name": name,
            "available": True,
            "category": spec.category or "uncategorised",
            "description": (spec.description or "").strip()[:200],
            "declared_capabilities": declared,
            "canonical_capabilities": canonical,
            "capabilities_agree": declared == canonical,
            "approval_required": bool(spec.requires_confirmation),
            "risk": tool_risk_level(declared, bool(spec.requires_confirmation)),
            "schema_status": "valid" if not errors else "invalid",
            "schema_errors": errors,
            "schema_sha256": _schema_sha256(spec.parameters),
            "schema_required": list(required) if isinstance(required, list) else [],
            "schema_property_count": (
                len(properties) if isinstance(properties, dict) else 0
            ),
        }
    return records


def _surface_capabilities(name: str) -> tuple[List[str], bool]:
    if name not in ADVERTISED_SURFACE_CAPABILITIES:
        return [], False
    return capability_values(ADVERTISED_SURFACE_CAPABILITIES[name]), True


def _aggregate_row(
    *,
    name: str,
    advertised: Mapping[str, Any],
    child_names: Iterable[str],
    registry: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    children: List[Dict[str, Any]] = []
    child_approval = False
    for child_name in sorted(set(child_names)):
        record = registry.get(child_name)
        if record is None or not record.get("available"):
            children.append(
                {
                    "name": child_name,
                    "available": False,
                    "capabilities": [],
                    "risk": "consequential",
                    "approval_required": False,
                    "schema_status": "missing",
                }
            )
            continue
        child_approval = child_approval or bool(record["approval_required"])
        children.append(
            {
                "name": child_name,
                "available": True,
                "capabilities": list(record["declared_capabilities"]),
                "risk": record["risk"],
                "approval_required": bool(record["approval_required"]),
                "schema_status": record["schema_status"],
            }
        )
    capabilities, known = _surface_capabilities(name)
    return {
        "name": name,
        "source": advertised.get("source", "tool"),
        "dispatch_kind": "aggregate",
        "category": advertised.get("category", ""),
        "description": advertised.get("description", ""),
        "capabilities": capabilities,
        "capabilities_source": "advertised_surface" if known else "missing",
        "canonical_capabilities": [],
        "capabilities_agree": known,
        "risk": (
            tool_risk_level(capabilities, child_approval)
            if known
            else "consequential"
        ),
        "approval_required": child_approval,
        "schema_status": "aggregate_no_tool_spec",
        "schema_errors": [],
        "schema_sha256": "",
        "schema_required": [],
        "schema_property_count": 0,
        "child_tools": [child["name"] for child in children],
        "children": children,
    }


def _direct_tool_row(
    *,
    name: str,
    advertised: Mapping[str, Any],
    record: Mapping[str, Any] | None,
) -> Dict[str, Any]:
    if record is None or not record.get("available"):
        return {
            "name": name,
            "source": advertised.get("source", "tool"),
            "dispatch_kind": "unresolved",
            "category": advertised.get("category", ""),
            "description": advertised.get("description", ""),
            "capabilities": [],
            "capabilities_source": "missing",
            "canonical_capabilities": [],
            "capabilities_agree": False,
            "risk": "consequential",
            "approval_required": False,
            "schema_status": "missing",
            "schema_errors": [
                (record or {}).get("reason", "advertised tool is not registered")
            ],
            "schema_sha256": "",
            "schema_required": [],
            "schema_property_count": 0,
            "child_tools": [],
            "children": [],
        }
    return {
        "name": name,
        "source": advertised.get("source", "tool"),
        "dispatch_kind": "tool",
        "category": advertised.get("category", record.get("category", "")),
        "description": advertised.get("description", record.get("description", "")),
        "capabilities": list(record["declared_capabilities"]),
        "capabilities_source": "tool_spec",
        "canonical_capabilities": list(record["canonical_capabilities"]),
        "capabilities_agree": bool(record["capabilities_agree"]),
        "risk": record["risk"],
        "approval_required": bool(record["approval_required"]),
        "schema_status": record["schema_status"],
        "schema_errors": list(record["schema_errors"]),
        "schema_sha256": record["schema_sha256"],
        "schema_required": list(record["schema_required"]),
        "schema_property_count": int(record["schema_property_count"]),
        "child_tools": [],
        "children": [],
    }


def _channel_row(
    *,
    name: str,
    advertised: Mapping[str, Any],
    channel_names: set[str],
) -> Dict[str, Any]:
    capabilities, known = _surface_capabilities(name)
    known = known and name in channel_names
    return {
        "name": name,
        "source": advertised.get("source", "channel"),
        "dispatch_kind": "channel_adapter",
        "category": advertised.get("category", ""),
        "description": advertised.get("description", ""),
        "capabilities": capabilities,
        "capabilities_source": "advertised_surface" if known else "missing",
        "canonical_capabilities": [],
        "capabilities_agree": known,
        "risk": tool_risk_level(capabilities, False) if known else "consequential",
        "approval_required": False,
        "schema_status": "not_applicable_channel_adapter",
        "schema_errors": [],
        "schema_sha256": "",
        "schema_required": [],
        "schema_property_count": 0,
        "child_tools": [],
        "children": [],
    }


def _matrix_defects(
    rows: List[Dict[str, Any]],
    *,
    advertised: List[Dict[str, Any]],
    registry: Mapping[str, Mapping[str, Any]],
    channel_names: set[str],
) -> List[str]:
    problems: List[str] = []
    advertised_names = [str(item.get("name", "")) for item in advertised]
    row_names = [row["name"] for row in rows]

    if len(set(advertised_names)) != len(advertised_names):
        problems.append("advertised surface contains duplicate names")
    if len(set(row_names)) != len(row_names):
        problems.append("matrix contains duplicate rows")
    if set(row_names) != set(advertised_names):
        missing = sorted(set(advertised_names) - set(row_names))
        extra = sorted(set(row_names) - set(advertised_names))
        problems.append(
            "matrix rows do not match advertised surface: "
            f"missing={missing} extra={extra}"
        )

    represented_registry: List[str] = []
    for row in rows:
        name = row["name"]
        kind = row.get("dispatch_kind")
        source = row.get("source")
        risk = row.get("risk")
        approval = row.get("approval_required")
        capabilities = row.get("capabilities") or []
        if risk not in {"read", "consequential"}:
            problems.append(f"{name}: invalid risk {risk!r}")
        if not isinstance(approval, bool):
            problems.append(f"{name}: approval_required must be boolean")
        if not isinstance(capabilities, list):
            problems.append(f"{name}: capabilities must be a list")
            capabilities = []
        if risk != tool_risk_level(capabilities, bool(approval)):
            problems.append(
                f"{name}: risk {risk!r} disagrees with capabilities/approval"
            )

        if source == "tool":
            if kind == "tool":
                represented_registry.append(name)
                record = registry.get(name)
                if record is None or not record.get("available"):
                    problems.append(
                        f"{name}: advertised direct tool is not in registry"
                    )
                    continue
                if not row.get("capabilities_agree"):
                    problems.append(
                        f"{name}: declared capabilities disagree with floor"
                    )
                if row.get("capabilities_source") != "tool_spec":
                    problems.append(
                        f"{name}: direct tool must source capabilities from ToolSpec"
                    )
                if row.get("schema_status") != "valid":
                    problems.append(
                        f"{name}: schema contract invalid: {row.get('schema_errors')}"
                    )
                if list(record.get("schema_errors") or []):
                    problems.append(f"{name}: registry schema errors were hidden")
            elif kind == "aggregate":
                expected_children = (
                    set(_BROWSER_SUB_TOOLS)
                    if name == "browser"
                    else set(_DESKTOP_SUB_TOOLS)
                    if name == "desktop"
                    else set()
                )
                actual_children = set(row.get("child_tools") or [])
                if not actual_children:
                    problems.append(f"{name}: aggregate has no child tools")
                if expected_children and actual_children != expected_children:
                    problems.append(
                        f"{name}: aggregate children {sorted(actual_children)} != "
                        f"expected {sorted(expected_children)}"
                    )
                for child in sorted(actual_children):
                    represented_registry.append(child)
                    if child not in registry:
                        problems.append(
                            f"{name}: aggregate child {child!r} is not registered"
                        )
                if row.get("capabilities_source") != "advertised_surface":
                    problems.append(
                        f"{name}: aggregate lacks surface capability mapping"
                    )
                if row.get("schema_status") != "aggregate_no_tool_spec":
                    problems.append(f"{name}: aggregate schema status is inconsistent")
                child_approval = any(
                    bool(child.get("approval_required"))
                    for child in (row.get("children") or [])
                )
                if bool(approval) != child_approval:
                    problems.append(
                        f"{name}: aggregate approval does not reflect its child tools"
                    )
            else:
                problems.append(
                    f"{name}: advertised tool row is {kind!r}, not dispatchable"
                )
        elif source == "channel":
            if kind != "channel_adapter":
                problems.append(f"{name}: channel source has kind {kind!r}")
            if name not in channel_names:
                problems.append(f"{name}: advertised channel is not registered")
            if row.get("capabilities_source") != "advertised_surface":
                problems.append(f"{name}: channel lacks surface capability mapping")
            if row.get("schema_status") != "not_applicable_channel_adapter":
                problems.append(f"{name}: channel schema status is inconsistent")
            if approval:
                problems.append(
                    f"{name}: channel adapter has no ToolSpec confirmation gate"
                )
        else:
            problems.append(f"{name}: unknown advertised source {source!r}")

    duplicates = [
        name for name, count in Counter(represented_registry).items() if count > 1
    ]
    if duplicates:
        problems.append(
            f"registry tools represented more than once: {sorted(duplicates)}"
        )
    missing_registry = sorted(set(registry) - set(represented_registry))
    if missing_registry:
        problems.append(
            f"registered tools missing from the advertised matrix: {missing_registry}"
        )
    return problems


def build_matrix() -> Dict[str, Any]:
    """Build the live matrix data and its integrity checks."""
    ensure_registries_populated()
    advertised = build_tools_list()
    registry = _registry_records()
    channel_names = set(ChannelRegistry.keys())
    browser_children = set(_BROWSER_SUB_TOOLS)
    desktop_children = set(_DESKTOP_SUB_TOOLS)

    rows: List[Dict[str, Any]] = []
    for item in advertised:
        name = str(item.get("name", ""))
        source = item.get("source")
        if source == "channel":
            rows.append(
                _channel_row(
                    name=name,
                    advertised=item,
                    channel_names=channel_names,
                )
            )
        elif name in ("browser", "desktop"):
            rows.append(
                _aggregate_row(
                    name=name,
                    advertised=item,
                    child_names=(
                        browser_children if name == "browser" else desktop_children
                    ),
                    registry=registry,
                )
            )
        else:
            rows.append(
                _direct_tool_row(
                    name=name,
                    advertised=item,
                    record=registry.get(name),
                )
            )
    rows.sort(key=lambda row: row["name"])
    defects = _matrix_defects(
        rows,
        advertised=advertised,
        registry=registry,
        channel_names=channel_names,
    )

    direct_rows = [row for row in rows if row["dispatch_kind"] == "tool"]
    summary = {
        "advertised_total": len(advertised),
        "rows_total": len(rows),
        "by_source": dict(Counter(str(item.get("source", "")) for item in advertised)),
        "registry_tools_total": len(registry),
        "channel_adapters_total": len(channel_names),
        "direct_tool_rows": len(direct_rows),
        "aggregate_rows": sum(1 for row in rows if row["dispatch_kind"] == "aggregate"),
        "channel_rows": sum(
            1 for row in rows if row["dispatch_kind"] == "channel_adapter"
        ),
        "dangerous_total": sum(1 for row in rows if row["risk"] == "consequential"),
        "read_only_total": sum(1 for row in rows if row["risk"] == "read"),
        "approval_required_total": sum(
            1 for row in rows if row["approval_required"]
        ),
        "schema_valid_total": sum(
            1 for row in direct_rows if row["schema_status"] == "valid"
        ),
        "schema_invalid_total": sum(
            1 for row in direct_rows if row["schema_status"] != "valid"
        ),
    }
    return {
        "mission": "OJ-P2-M02",
        "contract": "openjarvis-tool-capability-matrix-v1",
        "summary": summary,
        "checks": {
            "ok": not defects,
            "defect_count": len(defects),
            "defects": defects,
        },
        "rows": rows,
    }


def _schema_label(row: Mapping[str, Any]) -> str:
    kind = row.get("dispatch_kind")
    if kind == "tool":
        if row.get("schema_status") == "valid":
            return (
                f"valid ({row.get('schema_property_count', 0)} props / "
                f"{len(row.get('schema_required') or [])} required)"
            )
        return "INVALID: " + "; ".join(row.get("schema_errors") or ["unknown error"])
    if kind == "aggregate":
        return (
            f"aggregate ({len(row.get('child_tools') or [])} sub-tools; "
            "no direct ToolSpec)"
        )
    if kind == "channel_adapter":
        return "n/a (channel adapter)"
    return str(row.get("schema_status", "unknown"))


def _names(rows: Iterable[Mapping[str, Any]], risk: str) -> str:
    names = sorted(row["name"] for row in rows if row["risk"] == risk)
    return ", ".join(f"`{name}`" for name in names) if names else "none"


def render_markdown(matrix: Mapping[str, Any]) -> str:
    """Render the deterministic Markdown matrix document."""
    summary = matrix["summary"]
    rows = matrix["rows"]
    lines = [
        "# OpenJarvis Tool Capability & Permission Matrix",
        "",
        "Mission: `OJ-P2-M02` — Capability/permission matrix & tool contract tests.",
        "",
        "This document is generated from the live tool and channel registries by "
        "`scripts/tool_contract_matrix.py`. Do not edit it by hand; regenerate:",
        "",
        "```bash",
        "python -X utf8 scripts/tool_contract_matrix.py --markdown "
        "--output docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md",
        "```",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Advertised rows (`GET /v1/tools`) | {summary['advertised_total']} |",
        "| Advertised by source | "
        + ", ".join(
            f"`{key}` = {value}"
            for key, value in sorted(summary["by_source"].items())
        )
        + " |",
        f"| Registered tools (incl. browser/desktop sub-tools) | "
        f"{summary['registry_tools_total']} |",
        f"| Registered channel adapters | {summary['channel_adapters_total']} |",
        f"| Direct tool rows | {summary['direct_tool_rows']} |",
        "| Aggregate surface rows (`browser`, `desktop`) | "
        f"{summary['aggregate_rows']} |",
        f"| Channel adapter rows | {summary['channel_rows']} |",
        f"| Consequential rows | {summary['dangerous_total']} |",
        f"| Read-only rows | {summary['read_only_total']} |",
        f"| Approval-required rows | {summary['approval_required_total']} |",
        f"| Valid direct tool schemas | {summary['schema_valid_total']} |",
        f"| Invalid direct tool schemas | {summary['schema_invalid_total']} |",
        f"| Contract defects | {matrix['checks']['defect_count']} |",
        "",
        "## Contract Rules",
        "",
        "- **`read`** requires no confirmation and declares only `file:read`, "
        "`memory:read`, or `network:fetch` (or no capability for the reviewed-safe "
        "`calculator` / `think`).",
        "- **`consequential`** applies when confirmation is required or any declared "
        "capability is outside the read-only set. Unknown capabilities fail closed as "
        "consequential.",
        "- **`approval_required`** is the tool spec's `requires_confirmation` flag. "
        "For the `browser` and `desktop` aggregate rows it is true when any child "
        "sub-tool requires confirmation.",
        "- **Channel adapter rows** are picker surfaces (`source=channel`), not "
        "direct tool dispatches; they have no ToolSpec schema and carry outbound "
        "`channel:send` reach.",
        "- **Browser and desktop aggregates** are picker surfaces for their sub-tools; "
        "the sub-tools are listed in the JSON matrix and must all be registered.",
        "",
        "### Read-only advertised rows",
        "",
        _names(rows, "read"),
        "",
        "### Consequential advertised rows",
        "",
        _names(rows, "consequential"),
        "",
        "## Matrix",
        "",
        "| Tool | Source | Kind | Capabilities | Risk | Approval | Schema contract |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        capabilities = ", ".join(f"`{cap}`" for cap in row["capabilities"]) or "—"
        approval = "yes" if row["approval_required"] else "no"
        description = (
            str(row.get("description", "")).replace("|", "\\|").replace("\n", " ")
        )
        tool_label = f"`{row['name']}`"
        if description:
            tool_label += f"<br>{description}"
        lines.append(
            f"| {tool_label} | {row['source']} | {row['dispatch_kind']} | "
            f"{capabilities} | {row['risk']} | {approval} | {_schema_label(row)} |"
        )

    lines.extend(["", "## Contract Checks", ""])
    if matrix["checks"]["ok"]:
        lines.append(
            f"PASS — {matrix['summary']['rows_total']} advertised rows reconciled "
            f"with {matrix['summary']['registry_tools_total']} registered tools and "
            f"{matrix['summary']['channel_adapters_total']} channel adapters; "
            f"{matrix['summary']['schema_valid_total']} direct schemas valid."
        )
    else:
        lines.append(f"FAIL — {matrix['checks']['defect_count']} defect(s):")
        lines.extend(f"- {defect}" for defect in matrix["checks"]["defects"])
    lines.append("")
    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="emit matrix JSON")
    output.add_argument(
        "--markdown", action="store_true", help="emit the Markdown matrix document"
    )
    parser.add_argument(
        "--output",
        default="",
        help="write output to this path instead of stdout",
    )
    parser.add_argument(
        "--check", action="store_true", help="exit 1 when the matrix has defects"
    )
    args = parser.parse_args(argv)

    matrix = build_matrix()
    if args.json:
        rendered = json.dumps(matrix, ensure_ascii=False, indent=2) + "\n"
    else:
        rendered = render_markdown(matrix)

    if args.output:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered, encoding="utf-8", newline="\n")
        print(f"wrote {target}")
    else:
        sys.stdout.write(rendered)

    if args.check:
        if matrix["checks"]["ok"]:
            print(
                "MATRIX_OK: "
                f"{matrix['summary']['rows_total']} advertised rows, "
                f"{matrix['summary']['dangerous_total']} consequential, "
                f"{matrix['summary']['read_only_total']} read, "
                f"{matrix['summary']['schema_valid_total']} valid schemas"
            )
            return 0
        for defect in matrix["checks"]["defects"]:
            print(f"DEFECT: {defect}", file=sys.stderr)
        return 1
    return 0 if matrix["checks"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
