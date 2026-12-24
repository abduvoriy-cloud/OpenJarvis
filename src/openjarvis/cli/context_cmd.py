"""``jarvis context`` - inspect and control structured personal context.

Every command reads and writes the same durable stores as the rest of
OpenJarvis: the configured fact store, the project registry and Mission 11
task records.  There is no separate context database and no hidden cache.
Commands that write go through the existing lifecycle (conflicts, supersession,
quarantine, history); deletion remains ``jarvis memory forget``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

import click
from rich.console import Console
from rich.markup import escape
from rich.table import Table


def _engine():
    from openjarvis.context import ContextEngine
    from openjarvis.core.config import load_config

    return ContextEngine.from_config(config=load_config())


def _dump_json(payload: Any) -> None:
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


def _utc(timestamp: Any) -> str:
    try:
        value = float(timestamp)
    except (TypeError, ValueError):
        return "-"
    if value <= 0:
        return "-"
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d")


def _parse_meta(values: tuple[str, ...]) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    for item in values or ():
        if "=" not in item:
            raise click.BadParameter(
                f"expected KEY=VALUE, got {item!r}", param_hint="--meta"
            )
        key, raw = item.split("=", 1)
        key = key.strip()
        if not key:
            raise click.BadParameter("metadata key must not be empty", param_hint="--meta")
        raw = raw.strip()
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            value = raw
        meta[key] = value
    return meta


def _print_record_line(console: Console, record: Any) -> None:
    """One compact context record line safe for Rich."""
    category = record.category or "note"
    provenance = record.provenance
    flags = [provenance]
    if not record.authoritative:
        flags.append("reference-only")
    if record.stale:
        flags.append(f"STALE: {record.stale_reason}")
    if record.status and record.status != "active":
        flags.append(record.status)
    project = record.project or "global"
    console.print(
        f"- [cyan]{escape(record.id or '?')}[/cyan] "
        f"[bold][{escape(category)}][/bold] "
        f"{escape(record.text)} "
        f"[dim]({escape(project)}; {'; '.join(escape(f) for f in flags)})[/dim]"
    )


def _mutate_error(exc: Exception) -> click.ClickException:
    return click.ClickException(str(exc))


@click.group(name="context")
def context() -> None:
    """Inspect and control structured personal context."""


# ---------------------------------------------------------------------------
# Read commands
# ---------------------------------------------------------------------------


@context.command("status")
@click.option("--json", "as_json", is_flag=True, default=False, help="JSON output.")
def status_cmd(as_json: bool) -> None:
    """Show context store counts, provenance, projects and task summary."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        payload = _engine().status()
    except ContextError as exc:
        raise _mutate_error(exc) from exc
    if as_json:
        _dump_json(payload)
        return
    console.print(payload["summary"])
    counts = payload["counts"]
    if counts["total"]:
        console.print(
            f"By category: {', '.join(f'{k}={v}' for k, v in payload['by_category'].items())}"
        )
        console.print(
            f"By provenance: {', '.join(f'{k}={v}' for k, v in payload['by_provenance'].items())}"
        )
        console.print(
            f"By project: {', '.join(f'{k}={v}' for k, v in payload['by_project'].items())}"
        )


@context.command("search")
@click.argument("query", nargs=-1, required=True)
@click.option("--project", "-p", default="", help="Project scope.")
@click.option("--category", "-c", multiple=True, help="Restrict to context categories.")
@click.option("--limit", "-k", type=click.IntRange(min=1), default=None)
@click.option("--max-chars", type=click.IntRange(min=1), default=None)
@click.option("--max-tokens", type=click.IntRange(min=1), default=None)
@click.option("--authoritative-only", is_flag=True, default=False)
@click.option("--all-projects", is_flag=True, default=False)
@click.option("--json", "as_json", is_flag=True, default=False)
def search_cmd(
    query: tuple[str, ...],
    project: str,
    category: tuple[str, ...],
    limit: Optional[int],
    max_chars: Optional[int],
    max_tokens: Optional[int],
    authoritative_only: bool,
    all_projects: bool,
    as_json: bool,
) -> None:
    """Search ranked context with selection reasons and provenance."""
    from openjarvis.context import ContextValidationError

    console = Console()
    text = " ".join(query).strip()
    try:
        result = _engine().search(
            text,
            project=project,
            categories=category or None,
            max_items=limit,
            max_chars=max_chars,
            max_tokens=max_tokens,
            authoritative_only=authoritative_only,
            all_projects=all_projects,
        )
    except ContextValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(result.to_dict(include_text=True, include_meta=False))
        return
    if not result.items and not result.conflicts:
        console.print(
            f"[yellow]No matching context[/yellow] (project={result.project or '-'}, "
            f"resolution={result.resolution})."
        )
        return
    console.print(
        f"[bold]Context search[/bold] ({len(result.items)} selected, "
        f"{result.tokens} est. tokens, {result.latency_ms:.1f} ms, "
        f"project={escape(result.project or 'global')}, "
        f"resolution={escape(result.resolution)})"
    )
    for item in result.items:
        project_label = item.project or "global"
        flags = [item.provenance]
        if not item.authoritative:
            flags.append("reference-only")
        if item.stale:
            flags.append(f"STALE: {item.stale_reason}")
        console.print(
            f"- [cyan]{escape(item.record_id or '?')}[/cyan] "
            f"[bold][{escape(item.category or 'note')}][/bold] "
            f"{escape(item.text)} "
            f"[dim]({escape(project_label)}; score {item.score:.3f}; "
            f"{'; '.join(escape(f) for f in flags)})[/dim]"
        )
        for reason in item.reasons[:4]:
            console.print(f"    [dim]- {escape(reason)}[/dim]")
    for conflict in result.conflicts:
        console.print(
            f"[yellow]Conflict[/yellow] ({escape(conflict.reason)}): "
            f"{escape(', '.join(conflict.record_ids))}"
        )
    if result.withheld:
        console.print(
            f"[yellow]{result.withheld} record(s) withheld[/yellow] (conflicted, "
            "quarantined or authority-excluded)."
        )
    if result.resolution_candidates:
        console.print(
            "[dim]Projects in scope: "
            + escape(", ".join(result.resolution_candidates))
            + "[/dim]"
        )


@context.command("explain")
@click.argument("query", nargs=-1, required=True)
@click.option("--project", "-p", default="", help="Project scope.")
@click.option("--limit", "-k", type=click.IntRange(min=1), default=None)
@click.option("--all-projects", is_flag=True, default=False)
@click.option("--json", "as_json", is_flag=True, default=False)
def explain_cmd(
    query: tuple[str, ...],
    project: str,
    limit: Optional[int],
    all_projects: bool,
    as_json: bool,
) -> None:
    """Explain exactly why each context record was selected."""
    console = Console()
    text = " ".join(query).strip()
    result = _engine().explain(
        text, project=project, max_items=limit, all_projects=all_projects
    )
    payload = result.to_dict(include_text=True, include_meta=False)
    if as_json:
        _dump_json(payload)
        return
    console.print(
        f"[bold]Explain[/bold]: query={escape(result.query)!r} "
        f"project={escape(result.project or 'global')} "
        f"resolution={escape(result.resolution)} "
        f"candidates={result.candidates_scanned} selected={len(result.items)} "
        f"chars={result.chars} tokens={result.tokens} "
        f"latency={result.latency_ms:.2f}ms"
    )
    for item in result.items:
        console.print(
            f"\n[cyan]{escape(item.record_id or '?')}[/cyan] "
            f"[bold][{escape(item.category or 'note')}][/bold] {escape(item.text)}"
        )
        console.print(
            f"  score={item.score:.4f}; provenance={escape(item.provenance)}; "
            f"authoritative={item.authoritative}; stale={item.stale}"
        )
        for name, value in item.components.items():
            console.print(f"    {name:11s} {value:.4f}")
        for reason in item.reasons:
            console.print(f"    - {escape(reason)}")
    console.print(
        f"\n[dim]dropped: score={result.dropped_by_score} "
        f"budget={result.dropped_by_budget} dedup={result.dropped_by_dedup} "
        f"conflict={result.dropped_by_conflict} "
        f"authority={result.dropped_by_authority}; withheld={result.withheld}; "
        f"conflicts={len(result.conflicts)}[/dim]"
    )


@context.command("projects")
@click.option("--json", "as_json", is_flag=True, default=False)
def projects_cmd(as_json: bool) -> None:
    """List recognized and data-backed projects with activity."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        engine = _engine()
        views = engine.projects_view(include_orphans=True)
        overview = engine.project_intelligence().overview()
    except ContextError as exc:
        raise _mutate_error(exc) from exc
    if as_json:
        _dump_json(
            {
                "recognized_projects": overview["recognized_projects"],
                "orphaned_projects": overview["orphaned_projects"],
                "active_projects": overview["active_projects"],
                "projects": [
                    view.to_dict(
                        include_text=True,
                        include_meta=False,
                        include_tasks=True,
                    )
                    for view in views
                ],
            }
        )
        return
    if not views:
        console.print(
            "[yellow]No projects yet.[/yellow] Add one with "
            "[bold]jarvis memory project add <slug>[/bold]."
        )
        return
    table = Table(title=f"Context projects ({len(views)})")
    table.add_column("Slug", style="cyan")
    table.add_column("Name")
    table.add_column("Records", justify="right")
    table.add_column("Tasks", justify="right")
    table.add_column("Verified", justify="right")
    table.add_column("Conflicts", justify="right")
    table.add_column("Status")
    for view in views:
        counts = view.counts()
        records = len(view.all_records)
        state = "registered" if view.registered else "orphaned (data only)"
        if not view.has_data:
            state = "registered, no activity"
        table.add_row(
            escape(view.slug),
            escape(view.name or "-"),
            str(records),
            str(counts["tasks"]),
            str(counts["verified_progress"]),
            str(counts["conflicts"]),
            escape(state),
        )
    console.print(table)


@context.command("project")
@click.argument("slug")
@click.option("--json", "as_json", is_flag=True, default=False)
def project_cmd(slug: str, as_json: bool) -> None:
    """Show one project's goals, decisions, constraints, tasks and progress."""
    from openjarvis.context import ContextValidationError

    console = Console()
    try:
        view = _engine().project_view(slug)
    except ContextValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(view.to_dict(include_text=True, include_meta=True))
        return
    title = view.name or view.slug
    console.print(
        f"[bold]Project {escape(title)}[/bold] ([cyan]{escape(view.slug)}[/cyan])"
    )
    if view.description:
        console.print(escape(view.description))
    if view.orphaned:
        console.print(
            "[yellow]Not registered in the project registry; shown from stored "
            "records/tasks only.[/yellow]"
        )
    counts = view.counts()
    console.print(
        f"goals={counts['goals']} decisions={counts['decisions']} "
        f"preferences={counts['preferences']} constraints={counts['constraints']} "
        f"milestones={counts['milestones']} blockers={counts['blockers']} "
        f"ongoing={counts['ongoing_work']} knowledge={counts['knowledge']} "
        f"tasks={counts['tasks']} verified_progress={counts['verified_progress']} "
        f"conflicts={counts['conflicts']} stale={counts['stale']} "
        f"withheld={counts['withheld']}"
    )

    def section(label: str, records: list[Any]) -> None:
        if not records:
            return
        console.print(f"\n[bold]{label}[/bold]")
        for record in records:
            _print_record_line(console, record)

    section("Goals", view.goals)
    section("Project notes", view.project_notes)
    section("Decisions", view.decisions)
    section("Preferences", view.preferences)
    section("Constraints", view.constraints)
    section("Milestones", view.milestones)
    section("Blockers", view.blockers)
    section("Ongoing work", view.ongoing_work)
    section("Knowledge", view.knowledge)
    section("Conflicted records (needs review)", view.conflicts)
    section("Possibly stale records", view.stale_records)
    if view.tasks:
        console.print(f"\n[bold]Tasks[/bold] ({len(view.tasks)})")
        for task in view.tasks:
            progress = (
                f"verified progress: {task.progress_statement}"
                if task.verified_progress
                else f"{task.verification_status}; failed={task.failed}"
            )
            console.print(
                f"- [cyan]{escape(task.task_id)}[/cyan] {escape(task.state)} "
                f"{escape(task.goal)} [dim]({escape(progress)})[/dim]"
            )
    if view.verified_progress:
        console.print(f"\n[bold]Verified progress[/bold]")
        for task in view.verified_progress:
            console.print(f"- {escape(task.task_id)}: {escape(task.progress_statement)}")
    if view.dependencies:
        console.print(f"\n[bold]Dependencies[/bold]")
        for dep in view.dependencies:
            origin = dep.get("from_task_id") or dep.get("from_record_id") or "?"
            console.print(
                f"- {escape(str(origin))} -> {escape(str(dep.get('depends_on', '')))} "
                f"[dim]({escape(str(dep.get('source', '')))})[/dim]"
            )
    if view.unassigned_task_count:
        console.print(
            f"\n[dim]{view.unassigned_task_count} task(s) in the task store have no "
            "project scope and are not counted for this project.[/dim]"
        )


@context.command("decisions")
@click.option("--project", "-p", default="", help="Project scope.")
@click.option("--all-projects", is_flag=True, default=False)
@click.option("--json", "as_json", is_flag=True, default=False)
def decisions_cmd(project: str, all_projects: bool, as_json: bool) -> None:
    """List current and disputed decision records, preserving provenance."""
    console = Console()
    try:
        records = _engine().decisions(project=project, all_projects=all_projects)
    except Exception as exc:  # context errors subclass RuntimeError/ValueError
        from openjarvis.context import ContextError

        if isinstance(exc, ContextError):
            raise click.ClickException(str(exc)) from exc
        raise
    if as_json:
        _dump_json(
            {
                "count": len(records),
                "decisions": [
                    record.to_dict(include_text=True, include_meta=True)
                    for record in records
                ],
            }
        )
        return
    if not records:
        console.print("[yellow]No decision records found.[/yellow]")
        return
    console.print(f"[bold]Decisions[/bold] ({len(records)})")
    for record in records:
        _print_record_line(console, record)


@context.command("recommendations")
@click.option("--project", "-p", default="", help="Restrict to one project.")
@click.option("--limit", "-k", type=click.IntRange(min=1), default=25)
@click.option("--json", "as_json", is_flag=True, default=False)
def recommendations_cmd(project: str, limit: int, as_json: bool) -> None:
    """Show deterministic, evidence-backed suggestions. Nothing is executed."""
    from openjarvis.context import ContextValidationError

    console = Console()
    try:
        payload = _engine().recommendations(project=project, max_items=limit)
    except ContextValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(payload)
        return
    items = payload["recommendations"]
    if not items:
        console.print("[yellow]No recommendations.[/yellow]")
        return
    scope = payload["scope"]
    console.print(
        f"[bold]Recommendations[/bold] ({len(items)}; scope="
        f"{escape(scope.get('project') or 'all active projects')}; "
        "review-only, nothing executed)"
    )
    for item in items:
        console.print(
            f"- [cyan]{escape(item['id'])}[/cyan] "
            f"[bold]{escape(item['kind'])}[/bold] (p{item['priority']}) "
            f"{escape(item['title'])}"
        )
        console.print(f"    {escape(item['detail'])}")
        console.print(
            f"    [dim]reason: {escape(item['reason'])}; "
            f"evidence: {escape(', '.join(str(e.get('id', e.get('type'))) for e in item['evidence']))}[/dim]"
        )
        if item.get("suggested_review"):
            console.print(f"    [dim]review: {escape(item['suggested_review'])}[/dim]")


@context.command("inspect")
@click.argument("record_id")
@click.option("--json", "as_json", is_flag=True, default=False)
def inspect_cmd(record_id: str, as_json: bool) -> None:
    """Show one record with provenance, history, conflicts and lifecycle."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        payload = _engine().inspect(record_id)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(payload)
        return
    record = payload["record"]
    console.print(f"[bold]Record {escape(record['id'])}[/bold]")
    console.print(f"text: {escape(record['text'])}")
    console.print(
        f"category={escape(record['category'] or 'uncategorized')} "
        f"project={escape(record['project'] or 'global')} "
        f"provenance={escape(record['provenance'])} "
        f"authoritative={record['authoritative']} trust={escape(record['trust'])} "
        f"status={escape(record['status'])} kind={escape(record['kind'])} "
        f"source={escape(record['source'])}"
    )
    console.print(
        f"importance={record['importance']} created={_utc(record['created_at'])} "
        f"updated={_utc(record['updated_at'])} stale={record['stale']}"
        + (f" ({escape(record['stale_reason'])})" if record.get("stale_reason") else "")
    )
    if record.get("meta"):
        console.print(f"meta: {escape(json.dumps(record['meta'], ensure_ascii=False))}")
    lifecycle = payload["lifecycle"]
    console.print(
        f"supersedes={escape(lifecycle['supersedes'] or '-')} "
        f"superseded_by={escape(lifecycle['superseded_by'] or '-')}"
    )
    if payload["conflicts"]:
        console.print(f"\n[bold]Conflicting records[/bold] ({len(payload['conflicts'])})")
        for item in payload["conflicts"]:
            console.print(
                f"- [cyan]{escape(item['id'])}[/cyan] "
                f"[{escape(item['category'] or 'note')}] {escape(item['text'])} "
                f"[dim]({escape(item['provenance'])}, {escape(item['status'])})[/dim]"
            )
    if payload["history"]:
        console.print(f"\n[bold]History[/bold] ({len(payload['history'])})")
        for item in payload["history"]:
            console.print(
                f"- [cyan]{escape(item['id'])}[/cyan] "
                f"{escape(item['status'])} {escape(item['text'])}"
            )
    console.print(f"\n[dim]{escape(lifecycle['deletion'])}[/dim]")


@context.command("conflicts")
@click.option("--project", "-p", default="", help="Project scope.")
@click.option("--all-projects", is_flag=True, default=False)
@click.option("--json", "as_json", is_flag=True, default=False)
def conflicts_cmd(project: str, all_projects: bool, as_json: bool) -> None:
    """List stored conflicts and contradictory active record pairs."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        summaries = _engine().conflicts(project=project, all_projects=all_projects)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(
            {
                "count": len(summaries),
                "conflicts": [
                    summary.to_dict(include_text=True) for summary in summaries
                ],
            }
        )
        return
    if not summaries:
        console.print("[green]No conflicts detected.[/green]")
        return
    console.print(f"[bold]Conflicts[/bold] ({len(summaries)})")
    for summary in summaries:
        console.print(
            f"- [yellow]{escape(summary.reason)}[/yellow] "
            f"(project={escape(summary.project or 'global')}; "
            f"records={escape(', '.join(summary.record_ids))})"
        )
        for item in summary.records:
            console.print(
                f"    [cyan]{escape(item['id'])}[/cyan] "
                f"[{escape(item['category'] or 'note')}] {escape(item['text'])} "
                f"[dim]({escape(item['provenance'])}, {escape(item['status'])})[/dim]"
            )


@context.command("stale")
@click.option("--project", "-p", default="", help="Project scope.")
@click.option("--all-projects", is_flag=True, default=False)
@click.option("--json", "as_json", is_flag=True, default=False)
def stale_cmd(project: str, all_projects: bool, as_json: bool) -> None:
    """List active records whose age exceeds the category review threshold."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        records = _engine().stale_records(
            project=project, all_projects=all_projects
        )
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(
            {
                "count": len(records),
                "stale": [
                    record.to_dict(include_text=True, include_meta=True)
                    for record in records
                ],
            }
        )
        return
    if not records:
        console.print("[green]No stale records.[/green]")
        return
    console.print(f"[bold]Possibly stale records[/bold] ({len(records)})")
    for record in records:
        _print_record_line(console, record)


# ---------------------------------------------------------------------------
# User-control commands (writes through the existing lifecycle)
# ---------------------------------------------------------------------------


@context.command("remember")
@click.argument("text", nargs=-1, required=True)
@click.option(
    "--category",
    "-c",
    default="",
    help="goal|project|preference|decision|ongoing_work|knowledge|constraint|milestone|blocker",
)
@click.option("--project", "-p", default="", help="Project scope.")
@click.option(
    "--provenance",
    default="user_provided",
    help="user_provided|user_approved|verified_system|imported|derived|unverified_inference",
)
@click.option("--importance", type=click.FloatRange(0.0, 1.0), default=None)
@click.option("--meta", "meta_items", multiple=True, help="Structured meta KEY=VALUE (repeatable).")
@click.option("--kind", type=click.Choice(["fact", "event"]), default="fact")
@click.option("--json", "as_json", is_flag=True, default=False)
def remember_cmd(
    text: tuple[str, ...],
    category: str,
    project: str,
    provenance: str,
    importance: Optional[float],
    meta_items: tuple[str, ...],
    kind: str,
    as_json: bool,
) -> None:
    """Store a structured context record. Decisions/goals are conflict-protected."""
    from openjarvis.context import ContextError

    console = Console()
    statement = " ".join(text).strip()
    try:
        outcome = _engine().remember(
            statement,
            category=category,
            project=project,
            provenance=provenance,
            importance=importance,
            meta=_parse_meta(meta_items),
            kind=kind,
        )
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(outcome.to_dict())
    elif outcome.outcome.duplicate:
        console.print(
            "[yellow]Already remembered:[/yellow] "
            + escape(outcome.record.text if outcome.record else statement)
        )
    elif outcome.outcome.quarantined:
        console.print(
            "[red]Stored as quarantined/untrusted.[/red] It will not be used as "
            "authoritative context until reviewed and approved."
        )
    elif outcome.outcome.conflicts:
        console.print(
            "[yellow]Conflict recorded; existing record preserved and neither value "
            "is authoritative until you decide.[/yellow]"
        )
        console.print(
            f"Resolve with [bold]jarvis memory resolve {outcome.record.id} "
            f"--keep {outcome.outcome.conflicts[0].id}[/bold] or "
            f"[bold]--discard {outcome.record.id}[/bold]."
        )
    elif outcome.record is not None:
        _print_record_line(console, outcome.record)
    if outcome.outcome.conflicts:
        raise SystemExit(3)
    if outcome.record is None:
        console.print("[red]Could not store that context record.[/red]")
        raise SystemExit(1)


@context.command("correct")
@click.argument("record_id")
@click.argument("text", nargs=-1, required=True)
@click.option("--category", "-c", default=None, help="New category (default: keep).")
@click.option("--provenance", default="user_provided")
@click.option("--meta", "meta_items", multiple=True, help="Additional meta KEY=VALUE.")
@click.option("--note", default="", help="Why the correction was made.")
@click.option("--json", "as_json", is_flag=True, default=False)
def correct_cmd(
    record_id: str,
    text: tuple[str, ...],
    category: Optional[str],
    provenance: str,
    meta_items: tuple[str, ...],
    note: str,
    as_json: bool,
) -> None:
    """Correct a record; the previous version is kept as superseded history."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        outcome = _engine().correct(
            record_id,
            " ".join(text).strip(),
            category=category,
            provenance=provenance,
            meta=_parse_meta(meta_items),
            note=note,
        )
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(outcome.to_dict())
        return
    if outcome.record is not None:
        console.print("[green]Corrected:[/green]")
        _print_record_line(console, outcome.record)
        console.print(
            f"[dim]Previous record {escape(record_id)} remains in history as "
            "superseded.[/dim]"
        )
    else:
        console.print(
            "[yellow]Correction recorded as a conflict; the previous record was "
            "preserved. Resolve it with `jarvis memory resolve`.[/yellow]"
        )
        raise SystemExit(3)


@context.command("approve")
@click.argument("record_id")
@click.option("--note", default="", help="Approval note.")
@click.option("--json", "as_json", is_flag=True, default=False)
def approve_cmd(record_id: str, note: str, as_json: bool) -> None:
    """Explicitly approve a stored inference/import as user-approved context."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        outcome = _engine().approve(record_id, note=note)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(outcome.to_dict())
        return
    if outcome.record is not None:
        console.print("[green]Approved:[/green]")
        _print_record_line(console, outcome.record)


@context.command("irrelevant")
@click.argument("record_id")
@click.option("--reason", default="", help="Why this record is not relevant.")
@click.option("--json", "as_json", is_flag=True, default=False)
def irrelevant_cmd(record_id: str, reason: str, as_json: bool) -> None:
    """Mark a record irrelevant (superseded status; never hard-deleted)."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        outcome = _engine().mark_irrelevant(record_id, reason=reason)
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(outcome.to_dict())
        return
    console.print(
        "[green]Marked irrelevant[/green] (kept in history; use "
        "`jarvis memory forget` for deletion)."
    )


@context.command("resolve")
@click.argument("record_id")
@click.option("--keep", "keep_id", default="", help="Record id whose value should stand.")
@click.option("--discard", is_flag=True, default=False, help="Accept no winner.")
@click.option("--note", default="", help="Resolution note.")
@click.option("--json", "as_json", is_flag=True, default=False)
def resolve_cmd(
    record_id: str, keep_id: str, discard: bool, note: str, as_json: bool
) -> None:
    """Resolve a stored conflict using the existing memory lifecycle."""
    from openjarvis.context import ContextError

    console = Console()
    try:
        payload = _engine().resolve_conflict(
            record_id,
            keep=keep_id or None,
            discard=discard,
            note=note,
        )
    except ContextError as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        _dump_json(payload)
        return
    console.print("[green]Conflict resolved.[/green] No record was deleted.")
    _print_record_line(console, _record_from_payload(payload["record"]))


def _record_from_payload(data: dict[str, Any]) -> Any:
    from openjarvis.context import ContextRecord

    return ContextRecord(
        id=str(data.get("id", "")),
        text=str(data.get("text", "")),
        category=str(data.get("category", "")),
        project=str(data.get("project", "")),
        provenance=str(data.get("provenance", "")),
        authoritative=bool(data.get("authoritative", False)),
        trust=str(data.get("trust", "")),
        status=str(data.get("status", "")),
        kind=str(data.get("kind", "")),
        source=str(data.get("source", "")),
        importance=float(data.get("importance", 0.0) or 0.0),
        created_at=float(data.get("created_at", 0.0) or 0.0),
        updated_at=float(data.get("updated_at", 0.0) or 0.0),
        stale=bool(data.get("stale", False)),
        stale_reason=str(data.get("stale_reason", "")),
        meta=dict(data.get("meta") or {}),
    )


__all__ = ["context"]
