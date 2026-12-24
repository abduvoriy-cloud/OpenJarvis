"""What a model writes when it means "no tool".

Measured live on ``qwen3.5:9b``: asked a question that genuinely needs no tool,
the ReAct loop still emits the protocol skeleton and fills the action slot with
a word instead of a name::

    Thought: This is an explanation task, so no tool is needed.
    Action: None
    Action Input: {}

Read literally, ``None`` is a tool name, so the executor answered

    Unknown tool: None. Available tools: ...

That record is a tool failure the model never attempted. It burns a turn, it
fails the step, and the coordinator then retries work that had not gone wrong -
while the answer that finally ships is graded on evidence from a call that never
existed. The bug is not that the call failed; it is that the call was made at
all.

This module is the single place that decides a written action means "nothing",
so every text-protocol agent (ReAct, structured orchestrator, operative) agrees
on the answer instead of each growing its own special case.
"""

from __future__ import annotations

from typing import Any, Container

#: Words a model uses to fill an action slot it is not using. Deliberately a
#: closed list. Recognising arbitrary prose as "no tool" would silently discard
#: a call the model meant, which is a worse failure than the one this fixes: an
#: intended call that reaches the executor at least produces an honest error and
#: a chance to correct it.
_ABSENT_WORDS = frozenset(
    {
        "none",
        "null",
        "nil",
        "n/a",
        "na",
        "nan",
        "-",
        "--",
        "no_tool",
        "notool",
        "no tool",
        "no tools",
        "no tool needed",
        "no tools needed",
        "no tool required",
        "no action",
        "none needed",
    }
)


def _known_names(known: Container[str] | Any) -> dict[str, str]:
    """Lowercased registered names, tolerating a mapping or a sequence."""
    try:
        items = known.keys() if hasattr(known, "keys") else known
    except Exception:  # pragma: no cover - exotic containers
        return {}
    return {
        name.lower(): name
        for name in items
        if isinstance(name, str) and name
    }


def is_absent_tool_name(action: Any, known: Container[str] | Any = ()) -> bool:
    """True when *action* means "no tool" rather than naming a missing one.

    A registered name always wins, so a tool literally called ``none`` stays
    callable. A non-string is treated as absent: a JSON ``null`` in an action
    slot is the same statement as the word, and neither can be a tool name.
    """
    if not isinstance(action, str):
        return True
    text = action.strip().strip("`'\"*.:;,").strip()
    if not text:
        return True
    if text.lower() in _known_names(known):
        return False
    return text.lower() in _ABSENT_WORDS


def absent_action_observation(model_phrase: str = "") -> str:
    """The one corrective turn an agent owes a model that named no tool.

    Stated as an observation, not as a tool result, so no receipt, verification
    status or failure category is ever minted for a call that did not happen.
    """
    phrase = model_phrase.strip() if isinstance(model_phrase, str) else ""
    named = f" {phrase!r}" if phrase else " that"
    return (
        f"Observation: you wrote Action:{named}, which names no tool. "
        "No tool was called and nothing was executed. If the task needs no "
        "tool, reply with `Final Answer: <your answer>`. Otherwise name exactly "
        "one of the available tools."
    )


__all__ = ["absent_action_observation", "is_absent_tool_name"]
