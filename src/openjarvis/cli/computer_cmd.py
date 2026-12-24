"""``jarvis computer`` -- computer intelligence inspection and explicit runs.

Mission 9.4 user-facing surface plus the production entry point for bounded
computer tasks.  Mission 15 ("Project Sight") extends this additively:

* ``status``    -- desktop/browser configuration, backend availability,
                   confirmation policy, tool capabilities and task states.
* ``task``      -- render a real ``ComputerTaskResult.to_dict()`` lifecycle
                   payload (all nine states, steps, receipts, UNKNOWN reasons).
* ``receipts``  -- render recent operation receipts from ``history.db`` using
                   the existing read-only access path.
* ``observe``   -- fresh structured observation (observed vs inferred).
* ``windows``   -- fresh visible-window inventory.
* ``inspect``   -- inspect one window by title/app/window id.
* ``plan``      -- build and persist a deterministic/structured Mission 15 plan.
* ``approve``   -- explicitly approve (or ``--reject``) one stored plan.
* ``run``       -- existing Mission 9 goal runner, or Mission 15 plan runner
                   when given a stored plan id / ``--plan-id`` / ``--plan-file``.
                   No auto-approve flag exists; approval is always separate.
* ``history``   -- list Mission 15 plans and receipts (read-only).
* ``receipt``   -- show one Mission 15 receipt by id/run/plan id (read-only).
* ``cancel``    -- request cancellation of a stored plan.

Inspection commands are read-only and presentation only.  ``run`` and the
plan/approval commands are the only paths that write Mission 15 state (under
``<OPENJARVIS_HOME>/computer``).  Desktop access remains deny-by-default via
``[tools.desktop].enabled``; no confirmation is ever bypassed.
"""

from __future__ import annotations

import json as json_mod
from pathlib import Path
from typing import Any

import click

from openjarvis.core.config import load_config
from openjarvis.core.paths import get_config_dir
from openjarvis.observability.computer_experience import (
    collect_computer_status,
    format_computer_status,
    format_receipt_listing,
    format_task_summary,
    read_recent_receipts,
    summarize_task,
)


def _emit_json(payload: Any) -> None:
    click.echo(json_mod.dumps(payload, indent=2, ensure_ascii=False, default=str))


def _readonly_config():
    """Load configuration without creating the home directory; clear cache after."""
    config = load_config(create_dir=False)
    cache_clear = getattr(load_config, "cache_clear", None)
    if callable(cache_clear):
        cache_clear()
    return config


def _mission15_engine(config: Any = None, *, with_context: bool = True):
    from openjarvis.computer.engine import ComputerEngine

    context_engine = None
    if with_context and config is not None:
        try:
            from openjarvis.context import ContextEngine

            context_engine = ContextEngine.from_config(config=config)
        except Exception:  # noqa: BLE001 - context evidence is advisory
            context_engine = None
    return ComputerEngine(config=config, context=context_engine)


def _close_engine_error(exc: BaseException) -> click.ClickException:
    return click.ClickException(f"{type(exc).__name__}: {exc}")


def _print_plan(plan: Any) -> None:
    from openjarvis.computer.store import format_plan

    click.echo(format_plan(plan))


def _print_receipt(receipt: Any) -> None:
    from openjarvis.computer.store import format_receipt

    click.echo(format_receipt(receipt))


def _format_observation(payload: dict[str, Any]) -> str:
    observed = (
        payload.get("observed") if isinstance(payload.get("observed"), dict) else {}
    )
    windows = observed.get("windows") or []
    lines = [
        f"Observed {len(windows)} window(s) "
        f"(sha256={str(payload.get('observation_sha256') or '')[:12]}, "
        f"duration={payload.get('duration_ms')}ms, "
        f"simulated={bool(payload.get('simulated'))})"
    ]
    for window in windows:
        marker = " [foreground]" if window.get("foreground") else ""
        lines.append(
            f"  [{window.get('window_id')}] {window.get('title') or '(untitled)'} "
            f"\u2014 {window.get('app') or 'unknown app'}{marker} "
            f"({len(window.get('elements') or [])} elements)"
        )
    focused = observed.get("focused")
    if isinstance(focused, dict):
        lines.append(
            f"Focused: {focused.get('role') or 'Element'} "
            f"{focused.get('name') or '(unnamed)'}"
        )
    else:
        lines.append("Focused: none observed")
    ocr = observed.get("ocr") if isinstance(observed.get("ocr"), dict) else {}
    lines.append(
        f"OCR: available={bool(ocr.get('available'))} "
        f"lines={len(ocr.get('lines') or [])}"
        + (f" reason={ocr.get('reason')}" if ocr.get("reason") else "")
    )
    if ocr.get("available"):
        for line in (ocr.get("lines") or [])[:20]:
            lines.append(f"  OCR: {line.get('text')}")
    inferred = (
        payload.get("inferred") if isinstance(payload.get("inferred"), dict) else {}
    )
    classification = inferred.get("application_classification")
    if isinstance(classification, dict):
        lines.append(
            f"Inferred application category: {classification.get('category')} "
            f"(confidence={classification.get('confidence')}; uncertain="
            f"{classification.get('uncertain')})"
        )
    dialogs = inferred.get("dialogs") or []
    if dialogs:
        lines.append(f"Inferred possible dialogs: {len(dialogs)}")
    error_lines = inferred.get("error_lines") or []
    if error_lines:
        lines.append(f"Inferred possible error lines: {len(error_lines)}")
    return "\n".join(lines)


def _format_inspect(payload: dict[str, Any]) -> str:
    observed = (
        payload.get("observed") if isinstance(payload.get("observed"), dict) else {}
    )
    window = observed.get("window") if isinstance(observed.get("window"), dict) else {}
    controls = observed.get("controls") or []
    fields = observed.get("fields") or []
    lines = [
        f"Window [{window.get('window_id')}] {window.get('title') or '(untitled)'} "
        f"\u2014 {window.get('app') or 'unknown app'} "
        f"(foreground={bool(window.get('foreground'))}, "
        f"minimized={bool(window.get('minimized'))})",
        f"  controls={len(controls)} fields={len(fields)} "
        f"sha256={str(payload.get('observation_sha256') or '')[:12]}",
    ]
    for item in controls[:40]:
        lines.append(
            f"  control [{item.get('element_id')}] {item.get('role')} "
            f"{item.get('name') or '(unnamed)'}"
        )
    for item in fields[:40]:
        lines.append(
            f"  field   [{item.get('element_id')}] {item.get('role')} "
            f"{item.get('name') or '(unnamed)'}"
            + (" [typeable]" if item.get("typeable") else "")
        )
    inferred = (
        payload.get("inferred") if isinstance(payload.get("inferred"), dict) else {}
    )
    dialogs = inferred.get("dialogs") or []
    if dialogs:
        lines.append(f"Inferred possible dialogs: {len(dialogs)}")
    return "\n".join(lines)


def _format_windows(payload: dict[str, Any]) -> str:
    observed = (
        payload.get("observed") if isinstance(payload.get("observed"), dict) else {}
    )
    windows = observed.get("windows") or []
    lines = [
        f"Windows ({observed.get('count', len(windows))}) "
        f"sha256={str(payload.get('observation_sha256') or '')[:12]}"
    ]
    for window in windows:
        marker = " [foreground]" if window.get("foreground") else ""
        lines.append(
            f"  [{window.get('window_id')}] {window.get('title') or '(untitled)'} "
            f"\u2014 {window.get('app') or 'unknown app'} "
            f"({window.get('element_count')} elements){marker}"
        )
    return "\n".join(lines)


def _load_plan_payload(value: str) -> Any:
    text = str(value or "").strip()
    if not text:
        raise click.ClickException("--plan-file requires a path or inline JSON.")
    candidate = Path(text)
    try:
        if candidate.exists() and candidate.is_file():
            text = candidate.read_text(encoding="utf-8-sig")
    except OSError:
        pass
    try:
        return json_mod.loads(text)
    except ValueError as exc:
        raise click.ClickException(
            f"Could not parse plan file/JSON: {type(exc).__name__}: {exc}"
        ) from exc


@click.group()
def computer() -> None:
    """Inspect computer intelligence capabilities, tasks and receipts (read-only)."""


@computer.command("status")
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def status_cmd(json_output: bool) -> None:
    """Show desktop/browser configuration, availability, capabilities and permissions."""
    try:
        # Read-only: do not create the home directory when it is missing.
        # ``load_config`` is cached; clearing below keeps this read-only call
        # from suppressing the directory setup normal callers rely on.
        config = load_config(create_dir=False)
        payload = collect_computer_status(config)
    except Exception as exc:  # noqa: BLE001 - report clearly, never guess a status
        raise click.ClickException(
            f"Could not load configuration: {type(exc).__name__}: {exc}"
        ) from exc
    finally:
        cache_clear = getattr(load_config, "cache_clear", None)
        if callable(cache_clear):
            cache_clear()
    if json_output:
        click.echo(json_mod.dumps(payload, indent=2, ensure_ascii=False))
    else:
        click.echo(format_computer_status(payload))


@computer.command("task")
@click.argument(
    "result_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def task_cmd(result_file: Path, json_output: bool) -> None:
    """Render a computer-task result JSON payload (from ComputerTaskResult.to_dict())."""
    try:
        raw = json_mod.loads(result_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise click.ClickException(
            f"Could not read task result JSON: {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise click.ClickException("Task result JSON must be an object.")
    summary = summarize_task(raw)
    if json_output:
        click.echo(json_mod.dumps(summary, indent=2, ensure_ascii=False))
    else:
        click.echo(format_task_summary(summary))


@computer.command("receipts")
@click.option(
    "--limit",
    type=int,
    default=20,
    show_default=True,
    help="Maximum number of recent receipts to show.",
)
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def receipts_cmd(limit: int, json_output: bool) -> None:
    """Show recent operation receipts (read-only, redacted)."""
    history_db = get_config_dir() / "history.db"
    payload = read_recent_receipts(history_db, limit=limit)
    if json_output:
        click.echo(json_mod.dumps(payload, indent=2, ensure_ascii=False))
    else:
        click.echo(format_receipt_listing(payload))


# ---------------------------------------------------------------------------
# Mission 15 Project Sight commands
# ---------------------------------------------------------------------------


@computer.command("observe")
@click.option(
    "--ocr", is_flag=True, help="Include local OCR lines in this observation."
)
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def observe_cmd(ocr: bool, json_output: bool) -> None:
    """Observe the desktop once; separate directly observed facts from inferences."""
    try:
        engine = _mission15_engine(_readonly_config(), with_context=False)
        payload = engine.observe(include_ocr=bool(ocr))
    except Exception as exc:  # noqa: BLE001 - CLI reports clearly
        raise _close_engine_error(exc) from exc
    if json_output:
        _emit_json(payload)
    else:
        click.echo(_format_observation(payload))


@computer.command("windows")
@click.option("--ocr", is_flag=True, help="Also run local OCR during this observation.")
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def windows_cmd(ocr: bool, json_output: bool) -> None:
    """List visible desktop windows from a fresh observation (read-only)."""
    try:
        engine = _mission15_engine(_readonly_config(), with_context=False)
        payload = engine.windows(include_ocr=bool(ocr))
    except Exception as exc:  # noqa: BLE001
        raise _close_engine_error(exc) from exc
    if json_output:
        _emit_json(payload)
    else:
        click.echo(_format_windows(payload))


@computer.command("inspect")
@click.argument("target", required=False, default="")
@click.option(
    "--window-id", default="", help="Exact window id from a fresh observation."
)
@click.option("--ocr", is_flag=True, help="Include local OCR during inspection.")
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def inspect_cmd(target: str, window_id: str, ocr: bool, json_output: bool) -> None:
    """Inspect one window's controls, fields and inferred classification."""
    if not target and not window_id:
        raise click.ClickException("Provide a window TARGET or --window-id.")
    try:
        engine = _mission15_engine(_readonly_config(), with_context=False)
        payload = engine.inspect(
            target=target, window_id=window_id, include_ocr=bool(ocr)
        )
    except Exception as exc:  # noqa: BLE001
        raise _close_engine_error(exc) from exc
    if json_output:
        _emit_json(payload)
    else:
        click.echo(_format_inspect(payload))


@computer.command("plan")
@click.argument("goal", required=False, default="")
@click.option(
    "--plan-file",
    default="",
    help="Path to a structured plan JSON file, or inline JSON.",
)
@click.option(
    "--project", default="", help="Optional project scope for context evidence."
)
@click.option("--plan-id", default="", help="Optional explicit plan id.")
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def plan_cmd(
    goal: str,
    plan_file: str,
    project: str,
    plan_id: str,
    json_output: bool,
) -> None:
    """Build and persist one deterministic/structured computer plan (never executes)."""
    plan_data = _load_plan_payload(plan_file) if plan_file else None
    goal_text = str(goal or "").strip()
    if not goal_text and not isinstance(plan_data, dict):
        raise click.ClickException("A goal or a structured --plan-file is required.")
    try:
        config = load_config()
        engine = _mission15_engine(config, with_context=True)
        plan = engine.plan(
            goal_text,
            plan_data=plan_data,
            project=project,
            plan_id=plan_id or None,
        )
    except Exception as exc:  # noqa: BLE001
        raise _close_engine_error(exc) from exc
    if json_output:
        _emit_json(plan.to_dict())
    else:
        _print_plan(plan)


@computer.command("approve")
@click.argument("plan_id")
@click.option("--reject", is_flag=True, help="Reject the plan instead of approving it.")
@click.option("--reason", default="", help="Approval or rejection reason.")
@click.option(
    "--approver", default="local_user", show_default=True, help="Approver label."
)
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def approve_cmd(
    plan_id: str,
    reject: bool,
    reason: str,
    approver: str,
    json_output: bool,
) -> None:
    """Explicitly approve or reject one stored Mission 15 plan."""
    try:
        config = load_config()
        engine = _mission15_engine(config, with_context=False)
        if reject:
            plan = engine.reject(plan_id, approver=approver, reason=reason)
        else:
            plan = engine.approve(plan_id, approver=approver, reason=reason)
    except Exception as exc:  # noqa: BLE001
        raise _close_engine_error(exc) from exc
    if json_output:
        _emit_json(plan.to_dict())
    else:
        _print_plan(plan)


@computer.command("cancel")
@click.argument("plan_id")
@click.option("--reason", default="Cancelled by user", show_default=True)
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def cancel_cmd(plan_id: str, reason: str, json_output: bool) -> None:
    """Request cancellation of a stored plan before or during execution."""
    try:
        config = load_config()
        engine = _mission15_engine(config, with_context=False)
        plan = engine.cancel(plan_id, reason=reason)
    except Exception as exc:  # noqa: BLE001
        raise _close_engine_error(exc) from exc
    if json_output:
        _emit_json(plan.to_dict())
    else:
        _print_plan(plan)


@computer.command("history")
@click.option(
    "--limit", type=int, default=20, show_default=True, help="Maximum rows to show."
)
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def history_cmd(limit: int, json_output: bool) -> None:
    """List stored Mission 15 plans and receipts (read-only)."""
    from openjarvis.computer.store import ComputerStore

    store = ComputerStore()
    payload = {
        "plans": store.list_plans(limit=limit),
        "receipts": store.list_receipts(limit=limit),
    }
    if json_output:
        _emit_json(payload)
        return
    click.echo(f"Plans ({len(payload['plans'])}):")
    for plan in payload["plans"]:
        click.echo(
            f"  {plan.get('plan_id')} [{plan.get('status')}] "
            f"steps={plan.get('step_count')} level={plan.get('max_safety_level')} "
            f"approval={plan.get('requires_approval')} \u2014 {plan.get('goal')}"
        )
    click.echo(f"Receipts ({len(payload['receipts'])}):")
    for receipt in payload["receipts"]:
        click.echo(
            f"  {receipt.get('receipt_id')} [{receipt.get('status')}] "
            f"plan={receipt.get('plan_id')} "
            f"verified={receipt.get('verified_actions')}/{receipt.get('action_count')} "
            f"\u2014 {receipt.get('goal')}"
        )


@computer.command("receipt")
@click.argument("reference", required=False, default="")
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def receipt_cmd(reference: str, json_output: bool) -> None:
    """Show one stored Mission 15 receipt by receipt/run/plan id (read-only)."""
    from openjarvis.computer.store import ComputerStore

    store = ComputerStore()
    receipt = store.find_receipt(reference) if reference else None
    if receipt is None and not reference:
        recent = store.list_receipts(limit=1)
        if recent:
            receipt = store.get_receipt(str(recent[0].get("receipt_id") or ""))
    if receipt is None:
        raise click.ClickException(
            f"No Mission 15 receipt found for {reference!r}."
            if reference
            else "No Mission 15 receipts have been recorded yet."
        )
    if json_output:
        _emit_json(receipt.to_dict())
    else:
        _print_receipt(receipt)


def _build_computer_tools(config) -> list:
    """Instantiate the routed computer tools enabled by the active config.

    Reuses ``cli.ask._build_tools`` so browser/desktop opt-in gates and the
    workspace ``allowed_dirs`` binding are identical to agent runs.  Disabled
    families are omitted from the toolkit, which makes the orchestrator's
    capability precheck block those routes instead of executing them.
    """
    import openjarvis.tools  # noqa: F401 - trigger tool registration
    from openjarvis.agents.tool_resolver import ensure_registries_populated
    from openjarvis.cli.ask import _build_tools
    from openjarvis.orchestration.computer_routing import CAPABILITY_ROUTES

    ensure_registries_populated()
    names: list[str] = []
    for route in CAPABILITY_ROUTES:
        if route.tool not in names:
            names.append(route.tool)
    return _build_tools(names, config, None, "")


def _confirm_step(prompt: str) -> bool:
    """Require an explicit affirmative answer; EOF/abort deny.

    The prompt is written to stderr so ``--json`` leaves stdout parseable.
    """
    try:
        return click.confirm(prompt, default=False, err=True)
    except (click.Abort, EOFError, OSError):
        return False


def _resolve_mission15_plan_id(goal: str) -> str:
    """Return a stored Mission 15 plan id when the positional argument is one."""
    text = str(goal or "").strip()
    if not text or any(ch.isspace() for ch in text):
        return ""
    try:
        from openjarvis.computer.store import ComputerStore

        return text if ComputerStore().get_plan(text) is not None else ""
    except Exception:  # noqa: BLE001 - a goal is not a plan id
        return ""


def _run_mission15_plan_path(
    *,
    goal: str,
    plan_id: str,
    plan_file: str,
    project: str,
    plan_only: bool,
    json_output: bool,
) -> None:
    """Run the Mission 15 plan surface without touching Mission 9 behavior."""
    from openjarvis.computer.integrations import record_verified_completion

    try:
        config = load_config()
        engine = _mission15_engine(config, with_context=True)
        if plan_file:
            plan_data = _load_plan_payload(plan_file)
            plan = engine.plan(
                goal,
                plan_data=plan_data,
                project=project,
                plan_id=plan_id or None,
            )
        elif plan_id:
            plan = engine.get_plan(plan_id)
            if plan is None:
                raise click.ClickException(f"plan not found: {plan_id}")
        else:
            plan = engine.get_plan(goal)
            if plan is None:
                raise click.ClickException(f"plan not found: {goal}")

        if plan_only:
            if json_output:
                _emit_json(plan.to_dict())
            else:
                _print_plan(plan)
            return

        from openjarvis.tools.browser import browser_session_scope

        with browser_session_scope():
            receipt = engine.run(plan.plan_id)
        final_plan = engine.get_plan(plan.plan_id) or plan
        record_verified_completion(final_plan, receipt, engine.context)
    except click.ClickException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _close_engine_error(exc) from exc

    if json_output:
        _emit_json(receipt.to_dict())
    else:
        _print_receipt(receipt)
    if receipt.status != "VERIFIED":
        raise click.exceptions.Exit(1)


@computer.command("run")
@click.argument("goal", required=False, default="")
@click.option(
    "--max-steps",
    type=click.IntRange(1, 32),
    default=8,
    show_default=True,
    help="Upper bound on executed steps (Mission 9 goal runs).",
)
@click.option(
    "--plan-only",
    is_flag=True,
    help="Show the planned steps and available capabilities without running.",
)
@click.option(
    "--non-interactive",
    is_flag=True,
    help="Deny every confirmation-gated step (never auto-approves).",
)
@click.option(
    "--plan-id",
    default="",
    help="Run (or show) one stored Mission 15 plan by id.",
)
@click.option(
    "--plan-file",
    default="",
    help="Build a Mission 15 plan from a JSON file/inline JSON (still requires approval when needed).",
)
@click.option(
    "--project", default="", help="Optional project scope for plan context evidence."
)
@click.option("--json", "json_output", is_flag=True, help="Output JSON.")
def run_cmd(
    goal: str,
    max_steps: int,
    plan_only: bool,
    non_interactive: bool,
    plan_id: str,
    plan_file: str,
    project: str,
    json_output: bool,
) -> None:
    """Plan and run one bounded computer task, or one Mission 15 plan."""
    goal = str(goal or "").strip()
    plan_id = str(plan_id or "").strip()

    # Mission 15 plan path: explicit --plan-id/--plan-file, or a positional
    # argument that resolves to a stored Mission 15 plan id.  Existing Mission 9
    # goal runs (including --plan-only/--non-interactive/--json) are untouched.
    resolved_plan_id = plan_id or _resolve_mission15_plan_id(goal)
    if plan_file or resolved_plan_id:
        _run_mission15_plan_path(
            goal=goal,
            plan_id=resolved_plan_id,
            plan_file=plan_file,
            project=project,
            plan_only=plan_only,
            json_output=json_output,
        )
        return

    if not goal:
        raise click.ClickException(
            "A non-empty goal or --plan-id/--plan-file is required."
        )

    from openjarvis.core.events import EventBus
    from openjarvis.core.history import (
        attach_history_store,
        detach_history_store,
        history_store_from_config,
    )
    from openjarvis.orchestration.computer_tasks import (
        ComputerTaskOrchestrator,
        ComputerTaskState,
    )
    from openjarvis.security import setup_security
    from openjarvis.tools.browser import browser_session_scope

    try:
        config = load_config()
    except Exception as exc:  # noqa: BLE001 - report clearly, never guess
        raise click.ClickException(
            f"Could not load configuration: {type(exc).__name__}: {exc}"
        ) from exc

    bus = EventBus()
    try:
        security_context = setup_security(config, None, bus)
        tools = _build_computer_tools(config)
    except Exception as exc:  # noqa: BLE001 - fail closed with a clear error
        raise click.ClickException(
            f"Could not initialize computer task runtime: {type(exc).__name__}: {exc}"
        ) from exc

    enforce_confirmation = bool(
        getattr(getattr(config, "security", None), "enforce_tool_confirmation", True)
    )
    orchestrator = ComputerTaskOrchestrator(
        tools,
        app_config=config,
        capability_policy=security_context.capability_policy,
        agent_id="jarvis",
        interactive=not non_interactive,
        confirm_callback=None if non_interactive else _confirm_step,
        enforce_confirmation=enforce_confirmation,
        bus=bus,
        max_steps=max_steps,
    )

    if plan_only:
        plan = orchestrator.plan(goal)
        payload = {
            "goal": plan.goal,
            "source": plan.source,
            "notes": plan.notes,
            "steps": [step.to_dict() for step in plan.steps],
            "available_capabilities": list(orchestrator.available_capabilities()),
        }
        if json_output:
            click.echo(json_mod.dumps(payload, indent=2, ensure_ascii=False))
        else:
            click.echo(f"Plan ({plan.source}): {plan.goal}")
            if not plan.steps:
                click.echo(f"No steps: {plan.notes or 'no capability route matched'}")
            for step in plan.steps:
                gate = (
                    "requires confirmation"
                    if step.requires_confirmation
                    else "no confirmation"
                )
                click.echo(
                    f"  {step.index}. {step.capability} -> {step.tool}"
                    f" ({gate}; read_only={step.read_only})"
                )
            available = orchestrator.available_capabilities()
            click.echo(
                "Available capabilities: "
                + (", ".join(available) if available else "(none)")
            )
        return

    history_store = None
    exit_code = 0
    try:
        history_store = history_store_from_config(config)
        if history_store is not None:
            attach_history_store(history_store)
        with browser_session_scope():
            result = orchestrator.run(goal)
        payload = summarize_task(result.to_dict())
        if json_output:
            click.echo(json_mod.dumps(payload, indent=2, ensure_ascii=False))
        else:
            click.echo(format_task_summary(payload))
        if result.state != ComputerTaskState.VERIFIED:
            exit_code = 1
    finally:
        if history_store is not None:
            detach_history_store()
            try:
                history_store.close()
            except Exception:  # noqa: BLE001 - closing must not mask result
                pass
    if exit_code:
        raise click.exceptions.Exit(exit_code)


__all__ = ["computer"]
