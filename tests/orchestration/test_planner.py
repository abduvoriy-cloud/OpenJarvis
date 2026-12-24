"""Unit tests for plan parsing and the planner's fail-soft behaviour."""

from __future__ import annotations

import json
import re

from openjarvis.orchestration.planner import Plan, TaskPlanner, parse_plan


class _Engine:
    def __init__(self, content=None, raises=None):
        self.content = content
        self.raises = raises
        self.calls = []

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        self.calls.append({"model": model, "messages": messages, "kwargs": kwargs})
        if self.raises is not None:
            raise self.raises
        return {"content": self.content or ""}


def test_single_plan_is_not_multi_step():
    plan = Plan.single("do it")
    assert plan.multi_step is False
    assert plan.steps[0].goal == "do it"


def test_parse_plan_accepts_valid_json():
    payload = json.dumps(
        {
            "steps": [
                {"goal": "search notes", "agent": "native_react", "kind": "research", "acceptance": "cited"},
                {"goal": "summarise", "kind": "write"},
            ]
        }
    )
    plan = parse_plan(payload, goal="summarise my notes", available_agents=["native_react"])
    assert plan is not None
    assert plan.source == "model"
    assert [s.agent for s in plan.steps] == ["native_react", ""]
    assert plan.steps[1].kind == "write"
    assert plan.steps[0].index == 1


def test_parse_plan_reads_fenced_json():
    fenced = "```json\n" + json.dumps({"steps": [{"goal": "a"}]}) + "\n```"
    plan = parse_plan(fenced, goal="g")
    assert plan is not None
    assert plan.steps[0].goal == "a"


def test_parse_plan_drops_unknown_agent_and_kind():
    payload = json.dumps({"steps": [{"goal": "a", "agent": "imaginary", "kind": "telepathy"}]})
    plan = parse_plan(payload, goal="g", available_agents=["simple"])
    assert plan is not None
    assert plan.steps[0].agent == ""
    assert plan.steps[0].kind == "general"


def test_parse_plan_rejects_garbage():
    for text in ("", "not json", "{}", '{"steps": []}', '{"steps": [{"goal": ""}]}', "[1,2,3]"):
        assert parse_plan(text, goal="g") is None


def test_parse_plan_recovers_stray_quotes_around_line_breaks():
    """The exact live failure: a closing quote at the end of every line.

    ``qwen3.5:2b`` answered with a complete plan but appended ``"`` after each
    member's comma, so ``json`` failed with "Expecting ':' delimiter" and a valid
    three-field plan was replaced by a single fallback step.
    """
    text = (
        '{\n'
        '"steps":[\n'
        '{\n'
        '"goal":"Answer the question","\n'
        '"agent":"native_react","\n'
        '"kind":"general","\n'
        '"acceptance":"the answer names the capital city","\n'
        '"depends_on":[]\n'
        '}\n'
        ']\n'
        '}'
    )
    plan = parse_plan(text, goal="capital of France", available_agents=["native_react"])

    assert plan is not None, "a complete plan was discarded over stray quotes"
    assert len(plan.steps) == 1
    assert plan.steps[0].goal == "Answer the question"
    assert plan.steps[0].agent == "native_react"
    assert plan.steps[0].acceptance == "the answer names the capital city"


def test_quote_repair_does_not_touch_legitimate_string_content():
    """Escaped quotes and real text must survive untouched."""
    text = json.dumps(
        {"steps": [{"goal": 'Say "hi" to the team', "agent": "native_react"}]},
        indent=2,
    )
    plan = parse_plan(text, goal="g", available_agents=["native_react"])
    assert plan is not None
    assert plan.steps[0].goal == 'Say "hi" to the team'


def test_parse_plan_recovers_a_literal_newline_inside_a_string():
    """A real 2B plan was discarded for one unescaped line break.

    Measured live: ``{"goal": "Answer the<newline>question"}`` made strict
    ``json.loads`` fail, so a valid three-field plan was replaced by a
    single fallback step and the planner looked broken.
    """
    text = (
        '{\n"steps":[\n{\n"goal":"Answer the \nquestion",\n'
        '"agent":"native_react",\n"kind":"general",\n'
        '"acceptance":"the answer names the capital city",\n"depends_on":[]\n}\n]\n}'
    )
    plan = parse_plan(text, goal="capital of France", available_agents=["native_react"])

    assert plan is not None
    assert len(plan.steps) == 1
    assert plan.steps[0].agent == "native_react"
    assert "Answer the" in plan.steps[0].goal


def test_parse_plan_still_rejects_structural_json_damage():
    """Lenient parsing relaxes escaping only, never the structure."""
    for text in (
        '{"steps": [{"goal": "a"},]}',          # trailing comma
        '{"steps": [{"goal": "a"}',             # truncated
        '{"steps" [{"goal": "a"}]}',            # missing colon
        "{'steps': [{'goal': 'a'}]}",           # Python literal, not JSON
    ):
        assert parse_plan(text, goal="g") is None, text


def test_malformed_json_is_not_reported_as_prose():
    """The note must name the real failure: the two have different causes."""
    from openjarvis.orchestration.planner import _diagnose_plan_failure

    note = _diagnose_plan_failure('{"steps": [{"goal": "a"}')
    assert "malformed JSON" in note
    assert "prose" not in note
    assert "prose" in _diagnose_plan_failure("I will do the task in two steps.")


def test_parse_plan_clamps_step_count():
    payload = json.dumps({"steps": [{"goal": f"step {i}"} for i in range(20)]})
    plan = parse_plan(payload, goal="g", max_steps=3)
    assert plan is not None
    assert len(plan.steps) == 3


def test_planner_falls_back_when_model_is_silent():
    engine = _Engine(content="I think we should just do it.")
    plan = TaskPlanner(engine, "qwen3.5:2b").plan("do it")
    assert plan.source == "fallback"
    # The note names the real cause: prose, not JSON. "did not return a valid
    # plan" could not be told apart from an empty response or from JSON without
    # steps, and those have different fixes.
    assert plan.notes.startswith("planner model returned prose, not a JSON object")
    assert engine.calls, "planner should still have asked the model"


def test_planner_says_so_when_the_model_returns_nothing():
    plan = TaskPlanner(_Engine(content=""), "qwen3.5:2b").plan("do it")
    assert plan.source == "fallback"
    assert plan.notes.startswith("planner model returned an empty response")


def test_planner_says_so_when_the_json_has_no_steps():
    plan = TaskPlanner(_Engine(content='{"steps": []}'), "qwen3.5:2b").plan("do it")
    assert plan.source == "fallback"
    assert plan.notes.startswith("planner model returned JSON without any steps")


def test_planner_says_so_when_steps_have_no_usable_goal():
    plan = TaskPlanner(_Engine(content='{"steps": [{"agent": "x"}]}'), "qwen3.5:2b").plan("do it")
    assert plan.source == "fallback"
    assert plan.notes.startswith("planner model returned steps with no usable goal")


def test_the_prose_note_is_bounded():
    plan = TaskPlanner(_Engine(content="x" * 200_000), "qwen3.5:2b").plan("do it")
    assert len(plan.notes) < 120, "a runaway response must not become the note"


def test_planner_never_raises_when_engine_fails():
    engine = _Engine(raises=RuntimeError("ollama down"))
    plan = TaskPlanner(engine, "qwen3.5:2b").plan("do it")
    assert plan.source == "fallback"
    assert "planner error" in plan.notes


def test_disabled_planner_does_not_call_engine():
    engine = _Engine(content="{}")
    plan = TaskPlanner(engine, "m", enabled=False).plan("do it")
    assert plan.source == "fallback"
    assert engine.calls == []


def test_planner_lists_registered_agents_in_prompt():
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a", "agent": "native_react"}]}))
    plan = TaskPlanner(engine, "m").plan("g", available_agents=["native_react", "simple"])
    system_prompt = engine.calls[0]["messages"][0].content
    assert "native_react" in system_prompt
    assert plan.steps[0].agent == "native_react"


def test_planner_prompt_shows_how_independence_and_dependencies_are_written():
    """A 2B model ignored the rules and always emitted one step.

    Compact examples made it emit two independent steps for a pair and a chain
    for "then", which is what makes the scheduler reachable in real use. This
    pins the contract so the examples are not quietly dropped.
    """
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a"}]}))
    TaskPlanner(engine, "m").plan("g", available_agents=["native_react"])
    prompt = engine.calls[0]["messages"][0].content

    assert "Examples." in prompt
    assert '"depends_on":[]' in prompt
    assert '"depends_on":[1]' in prompt
    # The example agent must be one that is actually registered here.
    assert '"agent":"native_react"' in prompt


def test_planner_examples_name_a_registered_agent_even_without_one_hint():
    """The examples must never assert an agent the registry does not have."""
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a"}]}))
    TaskPlanner(engine, "m").plan("g", available_agents=["simple", "research"])
    prompt = engine.calls[0]["messages"][0].content
    assert '"agent":"simple"' in prompt or '"agent":"research"' in prompt
    assert '"agent":"native_react"' not in prompt


def test_planner_prompt_still_asks_for_a_single_step_when_the_goal_is_simple():
    """The examples must not push every goal into multiple steps."""
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a"}]}))
    TaskPlanner(engine, "m").plan("g", available_agents=["native_react"])
    prompt = engine.calls[0]["messages"][0].content
    assert "use one step when the goal is simple" in prompt
    assert 'What is the capital of France?' in prompt


def test_an_unknown_agent_is_dropped_and_reported():
    payload = json.dumps({"steps": [{"goal": "a", "agent": "imaginary"}]})
    plan = parse_plan(payload, goal="g", available_agents=["simple"])
    assert plan is not None
    assert plan.steps[0].agent == ""
    assert "unknown agent" in plan.notes


def test_an_impossible_dependency_is_dropped_and_reported():
    """Step 1 cannot depend on step 3, and nothing may depend on itself."""
    payload = json.dumps(
        {
            "steps": [
                {"goal": "a", "depends_on": [3]},
                {"goal": "b", "depends_on": [2, 1]},
            ]
        }
    )
    plan = parse_plan(payload, goal="g")
    assert plan is not None
    assert plan.steps[0].depends_on == ()
    assert plan.steps[0].dependencies == ()
    # Step 2 keeps the real edge and drops the self-reference.
    assert plan.steps[1].depends_on == (1,)
    assert "impossible depends_on" in plan.notes


def test_skipped_step_does_not_rewire_later_dependencies():
    """A dependency keeps pointing at the step the model named, or is dropped.

    Regression: a step with no usable goal was skipped, the following steps
    were renumbered, and ``depends_on: [1]`` was then read against the new
    numbering - silently binding a step to a different step's output.
    """
    payload = json.dumps(
        {
            "steps": [
                {"kind": "general"},  # skipped: no goal
                {"goal": "second", "depends_on": []},
                {"goal": "third", "depends_on": [1]},  # pointed at the skipped step
                {"goal": "fourth", "depends_on": [2]},  # pointed at "second"
            ]
        }
    )
    plan = parse_plan(payload, goal="g")

    assert plan is not None
    assert [step.goal for step in plan.steps] == ["second", "third", "fourth"]
    # "third" depended on the skipped step: dropped and reported, not rewired
    # to "second" merely because it took number 1.
    assert plan.steps[1].depends_on == ()
    assert plan.steps[1].dependencies == ()
    # "fourth" named raw step 2, which is now step 1.
    assert plan.steps[2].depends_on == (1,)
    assert "impossible depends_on 1" in plan.notes


def test_malformed_dependencies_fall_back_to_the_safe_ordered_reading():
    for value in (True, False, "not-a-number", {"step": 1}, [None, True, "x"]):
        payload = json.dumps({"steps": [{"goal": "a"}, {"goal": "b", "depends_on": value}]})
        plan = parse_plan(payload, goal="g")
        assert plan is not None
        # Unparseable is not the same as "declared independent": the ordered
        # reading keeps the step behind its predecessor.
        assert plan.steps[1].depends_on is None
        assert plan.steps[1].dependencies == (1,)


def test_an_unknown_tool_is_dropped_and_reported():
    payload = json.dumps({"steps": [{"goal": "compute", "tool": "mathemagics"}]})
    plan = parse_plan(
        payload,
        goal="g",
        available_tools=["calculator", "file_read"],
    )
    assert plan is not None
    assert plan.steps[0].goal == "compute"
    assert "unknown tool" in plan.notes


def test_a_mis_rendered_tool_name_is_repaired_when_unambiguous():
    """Measured live: ``tool_caller(skill="calculator", ...)`` where a name belongs."""
    payload = json.dumps(
        {"steps": [{"goal": "compute 37*48", "tool": 'tool_caller(skill="calculator")'}]}
    )
    plan = parse_plan(
        payload,
        goal="g",
        available_tools=["calculator", "file_read"],
    )
    assert plan is not None
    assert "Use the `calculator` tool" in plan.steps[0].goal
    assert plan.notes == ""


def test_a_tool_hint_is_not_invented_without_an_allowlist():
    """No registered-tool list means validating would be guessing."""
    payload = json.dumps({"steps": [{"goal": "compute", "tool": "mathemagics"}]})
    plan = parse_plan(payload, goal="g")
    assert plan is not None
    assert plan.steps[0].goal == "compute"
    assert plan.notes == ""


def test_planner_examples_never_predict_a_result():
    """Acceptance describes evidence; the planner cannot know an answer.

    The examples used to say ``"calculator reports 12321"``, and a live run then
    wrote ``calculator reports 121990999678`` for a product whose real value is
    ``121932799878``. Acceptance is metadata, not a grade, so this produced a
    claim a *correct* answer would fail. No example may assert a value.
    """
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a"}]}))
    TaskPlanner(engine, "m").plan("g", available_agents=["native_react"])
    prompt = engine.calls[0]["messages"][0].content

    assert not re.search(r"\breports?\s+-?\d", prompt), "example predicts a result"
    assert "never predict the result" in prompt
    for acceptance in re.findall(r'"acceptance":"([^"]*)"', prompt):
        # The few-shot acceptance strings must not carry a computed value.
        assert not re.search(r"\d", acceptance.replace("111*111", "").replace(
            "222*222", ""
        ).replace("37*48", "")), acceptance


def test_planner_prompt_forbids_dropping_urls_and_paths():
    """A live benchmark run lost the URL between goal and step.

    The 2B planner wrote "Read the plant-a report" with no URL, so the step
    could not call ``http_request`` and the whole run failed. The rule is
    explicit and pinned here so it is not removed as "just prompt noise".
    """
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a"}]}))
    TaskPlanner(engine, "m").plan("g", available_agents=["native_react"])
    prompt = engine.calls[0]["messages"][0].content

    assert "Copy every URL, file path, command and identifier" in prompt
    assert "Never paraphrase, shorten or drop" in prompt
    # A compound read -> save -> read-back example must be present, because the
    # benchmark measured the model collapsing exactly that shape into one step.
    assert "http://example.test/report" in prompt
    assert "notes.txt" in prompt


def test_planner_asks_the_engine_for_json_mode():
    """Malformed JSON discarded an otherwise useful 820-char plan live."""
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a"}]}))
    TaskPlanner(engine, "m").plan("g", available_agents=["native_react"])
    assert engine.calls[0]["kwargs"].get("response_format") == {"type": "json"}


def test_parse_plan_keeps_the_url_and_path_verbatim():
    payload = json.dumps(
        {
            "steps": [
                {
                    "goal": "Read http://example.test/report with http_request",
                    "agent": "native_react",
                },
                {
                    "goal": "Save the text to notes.txt with file_write",
                    "agent": "native_react",
                    "depends_on": [1],
                },
            ]
        }
    )
    plan = parse_plan(payload, goal="g", available_agents=["native_react"])
    assert plan is not None
    assert "http://example.test/report" in plan.steps[0].goal
    assert "notes.txt" in plan.steps[1].goal
    assert plan.steps[1].dependencies == (1,)


def test_planner_distinguishes_a_fallback_from_a_dependent_step():
    """A fallback blocked by the failure it exists to survive is useless.

    Measured live: the model emitted step 2 "get the same report from <second
    URL>" with ``depends_on:[1]``. Step 1 could not connect, so the scheduler
    blocked the alternative and the run answered that nothing could be done.
    The rule and the example are pinned so the distinction is not lost.
    """
    engine = _Engine(content=json.dumps({"steps": [{"goal": "a"}]}))
    TaskPlanner(engine, "m").plan("g", available_agents=["native_react"])
    prompt = engine.calls[0]["messages"][0].content

    assert "depends_on is a data dependency, not a sequence number" in prompt
    assert "alternative used when the first attempt fails" in prompt
    # The fallback example must show an empty dependency, not [1].
    assert "as the alternative" in prompt


def test_an_explicit_empty_dependency_is_not_upgraded_to_a_chain():
    """``depends_on: []`` means independent; omission is what means "follows".

    The scheduler has to be able to trust the difference: a fallback declared
    independent must remain runnable after its primary fails.
    """
    payload = json.dumps(
        {
            "steps": [
                {"goal": "read the primary", "depends_on": []},
                {"goal": "read the alternative", "depends_on": []},
            ]
        }
    )
    plan = parse_plan(payload, goal="g", available_agents=["native_react"])

    assert plan is not None
    assert plan.steps[1].dependencies == ()
    assert plan.steps[0].dependencies == ()
