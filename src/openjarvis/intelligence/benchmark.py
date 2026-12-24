"""A repeatable capability benchmark for one request pipeline.

The Phase 9 evidence record says *what happened* on one run. This module
turns that into a *comparable* record: the same fields for every scenario,
with the model's identity, whether inference was scripted, where the plan
came from, how good the plan and the final answer were, what verification
actually attested, how recovery behaved, whether memory was used, and where
the wall-clock time went.

Two rules keep the numbers honest:

* a scripted engine is never presented as model reasoning - the record says
  ``scripted: true`` and the report must not quote it as autonomy;
* a missing measurement is ``None``, never zero. Zero means "measured, and it
  took no measurable time"; ``None`` means "this run did not measure it".

Nothing here calls a paid API or downloads a model. The hardware probe talks
to the already-running local Ollama over loopback and adds no dependency.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

BENCHMARK_CONTRACT_ID = "openjarvis.benchmark.v1"

_PLANNER_MARKER = "You are the planner inside JARVIS"
_SYNTHESIS_MARKER = "Combine these specialist results"

_URL_RE = re.compile(r"https?://[^\s)\]\"'>]+")


# ---------------------------------------------------------------------------
# Grading
# ---------------------------------------------------------------------------


def _content(messages: Sequence[Any]) -> str:
    parts: List[str] = []
    for message in messages:
        if isinstance(message, Mapping):
            parts.append(str(message.get("content", "")))
        else:
            parts.append(str(getattr(message, "content", "")))
    return "\n".join(parts)


def _has(text: str, term: str) -> bool:
    return term.lower() in text.lower()


@dataclass(frozen=True)
class AnswerRubric:
    """What a scenario requires of the delivered answer, stated up front."""

    required_terms: Tuple[str, ...] = ()
    #: Groups where at least one term must appear (for example, either side of
    #: a contradiction or a synonym the model may legitimately choose).
    any_of: Tuple[Tuple[str, ...], ...] = ()
    forbidden_terms: Tuple[str, ...] = ()
    min_citations: int = 0
    expect_conflict: bool = False


def grade_answer(text: str, rubric: AnswerRubric) -> Dict[str, Any]:
    """Deterministic answer grading. Every check names what it measured."""
    answer = str(text or "")
    checks: List[Dict[str, Any]] = []
    for term in rubric.required_terms:
        checks.append(
            {
                "name": f"states {term!r}",
                "passed": _has(answer, term),
                "detail": "required fact present" if _has(answer, term) else "missing",
            }
        )
    for group in rubric.any_of:
        hit = next((term for term in group if _has(answer, term)), "")
        checks.append(
            {
                "name": "states one of " + " / ".join(repr(t) for t in group),
                "passed": bool(hit),
                "detail": f"matched {hit!r}" if hit else "none present",
            }
        )
    for term in rubric.forbidden_terms:
        present = _has(answer, term)
        checks.append(
            {
                "name": f"does not invent {term!r}",
                "passed": not present,
                "detail": "invented" if present else "absent",
            }
        )
    urls = sorted(set(_URL_RE.findall(answer)))
    if rubric.min_citations:
        checks.append(
            {
                "name": f"cites at least {rubric.min_citations} source(s)",
                "passed": len(urls) >= rubric.min_citations,
                "detail": f"{len(urls)} URL(s): {urls[:4]}",
            }
        )
    if rubric.expect_conflict:
        # A correct answer may name the disagreement without using the word
        # "conflict": measured live, the answer opened "There is a discrepancy
        # in the reported reactor output figures between the two sources" and the
        # grader scored it as "presented one claim as fact". The vocabulary is
        # the grader's, not the model's, so it must cover the obvious synonyms.
        markers = (
            "conflict",
            "disagree",
            "contradict",
            "differ",
            "discrepan",
            "mismatch",
            "inconsisten",
            "whereas",
            "unreconciled",
        )
        hit = next((word for word in markers if _has(answer, word)), "")
        checks.append(
            {
                "name": "surfaces the disagreement",
                "passed": bool(hit),
                "detail": f"matched {hit!r}" if hit else "presented one claim as fact",
            }
        )
    passed = sum(1 for check in checks if check["passed"])
    total = len(checks)
    return {
        "score": round(passed / total, 4) if total else 1.0,
        "passed": passed,
        "total": total,
        "citations": urls,
        "checks": checks,
        "status": _grade_status(passed, total),
    }


def _grade_status(passed: int, total: int) -> str:
    if total and passed == total:
        return "pass"
    if passed:
        return "partial"
    return "fail"


def grade_plan(
    plan: Any,
    *,
    expected_min_steps: int = 1,
    require_dependencies: bool = False,
    known_agents: Iterable[str] = (),
) -> Dict[str, Any]:
    """Structural plan grading from the plan object, not from its prose."""
    steps = list(getattr(plan, "steps", []) or [])
    source = str(getattr(plan, "source", "") or "")
    agents = {str(name) for name in known_agents}
    checks: List[Dict[str, Any]] = []

    checks.append(
        {
            "name": f"at least {expected_min_steps} step(s)",
            "passed": len(steps) >= expected_min_steps,
            "detail": f"{len(steps)} step(s)",
        }
    )
    checks.append(
        {
            "name": "plan came from the model",
            "passed": source == "model",
            "detail": f"source={source or 'none'}",
        }
    )
    goals = [str(getattr(step, "goal", "") or "").strip() for step in steps]
    checks.append(
        {
            "name": "every step states a goal",
            "passed": bool(goals) and all(goals),
            "detail": f"{sum(1 for goal in goals if goal)}/{len(goals)}",
        }
    )
    accepted = [
        str(getattr(step, "acceptance", "") or "").strip() for step in steps
    ]
    checks.append(
        {
            "name": "every step states acceptance evidence",
            "passed": bool(accepted) and all(accepted),
            "detail": f"{sum(1 for item in accepted if item)}/{len(accepted)}",
        }
    )
    unknown = sorted(
        {
            str(getattr(step, "agent", "") or "")
            for step in steps
            if str(getattr(step, "agent", "") or "") and str(step.agent) not in agents
        }
    )
    checks.append(
        {
            "name": "assigns only known specialists",
            "passed": not unknown,
            "detail": f"unknown={unknown}" if unknown else "all known or unassigned",
        }
    )
    edges = [
        (step.index, int(dep))
        for step in steps
        for dep in getattr(step, "dependencies", ()) or ()
    ]
    if require_dependencies:
        checks.append(
            {
                "name": "declares a dependency edge",
                "passed": bool(edges),
                "detail": f"edges={edges}" if edges else "no dependency declared",
            }
        )
    passed = sum(1 for check in checks if check["passed"])
    total = len(checks)
    return {
        "source": source,
        "steps": len(steps),
        "goals": goals,
        "dependencies": [{"from": src, "depends_on": dep} for src, dep in edges],
        "score": round(passed / total, 4) if total else 0.0,
        "passed": passed,
        "total": total,
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------


#: Minimum generated tokens before Ollama's counters are turned into a rate.
#: Below this the sample is noise: a two-token reply reported 66 tok/s on a host
#: that decoded at 3-8 tok/s in the same run.
_MIN_RATE_SAMPLE = 8


def _call_role(messages: Sequence[Any]) -> str:
    text = _content(messages)
    if _PLANNER_MARKER in text:
        return "planning"
    if _SYNTHESIS_MARKER in text:
        return "synthesis"
    return "step"


class TimedEngine:
    """Delegating engine that records every inference call it serves.

    The wrapped engine is untouched. ``scripted`` is copied so a deterministic
    test engine stays labelled as such in the record.
    """

    def __init__(self, engine: Any) -> None:
        object.__setattr__(self, "_engine", engine)
        object.__setattr__(self, "calls", [])
        object.__setattr__(self, "scripted", bool(getattr(engine, "scripted", False)))
        object.__setattr__(self, "engine_id", str(getattr(engine, "engine_id", "")))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    def list_models(self) -> Any:
        return self._engine.list_models()

    def health(self) -> Any:
        checker = getattr(self._engine, "health", None)
        return checker() if callable(checker) else True

    def generate(self, messages: Sequence[Any], **kwargs: Any) -> Any:
        started = time.perf_counter()
        response = self._engine.generate(messages, **kwargs)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        completion = ""
        usage: Mapping[str, Any] = {}
        if isinstance(response, Mapping):
            completion = str(response.get("content", "") or "")
            usage = response.get("usage", {}) or {}
        self.calls.append(
            {
                "role": _call_role(messages),
                # The coordinator routes each step to a model of its own, so a
                # record that only names the pipeline's configured model can
                # claim work this run did not do on that model.
                "model": str(kwargs.get("model", "") or ""),
                "wall_ms": elapsed_ms,
                "prompt_chars": len(_content(messages)),
                "completion_chars": len(completion),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
            }
        )
        return response

    def totals(self) -> Dict[str, Any]:
        by_role: Dict[str, float] = {}
        for call in self.calls:
            by_role[call["role"]] = round(
                by_role.get(call["role"], 0.0) + call["wall_ms"], 3
            )
        return {
            "calls": len(self.calls),
            "by_role_ms": by_role,
            "by_role": {
                role: [call for call in self.calls if call["role"] == role]
                for role in sorted({call["role"] for call in self.calls})
            },
        }


def probe_local_model(
    *,
    base_url: str = "http://127.0.0.1:11434",
    model: str,
    cold: bool = True,
    timeout: float = 180.0,
    prompt: str = (
        "Count from 1 to 40 in words, separated by commas, then stop."
    ),
    num_ctx: int = 16384,
) -> Dict[str, Any]:
    """Measure model load and time-to-first-token with Ollama's own counters.

    ``cold`` unloads the model first (``keep_alive: 0``), so ``load_duration``
    is a real load rather than a warm-cache zero. TTFT is wall time from the
    request to the first non-empty content chunk; the remaining counters come
    from Ollama's final ``done`` chunk, so prefill and decode are not guessed.

    The prompt asks for a long, deterministic answer on purpose. A one-word
    reply produces a two-token ``eval_count``, and ``tokens_per_second`` over
    two tokens reported 66 tok/s on a host whose real decode rate in the same
    run was 3-8 tok/s - a number that looked like hardware headroom and was
    only sampling noise. Short samples are therefore not turned into a rate.
    """
    try:
        import httpx
    except Exception as exc:  # pragma: no cover - httpx is a core dependency
        return {"available": False, "error": f"httpx unavailable: {exc}"}

    def _one(unload_first: bool) -> Dict[str, Any]:
        measured: Dict[str, Any] = {
            "ttft_ms": None,
            "first_visible_ms": None,
            "total_ms": None,
            "model_load_ms": None,
            "prompt_eval_ms": None,
            "eval_ms": None,
            "tokens_per_second": None,
        }
        if unload_first:
            httpx.post(
                f"{base_url}/api/generate",
                json={"model": model, "keep_alive": 0, "prompt": ""},
                timeout=timeout,
            )
        started = time.perf_counter()
        first_content: float | None = None
        first_visible: float | None = None
        final: Dict[str, Any] = {}
        with httpx.stream(
            "POST",
            f"{base_url}/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "stream": True,
                # Match the pipeline path, which disables extended thinking.
                # Otherwise TTFT here would be the first reasoning token while
                # every real request answers without one.
                "think": False,
                # Same context size the pipeline requests. A probe that loads
                # 4096 and then asks the pipeline for 16384 forces a reload in
                # the middle of the measured run (measured here: planning
                # jumped from 4 s to 17 s and one step saw a spurious
                # context-length 400).
                "options": {
                    "num_predict": 64,
                    "temperature": 0.0,
                    "num_ctx": int(num_ctx),
                },
            },
            timeout=timeout,
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.strip():
                    continue
                chunk = json.loads(line)
                # ``/api/generate`` streams text in ``response``; ``/api/chat``
                # uses ``message.content``. Qwen3 also streams a ``thinking``
                # field before the visible answer when thinking is enabled.
                visible = str(chunk.get("response", "") or "") or str(
                    (chunk.get("message") or {}).get("content", "") or ""
                )
                thinking = str(chunk.get("thinking", "") or "")
                if first_content is None and (visible.strip() or thinking.strip()):
                    first_content = time.perf_counter()
                if first_visible is None and visible.strip():
                    first_visible = time.perf_counter()
                if chunk.get("done"):
                    final = chunk
        finished = time.perf_counter()
        measured["ttft_ms"] = (
            round((first_content - started) * 1000.0, 3)
            if first_content is not None
            else None
        )
        measured["first_visible_ms"] = (
            round((first_visible - started) * 1000.0, 3)
            if first_visible is not None
            else None
        )
        measured["total_ms"] = round((finished - started) * 1000.0, 3)
        if final:
            measured["model_load_ms"] = round(
                float(final.get("load_duration", 0) or 0) / 1_000_000.0, 3
            )
            measured["prompt_eval_ms"] = round(
                float(final.get("prompt_eval_duration", 0) or 0) / 1_000_000.0, 3
            )
            measured["eval_ms"] = round(
                float(final.get("eval_duration", 0) or 0) / 1_000_000.0, 3
            )
            eval_count = float(final.get("eval_count", 0) or 0)
            eval_ms = measured["eval_ms"] or 0.0
            # A rate over a handful of tokens is noise, not throughput. Keep the
            # raw counts so a short sample is visible rather than misread.
            measured["eval_count"] = int(eval_count)
            if eval_count >= _MIN_RATE_SAMPLE and eval_ms:
                measured["tokens_per_second"] = round(
                    eval_count / (eval_ms / 1000.0), 3
                )
            elif eval_ms:
                measured["tokens_per_second_note"] = (
                    f"only {int(eval_count)} token(s) generated; too short for "
                    "a representative decode rate"
                )
        return measured

    result: Dict[str, Any] = {
        "available": False,
        "model": model,
        "cold": bool(cold),
    }
    try:
        cold_measure = _one(bool(cold))
        warm_measure = _one(False)
        result.update(
            {
                "available": True,
                # Load belongs to the cold request; TTFT to the warm one,
                # because that is the state a real request finds the model in.
                "model_load_ms": cold_measure["model_load_ms"],
                "ttft_ms": warm_measure["ttft_ms"]
                if warm_measure["ttft_ms"] is not None
                else cold_measure["ttft_ms"],
                "first_visible_ms": warm_measure["first_visible_ms"],
                "total_ms": warm_measure["total_ms"],
                "prompt_eval_ms": warm_measure["prompt_eval_ms"],
                "eval_ms": warm_measure["eval_ms"],
                "tokens_per_second": warm_measure["tokens_per_second"],
                "cold_measure": cold_measure,
                "warm_measure": warm_measure,
            }
        )
    except Exception as exc:  # noqa: BLE001 - absence is a recorded fact
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScenarioSpec:
    """The scenario's contract, fixed before the run."""

    scenario: str
    title: str
    complexity: str
    rubric: AnswerRubric = field(default_factory=AnswerRubric)
    expected_min_steps: int = 1
    require_dependencies: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.scenario,
            "title": self.title,
            "complexity": self.complexity,
            "expected_min_steps": self.expected_min_steps,
            "require_dependencies": self.require_dependencies,
            "rubric": {
                "required_terms": list(self.rubric.required_terms),
                "any_of": [list(group) for group in self.rubric.any_of],
                "forbidden_terms": list(self.rubric.forbidden_terms),
                "min_citations": self.rubric.min_citations,
                "expect_conflict": self.rubric.expect_conflict,
            },
        }


def _tool_metrics(result: Any) -> Dict[str, Any]:
    steps = list(getattr(result, "steps", []) or [])
    tool_results = [tool for step in steps for tool in (step.tool_results or [])]
    tool_ms = sum(
        float(getattr(tool, "latency_seconds", 0.0) or 0.0) * 1000.0
        for tool in tool_results
    )
    verification_ms = 0.0
    for tool in tool_results:
        metadata = getattr(tool, "metadata", {}) or {}
        value = metadata.get("verification_ms")
        if isinstance(value, (int, float)):
            verification_ms += float(value)
    failed = [
        {
            "tool": str(getattr(tool, "tool_name", "") or "?"),
            "category": str(
                (getattr(tool, "metadata", {}) or {}).get("failure_category", "")
            ),
            "error": str(getattr(tool, "content", "") or "")[:240],
        }
        for tool in tool_results
        if getattr(tool, "success", None) is not True
    ]
    return {
        "calls": len(tool_results),
        "tool_ms": round(tool_ms, 3),
        "verification_ms": round(verification_ms, 3),
        "failed": failed,
    }


def _recovery(result: Any, failed_tools: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    steps = list(getattr(result, "steps", []) or [])
    attention = " ".join(str(item) for item in getattr(result, "needs_attention", []))
    recovered_flags = [bool(getattr(step, "recovered", False)) for step in steps]
    # A run that called a failing tool and then a different, successful tool is
    # a workaround even when the coordinator did not retry the step.
    worked_around = False
    names = [
        str(getattr(tool, "tool_name", "") or "")
        for step in steps
        for tool in (step.tool_results or [])
    ]
    if failed_tools:
        failed_names = {item["tool"] for item in failed_tools}
        worked_around = any(name and name not in failed_names for name in names)
    # A different URL with the same tool is also a workaround, and a later
    # verified step that runs after an earlier step failed is what a fallback
    # plan produces. Recorded separately so the field above keeps its exact
    # tool-level meaning.
    failed_indexes = [
        int(getattr(getattr(step, "step", None), "index", 0) or 0)
        for step in steps
        if not getattr(step, "ok", False) and not getattr(step, "blocked", False)
    ]
    workaround_step = False
    if failed_indexes:
        first_failure = min(index for index in failed_indexes if index)
        workaround_step = any(
            getattr(step, "ok", False)
            and int(getattr(step, "verified", 0) or 0) > 0
            and int(getattr(getattr(step, "step", None), "index", 0) or 0) > first_failure
            for step in steps
        )
    return {
        "failure_observed": bool(failed_tools),
        "failure_reported": bool(failed_tools) and "failed" in attention.lower(),
        "step_retried": any(recovered_flags),
        "worked_around_with_another_tool": worked_around,
        "workaround_step_succeeded": workaround_step,
        "failure_evidence_preserved": [
            {
                "tool": item["tool"],
                "category": item["category"],
                "error": item["error"],
            }
            for item in failed_tools
        ],
        "attention": list(getattr(result, "needs_attention", []) or []),
    }


def build_record(
    spec: ScenarioSpec,
    *,
    result: Any,
    engine: TimedEngine,
    wall_ms: float,
    hardware: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    """Turn one pipeline result into the benchmark's common record."""
    evidence = dict(getattr(result, "evidence", {}) or {})
    orchestration = getattr(result, "orchestration", None)
    plan = getattr(orchestration, "plan", None)
    stages = dict(evidence.get("stages", {}) or {})
    coordinator_timings = dict(getattr(orchestration, "timings", {}) or {})
    verification = dict(evidence.get("verification", {}) or {})
    memory = dict(evidence.get("memory", {}) or {})
    retrieval = dict(memory.get("retrieval", {}) or {})
    write = dict(memory.get("write", {}) or {})
    tool_metrics = _tool_metrics(orchestration) if orchestration is not None else {}
    call_totals = engine.totals()

    by_role = call_totals.get("by_role_ms", {})
    steps_ms = float(coordinator_timings.get("steps_ms", 0.0) or 0.0)
    step_inference = float(by_role.get("step", 0.0) or 0.0)
    tool_ms = float(tool_metrics.get("tool_ms", 0.0) or 0.0)
    unaccounted = max(0.0, steps_ms - step_inference - tool_ms)
    routing = dict(evidence.get("routing", {}) or {})
    latency = {
        "model_load_ms": (hardware or {}).get("model_load_ms"),
        "ttft_ms": (hardware or {}).get("ttft_ms"),
        "understand_ms": stages.get("understand_ms"),
        "route_ms": stages.get("route_ms"),
        "routing_probe_ms": routing.get("probe_ms"),
        "planning_ms": coordinator_timings.get("plan_ms"),
        "step_inference_ms": round(step_inference, 3),
        "tool_ms": round(tool_ms, 3),
        "verification_ms": (
            round(float(tool_metrics.get("verification_ms", 0.0) or 0.0), 3)
            if tool_metrics
            else None
        ),
        "synthesis_ms": coordinator_timings.get("synthesis_ms"),
        "memory_retrieval_ms": retrieval.get("retrieval_ms"),
        "remember_ms": stages.get("remember_ms"),
        "pipeline_ms": stages.get("total_ms"),
        "steps_ms": coordinator_timings.get("steps_ms"),
        "unaccounted_step_ms": round(unaccounted, 3),
        "total_wall_ms": round(float(wall_ms), 3),
        "engine_calls": call_totals.get("calls", 0),
        "note": (
            "model_load_ms/ttft_ms come from a separate loopback probe; the "
            "pipeline uses non-streaming generate, so per-call TTFT is not "
            "measured. step_inference_ms is summed from TimedEngine generate "
            "calls; unaccounted_step_ms is coordinator scheduling and prompt "
            "assembly."
        ),
    }

    inference = {
        "calls": call_totals.get("calls", 0),
        "by_role_ms": dict(by_role),
        "detail": [dict(call) for call in engine.calls],
    }

    plan_grade = grade_plan(
        plan,
        expected_min_steps=spec.expected_min_steps,
        require_dependencies=spec.require_dependencies,
        known_agents=("jarvis", "native_react"),
    )
    answer_grade = grade_answer(str(getattr(result, "answer", "") or ""), spec.rubric)
    steps = list(getattr(orchestration, "steps", []) or []) if orchestration else []
    execution = {
        "ok": bool(getattr(result, "ok", False)),
        "steps_run": len(steps),
        "steps_verified": sum(1 for step in steps if int(getattr(step, "verified", 0) or 0)),
        "steps_failed": sum(
            1
            for step in steps
            if not getattr(step, "ok", False) and not getattr(step, "blocked", False)
        ),
        "step_detail": [
            {
                "index": int(getattr(getattr(step, "step", None), "index", -1)),
                "goal": str(getattr(getattr(step, "step", None), "goal", "") or ""),
                "agent": str(getattr(step, "agent", "") or ""),
                "ok": bool(getattr(step, "ok", False)),
                "verified": int(getattr(step, "verified", 0) or 0),
                "failed": int(getattr(step, "failed", 0) or 0),
                "unverified": int(getattr(step, "unverified", 0) or 0),
                "routing": dict(getattr(step, "routing", {}) or {}) or None,
                # Why a step did not simply complete: the recovery block says
                # whether it was retried, reassigned or escalated, and to which
                # model. Reported rather than inferred from the model name.
                "recovery": dict(getattr(step, "recovery", {}) or {}),
                "escalated_from": str(getattr(step, "escalated_from", "") or ""),
                "escalated_to": str(getattr(step, "escalated_to", "") or ""),
                "claimed_tools": list(getattr(step, "claimed_tools", []) or []),
                "abandoned_tool": bool(getattr(step, "abandoned_tool", False)),
                "prior_failure": str(getattr(step, "prior_failure", "") or "")[:200],
                "tool_error": str(getattr(step, "tool_error", "") or "")[:200],
                # Engine-measured cost for the step (Phase 11). Empty when the
                # engine exposes no counters, which is why it is reported
                # rather than assumed present.
                "perf": dict(getattr(step, "perf", {}) or {}),
                "memory": dict(getattr(step, "memory", {}) or {}),
                "content": str(getattr(step, "content", "") or "")[:400],
            }
            for step in steps
        ],
        "blocked_steps": [
            int(getattr(getattr(step, "step", None), "index", -1))
            for step in steps
            if getattr(step, "blocked", False)
        ],
        "parallel_groups": [
            list(group) for group in getattr(orchestration, "parallel_groups", []) or []
        ],
        "step_memory": [
            dict(getattr(step, "memory", {}) or {}) for step in steps
        ],
        "needs_attention": list(getattr(orchestration, "needs_attention", []) or []),
    }
    failed_tools = list(tool_metrics.get("failed", []) or [])
    routed_models = {
        str(call.get("model") or "") for call in engine.calls if call.get("model")
    }
    routed_models.update(
        str((getattr(step, "routing", None) or {}).get("model") or "") for step in steps
    )
    routed_models.discard("")
    record = {
        "contract": BENCHMARK_CONTRACT_ID,
        "scenario": spec.to_dict(),
        "model": {
            "id": str((evidence.get("engine") or {}).get("model", "") or ""),
            "engine": str((evidence.get("engine") or {}).get("id", "") or ""),
            "scripted": bool((evidence.get("engine") or {}).get("scripted", True)),
            "plan_source": str(getattr(result, "plan_source", "") or ""),
            # ``id`` is the configured model; ``used`` is every model that
            # actually served inference or a routed step in this run.
            "used": sorted(routed_models),
        },
        "plan": plan_grade,
        "execution": execution,
        "verification": {
            "ok": verification.get("ok"),
            "verified_tools": verification.get("verified_tools"),
            "failed_tools": verification.get("failed_tools"),
            "unverified_tools": verification.get("unverified_tools"),
            "tool_calls": tool_metrics.get("calls"),
            "failed_calls": failed_tools,
        },
        "recovery": _recovery(orchestration, failed_tools) if orchestration else {
            "failure_observed": False,
            "failure_reported": False,
            "step_retried": False,
            "worked_around_with_another_tool": False,
            "workaround_step_succeeded": False,
            "failure_evidence_preserved": [],
            "attention": [],
        },
        "memory": {
            "available": retrieval.get("available", False),
            "source": retrieval.get("source", "unavailable"),
            "retrieved": retrieval.get("counts", {}),
            "written": bool(write.get("written", False)),
            "refusal": str(write.get("reason", "") or ""),
        },
        "latency": latency,
        "inference": inference,
        "answer": {
            "text": str(getattr(result, "answer", "") or ""),
            "length": len(str(getattr(result, "answer", "") or "")),
            "grade": answer_grade,
        },
        "hardware_probe": dict(hardware or {}),
    }
    if extra:
        record["extra"] = dict(extra)
    return record


def dump_records(path: Any, records: Sequence[Mapping[str, Any]]) -> None:
    """Write records as a stable, human-readable JSON list."""
    from pathlib import Path

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(list(records), indent=2), encoding="utf-8")


def summarize(records: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """One row per scenario, for the report table."""
    rows: List[Dict[str, Any]] = []
    for record in records:
        rows.append(
            {
                "scenario": (record.get("scenario") or {}).get("id"),
                "model": (record.get("model") or {}).get("id"),
                "models_used": ",".join((record.get("model") or {}).get("used") or []),
                "scripted": (record.get("model") or {}).get("scripted"),
                "plan_source": (record.get("model") or {}).get("plan_source"),
                "plan_score": (record.get("plan") or {}).get("score"),
                "ok": (record.get("execution") or {}).get("ok"),
                "verified": (record.get("verification") or {}).get("verified_tools"),
                "failed": (record.get("verification") or {}).get("failed_tools"),
                "answer_score": (record.get("answer") or {}).get("grade", {}).get("score"),
                "total_ms": (record.get("latency") or {}).get("total_wall_ms"),
            }
        )
    return rows


__all__ = [
    "BENCHMARK_CONTRACT_ID",
    "AnswerRubric",
    "ScenarioSpec",
    "TimedEngine",
    "build_record",
    "dump_records",
    "grade_answer",
    "grade_plan",
    "probe_local_model",
    "summarize",
]
