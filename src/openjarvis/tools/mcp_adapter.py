"""MCP tool adapter — wraps external MCP server tools as native BaseTool instances."""

from __future__ import annotations

import logging
from typing import Any, List, Optional

from openjarvis.core.types import ToolResult
from openjarvis.mcp.client import MCPClient
from openjarvis.mcp.manifest import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_TIMEOUT_SECONDS,
    MIN_TIMEOUT_SECONDS,
    PluginManifest,
    ToolPolicy,
    validate_tool_arguments,
)
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    if "timeout" in type(exc).__name__.lower():
        return True
    message = str(exc).lower()
    return "timed out" in message or "timeout" in message


class MCPToolAdapter(BaseTool):
    """Wraps a single MCP-hosted tool as a native BaseTool.

    This adapter enables tools discovered from external MCP servers to
    be used seamlessly within OpenJarvis agents via the ``ToolExecutor``.

    External tools are untrusted by default (``is_local = False`` so output is
    scanned for prompt injection and outbound arguments pass the boundary
    guard), require confirmation unless a manifest explicitly allowlists a
    declared read-only tool, and validate arguments against the pinned schema
    before contacting the server.

    Parameters
    ----------
    client:
        The ``MCPClient`` connected to the external MCP server.
    tool_spec:
        The ``ToolSpec`` describing this tool (from ``MCPClient.list_tools()``).
    manifest:
        Optional validated :class:`PluginManifest` pinning schema, policy and
        timeout for this server.
    policy:
        Effective :class:`ToolPolicy` for this tool (derived from *manifest*).
    server_name:
        Operator-assigned MCP server name for metadata/audit.
    """

    tool_id = "mcp_adapter"
    is_local = False

    def __init__(
        self,
        client: MCPClient,
        tool_spec: ToolSpec,
        *,
        manifest: Optional[PluginManifest] = None,
        policy: Optional[ToolPolicy] = None,
        server_name: str = "",
    ) -> None:
        self._client = client
        self._manifest = manifest
        self._policy = policy
        self._server_name = server_name or (
            manifest.name if manifest is not None else ""
        )
        self._base_metadata = self._build_metadata(tool_spec)
        self._spec = self._build_spec(tool_spec)

    def _build_spec(self, tool_spec: ToolSpec) -> ToolSpec:
        parameters = dict(tool_spec.parameters or {})
        required_capabilities = list(tool_spec.required_capabilities)
        description = tool_spec.description
        requires_confirmation = True

        if self._policy is not None:
            requires_confirmation = self._policy.requires_confirmation
            required_capabilities = list(self._policy.required_capabilities)
            if self._policy.declared:
                parameters = dict(self._policy.input_schema or {})
                if self._policy.description:
                    description = self._policy.description

        if self._manifest is not None:
            timeout = self._manifest.timeout_seconds
        else:
            raw_timeout = tool_spec.timeout_seconds
            if not isinstance(raw_timeout, (int, float)) or raw_timeout <= 0:
                raw_timeout = DEFAULT_TIMEOUT_SECONDS
            timeout = max(
                MIN_TIMEOUT_SECONDS, min(float(raw_timeout), MAX_TIMEOUT_SECONDS)
            )

        return ToolSpec(
            name=tool_spec.name,
            description=description,
            parameters=parameters,
            category=tool_spec.category,
            cost_estimate=tool_spec.cost_estimate,
            latency_estimate=tool_spec.latency_estimate,
            requires_confirmation=requires_confirmation,
            timeout_seconds=timeout,
            required_capabilities=required_capabilities,
            metadata=dict(self._base_metadata),
        )

    def _build_metadata(self, tool_spec: ToolSpec) -> dict[str, Any]:
        metadata = dict(tool_spec.metadata)
        metadata["untrusted"] = True
        metadata["mcp_server"] = self._server_name
        metadata["risk"] = (
            self._policy.risk
            if self._policy is not None
            else "consequential"
        )
        if self._manifest is not None:
            metadata["plugin"] = self._manifest.name
            metadata["plugin_version"] = self._manifest.version
        return metadata

    @property
    def spec(self) -> ToolSpec:
        return self._spec

    def execute(self, **params: Any) -> ToolResult:
        """Validate arguments and execute the remote MCP tool."""
        schema = self._spec.parameters or {}
        if isinstance(schema, dict) and schema:
            errors = validate_tool_arguments(schema, params)
            if errors:
                return ToolResult(
                    tool_name=self._spec.name,
                    content=(
                        f"Invalid arguments for MCP tool '{self._spec.name}': "
                        + "; ".join(errors)
                    ),
                    success=False,
                    metadata={
                        **self._base_metadata,
                        "schema_validation_failed": True,
                        "failure_category": "invalid_input",
                    },
                )

        try:
            result = self._client.call_tool(self._spec.name, params)
            if not isinstance(result, dict):
                raise TypeError(
                    f"unexpected MCP response type {type(result).__name__}"
                )
            content_parts = result.get("content", [])
            text = "\n".join(
                p.get("text", "") for p in content_parts if isinstance(p, dict)
            )
            if result.get("isError", False):
                content = text or "MCP tool error"
                if not content.startswith("MCP tool error"):
                    content = f"MCP tool error: {content}"
                return ToolResult(
                    tool_name=self._spec.name,
                    content=content,
                    success=False,
                    metadata={
                        **self._base_metadata,
                        "mcp_error": True,
                        "failure_category": "mcp_error",
                    },
                )
            return ToolResult(
                tool_name=self._spec.name,
                content=text,
                success=True,
                metadata=dict(self._base_metadata),
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self._spec.name,
                content=f"MCP tool error: {exc}",
                success=False,
                metadata={
                    **self._base_metadata,
                    "mcp_error": True,
                    "failure_category": (
                        "timeout" if _is_timeout_error(exc) else "mcp_error"
                    ),
                },
            )


class MCPToolProvider:
    """Discovers tools from an MCP server and returns BaseTool adapters.

    When a manifest is supplied, only tools declared by the manifest are
    exposed; anything the server advertises beyond the declaration is logged
    and rejected.

    Parameters
    ----------
    client:
        The ``MCPClient`` connected to the MCP server.
    manifest:
        Optional validated plugin manifest (allowlist + policy).
    server_name:
        Operator-assigned server name for metadata.
    """

    def __init__(
        self,
        client: MCPClient,
        *,
        manifest: Optional[PluginManifest] = None,
        server_name: str = "",
    ) -> None:
        self._client = client
        self._manifest = manifest
        self._server_name = server_name or (
            manifest.name if manifest is not None else ""
        )

    def discover(self) -> List[BaseTool]:
        """Discover available tools and return them as BaseTool adapters."""
        specs = self._client.list_tools()
        tools: List[BaseTool] = []
        for spec in specs:
            if self._manifest is not None:
                policy = self._manifest.policy_for(spec.name)
                if not policy.declared:
                    logger.warning(
                        "MCP server '%s' advertised undeclared tool '%s' — "
                        "rejected by manifest '%s'",
                        self._server_name or "<unnamed>",
                        spec.name,
                        self._manifest.name,
                    )
                    continue
                tools.append(
                    MCPToolAdapter(
                        self._client,
                        spec,
                        manifest=self._manifest,
                        policy=policy,
                        server_name=self._server_name,
                    )
                )
            else:
                tools.append(
                    MCPToolAdapter(
                        self._client, spec, server_name=self._server_name
                    )
                )
        return tools


__all__ = ["MCPToolAdapter", "MCPToolProvider"]
