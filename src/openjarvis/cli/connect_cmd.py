"""``jarvis connect`` -- manage data source connections."""

from __future__ import annotations

import click
from rich.console import Console
from rich.table import Table


def _list_sources(registry: object) -> None:
    """Print a Rich table of registered connectors and their sync status."""
    console = Console()
    items = registry.items()  # type: ignore[attr-defined]

    if not items:
        console.print("[yellow]No connectors registered.[/yellow]")
        return

    table = Table(title="Connected Sources")
    table.add_column("Source", style="cyan")
    table.add_column("Type", style="magenta")
    table.add_column("Status", style="green")

    for key, connector_cls in items:
        # Try to instantiate with no args to check status (best-effort)
        try:
            instance = connector_cls()
            connected = instance.is_connected()
            status = "connected" if connected else "disconnected"
            auth_type = getattr(connector_cls, "auth_type", "unknown")
        except Exception:  # noqa: BLE001
            status = "unknown"
            auth_type = getattr(connector_cls, "auth_type", "unknown")

        table.add_row(key, auth_type, status)

    console.print(table)


def _disconnect_source(registry: object, source: str) -> None:
    """Find and disconnect a registered source connector."""
    console = Console()

    if not registry.contains(source):  # type: ignore[attr-defined]
        console.print(f"[red]Unknown source: {source}[/red]")
        return

    connector_cls = registry.get(source)  # type: ignore[attr-defined]
    try:
        instance = connector_cls()
        instance.disconnect()
        console.print(f"[green]Disconnected {source}.[/green]")
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Failed to disconnect {source}: {exc}[/red]")


def _instantiate_sync_connector(connector_cls: object, path: str = "") -> object:
    """Build a connector instance for sync, applying a filesystem path if given."""
    if path:
        try:
            return connector_cls(vault_path=path)  # type: ignore[operator]
        except TypeError:
            try:
                return connector_cls(path)  # type: ignore[operator]
            except TypeError:
                pass
    return connector_cls()  # type: ignore[operator]


def _sync_sources(
    registry: object,
    source: str = "",
    path: str = "",
) -> None:
    """Run an incremental sync through the same pipeline the server uses.

    With *source* only that connector is synced; otherwise every registered
    connector is considered and disconnected ones are skipped. Each source's
    chunks are indexed into the configured ``KnowledgeStore`` and its
    checkpoint is stored in ``sync_state.db`` so the next run resumes.
    """
    console = Console()

    if source and not registry.contains(source):  # type: ignore[attr-defined]
        console.print(f"[red]Unknown source: {source}[/red]")
        console.print(
            "[yellow]Available sources: "
            + ", ".join(registry.keys())  # type: ignore[attr-defined]
            + "[/yellow]"
        )
        raise SystemExit(1)

    if source:
        items = [(source, registry.get(source))]  # type: ignore[attr-defined]
    else:
        items = list(registry.items())  # type: ignore[attr-defined]

    if not items:
        console.print("[yellow]No connectors registered.[/yellow]")
        return

    from openjarvis.connectors.embeddings import default_embedder
    from openjarvis.connectors.pipeline import IngestionPipeline
    from openjarvis.connectors.store import KnowledgeStore
    from openjarvis.connectors.sync_engine import SyncEngine

    try:
        embedder = default_embedder()
    except Exception:  # noqa: BLE001 - a missing daemon must not block sync
        embedder = None
    if embedder is None:
        console.print(
            "[yellow]No embedding model reachable - indexing lexical-only "
            "(BM25). Run `ollama pull nomic-embed-text` to enable hybrid "
            "search.[/yellow]"
        )

    synced = 0
    skipped = 0
    failed = 0
    total_chunks = 0

    with KnowledgeStore() as store:
        pipeline = IngestionPipeline(store, embedder=embedder)
        with SyncEngine(pipeline=pipeline) as engine:
            for key, connector_cls in items:
                try:
                    instance = _instantiate_sync_connector(
                        connector_cls,
                        path if key == source else "",
                    )
                    if not instance.is_connected():  # type: ignore[attr-defined]
                        console.print(f"[dim]{key}: not connected - skipped[/dim]")
                        skipped += 1
                        continue
                    chunks = engine.sync(instance)  # type: ignore[arg-type]
                except Exception as exc:  # noqa: BLE001 - report and continue
                    console.print(f"[red]{key}: sync failed: {exc}[/red]")
                    failed += 1
                    continue
                console.print(f"[green]{key}: {chunks} chunks indexed[/green]")
                synced += 1
                total_chunks += chunks

    if source and skipped and not synced and not failed:
        raise SystemExit(1)
    if failed:
        console.print(
            f"[red]Sync finished with {failed} failure(s): "
            f"{synced} source(s) synced, {total_chunks} chunk(s) indexed.[/red]"
        )
        raise SystemExit(1)
    console.print(
        f"[green]Sync complete:[/green] {synced} source(s) synced, "
        f"{total_chunks} chunk(s) indexed"
        + (f", {skipped} skipped." if skipped else ".")
    )


def _connect_source(registry: object, source: str, path: str = "") -> None:
    """Route connector setup by auth_type."""
    console = Console()

    if not registry.contains(source):  # type: ignore[attr-defined]
        console.print(f"[red]Unknown source: {source}[/red]")
        console.print(
            "[yellow]Available sources: "
            + ", ".join(registry.keys())  # type: ignore[attr-defined]
            + "[/yellow]"
        )
        return

    connector_cls = registry.get(source)  # type: ignore[attr-defined]
    auth_type = getattr(connector_cls, "auth_type", "")

    if auth_type == "filesystem":
        # Filesystem connectors (e.g. Obsidian) need a path
        if not path:
            console.print(
                f"[red]{source} requires a --path argument (e.g. --path ~/vault).[/red]"
            )
            return
        try:
            instance = connector_cls(vault_path=path)
        except TypeError:
            try:
                instance = connector_cls(path)
            except Exception as exc:  # noqa: BLE001
                console.print(f"[red]Failed to create {source} connector: {exc}[/red]")
                return

        if instance.is_connected():
            console.print(f"[green]{source} connected at path: {path}[/green]")
        else:
            console.print(
                f"[red]{source}: path '{path}' does not exist or is not accessible."
                "[/red]"
            )

    elif auth_type == "oauth":
        # OAuth connectors — auto-open browser + catch callback
        from openjarvis.connectors.oauth import (
            get_client_credentials,
            get_provider_for_connector,
            run_connector_oauth,
            save_client_credentials,
        )

        try:
            instance = connector_cls()
            if instance.is_connected():
                console.print(f"[green]{source} is already connected.[/green]")
                return

            provider = get_provider_for_connector(source)
            if provider is None:
                console.print(f"[red]No OAuth provider configured for {source}.[/red]")
                return

            creds = get_client_credentials(provider)
            client_id = creds[0] if creds else ""
            client_secret = creds[1] if creds else ""

            if not client_id or not client_secret:
                console.print(f"[cyan]First-time setup for {source}.[/cyan]")
                console.print(
                    f"[yellow]Create an OAuth app at: {provider.setup_url}[/yellow]"
                )
                console.print(f"[dim]{provider.setup_hint}[/dim]")
                client_id = click.prompt("Client ID")
                client_secret = click.prompt("Client Secret")
                save_client_credentials(provider, client_id, client_secret)

            run_connector_oauth(source, client_id, client_secret)
            console.print(f"[green]{source} authorised successfully.[/green]")
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]OAuth flow failed for {source}: {exc}[/red]")

    elif auth_type == "token":
        # Token-based connectors — delegate to the connector's own credential
        # setter so the right file name/keys are written and the secret is
        # validated before it is persisted.
        try:
            instance = connector_cls()
            if instance.is_connected():
                console.print(f"[green]{source} is already connected.[/green]")
                return

            set_token = getattr(instance, "set_token", None)
            configure = getattr(instance, "configure", None)

            if callable(set_token):
                token = click.prompt(
                    f"Enter your {source} personal access token",
                    hide_input=True,
                )
                set_token(token)
            elif callable(configure):
                api_key = click.prompt(
                    f"Enter your {source} API key", hide_input=True
                )
                location = click.prompt(
                    "Enter your location (e.g. Tashkent,UZ)"
                )
                configure(api_key=api_key, location=location)
            else:
                # Generic token connector without a setter: persist the token
                # next to the other connector credentials.
                from pathlib import Path

                from openjarvis.connectors.oauth import save_tokens
                from openjarvis.core.config import DEFAULT_CONFIG_DIR

                token = click.prompt(
                    f"Enter your {source} personal access token",
                    hide_input=True,
                )
                token_file = (
                    Path(DEFAULT_CONFIG_DIR) / "connectors" / f"{source}.json"
                )
                save_tokens(str(token_file), {"token": token})

            if instance.is_connected():
                console.print(f"[green]{source} connected successfully.[/green]")
            else:
                console.print(
                    f"[red]Token setup for {source} did not persist a "
                    "credential.[/red]"
                )
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]Token setup failed for {source}: {exc}[/red]")

    else:
        # Generic / bridge connectors
        try:
            instance = connector_cls()
            connected = instance.is_connected()
            status = "connected" if connected else "disconnected"
            console.print(f"{source} status: {status}")
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]Failed to connect {source}: {exc}[/red]")


@click.group(invoke_without_command=True)
@click.argument("source", required=False)
@click.option(
    "--list",
    "list_sources",
    is_flag=True,
    help="List connected sources and sync status.",
)
@click.option(
    "--sync",
    "trigger_sync",
    is_flag=True,
    help="Trigger incremental sync: one named source, or all connected sources.",
)
@click.option(
    "--disconnect",
    "disconnect_source",
    default="",
    help="Disconnect a source.",
)
@click.option(
    "--path",
    default="",
    help="Path for filesystem connectors (e.g., Obsidian vault).",
)
@click.pass_context
def connect(
    ctx: click.Context,
    source: str | None,
    list_sources: bool,
    trigger_sync: bool,
    disconnect_source: str,
    path: str,
) -> None:
    """Manage data source connections (Gmail, Obsidian, etc.)."""
    # Lazy imports to avoid top-level side effects
    import openjarvis.connectors  # noqa: F401 — registers all connectors
    from openjarvis.core.registry import ConnectorRegistry

    if list_sources:
        _list_sources(ConnectorRegistry)
        return

    if trigger_sync:
        _sync_sources(ConnectorRegistry, source=source or "", path=path)
        return

    if disconnect_source:
        _disconnect_source(ConnectorRegistry, disconnect_source)
        return

    if source:
        _connect_source(ConnectorRegistry, source, path=path)
        return

    # No arguments — show help
    click.echo(ctx.get_help())
