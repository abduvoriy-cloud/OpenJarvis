"""NativeReActAgent -- Thought-Action-Observation loop agent.

Renamed from ``ReActAgent`` to clarify this is OpenJarvis's native
implementation, not an integration with an external project.
"""

from __future__ import annotations

import ast
import json
import logging
import re
from typing import Any, List, Mapping, Optional

from openjarvis.agents._stubs import AgentContext, AgentResult, ToolUsingAgent
from openjarvis.agents.prompt_loader import (
    load_few_shot_exemplars,
    load_system_prompt_override,
)
from openjarvis.agents.tool_actions import (
    absent_action_observation,
    is_absent_tool_name,
)
from openjarvis.core.events import EventBus
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import Message, Role, ToolCall, ToolResult, _message_to_dict
from openjarvis.engine._stubs import InferenceEngine
from openjarvis.tools._stubs import BaseTool, build_tool_descriptions

logger = logging.getLogger(__name__)

REACT_SYSTEM_PROMPT = """\
You are a ReAct agent. For each step, respond with exactly one of:

1. To think and act:
Thought: <your reasoning>
Action: <tool_name>
Action Input: <json arguments>

2. To give a final answer:
Thought: <your reasoning>
Final Answer: <your answer>

# Using Skills

Tools whose names begin with `skill_` are SKILLS. When you call a skill tool,
the response can take one of two forms:

- **Computed result**: The skill ran a deterministic pipeline and returned a
  value (number, string, JSON, etc.). Use the value directly in your answer.

- **Procedural instructions**: The skill returned markdown text describing
  HOW to accomplish a task. Recognize this when the response starts with
  `#` headings, contains bullet lists, or uses phrases like "When asked
  to...", "First...", "Steps:". When you receive instructions:
  1. READ the instructions carefully — they are your playbook
  2. FOLLOW the steps using your OTHER tools (e.g. calculator, web_search,
     shell_exec, file_read) — not the same skill
  3. DO NOT call the same skill again — you already have its instructions
  4. Synthesize a Final Answer from what you learned

{skill_examples}{tool_descriptions}

Personal-data rule: when the user asks about their own email, inbox, calendar, files or notifications (e.g. 'check my emails'), you MUST call digest_collect with sources=["gmail"] (or "gcalendar" for calendar) and summarize the returned records. NEVER use a browser or web_search for personal email, and never say you cannot access email without first calling digest_collect."""


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> Any:
    raise ValueError("Non-JSON numeric constant")


def _leading_json_object(raw: str) -> str | None:
    """Return the first complete JSON object when only trailing text follows.

    Local models often append prose after the arguments object (``{...} and
    then report``), which strict ``json.loads`` rejects as "Extra data". Only a
    sole leading object with no further JSON structure in the remainder is
    accepted; anything containing more braces is left untouched so the executor
    still reports the honest error instead of guessing.
    """
    text = (raw or "").lstrip()
    if not text.startswith("{"):
        return None
    try:
        value, end = json.JSONDecoder().raw_decode(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    rest = text[end:].strip()
    if not rest:
        return None
    if any(ch in rest for ch in "{}[]"):
        return None
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return None


def _canonicalize_action_input(raw: str) -> str:
    """Repair tool arguments that are a valid Python dict literal, not JSON.

    Local models frequently emit ``{'path': 'C:\\x'}`` (single quotes) for the
    ReAct ``Action Input`` field. ``ToolExecutor.execute`` parses that string
    with ``json.loads``, so the call fails with "Invalid arguments JSON" and
    the model retries the same broken text until the turn budget runs out.

    Valid JSON is returned byte-for-byte unchanged, so behaviour is identical
    whenever the model already emits correct JSON. Only a string that strict
    JSON rejects *and* that ``ast.literal_eval`` turns into a dict is
    re-serialized. A single leading JSON object followed by prose is repaired
    too, since that is the other common local-model failure. Anything else is
    passed through untouched so the executor still reports the original,
    honest error.
    """
    text = (raw or "").strip()
    if not text:
        return raw
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        pass
    else:
        return raw
    leading = _leading_json_object(text)
    if leading is not None:
        return leading
    try:
        literal = ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return raw
    if not isinstance(literal, dict):
        return raw
    try:
        return json.dumps(literal, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return raw


def _resolve_tool_name(action: str, known: dict[str, "Any"]) -> str:
    """Match the model's Action text to a registered tool name.

    A small local model sometimes writes a sentence where a tool name belongs
    ("To fulfill the request, I will construct ..."). Executing that produced
    ``Unknown tool: To fulfill the request, ...``, which burns a turn and records
    a tool failure the model never really attempted - and the run is then graded
    on that fabricated failure.

    An exact match wins. Otherwise a registered name is accepted **only when the
    text shows it is being used as a tool**, because a plain word is not enough:
    "I think I should compute this" contains the ``think`` tool's name as an
    ordinary verb, and calling it would be JARVIS inventing a call. Accepted
    forms are a quoted/backticked name, a name right after
    "use/using/call/calling/invoke/with/tool", or an identifier-shaped name
    (contains ``_`` or ``.``) that cannot be ordinary prose.

    Ambiguity is never resolved by guessing: two matching names, or a name with
    no tool marker, is returned unchanged so the executor still reports the
    honest ``Unknown tool`` error.

    A "no tool" word (``None``, ``null``, ``n/a``) returns ``""``: the model is
    declining to act, not naming a tool. Dispatching it produced ``Unknown tool:
    None`` - a failure the model never attempted (see ``tool_actions``).
    """
    text = (action or "").strip()
    if not text:
        return ""
    if is_absent_tool_name(text, known):
        return ""
    if text in known:
        return text
    flat = text.strip(" \t`'\"*.:;,")
    if flat in known:
        return flat
    lowered = {name.lower(): name for name in known}
    if flat.lower() in lowered:
        return lowered[flat.lower()]

    matches = {
        lowered[token]
        for token in re.findall(r"[A-Za-z0-9_.\-]+", text)
        if token.lower() in lowered
    }
    if len(matches) != 1:
        return text
    candidate = matches.pop()
    if "_" in candidate or "." in candidate:
        return candidate
    # The name may be wrapped in the quotes a sentence would use. Measured live:
    # ``Call `calculator` with the expression '48*37'`` is an unambiguous call,
    # but a strict "verb, space, name" pattern stopped at the backtick and the
    # call was discarded as an unknown tool. The quote is only tolerated *after*
    # a tool verb, so a bare quoted mention ("I won't use the word `think`")
    # still does not become a call.
    quote = r"[`'\"]?"
    reference = re.search(
        r"\b(?:use|using|uses|call|calling|invoke|invoking|with|tool)\s+"
        + quote
        + r"(?:the\s+)?"
        + quote
        + re.escape(candidate)
        + r"\b",
        text,
        re.IGNORECASE,
    )
    if reference:
        return candidate
    return text


def _is_numeric_output(value: Any) -> bool:
    """True when a tool output is a single number (``3552.0``)."""
    try:
        float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        return False
    return True


def _tool_name_from_call(text: str, known: Mapping[str, Any]) -> str:
    """Recover a registered tool name from a call-shaped action string.

    Measured live, ``qwen3.5:2b`` emitted
    ``tool_caller(skill="calculator", expression="37*48")`` where a tool name
    belongs. The executor rejected it as an unknown tool, the step retried, and
    the retry answered in prose - so a calculator that was named *and given the
    right expression* produced no result at all.

    Only a quoted, exactly-one registered name inside a call shape is accepted:
    ``skill="calculator"`` is unambiguous, whereas a bare word in prose is not.
    """
    if "(" not in text or "=" not in text:
        return ""
    lowered = {name.lower(): name for name in known}
    found = {
        lowered[token]
        for token in re.findall(r"[\"'`]([A-Za-z0-9_.\-]+)[\"'`]", text)
        if token.lower() in lowered
    }
    return found.pop() if len(found) == 1 else ""


def _arguments_from_call(text: str, spec: Any) -> str:
    """Extract the argument a single-parameter tool was given in the call text.

    ``tool_caller(skill="calculator", expression="37*48")`` carries the value
    under the tool's own parameter name. Recovering it is bounded exactly like
    :func:`_repair_action_input`: one declared parameter, one quoted value. Any
    other shape returns ``""`` so the executor reports the original error
    instead of running a guess.
    """
    parameters = getattr(spec, "parameters", None)
    if not isinstance(parameters, dict):
        return ""
    properties = parameters.get("properties")
    if not isinstance(properties, dict) or len(properties) != 1:
        return ""
    (param,) = properties.keys()
    match = re.search(
        rf"{re.escape(str(param))}\s*[=:]\s*[\"']([^\"']*)[\"']",
        text,
    )
    if not match:
        return ""
    try:
        return json.dumps({str(param): match.group(1)}, ensure_ascii=False)
    except (TypeError, ValueError):  # pragma: no cover - plain strings
        return ""


def _repair_action_input(raw: str, parameters: "Any") -> str:
    """Wrap a bare string argument for a tool that takes exactly one.

    ``Action Input: "Write the summary"`` is valid JSON - a string - so the
    executor rejects it with "expected a JSON object, got str". When the named
    tool's schema has exactly one required parameter (or exactly one parameter
    at all), the model's intent is unambiguous: that string is the argument.
    Every other shape is passed through untouched so the original, honest error
    still reaches the model.

    A *non*-JSON scalar is repaired too, but only for a single string parameter:
    measured live, the model wrote ``Action Input: 48*37`` for ``calculator``,
    whose only parameter is a string. ``48*37`` is not JSON at all, so it failed
    as "Invalid arguments JSON: Extra data" even after the tool name resolved.
    The bound is what keeps this honest - one candidate parameter, declared
    ``string``, one line, no JSON structure, bounded length. Anything wider
    stays untouched, because guessing an argument is worse than a clear error.
    """
    text = (raw or "").strip()
    if not text or not isinstance(parameters, dict):
        return raw
    properties = parameters.get("properties")
    if not isinstance(properties, dict) or not properties:
        return raw

    required = parameters.get("required")
    candidates = (
        [name for name in required if name in properties]
        if isinstance(required, list)
        else []
    )
    if not candidates and len(properties) == 1:
        candidates = list(properties)
    if len(candidates) != 1:
        return raw
    name = candidates[0]

    if _is_bare_string_for(text, properties.get(name)):
        return json.dumps({name: text}, ensure_ascii=False, allow_nan=False)

    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return raw
    if not isinstance(value, str):
        return raw
    return json.dumps({name: value}, ensure_ascii=False, allow_nan=False)


def _is_bare_string_for(text: str, schema: "Any") -> bool:
    """Is *text* an unquoted argument for a single string-typed parameter?

    Deliberately narrow. A newline, any JSON bracket, a length over 200, or a
    parameter that is not declared ``string`` all disqualify it, so an argument
    the model did not really give still surfaces as the executor's honest error.
    """
    if not isinstance(schema, dict):
        return False
    if schema.get("type") not in ("string", "str"):
        return False
    if "\n" in text or "\r" in text:
        return False
    if len(text) > 200:
        return False
    if any(ch in text for ch in '{}[]"'):
        return False
    if text.startswith(("-", "--", "#")) or text.endswith(":"):
        return False
    return True


def _parse_json_response(text: str) -> dict[str, str]:
    """Parse a complete JSON envelope without recovering partial tool calls."""
    result = {"thought": "", "action": "", "action_input": "", "final_answer": ""}
    try:
        payload = json.loads(
            text,
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
        if not isinstance(payload, dict):
            raise ValueError("Expected one JSON object")
        fields = {}
        for key, value in payload.items():
            name = key.strip().lower().replace(" ", "_")
            if name in result:
                if name in fields:
                    raise ValueError("Ambiguous ReAct JSON fields")
                fields[name] = value
        # Ordinary JSON answers without ReAct fields remain plain answers.
        if not fields:
            return result
        for name in ("thought", "action", "final_answer"):
            value = fields.get(name)
            if value is not None:
                if not isinstance(value, str):
                    raise ValueError(f"{name} must be a string")
                result[name] = value.strip()
        if result["action"] and result["final_answer"]:
            raise ValueError("Expected an action or a final answer, not both")
        if result["final_answer"]:
            return result
        if not result["action"]:
            raise ValueError("ReAct JSON needs an action or a final answer")
        arguments = fields.get("action_input", {})
        if isinstance(arguments, str):
            arguments = json.loads(
                arguments,
                object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
        if not isinstance(arguments, dict):
            raise ValueError("action_input must be a JSON object")
        result["action_input"] = json.dumps(
            arguments, ensure_ascii=False, allow_nan=False
        )
        return result
    except (ValueError, RecursionError):
        # Do not expose JSON decoder messages or salvage a partial action: the
        # response may contain tool arguments, secrets, or quoted action markers.
        return {
            "thought": "",
            "action": "",
            "action_input": "",
            "final_answer": "",
            "parse_error": (
                "Expected one JSON object with either a nonempty action and "
                "object action_input, or a nonempty final_answer."
            ),
        }


@AgentRegistry.register("native_react")
class NativeReActAgent(ToolUsingAgent):
    """ReAct agent: Thought -> Action -> Observation loop."""

    agent_id = "native_react"
    _default_temperature = 0.7
    _default_max_tokens = 1024
    _default_max_turns = 10

    def __init__(
        self,
        engine: InferenceEngine,
        model: str,
        *,
        tools: Optional[List[BaseTool]] = None,
        bus: Optional[EventBus] = None,
        max_turns: Optional[int] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        interactive: bool = False,
        confirm_callback=None,
        enforce_confirmation: Optional[bool] = None,
        skill_few_shot_examples: Optional[List[str]] = None,
        capability_policy: Optional[Any] = None,
        agent_id: Optional[str] = None,
        rate_limiter: Optional[Any] = None,
    ) -> None:
        super().__init__(
            engine,
            model,
            tools=tools,
            bus=bus,
            max_turns=max_turns,
            temperature=temperature,
            max_tokens=max_tokens,
            interactive=interactive,
            confirm_callback=confirm_callback,
            enforce_confirmation=enforce_confirmation,
            skill_few_shot_examples=skill_few_shot_examples,
            capability_policy=capability_policy,
            agent_id=agent_id,
            rate_limiter=rate_limiter,
        )

    def _parse_response(self, text: str) -> dict:
        """Parse ReAct structured output."""
        stripped = text.strip()
        fenced = re.fullmatch(
            r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```",
            stripped,
            re.DOTALL | re.IGNORECASE,
        )
        if fenced and fenced.group(1).lstrip().startswith(("{", "[")):
            return _parse_json_response(fenced.group(1))
        if (
            stripped.startswith("{")
            or re.match(r"\[\s*\{", stripped)
            or stripped.lower().startswith("```json")
            or re.match(r"```[ \t]*\r?\n\s*[\{\[]", stripped)
        ):
            return _parse_json_response(stripped)

        result = {"thought": "", "action": "", "action_input": "", "final_answer": ""}

        # Extract Thought
        thought_match = re.search(
            r"Thought:\s*(.+?)(?=\nAction:|\nFinal Answer:|\Z)",
            text,
            re.DOTALL | re.IGNORECASE,
        )
        if thought_match:
            result["thought"] = thought_match.group(1).strip()

        # Check for Final Answer
        final_match = re.search(
            r"Final Answer:\s*(.+)", text, re.DOTALL | re.IGNORECASE
        )
        if final_match:
            result["final_answer"] = final_match.group(1).strip()
            return result

        # Extract Action and Action Input
        action_match = re.search(r"Action:\s*(.+)", text, re.IGNORECASE)
        if action_match:
            result["action"] = action_match.group(1).strip()

        input_match = re.search(
            r"Action Input:\s*(.+?)(?=\n\n|\nThought:|\Z)",
            text,
            re.DOTALL | re.IGNORECASE,
        )
        if input_match:
            result["action_input"] = _canonicalize_action_input(input_match.group(1).strip())

        return result

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._emit_turn_start(input)

        # Build system prompt with rich tool descriptions
        tool_desc = build_tool_descriptions(self._tools)
        # Plan 2B I3: render optimized few-shot skill examples as a section
        # before the tool descriptions. Empty string when not present.
        if self._skill_few_shot_examples:
            skill_examples_block = (
                "## Skill Examples\n\n"
                + "\n\n".join(self._skill_few_shot_examples)
                + "\n\n"
            )
        else:
            skill_examples_block = ""
        # Respect $OPENJARVIS_HOME override for the base template (M2+ work).
        prompt_template = (
            load_system_prompt_override("native_react") or REACT_SYSTEM_PROMPT
        )
        # External overrides may not include the {skill_examples} slot.
        try:
            system_prompt = prompt_template.format(
                tool_descriptions=tool_desc,
                skill_examples=skill_examples_block,
            )
        except KeyError:
            system_prompt = prompt_template.format(tool_descriptions=tool_desc)
            if skill_examples_block:
                system_prompt = system_prompt + "\n\n" + skill_examples_block

        messages = self._build_messages(input, context, system_prompt=system_prompt)

        # Inject few-shot exemplars before the user input
        for ex in load_few_shot_exemplars("native_react"):
            if ex.get("input") and ex.get("output"):
                messages.insert(-1, Message(role=Role.USER, content=ex["input"]))
                messages.insert(-1, Message(role=Role.ASSISTANT, content=ex["output"]))

        all_tool_results: list[ToolResult] = []
        turns = 0
        # A model that writes "Action: None" is telling us it needs no tool. It
        # is answered with one corrective observation, not with a fabricated
        # tool call; if it says it again, that is its answer and the turn ends.
        no_action_nudged = False
        total_usage: dict[str, int] = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }

        for _turn in range(self._max_turns):
            turns += 1

            if self._loop_guard:
                messages = self._loop_guard.compress_context(messages)

            result = self._generate(messages)
            usage = result.get("usage", {})
            for k in total_usage:
                total_usage[k] += usage.get(k, 0)

            content = result.get("content", "")
            parsed = self._parse_response(content)

            if parsed.get("parse_error"):
                self._emit_turn_end(turns=turns)
                return AgentResult(
                    content="Could not parse the model's ReAct response. "
                    + parsed["parse_error"],
                    tool_results=all_tool_results,
                    turns=turns,
                    metadata={
                        **total_usage,
                        "response_parse_error": parsed["parse_error"],
                        "messages": [_message_to_dict(m) for m in messages],
                    },
                )

            # Final answer?
            if parsed["final_answer"]:
                self._emit_turn_end(turns=turns)
                msg_dicts = [_message_to_dict(m) for m in messages]
                return AgentResult(
                    content=parsed["final_answer"],
                    tool_results=all_tool_results,
                    turns=turns,
                    metadata={**total_usage, "messages": msg_dicts},
                )

            # No action? Treat content as final answer
            if not parsed["action"]:
                self._emit_turn_end(turns=turns)
                msg_dicts = [_message_to_dict(m) for m in messages]
                return AgentResult(
                    content=content,
                    tool_results=all_tool_results,
                    turns=turns,
                    metadata={**total_usage, "messages": msg_dicts},
                )

            # Execute action
            messages.append(Message(role=Role.ASSISTANT, content=content))

            # Repair the two measured 2B failures *before* they become fake tool
            # evidence: an Action that is a sentence, and an Action Input that is
            # a bare string for a single-argument tool.
            tool_by_name = {tool.spec.name: tool for tool in self._tools}
            resolved_name = _resolve_tool_name(parsed["action"], tool_by_name)
            if not resolved_name:
                # The action slot held a "no tool" word. Never dispatch it: a
                # ToolResult here would record a failure the model never
                # attempted and fail a step that did nothing wrong.
                if not no_action_nudged:
                    no_action_nudged = True
                    messages.append(
                        Message(
                            role=Role.USER,
                            content=absent_action_observation(parsed["action"]),
                        )
                    )
                    continue
                self._emit_turn_end(turns=turns)
                return AgentResult(
                    content=content,
                    tool_results=all_tool_results,
                    turns=turns,
                    metadata={
                        **total_usage,
                        "messages": [_message_to_dict(m) for m in messages],
                    },
                )
            resolved_input = parsed["action_input"] or "{}"
            if resolved_name not in tool_by_name:
                # A call shape whose *name* is prose still names a real tool
                # inside its arguments. Repair only when both halves are
                # unambiguous: exactly one registered name, and (for a
                # single-parameter tool) the value under that parameter.
                from_call = _tool_name_from_call(parsed["action"], tool_by_name)
                if from_call:
                    spec_from_call = getattr(tool_by_name.get(from_call), "spec", None)
                    recovered = _arguments_from_call(parsed["action"], spec_from_call)
                    resolved_name = from_call
                    if recovered and resolved_input.strip() in ("", "{}", "null"):
                        resolved_input = recovered
            spec = getattr(tool_by_name.get(resolved_name), "spec", None)
            if spec is not None:
                resolved_input = _repair_action_input(
                    resolved_input, spec.parameters
                )
            if resolved_name != parsed["action"] or resolved_input != (
                parsed["action_input"] or "{}"
            ):
                logger.debug(
                    "Repaired ReAct tool call: name=%r input=%r",
                    resolved_name,
                    resolved_input[:120],
                )

            tool_call = ToolCall(
                id=f"react_{turns}",
                name=resolved_name,
                arguments=resolved_input,
            )

            # Loop guard check before execution
            if self._loop_guard:
                verdict = self._loop_guard.check_call(
                    tool_call.name,
                    tool_call.arguments,
                )
                if verdict.blocked:
                    tool_result = ToolResult(
                        tool_name=tool_call.name,
                        content=f"Loop guard: {verdict.reason}",
                        success=False,
                    )
                    all_tool_results.append(tool_result)
                    observation = f"Observation: {tool_result.content}"
                    messages.append(Message(role=Role.USER, content=observation))
                    continue

            tool_result = self._executor.execute(tool_call)
            all_tool_results.append(tool_result)

            observation = f"Observation: {tool_result.content}"
            messages.append(Message(role=Role.USER, content=observation))

            # A dependent arithmetic step is given its input as a verified
            # fact; one numeric result is the step's answer. Continuing lets a
            # small model treat its own output as "the previous result" and
            # double again (measured: 1776 -> 3552 -> 7104), producing a
            # second receipt for a value nobody asked for.
            metadata = (context.metadata if context is not None else None) or {}
            if (
                metadata.get("stop_after_numeric_tool")
                and tool_result.success
                and _is_numeric_output(tool_result.content)
            ):
                self._emit_turn_end(turns=turns)
                msg_dicts = [_message_to_dict(m) for m in messages]
                return AgentResult(
                    content=str(tool_result.content),
                    tool_results=all_tool_results,
                    turns=turns,
                    metadata={**total_usage, "messages": msg_dicts},
                )

        # Max turns exceeded
        msg_dicts = [_message_to_dict(m) for m in messages]
        return self._max_turns_result(
            all_tool_results,
            turns,
            metadata={**total_usage, "messages": msg_dicts},
        )


__all__ = ["NativeReActAgent", "REACT_SYSTEM_PROMPT"]
