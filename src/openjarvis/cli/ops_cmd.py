"""``jarvis ops`` -- Mission 13 Autonomous Operations Center commands.

All read commands are deterministic and local: no language model is called and
no state is written.  The only mutating commands are explicit user decisions:
``approve`` / ``reject`` (delegating to Mission 11's approval authority),
``prepare`` (creating an unexecuted Mission 11 draft), and
``schedule enable`` / ``disable`` (opt-in scheduler control).  Nothing is ever
approved, executed, escalated or resumed automatically.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

import click

from openjarvis.ops.monitor import iso_utc
from openjarvis.ops.schedule import DEFAULT_BRIEFING_CRON, OpsScheduleError


def _dump_json(value: Any) -> None:
    click.echo(
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    )


def _record_goals_file(
    ctx: click.Context, param: click.Parameter, value: Optional[str]
) -> Optional[str]:
    if value:
        if not isinstance(ctx.obj, dict):
            ctx.obj = {}
        ctx.obj["goals_file"] = value
    return value


def _center(db_path: Optional[str], scheduler_db_path: Optional[str]):
    from openjarvis.ops.service import OperationsCenter

    goals_file = None
    ctx = click.get_current_context(silent=True)
    if ctx is not None and isinstance(ctx.obj, dict):
        goals_file = ctx.obj.get("goals_file")
    try:
        return OperationsCenter.from_config(
            task_db_path=db_path,
            scheduler_db_path=scheduler_db_path,
            goal_store_path=goals_file,
        )
    except Exception as exc:  # noqa: BLE001 - clear CLI error
        raise click.ClickException(f"could not open operations stores: {exc}") from exc


def _common_options(function: Any) -> Any:
    function = click.option(
        "--goals-file",
        "goals_file",
        default=None,
        expose_value=False,
        callback=_record_goals_file,
        type=click.Path(path_type=str),
        help="Use an explicit Mission 14 goals.json for the goals section.",
    )(function)
    function = click.option(
        "--scheduler-db",
        "scheduler_db_path",
        default=None,
        type=click.Path(path_type=str),
        help="Use an explicit scheduler.db (never edits configuration).",
    )(function)
    function = click.option(
        "--db",
        "db_path",
        default=None,
        type=click.Path(path_type=str),
        help="Use an explicit Mission 11 tasks.db.",
    )(function)
    function = click.option(
        "--json",
        "as_json",
        is_flag=True,
        help="Emit machine-readable JSON.",
    )(function)
    return function


def _load_plan(plan_arg: Optional[str]) -> Any:
    if plan_arg is None:
        return None
    text = sys.stdin.read() if plan_arg == "-" else Path(plan_arg).expanduser().read_text(
        encoding="utf-8"
    )
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise click.ClickException(f"invalid --plan JSON: {exc}") from exc


def _task_line(task: Any) -> str:
    return (
        f"{task.get('task_id')} [{task.get('state')}] {task.get('project') or '-'} "
        f"- {task.get('goal')}"
    )


def _print_finding(finding: Any) -> None:
    click.echo(
        f"  - [{finding.get('classification')}/{finding.get('kind')}] "
        f"{finding.get('severity')} | {finding.get('project') or '(unassigned)'}"
        f"{(' / task ' + finding['task_id']) if finding.get('task_id') else ''}"
    )
    click.echo(f"    Title: {finding.get('title')}")
    click.echo(f"    Reason: {finding.get('reason')}")
    click.echo(
        f"    Evidence: {finding.get('evidence_source')}"
        f" ref={finding.get('evidence_ref') or '-'} "
        f"timestamp={finding.get('timestamp') or 'unknown'}"
    )
    click.echo(f"    Next step: {finding.get('recommended_next_step')}")


def _print_findings_grouped(data: Any) -> None:
    counts = data.get("counts") or {}
    click.echo(
        f"Confirmed blockers: {counts.get('confirmed_blockers', 0)} | "
        f"Possible risks: {counts.get('possible_risks', 0)} | "
        f"Warnings: {counts.get('warnings', 0)}"
    )
    for heading, key in (
        ("CONFIRMED BLOCKERS", "confirmed_blockers"),
        ("POSSIBLE RISKS", "possible_risks"),
        ("INFORMATIONAL WARNINGS", "warnings"),
    ):
        items = data.get(key) or []
        click.echo(f"\n{heading} ({len(items)})")
        if not items:
            click.echo("  - none")
            continue
        for item in items:
            _print_finding(item)


def _print_approval(item: Any) -> None:
    task = item.get("task") or {}
    action = item.get("action") or {}
    risk = item.get("risk") or {}
    click.echo(
        f"  - {item.get('project') or '-':<16} task={task.get('task_id')} "
        f"action={action.get('action_id')} state={item.get('approval_state')}"
    )
    click.echo(f"    Task: {task.get('goal')} [{task.get('state')}]")
    click.echo(f"    Proposed action: {item.get('proposed_action')}")
    click.echo(
        "    Exact arguments: "
        + json.dumps(action.get("arguments") or {}, sort_keys=True, ensure_ascii=False)
    )
    click.echo(
        f"    Risk: {risk.get('level')} - {risk.get('reason')}"
    )
    click.echo(f"    Reason approval required: {item.get('reason_approval_required')}")
    click.echo(f"    Binding: {action.get('binding')}")
    evidence = item.get("evidence") or []
    click.echo(
        "    Evidence: "
        + ", ".join(
            f"{e.get('type')}:{e.get('id') or e.get('task_id') or e.get('action_id') or ''}"
            for e in evidence[:6]
        )
    )


def _print_briefing(briefing: Any) -> None:
    summary = briefing.get("summary") or {}
    counts = summary.get("counts") or {}
    click.echo(f"DAILY BRIEFING - {briefing.get('generated_at')}")
    click.echo(f"Overall: {summary.get('overall_status')} - {summary.get('reason')}")
    click.echo(
        f"Facts: {counts.get('verified_progress', 0)} verified progress, "
        f"{counts.get('active_projects', 0)} active project(s), "
        f"{counts.get('deadlines', 0)} explicit deadline(s). "
        f"Pending approvals: {counts.get('pending_approvals', 0)}. "
        f"Confirmed blockers: {counts.get('confirmed_blockers', 0)}. "
        f"Possible risks: {counts.get('possible_risks', 0)}. "
        f"Unknowns: {counts.get('unknowns', 0)}."
    )
    click.echo(f"Deterministic/local: {briefing.get('deterministic')} (llm_used={briefing.get('llm_used')})")

    click.echo("\nVERIFIED PROGRESS (verified_fact)")
    items = briefing.get("verified_progress") or []
    if not items:
        click.echo("  - none recorded")
    for item in items:
        click.echo(
            f"  - [{item.get('classification')}] {item.get('project')}: "
            f"{(item.get('progress_statement') or item.get('goal') or '')[:160]} "
            f"(source={item.get('source')})"
        )

    click.echo("\nACTIVE PROJECTS (verified_fact)")
    projects = briefing.get("active_projects") or []
    if not projects:
        click.echo("  - none with recorded data")
    for item in projects:
        click.echo(
            f"  - [{item.get('classification')}] {item.get('slug')}: "
            f"{item.get('status')} - {item.get('status_reason')}"
        )

    click.echo("\nPENDING APPROVALS (verified_fact, approval_state=pending)")
    approvals = briefing.get("pending_approvals") or []
    if not approvals:
        click.echo("  - none")
    for item in approvals:
        _print_approval(item)

    click.echo("\nCONFIRMED BLOCKERS (verified_fact)")
    blockers = briefing.get("confirmed_blockers") or []
    if not blockers:
        click.echo("  - none")
    for item in blockers:
        _print_finding(item)

    click.echo("\nPOSSIBLE RISKS (inference / unconfirmed risk)")
    risks = briefing.get("possible_risks") or []
    if not risks:
        click.echo("  - none")
    for item in risks:
        _print_finding(item)

    click.echo("\nWARNINGS (informational)")
    warnings = briefing.get("warnings") or []
    if not warnings:
        click.echo("  - none")
    for item in warnings:
        _print_finding(item)

    click.echo("\nUSER-DEFINED DEADLINES (explicit only)")
    deadlines = briefing.get("deadlines") or []
    if not deadlines:
        click.echo("  - none recorded (no deadlines inferred)")
    for item in deadlines:
        click.echo(
            f"  - [{item.get('classification')}] {item.get('project')}: "
            f"{item.get('title')} due {item.get('due_at')} "
            f"overdue={item.get('overdue')} source={item.get('source')}"
        )

    click.echo("\nRECOMMENDED NEXT ACTIONS (recommendations, never auto-executed)")
    actions = briefing.get("recommended_next_actions") or []
    if not actions:
        click.echo("  - none")
    for item in actions:
        click.echo(f"  - [{item.get('classification')}] {item.get('title')}")
        click.echo(f"    Rationale: {item.get('rationale')}")
        click.echo(f"    Suggested review: {item.get('suggested_review')}")
        evidence = item.get("evidence") or []
        click.echo(
            "    Sources: "
            + (", ".join(str(e.get("id") or e.get("task_id") or e) for e in evidence[:5]) or "-")
        )

    click.echo("\nUNKNOWNS (not filled in by inference)")
    unknowns = briefing.get("unknowns") or []
    if not unknowns:
        click.echo("  - none")
    for item in unknowns:
        click.echo(f"  - [{item.get('classification')}] {item.get('project')}: {item.get('detail')}")

    schedule = briefing.get("schedule") or {}
    click.echo(
        f"\nSCHEDULE: enabled={schedule.get('enabled', False)} "
        f"(opt-in; run with `jarvis ops schedule enable`)"
    )


@click.group()
def ops() -> None:
    """Autonomous Operations Center (local, deterministic, read-only by default)."""


def _render_overview(
    as_json: bool, db_path: Optional[str], scheduler_db_path: Optional[str]
) -> None:
    center = _center(db_path, scheduler_db_path)
    data = center.overview()
    if as_json:
        _dump_json(data)
        return
    overall = data.get("overall") or {}
    counts = data.get("counts") or {}
    click.echo(f"JARVIS OPERATIONS CENTER - {data.get('generated_at')}")
    click.echo(f"Overall: {overall.get('status')} - {overall.get('reason')}")
    click.echo(
        f"Deterministic={data.get('deterministic')} read_only={data.get('read_only')} "
        f"llm_used={data.get('llm_used')}"
    )
    click.echo(
        f"Projects: {counts.get('projects', 0)} | Tasks: {counts.get('tasks_total', 0)} | "
        f"Goals: {counts.get('goals_total', 0)} | "
        f"Verified progress: {counts.get('verified_progress', 0)} | "
        f"Goal verified outcomes: {counts.get('goal_verified_outcomes', 0)} | "
        f"Pending approvals: {counts.get('pending_approvals', 0)} | "
        f"Confirmed blockers: {counts.get('confirmed_blockers', 0)} | "
        f"Goal blockers: {counts.get('goal_blockers', 0)} | "
        f"Possible risks: {counts.get('possible_risks', 0)} | "
        f"Warnings: {counts.get('warnings', 0)}"
    )
    click.echo("\nPROJECTS")
    projects = data.get("projects") or []
    if not projects:
        click.echo("  - none recorded")
    for item in projects:
        click.echo(
            f"  - {item.get('slug')}: {item.get('status')} - {item.get('status_reason')} "
            f"(tasks={item.get('tasks_total')}, pending_approvals={item.get('pending_approvals')}, "
            f"last_activity={item.get('last_activity_at_iso') or 'unknown'})"
        )
    click.echo("\nGOALS")
    goals = data.get("goals") or {}
    if not goals.get("available"):
        note = goals.get("note") or goals.get("error") or "goals store unavailable"
        click.echo(f"  - unavailable ({note})")
    else:
        items = goals.get("goals") or []
        if not items:
            click.echo("  - none recorded")
        for goal in items:
            click.echo(
                f"  - {goal.get('goal_id')}: [{goal.get('status')}] {goal.get('title')} "
                f"(evidence={goal.get('evidence_classification')}, "
                f"milestones={goal.get('milestones_completed')}/{goal.get('milestones_total')}, "
                f"linked_tasks={len(goal.get('linked_task_ids') or [])}, "
                f"blockers={goal.get('blocker_count', 0)}, "
                f"pending_approvals={goal.get('pending_approval_count', 0)})"
            )
        outcomes = goals.get("verified_outcomes") or []
        click.echo(f"\nGOAL VERIFIED OUTCOMES ({len(outcomes)})")
        if not outcomes:
            click.echo("  - none verified")
        for item in outcomes:
            click.echo(
                f"  - [{item.get('classification')}] goal={item.get('goal_id')} "
                f"task={item.get('task_id') or '-'}: {item.get('statement')}"
            )
    click.echo("\nBLOCKERS")
    _print_findings_grouped(data.get("blockers") or {})
    click.echo("\nPENDING APPROVALS")
    pending = data.get("pending_approvals") or []
    if not pending:
        click.echo("  - none")
    for item in pending:
        _print_approval(item)
    goal_blockers = goals.get("goal_blockers") if goals.get("available") else []
    if goal_blockers:
        click.echo("\nGOAL BLOCKERS")
        for item in goal_blockers:
            click.echo(
                f"  - [{item.get('classification')}/{item.get('kind')}] "
                f"{item.get('severity')} | goal={','.join(item.get('goal_ids') or []) or '-'} "
                f"task={item.get('task_id') or '-'}: {item.get('title')}"
            )
            click.echo(f"    Reason: {item.get('reason')}")
    click.echo(
        f"\nSCHEDULE: enabled={(data.get('scheduler') or {}).get('enabled', False)} "
        "(daily briefings are opt-in)"
    )


@ops.command("status")
@_common_options
def status(as_json: bool, db_path: Optional[str], scheduler_db_path: Optional[str]) -> None:
    """Show the unified Operations Center snapshot."""
    _render_overview(as_json, db_path, scheduler_db_path)


@ops.command("overview")
@_common_options
def overview(as_json: bool, db_path: Optional[str], scheduler_db_path: Optional[str]) -> None:
    """Alias for ``jarvis ops status``."""
    _render_overview(as_json, db_path, scheduler_db_path)


@ops.command("projects")
@_common_options
@click.option("--project", default="", help="Restrict to one project slug.")
def projects_cmd(
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
    project: str,
) -> None:
    """List monitored projects with truthful health classification."""
    center = _center(db_path, scheduler_db_path)
    data = center.projects(project=project)
    if as_json:
        _dump_json(data)
        return
    click.echo(f"PROJECTS ({data.get('count', 0)}) - {data.get('generated_at')}")
    for item in data.get("projects") or []:
        click.echo(
            f"- {item.get('slug')} [{item.get('status')}] {item.get('name')} "
            f"- {item.get('status_reason')} "
            f"(tasks={item.get('tasks_total')}, blockers={item.get('confirmed_blockers')}, "
            f"risks={item.get('possible_risks')}, warnings={item.get('warnings')})"
        )
    unassigned = data.get("unassigned_tasks") or []
    if unassigned:
        click.echo(f"\nUNASSIGNED TASKS ({len(unassigned)})")
        for item in unassigned:
            click.echo(f"- {item.get('task_id')} [{item.get('state')}] {item.get('goal')}")


@ops.command("project")
@click.argument("slug")
@_common_options
def project_cmd(
    slug: str,
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
) -> None:
    """Show detailed monitoring for one project."""
    center = _center(db_path, scheduler_db_path)
    data = center.project(slug)
    if as_json:
        _dump_json(data)
        return
    click.echo(f"PROJECT {data.get('slug')} - {data.get('status')}")
    click.echo(f"Reason: {data.get('status_reason')}")
    click.echo(
        f"Tasks: {data.get('tasks_total')} | Pending approvals: {data.get('pending_approvals')} | "
        f"Verified progress: {data.get('verified_progress_count')} | "
        f"Last activity: {data.get('last_activity_at_iso') or 'unknown'}"
    )
    click.echo("\nTASKS")
    tasks = data.get("tasks") or []
    if not tasks:
        click.echo("  - none")
    for task in tasks:
        click.echo(
            f"  - {task.get('task_id')} [{task.get('state')}] {task.get('goal')} "
            f"(failed={task.get('failed')}, awaiting_approval={task.get('awaiting_approval')})"
        )
    click.echo("\nFINDINGS")
    findings = data.get("findings") or {}
    click.echo(
        f"Confirmed blockers: {len(findings.get('confirmed_blockers') or [])} | "
        f"Possible risks: {len(findings.get('possible_risks') or [])} | "
        f"Warnings: {len(findings.get('warnings') or [])}"
    )
    for item in (
        (findings.get("confirmed_blockers") or [])
        + (findings.get("possible_risks") or [])
        + (findings.get("warnings") or [])
    ):
        _print_finding(item)
    click.echo("\nVERIFIED PROGRESS")
    progress = data.get("verified_progress") or []
    if not progress:
        click.echo("  - none verified")
    for item in progress:
        click.echo(
            f"  - {item.get('task_id')}: {item.get('progress_statement') or item.get('goal')} "
            f"({item.get('verification_status')})"
        )
    click.echo("\nRECOMMENDATIONS (never auto-executed)")
    recs = data.get("recommendations") or []
    if not recs:
        click.echo("  - none")
    for rec in recs:
        click.echo(f"  - [{rec.get('kind')}] {rec.get('title')}")
        click.echo(f"    Rationale: {rec.get('reason')}")
        click.echo(f"    Review: {rec.get('suggested_review')}")
    unknowns = data.get("unknowns") or []
    if unknowns:
        click.echo("\nUNKNOWNS")
        for item in unknowns:
            click.echo(f"  - {item.get('detail')} (rationale: {item.get('rationale')})")


@ops.command("blockers")
@_common_options
@click.option("--project", default="", help="Restrict to one project slug.")
def blockers_cmd(
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
    project: str,
) -> None:
    """Show confirmed blockers, possible risks and informational warnings."""
    center = _center(db_path, scheduler_db_path)
    data = center.blockers(project=project)
    if as_json:
        _dump_json(data)
        return
    click.echo(f"BLOCKER & RISK REPORT - {data.get('generated_at')}")
    _print_findings_grouped(data)


@ops.command("approvals")
@_common_options
@click.option("--project", default="", help="Restrict to one project slug.")
def approvals_cmd(
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
    project: str,
) -> None:
    """Show the Mission 11 Approval Center (real pending/decided approvals)."""
    center = _center(db_path, scheduler_db_path)
    data = center.approvals(project=project)
    if as_json:
        _dump_json(data)
        return
    counts = data.get("counts") or {}
    click.echo(
        f"APPROVAL CENTER - {data.get('generated_at')} | pending={counts.get('pending', 0)} "
        f"approved={counts.get('approved', 0)} rejected={counts.get('rejected', 0)}"
    )
    click.echo(
        "Decisions are recorded via Mission 11 approval authority; nothing runs automatically."
    )
    for heading, key in (
        ("PENDING", "pending"),
        ("APPROVED", "approved"),
        ("REJECTED", "rejected"),
    ):
        items = data.get(key) or []
        click.echo(f"\n{heading} ({len(items)})")
        if not items:
            click.echo("  - none")
            continue
        for item in items:
            _print_approval(item)
            if heading == "PENDING":
                click.echo(
                    f"    Approve: jarvis ops approve {item['task']['task_id']} "
                    f"--action {item['action']['action_id']} --reason '<why>'"
                )
                click.echo(
                    f"    Reject:  jarvis ops reject {item['task']['task_id']} "
                    f"--action {item['action']['action_id']} --reason '<why>'"
                )


def _handle_decision_error(exc: Exception) -> None:
    from openjarvis.tasks.service import TaskNotFoundError, TaskStateError

    if isinstance(exc, (TaskNotFoundError, TaskStateError)):
        raise click.ClickException(str(exc)) from exc
    raise click.ClickException(str(exc)) from exc


@ops.command("approve")
@click.argument("task_id")
@click.option("--action", "action_id", default=None, help="Exact action id to approve.")
@click.option("--reason", default="", help="Reason recorded with the decision.")
@click.option("--approver", default="operator", help="Approver label.")
@_common_options
def approve_cmd(
    task_id: str,
    action_id: Optional[str],
    reason: str,
    approver: str,
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
) -> None:
    """Approve one exact action through Mission 11; never executes it."""
    center = _center(db_path, scheduler_db_path)
    try:
        result = center.approve(
            task_id, action_id, approver=approver, reason=reason
        )
    except Exception as exc:  # noqa: BLE001
        _handle_decision_error(exc)
        return
    if as_json:
        _dump_json(result)
        return
    task = result.get("task") or {}
    click.echo(
        f"APPROVED task={task.get('task_id')} state={task.get('state')} "
        f"execution={result.get('execution')} auto_executed={result.get('auto_executed')}"
    )
    click.echo(f"Next: {result.get('next_step')}")


@ops.command("reject")
@click.argument("task_id")
@click.option("--action", "action_id", default=None, help="Exact action id to reject.")
@click.option("--reason", default="", help="Reason recorded with the decision.")
@click.option("--approver", default="operator", help="Approver label.")
@_common_options
def reject_cmd(
    task_id: str,
    action_id: Optional[str],
    reason: str,
    approver: str,
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
) -> None:
    """Reject one exact action through Mission 11; nothing executes."""
    center = _center(db_path, scheduler_db_path)
    try:
        result = center.reject(
            task_id, action_id, approver=approver, reason=reason
        )
    except Exception as exc:  # noqa: BLE001
        _handle_decision_error(exc)
        return
    if as_json:
        _dump_json(result)
        return
    task = result.get("task") or {}
    click.echo(
        f"REJECTED task={task.get('task_id')} state={task.get('state')} "
        f"execution={result.get('execution')} auto_executed={result.get('auto_executed')}"
    )
    click.echo(f"Next: {result.get('next_step')}")


@ops.command("prepare")
@click.argument("goal")
@click.option("--project", default="", help="Project slug for the draft.")
@click.option(
    "--plan",
    "plan_arg",
    default=None,
    help="Explicit JSON plan file (or - for stdin). Omit for deterministic goal parsing.",
)
@click.option("--rationale", default="", help="Optional rationale recorded in the result.")
@click.option(
    "--source-recommendation",
    "source_recommendation",
    default="",
    help="Optional recommendation id that motivated this draft.",
)
@_common_options
def prepare_cmd(
    goal: str,
    project: str,
    plan_arg: Optional[str],
    rationale: str,
    source_recommendation: str,
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
) -> None:
    """Prepare an unexecuted draft using Mission 12 context + Mission 11 planning."""
    from openjarvis.tasks.planner import PlanValidationError

    center = _center(db_path, scheduler_db_path)
    plan_data = _load_plan(plan_arg)
    try:
        result = center.prepare_draft(
            goal,
            project=project,
            plan_data=plan_data,
            rationale=rationale,
            source_recommendation=source_recommendation,
        )
    except (PlanValidationError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(result)
        return
    click.echo(
        f"DRAFT PREPARED (NOT EXECUTED) task={result.get('task_id')} "
        f"state={result.get('state')} project={result.get('project') or '-'}"
    )
    click.echo(f"Goal: {result.get('goal')}")
    click.echo(f"Rationale: {result.get('rationale')}")
    click.echo(
        f"Execution: {result.get('execution')} | auto_executed={result.get('auto_executed')} "
        f"| auto_approved={result.get('auto_approved')} "
        f"| requires_user_authorization={result.get('requires_user_authorization')}"
    )
    click.echo("Risks:")
    risks = result.get("risks") or []
    if not risks:
        click.echo("  - none recorded")
    for risk in risks:
        click.echo(
            f"  - {risk.get('action_id')} {risk.get('tool')}: risk={risk.get('risk')} "
            f"requires_approval={risk.get('requires_approval')} "
            f"approval_status={risk.get('approval_status')} ({risk.get('risk_reason')})"
        )
    click.echo("Dependencies:")
    deps = result.get("dependencies") or []
    if not deps:
        click.echo("  - none declared")
    for dep in deps:
        click.echo(
            f"  - {dep.get('action_id')} depends_on {', '.join(dep.get('depends_on') or [])}"
        )
    pending = result.get("pending_approvals") or []
    click.echo(f"Pending approvals: {len(pending)}")
    for item in pending:
        click.echo(
            f"  - action={item.get('action_id')} tool={item.get('tool')} "
            f"risk={item.get('risk')} binding={item.get('binding')}"
        )
        click.echo(
            "    Exact arguments: "
            + json.dumps(item.get("arguments") or {}, sort_keys=True, ensure_ascii=False)
        )
    context_evidence = result.get("context_evidence") or {}
    click.echo(
        f"Context evidence: {context_evidence.get('authoritative_refs', 0)} authoritative ref(s); "
        + "; ".join(context_evidence.get("summary") or [])
    )
    click.echo(f"Next: {result.get('next_step')}")


@ops.command("recommendations")
@_common_options
@click.option("--project", default="", help="Restrict to one project slug.")
@click.option("--max-items", default=25, type=int, show_default=True)
def recommendations_cmd(
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
    project: str,
    max_items: int,
) -> None:
    """Show deterministic Mission 12 recommendations used by the Operations Center."""
    center = _center(db_path, scheduler_db_path)
    data = center.recommendations(project=project, max_items=max_items)
    if as_json:
        _dump_json(data)
        return
    click.echo(
        f"RECOMMENDATIONS (deterministic, never auto-executed) - {data.get('generated_at')}"
    )
    recs = data.get("recommendations") or []
    if not recs:
        click.echo("  - none")
    for rec in recs:
        click.echo(
            f"- [{rec.get('kind')}] p={rec.get('priority')} {rec.get('project')}: {rec.get('title')}"
        )
        click.echo(f"    Rationale: {rec.get('reason')}")
        click.echo(f"    Suggested review: {rec.get('suggested_review')}")
        click.echo(f"    Evidence: {rec.get('evidence')}")


@ops.command("briefing")
@_common_options
@click.option("--project", default="", help="Restrict to one project slug.")
def briefing_cmd(
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
    project: str,
) -> None:
    """Generate the deterministic daily briefing (no LLM, no fabricated activity)."""
    center = _center(db_path, scheduler_db_path)
    data = center.briefing(project=project)
    if as_json:
        _dump_json(data)
        return
    _print_briefing(data)


@ops.group("schedule")
def schedule_group() -> None:
    """Opt-in daily briefing scheduling over the existing scheduler database."""


@schedule_group.command("status")
@_common_options
def schedule_status_cmd(
    as_json: bool, db_path: Optional[str], scheduler_db_path: Optional[str]
) -> None:
    """Show whether a daily briefing schedule is active."""
    center = _center(db_path, scheduler_db_path)
    data = center.schedule_status()
    if as_json:
        _dump_json(data)
        return
    click.echo(
        f"OPS BRIEFING SCHEDULE: enabled={data.get('enabled')} active={data.get('active')} "
        f"storage={data.get('storage') or '-'} ({data.get('storage_kind')})"
    )
    click.echo(f"Note: {data.get('note')}")
    schedules = data.get("schedules") or []
    if not schedules:
        click.echo("  - no ops briefing schedule configured (opt-in)")
    for item in schedules:
        click.echo(
            f"  - id={item.get('id')} status={item.get('status')} cron="
            f"'{item.get('schedule_value')}' timezone={item.get('timezone')} "
            f"next_run={item.get('next_run')} last_run={item.get('last_run')} "
            f"project={item.get('project') or '-'}"
        )
    logs = data.get("run_logs") or []
    if logs:
        click.echo(f"Recent runs: {len(logs)} (result summaries stored locally)")
        for log in logs[:5]:
            click.echo(
                f"  - {log.get('started_at')} success={bool(log.get('success'))} "
                f"result={str(log.get('result') or '')[:160]}"
            )


@schedule_group.command("enable")
@_common_options
@click.option("--cron", default=DEFAULT_BRIEFING_CRON, show_default=True)
@click.option("--timezone", default="", help="IANA timezone for the cron expression.")
@click.option("--project", "project", default="", help="Restrict briefing to one project.")
@click.option(
    "--replace",
    is_flag=True,
    help="Explicitly replace an existing active/paused ops briefing schedule.",
)
def schedule_enable_cmd(
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
    cron: str,
    timezone: str,
    project: str,
    replace: bool,
) -> None:
    """Explicitly enable the local daily briefing schedule (off by default)."""
    center = _center(db_path, scheduler_db_path)
    try:
        data = center.schedule_enable(
            cron=cron, timezone=timezone, project=project, replace=replace
        )
    except (OpsScheduleError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(data)
        return
    schedule = data.get("schedule") or {}
    click.echo(
        f"OPS BRIEFING SCHEDULE ENABLED id={schedule.get('id')} "
        f"cron='{schedule.get('schedule_value')}' timezone={schedule.get('timezone')} "
        f"next_run={schedule.get('next_run')} replaced={data.get('replaced')}"
    )
    click.echo(
        "The existing scheduler daemon (`jarvis scheduler start`) runs due briefings "
        "locally with no LLM call and no notifications."
    )


@schedule_group.command("disable")
@_common_options
def schedule_disable_cmd(
    as_json: bool, db_path: Optional[str], scheduler_db_path: Optional[str]
) -> None:
    """Explicitly disable (cancel) ops briefing schedules."""
    center = _center(db_path, scheduler_db_path)
    try:
        data = center.schedule_disable()
    except (OpsScheduleError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(data)
        return
    click.echo(
        f"OPS BRIEFING SCHEDULE DISABLED cancelled={len(data.get('cancelled_ids') or [])} "
        f"- {data.get('reason')}"
    )


@schedule_group.command("run")
@_common_options
@click.option("--project", default="", help="Restrict briefing to one project slug.")
def schedule_run_cmd(
    as_json: bool,
    db_path: Optional[str],
    scheduler_db_path: Optional[str],
    project: str,
) -> None:
    """Run the deterministic daily briefing immediately (no LLM, explicit request)."""
    center = _center(db_path, scheduler_db_path)
    data = center.briefing(project=project)
    if as_json:
        _dump_json(data)
        return
    _print_briefing(data)


__all__ = ["ops"]
