"""``jarvis goals``, ``jarvis focus`` and ``jarvis progress`` (Mission 14).

All commands are local and deterministic.  Mutations are explicit user
actions only: creating/editing goals, reviewing/accepting proposals, editing
daily plans, recording user-reported progress, completing goals and starting or
finishing focus sessions.  No command approves or executes a Mission 11 task
unless the user explicitly runs the existing ``jarvis task approve`` /
``jarvis task run`` commands.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

import click

from openjarvis.goals.models import GoalError
from openjarvis.goals.store import GoalStoreError


def _dump_json(value: Any) -> None:
    click.echo(
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    )


class _GoalGroup(click.Group):
    """Convert deterministic goal/progress errors into clean CLI errors."""

    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except click.ClickException:
            raise
        except (GoalError, GoalStoreError, ValueError, OSError) as exc:
            raise click.ClickException(str(exc)) from exc


def _common_options(function: Any) -> Any:
    function = click.option(
        "--allow-dir",
        "allow_dirs",
        multiple=True,
        type=click.Path(file_okay=False, path_type=str),
        help="Allow Mission 11 file tools inside this directory for this invocation only.",
    )(function)
    function = click.option(
        "--db",
        "db_path",
        default=None,
        type=click.Path(path_type=str),
        help="Use an explicit Mission 11 tasks.db.",
    )(function)
    function = click.option(
        "--goals-file",
        "goals_file",
        default=None,
        type=click.Path(path_type=str),
        help="Use an explicit goals.json store.",
    )(function)
    function = click.option(
        "--json",
        "as_json",
        is_flag=True,
        help="Emit machine-readable JSON.",
    )(function)
    return function


def _parent_params() -> dict[str, Any]:
    ctx = click.get_current_context(silent=True)
    parent = ctx.parent if ctx is not None else None
    if parent is not None and isinstance(parent.params, dict):
        return parent.params
    return {}


def _cli_json(value: bool) -> bool:
    if value:
        return True
    return bool(_parent_params().get("as_json"))


def _service(goals_file: Optional[str], db_path: Optional[str], allow_dirs: Any):
    from openjarvis.goals import GoalService

    params = _parent_params()
    if goals_file is None:
        goals_file = params.get("goals_file")
    if db_path is None:
        db_path = params.get("db_path")
    if not allow_dirs:
        allow_dirs = params.get("allow_dirs") or ()
    return GoalService.from_config(
        store_path=goals_file,
        task_db_path=db_path,
        allow_dirs=tuple(allow_dirs or ()),
    )


def _load_json_arg(value: Optional[str]) -> Any:
    if value is None:
        return None
    try:
        text = (
            sys.stdin.read()
            if value == "-"
            else Path(value).expanduser().read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise click.ClickException(f"could not read {value!r}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise click.ClickException(f"invalid JSON in {value!r}: {exc}") from exc


def _split_ids(values: Any) -> list[str]:
    out: list[str] = []
    for raw in values or ():
        for part in str(raw).split(","):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def _goal_line(goal: Any) -> str:
    ms = (
        f"{goal.get('milestones_completed', 0)}/{goal.get('milestones_total', 0)} milestones"
        if "milestones_total" in goal
        else ""
    )
    target = goal.get("target_date") or "no explicit target date"
    progress = (
        f" progress={goal.get('progress_status')} [{goal.get('evidence_classification')}]"
        if goal.get("progress_status")
        else ""
    )
    return (
        f"{goal.get('goal_id')} [{goal.get('status')}] p{goal.get('priority')} "
        f"({goal.get('priority_label', '')}) {goal.get('level')} - {goal.get('title')} "
        f"| {ms}{progress} | target: {target}"
    )


def _print_goal_list(goals: Any) -> None:
    if not goals:
        click.echo("No goals recorded.")
        return
    for goal in goals:
        click.echo("  - " + _goal_line(goal))
        if goal.get("goal_id"):
            click.echo(f"    source: {goal.get('source', 'goals_store')}")


def _print_goal_detail(detail: Any) -> None:
    goal = detail.get("goal") or {}
    summary = detail.get("summary") or {}
    progress = detail.get("progress") or {}
    click.echo(f"GOAL {detail.get('goal_id')} - {detail.get('title')}")
    click.echo(
        f"  status={goal.get('status')} level={goal.get('level')} "
        f"priority=p{goal.get('priority')} ({goal.get('priority_label')}) "
        f"category={goal.get('category')}"
    )
    click.echo(f"  description: {goal.get('description') or '-'}")
    click.echo(f"  purpose: {goal.get('purpose') or '-'}")
    click.echo(
        f"  target date: {goal.get('target_date') or 'none recorded (not invented)'} | "
        f"parent: {goal.get('parent_id') or '-'}"
    )
    click.echo(
        f"  projects: {', '.join(goal.get('project_slugs') or []) or '-'} | "
        f"linked tasks: {', '.join(goal.get('task_ids') or []) or '-'}"
    )
    click.echo(
        f"  progress: {progress.get('progress_status')} "
        f"(reliable={progress.get('reliable')}, "
        f"evidence={progress.get('evidence_classification')}, "
        f"percent_calculated={progress.get('percent_calculated')})"
    )
    click.echo(f"    {progress.get('progress_reason')}")
    click.echo(
        f"    milestones: {progress.get('milestones_completed', 0)} completed / "
        f"{progress.get('milestones_total', 0)} total"
    )
    current = progress.get("current_milestone")
    if current:
        click.echo(
            f"    current milestone: {current.get('milestone_id')} - {current.get('title')}"
        )
    if progress.get("last_progress_update_iso"):
        click.echo(f"    last progress update: {progress.get('last_progress_update_iso')}")
    click.echo(
        f"    stale={progress.get('stale')} "
        + (f"({progress.get('stale_reason')})" if progress.get("stale") else "")
    )
    trend = progress.get("trend") or {}
    if trend.get("available"):
        click.echo(
            f"    trend: {trend.get('direction')} "
            f"(recent 7d={trend.get('recent_7d')}, previous 7d={trend.get('previous_7d')})"
        )
    else:
        click.echo(f"    trend: unavailable - {trend.get('reason', 'insufficient history')}")
    verified = progress.get("verified_accomplishments") or []
    click.echo(f"  verified accomplishments ({len(verified)}):")
    for item in verified:
        click.echo(
            f"    - {item.get('task_id') or item.get('milestone_id')}: "
            f"{item.get('progress_statement')} [{item.get('source')}]"
        )
    if not verified:
        click.echo("    - none verified")
    reported = progress.get("user_reported_progress") or []
    click.echo(f"  user-reported progress (not verified) ({len(reported)}):")
    for item in reported:
        click.echo(
            f"    - {item.get('title') or item.get('progress_statement')}: "
            f"{item.get('note') or ''}"
        )
    if not reported:
        click.echo("    - none")
    estimated = progress.get("estimated_progress") or []
    click.echo(f"  estimated progress (not verified) ({len(estimated)}):")
    for item in estimated:
        click.echo(f"    - {item.get('title')}: {item.get('note') or ''}")
    if not estimated:
        click.echo("    - none")
    blockers = detail.get("blockers") or []
    click.echo(f"  blockers ({len(blockers)}):")
    for item in blockers:
        click.echo(
            f"    - [{item.get('classification')}/{item.get('kind')}] "
            f"{item.get('title')}: {item.get('reason')}"
        )
    if not blockers:
        click.echo("    - none recorded")
    pending = detail.get("pending_approvals") or []
    click.echo(f"  pending Mission 11 approvals on linked tasks ({len(pending)}):")
    for item in pending:
        click.echo(
            f"    - task={item.get('task_id')} action={item.get('action_id')} "
            f"tool={item.get('tool')} risk={item.get('risk')}"
        )
    if not pending:
        click.echo("    - none")
    milestones = detail.get("milestones") or []
    click.echo(f"  milestones ({len(milestones)}):")
    for ms in milestones:
        click.echo(
            f"    - {ms.get('id')} [{ms.get('status')}] order={ms.get('order')} "
            f"{ms.get('title')} | target={ms.get('target_date') or 'none'} "
            f"effort={ms.get('estimated_minutes') or 'unknown'}"
        )
    if not milestones:
        click.echo("    - none")
    proposals = detail.get("proposals") or []
    click.echo(f"  proposals ({len(proposals)}):")
    for item in proposals:
        click.echo(
            f"    - {item.get('id')} [{item.get('status')}] source={item.get('source')} "
            f"valid={item.get('valid')} errors={item.get('error_count')} "
            f"warnings={item.get('warning_count')}"
        )
    if not proposals:
        click.echo("    - none")
    children = detail.get("child_goals") or []
    if children:
        click.echo("  child goals:")
        for child in children:
            click.echo(
                f"    - {child.get('goal_id')} [{child.get('status')}] "
                f"{child.get('title')}"
            )
    for text in summary.get("unknowns") or []:
        click.echo(f"  unknown: {text}")
    click.echo("  Actions: pause|resume|complete|archive, milestones, plan, daily, review")


def _print_proposal(proposal: Any) -> None:
    validation = proposal.get("validation") or {}
    normalized = proposal.get("normalized") or {}
    click.echo(
        f"PROPOSAL {proposal.get('id')} goal={proposal.get('goal_id')} "
        f"status={proposal.get('status')} source={proposal.get('source')}"
    )
    click.echo(
        f"  requires_review={proposal.get('requires_review')} "
        f"auto_executed={proposal.get('auto_executed')} "
        f"deadlines_invented={normalized.get('deadlines_invented')}"
    )
    click.echo(
        f"  validation: valid={validation.get('valid')} "
        f"errors={len(validation.get('errors') or [])} "
        f"warnings={len(validation.get('warnings') or [])}"
    )
    for err in validation.get("errors") or []:
        click.echo(f"    ERROR [{err.get('code')}] {err.get('message')}")
    for warn in validation.get("warnings") or []:
        click.echo(f"    warning [{warn.get('code')}] {warn.get('message')}")
    context = proposal.get("context_evidence") or {}
    if context:
        click.echo(
            f"  context evidence: used={context.get('used')} "
            f"records={len(context.get('records') or [])} "
            f"source={context.get('source', 'Mission 12 ContextEngine')}"
        )
    for ms in normalized.get("milestones") or []:
        click.echo(
            f"  milestone: {ms.get('key')} {ms.get('title')} "
            f"| target={ms.get('target_date') or 'none (not invented)'} "
            f"effort={ms.get('estimated_minutes') or 'unknown'}"
        )
        for task in ms.get("tasks") or []:
            deps = ", ".join(task.get("depends_on") or []) or "none"
            click.echo(
                f"    - task {task.get('key')} [{task.get('execution')}] "
                f"{task.get('title')} | effort={task.get('estimated_minutes') or 'unknown'} "
                f"| depends_on={deps}"
            )
            click.echo(f"      {task.get('description')}")
    if proposal.get("status") == "proposed":
        click.echo(
            f"  Next: inspect/edit with `jarvis goals edit {proposal.get('id')} "
            f"--outline FILE`, then `jarvis goals accept {proposal.get('id')}` "
            f"or `jarvis goals reject {proposal.get('id')}`. Acceptance only "
            "creates Mission 11 drafts; nothing is approved or run."
        )


def _print_priority_ranking(data: Any) -> None:
    click.echo(
        f"PRIORITY RANKING ({data.get('counts', {}).get('items', 0)} items, "
        f"deterministic={data.get('deterministic')}, llm_used={data.get('llm_used')})"
    )
    click.echo(f"  policy: {data.get('ranking_policy')}")
    if data.get("available_minutes") is not None:
        click.echo(f"  available minutes for fit check: {data.get('available_minutes')}")
    for item in data.get("items") or []:
        user = item.get("user_defined_priority") or {}
        system = item.get("system_calculated_priority") or {}
        rec = item.get("recommended_priority") or {}
        click.echo(
            f"  {item.get('rank')}. {item.get('id')} [{item.get('kind')}] "
            f"{item.get('title')}"
        )
        click.echo(
            f"     user_defined_priority=p{user.get('value')} ({user.get('label')}, "
            f"source={user.get('source')}) | "
            f"system_score={system.get('score')} band=p{system.get('band')} | "
            f"recommended=p{rec.get('value')} ({rec.get('source')}; never overrides user)"
        )
        click.echo(
            f"     importance={item.get('importance', {}).get('level')} | "
            f"urgency={item.get('urgency', {}).get('level')} "
            f"({item.get('urgency', {}).get('basis')}) | "
            f"ai_recommendation={item.get('ai_recommendation')}"
        )
        for factor in system.get("factors") or []:
            click.echo(
                f"       factor {factor.get('factor')}: {factor.get('contribution'):+g} "
                f"({factor.get('source')}) - {factor.get('explanation')}"
            )
        for note in item.get("uncertainties") or []:
            click.echo(f"       uncertainty: {note}")


def _print_daily_plan(plan: Any) -> None:
    click.echo(
        f"DAILY PLAN {plan.get('id')} date={plan.get('date')} status={plan.get('status')}"
    )
    click.echo(
        f"  availability: "
        + (
            f"{plan.get('availability_minutes')} min (provided by user)"
            if plan.get("availability_known")
            else "unknown (not invented)"
        )
        + f" | planned known minutes={plan.get('planned_minutes_known')} "
        f"| within_availability={plan.get('within_availability')} "
        f"| overload_prevented={plan.get('overload_prevented')}"
    )
    click.echo(
        f"  requires_review={plan.get('requires_user_review')} "
        f"auto_executed={plan.get('auto_executed')} "
        f"proof_of_execution={plan.get('proof_of_execution')}"
    )
    click.echo(f"  {plan.get('note')}")
    for note in plan.get("uncertainties") or []:
        click.echo(f"  uncertainty: {note}")
    click.echo(f"  planned items ({len(plan.get('items') or [])}):")
    for item in plan.get("items") or []:
        user = item.get("user_defined_priority") or {}
        click.echo(
            f"    {item.get('rank')}. {item.get('item_id')} [{item.get('kind')}] "
            f"{item.get('title')}"
        )
        click.echo(
            f"       priority: user=p{user.get('value')} ({user.get('source')}), "
            f"system={item.get('system_calculated_priority', {}).get('score')} "
            f"band=p{item.get('recommended_priority', {}).get('value')} | "
            f"importance={item.get('importance', {}).get('level')} "
            f"urgency={item.get('urgency', {}).get('level')}"
        )
        click.echo(
            f"       goal={item.get('goal_id') or '-'} milestone={item.get('milestone_id') or '-'} "
            f"task={item.get('task_id') or '-'} project={item.get('project') or '-'} "
            f"effort={item.get('estimated_minutes') if item.get('estimated_minutes') is not None else 'unknown'}"
        )
        click.echo(f"       expected outcome: {item.get('expected_outcome')}")
        click.echo(
            f"       execution={item.get('execution')} "
            f"deadline={item.get('deadline_iso') or 'none explicit'} "
            f"dependencies_remaining={item.get('dependencies_remaining')}"
        )
        for dep in item.get("dependencies") or []:
            click.echo(
                f"       depends_on {dep.get('key')} -> {dep.get('item_id')} "
                f"(resolved={dep.get('resolved')})"
            )
        for note in item.get("uncertainties") or []:
            click.echo(f"       uncertainty: {note}")
    deferred = plan.get("deferred") or []
    click.echo(f"  deferred items ({len(deferred)}):")
    for item in deferred:
        click.echo(
            f"    - {item.get('item_id')} [{item.get('kind')}] {item.get('title')}: "
            f"{item.get('defer_reason')}"
        )
    if not deferred:
        click.echo("    - none")
    if plan.get("status") == "proposed":
        click.echo(
            f"  Next: review, then `jarvis goals daily-accept {plan.get('id')}` "
            "or edit with daily-edit. Accepting never approves or runs a task."
        )


def _print_focus(session: Any) -> None:
    click.echo(
        f"FOCUS {session.get('id')} state={session.get('state')} "
        f"elapsed={session.get('elapsed_seconds')}s ({session.get('elapsed_minutes')} min)"
    )
    click.echo(
        f"  goal={session.get('goal_id') or '-'} milestone={session.get('milestone_id') or '-'} "
        f"task={session.get('task_id') or '-'} project={session.get('project') or '-'}"
    )
    click.echo(
        f"  start={session.get('start_time_iso')} end={session.get('end_time_iso') or '-'} "
        f"duration={session.get('duration_seconds')}s"
    )
    click.echo(
        f"  user_reported_outcome={session.get('user_reported_outcome') or '-'} "
        f"({session.get('outcome_classification')}) "
        f"outcome_is_verified={session.get('outcome_is_verified')}"
    )
    if session.get("notes"):
        click.echo(f"  notes: {session.get('notes')}")
    click.echo(
        f"  task_auto_completed={session.get('task_auto_completed')} "
        f"auto_executed={session.get('auto_executed', False)}"
    )
    if session.get("possibly_interrupted"):
        click.echo("  possibly_interrupted=True (finish explicitly with --interrupted if cut short)")
    if session.get("note"):
        click.echo(f"  {session.get('note')}")


def _print_milestones(goal_id: str, milestones: Any) -> None:
    click.echo(f"MILESTONES for goal {goal_id} ({len(milestones)})")
    if not milestones:
        click.echo("  - none recorded; progress cannot be calculated reliably")
        return
    for ms in milestones:
        click.echo(
            f"  - {ms.get('id')} [{ms.get('status')}] order={ms.get('order')} "
            f"{ms.get('title')}"
        )
        click.echo(
            f"    target={ms.get('target_date') or 'none explicit'} "
            f"effort={ms.get('estimated_minutes') or 'unknown'} "
            f"source={ms.get('source')}"
        )
        if ms.get("description"):
            click.echo(f"    {ms.get('description')}")
        for task in ms.get("suggested_tasks") or []:
            click.echo(
                f"    suggested task {task.get('key')}: {task.get('title')} "
                f"| task_id={task.get('task_id') or '-'} "
                f"| execution={task.get('execution')} "
                f"| depends_on={', '.join(task.get('depends_on') or []) or 'none'}"
            )
        for evidence in ms.get("completion_evidence") or []:
            click.echo(
                f"    evidence: verified={evidence.get('verified')} "
                f"classification={evidence.get('classification')} "
                f"source={evidence.get('source')} "
                f"task={evidence.get('task_id') or '-'}"
            )


def _print_review(review: Any) -> None:
    kind = review.get("kind")
    click.echo(
        f"{str(kind).upper().replace('_', ' ')} generated={review.get('generated_at')} "
        f"(deterministic={review.get('deterministic')}, llm_used={review.get('llm_used')}, "
        f"auto_modified={review.get('auto_modified')}, auto_executed={review.get('auto_executed')})"
    )
    if kind == "goal_review":
        assessment = review.get("strategy_assessment") or {}
        click.echo(
            f"  goal={review.get('goal_id')} - {review.get('goal_title')} "
            f"[{review.get('status')}]"
        )
        click.echo(
            f"  strategy realistic={assessment.get('realistic')} - {assessment.get('basis')}"
        )
    elif kind == "daily_review":
        click.echo(f"  date={review.get('date')} counts={json.dumps(review.get('counts') or {}, sort_keys=True)}")
    elif kind == "weekly_review":
        click.echo(
            f"  window={review.get('week_start')}..{review.get('week_end')} "
            f"counts={json.dumps(review.get('counts') or {}, sort_keys=True)}"
        )
    for item in review.get("findings") or []:
        click.echo(
            f"  [{item.get('classification')}/{item.get('kind')}] {item.get('detail')}"
        )
    for item in review.get("milestone_movement") or []:
        click.echo(
            f"  milestone movement: {item.get('goal_id')} {item.get('title')} "
            f"at {item.get('completed_at')} [{item.get('classification')}]"
        )
    for item in review.get("goals") or []:
        click.echo(
            f"  goal {item.get('goal_id')} [{item.get('status')}] {item.get('title')}: "
            f"progress={item.get('progress_status')} reliable={item.get('reliable')} "
            f"evidence={item.get('evidence_classification')} "
            f"milestones={item.get('milestones_completed')}/{item.get('milestones_total')} "
            f"stale={item.get('stale')}"
        )
    for item in review.get("planned_without_evidence") or []:
        click.echo(
            f"  planned without evidence: {item.get('item_id')} {item.get('title')} "
            f"({item.get('note')})"
        )
    for item in review.get("repeatedly_deferred") or []:
        click.echo(
            f"  repeatedly deferred: {item.get('title')} ({item.get('deferral_count')}x)"
        )
    for item in review.get("priority_adjustments") or []:
        click.echo(
            f"  priority adjustment: {json.dumps(item, sort_keys=True)}"
        )
    for item in review.get("missing_information") or []:
        click.echo(
            f"  missing information [{item.get('classification')}/{item.get('kind')}]: "
            f"{item.get('detail')}"
        )
    recommendations = review.get("recommendations") or []
    click.echo(f"  recommendations ({len(recommendations)}, advisory only):")
    for item in recommendations:
        click.echo(f"    - [{item.get('kind')}] {item.get('title')}: {item.get('detail')}")
        click.echo(f"      rationale: {item.get('rationale')}")
    if not recommendations:
        click.echo("    - none")
    if review.get("note"):
        click.echo(f"  {review.get('note')}")


@click.group(
    cls=_GoalGroup,
    invoke_without_command=True,
    help="Mission 14 personal goals and execution engine.",
)
@_common_options
@click.option("--status", default="", help="Filter goals by status.")
@click.option("--level", default="", help="Filter goals by level.")
@click.option("--include-archived", is_flag=True, help="Include archived goals.")
@click.option("--no-progress", is_flag=True, help="Skip progress computation in the list.")
@click.pass_context
def goals(
    ctx: click.Context,
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
    status: str,
    level: str,
    include_archived: bool,
    no_progress: bool,
) -> None:
    ctx.obj = {
        "as_json": as_json,
        "goals_file": goals_file,
        "db_path": db_path,
        "allow_dirs": allow_dirs,
    }
    if ctx.invoked_subcommand is not None:
        return
    service = _service(goals_file, db_path, allow_dirs)
    data = service.list_goals(
        status=status,
        level=level,
        include_archived=include_archived,
        with_progress=not no_progress,
    )
    if _cli_json(as_json):
        _dump_json({"kind": "goals_list", "goals": data, "count": len(data)})
    else:
        _print_goal_list(data)


@goals.command("list")
@_common_options
@click.option("--status", default="", help="Filter goals by status.")
@click.option("--level", default="", help="Filter goals by level.")
@click.option("--include-archived", is_flag=True, help="Include archived goals.")
@click.option("--no-progress", is_flag=True, help="Skip progress computation.")
def goals_list_cmd(
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
    status: str,
    level: str,
    include_archived: bool,
    no_progress: bool,
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    data = service.list_goals(
        status=status,
        level=level,
        include_archived=include_archived,
        with_progress=not no_progress,
    )
    if _cli_json(as_json):
        _dump_json({"kind": "goals_list", "goals": data, "count": len(data)})
    else:
        _print_goal_list(data)


@goals.command("create")
@_common_options
@click.argument("title_arg", required=False, metavar="TITLE")
@click.option("--title", "title_opt", default=None, help="Goal title.")
@click.option("--description", default="", help="Goal description.")
@click.option("--purpose", default="", help="Why this goal matters (never invented).")
@click.option("--category", default="general", show_default=True)
@click.option(
    "--level",
    type=click.Choice(["long_term", "medium_term", "short_term"]),
    default="long_term",
    show_default=True,
)
@click.option("--priority", type=int, default=3, show_default=True, help="1 = highest .. 5 = lowest.")
@click.option("--target-date", default=None, help="Explicit ISO date/time; never invented.")
@click.option("--parent", "parent_id", default="", help="Parent goal id.")
@click.option("--project", "projects", multiple=True, help="Related project slug (repeatable).")
@click.option("--task", "tasks", multiple=True, help="Link an existing Mission 11 task id.")
def goals_create_cmd(
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
    title_arg: Optional[str],
    title_opt: Optional[str],
    description: str,
    purpose: str,
    category: str,
    level: str,
    priority: int,
    target_date: Optional[str],
    parent_id: str,
    projects: Any,
    tasks: Any,
) -> None:
    title = title_opt if title_opt is not None else title_arg
    if not title:
        raise click.ClickException("Provide a goal title as an argument or --title")
    service = _service(goals_file, db_path, allow_dirs)
    goal = service.create_goal(
        title=title,
        description=description,
        purpose=purpose,
        category=category,
        level=level,
        priority=priority,
        target_date=target_date,
        parent_id=parent_id,
        project_slugs=list(projects or ()),
        task_ids=list(tasks or ()),
    )
    if _cli_json(as_json):
        _dump_json(goal)
    else:
        click.echo(f"Created goal {goal.get('id')}")
        click.echo("  " + _goal_line({**goal, "goal_id": goal.get("id")}))


@goals.command("show")
@_common_options
@click.argument("goal_id")
def goals_show_cmd(
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
    goal_id: str,
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    detail = service.get_goal(goal_id)
    if _cli_json(as_json):
        _dump_json(detail)
    else:
        _print_goal_detail(detail)


@goals.command("update")
@_common_options
@click.argument("goal_id")
@click.option("--title", default=None)
@click.option("--description", default=None)
@click.option("--purpose", default=None)
@click.option("--category", default=None)
@click.option(
    "--level",
    type=click.Choice(["long_term", "medium_term", "short_term"]),
    default=None,
)
@click.option("--priority", type=int, default=None)
@click.option("--target-date", default=None, help='Use "" to clear an explicit target date.')
@click.option("--parent", "parent_id", default=None, help='Use "" to detach from a parent goal.')
@click.option("--project", "projects", multiple=True, default=None, help="Replace related project slugs.")
def goals_update_cmd(
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
    goal_id: str,
    title: Optional[str],
    description: Optional[str],
    purpose: Optional[str],
    category: Optional[str],
    level: Optional[str],
    priority: Optional[int],
    target_date: Optional[str],
    parent_id: Optional[str],
    projects: Any,
) -> None:
    changes: dict[str, Any] = {}
    for key, value in (
        ("title", title),
        ("description", description),
        ("purpose", purpose),
        ("category", category),
        ("level", level),
        ("priority", priority),
        ("target_date", target_date),
        ("parent_id", parent_id),
    ):
        if value is not None:
            changes[key] = value
    if projects is not None:
        changes["project_slugs"] = list(projects)
    service = _service(goals_file, db_path, allow_dirs)
    result = service.update_goal(goal_id, **changes)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(
            f"Updated goal {goal_id}" if result.get("changed") else f"No changes for goal {goal_id}"
        )
        for field, diff in (result.get("changes") or {}).items():
            click.echo(f"  {field}: {diff.get('old')!r} -> {diff.get('new')!r}")
        click.echo("  Next: use pause/resume/complete/archive for status changes.")


def _goal_action(
    action: str,
    goal_id: str,
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
    *,
    reason: str = "",
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    if action == "pause":
        goal = service.pause_goal(goal_id, reason=reason)
    elif action == "resume":
        goal = service.resume_goal(goal_id, reason=reason)
    elif action == "complete":
        goal = service.complete_goal(goal_id, note=reason)
    else:
        goal = service.archive_goal(goal_id, reason=reason)
    if _cli_json(as_json):
        _dump_json(goal)
    else:
        click.echo(f"Goal {goal_id} is now {goal.get('status')} (explicit user action).")


@goals.command("pause")
@_common_options
@click.argument("goal_id")
@click.option("--reason", default="")
def goals_pause_cmd(as_json, goals_file, db_path, allow_dirs, goal_id, reason) -> None:
    _goal_action("pause", goal_id, as_json, goals_file, db_path, allow_dirs, reason=reason)


@goals.command("resume")
@_common_options
@click.argument("goal_id")
@click.option("--reason", default="")
def goals_resume_cmd(as_json, goals_file, db_path, allow_dirs, goal_id, reason) -> None:
    _goal_action("resume", goal_id, as_json, goals_file, db_path, allow_dirs, reason=reason)


@goals.command("complete")
@_common_options
@click.argument("goal_id")
@click.option("--note", default="")
def goals_complete_cmd(as_json, goals_file, db_path, allow_dirs, goal_id, note) -> None:
    _goal_action("complete", goal_id, as_json, goals_file, db_path, allow_dirs, reason=note)


@goals.command("archive")
@_common_options
@click.argument("goal_id")
@click.option("--reason", default="")
def goals_archive_cmd(as_json, goals_file, db_path, allow_dirs, goal_id, reason) -> None:
    _goal_action("archive", goal_id, as_json, goals_file, db_path, allow_dirs, reason=reason)


@goals.command("link-task")
@_common_options
@click.argument("goal_id")
@click.argument("task_id")
@click.option("--milestone", "milestone_id", default="")
def goals_link_task_cmd(
    as_json, goals_file, db_path, allow_dirs, goal_id, task_id, milestone_id
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    result = service.link_task(goal_id, task_id, milestone_id=milestone_id)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(f"Linked task {task_id} to goal {goal_id} (no execution/approval implied).")


@goals.command("milestones")
@_common_options
@click.argument("goal_id")
def goals_milestones_cmd(as_json, goals_file, db_path, allow_dirs, goal_id) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    items = service.list_milestones(goal_id)
    if _cli_json(as_json):
        _dump_json({"goal_id": goal_id, "milestones": items, "count": len(items)})
    else:
        _print_milestones(goal_id, items)


@goals.command("milestone-add")
@_common_options
@click.argument("goal_id")
@click.option("--title", required=True)
@click.option("--description", default="")
@click.option("--target-date", default=None, help="Explicit ISO date/time; never invented.")
@click.option("--estimated-minutes", type=float, default=None)
def goals_milestone_add_cmd(
    as_json, goals_file, db_path, allow_dirs, goal_id, title, description, target_date, estimated_minutes
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    ms = service.add_milestone(
        goal_id,
        title=title,
        description=description,
        target_date=target_date,
        estimated_minutes=estimated_minutes,
    )
    if _cli_json(as_json):
        _dump_json(ms)
    else:
        click.echo(
            f"Added milestone {ms.get('id')} to goal {goal_id}: {ms.get('title')}"
        )


@goals.command("milestone-complete")
@_common_options
@click.argument("milestone_id")
@click.option("--task", "task_id", default="", help="Verified Mission 11 COMPLETED task id.")
@click.option("--user-confirm", is_flag=True, help="Record explicit user-confirmed completion.")
@click.option("--note", default="", help="Required with --user-confirm; optional otherwise.")
def goals_milestone_complete_cmd(
    as_json, goals_file, db_path, allow_dirs, milestone_id, task_id, user_confirm, note
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    result = service.complete_milestone(
        milestone_id,
        task_id=task_id,
        user_confirmed=user_confirm,
        note=note,
    )
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(
            f"Milestone {milestone_id} completed; classification="
            f"{result.get('evidence_classification')} verified={result.get('verified')} "
            f"task_auto_completed={result.get('task_auto_completed')} "
            f"goal_auto_completed={result.get('goal_auto_completed')}"
        )


@goals.command("plan")
@_common_options
@click.argument("goal_id")
@click.option(
    "--outline",
    "outline_arg",
    default=None,
    help="JSON file (or - for stdin) with a custom outline to validate and propose.",
)
def goals_plan_cmd(
    as_json, goals_file, db_path, allow_dirs, goal_id, outline_arg
) -> None:
    """Propose a decomposition (deterministic default, no LLM)."""
    service = _service(goals_file, db_path, allow_dirs)
    outline = _load_json_arg(outline_arg)
    proposal = service.propose_decomposition(goal_id, outline=outline)
    if _cli_json(as_json):
        _dump_json(proposal)
    else:
        _print_proposal(proposal)


@goals.command("proposals")
@_common_options
@click.option("--goal", "goal_id", default="", help="Filter by goal id.")
@click.option("--status", default="", help="Filter by proposal status.")
def goals_proposals_cmd(
    as_json, goals_file, db_path, allow_dirs, goal_id, status
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    items = service.list_proposals(goal_id=goal_id, status=status)
    if _cli_json(as_json):
        _dump_json({"kind": "proposals", "proposals": items, "count": len(items)})
    else:
        if not items:
            click.echo("No decomposition proposals recorded.")
            return
        for proposal in items:
            validation = proposal.get("validation") or {}
            normalized = proposal.get("normalized") or {}
            click.echo(
                f"  - {proposal.get('id')} [{proposal.get('status')}] "
                f"goal={proposal.get('goal_id')} source={proposal.get('source')} "
                f"valid={validation.get('valid')} "
                f"milestones={normalized.get('milestone_count', len(normalized.get('milestones') or []))} "
                f"errors={len(validation.get('errors') or [])} "
                f"warnings={len(validation.get('warnings') or [])}"
            )


@goals.command("proposal")
@_common_options
@click.argument("proposal_id")
def goals_proposal_cmd(as_json, goals_file, db_path, allow_dirs, proposal_id) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    proposal = service.get_proposal(proposal_id)
    if _cli_json(as_json):
        _dump_json(proposal)
    else:
        _print_proposal(proposal)


@goals.command("edit")
@_common_options
@click.argument("proposal_id")
@click.option(
    "--outline",
    "outline_arg",
    required=True,
    help="JSON file (or - for stdin) with the edited outline.",
)
def goals_edit_cmd(
    as_json, goals_file, db_path, allow_dirs, proposal_id, outline_arg
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    outline = _load_json_arg(outline_arg)
    if outline is None:
        raise click.ClickException("An outline JSON document is required")
    proposal = service.edit_proposal(proposal_id, outline)
    if _cli_json(as_json):
        _dump_json(proposal)
    else:
        click.echo(f"Edited proposal {proposal_id}; revalidated and still requires review.")
        _print_proposal(proposal)


@goals.command("accept")
@_common_options
@click.argument("proposal_id")
def goals_accept_cmd(as_json, goals_file, db_path, allow_dirs, proposal_id) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    result = service.accept_proposal(proposal_id)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(
            f"Accepted proposal {proposal_id}: {len(result.get('milestone_ids') or [])} "
            f"milestone(s), {len(result.get('task_ids') or [])} Mission 11 draft task(s), "
            f"{len(result.get('suggested_only') or [])} suggestion(s) left as non-tasks."
        )
        for task_id in result.get("task_ids") or []:
            click.echo(f"  draft task: {task_id} (not approved, not executed)")
        for item in result.get("suggested_only") or []:
            click.echo(
                f"  suggestion only: {item.get('title')} [{item.get('execution')}]"
            )
        click.echo(
            f"  auto_executed={result.get('auto_executed')} "
            f"auto_approved={result.get('auto_approved')} execution={result.get('execution')}"
        )
        click.echo(f"  {result.get('note')}")


@goals.command("reject")
@_common_options
@click.argument("proposal_id")
@click.option("--reason", default="")
def goals_reject_cmd(
    as_json, goals_file, db_path, allow_dirs, proposal_id, reason
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    result = service.reject_proposal(proposal_id, reason=reason)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(
            f"Rejected proposal {proposal_id}; goals and milestones were not modified."
        )


@goals.command("priorities")
@_common_options
@click.option("--goal", "goal_id", default="", help="Limit to one goal id.")
@click.option("--project", default="", help="Limit to one project slug.")
@click.option("--available-minutes", type=float, default=None)
@click.option("--no-tasks", is_flag=True, help="Exclude task-level candidates.")
def goals_priorities_cmd(
    as_json, goals_file, db_path, allow_dirs, goal_id, project, available_minutes, no_tasks
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    data = service.priorities(
        goal_id=goal_id,
        project=project,
        available_minutes=available_minutes,
        include_tasks=not no_tasks,
    )
    if _cli_json(as_json):
        _dump_json(data)
    else:
        _print_priority_ranking(data)


@goals.command("priority-set")
@_common_options
@click.argument("task_id")
@click.argument("priority", type=int)
@click.option("--reason", default="")
def goals_priority_set_cmd(
    as_json, goals_file, db_path, allow_dirs, task_id, priority, reason
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    result = service.set_priority_override(task_id, priority, reason=reason)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(
            f"User priority override set: task {task_id} -> p{result.get('priority')} "
            f"({result.get('priority_label')}); user overrides remain authoritative."
        )


@goals.command("priority-clear")
@_common_options
@click.argument("task_id")
def goals_priority_clear_cmd(as_json, goals_file, db_path, allow_dirs, task_id) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    result = service.clear_priority_override(task_id)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(
            f"Cleared priority override for {task_id}."
            if result.get("cleared")
            else f"No priority override was set for {task_id}."
        )


@goals.command("daily")
@_common_options
@click.option("--date", default=None, help="YYYY-MM-DD (default: today UTC).")
@click.option("--available-minutes", type=float, default=None, help="Explicit time available; never assumed.")
@click.option("--goal", "goal_ids", multiple=True, help="Limit to goal id (repeatable).")
@click.option("--notes", default="")
def goals_daily_cmd(
    as_json, goals_file, db_path, allow_dirs, date, available_minutes, goal_ids, notes
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    plan = service.propose_daily_plan(
        date=date,
        available_minutes=available_minutes,
        goal_ids=list(goal_ids or ()),
        notes=notes,
    )
    if _cli_json(as_json):
        _dump_json(plan)
    else:
        _print_daily_plan(plan)


@goals.command("daily-list")
@_common_options
@click.option("--date", default="", help="Filter by YYYY-MM-DD.")
def goals_daily_list_cmd(as_json, goals_file, db_path, allow_dirs, date) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    plans = service.list_daily_plans(date=date)
    if _cli_json(as_json):
        _dump_json({"kind": "daily_plans", "plans": plans, "count": len(plans)})
    else:
        if not plans:
            click.echo("No daily plans recorded.")
            return
        for plan in plans:
            click.echo(
                f"  - {plan.get('id')} [{plan.get('status')}] date={plan.get('date')} "
                f"items={len(plan.get('items') or [])} deferred={len(plan.get('deferred') or [])} "
                f"availability={'known' if plan.get('availability_known') else 'unknown'}"
            )


@goals.command("daily-show")
@_common_options
@click.argument("plan_id")
def goals_daily_show_cmd(as_json, goals_file, db_path, allow_dirs, plan_id) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    plan = service.get_daily_plan(plan_id)
    if _cli_json(as_json):
        _dump_json(plan)
    else:
        _print_daily_plan(plan)


@goals.command("daily-accept")
@_common_options
@click.argument("plan_id")
def goals_daily_accept_cmd(as_json, goals_file, db_path, allow_dirs, plan_id) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    result = service.accept_daily_plan(plan_id)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(
            f"Accepted daily plan {plan_id}; auto_executed={result.get('auto_executed')} "
            f"auto_approved={result.get('auto_approved')}."
        )
        click.echo(f"  {result.get('note')}")


@goals.command("daily-edit")
@_common_options
@click.argument("plan_id")
@click.option("--order", "order_ids", multiple=True, help="Full item order by id (comma-separated or repeated).")
@click.option("--remove", "removed_ids", multiple=True, help="Item id to remove from the plan.")
@click.option("--defer", "deferred_ids", multiple=True, help="Item id to defer.")
@click.option("--restore", "restored_ids", multiple=True, help="Deferred item id to restore.")
@click.option("--available-minutes", type=float, default=None, help="Explicit time available.")
@click.option("--clear-availability", is_flag=True, help="Record availability as unknown again.")
@click.option("--note", default="")
def goals_daily_edit_cmd(
    as_json,
    goals_file,
    db_path,
    allow_dirs,
    plan_id,
    order_ids,
    removed_ids,
    deferred_ids,
    restored_ids,
    available_minutes,
    clear_availability,
    note,
) -> None:
    service = _service(goals_file, db_path, allow_dirs)
    kwargs: dict[str, Any] = {
        "order": _split_ids(order_ids) if order_ids else None,
        "removed_item_ids": _split_ids(removed_ids),
        "deferred_item_ids": _split_ids(deferred_ids),
        "restored_item_ids": _split_ids(restored_ids),
        "note": note,
    }
    if clear_availability:
        kwargs["availability_minutes"] = None
    elif available_minutes is not None:
        kwargs["availability_minutes"] = available_minutes
    result = service.edit_daily_plan(plan_id, **kwargs)
    if _cli_json(as_json):
        _dump_json(result)
    else:
        click.echo(f"Edited daily plan {plan_id}; goals and tasks were not changed.")
        _print_daily_plan(result.get("plan"))


@goals.command("review")
@_common_options
@click.option("--goal", "goal_id", default="", help="Run a single-goal strategy review.")
@click.option("--date", default=None, help="Daily review date (default: today UTC).")
@click.option("--weekly", is_flag=True, help="Run the weekly review.")
@click.option("--end", default=None, help="Weekly review window end (ISO date/time, default: now).")
def goals_review_cmd(
    as_json, goals_file, db_path, allow_dirs, goal_id, date, weekly, end
) -> None:
    if goal_id and (weekly or end):
        raise click.ClickException("Use --goal alone, or --weekly/--end for a weekly review")
    service = _service(goals_file, db_path, allow_dirs)
    if goal_id:
        review = service.goal_review(goal_id)
    elif weekly or end:
        review = service.weekly_review(end=end)
    else:
        review = service.daily_review(date=date)
    if _cli_json(as_json):
        _dump_json(review)
    else:
        _print_review(review)


def _print_goal_progress(data: Any) -> None:
    click.echo(
        f"PROGRESS goal={data.get('goal_id')} - {data.get('goal_title')} "
        f"[{data.get('goal_status')}]"
    )
    click.echo(
        f"  progress_status={data.get('progress_status')} reliable={data.get('reliable')} "
        f"evidence={data.get('evidence_classification')} "
        f"percent_calculated={data.get('percent_calculated')}"
    )
    click.echo(f"  {data.get('progress_reason')}")
    click.echo(
        f"  milestones: {data.get('milestones_completed')} completed / "
        f"{data.get('milestones_total')} total / "
        f"{len(data.get('remaining_milestones') or [])} remaining"
    )
    current = data.get("current_milestone")
    if current:
        click.echo(
            f"  current milestone: {current.get('milestone_id')} - {current.get('title')}"
        )
    if data.get("last_progress_update_iso"):
        click.echo(f"  last update: {data.get('last_progress_update_iso')}")
    if data.get("stale"):
        click.echo(f"  stale: True ({data.get('stale_reason')})")
    trend = data.get("trend") or {}
    if trend.get("available"):
        click.echo(
            f"  trend: {trend.get('direction')} (recent_7d={trend.get('recent_7d')}, "
            f"previous_7d={trend.get('previous_7d')})"
        )
    else:
        click.echo(f"  trend: unavailable - {trend.get('reason')}")
    for label, key in (
        ("verified accomplishments", "verified_accomplishments"),
        ("user-reported progress (not verified)", "user_reported_progress"),
        ("estimated progress (not verified)", "estimated_progress"),
        ("blockers", "current_blockers"),
    ):
        items = data.get(key) or []
        click.echo(f"  {label} ({len(items)}):")
        for item in items:
            if key == "current_blockers":
                click.echo(
                    f"    - [{item.get('classification')}/{item.get('kind')}] "
                    f"{item.get('title')}: {item.get('reason')}"
                )
            else:
                click.echo(
                    f"    - {item.get('task_id') or item.get('milestone_id') or item.get('id')}: "
                    f"{item.get('progress_statement') or item.get('note') or item.get('title')} "
                    f"[{item.get('classification') or item.get('source')}]"
                )
        if not items:
            click.echo("    - none")


def _print_progress_overview(data: Any) -> None:
    click.echo(
        f"PROGRESS OVERVIEW generated={data.get('generated_at')} "
        f"(deterministic={data.get('deterministic')}, llm_used={data.get('llm_used')}, "
        f"percent_calculated={data.get('percent_calculated')})"
    )
    counts = data.get("counts") or {}
    click.echo(
        f"  goals={counts.get('goals', 0)} "
        f"verified_evidence={counts.get('with_verified_evidence', 0)} "
        f"user_reported_only={counts.get('user_reported_only', 0)} "
        f"estimated_only={counts.get('estimated_only', 0)} "
        f"unknown={counts.get('unknown_progress', 0)} "
        f"cannot_calculate_reliably={counts.get('cannot_calculate_reliably', 0)} "
        f"stale={counts.get('stale_goals', 0)}"
    )
    click.echo(f"  {data.get('note')}")
    for goal in data.get("goals") or []:
        click.echo(
            f"  - {goal.get('goal_id')} [{goal.get('status')}] p{goal.get('priority')} "
            f"{goal.get('title')}: progress={goal.get('progress_status')} "
            f"reliable={goal.get('reliable')} evidence={goal.get('evidence_classification')} "
            f"milestones={goal.get('milestones_completed')}/{goal.get('milestones_total')} "
            f"verified={goal.get('verified_accomplishments')} "
            f"user_reported={goal.get('user_reported_progress')} "
            f"estimated={goal.get('estimated_progress')} blockers={goal.get('blockers')} "
            f"stale={goal.get('stale')}"
        )


def _focus_service(ctx: click.Context):
    obj = ctx.obj or {}
    return _service(obj.get("goals_file"), obj.get("db_path"), obj.get("allow_dirs"))


@click.group(
    cls=_GoalGroup,
    invoke_without_command=True,
    help="Focus sessions (persisted, explicit start/finish, never auto-complete tasks).",
)
@_common_options
@click.pass_context
def focus(
    ctx: click.Context,
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
) -> None:
    ctx.obj = {
        "as_json": as_json,
        "goals_file": goals_file,
        "db_path": db_path,
        "allow_dirs": allow_dirs,
    }
    if ctx.invoked_subcommand is not None:
        return
    service = _focus_service(ctx)
    data = service.focus_status()
    if _cli_json(as_json):
        _dump_json(data)
    elif data.get("session"):
        click.echo(f"Active focus sessions: {data.get('active_sessions')}")
        _print_focus(data["session"])
        click.echo(f"  {data.get('note')}")
    else:
        click.echo(data.get("note") or "No active focus session.")


@focus.command("start")
@click.option("--goal", "goal_id", default="")
@click.option("--milestone", "milestone_id", default="")
@click.option("--task", "task_id", default="")
@click.option("--project", default="")
@click.option("--notes", default="")
@click.pass_context
def focus_start_cmd(
    ctx: click.Context,
    goal_id: str,
    milestone_id: str,
    task_id: str,
    project: str,
    notes: str,
) -> None:
    service = _focus_service(ctx)
    session = service.start_focus(
        goal_id=goal_id,
        milestone_id=milestone_id,
        task_id=task_id,
        project=project,
        notes=notes,
    )
    if (ctx.obj or {}).get("as_json"):
        _dump_json(session)
    else:
        click.echo(
            f"Started focus session {session.get('id')}. Nothing was executed or completed."
        )
        _print_focus(session)


@focus.command("status")
@click.argument("session_id", required=False, default="")
@click.pass_context
def focus_status_cmd(ctx: click.Context, session_id: str) -> None:
    service = _focus_service(ctx)
    data = service.focus_status(session_id)
    if (ctx.obj or {}).get("as_json"):
        _dump_json(data)
    elif data.get("session"):
        click.echo(f"Active: {data.get('active')} (active sessions: {data.get('active_sessions')})")
        _print_focus(data["session"])
        if data.get("note"):
            click.echo(f"  {data.get('note')}")
    else:
        click.echo(data.get("note") or "No active focus session.")


@focus.command("finish")
@click.argument("session_id", required=False, default="")
@click.option("--outcome", default="", help="User-reported outcome (not independently verified).")
@click.option("--notes", default="")
@click.option("--interrupted", is_flag=True, help="Mark the session as interrupted rather than completed.")
@click.pass_context
def focus_finish_cmd(
    ctx: click.Context,
    session_id: str,
    outcome: str,
    notes: str,
    interrupted: bool,
) -> None:
    service = _focus_service(ctx)
    target = session_id
    if not target:
        current = service.focus_status()
        session = current.get("session")
        if not session:
            raise click.ClickException(
                "No active focus session to finish; pass a session id explicitly"
            )
        target = str(session.get("id") or "")
    result = service.finish_focus(
        target, outcome=outcome, notes=notes, interrupted=interrupted
    )
    if (ctx.obj or {}).get("as_json"):
        _dump_json(result)
    else:
        click.echo(
            f"Finished focus session {target} state={result.get('state')} "
            f"(task_auto_completed={result.get('task_auto_completed')}, "
            f"auto_executed={result.get('auto_executed')}, "
            f"progress_recorded={result.get('progress_recorded')})."
        )
        _print_focus(result)
        click.echo(f"  {result.get('note')}")


@focus.command("history")
@click.option("--limit", type=int, default=50, show_default=True)
@click.option("--goal", "goal_id", default="")
@click.option("--task", "task_id", default="")
@click.pass_context
def focus_history_cmd(
    ctx: click.Context, limit: int, goal_id: str, task_id: str
) -> None:
    service = _focus_service(ctx)
    sessions = service.focus_history(limit=limit, goal_id=goal_id, task_id=task_id)
    if (ctx.obj or {}).get("as_json"):
        _dump_json({"kind": "focus_history", "sessions": sessions, "count": len(sessions)})
    else:
        click.echo(f"FOCUS HISTORY ({len(sessions)})")
        for session in sessions:
            _print_focus(session)
        if not sessions:
            click.echo("  - none")


@click.group(
    cls=_GoalGroup,
    invoke_without_command=True,
    help="Evidence-based progress overview and updates (never arbitrary percentages).",
)
@_common_options
@click.pass_context
def progress(
    ctx: click.Context,
    as_json: bool,
    goals_file: Optional[str],
    db_path: Optional[str],
    allow_dirs: Any,
) -> None:
    ctx.obj = {
        "as_json": as_json,
        "goals_file": goals_file,
        "db_path": db_path,
        "allow_dirs": allow_dirs,
    }
    if ctx.invoked_subcommand is not None:
        return
    service = _focus_service(ctx)
    data = service.progress_overview()
    if _cli_json(as_json):
        _dump_json(data)
    else:
        _print_progress_overview(data)


@progress.command("overview")
@click.option("--include-archived", is_flag=True)
@click.option("--active-only", is_flag=True, help="Exclude completed goals.")
@click.pass_context
def progress_overview_cmd(
    ctx: click.Context, include_archived: bool, active_only: bool
) -> None:
    service = _focus_service(ctx)
    data = service.progress_overview(
        include_completed=not active_only,
        include_archived=include_archived,
    )
    if (ctx.obj or {}).get("as_json"):
        _dump_json(data)
    else:
        _print_progress_overview(data)


@progress.command("show")
@click.argument("goal_id")
@click.pass_context
def progress_show_cmd(ctx: click.Context, goal_id: str) -> None:
    service = _focus_service(ctx)
    data = service.goal_progress(goal_id)
    if (ctx.obj or {}).get("as_json"):
        _dump_json(data)
    else:
        _print_goal_progress(data)


@progress.command("update")
@click.argument("goal_id")
@click.option("--note", required=True, help="What happened (required, never fabricated).")
@click.option(
    "--classification",
    type=click.Choice(["user_reported_progress", "estimated_progress"]),
    default="user_reported_progress",
    show_default=True,
)
@click.option("--milestone", "milestone_id", default="")
@click.option("--task", "task_id", default="")
@click.option("--title", default="")
@click.option(
    "--evidence",
    "evidence_json",
    default=None,
    help="Optional JSON file (or -) with supporting evidence references.",
)
@click.pass_context
def progress_update_cmd(
    ctx: click.Context,
    goal_id: str,
    note: str,
    classification: str,
    milestone_id: str,
    task_id: str,
    title: str,
    evidence_json: Optional[str],
) -> None:
    service = _focus_service(ctx)
    evidence = _load_json_arg(evidence_json)
    if evidence is not None and not isinstance(evidence, list):
        evidence = [evidence]
    result = service.record_progress(
        goal_id,
        note=note,
        classification=classification,
        milestone_id=milestone_id,
        task_id=task_id,
        title=title,
        evidence=evidence,
    )
    if (ctx.obj or {}).get("as_json"):
        _dump_json(result)
    else:
        event = result.get("progress_event") or {}
        click.echo(
            f"Recorded progress update {event.get('id')} for goal {goal_id}: "
            f"classification={result.get('evidence_classification')} "
            f"verified={result.get('verified')}."
        )
        click.echo(f"  {result.get('note')}")
