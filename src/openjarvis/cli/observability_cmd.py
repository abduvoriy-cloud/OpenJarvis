"""``jarvis health``, ``jarvis diagnostics``, ``jarvis reliability`` commands.

Read-only observability integration for the Click CLI.  All probes are
strictly read-only; no databases are created, no event bus is mutated, and
no recovery engine internals are modified.

Supports two observability API shapes:
* ``src`` shape: ``collect_health_snapshot`` + ``format_health_snapshot``
  (``openjarvis.observability.snapshot``, ``openjarvis.observability.diagnostics``)
* ``jarvis-phase16`` shape: ``collect_health_report`` +
  ``format_health_json``/``format_health_human``
  (``openjarvis.observability.health``, ``openjarvis.observability.diagnostics``)
"""

from __future__ import annotations

import json as json_mod
from pathlib import Path
from typing import Any, Dict, List, Optional

import click

from openjarvis.core.execution import (
    EXECUTION_BLOCKED,
    EXECUTION_FAILED,
    EXECUTION_SUCCEEDED,
    VERIFICATION_FAILED,
    VERIFICATION_VERIFIED,
)
from openjarvis.core.paths import get_config_dir
from openjarvis.observability.readonly import (
    READONLY_STATUS_ERROR,
    READONLY_STATUS_NOT_PRESENT,
    READONLY_STATUS_OK,
    readonly_query,
)
from openjarvis.observability.redaction import json_safe, redact_text

# ---------------------------------------------------------------------------
# Detect which observability API shape is available.
# ---------------------------------------------------------------------------

_USE_SNAPSHOT_API: bool
try:  # src shape
    from openjarvis.observability.snapshot import (  # noqa: F401
        COMPONENT_FAILED,
        COMPONENT_OPERATIONAL,
        COMPONENT_STOPPED,
        COMPONENT_UNKNOWN,
        COMPONENT_UNVERIFIED,
        HealthSnapshot,
        collect_health_snapshot,
    )
    from openjarvis.observability.diagnostics import format_health_snapshot  # noqa: F401

    _USE_SNAPSHOT_API = True
except ImportError:  # jarvis-phase16 shape
    from openjarvis.observability.diagnostics import (  # noqa: F401
        format_health_human,
        format_health_json,
    )
    from openjarvis.observability.health import (  # noqa: F401
        FAILED,
        collect_health_report,
    )

    _USE_SNAPSHOT_API = False

#: Execution statuses that are terminal (not pending/active).
_TERMINAL_EXECUTION = frozenset(
    {EXECUTION_SUCCEEDED, EXECUTION_FAILED, EXECUTION_BLOCKED}
)

_INTERNAL_ERROR_EXIT = 2
_FAILURE_EXIT = 1


def _fail_unexpected(command: str, exc: Exception) -> None:
    message = redact_text(str(exc), max_length=300)
    click.echo(f"Observability error ({command}): {message}", err=True)
    raise click.exceptions.Exit(_INTERNAL_ERROR_EXIT)


def _resolve_history_db(db_path: Optional[str]) -> Path:
    """Resolve the history database path from --db or the default config dir."""
    if db_path:
        return Path(db_path).expanduser()
    return get_config_dir() / "history.db"


def _query_history(
    db_path: Path,
    *,
    limit: int = 200,
) -> tuple[List[Dict[str, Any]], str, str]:
    """Read operation receipts from the history database (read-only).

    Returns ``(rows, status, detail)`` where ``status`` is one of
    ``"ok"``, ``"not_present"`` or ``"error"``.
    """
    return readonly_query(
        db_path,
        """
        SELECT operation_id, parent_task_id, project, operation_type,
               responsible, execution_status, verification_status,
               verification_receipt_id, error, failure_category, timestamp
        FROM operation_receipts
        ORDER BY timestamp DESC
        LIMIT ?
        """,
        (limit,),
        limit=limit,
    )


def _history_status(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Derive reliability status from operation receipt rows."""
    pending = 0
    failed = 0
    unknown_outcome = 0
    success = 0
    for row in rows:
        exec_status = str(row.get("execution_status", "") or "").strip()
        verif_status = str(row.get("verification_status", "") or "").strip()
        if exec_status not in _TERMINAL_EXECUTION:
            pending += 1
        elif exec_status == EXECUTION_SUCCEEDED and verif_status not in {
            VERIFICATION_VERIFIED,
            VERIFICATION_FAILED,
        }:
            unknown_outcome += 1
        elif exec_status == EXECUTION_FAILED or verif_status == VERIFICATION_FAILED:
            failed += 1
        else:
            success += 1
    return {
        "pending": pending,
        "failed": failed,
        "unknown_outcome": unknown_outcome,
        "success": success,
        "total": len(rows),
    }


def _render_report(
    *,
    as_json: bool,
    report: Any,
    snapshot: Any = None,
) -> str:
    """Render a health/diagnostics report as JSON or human-readable text."""
    if _USE_SNAPSHOT_API:
        if as_json:
            return json_mod.dumps(
                json_safe(report.to_dict()), indent=2, sort_keys=True, default=str
            )
        return format_health_snapshot(report)  # type: ignore[misc]
    # jarvis-phase16 shape
    if as_json:
        return format_health_json(report)  # type: ignore[misc]
    return format_health_human(report)  # type: ignore[misc]


@click.command(name="health", help="Show overall Jarvis health status (read-only).")
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    default=False,
    help="Output as JSON instead of plain text.",
)
@click.option(
    "--db",
    "db_path",
    default=None,
    type=str,
    help="Path to the ActionRecord/Recovery SQLite database (read-only).",
)
@click.option(
    "--telemetry-db",
    "telemetry_db_path",
    default=None,
    type=str,
    help="Path to the telemetry SQLite database (read-only).",
)
def health_status(
    json_output: bool, db_path: Optional[str], telemetry_db_path: Optional[str]
) -> None:
    """Display the current Jarvis health snapshot (strictly read-only)."""
    try:
        if _USE_SNAPSHOT_API:
            report = collect_health_snapshot(  # type: ignore[misc]
                history_db=db_path or None,
                telemetry_db=telemetry_db_path or None,
                use_runtime_status=True,
            )
        else:
            report = collect_health_report(  # type: ignore[misc]
                db_path=db_path,
                telemetry_db=telemetry_db_path,
            )
    except Exception as exc:  # noqa: BLE001 - CLI must exit deterministically
        _fail_unexpected("health", exc)
        return

    output = _render_report(
        as_json=json_output, report=report, snapshot=report
    )
    click.echo(output)

    if not _USE_SNAPSHOT_API and getattr(report, "overall_status", None) == FAILED:  # type: ignore[attr-defined]
        raise click.exceptions.Exit(_FAILURE_EXIT)


@click.command(name="diagnostics", help="Show full deterministic diagnostics (read-only).")
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    default=False,
    help="Output the full health diagnosis as JSON.",
)
@click.option(
    "--db",
    "db_path",
    default=None,
    type=str,
    help="Path to the ActionRecord/Recovery SQLite database (read-only).",
)
@click.option(
    "--telemetry-db",
    "telemetry_db_path",
    default=None,
    type=str,
    help="Path to the telemetry SQLite database (read-only).",
)
def diagnostics_status(
    json_output: bool, db_path: Optional[str], telemetry_db_path: Optional[str]
) -> None:
    """Display diagnostic events and the overall diagnosis (read-only)."""
    try:
        if _USE_SNAPSHOT_API:
            report = collect_health_snapshot(  # type: ignore[misc]
                history_db=db_path or None,
                telemetry_db=telemetry_db_path or None,
                use_runtime_status=True,
            )
        else:
            report = collect_health_report(  # type: ignore[misc]
                db_path=db_path,
                telemetry_db=telemetry_db_path,
            )
    except Exception as exc:  # noqa: BLE001
        _fail_unexpected("diagnostics", exc)
        return

    output = _render_report(
        as_json=json_output, report=report, snapshot=report
    )
    click.echo(output)

    if not _USE_SNAPSHOT_API and getattr(report, "overall_status", None) == FAILED:  # type: ignore[attr-defined]
        raise click.exceptions.Exit(_FAILURE_EXIT)


@click.command(
    name="reliability-status",
    help="Show reliability and recovery status (read-only).",
)
@click.option(
    "--db",
    "db_path",
    default=None,
    type=str,
    help="Path to the ActionRecord/Recovery SQLite database (read-only).",
)
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    default=False,
    help="Output as JSON instead of plain text.",
)
def reliability_status(
    json_output: bool, db_path: Optional[str]
) -> None:
    """Display the reliability and recovery engine status (read-only).

    In the src repository shape there is no recovery-specific durable
    history source (no read_recovery_history function, no
    recovery_attempts table). Ordinary operation_receipts are NOT
    recovery attempts and must never be classified as such.
    """
    # In the src observability shape there is no recovery-specific
    # durable history source. Ordinary operation_receipts are NOT
    # recovery attempts and must never be classified as such.
    if _USE_SNAPSHOT_API:
        detail = "no recovery-specific history source is available"
        if json_output:
            output = json_mod.dumps(
                {
                    "status": "not_present",
                    "detail": detail,
                    "attempt_count": None,
                    "readonly": True,
                },
                indent=2,
                sort_keys=True,
                default=str,
            )
        else:
            output = (
                f"Reliability status: not available ({detail})\n"
                "Read-only: no recovery execution or state change was performed."
            )
        click.echo(output)
        raise click.exceptions.Exit(_FAILURE_EXIT)

    # jarvis-phase16 shape: existing behavior preserved
    try:
        history_db = _resolve_history_db(db_path)
        rows, status, detail = _query_history(history_db)
    except Exception as exc:  # noqa: BLE001
        _fail_unexpected("reliability status", exc)
        return

    if status == READONLY_STATUS_NOT_PRESENT:
        if json_output:
            output = json_mod.dumps(
                {
                    "status": "not_present",
                    "detail": detail or "no matching database found",
                    "readonly": True,
                },
                indent=2,
                sort_keys=True,
                default=str,
            )
        else:
            output = (
                "Reliability status: not available "
                f"({detail or 'no matching database found in the OpenJarvis home'})"
            )
        click.echo(output)
        raise click.exceptions.Exit(_FAILURE_EXIT)

    if status == READONLY_STATUS_ERROR:
        if json_output:
            output = json_mod.dumps(
                {
                    "status": "error",
                    "detail": detail,
                    "readonly": True,
                },
                indent=2,
                sort_keys=True,
                default=str,
            )
        else:
            output = f"Reliability status: error ({detail})"
        click.echo(output)
        raise click.exceptions.Exit(_FAILURE_EXIT)

    counts = _history_status(rows)

    if json_output:
        output = json_mod.dumps(
            {
                "status": "ok",
                "database": str(history_db),
                "receipts_read": len(rows),
                "attempt_count": counts["total"],
                "pending_count": counts["pending"],
                "unknown_outcome_count": counts["unknown_outcome"],
                "failed_count": counts["failed"],
                "success_count": counts["success"],
                "readonly": True,
            },
            indent=2,
            sort_keys=True,
            default=str,
        )
    else:
        lines: List[str] = []
        lines.append("Recovery reliability status (read-only)")
        lines.append(f"database: {str(history_db)}")
        lines.append(f"status: ok ({len(rows)} operation receipt(s) read)")
        lines.append(
            f"attempts: {counts['total']} "
            f"(pending={counts['pending']}, "
            f"unknown_outcome={counts['unknown_outcome']}, "
            f"failed={counts['failed']}, success={counts['success']})"
        )
        lines.append(
            "Read-only: no recovery execution or state change was performed."
        )
        output = "\n".join(lines)

    click.echo(output)


@click.command(
    name="reliability-history",
    help="Show recovery attempt history (read-only).",
)
@click.option(
    "--limit",
    "history_limit",
    default=20,
    type=int,
    help="Maximum number of recovery attempts to show (default: 20).",
)
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    default=False,
    help="Output as JSON instead of plain text.",
)
@click.option(
    "--db",
    "db_path",
    default=None,
    type=str,
    help="Path to the ActionRecord/Recovery SQLite database (read-only).",
)
def reliability_history(
    history_limit: int, json_output: bool, db_path: Optional[str]
) -> None:
    """Display the recovery attempt history from the durable store (read-only).

    In the src repository shape there is no recovery-specific durable
    history source (no read_recovery_history function, no
    recovery_attempts table). Ordinary operation_receipts are NOT
    recovery attempts and must never be classified as such.
    """
    # In the src observability shape there is no recovery-specific
    # durable history source. Ordinary operation_receipts are NOT
    # recovery attempts and must never be classified as such.
    if _USE_SNAPSHOT_API:
        detail = "no recovery-specific history source is available"
        if json_output:
            output = json_mod.dumps(
                {
                    "status": "not_present",
                    "detail": detail,
                    "attempt_count": None,
                    "readonly": True,
                },
                indent=2,
                sort_keys=True,
                default=str,
            )
        else:
            output = (
                f"Reliability history: not available ({detail})\n"
                "Read-only: no recovery execution or state change was performed."
            )
        click.echo(output)
        raise click.exceptions.Exit(_FAILURE_EXIT)

    # jarvis-phase16 shape: existing behavior preserved
    try:
        bounded_limit = max(1, min(int(history_limit), 1000))
        history_db = _resolve_history_db(db_path)
        rows, status, detail = _query_history(history_db, limit=bounded_limit)
    except Exception as exc:  # noqa: BLE001
        _fail_unexpected("reliability history", exc)
        return

    if status == READONLY_STATUS_NOT_PRESENT:
        if json_output:
            output = json_mod.dumps(
                {
                    "status": "not_present",
                    "detail": detail or "no matching database found",
                    "readonly": True,
                },
                indent=2,
                sort_keys=True,
                default=str,
            )
        else:
            output = (
                "Reliability history: not available "
                f"({detail or 'no matching database found in the OpenJarvis home'})"
            )
        click.echo(output)
        raise click.exceptions.Exit(_FAILURE_EXIT)

    if status == READONLY_STATUS_ERROR:
        if json_output:
            output = json_mod.dumps(
                {
                    "status": "error",
                    "detail": detail,
                    "readonly": True,
                },
                indent=2,
                sort_keys=True,
                default=str,
            )
        else:
            output = f"Reliability history: error ({detail})"
        click.echo(output)
        raise click.exceptions.Exit(_FAILURE_EXIT)

    if json_output:
        attempts = []
        for row in rows:
            attempts.append(
                {
                    "operation_id": row.get("operation_id", ""),
                    "task_id": row.get("parent_task_id", ""),
                    "operation_type": row.get("operation_type", ""),
                    "execution_status": row.get("execution_status", ""),
                    "verification_status": row.get("verification_status", ""),
                    "failure_category": row.get("failure_category", ""),
                    "error": row.get("error", ""),
                    "timestamp": row.get("timestamp", 0),
                    "source": "history",
                }
            )
        output = json_mod.dumps(
            {
                "status": "ok",
                "database": str(history_db),
                "attempt_count": len(attempts),
                "attempts": attempts,
                "readonly": True,
            },
            indent=2,
            sort_keys=True,
            default=str,
        )
    else:
        lines: List[str] = []
        lines.append("Recovery reliability history (read-only)")
        lines.append(f"database: {str(history_db)}")
        lines.append(f"status: ok ({len(rows)} operation receipt(s) read)")
        if not rows:
            lines.append("no recovery attempts recorded")
        else:
            for row in rows:
                op_id = row.get("operation_id") or "unidentified"
                task_id = row.get("parent_task_id") or ""
                task_text = f" (task {task_id})" if task_id else ""
                op_type = row.get("operation_type") or ""
                type_text = f" [{op_type}]" if op_type else ""
                exec_status = row.get("execution_status") or "not reported"
                verif_status = row.get("verification_status") or "not reported"
                ts = row.get("timestamp")
                ts_text = f" at {ts}" if ts else ""
                lines.append(
                    f"- {op_id}{task_text}{type_text}: "
                    f"execution={exec_status}, verification={verif_status}{ts_text}"
                )
                err = row.get("error")
                if err:
                    lines.append(f"    error: {redact_text(str(err), max_length=200)}")
        lines.append(
            "Read-only: no recovery execution or state change was performed."
        )
        output = "\n".join(lines)

    click.echo(output)


def register_observability_cli(cli_group: click.Group) -> None:
    """Register the observability commands into the main CLI group."""
    cli_group.add_command(health_status, "health")
    cli_group.add_command(diagnostics_status, "diagnostics")
    cli_group.add_command(reliability_status, "reliability-status")
    cli_group.add_command(reliability_history, "reliability-history")


__all__ = [
    "diagnostics_status",
    "health_status",
    "reliability_history",
    "reliability_status",
    "register_observability_cli",
]
