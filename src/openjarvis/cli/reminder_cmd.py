"""``jarvis reminder`` — deterministic reminder commands.

Voice and chat reach reminders through the ``reminder_*`` tools, but a user
should not need a working language model to see or cancel one. These commands
call the same tool classes, so there is exactly one implementation and one
database.
"""

from __future__ import annotations

import click
from rich.console import Console


@click.group()
def reminder() -> None:
    """Create and inspect local reminders."""


@reminder.command("create")
@click.argument("text")
@click.option(
    "--when",
    required=True,
    help="ISO 8601 time, 'in 15 minutes', or '18:00' / 'tomorrow 7:30 am'.",
)
def reminder_create(text: str, when: str) -> None:
    """Create a reminder that survives restarts."""
    from openjarvis.tools.reminder_tools import ReminderCreateTool

    result = ReminderCreateTool().execute(text=text, when=when)
    console = Console()
    if result.success:
        # `markup=False`: the reminder text is user data. With markup on, Rich
        # deletes anything in square brackets ("check [urgent] inbox" printed
        # as "check  inbox"), and `style=` does not turn markup off.
        console.print(result.content, style="green", markup=False)
    else:
        console.print(result.content, style="red", markup=False)
        raise SystemExit(1)


@reminder.command("list")
@click.option("--all", "include_completed", is_flag=True, help="Include fired ones.")
def reminder_list(include_completed: bool) -> None:
    """List pending reminders."""
    from openjarvis.tools.reminder_tools import ReminderListTool

    console = Console()
    result = ReminderListTool().execute(include_completed=include_completed)
    # `markup=False`: the tool prints `id [completed] when — text`, and Rich
    # would silently swallow `[completed]` as an unknown style tag, hiding
    # exactly the column that says whether a reminder fired.
    console.print(result.content, markup=False)


@reminder.command("due")
def reminder_due() -> None:
    """Show reminders that are due now, including ones missed while closed."""
    from openjarvis.tools.reminder_tools import ReminderDueTool

    console = Console()
    console.print(ReminderDueTool().execute().content, markup=False)


@reminder.command("cancel")
@click.argument("reminder_id")
def reminder_cancel(reminder_id: str) -> None:
    """Cancel a pending reminder."""
    from openjarvis.tools.reminder_tools import ReminderCancelTool

    console = Console()
    result = ReminderCancelTool().execute(reminder_id=reminder_id)
    if result.success:
        console.print(result.content, style="green", markup=False)
    else:
        console.print(result.content, style="red", markup=False)
        raise SystemExit(1)


__all__ = ["reminder"]
