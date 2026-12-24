"""``security.ssrf_protection`` used to be read by nothing.

The setting was declared in ``SecurityConfig`` and written into the generated
config template, but ``HttpRequestTool.execute`` called ``check_ssrf``
unconditionally and the tool was constructed with no arguments from every
surface. Now the tool carries an explicit ``ssrf_protection`` flag (default
on), the CLI / SystemBuilder / orchestrator pass the loaded value, and turning
it off is logged once per tool instance.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
import respx

from openjarvis.core.config import JarvisConfig, generate_default_toml, load_config
from openjarvis.tools._paths import http_request_kwargs
from openjarvis.tools.http_request import HttpRequestTool


def test_default_blocks_loopback():
    tool = HttpRequestTool()
    result = tool.execute(url="http://127.0.0.1:8765/data")
    assert result.success is False
    assert "SSRF protection blocked" in result.content


@respx.mock
def test_disabled_allows_loopback():
    respx.get("http://127.0.0.1:8765/data").mock(
        return_value=httpx.Response(200, text="local ok")
    )
    tool = HttpRequestTool(ssrf_protection=False)
    result = tool.execute(url="http://127.0.0.1:8765/data")
    assert result.success is True
    assert "local ok" in result.content


@respx.mock
def test_disabled_logs_one_warning_per_tool(caplog):
    respx.get("http://127.0.0.1:8765/data").mock(
        return_value=httpx.Response(200, text="ok")
    )
    tool = HttpRequestTool(ssrf_protection=False)
    with caplog.at_level(logging.WARNING, logger="openjarvis.tools.http_request"):
        tool.execute(url="http://127.0.0.1:8765/data")
        tool.execute(url="http://127.0.0.1:8765/data")
    warnings = [
        record.getMessage()
        for record in caplog.records
        if "SSRF protection is disabled" in record.getMessage()
    ]
    assert len(warnings) == 1, warnings
    assert "ssrf_protection" in warnings[0]


@respx.mock
def test_disabled_skips_redirect_hop_check():
    respx.get("https://public.example.com/start").mock(
        return_value=httpx.Response(
            302, headers={"location": "http://127.0.0.1:8765/secret"}
        )
    )
    respx.get("http://127.0.0.1:8765/secret").mock(
        return_value=httpx.Response(200, text="followed")
    )
    tool = HttpRequestTool(ssrf_protection=False)
    with patch(
        "openjarvis.tools.http_request.check_ssrf",
        side_effect=AssertionError("check_ssrf must not run when disabled"),
    ):
        result = tool.execute(url="https://public.example.com/start")
    assert result.success is True
    assert "followed" in result.content


def test_kwargs_default_to_protection_for_missing_config():
    assert http_request_kwargs(None) == {"ssrf_protection": True}
    assert http_request_kwargs(SimpleNamespace()) == {"ssrf_protection": True}
    assert http_request_kwargs(SimpleNamespace(security=SimpleNamespace())) == {
        "ssrf_protection": True
    }


def test_kwargs_forward_explicit_false():
    cfg = SimpleNamespace(security=SimpleNamespace(ssrf_protection=False))
    assert http_request_kwargs(cfg) == {"ssrf_protection": False}


def test_toml_setting_loads_and_template_keeps_default_on(tmp_path: Path):
    assert JarvisConfig().security.ssrf_protection is True
    assert "ssrf_protection = true" in generate_default_toml(
        JarvisConfig().hardware, engine="ollama"
    )

    config_path = tmp_path / "config.toml"
    config_path.write_text("[security]\nssrf_protection = false\n")
    cfg = load_config(config_path)
    assert cfg.security.ssrf_protection is False
    assert http_request_kwargs(cfg) == {"ssrf_protection": False}


@pytest.mark.parametrize("entry_point", ["cli_sdk", "system", "orchestrator"])
def test_every_config_aware_builder_binds_the_setting(entry_point, tmp_path):
    from openjarvis.core.registry import ToolRegistry

    cfg = JarvisConfig()
    cfg.security.ssrf_protection = False
    cfg.security.allowed_dirs = [str(tmp_path)]
    cfg.tools.enabled = "http_request"
    if not ToolRegistry.contains("http_request"):
        ToolRegistry.register_value("http_request", HttpRequestTool)

    if entry_point == "cli_sdk":
        from openjarvis.cli.ask import _build_tools

        tools = _build_tools(["http_request"], cfg, None, "")
    elif entry_point == "system":
        from openjarvis.system.builder import SystemBuilder

        tools = SystemBuilder(config=cfg)._resolve_tools(cfg, None, "", None)
    else:
        from openjarvis.system.orchestrator import QueryOrchestrator

        system = SimpleNamespace(config=cfg, memory_backend=None, engine=None, model="")
        tools = QueryOrchestrator(system)._build_tools(["http_request"])

    by_name = {tool.spec.name: tool for tool in tools}
    assert "http_request" in by_name
    assert by_name["http_request"]._ssrf_protection is False


def test_mcp_server_auto_discovery_forwards_the_setting():
    from openjarvis.core.registry import ToolRegistry
    from openjarvis.mcp.server import MCPServer

    if not ToolRegistry.contains("http_request"):
        ToolRegistry.register_value("http_request", HttpRequestTool)
    disabled = {
        tool.spec.name: tool
        for tool in MCPServer._auto_discover_tools(ssrf_protection=False)
    }
    enabled = {
        tool.spec.name: tool
        for tool in MCPServer._auto_discover_tools(ssrf_protection=True)
    }
    assert "http_request" in disabled
    assert disabled["http_request"]._ssrf_protection is False
    assert enabled["http_request"]._ssrf_protection is True
