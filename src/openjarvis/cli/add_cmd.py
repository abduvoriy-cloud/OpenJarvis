"""``jarvis add`` — quick MCP server setup.

``jarvis add <server>`` writes a per-server config file under
``~/.openjarvis/mcp/<server>.json`` **and** registers the server in the
``mcp-servers.json`` list that ``[tools.mcp] servers`` points at, so the
server is actually loaded on the next agent run.  Both stdio command
templates and Streamable HTTP servers (e.g. Home Assistant) are supported.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import click
from rich.console import Console

from openjarvis.core.config import DEFAULT_CONFIG_DIR

_MCP_CONFIG_DIR = DEFAULT_CONFIG_DIR / "mcp"
# Keep in sync with ``[tools.mcp] servers = "mcp-servers.json"`` in config.toml.
_MCP_SERVERS_FILE = DEFAULT_CONFIG_DIR / "mcp-servers.json"


# Known MCP server templates.
#
# ``transport`` is either ``"stdio"`` (default; ``command`` + ``args``) or
# ``"http"`` (Streamable HTTP; ``url`` + optional ``token``).  Every template
# carries the legacy keys so third-party listing code keeps working.
_MCP_TEMPLATES: dict[str, dict[str, Any]] = {
    "github": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "env_key": "GITHUB_PERSONAL_ACCESS_TOKEN",
        "description": "GitHub API (repos, issues, PRs)",
    },
    "filesystem": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem"],
        "env_key": None,
        "description": "Local filesystem operations",
    },
    "slack": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-slack"],
        "env_key": "SLACK_BOT_TOKEN",
        "description": "Slack workspace integration",
    },
    "postgres": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-postgres"],
        "env_key": "POSTGRES_CONNECTION_STRING",
        "description": "PostgreSQL database",
    },
    "brave-search": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-brave-search"],
        "env_key": "BRAVE_API_KEY",
        "description": "Brave web search",
    },
    "memory": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-memory"],
        "env_key": None,
        "description": "Knowledge graph memory",
    },
    "puppeteer": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-puppeteer"],
        "env_key": None,
        "description": "Browser automation via Puppeteer",
    },
    "google-maps": {
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-google-maps"],
        "env_key": "GOOGLE_MAPS_API_KEY",
        "description": "Google Maps API",
    },
    "home-assistant": {
        "transport": "http",
        "url": "http://homeassistant.local:8123/api/mcp",
        "command": None,
        "args": [],
        "env_key": "HOME_ASSISTANT_TOKEN",
        "description": "Home Assistant smart home (lights, switches, climate)",
    },
}


def _register_in_servers_file(
    server_name: str, server_config: dict[str, Any]
) -> tuple[Path | None, str | None]:
    """Upsert *server_name* in the shared ``mcp-servers.json`` list.

    Existing entries (for other servers) are preserved byte-for-byte in
    intent: only the entry with the same ``name`` is replaced.  Returns
    ``(path, error)``; ``path`` is ``None`` when the file could not be read
    or written, and the caller should warn rather than silently drop the
    server from the registry.
    """
    path = Path(_MCP_SERVERS_FILE)
    servers: list[Any] = []
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8")
            loaded = json.loads(raw) if raw.strip() else []
        except (OSError, ValueError) as exc:
            return None, f"could not read {path}: {exc}"
        if isinstance(loaded, dict):
            loaded = [loaded]
        if not isinstance(loaded, list):
            return None, f"{path} is not a JSON list of server objects"
        servers = loaded

    entry = dict(server_config)
    entry["name"] = server_name

    merged: list[Any] = []
    replaced = False
    for item in servers:
        if isinstance(item, dict) and item.get("name") == server_name:
            if not replaced:
                merged.append(entry)
                replaced = True
            continue
        merged.append(item)
    if not replaced:
        merged.append(entry)

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        return None, f"could not write {path}: {exc}"
    return path, None


@click.command()
@click.argument("server_name")
@click.option(
    "--key",
    "--token",
    "key",
    default=None,
    help="API key or token for the server (or set the template env var).",
)
@click.option(
    "--url",
    default=None,
    help="Server URL for HTTP MCP servers (e.g. home-assistant).",
)
@click.option(
    "--args",
    "extra_args",
    default=None,
    help="Additional arguments (comma-separated).",
)
@click.option(
    "--no-register",
    is_flag=True,
    default=False,
    help="Write only the per-server file; do not add it to mcp-servers.json.",
)
def add(
    server_name: str,
    key: str | None,
    url: str | None,
    extra_args: str | None,
    no_register: bool,
) -> None:
    """Add an MCP server configuration.

    Quick setup for common MCP servers:

      jarvis add github --key TOKEN
      jarvis add filesystem --args /path/to/allowed/dir
      jarvis add home-assistant --url https://home.local:8123/api/mcp --key TOKEN

    Known servers: github, filesystem, slack, postgres, brave-search,
    memory, puppeteer, google-maps, home-assistant

    For home-assistant the token may be passed with --key or supplied through
    the HOME_ASSISTANT_TOKEN environment variable; it is never printed.
    """
    console = Console(stderr=True)

    template = _MCP_TEMPLATES.get(server_name)
    if template is None:
        console.print(f"[red]Unknown MCP server: {server_name}[/red]")
        console.print("[dim]Known servers:[/dim]")
        for name, tmpl in _MCP_TEMPLATES.items():
            console.print(f"  [cyan]{name}[/cyan] — {tmpl['description']}")
        sys.exit(1)

    transport = template.get("transport", "stdio")
    env_key = template.get("env_key")

    if transport == "http":
        if extra_args:
            console.print(
                "[red]--args is only supported for command (stdio) MCP servers.[/red]"
            )
            sys.exit(1)
        resolved_url = (url or template.get("url") or "").strip()
        if not resolved_url:
            console.print("[red]This server requires --url.[/red]")
            sys.exit(1)
        config: dict[str, Any] = {"name": server_name, "url": resolved_url}
        token = key or (os.environ.get(env_key) if env_key else None)
        if token:
            config["token"] = token
        elif env_key:
            console.print(
                f"[yellow]Tip: Pass --key (or set {env_key}) so the server"
                " can authenticate; adjust the URL with --url if needed.[/yellow]"
            )
    else:
        if url:
            console.print(
                "[red]--url is only supported for HTTP MCP servers"
                " (e.g. home-assistant).[/red]"
            )
            sys.exit(1)
        # Build server config
        config = {
            "name": server_name,
            "command": template["command"],
            "args": list(template["args"]),
        }

        # Add extra args
        if extra_args:
            config["args"].extend(a.strip() for a in extra_args.split(","))

        # Handle API key
        env: dict[str, str] = {}
        resolved_key = key or (os.environ.get(env_key) if env_key else None)
        if env_key:
            if resolved_key:
                env[env_key] = resolved_key
            else:
                console.print(
                    f"[yellow]Tip: Pass --key to set {env_key},"
                    " or set it as an environment variable.[/yellow]"
                )
        if env:
            config["env"] = env

    # Save the per-server file (backward-compatible location)
    _MCP_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config_file = _MCP_CONFIG_DIR / f"{server_name}.json"
    config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")

    registered_path: Path | None = None
    register_error: str | None = None
    if not no_register:
        registered_path, register_error = _register_in_servers_file(
            server_name, config
        )

    console.print(
        f"[green]Added MCP server: {server_name}[/green]\n"
        f"  Config: {config_file}\n"
        f"  Description: {template['description']}"
    )
    if registered_path is not None:
        console.print(f"  Registered in: {registered_path}")
    elif register_error is not None:
        console.print(
            f"  [yellow]Not registered in mcp-servers.json: {register_error}[/yellow]"
        )
    if env_key and not (key or os.environ.get(env_key)):
        console.print(f"  [dim]Set {env_key} env var or re-run with --key[/dim]")
    if transport == "http":
        if config.get("token"):
            console.print(
                "  [dim]Token is stored locally in the config files and is not printed."
                " Restart Jarvis (or run a new `jarvis ask`) to load the server.[/dim]"
            )
        else:
            console.print(
                "  [yellow]No token was saved — the server will reject requests"
                " (HTTP 401). Create a long-lived token in Home Assistant and"
                " re-run with --key (or set HOME_ASSISTANT_TOKEN).[/yellow]"
            )


__all__ = ["add"]
