"""``jarvis channel`` -- channel management commands."""

from __future__ import annotations

from typing import Any, Dict, Optional

import click
from rich.console import Console
from rich.table import Table

_CHANNEL_TYPE_HELP = (
    "Channel type (sendblue, telegram, discord, slack, webhook, email, "
    "whatsapp, whatsapp_baileys, signal, google_chat, irc, webchat, teams, "
    "matrix, mattermost, feishu, bluebubbles)."
)


def _get_channel(
    channel_type: str | None,
    config: Any,
) -> Any:
    """Resolve a channel backend by type.

    Resolution order: ``--channel-type`` flag >
    ``config.channel.default_channel`` > error.
    """
    import openjarvis.channels  # noqa: F401 -- trigger registration
    from openjarvis.core.registry import ChannelRegistry

    key = channel_type or config.channel.default_channel
    if not key:
        raise click.ClickException(
            "No channel type specified. Use --channel-type or set "
            "default_channel in [channel] config."
        )

    kwargs: Dict[str, Any] = {}
    if key == "telegram":
        tc = config.channel.telegram
        if tc.bot_token:
            kwargs["bot_token"] = tc.bot_token
    elif key == "discord":
        dc = config.channel.discord
        if dc.bot_token:
            kwargs["bot_token"] = dc.bot_token
    elif key == "slack":
        sc = config.channel.slack
        if sc.bot_token:
            kwargs["bot_token"] = sc.bot_token
        if sc.app_token:
            kwargs["app_token"] = sc.app_token
    elif key == "webhook":
        wc = config.channel.webhook
        if wc.url:
            kwargs["url"] = wc.url
        if wc.secret:
            kwargs["secret"] = wc.secret
        if wc.method:
            kwargs["method"] = wc.method
    elif key == "email":
        ec = config.channel.email
        if ec.smtp_host:
            kwargs["smtp_host"] = ec.smtp_host
        kwargs["smtp_port"] = ec.smtp_port
        if ec.username:
            kwargs["username"] = ec.username
        if ec.password:
            kwargs["password"] = ec.password
        kwargs["use_tls"] = ec.use_tls
    elif key == "whatsapp":
        wac = config.channel.whatsapp
        if wac.access_token:
            kwargs["access_token"] = wac.access_token
        if wac.phone_number_id:
            kwargs["phone_number_id"] = wac.phone_number_id
    elif key == "signal":
        sgc = config.channel.signal
        if sgc.api_url:
            kwargs["api_url"] = sgc.api_url
        if sgc.phone_number:
            kwargs["phone_number"] = sgc.phone_number
    elif key == "google_chat":
        gcc = config.channel.google_chat
        if gcc.webhook_url:
            kwargs["webhook_url"] = gcc.webhook_url
    elif key == "irc":
        ic = config.channel.irc
        if ic.server:
            kwargs["server"] = ic.server
        kwargs["port"] = ic.port
        if ic.nick:
            kwargs["nick"] = ic.nick
        if ic.password:
            kwargs["password"] = ic.password
        kwargs["use_tls"] = ic.use_tls
    elif key == "webchat":
        pass  # no config needed
    elif key == "teams":
        tmc = config.channel.teams
        if tmc.app_id:
            kwargs["app_id"] = tmc.app_id
        if tmc.app_password:
            kwargs["app_password"] = tmc.app_password
        if tmc.service_url:
            kwargs["service_url"] = tmc.service_url
    elif key == "matrix":
        mc = config.channel.matrix
        if mc.homeserver:
            kwargs["homeserver"] = mc.homeserver
        if mc.access_token:
            kwargs["access_token"] = mc.access_token
    elif key == "mattermost":
        mmc = config.channel.mattermost
        if mmc.url:
            kwargs["url"] = mmc.url
        if mmc.token:
            kwargs["token"] = mmc.token
    elif key == "feishu":
        fc = config.channel.feishu
        if fc.app_id:
            kwargs["app_id"] = fc.app_id
        if fc.app_secret:
            kwargs["app_secret"] = fc.app_secret
    elif key == "bluebubbles":
        bbc = config.channel.bluebubbles
        if bbc.url:
            kwargs["url"] = bbc.url
        if bbc.password:
            kwargs["password"] = bbc.password
    elif key == "whatsapp_baileys":
        wbc = config.channel.whatsapp_baileys
        if wbc.auth_dir:
            kwargs["auth_dir"] = wbc.auth_dir
        if wbc.assistant_name:
            kwargs["assistant_name"] = wbc.assistant_name
        kwargs["assistant_has_own_number"] = wbc.assistant_has_own_number
    elif key == "sendblue":
        import os

        kwargs["api_key_id"] = os.environ.get("SENDBLUE_API_KEY_ID", "")
        kwargs["api_secret_key"] = os.environ.get("SENDBLUE_API_SECRET_KEY", "")
        kwargs["from_number"] = os.environ.get("SENDBLUE_FROM_NUMBER", "")
        sbc = getattr(config.channel, "sendblue", None)
        if sbc:
            if getattr(sbc, "api_key_id", ""):
                kwargs["api_key_id"] = sbc.api_key_id
            if getattr(sbc, "api_secret_key", ""):
                kwargs["api_secret_key"] = sbc.api_secret_key
            if getattr(sbc, "from_number", ""):
                kwargs["from_number"] = sbc.from_number

    if not ChannelRegistry.contains(key):
        raise click.ClickException(f"Unknown channel type: {key}")

    return ChannelRegistry.create(key, **kwargs)


@click.group()
def channel() -> None:
    """Manage messaging channels."""


@channel.command("list")
@click.option(
    "--channel-type",
    default=None,
    help=_CHANNEL_TYPE_HELP,
)
def channel_list(
    channel_type: Optional[str],
) -> None:
    """List available channels."""
    console = Console()
    from openjarvis.core.config import load_config

    config = load_config()

    try:
        ch = _get_channel(channel_type, config)
    except click.ClickException as exc:
        console.print(f"[red]{exc.message}[/red]")
        return

    try:
        channels = ch.list_channels()
    except Exception as exc:
        console.print(f"[red]Failed to list channels: {exc}[/red]")
        return

    if not channels:
        console.print("[yellow]No channels available[/yellow]")
        return

    table = Table(title="Available Channels")
    table.add_column("Channel", style="cyan")
    for name in channels:
        table.add_row(name)
    console.print(table)


@channel.command("send")
@click.argument("target")
@click.argument("message")
@click.option(
    "--channel-type",
    default=None,
    help=_CHANNEL_TYPE_HELP,
)
def channel_send(
    target: str,
    message: str,
    channel_type: Optional[str],
) -> None:
    """Send a message to a channel."""
    console = Console()
    from openjarvis.core.config import load_config

    config = load_config()

    try:
        ch = _get_channel(channel_type, config)
    except click.ClickException as exc:
        console.print(f"[red]{exc.message}[/red]")
        return

    ok = ch.send(target, message)
    if ok:
        console.print(f"[green]Message sent to {target}[/green]")
    else:
        console.print(
            f"[red]Failed to send message to {target}[/red]",
        )


@channel.command("pair")
@click.option(
    "--channel-type",
    default=None,
    help=_CHANNEL_TYPE_HELP,
)
@click.option(
    "--sender",
    default="",
    help="Sender id exactly as the channel reports it (phone number, user id).",
)
@click.option(
    "--conversation",
    default="",
    help="Optional conversation id; when set, the code only works there.",
)
@click.option("--label", default="", help="Optional note stored locally.")
@click.option(
    "--ttl",
    type=float,
    default=None,
    help="Seconds the code stays valid (default: channel.pairing.ttl_seconds).",
)
@click.option(
    "--list",
    "list_identities",
    is_flag=True,
    help="List identities that are already paired.",
)
@click.option(
    "--pending",
    is_flag=True,
    help="List unanswered pairing challenges.",
)
@click.option(
    "--revoke",
    is_flag=True,
    help="Remove the paired identity for --channel-type/--sender.",
)
def channel_pair(
    channel_type: Optional[str],
    sender: str,
    conversation: str,
    label: str,
    ttl: Optional[float],
    list_identities: bool,
    pending: bool,
    revoke: bool,
) -> None:
    """Pair a messaging identity with an out-of-band, one-time code.

    The code is printed here, on the machine running JARVIS, and is never sent
    through the channel. The person in the channel sends `/pair <code>`.
    """
    console = Console()
    from openjarvis.core.config import load_config
    from openjarvis.security.pairing import PairingStore

    config = load_config()
    pairing_cfg = config.channel.pairing
    store = PairingStore(ttl_seconds=pairing_cfg.ttl_seconds)

    key = channel_type or config.channel.default_channel

    if list_identities:
        identities = store.list_paired()
        if not identities:
            console.print("[yellow]No identities are paired.[/yellow]")
            return
        table = Table(title="Paired identities")
        table.add_column("Channel", style="cyan")
        table.add_column("Sender")
        table.add_column("Conversation")
        table.add_column("Label")
        for identity in identities:
            table.add_row(
                identity["channel_type"],
                identity["sender_id"],
                identity["conversation_id"] or "—",
                identity["label"] or "—",
            )
        console.print(table)
        return

    if pending:
        challenges = store.pending()
        if not challenges:
            console.print("[yellow]No pairing challenges are pending.[/yellow]")
            return
        table = Table(title="Pending pairing challenges")
        table.add_column("Channel", style="cyan")
        table.add_column("Sender")
        table.add_column("Expires in", justify="right")
        table.add_column("Id")
        for challenge in challenges:
            table.add_row(
                challenge["channel_type"],
                challenge["sender_id"],
                f"{challenge['expires_in']:.0f}s",
                challenge["challenge_id"],
            )
        console.print(table)
        return

    if not key:
        raise click.ClickException(
            "No channel type specified. Use --channel-type or set "
            "default_channel in [channel] config."
        )
    if not sender:
        raise click.ClickException("--sender is required to pair an identity.")

    if revoke:
        if store.revoke(key, sender):
            console.print(f"[green]Revoked pairing for {key}:{sender}.[/green]")
        else:
            console.print(f"[yellow]{key}:{sender} was not paired.[/yellow]")
        return

    if not pairing_cfg.enabled:
        console.print("[red]Pairing is disabled by channel.pairing.enabled.[/red]")
        return

    result = store.issue(
        channel_type=key,
        sender_id=sender,
        conversation_id=conversation,
        label=label,
        ttl_seconds=ttl,
    )
    if not result.code:
        console.print(f"[red]{result.message}[/red]")
        return

    console.print(f"Pairing code: [bold green]{result.code}[/bold green]")
    console.print(
        f"[dim]Valid for {int(ttl or pairing_cfg.ttl_seconds)}s, one use. "
        f"Nothing was sent through {key}; send it from the channel with "
        f"`/pair {result.code}`.[/dim]"
    )
    console.print(
        f"[dim]Bound to {key}:{sender}"
        + (f" in conversation {conversation}" if conversation else "")
        + ".[/dim]"
    )


@channel.command("status")
@click.option(
    "--channel-type",
    default=None,
    help=_CHANNEL_TYPE_HELP,
)
@click.option(
    "--probe",
    is_flag=True,
    help=(
        "Open the connection briefly to check that it can be established, "
        "report what was found, then close it. Without this flag the command "
        "reports the status of an unconnected adapter."
    ),
)
def channel_status(
    channel_type: Optional[str],
    probe: bool,
) -> None:
    """Show channel connection status."""
    console = Console()
    from openjarvis.core.config import load_config

    config = load_config()

    try:
        ch = _get_channel(channel_type, config)
    except click.ClickException as exc:
        console.print(f"[red]{exc.message}[/red]")
        return

    probe_snapshot: Dict[str, Any] = {}
    probed_via_adapter = False
    if probe:
        # Some states (send_only, degraded, and the real reason) are only
        # knowable after connect() has examined the host: whether the client
        # library is installed, and whether a listener can actually reach the
        # service. It is opt-in because connecting opens a socket (or spawns a
        # bridge). BaseChannel.probe() refuses to report CONNECTED on the
        # strength of a started thread: it waits for a live handshake and
        # falls back to DEGRADED with a reason.
        prober = getattr(ch, "probe", None)
        if callable(prober):
            probed_via_adapter = True
            try:
                prober()
                console.print("[dim]Probed the configured channel.[/dim]")
            except Exception as exc:  # noqa: BLE001 - report, never traceback
                console.print(f"[red]Probe failed: {exc}[/red]")
            snapshot = getattr(ch, "last_probe", None)
            if callable(snapshot):
                # probe() closes the connection, so read the state it observed
                # instead of the deliberate DISCONNECTED that follows.
                probe_snapshot = snapshot() or {}
        else:
            try:
                ch.connect()
            except Exception as exc:  # noqa: BLE001 - report, never traceback
                console.print(f"[red]Probe failed: {exc}[/red]")
            else:
                console.print("[dim]Probed the configured channel.[/dim]")

    st = ch.status()
    status_value = str(probe_snapshot.get("status", st.value))
    color = {
        "connected": "green",
        "degraded": "yellow",
        "send_only": "yellow",
        "disconnected": "yellow",
        "connecting": "blue",
        "error": "red",
    }.get(status_value, "white")

    key = channel_type or config.channel.default_channel or "unknown"
    console.print(f"Channel: [cyan]{key}[/cyan]")
    console.print(f"Status: [{color}]{status_value}[/{color}]")

    reason = ""
    explain = getattr(ch, "status_reason", None)
    if callable(explain):
        reason = explain() or ""
    if probe_snapshot.get("reason"):
        reason = str(probe_snapshot["reason"])
    if reason:
        console.print(f"Reason: {reason}")

    # Pairing is durable, so a fresh process can report it honestly. Pending
    # approvals live in the running server process; `/v1/channels/status`
    # reports those rather than this command inventing a zero.
    try:
        from openjarvis.security.pairing import PairingStore

        pairing_cfg = config.channel.pairing
        snapshot = PairingStore(ttl_seconds=pairing_cfg.ttl_seconds).snapshot()
        console.print(
            f"Pairing: {'enabled' if pairing_cfg.enabled else 'disabled'}; "
            f"{snapshot['paired']} paired; "
            f"{snapshot['pending']} pending challenge(s)"
        )
    except Exception as exc:  # noqa: BLE001 - status must still print
        console.print(f"[yellow]Pairing status unavailable: {exc}[/yellow]")

    if status_value == "degraded":
        console.print(
            "[dim]The adapter is running but a live inbound connection is not "
            "confirmed. Outbound replies should still work; see the reason "
            "above.[/dim]"
        )
    elif status_value == "send_only":
        console.print(
            "[dim]Replies can be sent; no incoming messages are received.[/dim]"
        )
    elif status_value == "disconnected" and not probe:
        # A fresh adapter has never connected -- that is not the same as "the
        # bot is offline". Say which one it is.
        console.print(
            "[dim]No connection is open in this process. `jarvis serve` "
            "connects the configured channel when it starts, or "
            "`jarvis channel status --probe` checks it now.[/dim]"
        )

    if probe and not probed_via_adapter:
        # The adapter's probe() closes its own connection; only the legacy
        # connect()-based fallback needs closing here.
        try:
            ch.disconnect()
        except Exception:  # noqa: BLE001 - closing is best effort
            pass
