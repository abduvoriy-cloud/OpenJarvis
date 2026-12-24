"""``jarvis gateway start|stop|status|logs`` — multi-channel gateway management.

The gateway *is* the OpenJarvis server: ``jarvis serve`` mounts the channel
bridge, sessions, agent manager and scheduler together.  These commands
therefore drive the same background daemon as ``jarvis start|stop|status``
instead of maintaining a second, non-functional lifecycle.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import click


@click.group()
def gateway() -> None:
    """Manage the OpenJarvis multi-channel gateway."""


@gateway.command()
@click.option("--host", default=None, help="Bind address.")
@click.option("--port", default=None, type=int, help="Port number.")
@click.option("-e", "--engine", "engine_key", default=None, help="Engine backend.")
@click.option("-m", "--model", "model_name", default=None, help="Default model.")
@click.option("-a", "--agent", "agent_name", default=None, help="Agent type.")
@click.option(
    "--install",
    is_flag=True,
    help="Generate and enable systemd/launchd service",
)
def start(
    host: str | None,
    port: int | None,
    engine_key: str | None,
    model_name: str | None,
    agent_name: str | None,
    install: bool,
) -> None:
    """Start the gateway daemon (server + channels + scheduler)."""
    if install:
        import platform as plat

        from openjarvis.daemon.service import (
            generate_launchd_plist,
            generate_systemd_service,
        )

        if plat.system() == "Darwin":
            plist_path = (
                Path.home() / "Library/LaunchAgents/com.openjarvis.gateway.plist"
            )
            generate_launchd_plist(plist_path)
            click.echo(f"Wrote {plist_path}")
            subprocess.run(
                ["launchctl", "load", str(plist_path)],
                check=False,
            )
        else:
            service_path = (
                Path.home() / ".config/systemd/user/openjarvis-gateway.service"
            )
            generate_systemd_service(service_path)
            click.echo(f"Wrote {service_path}")
            subprocess.run(
                ["systemctl", "--user", "daemon-reload"],
                check=False,
            )
            subprocess.run(
                ["systemctl", "--user", "enable", "--now", "openjarvis-gateway"],
                check=False,
            )
        return

    from openjarvis.cli.daemon_cmd import start as daemon_start

    daemon_start.callback(
        host=host,
        port=port,
        engine_key=engine_key,
        model_name=model_name,
        agent_name=agent_name,
    )


@gateway.command()
def stop() -> None:
    """Stop the running gateway daemon."""
    from openjarvis.cli.daemon_cmd import stop as daemon_stop

    daemon_stop.callback()


@gateway.command()
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    default=False,
    help="Output gateway and component status as JSON.",
)
def status(json_output: bool) -> None:
    """Check gateway status (server, channels, scheduler components)."""
    from openjarvis.cli.daemon_cmd import status as daemon_status

    daemon_status.callback(json_output=json_output)


@gateway.command()
@click.option("--lines", default=50, show_default=True, help="Number of log lines.")
def logs(lines: int) -> None:
    """Show recent gateway log lines."""
    from openjarvis.cli.daemon_cmd import _LOG_FILE

    click.echo(f"Gateway log: {_LOG_FILE}")
    if not Path(_LOG_FILE).exists():
        click.echo("No log file yet.")
        return
    with open(_LOG_FILE, "r", encoding="utf-8", errors="replace") as handle:
        tail = handle.readlines()[-max(1, int(lines)):]
    click.echo("".join(tail), nl=False)
