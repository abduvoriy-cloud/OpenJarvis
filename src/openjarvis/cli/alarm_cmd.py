"""``jarvis alarm`` — deterministic alarm commands.

Alarms are stored in the scheduler database through the same ``alarm_*`` tools
the agent uses, so the CLI works without a language model and the scheduler
daemon (``jarvis scheduler start``) speaks them aloud when they are due.
"""

from __future__ import annotations

import click
from rich.console import Console


@click.group()
def alarm() -> None:
    """Set and inspect local alarms."""


@alarm.command("set")
@click.argument("time")
@click.option("--label", "-l", default="Alarm", help="What the alarm is for.")
@click.option("--daily", is_flag=True, help="Repeat every day at this time.")
@click.option(
    "--repeat",
    default=2,
    show_default=True,
    type=int,
    help="How many times to speak the alarm (1-10).",
)
def alarm_set(time: str, label: str, daily: bool, repeat: int) -> None:
    """Set an alarm for TIME (e.g. 07:30, '7:30 am', 'in 10 minutes')."""
    from openjarvis.tools.alarm_tools import AlarmCreateTool

    result = AlarmCreateTool().execute(
        time=time, label=label, daily=daily, repeat=repeat
    )
    console = Console()
    if result.success:
        console.print(result.content, style="green", markup=False)
    else:
        console.print(result.content, style="red", markup=False)
        raise SystemExit(1)


@alarm.command("list")
@click.option("--all", "include_completed", is_flag=True, help="Include fired ones.")
def alarm_list(include_completed: bool) -> None:
    """List pending alarms."""
    from openjarvis.tools.alarm_tools import AlarmListTool

    console = Console()
    result = AlarmListTool().execute(include_completed=include_completed)
    console.print(result.content, markup=False)


@alarm.command("cancel")
@click.argument("alarm_id")
def alarm_cancel(alarm_id: str) -> None:
    """Cancel a pending alarm."""
    from openjarvis.tools.alarm_tools import AlarmCancelTool

    console = Console()
    result = AlarmCancelTool().execute(alarm_id=alarm_id)
    if result.success:
        console.print(result.content, style="green", markup=False)
    else:
        console.print(result.content, style="red", markup=False)
        raise SystemExit(1)


@alarm.command("test")
@click.option(
    "--text",
    default="Alarm! Wake up.",
    show_default=True,
    help="Message to speak through the configured TTS backend.",
)
@click.option(
    "--repeat",
    default=1,
    show_default=True,
    type=int,
    help="How many times to speak it (1-10).",
)
def alarm_test(text: str, repeat: int) -> None:
    """Speak a test alarm through the configured TTS backend."""
    from openjarvis.speech.announce import announce

    console = Console()
    repeat = max(1, min(int(repeat or 1), 10))
    ok = announce(text, repeat=repeat)
    if ok:
        console.print(f"Spoke test alarm {repeat} time(s).", style="green", markup=False)
    else:
        console.print(
            "Could not speak the alarm. Check that a TTS backend and an output "
            "device are available (see `jarvis doctor`).",
            style="red",
            markup=False,
        )
        raise SystemExit(1)


__all__ = ["alarm"]
