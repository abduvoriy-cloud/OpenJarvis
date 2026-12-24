"""Plugin/MCP manifest contract (OJ-P11-M02).

An MCP server (plugin) is untrusted by default.  Before any of its tools may be
exposed to an agent, the operator supplies a manifest that pins:

* plugin identity: ``name``, ``version`` and ``description``;
* the declared tool list, each with a risk class and an input schema;
* the capabilities the plugin may use (``permissions``);
* which declared ``read`` tools are allowlisted to run without a confirmation
  prompt (``allow_read_only``);
* a bounded per-call timeout (``timeout_seconds``).

Anything not declared is rejected.  Consequential tools always require
approval, and a ``read`` tool only skips approval when it is both declared
with ``risk: "read"`` and listed in ``allow_read_only``.  JSON schema ``$ref``
is rejected so validation never performs remote or recursive resolution, and
schemas/manifests are bounded in depth and size.

No marketplace, signing registry, or cloud MCP is part of this contract.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from openjarvis.security.capabilities import Capability

__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "MAX_MANIFEST_BYTES",
    "MAX_SCHEMA_DEPTH",
    "MAX_TIMEOUT_SECONDS",
    "MIN_TIMEOUT_SECONDS",
    "ManifestError",
    "PluginManifest",
    "ToolDeclaration",
    "ToolPolicy",
    "load_manifest",
    "parse_manifest",
    "validate_tool_arguments",
]

DEFAULT_TIMEOUT_SECONDS = 30.0
MIN_TIMEOUT_SECONDS = 0.1
MAX_TIMEOUT_SECONDS = 600.0
MAX_SCHEMA_DEPTH = 8
MAX_MANIFEST_BYTES = 64 * 1024
MAX_DESCRIPTION_LENGTH = 500
MAX_TOOLS = 256

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_KNOWN_CAPABILITIES = frozenset(cap.value for cap in Capability)

_MANIFEST_FIELDS = frozenset(
    {
        "name",
        "version",
        "description",
        "permissions",
        "timeout_seconds",
        "allow_read_only",
        "tools",
    }
)
_TOOL_FIELDS = frozenset(
    {
        "name",
        "description",
        "risk",
        "input_schema",
        "required_capabilities",
    }
)
_RISK_VALUES = frozenset({"read", "consequential"})
_EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}


class ManifestError(ValueError):
    """Raised when a plugin/MCP manifest is missing, malformed or unsafe."""


@dataclass(frozen=True)
class ToolDeclaration:
    """One manifest-declared MCP tool."""

    name: str
    description: str = ""
    risk: str = "consequential"
    input_schema: Mapping[str, Any] = field(default_factory=dict)
    required_capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolPolicy:
    """Effective policy for a tool name, derived from the manifest."""

    name: str
    declared: bool
    risk: str
    requires_confirmation: bool
    required_capabilities: tuple[str, ...] = ()
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    input_schema: Mapping[str, Any] = field(default_factory=dict)
    description: str = ""


@dataclass(frozen=True)
class PluginManifest:
    """Validated plugin/MCP manifest."""

    name: str
    version: str
    description: str
    permissions: tuple[str, ...]
    timeout_seconds: float
    allow_read_only: tuple[str, ...]
    tools: tuple[ToolDeclaration, ...]

    def tool_names(self) -> tuple[str, ...]:
        """Return declared tool names in manifest order."""
        return tuple(tool.name for tool in self.tools)

    def policy_for(self, name: str) -> ToolPolicy:
        """Return the effective policy for *name* (untrusted if undeclared)."""
        declaration = next((tool for tool in self.tools if tool.name == name), None)
        if declaration is None:
            return ToolPolicy(
                name=name,
                declared=False,
                risk="consequential",
                requires_confirmation=True,
                required_capabilities=self.permissions,
                timeout_seconds=self.timeout_seconds,
                input_schema=dict(_EMPTY_SCHEMA),
                description="",
            )

        capabilities = list(self.permissions)
        for capability in declaration.required_capabilities:
            if capability not in capabilities:
                capabilities.append(capability)

        auto_approved = (
            declaration.risk == "read" and name in self.allow_read_only
        )
        return ToolPolicy(
            name=name,
            declared=True,
            risk=declaration.risk,
            requires_confirmation=not auto_approved,
            required_capabilities=tuple(capabilities),
            timeout_seconds=self.timeout_seconds,
            input_schema=declaration.input_schema,
            description=declaration.description,
        )


# ---------------------------------------------------------------------------
# Parsing / validation
# ---------------------------------------------------------------------------


def _require_name(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _NAME_RE.fullmatch(value):
        raise ManifestError(
            f"{what} must match {_NAME_RE.pattern!r} (lowercase, max 64 chars)"
        )
    return value


def _require_version(value: Any) -> str:
    if not isinstance(value, str) or not _VERSION_RE.fullmatch(value):
        raise ManifestError("version must be a three-part semantic version (MAJOR.MINOR.PATCH)")
    return value


def _require_description(value: Any, what: str = "description") -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ManifestError(f"{what} must be a string")
    if len(value) > MAX_DESCRIPTION_LENGTH:
        raise ManifestError(
            f"{what} must be at most {MAX_DESCRIPTION_LENGTH} characters"
        )
    return value


def _require_timeout(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ManifestError("timeout_seconds must be a number")
    timeout = float(value)
    if timeout != timeout:  # NaN
        raise ManifestError("timeout_seconds must be finite")
    if timeout < MIN_TIMEOUT_SECONDS or timeout > MAX_TIMEOUT_SECONDS:
        raise ManifestError(
            f"timeout_seconds must be between {MIN_TIMEOUT_SECONDS} and "
            f"{MAX_TIMEOUT_SECONDS} seconds"
        )
    return timeout


def _require_capability_list(value: Any, what: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ManifestError(f"{what} must be a list of capability names")
    capabilities: list[str] = []
    for item in value:
        if not isinstance(item, str) or item not in _KNOWN_CAPABILITIES:
            raise ManifestError(f"{what} contains unknown capability {item!r}")
        if item not in capabilities:
            capabilities.append(item)
    return tuple(capabilities)


def _validate_schema_node(node: Any, path: str, depth: int) -> None:
    if depth > MAX_SCHEMA_DEPTH:
        raise ManifestError(
            f"{path}: schema nesting exceeds max depth {MAX_SCHEMA_DEPTH}"
        )
    if not isinstance(node, Mapping):
        raise ManifestError(f"{path}: schema node must be an object")
    if "$ref" in node:
        raise ManifestError(f"{path}: schema $ref is not allowed")

    properties = node.get("properties")
    if properties is not None:
        if not isinstance(properties, Mapping):
            raise ManifestError(f"{path}.properties: must be an object")
        for key, prop in properties.items():
            if not isinstance(key, str):
                raise ManifestError(f"{path}.properties: keys must be strings")
            _validate_schema_node(prop, f"{path}.properties.{key}", depth + 1)

    items = node.get("items")
    if items is not None:
        _validate_schema_node(items, f"{path}.items", depth + 1)

    additional = node.get("additionalProperties")
    if isinstance(additional, Mapping):
        _validate_schema_node(additional, f"{path}.additionalProperties", depth + 1)

    for combiner in ("allOf", "anyOf", "oneOf"):
        variants = node.get(combiner)
        if variants is not None:
            if not isinstance(variants, Sequence) or isinstance(variants, (str, bytes)):
                raise ManifestError(f"{path}.{combiner}: must be a list of schemas")
            for index, variant in enumerate(variants):
                _validate_schema_node(variant, f"{path}.{combiner}[{index}]", depth + 1)

    definitions = node.get("$defs")
    if definitions is not None:
        if not isinstance(definitions, Mapping):
            raise ManifestError(f"{path}.$defs: must be an object")
        for key, definition in definitions.items():
            _validate_schema_node(definition, f"{path}.$defs.{key}", depth + 1)


def _validate_schema(schema: Any, path: str) -> dict[str, Any]:
    if schema is None:
        return dict(_EMPTY_SCHEMA)
    if not isinstance(schema, Mapping):
        raise ManifestError(f"{path}: input_schema must be an object")
    _validate_schema_node(schema, path, 0)
    return dict(schema)


def _parse_tool(raw: Any, index: int) -> ToolDeclaration:
    where = f"tools[{index}]"
    if not isinstance(raw, Mapping):
        raise ManifestError(f"{where}: must be an object")
    unknown = set(raw) - _TOOL_FIELDS
    if unknown:
        raise ManifestError(f"{where}: unknown field(s) {sorted(unknown)}")
    if "name" not in raw:
        raise ManifestError(f"{where}: missing required field 'name'")
    name = _require_name(raw["name"], f"{where}.name")
    description = _require_description(raw.get("description"), f"{where}.description")
    risk = raw.get("risk", "consequential")
    if not isinstance(risk, str) or risk not in _RISK_VALUES:
        raise ManifestError(
            f"{where}.risk must be one of {sorted(_RISK_VALUES)}"
        )
    input_schema = _validate_schema(
        raw.get("input_schema"), f"{where}.input_schema"
    )
    capabilities = _require_capability_list(
        raw.get("required_capabilities"), f"{where}.required_capabilities"
    )
    return ToolDeclaration(
        name=name,
        description=description,
        risk=risk,
        input_schema=input_schema,
        required_capabilities=capabilities,
    )


def parse_manifest(data: Any) -> PluginManifest:
    """Validate a manifest mapping and return a :class:`PluginManifest`."""
    if not isinstance(data, Mapping):
        raise ManifestError("manifest must be a JSON object")
    unknown = set(data) - _MANIFEST_FIELDS
    if unknown:
        raise ManifestError(f"manifest: unknown field(s) {sorted(unknown)}")

    try:
        serialized = json.dumps(data, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ManifestError(f"manifest is not JSON-serializable: {exc}") from exc
    if len(serialized.encode("utf-8")) > MAX_MANIFEST_BYTES:
        raise ManifestError(
            f"manifest exceeds {MAX_MANIFEST_BYTES} bytes"
        )

    for required in ("name", "version", "tools"):
        if required not in data:
            raise ManifestError(f"manifest: missing required field '{required}'")

    name = _require_name(data["name"], "name")
    version = _require_version(data["version"])
    description = _require_description(data.get("description"))
    permissions = _require_capability_list(data.get("permissions"), "permissions")
    timeout_seconds = _require_timeout(
        data.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    )

    raw_tools = data["tools"]
    if not isinstance(raw_tools, Sequence) or isinstance(raw_tools, (str, bytes)):
        raise ManifestError("manifest.tools must be a list")
    if not raw_tools:
        raise ManifestError("manifest.tools must declare at least one tool")
    if len(raw_tools) > MAX_TOOLS:
        raise ManifestError(f"manifest.tools exceeds {MAX_TOOLS} tools")

    tools: list[ToolDeclaration] = []
    seen: set[str] = set()
    for index, raw_tool in enumerate(raw_tools):
        declaration = _parse_tool(raw_tool, index)
        if declaration.name in seen:
            raise ManifestError(
                f"manifest.tools: duplicate tool name {declaration.name!r}"
            )
        seen.add(declaration.name)
        tools.append(declaration)

    raw_allow = data.get("allow_read_only", [])
    if raw_allow is None:
        raw_allow = []
    if isinstance(raw_allow, (str, bytes)) or not isinstance(raw_allow, Sequence):
        raise ManifestError("allow_read_only must be a list of tool names")
    allow_read_only: list[str] = []
    risks = {tool.name: tool.risk for tool in tools}
    for item in raw_allow:
        if not isinstance(item, str):
            raise ManifestError("allow_read_only entries must be strings")
        if item not in risks:
            raise ManifestError(
                f"allow_read_only names undeclared tool {item!r}"
            )
        if risks[item] != "read":
            raise ManifestError(
                f"allow_read_only may only name declared read tools; "
                f"{item!r} has risk {risks[item]!r}"
            )
        if item not in allow_read_only:
            allow_read_only.append(item)

    return PluginManifest(
        name=name,
        version=version,
        description=description,
        permissions=permissions,
        timeout_seconds=timeout_seconds,
        allow_read_only=tuple(allow_read_only),
        tools=tuple(tools),
    )


def load_manifest(
    source: Any,
    *,
    base_dir: str | Path | None = None,
) -> PluginManifest:
    """Load a manifest from a mapping or a JSON file path.

    Relative paths are resolved against *base_dir* (which must exist) and may
    not escape it.  Files are limited to :data:`MAX_MANIFEST_BYTES` bytes.
    """
    if isinstance(source, Mapping):
        return parse_manifest(source)
    if not isinstance(source, (str, Path)):
        raise ManifestError("manifest source must be an object or a file path")

    raw_path = Path(source).expanduser()
    is_absolute = raw_path.is_absolute()
    if base_dir is not None:
        base = Path(base_dir).expanduser()
        if not base.exists():
            raise ManifestError(f"manifest base directory does not exist: {base}")
        base_resolved = base.resolve()
        candidate = raw_path if is_absolute else base_resolved / raw_path
    else:
        base_resolved = Path.cwd().resolve()
        candidate = raw_path if is_absolute else base_resolved / raw_path

    resolved = candidate.resolve()
    if not is_absolute:
        try:
            resolved.relative_to(base_resolved)
        except ValueError as exc:
            raise ManifestError(
                "manifest path escapes the base directory"
            ) from exc

    if not resolved.exists() or not resolved.is_file():
        raise ManifestError(f"manifest file not found: {resolved}")
    size = resolved.stat().st_size
    if size > MAX_MANIFEST_BYTES:
        raise ManifestError(
            f"manifest file exceeds {MAX_MANIFEST_BYTES} bytes ({size} bytes)"
        )
    try:
        text = resolved.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestError(f"cannot read manifest file: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"manifest is not valid JSON: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ManifestError("manifest must be a JSON object")
    return parse_manifest(data)


# ---------------------------------------------------------------------------
# Argument validation (bounded JSON-schema subset)
# ---------------------------------------------------------------------------


def _join_path(path: str, key: Any) -> str:
    return f"{path}.{key}" if path else str(key)


def _type_matches(expected: str, value: Any) -> bool:
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _validate_value(
    schema: Any,
    value: Any,
    path: str,
    errors: list[str],
) -> None:
    if not isinstance(schema, Mapping) or not schema:
        return
    if "$ref" in schema:
        errors.append(f"{path}: schema $ref is not allowed")
        return

    declared_type = schema.get("type")
    if isinstance(declared_type, str):
        if not _type_matches(declared_type, value):
            errors.append(
                f"{path}: expected type {declared_type!r}, "
                f"got {type(value).__name__}"
            )
            return
    elif isinstance(declared_type, list):
        allowed_types = [t for t in declared_type if isinstance(t, str)]
        if allowed_types and not any(_type_matches(t, value) for t in allowed_types):
            errors.append(
                f"{path}: expected one of types {allowed_types!r}, "
                f"got {type(value).__name__}"
            )
            return

    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        if not any(
            value == option and isinstance(option, bool) == isinstance(value, bool)
            for option in enum
        ):
            errors.append(f"{path}: value {value!r} is not in enum {enum!r}")
            return

    if isinstance(value, str):
        min_length = schema.get("minLength")
        if isinstance(min_length, int) and len(value) < min_length:
            errors.append(f"{path}: string shorter than minLength {min_length}")
        max_length = schema.get("maxLength")
        if isinstance(max_length, int) and len(value) > max_length:
            errors.append(f"{path}: string longer than maxLength {max_length}")
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            try:
                if re.search(pattern, value) is None:
                    errors.append(f"{path}: string does not match pattern")
            except re.error:
                errors.append(f"{path}: invalid pattern in schema")
        return

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        if isinstance(minimum, (int, float)) and value < minimum:
            errors.append(f"{path}: value below minimum {minimum}")
        maximum = schema.get("maximum")
        if isinstance(maximum, (int, float)) and value > maximum:
            errors.append(f"{path}: value above maximum {maximum}")
        return

    if isinstance(value, list):
        min_items = schema.get("minItems")
        if isinstance(min_items, int) and len(value) < min_items:
            errors.append(f"{path}: array shorter than minItems {min_items}")
        max_items = schema.get("maxItems")
        if isinstance(max_items, int) and len(value) > max_items:
            errors.append(f"{path}: array longer than maxItems {max_items}")
        items_schema = schema.get("items")
        if isinstance(items_schema, Mapping):
            for index, item in enumerate(value):
                _validate_value(
                    items_schema, item, f"{path}[{index}]", errors
                )
        return

    if isinstance(value, Mapping):
        properties = schema.get("properties")
        properties = properties if isinstance(properties, Mapping) else {}
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if isinstance(key, str) and key not in value:
                    errors.append(
                        f"{_join_path(path, key)}: missing required property"
                    )
        additional = schema.get("additionalProperties", False)
        for key, item in value.items():
            key_path = _join_path(path, key)
            if key in properties:
                _validate_value(properties[key], item, key_path, errors)
            elif additional is True:
                continue
            elif isinstance(additional, Mapping):
                _validate_value(additional, item, key_path, errors)
            else:
                errors.append(f"{key_path}: additional property not allowed")


def validate_tool_arguments(
    schema: Mapping[str, Any] | None,
    arguments: Any,
) -> list[str]:
    """Validate *arguments* against a declared tool input schema.

    Returns a list of human-readable errors (empty means valid).  Only the
    bounded JSON-schema subset used by the plugin contract is enforced:
    ``type``, ``properties``, ``required``, ``additionalProperties``,
    ``items``, ``enum``, ``minLength``/``maxLength``, ``pattern``,
    ``minimum``/``maximum`` and ``minItems``/``maxItems``.  Unknown properties
    are rejected unless ``additionalProperties`` is explicitly ``True``.
    """
    if not isinstance(schema, Mapping) or not schema:
        return []
    errors: list[str] = []
    _validate_value(schema, arguments, "", errors)
    return errors
