"""``jarvis workflow`` — workflow management commands."""

from __future__ import annotations

import click
from rich.console import Console
from rich.table import Table


@click.group()
def workflow() -> None:
    """Manage workflows — list, run, status."""


@workflow.command("list")
def list_workflows() -> None:
    """List available workflow definitions."""
    console = Console(stderr=True)
    try:
        from openjarvis.workflow.loader import discover_workflows

        workflows = discover_workflows()
        if not workflows:
            console.print("[dim]No workflows found.[/dim]")
            return
        table = Table(title="Workflows")
        table.add_column("Name", style="cyan")
        table.add_column("Nodes", style="green")
        for name, wf in workflows.items():
            table.add_row(name, str(len(wf.nodes) if hasattr(wf, "nodes") else "?"))
        console.print(table)
    except ImportError:
        console.print("[dim]No workflows found. Define workflows in TOML files.[/dim]")
    except Exception as exc:
        console.print(f"[red]Error: {exc}[/red]")


@workflow.command()
@click.argument("workflow_name")
@click.option("--input", "input_text", default=None, help="Input text for workflow.")
def run(workflow_name: str, input_text: str | None) -> None:
    """Run a workflow by name."""
    console = Console(stderr=True, markup=False)
    try:
        from openjarvis.workflow.loader import discover_workflows

        workflows = discover_workflows()
        if workflow_name not in workflows:
            raise click.ClickException(f"Workflow '{workflow_name}' not found.")

        from openjarvis.system.builder import SystemBuilder

        system = SystemBuilder().workflow(True).build()
        try:
            workflow_engine = system.workflow_engine
            if workflow_engine is None:
                raise click.ClickException(
                    "Workflow engine is unavailable; check workflow configuration."
                )
            graph = workflows[workflow_name]
            result = workflow_engine.run(
                graph,
                system,
                initial_input=input_text or "",
            )
        finally:
            system.close()

        state = "completed" if result.success else "incomplete"
        console.print(
            f"Workflow {workflow_name}: {state} (task {result.task_id or 'unknown'})"
        )
        for step in result.steps:
            if getattr(step, "cancelled", False):
                status = "cancelled"
            elif step.blocked:
                status = f"blocked: {step.error or step.output}"
            else:
                status = (
                    "succeeded"
                    if step.success
                    else f"failed: {step.error or step.output}"
                )
            verification = getattr(step.verification_status, "value", "not_verified")
            console.print(
                f"  {step.node_id}: {status}; verification={verification}; "
                f"attempts={step.attempts}"
            )
        if result.final_output:
            click.echo(result.final_output)
        if not result.success:
            reason = (
                "; ".join(result.needs_attention)
                or "one or more steps did not complete"
            )
            raise click.ClickException(f"Workflow incomplete: {reason}")
    except ImportError:
        raise click.ClickException("Workflow system not available.") from None
    except Exception as exc:
        if isinstance(exc, click.ClickException):
            raise
        raise click.ClickException(f"Workflow execution failed: {exc}") from exc


@workflow.command()
def status() -> None:
    """Show interrupted or review-required workflow runs."""
    console = Console(stderr=True, markup=False)
    _print_runs(console, statuses={"INTERRUPTED", "NEEDS_REVIEW", "RUNNING"})


@workflow.command("runs")
@click.option("--status", "run_status", default="", help="Filter by exact state.")
def runs(run_status: str) -> None:
    """List persisted workflow runs."""
    _print_runs(Console(stderr=True, markup=False), status=run_status)


def _print_runs(
    console: Console, *, status: str = "", statuses: set[str] | None = None
) -> None:
    from openjarvis.workflow.state import WorkflowRunStore

    try:
        rows = WorkflowRunStore().list_runs(status=status)
    except Exception as exc:
        raise click.ClickException(f"Could not read workflow state: {exc}") from exc
    if statuses is not None:
        rows = [row for row in rows if row["status"] in statuses]
    if not rows:
        console.print("No matching workflow runs.")
        return
    table = Table(title="Workflow runs")
    for name in ("Run ID", "Workflow", "Status", "Updated", "Recoveries"):
        table.add_column(name)
    for row in rows:
        table.add_row(
            row["run_id"],
            row["workflow_name"],
            row["status"],
            f"{row['updated_at']:.0f}",
            str(row["recovery_count"]),
        )
    console.print(table)


@workflow.command("cancel")
@click.argument("run_id")
@click.option(
    "--reason", default="Cancelled by user", help="Reason recorded with the run."
)
def cancel_run(run_id: str, reason: str) -> None:
    """Cancel a persisted run so it cannot execute further or be resumed."""
    from openjarvis.workflow.state import WorkflowRunStore

    try:
        run_row = WorkflowRunStore().cancel_run(run_id, reason=reason)
    except Exception as exc:
        raise click.ClickException(f"Could not cancel workflow run: {exc}") from exc
    console = Console(stderr=True, markup=False)
    console.print(f"Workflow run {run_id}: {run_row['status']}")
    console.print(
        "No further steps will start. An in-flight step records its real "
        "outcome; the run cannot be resumed."
    )


@workflow.command("show")
@click.argument("run_id")
def show_run(run_id: str) -> None:
    """Show persisted run and step details."""
    from openjarvis.workflow.state import WorkflowRunStore

    try:
        store = WorkflowRunStore()
        run_row = store.get_run(run_id)
    except Exception as exc:
        raise click.ClickException(f"Could not read workflow state: {exc}") from exc
    if run_row is None:
        raise click.ClickException(f"Workflow run not found: {run_id}")
    console = Console(stderr=True, markup=False)
    console.print(f"{run_row['workflow_name']} · {run_row['status']} · {run_id}")
    table = Table(title="Steps")
    for name in ("Step", "Status", "Attempts", "Verification", "Error"):
        table.add_column(name)
    for step in store.get_steps(run_id):
        table.add_row(
            step["node_id"],
            step["status"],
            str(step["attempts"]),
            step["verification_status"],
            step["error"],
        )
    console.print(table)
    for event in store.get_events(run_id):
        if event["event"] in {
            "recovered",
            "review_required",
            "retry_approved",
            "run_cancelled",
            "step_cancelled",
        }:
            console.print(
                f"{event['created_at']:.0f} {event['event']} {event['node_id']}"
            )


@workflow.command("resume")
@click.argument("run_id")
@click.option(
    "--retry-step", "retry_steps", multiple=True, help="Step to retry after review."
)
def resume_run(run_id: str, retry_steps: tuple[str, ...]) -> None:
    """Safely resume a persisted run; action retries require confirmation."""
    from openjarvis.orchestration.durable import ORCHESTRATION_WORKFLOW_NAME
    from openjarvis.workflow.state import WorkflowRunStore

    try:
        store = WorkflowRunStore()
        run_row = store.get_run(run_id)
    except Exception as exc:
        raise click.ClickException(f"Could not read workflow state: {exc}") from exc
    if run_row is None:
        raise click.ClickException(f"Workflow run not found: {run_id}")
    workflow_name = run_row["workflow_name"]
    orchestration_run = workflow_name == ORCHESTRATION_WORKFLOW_NAME
    graph = None
    if not orchestration_run:
        from openjarvis.workflow.loader import discover_workflows

        try:
            workflows = discover_workflows()
        except Exception as exc:
            raise click.ClickException(
                f"Could not load workflow definitions: {exc}"
            ) from exc
        graph = workflows.get(workflow_name)
        if graph is None:
            raise click.ClickException(
                f"Workflow definition '{workflow_name}' is unavailable."
            )
    for node_id in retry_steps:
        if not click.confirm(
            f"Have you inspected '{node_id}' and confirmed retrying it is safe?",
            default=False,
        ):
            raise click.ClickException(f"Retry of step '{node_id}' was not approved.")
    from openjarvis.system.builder import SystemBuilder

    system = SystemBuilder().workflow(True).build()
    try:
        if orchestration_run:
            from openjarvis.orchestration.coordinator import (
                OrchestrationCoordinator,
            )

            result = OrchestrationCoordinator(
                engine=system.engine,
                model=system.model,
                engine_key=system.engine_key,
                bus=system.bus,
                tools=system.tools,
                capability_policy=system.capability_policy,
                rate_limiter=getattr(system, "rate_limiter", None),
                state_store=store,
            ).resume(
                run_id,
                retry_steps=retry_steps,
                approval_reason="operator confirmed step outcome review",
            )
        else:
            engine = system.workflow_engine
            if engine is None:
                raise click.ClickException("Workflow engine is unavailable.")
            result = engine.resume(
                run_id,
                graph,
                system,
                retry_steps=set(retry_steps),
                approval_reason="operator confirmed step outcome review",
            )
    except click.ClickException:
        raise
    except Exception as exc:
        raise click.ClickException(f"Workflow resume blocked or failed: {exc}") from exc
    finally:
        system.close()
    console = Console(stderr=True, markup=False)
    if orchestration_run:
        all_completed = bool(result.steps) and all(
            outcome.ok and not outcome.blocked for outcome in result.steps
        )
        console.print(
            f"Orchestration {run_id}: "
            f"{'completed' if all_completed else 'incomplete'}"
        )
        for outcome in result.steps:
            index = getattr(getattr(outcome, "step", None), "index", "?")
            if outcome.blocked:
                state = f"blocked: {outcome.error or 'not attempted'}"
            elif outcome.ok:
                state = "succeeded"
            else:
                state = (
                    f"incomplete: "
                    f"{outcome.error or outcome.tool_error or 'did not succeed'}"
                )
            console.print(f"  step-{index}: {state}")
        return
    console.print(
        f"Workflow {graph.name}: {'completed' if result.success else 'incomplete'}"
    )
    for step in result.steps:
        state = (
            "cancelled"
            if getattr(step, "cancelled", False)
            else ("succeeded" if step.success else "incomplete")
        )
        console.print(f"  {step.node_id}: {state}")


__all__ = ["workflow"]
