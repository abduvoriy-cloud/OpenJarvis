"""``jarvis task`` — verified planning, approval and execution commands.

Planning, approval and execution are three separate commands on purpose.
``plan`` never runs a tool, ``approve`` records one decision for one exact
immutable action, and ``run`` executes only a fully approved task through the
existing ``ToolExecutor``.  File tools are bound to directories explicitly
passed with ``--allow-dir`` for that invocation; nothing is added to config.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import click

from openjarvis.tasks.models import TaskState
from openjarvis.tasks.planner import PlanValidationError
from openjarvis.tasks.service import (
    TaskNotFoundError,
    TaskService,
    TaskStateError,
    build_default_tools,
)
from openjarvis.tasks.store import TaskStore


def _utc(timestamp: Any) -> str:
    try:
        value = float(timestamp)
    except (TypeError, ValueError):
        return "-"
    if value <= 0:
        return "-"
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _json_default(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _dump_json(value: Any) -> None:
    click.echo(json.dumps(value, indent=2, sort_keys=True, default=_json_default))


def _allow_dirs_option(function: Any) -> Any:
    return click.option(
        "--allow-dir",
        "allow_dirs",
        multiple=True,
        type=click.Path(file_okay=False, path_type=str),
        help=(
            "Authorize one directory for file tools in this command only. "
            "Repeat to authorize more than one. Never edits configuration."
        ),
    )(function)


def _db_option(function: Any) -> Any:
    return click.option(
        "--db",
        "db_path",
        type=click.Path(dir_okay=False, path_type=str),
        default=None,
        help="Task database path (default: <openjarvis home>/tasks.db).",
    )(function)


def _service(
    db_path: str | None,
    allow_dirs: tuple[str, ...],
    *,
    with_context: bool = False,
) -> TaskService:
    directories = [str(Path(item).expanduser().resolve()) for item in allow_dirs]
    tools = build_default_tools(directories)
    store = TaskStore(db_path) if db_path else TaskStore()
    context_engine = None
    if with_context:
        # The same fact store, project registry and task database the rest of
        # the CLI uses.  Failure to open context never makes a task unusable;
        # the command reports context as unavailable instead.
        try:
            from openjarvis.context import ContextEngine

            context_engine = ContextEngine.from_config(task_db_path=db_path)
        except Exception as exc:  # noqa: BLE001 - context is optional
            click.echo(f"Context unavailable: {exc}", err=True)
            context_engine = None
    return TaskService(store=store, tools=tools, context_engine=context_engine)


def _load_plan(plan_arg: str | None) -> Any:
    if plan_arg is None:
        return None
    text = plan_arg
    if plan_arg == "-":
        text = sys.stdin.read()
    else:
        candidate = Path(plan_arg)
        try:
            is_file = candidate.is_file()
        except OSError:
            is_file = False
        if is_file:
            text = candidate.read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise click.ClickException(f"--plan is not valid JSON: {exc}") from exc


# ---------------------------------------------------------------------------
# Human-readable renderers
# ---------------------------------------------------------------------------


def _print_plan(task: dict[str, Any]) -> None:
    click.echo(f"Task {task['task_id']}: {task['state']}")
    click.echo(f"Goal: {task['goal']}")
    plan = task.get("plan") or {}
    click.echo(
        "Plan: "
        f"planner={plan.get('planner', '?')} "
        f"hash={(plan.get('plan_hash') or '')[:16]} "
        f"actions={len(task.get('actions') or [])}"
    )
    context_refs = task.get("context_refs") or plan.get("context_refs") or []
    if context_refs:
        click.echo(
            "Context refs: "
            + ", ".join(
                f"{ref.get('id', '?')}"
                f"[{ref.get('category', 'note')}; {ref.get('provenance', '?')}]"
                for ref in context_refs
                if isinstance(ref, dict)
            )
        )
        for line in task.get("context_summary") or plan.get("context_summary") or []:
            click.echo(f"  {line}")
    for action in task.get("actions") or []:
        click.echo(
            f"  [{action['action_id']}] {action['status']} "
            f"(risk={action['risk']}, approval={action.get('approval_status')}) "
            f"{action['tool']}"
        )
        click.echo(f"    description: {action.get('description', '')}")
        click.echo(
            "    arguments: "
            + json.dumps(
                action.get("arguments") or {}, sort_keys=True, ensure_ascii=False
            )
        )
        if action.get("depends_on"):
            click.echo(f"    depends_on: {', '.join(action['depends_on'])}")
        if action.get("risk_reason"):
            click.echo(f"    risk_reason: {action['risk_reason']}")
        if action.get("binding"):
            click.echo(f"    binding: {action['binding']}")
    pending = task.get("pending_approvals") or []
    if pending:
        click.echo("Approval required for:")
        for item in pending:
            click.echo(
                f"  --action {item['action_id']}  tool={item['tool']}  "
                f"risk={item['risk']}"
            )
            click.echo(f"    exact arguments: {json.dumps(item['arguments'], sort_keys=True, ensure_ascii=False)}")
        click.echo(
            f"Approve: jarvis task approve {task['task_id']} --action <ACTION_ID>"
        )
    elif task.get("state") == TaskState.APPROVED.value:
        click.echo(f"Run: jarvis task run {task['task_id']} --allow-dir <DIR>")


def _print_task(task: dict[str, Any], *, events: bool = True) -> None:
    click.echo(f"Task {task['task_id']}: {task['state']}")
    click.echo(f"Goal: {task.get('goal', '')}")
    click.echo(
        f"Terminal: {'yes' if task.get('is_terminal') else 'no'} "
        f"Created: {_utc(task.get('created_at'))} "
        f"Updated: {_utc(task.get('updated_at'))}"
    )
    if task.get("failure_reason"):
        click.echo(f"Failure reason: {task['failure_reason']}")
    summary = task.get("summary") or {}
    if summary:
        click.echo(
            "Summary: "
            f"succeeded={summary.get('succeeded', 0)} "
            f"failed={summary.get('failed', 0)} "
            f"cancelled={summary.get('cancelled', 0)} "
            f"pending={summary.get('pending', 0)} "
            f"verification={summary.get('verification_status', 'not_verified')}"
        )
        for limitation in summary.get("limitations") or []:
            click.echo(f"  limitation: {limitation}")
    actions = task.get("actions") or []
    click.echo(f"Actions ({len(actions)}):")
    for action in actions:
        approval = action.get("approval") or {}
        click.echo(
            f"  [{action['action_id']}] {action['status']} tool={action['tool']} "
            f"risk={action['risk']} "
            f"verification={action.get('verification_status', 'not_verified')} "
            f"approval={approval.get('status', action.get('approval_status'))}"
        )
        click.echo(f"    description: {action.get('description', '')}")
        click.echo(
            "    arguments: "
            + json.dumps(
                action.get("arguments") or {}, sort_keys=True, ensure_ascii=False
            )
        )
        if action.get("depends_on"):
            click.echo(f"    depends_on: {', '.join(action['depends_on'])}")
        if approval.get("approval_id"):
            click.echo(
                f"    approval_id: {approval['approval_id']} "
                f"by={approval.get('approved_by') or '-'} "
                f"at={_utc(approval.get('decided_at'))}"
            )
            if approval.get("reason"):
                click.echo(f"    approval_reason: {approval['reason']}")
        if action.get("error"):
            click.echo(f"    error: {action['error']}")
        if action.get("operation_id"):
            click.echo(f"    operation_id: {action['operation_id']}")
    pending = task.get("pending_approvals") or []
    if pending:
        click.echo("Pending approvals:")
        for item in pending:
            click.echo(
                f"  --action {item['action_id']} tool={item['tool']} "
                f"risk={item['risk']} target={item['target']}"
            )
            click.echo(
                "    exact arguments: "
                + json.dumps(
                    item.get("arguments") or {}, sort_keys=True, ensure_ascii=False
                )
            )
            click.echo(f"    binding: {item.get('binding', '')}")
    receipts = task.get("receipts") or []
    click.echo(f"Receipts: {len(receipts)}")
    if events:
        for event in (task.get("events") or [])[-12:]:
            transition = ""
            if event.get("from_state") or event.get("to_state"):
                transition = (
                    f" {event.get('from_state') or '-'}->{event.get('to_state') or '-'}"
                )
            action_part = f" action={event['action_id']}" if event.get("action_id") else ""
            click.echo(
                f"  event {_utc(event.get('at'))} {event.get('event')}"
                f"{transition}{action_part}"
            )


def _print_receipt(receipt: dict[str, Any]) -> None:
    click.echo(
        f"Receipt {receipt.get('schema', '')} "
        f"task={receipt.get('task_id')} action={receipt.get('action_id')}"
    )
    click.echo(
        f"Tool: {receipt.get('tool')}  risk={receipt.get('risk', '')}  "
        f"duration_ms={receipt.get('duration_ms', 0)}"
    )
    click.echo(f"Requested: {receipt.get('requested_operation', '')}")
    approval = receipt.get("approval") or {}
    click.echo(
        f"Approval: required={approval.get('required')} "
        f"status={approval.get('status')} "
        f"id={approval.get('approval_id') or '-'} "
        f"binding={approval.get('binding') or '-'}"
    )
    execution = receipt.get("execution") or {}
    click.echo(
        f"Execution: status={execution.get('status')} "
        f"action_status={execution.get('action_status')}"
    )
    if execution.get("error"):
        click.echo(f"Execution error: {execution['error']}")
    if execution.get("result_preview"):
        preview = str(execution["result_preview"])
        click.echo(
            "Result: "
            + preview.replace("\r\n", "\n").replace("\n", "\\n")[:500]
            + ("..." if len(preview) > 500 else "")
        )
    verification = receipt.get("verification") or {}
    click.echo(
        f"Verification: status={verification.get('status')} "
        f"verified={verification.get('verified')} "
        f"receipt_id={verification.get('receipt_id') or '-'}"
    )
    if verification.get("evidence"):
        click.echo(
            "  evidence: "
            + json.dumps(verification["evidence"], sort_keys=True, ensure_ascii=False)
        )
    for error in receipt.get("errors") or []:
        click.echo(f"Error: {error}")
    for limitation in receipt.get("limitations") or []:
        click.echo(f"Limitation: {limitation}")
    click.echo(
        "Evidence refs: "
        + json.dumps(receipt.get("evidence_refs") or {}, sort_keys=True, ensure_ascii=False)
    )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@click.group()
def task() -> None:
    """Plan, approve, execute and inspect verified tasks."""


@task.command("plan")
@click.argument("goal", required=False, default="")
@click.option(
    "--plan",
    "plan_arg",
    default=None,
    help="JSON plan string, path to a JSON plan file, or '-' for stdin.",
)
@click.option("--id", "task_id", default=None, help="Explicit unique task id.")
@click.option("--project", "project", default="", help="Project scope for the task.")
@click.option(
    "--context",
    "use_context",
    is_flag=True,
    default=False,
    help="Attach authoritative personal-context references to the plan.",
)
@_db_option
@_allow_dirs_option
@click.option("--json", "as_json", is_flag=True, default=False)
def plan_cmd(
    goal: str,
    plan_arg: str | None,
    task_id: str | None,
    project: str,
    use_context: bool,
    db_path: str | None,
    allow_dirs: tuple[str, ...],
    as_json: bool,
) -> None:
    """Create a plan without executing anything."""
    plan_data = _load_plan(plan_arg)
    try:
        service = _service(db_path, allow_dirs, with_context=use_context)
        bundle = service.plan(
            goal,
            plan_data=plan_data,
            task_id=task_id,
            project=project or None,
            context=service.context_engine if use_context else None,
        )
    except PlanValidationError as exc:
        failed_id = getattr(exc, "task_id", "")
        prefix = f"Task {failed_id} FAILED: " if failed_id else ""
        raise click.ClickException(f"{prefix}plan rejected: {exc}") from exc
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - surface as CLI error
        if isinstance(exc, click.ClickException):
            raise
        raise click.ClickException(f"Could not create plan: {exc}") from exc
    if as_json:
        _dump_json(bundle)
    else:
        _print_plan(bundle)


@task.command("approve")
@click.argument("task_id")
@click.option(
    "--action",
    "action_id",
    default=None,
    help="Action id to decide (required when more than one is pending).",
)
@click.option("--reject", is_flag=True, default=False, help="Reject instead of approve.")
@click.option("--reason", default="", help="Operator reason recorded with the decision.")
@_db_option
@click.option("--json", "as_json", is_flag=True, default=False)
def approve_cmd(
    task_id: str,
    action_id: str | None,
    reject: bool,
    reason: str,
    db_path: str | None,
    as_json: bool,
) -> None:
    """Approve or reject one exact proposed action."""
    try:
        service = _service(db_path, ())
        bundle = service.approve(
            task_id,
            action_id=action_id,
            approved=not reject,
            reason=reason or ("rejected by operator" if reject else "approved by operator"),
        )
    except (TaskNotFoundError, TaskStateError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(bundle)
    else:
        _print_task(bundle, events=False)


@task.command("run")
@click.argument("task_id")
@click.option("--max-workers", type=int, default=None, help="Parallel action limit (1-8).")
@click.option(
    "--context",
    "use_context",
    is_flag=True,
    default=False,
    help="Record verified completion as project progress in personal context.",
)
@_db_option
@_allow_dirs_option
@click.option("--json", "as_json", is_flag=True, default=False)
def run_cmd(
    task_id: str,
    max_workers: int | None,
    use_context: bool,
    db_path: str | None,
    allow_dirs: tuple[str, ...],
    as_json: bool,
) -> None:
    """Execute an APPROVED task exactly once."""
    try:
        service = _service(db_path, allow_dirs, with_context=use_context)
        bundle = service.run_task(task_id, max_workers=max_workers)
    except (TaskNotFoundError, TaskStateError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(bundle)
    else:
        _print_task(bundle, events=False)
    state = bundle.get("state")
    if state == TaskState.COMPLETED.value:
        return
    if state == TaskState.PARTIALLY_COMPLETED.value:
        raise click.exceptions.Exit(3)
    raise click.exceptions.Exit(1)


@task.command("status")
@click.argument("task_id")
@_db_option
@click.option("--json", "as_json", is_flag=True, default=False)
def status_cmd(task_id: str, db_path: str | None, as_json: bool) -> None:
    """Show truthful task, action, approval and verification state."""
    try:
        service = _service(db_path, ())
        bundle = service.get_task(task_id)
    except TaskNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(bundle)
    else:
        _print_task(bundle)


@task.command("history")
@click.option("--status", "status_filter", default="", help="Filter by exact task state.")
@click.option("--limit", type=int, default=20, help="Maximum rows (1-500).")
@_db_option
@click.option("--json", "as_json", is_flag=True, default=False)
def history_cmd(
    status_filter: str, limit: int, db_path: str | None, as_json: bool
) -> None:
    """List recent persisted tasks."""
    try:
        service = _service(db_path, ())
        rows = service.list_tasks(status=status_filter, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise click.ClickException(f"Could not read task history: {exc}") from exc
    if as_json:
        _dump_json(rows)
        return
    if not rows:
        click.echo("No matching tasks.")
        return
    click.echo("TASK_ID  STATE  UPDATED  SUCCEEDED/ACTIONS  VERIFICATION")
    for item in rows:
        summary = item.get("summary") or {}
        click.echo(
            f"{item['task_id']}  {item['state']}  {_utc(item.get('updated_at'))}  "
            f"{summary.get('succeeded', 0)}/{summary.get('actions_total', 0)}  "
            f"{summary.get('verification_status', 'not_verified')}"
        )


@task.command("receipt")
@click.argument("task_id", required=False, default="")
@click.option("--action", "action_id", default="", help="Action id within the task.")
@click.option("--operation", "operation_id", default="", help="Operation receipt id.")
@_db_option
@click.option("--json", "as_json", is_flag=True, default=False)
def receipt_cmd(
    task_id: str,
    action_id: str,
    operation_id: str,
    db_path: str | None,
    as_json: bool,
) -> None:
    """Show one structured action receipt."""
    try:
        service = _service(db_path, ())
        receipt = service.get_receipt(
            task_id=task_id, action_id=action_id, operation_id=operation_id
        )
    except (LookupError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(receipt)
    else:
        _print_receipt(receipt)


@task.command("cancel")
@click.argument("task_id")
@click.option("--reason", default="Cancelled by user")
@_db_option
@click.option("--json", "as_json", is_flag=True, default=False)
def cancel_cmd(
    task_id: str, reason: str, db_path: str | None, as_json: bool
) -> None:
    """Cancel a task safely; in-flight actions report their real outcome."""
    try:
        service = _service(db_path, ())
        bundle = service.cancel(task_id, reason=reason)
    except TaskNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(bundle)
    else:
        _print_task(bundle, events=False)


task.add_command(history_cmd, "list")

__all__ = ["task"]
