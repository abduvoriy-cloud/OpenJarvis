"""``jarvis workspace`` - explicit workspace authorization and audit commands.

These commands never discover, watch, or scan directories.  ``authorize``
writes one explicitly selected absolute directory into
``[security] allowed_dirs`` and nothing else unless ``--enable-tools`` is also
passed, which adds the four workspace tools to ``[tools] enabled``.  There is
no implicit workspace, no home-directory-wide authorization, and no automatic
parent expansion.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import click

from openjarvis.security.workspace_audit import read_workspace_audit
from openjarvis.security.workspace_auth import (
    WorkspaceAuthorizationError,
    authorize_workspace,
    list_authorizations,
    remove_workspace,
    resolve_config_path,
)
from openjarvis.security.workspace_diagnostics import (
    collect_workspace_diagnostics,
    configured_audit_path,
)


def _utc(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return str(ts)


def _emit(payload: object) -> None:
    click.echo(json.dumps(payload, indent=2, sort_keys=True))


@click.group()
def workspace() -> None:
    """Inspect and manage explicit workspace access (deny-by-default).

    Workspace tools can read only directories listed in [security]
    allowed_dirs.  Authorization grants read-only access to one explicit
    project root at a time; it never authorizes your home directory or a
    filesystem root, never expands to parent directories, and does not enable
    the workspace tools in an agent unless you also opt in with
    'workspace authorize --enable-tools'.  Every authorized operation is
    recorded in the configured durable audit database.
    """


@workspace.command("list")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def list_cmd(as_json: bool) -> None:
    """List configured workspace roots, identifiers, and active status."""
    try:
        workspaces = list_authorizations()
    except Exception as exc:  # noqa: BLE001
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1)
    if as_json:
        _emit(
            {
                "config_path": str(resolve_config_path()),
                "workspace_count": len(workspaces),
                "workspaces": [item.to_dict() for item in workspaces],
            }
        )
        return
    if not workspaces:
        click.echo(
            "No workspaces are authorized (deny-by-default). "
            "Use 'jarvis workspace authorize PATH' to add one explicitly."
        )
        return
    click.echo(f"Config: {resolve_config_path()}")
    click.echo(
        f"{'WORKSPACE ID':<14} {'STATUS':<8} {'ACTIVE':<7} PATH / REASON"
    )
    for item in workspaces:
        suffix = item.path if not item.reason else f"{item.path} ({item.reason})"
        click.echo(
            f"{item.workspace_id or '-':<14} {item.status:<8} "
            f"{'yes' if item.active else 'no':<7} {suffix}"
        )


@workspace.command("authorize")
@click.argument("path")
@click.option(
    "--enable-tools",
    is_flag=True,
    default=False,
    help=(
        "Also add workspace_list, workspace_search, workspace_read, and "
        "workspace_analyze to [tools] enabled (existing tools are kept)."
    ),
)
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def authorize_cmd(path: str, enable_tools: bool, as_json: bool) -> None:
    """Explicitly authorize exactly one existing directory for read-only tools.

    PATH must be an absolute existing directory.  It is written to
    [security] allowed_dirs in config.toml after validation.  Symlinks or
    reparse points, home directories, filesystem roots, and '..' components
    are rejected.  This command does not enable workspace tools unless
    --enable-tools is passed, and it does not change any other setting.
    Remove access later with 'jarvis workspace remove WORKSPACE_ID'.
    """
    try:
        result = authorize_workspace(path, enable_tools=enable_tools)
    except WorkspaceAuthorizationError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1)
    if as_json:
        _emit(result.to_dict())
    else:
        click.echo(result.message)
        if result.changed:
            click.echo(f"Config updated: {result.config_path}")
        if result.ok and result.workspace and not enable_tools:
            click.echo(
                "Workspace tools remain opt-in; pass --enable-tools on a future "
                "authorize call or add them to [tools] enabled yourself."
            )
    if not result.ok:
        raise SystemExit(1)


@workspace.command("remove")
@click.argument("identifier")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def remove_cmd(identifier: str, as_json: bool) -> None:
    """Remove one explicit workspace authorization.

    IDENTIFIER is a workspace id from 'jarvis workspace list' (or the exact
    absolute path that was authorized).  Only that entry is removed from
    [security] allowed_dirs; no parent, sibling, or tool setting is changed.
    """
    try:
        result = remove_workspace(identifier)
    except WorkspaceAuthorizationError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1)
    if as_json:
        _emit(result.to_dict())
    else:
        click.echo(result.message)
        if result.changed:
            click.echo(f"Config updated: {result.config_path}")
    if not result.ok:
        raise SystemExit(1)


@workspace.command("audit")
@click.option("--limit", default=50, show_default=True, type=int)
@click.option("--event", default=None, help="Filter by audit event name.")
@click.option("--tool", default=None, help="Filter by workspace tool name.")
@click.option("--workspace", "workspace_id", default=None, help="Filter by workspace id.")
@click.option("--status", "status_filter", default=None, help="Filter by event status.")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def audit_cmd(
    limit: int,
    event: str | None,
    tool: str | None,
    workspace_id: str | None,
    status_filter: str | None,
    as_json: bool,
) -> None:
    """Inspect durable workspace audit events (read-only).

    Opens the configured audit database with a read-only SQLite connection.
    No file contents or secrets are stored in workspace audit rows.
    """
    db_path = configured_audit_path()
    outcome = read_workspace_audit(
        db_path,
        event=event,
        tool=tool,
        workspace_id=workspace_id,
        status=status_filter,
        limit=limit,
    )
    if as_json:
        _emit(
            {
                "status": outcome.status,
                "db_path": db_path,
                "error": outcome.error,
                "records": [
                    {
                        "timestamp": record.timestamp,
                        "event": record.event,
                        "tool": record.tool,
                        "workspace_id": record.workspace_id,
                        "root_id": record.root_id,
                        "requested": record.requested,
                        "classification": record.classification,
                        "status": record.status,
                        "refusal_category": record.refusal_category,
                        "truncated": record.truncated,
                        "files_inspected": record.files_inspected,
                        "results_returned": record.results_returned,
                        "bytes_read": record.bytes_read,
                        "receipt_id": record.receipt_id,
                        "operation_ref": record.operation_ref,
                    }
                    for record in outcome.records
                ],
            }
        )
    elif outcome.status == "missing":
        click.echo(
            f"No durable workspace audit events yet ({outcome.error or 'missing store'})."
        )
    elif outcome.status == "unavailable":
        click.echo(f"Audit store unavailable: {outcome.error}", err=True)
    else:
        click.echo(f"Audit database (read-only): {db_path}")
        if not outcome.records:
            click.echo("No matching workspace audit events.")
        for record in outcome.records:
            parts = [
                _utc(record.timestamp),
                record.event,
                record.tool or "-",
                record.status or "-",
            ]
            if record.workspace_id:
                parts.append(record.workspace_id)
            if record.requested:
                parts.append(record.requested)
            if record.refusal_category:
                parts.append(f"refusal={record.refusal_category}")
            if record.truncated:
                parts.append("truncated=yes")
            if record.files_inspected:
                parts.append(f"files={record.files_inspected}")
            if record.results_returned:
                parts.append(f"results={record.results_returned}")
            if record.bytes_read:
                parts.append(f"bytes={record.bytes_read}")
            if record.receipt_id:
                parts.append(f"receipt={record.receipt_id}")
            click.echo(" | ".join(parts))
    if outcome.status == "unavailable":
        raise SystemExit(1)


@workspace.command("status")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def status_cmd(as_json: bool) -> None:
    """Show workspace security health from real runtime probes.

    Statuses are HEALTHY, DEGRADED, BLOCKED, UNAVAILABLE, or UNVERIFIED.
    Platform security test coverage is reported separately from runtime
    health; this command does not run or claim test results.
    """
    report = collect_workspace_diagnostics()
    if as_json:
        _emit(report)
        return
    click.echo(f"Overall: {report['overall_status']}")
    auth = report["authorization"]
    click.echo(
        f"Authorization: {auth['status']} - {auth.get('detail', auth.get('error', ''))}"
    )
    click.echo(
        f"  workspaces: {auth['active_workspace_count']} active / "
        f"{auth['workspace_count']} configured"
    )
    tools = report["tools"]
    click.echo(
        f"Tools: {tools['status']} - "
        f"{tools.get('registered_count', 0)}/{tools.get('expected_count', 4)} registered, "
        f"enabled in config: {'yes' if tools.get('enabled_in_config') else 'no'}"
    )
    audit = report["audit"]
    click.echo(
        f"Audit: {audit['status']} - {audit.get('detail', '')} "
        f"(events={audit['event_count']}, chain_valid={audit['chain_valid']})"
    )
    if audit.get("last_successful"):
        item = audit["last_successful"]
        click.echo(
            f"  last successful: {_utc(item['timestamp'])} {item['tool']} "
            f"{item['requested']} ({item['status']})"
        )
    else:
        click.echo("  last successful: none observed")
    if audit.get("last_denied"):
        item = audit["last_denied"]
        click.echo(
            f"  last denied: {_utc(item['timestamp'])} {item['tool']} "
            f"{item['requested']} ({item['refusal_category']})"
        )
    else:
        click.echo("  last denied: none observed")
    verification = report["verification"]
    verifier_map = verification.get("workspace_verifiers") or {
        "workspace_read": verification.get("workspace_read_verifier")
    }
    verifier_text = ", ".join(
        f"{name} verifier={value or 'unavailable'}"
        for name, value in verifier_map.items()
    )
    click.echo(
        f"Verification: {verification['status']} - {verifier_text}; "
        f"unverified tools={', '.join(verification.get('unverified_tools', [])) or 'none'}"
    )
    coverage = report["platform_security_tests"]
    click.echo(
        f"Platform security tests: {coverage['status']} on {coverage['platform']} "
        "(runtime diagnostics do not execute tests)"
    )


__all__ = ["workspace"]
