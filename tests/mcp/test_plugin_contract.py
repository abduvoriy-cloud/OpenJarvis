"""Plugin/MCP manifest contract and local pilot tests (OJ-P11-M02).

Covers the untrusted-by-default extension contract:

* manifest fields (name, version, description, permissions, tools, allowlist,
  timeout) are validated strictly;
* discovered remote tools must be declared in the manifest (allowlist);
* arguments are validated against the declared input schema before any call;
* consequential calls require approval; only explicitly allowlisted ``read``
  tools may run without a confirmation prompt;
* manifest permissions map onto ToolSpec.required_capabilities so the RBAC
  policy gates remote tools;
* timeouts and server crashes return a failure result instead of stopping the
  agent, and an invalid manifest does not abort the remaining servers.

All servers here are local fixtures (simulated plugin); no network or
credentials are used.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.mcp.client import MCPClient
from openjarvis.mcp.manifest import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_SCHEMA_DEPTH,
    MAX_TIMEOUT_SECONDS,
    MIN_TIMEOUT_SECONDS,
    ManifestError,
    load_manifest,
    parse_manifest,
    validate_tool_arguments,
)
from openjarvis.mcp.protocol import MCPRequest, MCPResponse
from openjarvis.mcp.server import MCPServer
from openjarvis.mcp.transport import InProcessTransport, MCPTransport
from openjarvis.security.capabilities import CapabilityPolicy
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.mcp_adapter import MCPToolAdapter, MCPToolProvider

# ---------------------------------------------------------------------------
# Local pilot fixtures (simulated plugin)
# ---------------------------------------------------------------------------


class _PilotTool(BaseTool):
    """Small BaseTool used inside the local pilot MCP server."""

    tool_id = "pilot_tool"

    def __init__(
        self,
        name: str,
        schema: Dict[str, Any] | None = None,
        *,
        delay: float = 0.0,
        fail: bool = False,
    ) -> None:
        self._name = name
        self._schema = schema or {"type": "object", "properties": {}}
        self._delay = delay
        self._fail = fail
        self.calls: List[Dict[str, Any]] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self._name,
            description=f"pilot {self._name}",
            parameters=self._schema,
        )

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(dict(params))
        if self._delay:
            time.sleep(self._delay)
        if self._fail:
            raise RuntimeError("pilot tool crashed")
        return ToolResult(tool_name=self._name, content=f"{self._name}:ok")


_READ_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["query"],
    "additionalProperties": False,
}

_WRITE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "target": {"type": "string"},
        "count": {"type": "integer"},
        "mode": {"type": "string", "enum": ["append", "replace"]},
    },
    "required": ["target"],
}


def _manifest_data(**overrides: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "name": "pilot-local",
        "version": "1.2.3",
        "description": "Local MCP pilot (test fixture)",
        "permissions": ["tool:invoke"],
        "timeout_seconds": 5.0,
        "allow_read_only": ["pilot_read"],
        "tools": [
            {
                "name": "pilot_read",
                "description": "Read-only pilot tool",
                "risk": "read",
                "input_schema": _READ_SCHEMA,
            },
            {
                "name": "pilot_write",
                "description": "Consequential pilot tool",
                "risk": "consequential",
                "input_schema": _WRITE_SCHEMA,
                "required_capabilities": ["file:write"],
            },
            {
                "name": "pilot_slow",
                "description": "Slow read-only pilot tool",
                "risk": "read",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "pilot_crash",
                "description": "Crash simulation tool",
                "risk": "consequential",
                "input_schema": {"type": "object", "properties": {}},
            },
        ],
    }
    data.update(overrides)
    return data


def _make_pilot_tools() -> Dict[str, _PilotTool]:
    return {
        "pilot_read": _PilotTool("pilot_read", _READ_SCHEMA),
        "pilot_write": _PilotTool("pilot_write", _WRITE_SCHEMA),
        "pilot_slow": _PilotTool("pilot_slow", delay=0.6),
        "pilot_crash": _PilotTool("pilot_crash", fail=True),
        "pilot_undeclared": _PilotTool("pilot_undeclared"),
    }


def _pilot_provider(manifest_data: Dict[str, Any] | None = None):
    tools = _make_pilot_tools()
    server = MCPServer(list(tools.values()))
    transport = InProcessTransport(server)
    client = MCPClient(transport)
    client.initialize()
    manifest = parse_manifest(manifest_data or _manifest_data())
    provider = MCPToolProvider(client, manifest=manifest, server_name="pilot-local")
    return provider.discover(), tools, client


class _FlakyTransport(MCPTransport):
    """In-process transport that raises on tools/call for selected tools."""

    def __init__(self, server: MCPServer, *, crash_tools: set[str]) -> None:
        self._inner = InProcessTransport(server)
        self._crash_tools = set(crash_tools)

    def send(self, request: MCPRequest) -> MCPResponse:
        if request.method == "tools/call":
            name = request.params.get("name")
            if name in self._crash_tools:
                raise ConnectionError("simulated MCP server crash")
        return self._inner.send(request)

    def close(self) -> None:
        self._inner.close()


def _tool_call(name: str, arguments: Dict[str, Any] | None = None) -> ToolCall:
    return ToolCall(
        id=f"call-{name}",
        name=name,
        arguments=json.dumps(arguments or {}),
    )


# ---------------------------------------------------------------------------
# Manifest contract
# ---------------------------------------------------------------------------


class TestManifestContract:
    def test_valid_manifest_parses_and_builds_policies(self):
        manifest = parse_manifest(_manifest_data())
        assert manifest.name == "pilot-local"
        assert manifest.version == "1.2.3"
        assert manifest.timeout_seconds == 5.0
        assert sorted(manifest.tool_names()) == [
            "pilot_crash",
            "pilot_read",
            "pilot_slow",
            "pilot_write",
        ]

        read_policy = manifest.policy_for("pilot_read")
        assert read_policy.declared is True
        assert read_policy.risk == "read"
        assert read_policy.requires_confirmation is False
        assert "tool:invoke" in read_policy.required_capabilities

        slow_policy = manifest.policy_for("pilot_slow")
        assert slow_policy.risk == "read"
        # Declared read but NOT in allow_read_only -> still requires approval.
        assert slow_policy.requires_confirmation is True

        write_policy = manifest.policy_for("pilot_write")
        assert write_policy.risk == "consequential"
        assert write_policy.requires_confirmation is True
        assert "file:write" in write_policy.required_capabilities

        undeclared = manifest.policy_for("mystery_tool")
        assert undeclared.declared is False
        assert undeclared.requires_confirmation is True

    def test_defaults_are_untrusted(self):
        manifest = parse_manifest(
            {
                "name": "minimal",
                "version": "0.1.0",
                "tools": [{"name": "do_thing"}],
            }
        )
        policy = manifest.policy_for("do_thing")
        assert policy.risk == "consequential"
        assert policy.requires_confirmation is True
        assert manifest.timeout_seconds == DEFAULT_TIMEOUT_SECONDS
        assert manifest.allow_read_only == ()

    @pytest.mark.parametrize("field", ["name", "version", "tools"])
    def test_required_fields(self, field):
        data = _manifest_data()
        del data[field]
        with pytest.raises(ManifestError):
            parse_manifest(data)

    def test_rejects_non_mapping_and_unknown_fields(self):
        with pytest.raises(ManifestError):
            parse_manifest([])  # type: ignore[arg-type]
        data = _manifest_data()
        data["marketplace"] = "https://example.invalid"
        with pytest.raises(ManifestError):
            parse_manifest(data)

        data = _manifest_data()
        data["tools"][0]["signature"] = "ignored"
        with pytest.raises(ManifestError):
            parse_manifest(data)

    @pytest.mark.parametrize("bad_name", ["", "-bad", "bad name", "x" * 65, "a/b"])
    def test_rejects_invalid_plugin_name(self, bad_name):
        with pytest.raises(ManifestError):
            parse_manifest(_manifest_data(name=bad_name))

    @pytest.mark.parametrize("bad_version", ["", "1.0", "v1.0.0", "latest", "1.0.0.0"])
    def test_rejects_invalid_version(self, bad_version):
        with pytest.raises(ManifestError):
            parse_manifest(_manifest_data(version=bad_version))

    def test_rejects_empty_and_duplicate_tools(self):
        with pytest.raises(ManifestError):
            parse_manifest(_manifest_data(tools=[]))
        data = _manifest_data()
        data["tools"].append({"name": "pilot_read", "risk": "read"})
        with pytest.raises(ManifestError):
            parse_manifest(data)

    def test_rejects_unknown_capability_and_bad_risk(self):
        with pytest.raises(ManifestError):
            parse_manifest(_manifest_data(permissions=["root:everything"]))
        data = _manifest_data()
        data["tools"][1]["risk"] = "harmless"
        with pytest.raises(ManifestError):
            parse_manifest(data)
        data = _manifest_data()
        data["tools"][1]["required_capabilities"] = ["not:a:cap"]
        with pytest.raises(ManifestError):
            parse_manifest(data)

    def test_allow_read_only_must_name_declared_read_tools(self):
        with pytest.raises(ManifestError):
            parse_manifest(_manifest_data(allow_read_only=["pilot_write"]))
        with pytest.raises(ManifestError):
            parse_manifest(_manifest_data(allow_read_only=["missing_tool"]))

    @pytest.mark.parametrize(
        "bad_timeout", [0, -1, MAX_TIMEOUT_SECONDS + 1, "30", True]
    )
    def test_timeout_bounds_and_type(self, bad_timeout):
        with pytest.raises(ManifestError):
            parse_manifest(_manifest_data(timeout_seconds=bad_timeout))

    def test_timeout_edge_values_accepted(self):
        low = parse_manifest(_manifest_data(timeout_seconds=MIN_TIMEOUT_SECONDS))
        high = parse_manifest(_manifest_data(timeout_seconds=MAX_TIMEOUT_SECONDS))
        assert low.timeout_seconds == MIN_TIMEOUT_SECONDS
        assert high.timeout_seconds == MAX_TIMEOUT_SECONDS

    def test_schema_rejects_ref_and_excessive_depth(self):
        with pytest.raises(ManifestError):
            parse_manifest(
                _manifest_data(
                    tools=[
                        {
                            "name": "ref_tool",
                            "input_schema": {
                                "type": "object",
                                "properties": {"x": {"$ref": "http://evil"}},
                            },
                        }
                    ]
                )
            )
        deep: Dict[str, Any] = {"type": "string"}
        for _ in range(MAX_SCHEMA_DEPTH + 2):
            deep = {"type": "object", "properties": {"n": deep}}
        with pytest.raises(ManifestError):
            parse_manifest(
                _manifest_data(
                    tools=[{"name": "deep_tool", "input_schema": deep}]
                )
            )

    def test_load_manifest_from_file_and_guards(self, tmp_path: Path):
        good = tmp_path / "manifest.json"
        good.write_text(json.dumps(_manifest_data()), encoding="utf-8")
        manifest = load_manifest(good)
        assert manifest.name == "pilot-local"

        with pytest.raises(ManifestError):
            load_manifest("manifest.json", base_dir=tmp_path / "missing")
        with pytest.raises(ManifestError):
            load_manifest("../outside.json", base_dir=tmp_path)
        big = tmp_path / "big.json"
        big.write_text("{" + " " * (70 * 1024) + "}", encoding="utf-8")
        with pytest.raises(ManifestError):
            load_manifest(big)
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        with pytest.raises(ManifestError):
            load_manifest(bad)


class TestSchemaValidation:
    def test_valid_arguments_pass(self):
        assert validate_tool_arguments(_READ_SCHEMA, {"query": "hello"}) == []
        assert (
            validate_tool_arguments(
                _READ_SCHEMA, {"query": "hello", "tags": ["a", "b"]}
            )
            == []
        )

    def test_missing_required_and_extra_property(self):
        errors = validate_tool_arguments(_READ_SCHEMA, {})
        assert any("query" in e for e in errors)
        errors = validate_tool_arguments(_READ_SCHEMA, {"query": "x", "extra": 1})
        assert any("extra" in e for e in errors)

    def test_type_mismatch_enum_and_nested_array(self):
        assert validate_tool_arguments(_READ_SCHEMA, {"query": 5})
        assert validate_tool_arguments(
            _READ_SCHEMA, {"query": "x", "tags": ["ok", 3]}
        )
        assert validate_tool_arguments(
            _WRITE_SCHEMA, {"target": "a.txt", "count": True}
        )
        assert validate_tool_arguments(
            _WRITE_SCHEMA, {"target": "a.txt", "mode": "delete"}
        )
        assert (
            validate_tool_arguments(
                _WRITE_SCHEMA, {"target": "a.txt", "count": 2, "mode": "append"}
            )
            == []
        )


# ---------------------------------------------------------------------------
# Pilot discovery / registry
# ---------------------------------------------------------------------------


class TestPilotDiscovery:
    def test_pilot_tools_visible_in_registry_and_undeclared_rejected(self):
        tools, pilot_tools, _ = _pilot_provider()
        executor = ToolExecutor(tools)
        names = sorted(spec.name for spec in executor.available_tools())
        assert names == ["pilot_crash", "pilot_read", "pilot_slow", "pilot_write"]
        assert "pilot_undeclared" not in names

        adapters = {t.spec.name: t for t in tools}
        assert all(isinstance(t, MCPToolAdapter) for t in tools)
        assert all(t.is_local is False for t in tools)
        spec = adapters["pilot_read"].spec
        assert spec.metadata["untrusted"] is True
        assert spec.metadata["mcp_server"] == "pilot-local"
        assert spec.metadata["plugin"] == "pilot-local"
        assert spec.metadata["plugin_version"] == "1.2.3"

    def test_manifest_pins_schema_timeout_and_confirmation(self):
        tools, _, _ = _pilot_provider()
        by_name = {t.spec.name: t.spec for t in tools}
        assert by_name["pilot_read"].requires_confirmation is False
        assert by_name["pilot_write"].requires_confirmation is True
        assert by_name["pilot_write"].timeout_seconds == 5.0
        assert by_name["pilot_read"].parameters == _READ_SCHEMA
        assert "file:write" in by_name["pilot_write"].required_capabilities
        assert "tool:invoke" in by_name["pilot_write"].required_capabilities

    def test_adapter_without_manifest_is_untrusted_by_default(self):
        tools = _make_pilot_tools()
        server = MCPServer([tools["pilot_read"]])
        client = MCPClient(InProcessTransport(server))
        client.initialize()
        adapter = MCPToolProvider(client, server_name="legacy").discover()[0]
        assert adapter.spec.requires_confirmation is True
        assert adapter.is_local is False
        assert adapter.spec.timeout_seconds <= MAX_TIMEOUT_SECONDS


# ---------------------------------------------------------------------------
# Approval + capability gates
# ---------------------------------------------------------------------------


class TestPilotApprovalAndCapability:
    def test_consequential_call_requires_approval_and_does_not_run(self):
        tools, pilot_tools, _ = _pilot_provider()
        executor = ToolExecutor(tools)
        result = executor.execute(
            _tool_call("pilot_write", {"target": "a.txt"})
        )
        assert result.success is False
        assert result.metadata.get("blocked") is True
        assert "confirmation" in result.content.lower()
        assert pilot_tools["pilot_write"].calls == []

    def test_allowlisted_read_tool_runs_without_prompt(self):
        tools, pilot_tools, _ = _pilot_provider()
        executor = ToolExecutor(tools)
        result = executor.execute(_tool_call("pilot_read", {"query": "hello"}))
        assert result.success is True
        assert "pilot_read:ok" in result.content
        assert pilot_tools["pilot_read"].calls == [{"query": "hello"}]

    def test_read_tool_not_allowlisted_still_requires_approval(self):
        tools, pilot_tools, _ = _pilot_provider(
            _manifest_data(allow_read_only=[])
        )
        executor = ToolExecutor(tools)
        result = executor.execute(_tool_call("pilot_read", {"query": "hello"}))
        assert result.success is False
        assert result.metadata.get("blocked") is True
        assert pilot_tools["pilot_read"].calls == []

    def test_interactive_approval_allows_consequential_call(self):
        tools, pilot_tools, _ = _pilot_provider()
        executor = ToolExecutor(
            tools, interactive=True, confirm_callback=lambda prompt: True
        )
        result = executor.execute(
            _tool_call("pilot_write", {"target": "a.txt", "mode": "append"})
        )
        assert result.success is True
        assert "pilot_write:ok" in result.content
        assert pilot_tools["pilot_write"].calls == [
            {"target": "a.txt", "mode": "append"}
        ]
        assert result.metadata.get("confirmation", {}).get("status") in {
            "approved",
            "used",
        }

    def test_denied_approval_blocks_call(self):
        tools, pilot_tools, _ = _pilot_provider()
        executor = ToolExecutor(
            tools, interactive=True, confirm_callback=lambda prompt: False
        )
        result = executor.execute(
            _tool_call("pilot_write", {"target": "a.txt"})
        )
        assert result.success is False
        assert result.metadata.get("blocked") is True
        assert pilot_tools["pilot_write"].calls == []

    def test_manifest_permissions_map_to_capability_policy(self):
        tools, pilot_tools, _ = _pilot_provider()
        policy = CapabilityPolicy(default_deny=True)
        policy.grant("pilot", "tool:invoke")
        executor = ToolExecutor(
            tools,
            capability_policy=policy,
            agent_id="pilot",
            interactive=True,
            confirm_callback=lambda prompt: True,
        )
        denied = executor.execute(
            _tool_call("pilot_write", {"target": "a.txt"})
        )
        assert denied.success is False
        assert "file:write" in denied.content
        assert pilot_tools["pilot_write"].calls == []

        policy.grant("pilot", "file:write")
        allowed = executor.execute(
            _tool_call("pilot_write", {"target": "a.txt"})
        )
        assert allowed.success is True
        assert len(pilot_tools["pilot_write"].calls) == 1

    def test_invalid_arguments_blocked_before_server_call(self):
        tools, pilot_tools, _ = _pilot_provider()
        executor = ToolExecutor(tools)
        result = executor.execute(_tool_call("pilot_read", {"tags": ["x"]}))
        assert result.success is False
        assert result.metadata.get("schema_validation_failed") is True
        assert "query" in result.content
        assert pilot_tools["pilot_read"].calls == []

        wrong_type = executor.execute(
            _tool_call("pilot_read", {"query": 7})
        )
        assert wrong_type.success is False
        assert pilot_tools["pilot_read"].calls == []


# ---------------------------------------------------------------------------
# Timeout / crash isolation
# ---------------------------------------------------------------------------


class TestPilotIsolation:
    def test_timeout_returns_failure_and_next_call_works(self):
        manifest = parse_manifest(_manifest_data(timeout_seconds=0.2))
        tools = _make_pilot_tools()
        server = MCPServer([tools["pilot_slow"], tools["pilot_read"]])
        client = MCPClient(InProcessTransport(server))
        client.initialize()
        adapters = MCPToolProvider(
            client, manifest=manifest, server_name="pilot-local"
        ).discover()
        executor = ToolExecutor(adapters)

        result = executor.execute(
            _tool_call("pilot_read", {"query": "before"})
        )
        assert result.success is True

        # pilot_read is allowlisted read; pilot_slow is not, so approve it.
        executor2 = ToolExecutor(
            adapters, interactive=True, confirm_callback=lambda prompt: True
        )
        timed_out = executor2.execute(_tool_call("pilot_slow", {}))
        assert timed_out.success is False
        assert timed_out.metadata.get("failure_category") == "timeout"

        # The timed-out worker keeps its in-flight transport exchange until
        # the server answers; once it drains the same client is usable again.
        time.sleep(0.7)
        after = executor2.execute(_tool_call("pilot_read", {"query": "after"}))
        assert after.success is True

    def test_transport_crash_returns_failure_and_agent_continues(self):
        tools = _make_pilot_tools()
        server = MCPServer([tools["pilot_write"], tools["pilot_read"]])
        transport = _FlakyTransport(server, crash_tools={"pilot_write"})
        client = MCPClient(transport)
        client.initialize()
        manifest = parse_manifest(_manifest_data())
        adapters = MCPToolProvider(
            client, manifest=manifest, server_name="pilot-local"
        ).discover()
        executor = ToolExecutor(
            adapters, interactive=True, confirm_callback=lambda prompt: True
        )

        crashed = executor.execute(
            _tool_call("pilot_write", {"target": "a.txt"})
        )
        assert crashed.success is False
        assert "MCP tool error" in crashed.content
        assert crashed.metadata.get("mcp_error") is True

        after = executor.execute(_tool_call("pilot_read", {"query": "ok"}))
        assert after.success is True

    def test_server_tool_exception_isolated(self):
        tools, pilot_tools, _ = _pilot_provider()
        executor = ToolExecutor(
            tools, interactive=True, confirm_callback=lambda prompt: True
        )
        crashed = executor.execute(_tool_call("pilot_crash", {}))
        assert crashed.success is False
        assert "MCP tool error" in crashed.content
        assert crashed.metadata.get("mcp_error") is True

        after = executor.execute(_tool_call("pilot_read", {"query": "still-up"}))
        assert after.success is True
        assert len(pilot_tools["pilot_read"].calls) == 1

    def test_loader_rejects_invalid_manifest_without_aborting_other_servers(
        self, tmp_path: Path, caplog, monkeypatch
    ):
        from unittest.mock import MagicMock, patch

        from openjarvis.mcp.loader import load_mcp_tools_from_config

        bad_manifest = tmp_path / "bad.json"
        bad_manifest.write_text(
            json.dumps({"name": "bad", "version": "1.0.0", "tools": [], "extra": 1}),
            encoding="utf-8",
        )
        good_manifest = tmp_path / "good.json"
        good_manifest.write_text(
            json.dumps(_manifest_data(name="pilot-local")), encoding="utf-8"
        )

        cfg = MagicMock()
        cfg.enabled = True
        cfg.servers = json.dumps(
            [
                {
                    "name": "broken-manifest",
                    "command": "python",
                    "args": ["-m", "nothing"],
                    "manifest": "bad.json",
                },
                {
                    "name": "pilot-local",
                    "command": "python",
                    "args": ["pilot_server.py"],
                    "manifest": "good.json",
                },
            ]
        )

        good_client = MagicMock()
        good_client.initialize.return_value = None
        with (
            patch("openjarvis.core.paths.get_config_dir", return_value=tmp_path),
            patch("openjarvis.mcp.client.MCPClient") as MockClient,
            patch("openjarvis.mcp.transport.StdioTransport") as MockStdio,
            patch("openjarvis.tools.mcp_adapter.MCPToolProvider") as MockProvider,
        ):
            MockClient.side_effect = [good_client]
            MockProvider.return_value.discover.return_value = []
            with caplog.at_level("WARNING"):
                tools, clients = load_mcp_tools_from_config(cfg)

        assert tools == []
        assert clients == [good_client]
        # Invalid manifest server never created a transport or client.
        assert MockClient.call_count == 1
        assert MockStdio.call_count == 1
        call = MockStdio.call_args
        assert call.kwargs.get("response_timeout") == 5.0
        kwargs = MockProvider.call_args.kwargs
        assert kwargs.get("server_name") == "pilot-local"
        assert kwargs.get("manifest") is not None
        assert any("manifest" in rec.message.lower() for rec in caplog.records)

    def test_builder_discovery_applies_manifest_and_rejects_invalid(
        self, caplog
    ):
        from unittest.mock import MagicMock, patch

        from openjarvis.core.config import JarvisConfig
        from openjarvis.system.builder import SystemBuilder

        builder = SystemBuilder(config=JarvisConfig())
        client = MagicMock()
        with (
            patch("openjarvis.mcp.client.MCPClient", return_value=client),
            patch("openjarvis.mcp.transport.StdioTransport") as MockStdio,
            patch("openjarvis.tools.mcp_adapter.MCPToolProvider") as MockProvider,
        ):
            MockProvider.return_value.discover.return_value = []
            tools = builder._discover_external_mcp(
                {
                    "name": "pilot-local",
                    "command": "python",
                    "args": ["pilot_server.py"],
                    "manifest": _manifest_data(),
                }
            )
            assert tools == []
            assert MockStdio.call_args.kwargs.get("response_timeout") == 5.0
            kwargs = MockProvider.call_args.kwargs
            assert kwargs.get("server_name") == "pilot-local"
            assert kwargs.get("manifest") is not None
            assert builder._mcp_clients == [client]

            MockStdio.reset_mock()
            MockProvider.reset_mock()
            with caplog.at_level("WARNING"):
                rejected = builder._discover_external_mcp(
                    {
                        "name": "broken",
                        "command": "python",
                        "args": ["x.py"],
                        "manifest": {"name": "bad", "version": "1.0.0", "tools": []},
                    }
                )
            assert rejected == []
            MockStdio.assert_not_called()
            MockProvider.assert_not_called()
            assert any(
                "manifest" in rec.message.lower() for rec in caplog.records
            )
