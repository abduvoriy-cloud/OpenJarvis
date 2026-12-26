"""Shared helper for loading MCP server tools from a TOML config blob.

Used by ``cli/ask.py``, ``cli/serve.py``, ``system/builder.py`` and
``server/agent_manager_routes.py`` so each call site doesn't reimplement
the server-config → transport → client → discovered-tools pipeline.

The returned tuple of ``(tools, clients)`` is load-bearing: the caller
MUST hold a reference to ``clients`` for as long as the tools are used,
otherwise the MCP transport sessions get garbage-collected and the
underlying HTTP connections close mid-execution (see #461 adversarial
review). The recommended pattern is to stash the client list on the
agent so they share its lifetime:

    tools, mcp_clients = load_mcp_tools_from_config(config.tools.mcp)
    agent = AgentCls(tools=tools, ...)
    agent._mcp_clients = mcp_clients   # keep transports alive
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from openjarvis.core.types import ToolSpec  # noqa: F401
    from openjarvis.mcp.client import MCPClient
    from openjarvis.tools._stubs import BaseTool

logger = logging.getLogger(__name__)


def load_mcp_tools_from_config(
    mcp_cfg: Any,
    *,
    allowed_names: Optional[set[str]] = None,
    config_dir: Optional[Path] = None,
) -> tuple[list["BaseTool"], list["MCPClient"]]:
    """Load tools from every server in ``mcp_cfg.servers``.

    Returns ``(tools, clients)``. ``clients`` is the list of live
    ``MCPClient`` instances — keep a reference or the transports get
    GC'd. Failures in any single server are logged and that server is
    skipped; the rest are returned as a best-effort batch.

    ``servers`` is either inline JSON or a path to a JSON file, resolved
    exactly like ``SystemBuilder`` does via
    :func:`openjarvis.core.config.resolve_mcp_servers`. Relative paths are
    resolved against ``config_dir`` — pass ``config._config_dir`` — which
    defaults to the OpenJarvis home directory.

    ``allowed_names`` is an outer filter applied after each server's
    own include/exclude filter. Pass the caller's `--tools`/`enabled`
    list to honour CLI scoping; pass ``None`` to take every tool.

    Returns ``([], [])`` when mcp is disabled or no servers are
    configured — no exception, no warning.
    """
    # ``enabled`` and ``servers`` come from openjarvis.core.config's
    # MCPConfig dataclass; accept duck-typed equivalents for tests.
    enabled = getattr(mcp_cfg, "enabled", False)
    servers_blob = getattr(mcp_cfg, "servers", None)
    if not enabled or not servers_blob:
        return [], []

    try:
        if isinstance(servers_blob, str):
            from openjarvis.core.config import resolve_mcp_servers
            from openjarvis.core.paths import get_config_dir

            server_list = resolve_mcp_servers(
                servers_blob, config_dir or get_config_dir()
            )
        else:
            server_list = servers_blob
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        logger.warning("Failed to parse MCP servers config: %s", exc)
        return [], []
    if not isinstance(server_list, list):
        logger.warning(
            "MCP servers config is not a list (got %r) — skipping MCP discovery",
            type(server_list).__name__,
        )
        return [], []

    # Imported lazily so that `openjarvis.mcp.loader` can be imported
    # cheaply from CLI startup paths without dragging in the heavy MCP
    # client stack until something actually wants to discover tools.
    from openjarvis.mcp.client import MCPClient
    from openjarvis.mcp.manifest import ManifestError, load_manifest
    from openjarvis.mcp.transport import StdioTransport, StreamableHTTPTransport
    from openjarvis.tools.mcp_adapter import MCPToolProvider

    if config_dir is not None:
        manifest_base = Path(config_dir)
    else:
        from openjarvis.core.paths import get_config_dir

        manifest_base = get_config_dir()

    import concurrent.futures

    def _load_server(
        server_cfg: Any,
    ) -> tuple[list["BaseTool"], Optional["MCPClient"], Optional[tuple[str, Exception]]]:
        """Initialize one server and discover its tools.

        Returns ``(tools, client, failure)``. The failure tuple carries the
        server name and exception so the caller can log it in input order.
        A server that discovers no tools still returns its live client: the
        caller owns closing every connected server.
        """
        cfg: Any = None
        name = "<unparsed>"
        client = None
        try:
            cfg = json.loads(server_cfg) if isinstance(server_cfg, str) else server_cfg
            if not isinstance(cfg, dict):
                raise ValueError("server config must be an object")
            name = cfg.get("name", "<unnamed>")
            url = cfg.get("url")
            token = cfg.get("token")
            command = cfg.get("command", "")
            args = cfg.get("args", [])

            # A configured manifest is an untrusted-plugin allowlist contract:
            # an invalid manifest skips this server without affecting others.
            manifest = None
            if cfg.get("manifest") is not None:
                try:
                    manifest = load_manifest(
                        cfg.get("manifest"), base_dir=manifest_base
                    )
                except ManifestError as exc:
                    logger.warning(
                        "MCP server '%s' has an invalid manifest (%s) — skipping",
                        name,
                        exc,
                    )
                    return [], None, None

            if url:
                if manifest is not None:
                    transport = StreamableHTTPTransport(
                        url=url,
                        token=token,
                        request_timeout=manifest.timeout_seconds,
                    )
                else:
                    transport = StreamableHTTPTransport(url=url, token=token)
            elif command:
                if manifest is not None:
                    transport = StdioTransport(
                        command=[command] + args,
                        response_timeout=manifest.timeout_seconds,
                    )
                else:
                    transport = StdioTransport(command=[command] + args)
            else:
                logger.warning(
                    "MCP server '%s' has neither 'url' nor 'command' — skipping",
                    name,
                )
                return [], None, None

            client = MCPClient(transport)
            try:
                client.initialize()
            except Exception:
                # Not yet in `clients`, so nothing else will ever close it
                # (and the underlying subprocess/connection pool) if we
                # don't do it here (#753).
                try:
                    client.close()
                except Exception as cleanup_exc:
                    # Cleanup is best-effort here.  Preserve the initialize()
                    # exception as the discovery failure while still making a
                    # failed cleanup visible to operators.
                    logger.warning(
                        "Failed to close MCP client for '%s' after "
                        "initialization failed: %s",
                        name,
                        cleanup_exc,
                        exc_info=True,
                    )
                client = None
                raise

            if manifest is not None:
                provider = MCPToolProvider(
                    client, manifest=manifest, server_name=name
                )
            else:
                provider = MCPToolProvider(client)
            discovered = provider.discover()

            include_tools = set(cfg.get("include_tools", []))
            exclude_tools = set(cfg.get("exclude_tools", []))
            if include_tools:
                discovered = [t for t in discovered if t.spec.name in include_tools]
            if exclude_tools:
                discovered = [t for t in discovered if t.spec.name not in exclude_tools]
            if allowed_names is not None:
                discovered = [t for t in discovered if t.spec.name in allowed_names]

            logger.info(
                "Discovered %d MCP tools from server '%s'", len(discovered), name
            )
            return list(discovered), client, None
        except Exception as exc:  # per-server isolation
            if client is not None:
                try:
                    client.close()
                except Exception as cleanup_exc:
                    logger.warning(
                        "Failed to close MCP client for '%s' after "
                        "discovery failed: %s",
                        name,
                        cleanup_exc,
                        exc_info=True,
                    )
            return [], None, (name, exc)

    tools: list["BaseTool"] = []
    clients: list["MCPClient"] = []

    # Servers connect concurrently: a stdio server launched through npx can
    # take many seconds to answer ``initialize``, and doing that serially made
    # startup wait for the sum of every server. Input order is preserved so
    # tool ordering (and therefore prompts) stays deterministic.
    results: list[
        tuple[list["BaseTool"], Optional["MCPClient"], Optional[tuple[str, Exception]]]
    ]
    if len(server_list) > 1:
        max_workers = min(8, len(server_list))
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="mcp-load"
        ) as pool:
            results = list(pool.map(_load_server, server_list))
    else:
        results = [_load_server(server_cfg) for server_cfg in server_list]

    for discovered, client, failure in results:
        if failure is not None:
            name, exc = failure
            logger.warning("Failed to discover MCP tools from '%s': %s", name, exc)
            continue
        if client is not None:
            clients.append(client)
        tools.extend(discovered)

    return tools, clients
