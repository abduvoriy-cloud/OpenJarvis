"""The JARVIS orchestration coordinator.

This is the piece that turns a set of registered specialists into one assistant.
One user goal goes in; a validated plan comes out; each step is routed to a
specialist agent *and* to the model that actually fits the step; results are
verified against tool receipts; failed steps get one bounded recovery attempt;
the coordinator then synthesises one honest answer.

Everything is grounded in state that already exists in JARVIS:

* specialists come from ``AgentRegistry`` (no private agent list),
* models come from the live engine plus :mod:`openjarvis.orchestration.capabilities`,
* verification comes from tool receipts minted by the tool executor,
* permissions come from the shared capability policy handed to every agent.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from contextvars import copy_context
from dataclasses import dataclass, field
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from openjarvis.core.execution import (
    blocked_receipt,
    current_operation_context,
    new_task_id,
    operation_context,
    record_receipt,
)
from openjarvis.core.failures import (
    CATEGORIES,
    CATEGORY_PERMISSION_DENIED,
    CATEGORY_RESOURCE_EXHAUSTED,
    CATEGORY_TIMEOUT,
    Failure,
    classify_failure,
    retry_can_duplicate_effect,
)
from openjarvis.core.failures import (
    correlation_id as make_correlation_id,
)
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import (
    Conversation,
    Message,
    Role,
    VerificationStatus,
)
from openjarvis.core.verification import resolve_tool_result_verification
from openjarvis.learning.routing.selection import filter_fast_lane_candidates
from openjarvis.orchestration.capabilities import (
    _engine_base_url,
    available_models,
    is_local_engine,
)
from openjarvis.orchestration.consistency import (
    arithmetic_evidence,
    check_synthesis,
    check_verification_claims,
    format_number,
    numbers_in,
    verified_numeric_outputs,
)
from openjarvis.orchestration.durable import (
    plan_from_run,
    plan_graph,
    restore_step_outcome,
    serialize_outcome_metadata,
    serialize_tool_result,
    step_node_id,
)
from openjarvis.orchestration.permissions import PermissionEnforcer
from openjarvis.orchestration.planner import Plan, PlanStep, TaskPlanner
from openjarvis.orchestration.relevance import (
    assess_sources,
    attach_claims,
    filter_irrelevant_sources,
)
from openjarvis.orchestration.research import check_research
from openjarvis.orchestration.residency import (
    ResidencyProbe,
    costs_from,
)
from openjarvis.orchestration.router import (
    ModelRouter,
    RoutingDecision,
    TaskRequirements,
)
from openjarvis.workflow.state import (
    RUN_BLOCKED,
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_INTERRUPTED,
    RUN_NEEDS_REVIEW,
    RUN_PENDING,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    STEP_BLOCKED,
    STEP_CANCELLED,
    STEP_FAILED,
    STEP_NEEDS_REVIEW,
    STEP_SUCCEEDED,
    STEP_VERIFICATION_FAILED,
    WorkflowResumeBlockedError,
    WorkflowRunBusyError,
    WorkflowRunStore,
    WorkflowStateError,
)

logger = logging.getLogger(__name__)

#: Specialists that must never be picked to execute a coordinator step:
#: they either wrap other agents or need infrastructure we do not inject here.
_NON_DELEGABLE_AGENTS = frozenset(
    {
        "jarvis",
        "orchestrator",
        "manager",
        "scheduler",
        "monitor_operative",
        "baseline_cloud",
    }
)

#: Step kind -> the model requirements it implies.
#:
#: ``code`` carries a capability floor because the floor was measured, not
#: assumed. On the reference laptop the same inspect-fix-verify goal was run
#: through both local models: the 2B left ``return a - b`` on disk untouched and
#: claimed it had recovered the file "without using a tool" (verification marked
#: the run ``ok=False``), while the 9B produced ``return a + b`` and the file
#: imported with ``add(2, 3) == 5``. The floor is set just above the model that
#: failed rather than at the one that passed, so a future mid-size model is
#: judged on its own results instead of being excluded by a number copied from
#: today's hardware.
_KIND_REQUIREMENTS: Mapping[str, TaskRequirements] = {
    "general": TaskRequirements(),
    "research": TaskRequirements(needs_tools=True, min_context=8192),
    "code": TaskRequirements(needs_tools=True, prefer="quality", min_parameters_b=3.0),
    "write": TaskRequirements(),
    "verify": TaskRequirements(needs_tools=True),
}


def _delegable(key: str) -> Tuple[bool, str]:
    """Ask an agent class whether it can serve an orchestrated step here.

    Defensive on purpose: ``is_delegable`` is optional on the base class, a
    third-party class may not inherit it, and a probe that raises must not take
    the whole orchestration down. An agent that cannot be interrogated is
    treated as unavailable, because the safe reading of "unknown" is "do not
    promise the user this step".
    """
    try:
        agent_cls = AgentRegistry.get(key)
    except Exception:  # noqa: BLE001 - registry lookups must not break planning
        return False, "not registered"
    probe = getattr(agent_cls, "is_delegable", None)
    if not callable(probe):
        return True, ""
    try:
        result = probe()
    except Exception as exc:  # noqa: BLE001 - a broken probe is a "no"
        logger.debug("is_delegable() failed for %s: %s", key, exc)
        return False, f"availability probe failed: {exc}"
    if isinstance(result, tuple) and len(result) == 2:
        return bool(result[0]), str(result[1] or "")
    return bool(result), ""


@contextmanager
def _capture_step_usage() -> Iterator[List[Dict[str, Any]]]:
    """Collect per-call engine usage for one step, if the engine supports it."""
    try:
        from openjarvis.engine.ollama import capture_usage
    except Exception:  # noqa: BLE001 - a non-Ollama engine simply has no counters
        yield []
        return
    with capture_usage() as sink:
        yield sink


#: Tool references in a step goal: either backticked, or introduced by "with" /
#: "using" / "via" / "tool" / "call". Tool names live in this snake_case shape
#: (``http_request``, ``browser_navigate``), and the shape alone is too common
#: (``read_only``) to treat every occurrence as a tool reference.
_TOOL_NAME_PATTERNS = (
    re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`"),
    re.compile(
        r"(?:with|using|via|tool|call)\s+([a-z][a-z0-9]*(?:_[a-z0-9]+)+)",
        re.IGNORECASE,
    ),
)

#: A step that exists to handle an earlier step's failure: "the alternative",
#: "a fallback", "otherwise", "if it is unreachable". The planner is told to
#: leave such a step independent, but measured live a 2B planner still wrote
#: ``depends_on: [1]`` for it - which makes a failed primary block the very step
#: that was supposed to replace it.
_FALLBACK_MARKERS = re.compile(
    r"\b(?:alternative|fallback|otherwise|instead)\b"
    r"|\bin case\b[^.]{0,80}\b(?:fail|fails|failed|unreachable|unavailable)\b"
    r"|\bif\s+(?:it|that|the (?:first|primary)|step\s+\d+)\s+(?:is\s+|was\s+)?"
    r"(?:unreachable|unavailable|fails?|failed|broken|down)\b",
    re.IGNORECASE,
)

#: Opt out of the "stay on the configured model" default.
#: ``JARVIS_ROUTING_PIN_CONFIGURED_MODEL=0`` restores capability-ranked routing,
#: which prefers the bigger model and pays a reload for it.
_PIN_ENV = "JARVIS_ROUTING_PIN_CONFIGURED_MODEL"


def pin_configured_model_default(default: bool = True) -> bool:
    """Whether a run should stay on the configured model when it can.

    A public accessor on purpose: the setting is read once at the point a
    request builds its coordinator, not inside every constructor, so a test that
    builds a coordinator directly is unaffected by the developer's environment.
    """
    raw = os.environ.get(_PIN_ENV)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _unavailable_tool_note(text: str, available: Sequence[str]) -> str:
    """Tell the executor when a step names a tool this run cannot call.

    Measured live: a plan step said "Open ... with http_request" while the run
    only offered browser tools. The 9B substituted a real tool and passed; the
    2B called a tool literally named ``None`` and the step produced an
    unverified answer. Naming the real tools in the step instruction costs one
    sentence and removes the guess, so a small model is not asked to infer that
    the tool it was told to use does not exist.

    Returns ``""`` when nothing is missing, which is the common case: the plan's
    own tool name is usually the one the run provides.
    """
    if not available:
        return ""
    known = set(available)
    named: set[str] = set()
    for pattern in _TOOL_NAME_PATTERNS:
        named.update(match.group(1).lower() for match in pattern.finditer(text or ""))
    missing = sorted(name for name in named if name not in known)
    if not missing:
        return ""
    return (
        "\n\nTool note: this step names "
        + ", ".join(f"`{name}`" for name in missing)
        + ", which are not available to you in this run. The tools you can "
        "actually call are: "
        + ", ".join(available)
        + ". Use exactly one of those names, with its arguments as a JSON "
        "object; do not invent a tool name."
    )


def _record_step_usage(
    outcome: StepOutcome, records: Sequence[Mapping[str, Any]]
) -> None:
    """Turn one step's engine counters into a reload time and a decode rate.

    A step can make several calls (ReAct turns). The reload figure is the
    slowest single load, because a reload happens at most once per call and the
    step's wall time already contains all of them; the decode rate is weighted
    by generated tokens so a one-token call cannot dominate the average.
    """
    if not records:
        return
    loads = [float(record.get("load_ms") or 0.0) for record in records]
    tokens = sum(int(record.get("completion_tokens") or 0) for record in records)
    prompt_tokens = sum(int(record.get("prompt_tokens") or 0) for record in records)
    decode_ms = sum(float(record.get("decode_ms") or 0.0) for record in records)
    outcome.perf["load_ms"] = round(max(loads), 3)
    if tokens > 0 and decode_ms > 0:
        outcome.perf["decode_ms_per_token"] = round(decode_ms / tokens, 4)
    # Prefill and total are summed across calls: unlike a reload (which happens
    # at most once per call), every call pays its own prefill.
    outcome.perf["prefill_ms"] = round(
        sum(float(record.get("prefill_ms") or 0.0) for record in records), 3
    )
    outcome.perf["total_ms"] = round(
        sum(float(record.get("total_ms") or 0.0) for record in records), 3
    )
    outcome.perf["calls"] = float(len(records))
    outcome.perf["prompt_tokens"] = float(prompt_tokens)
    outcome.perf["completion_tokens"] = float(tokens)


def requirements_for_step(step: PlanStep) -> TaskRequirements:
    base = _KIND_REQUIREMENTS.get(step.kind, TaskRequirements())
    return TaskRequirements(
        needs_tools=False,  # specialists add their own tools; don't force it here
        needs_vision=base.needs_vision,
        min_context=base.min_context,
        min_parameters_b=base.min_parameters_b,
        allow_cloud=False,
        prefer="quality" if step.kind in {"code", "research"} else "speed",
    )


def _prepare_vision_history(
    engine: Any,
    engine_key: str,
    goal: str,
    history: Sequence[Message],
    images: Sequence[Any] = (),
) -> tuple[tuple[Any, ...], tuple[Message, ...]]:
    """Validate attached images, require local Vision, and preserve them in history."""
    from openjarvis.vision.inputs import ImageInput, VisionRequest
    from openjarvis.vision.provider import LocalEngineVisionProvider

    normalized_history: List[Message] = []
    collected: List[ImageInput] = []
    known: set[str] = set()

    def add(image: ImageInput) -> None:
        if image.data_base64 not in known:
            known.add(image.data_base64)
            collected.append(image)

    for image in images or ():
        if not isinstance(image, ImageInput):
            raise ValueError("images must be validated ImageInput values")
        add(ImageInput.from_base64(image.data_base64, source_name=image.source_name))

    history_image_data: set[str] = set()
    for message in history:
        encoded_images = list(getattr(message, "images", None) or ())
        if not encoded_images:
            normalized_history.append(message)
            continue
        validated = [ImageInput.from_base64(value) for value in encoded_images]
        for image in validated:
            add(image)
            history_image_data.add(image.data_base64)
        normalized_history.append(
            Message(
                role=message.role,
                content=message.content,
                name=message.name,
                tool_calls=message.tool_calls,
                tool_call_id=message.tool_call_id,
                metadata=dict(message.metadata or {}),
                images=[image.data_base64 for image in validated],
            )
        )

    if not collected:
        return (), tuple(normalized_history)

    validated_request = VisionRequest(prompt=goal, images=collected)
    vision = LocalEngineVisionProvider(engine, engine_key=engine_key)
    vision.select_model()

    missing = [
        image for image in validated_request.images
        if image.data_base64 not in history_image_data
    ]
    if missing:
        normalized_history.append(
            Message(
                role=Role.USER,
                content="[Image attached to this request.]",
                metadata={"vision_input": True},
                images=[image.data_base64 for image in missing],
            )
        )
    return tuple(validated_request.images), tuple(normalized_history)


@dataclass(slots=True)
class StepOutcome:
    """What actually happened for one plan step."""

    step: PlanStep
    agent: str
    model_id: str = ""
    #: Provider-reported identities from inference calls made by this step.
    #: Empty means the adapter did not report an identity.
    actual_models: List[str] = field(default_factory=list)
    vision_inference_succeeded: bool = False
    content: str = ""
    verified: int = 0
    failed: int = 0
    unverified: int = 0
    recovered: bool = False
    error: str = ""
    #: Why a tool call failed, when one did. Kept apart from ``error`` (which
    #: means the agent raised) so recovery advice can name the real problem.
    tool_error: str = ""
    #: True when an earlier step this one depended on did not succeed, so this
    #: step was never attempted. Distinguishing "blocked" from "failed" matters:
    #: a blocked step produced no work, and must not be reported as a failure of
    #: its own agent.
    blocked: bool = False
    #: True when the run was cancelled before this step could start. Kept apart
    #: from ``blocked`` (a dependency failure) so cancellation is never blamed
    #: on an earlier step or on the agent.
    cancelled: bool = False
    #: The specialist that was tried and replaced, when the coordinator reassigned
    #: this step to a different agent after a failure.
    reassigned_from: str = ""
    #: Why an *earlier* attempt of this step failed, kept when a later attempt
    #: succeeds. Recovery used to replace the outcome outright, so the reason the
    #: first attempt broke vanished from every surface even though it is the most
    #: useful thing to know about the step.
    prior_failure: str = ""
    #: True when an earlier attempt tried a tool and the attempt that eventually
    #: succeeded used none. That is a recovery by *abandoning* the tool, so the
    #: result is unverified prose - it must not read like a repaired tool call.
    abandoned_tool: bool = False
    #: Tool names this step's prose says it used, when no call to them succeeded.
    #: Measured live: a step answered "has been completed using the calculator:"
    #: with zero tool results. The metadata graded it ``none`` honestly, but the
    #: text the user reads claimed the work was done. Recorded so the answer and
    #: the X-Ray can say what actually happened.
    claimed_tools: List[str] = field(default_factory=list)
    #: The weaker model this step was escalated *away* from, when it claimed a
    #: tool call it never made and a stronger local model redid the work.
    escalated_from: str = ""
    #: The stronger model that was tried when escalation did not repair the step.
    #: Kept separate so "we already tried the bigger model" is a recorded fact.
    escalated_to: str = ""
    #: Numeric outputs a trusted verifier confirmed for this step. A dependent
    #: step is given these as facts, not a transcript, so "double the previous
    #: result" doubles the result instead of whatever the last sentence said.
    verified_values: List[float] = field(default_factory=list)
    #: What shared memory contributed to this step. Counts only, never content.
    memory: Dict[str, Any] = field(default_factory=dict)
    routing: Optional[Dict[str, Any]] = None
    usage: Dict[str, int] = field(default_factory=dict)
    #: Engine-measured cost for this step: slowest reload and the decode rate.
    #: Kept apart from ``usage`` (integer token counts) so nothing that sums
    #: tokens has to know about floats. Routing reads this back through
    #: ``ModelHealthRegistry``, which is how a reload stops being invisible.
    perf: Dict[str, float] = field(default_factory=dict)
    #: Raw ``ToolResult`` objects from this step. Carried so the server can
    #: serialize real receipts; never emitted through ``to_dict``.
    tool_results: List[Any] = field(default_factory=list)
    #: Classified failure for this step, when it has one.  A dict rather than a
    #: ``Failure`` so it crosses the same plain-data boundary as every other
    #: step field; ``classify_failure`` is the only producer.
    failure: Dict[str, Any] = field(default_factory=dict)
    #: How the step was recovered, or why it was not retried.  Preserves the
    #: initial failure even when a later attempt succeeded.
    recovery: Dict[str, Any] = field(default_factory=dict)
    #: Stable ``task/stepN`` identity.  Receipts join by task; this joins the
    #: step in a log line to the operation the user is asking about.
    correlation_id: str = ""
    #: Wall-clock time this step occupied, including retries and reassignment.
    #: Measured so "the slow part is X" is a number rather than a guess.
    duration_ms: float = 0.0
    #: Dependencies that were relaxed so this step could run after they failed.
    #: Only ever set for a step that exists to handle that failure (a fallback
    #: or alternative). Recorded so a run that took a backup path says so
    #: instead of looking identical to a normal run.
    relaxed_dependencies: List[int] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (
            not self.error
            and not self.blocked
            and not self.cancelled
            and self.failed == 0
        )

    @property
    def provides_a_result(self) -> bool:
        """Whether a dependent step may build on this outcome.

        ``ok`` answers "did this step break on its own?", which a dropped tool
        does not set: the agent returned prose, not an error. A *dependent*
        step needs a value, though, and recovered-by-abandoning-the-tool prose
        is not one. Measured live: a two-step plan ignored the failed
        calculator step, treated its prose as the input, and ran anyway,
        producing an answer built on work that never happened.
        """
        return self.ok and not self.abandoned_tool

    def to_dict(self) -> dict:
        return {
            "step": self.step.to_dict(),
            "agent": self.agent,
            "model": self.model_id,
            "actual_models": list(self.actual_models),
            "vision_inference_succeeded": self.vision_inference_succeeded,
            "verified_tools": self.verified,
            "failed_tools": self.failed,
            "unverified_tools": self.unverified,
            "recovered": self.recovered,
            "blocked": self.blocked,
            "cancelled": self.cancelled,
            "reassigned_from": self.reassigned_from,
            "prior_failure": self.prior_failure,
            "abandoned_tool": self.abandoned_tool,
            "escalated_from": self.escalated_from,
            "escalated_to": self.escalated_to,
            "relaxed_dependencies": list(self.relaxed_dependencies),
            "claimed_tools": list(self.claimed_tools),
            "memory": dict(self.memory),
            "error": self.error,
            "tool_error": self.tool_error,
            "failure": dict(self.failure),
            "recovery": dict(self.recovery),
            "correlation_id": self.correlation_id,
            "routing": self.routing,
            "content": self.content,
            "duration_ms": self.duration_ms,
            # Engine-measured cost for this step (reload, prefill, decode rate).
            # Floats, kept apart from the integer token counts. Empty when the
            # engine exposes no counters.
            "perf": dict(self.perf),
        }


@dataclass(slots=True)
class OrchestrationResult:
    """The full record of one orchestrated run."""

    goal: str
    plan: Plan
    steps: List[StepOutcome] = field(default_factory=list)
    answer: str = ""
    needs_attention: List[str] = field(default_factory=list)
    usage: Dict[str, int] = field(default_factory=dict)
    #: Step indexes the scheduler actually ran concurrently, as groups. Recorded
    #: so "it ran in parallel" is a measured claim, not a design intention.
    parallel_groups: List[List[int]] = field(default_factory=list)
    #: Real contradictions between steps (two steps that reported different
    #: content for the same artifact). Never silently synthesised away.
    conflicts: List[str] = field(default_factory=list)
    #: Registered agents the planner was *not* offered, mapped to the reason.
    #: Recorded so "why could JARVIS not do that?" has an answer.
    unavailable_agents: Dict[str, str] = field(default_factory=dict)
    #: Whether the synthesised answer agrees with the verified tool values.
    #: Empty when the run had nothing arithmetic to compare. Never a substitute
    #: for the tool-call grade: a run can be fully verified and still be
    #: inconsistent, which is exactly the failure E3 measured.
    synthesis: Dict[str, Any] = field(default_factory=dict)
    #: What the run actually retrieved versus what a search engine only
    #: mentioned, plus any answer citation that was never fetched.
    research: Dict[str, Any] = field(default_factory=dict)
    #: Is each source about the question, and does each claim in the answer
    #: have a retrieved passage behind it? Includes the sources withheld from
    #: synthesis because they mention none of the question's terms.
    research_quality: Dict[str, Any] = field(default_factory=dict)
    #: Whether the answer's wording about independent verification matches the
    #: receipts the run actually has. A claim of verification with no verified
    #: tool call is reported and a machine note is appended to the answer.
    verification_claims: Dict[str, Any] = field(default_factory=dict)
    #: Identity of this run. Tool receipts minted while it executes carry this
    #: as ``parent_task_id``, so the CLI/HTTP surface can join receipts to the
    #: answer that produced them without trusting the answer's prose.
    task_id: str = ""
    #: Durable workflow run id when this run was checkpointed, else empty.
    run_id: str = ""
    #: Project scope the run was requested in, when one was resolved.
    project: str = ""
    #: Wall-clock breakdown of the run, in milliseconds. Four numbers, measured
    #: with ``perf_counter``: planning, step execution, synthesis/assessment, and
    #: the whole run. The remainder is coordinator bookkeeping, which the total
    #: makes visible instead of attributing it to a stage.
    timings: Dict[str, float] = field(default_factory=dict)
    #: Candidate filtering actually applied by the model-health registry for
    #: this run: which models were dropped as recently unavailable, and whether
    #: the filter was overruled so the only candidate still got a chance.
    model_health: Dict[str, Any] = field(default_factory=dict)
    #: Provider-reported identity for the user-facing generated answer, when
    #: the answer came from one inference rather than composed step output.
    response_model: str = ""
    response_model_source: str = "unreported"

    @property
    def ok(self) -> bool:
        return not self.needs_attention

    def to_dict(self) -> dict:
        return {
            "goal": self.goal,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "project": self.project,
            "plan": self.plan.to_dict(),
            "steps": [step.to_dict() for step in self.steps],
            "answer": self.answer,
            "needs_attention": list(self.needs_attention),
            "usage": dict(self.usage),
            "parallel_groups": [list(group) for group in self.parallel_groups],
            "conflicts": list(self.conflicts),
            "unavailable_agents": dict(self.unavailable_agents),
            "synthesis": dict(self.synthesis),
            "research": dict(self.research),
            "research_quality": dict(self.research_quality),
            "verification_claims": dict(self.verification_claims),
            "timings": dict(self.timings),
            "model_health": dict(self.model_health),
            "response_model": self.response_model,
            "response_model_source": self.response_model_source,
        }


def _tool_counts(
    result: Any, *, evidence_free: Sequence[str] = ()
) -> Tuple[int, int, int]:
    """Count verified / failed / unverified tool results.

    Three distinct facts, deliberately not collapsed:

    * **failed** - the call did not succeed (unknown tool, denied, error), or a
      trusted verifier checked it and disagreed. An attempt that never worked is
      a failure, not an absence of evidence; calling it "unverified" told the
      user a tool ran when nothing did.
    * **verified** - it succeeded *and* a receipt attests an independent check.
    * **unverified** - it succeeded but no trusted verifier ran. Honest success
      without proof.

    ``evidence_free`` names tools whose output cannot attest anything (a
    scratchpad that echoes its own input). Their *successful* calls are skipped
    rather than counted as unverified, because there is nothing a verifier could
    check. Measured live: a verified calculator result plus one ``think`` call
    graded the whole run ``unverified``. A failed call to such a tool still
    counts as failed - the failure is real even when the tool is a no-op.
    """
    skip = {name for name in evidence_free if isinstance(name, str) and name}
    verified = failed = unverified = 0
    for tool_result in getattr(result, "tool_results", None) or []:
        # Resolve against the executor-minted receipt. Counting a result
        # "verified" because it merely carries a non-None receipt object let a
        # hand-built ToolResult (or a plugin) forge provenance.
        status = resolve_tool_result_verification(tool_result).status
        if getattr(tool_result, "success", None) is not True:
            failed += 1
            continue
        if getattr(tool_result, "tool_name", "") in skip:
            continue
        if status == VerificationStatus.VERIFICATION_FAILED:
            failed += 1
            continue
        if status == VerificationStatus.VERIFIED:
            verified += 1
        else:
            unverified += 1
    return verified, failed, unverified


def _failed_tool_name(outcome: "StepOutcome") -> str:
    for tool_result in getattr(outcome, "tool_results", None) or []:
        broken = getattr(tool_result, "success", None) is not True
        if not broken:
            try:
                broken = (
                    resolve_tool_result_verification(tool_result).status
                    == VerificationStatus.VERIFICATION_FAILED
                )
            except Exception:
                broken = False
        if broken:
            name = getattr(tool_result, "tool_name", "")
            if isinstance(name, str) and name:
                return name
    return ""


#: The stock text an agent returns when it exhausts its turn budget.
_MAX_TURNS_PLACEHOLDER = "Maximum turns reached without a final answer."


def _tool_evidence_summary(tool_results: Sequence[Any]) -> str:
    """What a step's *successful* tool calls actually returned.

    A step that runs out of turns has done real work: measured live, an L2 step
    made three verified browser calls that read "42 megawatts" and then returned
    the stock "Maximum turns reached without a final answer." The synthesiser
    only sees step content, so it reported the page as unread and the answer
    dropped a verified reading. Quoting the tool results keeps the record honest
    -- the step has no final answer, but it does have evidence.
    """
    parts: List[str] = []
    for tool_result in tool_results or []:
        if getattr(tool_result, "success", None) is not True:
            continue
        text = " ".join(str(getattr(tool_result, "content", "") or "").split())
        if text:
            parts.append(text[:600])
    return " ".join(parts)


#: Refusal reasons where a person decided against the action.
_HUMAN_REFUSALS = frozenset({"denied", "declined", "refused", "rejected"})


def _human_refusal(outcome: "StepOutcome") -> str:
    """The tool call a person explicitly declined, if any.

    A confirmation refusal is a decision, not a transient error. Retrying the
    step afterwards asks the same person the same question again and, if they
    are not watching, may run something else in place of the action they
    stopped. Read from the tool result's own metadata rather than from prose, so
    it holds whatever words the tool happens to use.
    """
    for tool_result in getattr(outcome, "tool_results", None) or []:
        if getattr(tool_result, "success", None) is True:
            continue
        metadata = getattr(tool_result, "metadata", None) or {}
        if not isinstance(metadata, Mapping):
            continue
        refusal = metadata.get("refusal")
        if isinstance(refusal, str) and refusal.strip().lower() in _HUMAN_REFUSALS:
            name = _display_tool_name(getattr(tool_result, "tool_name", ""))
            return f"{name} was declined by the user"
    return ""


def _declared_failure_category(outcome: "StepOutcome") -> str:
    """The failing tool's own ``failure_category``, when it declared a known one.

    A tool knows *why* it failed better than the error text does. Measured live:
    ``browser_navigate`` returned "No URL provided." with
    ``failure_category: invalid_input``, but the text matched no invalid-input
    phrase, so the call classified as a generic tool error on a writing tool,
    the retry gate refused to retry, and the step ended unverified. The call had
    provably not navigated anywhere, so it was always safe to retry.

    Only our own tools' metadata is read, and the value must be a category this
    module knows; anything else is ignored rather than trusted.
    """
    for tool_result in getattr(outcome, "tool_results", None) or []:
        if getattr(tool_result, "success", None) is True:
            continue
        metadata = getattr(tool_result, "metadata", None) or {}
        if not isinstance(metadata, Mapping):
            continue
        declared = metadata.get("failure_category")
        if isinstance(declared, str) and declared in CATEGORIES:
            return declared
    return ""


def _is_resource_admission_error(exc: BaseException) -> bool:
    """True when an exception came from resource admission, not agent work."""
    return type(exc).__name__ in {"ResourceExhausted", "ResourceBusy"}


def _resolve_resource_manager(value: Any) -> Any:
    """Return an injected manager, the process manager, or None when disabled."""
    if value is False:
        return None
    if value is not None:
        return value
    try:
        from openjarvis.system.resource_manager import get_resource_manager

        return get_resource_manager()
    except Exception as exc:  # noqa: BLE001 - resource bounds are best effort
        logger.debug("resource manager unavailable for coordinator: %s", exc)
        return None


def _verification_failed(outcome: "StepOutcome") -> bool:
    """True when a trusted verifier checked an effect and disagreed.

    Distinguished from a tool that never succeeded by resolving each result
    through the same deny-by-default resolver the display surfaces use. The
    step's ``tool_error`` text cannot make this distinction: it is set for
    both cases on purpose.
    """
    for tool_result in getattr(outcome, "tool_results", None) or []:
        try:
            status = resolve_tool_result_verification(tool_result).status
        except Exception:
            continue
        if status == VerificationStatus.VERIFICATION_FAILED:
            return True
    return False


def _failure_for_outcome(
    outcome: "StepOutcome", *, verification_failed: bool = False
) -> Optional[Failure]:
    """Classify a step's failure without trusting any caller-supplied proof."""
    if not (outcome.error or outcome.tool_error or outcome.failed or outcome.blocked):
        return None
    blocked = outcome.blocked
    hint = ""
    if blocked and outcome.error.lower().startswith("permission denied"):
        # A refused step never ran, but the reason is permission, not a broken
        # dependency; the hint keeps the actionable message correct.
        blocked = False
        hint = CATEGORY_PERMISSION_DENIED
    elif blocked and outcome.error.lower().startswith("resource exhausted"):
        # Admission refusal is also "never ran", but the category is resource
        # exhaustion so callers can distinguish capacity from a broken plan.
        blocked = False
        hint = CATEGORY_RESOURCE_EXHAUSTED
    if not hint:
        # The tool declared why it failed; that outranks guessing from prose and
        # decides whether a corrective retry could duplicate an effect.
        hint = _declared_failure_category(outcome)
    verification = "verification_failed" if verification_failed else ""
    return classify_failure(
        error=outcome.tool_error or outcome.error,
        tool_name=_failed_tool_name(outcome),
        execution_status="failed",
        verification_status=verification,
        blocked=blocked,
        category_hint=hint,
        correlation=outcome.correlation_id,
    )


def _annotate_failure(
    outcome: "StepOutcome", *, verification_failed: bool = False
) -> "StepOutcome":
    failure = _failure_for_outcome(outcome, verification_failed=verification_failed)
    outcome.failure = failure.to_dict() if failure is not None else {}
    return outcome


#: Words that make a step a *new* arithmetic operation on an input. Used to
#: tell a dependent "double it" step (one calculation, then stop) from a
#: research step with a numeric fact in scope (which may need several calls).
_ARITHMETIC_WORDS = re.compile(
    r"\b(?:double|doubling|triple|tripling|quadruple|halve|halving|half|"
    r"multiply|multiplied|multiplying|times|product|add|adding|"
    r"subtract|subtracting|divide|dividing|quotient|plus|minus)\b",
    re.IGNORECASE,
)
_ARITHMETIC_EXPRESSION = re.compile(r"\d\s*[+\-*/x×·÷]\s*\d", re.IGNORECASE)
#: An arithmetic *word* alone is not enough: "add a section to the summary" is
#: prose, not a calculation. The step must also refer to a quantity - a digit, or
#: one of the words a dependent step uses for the value it was given.
_QUANTITY_WORDS = re.compile(
    r"\b(?:result|answer|value|number|total|sum|product|previous|above|that|it)\b",
    re.IGNORECASE,
)
_DIGIT = re.compile(r"\d")


def _looks_arithmetic(text: Any) -> bool:
    """True when *text* asks for a new arithmetic operation on a quantity."""
    if not isinstance(text, str) or not text:
        return False
    if _ARITHMETIC_EXPRESSION.search(text):
        return True
    if not _ARITHMETIC_WORDS.search(text):
        return False
    return bool(_DIGIT.search(text) or _QUANTITY_WORDS.search(text))


def _display_tool_name(raw: Any) -> str:
    """Return a short, printable name for a tool call.

    A 2B model sometimes emits its whole reasoning trace as the action *name*,
    so ``tool_name`` can be hundreds of characters of prose with backticks and
    newlines in it. Echoing that verbatim produced a wall of text in the retry
    note and the UI. A name that cannot plausibly be a tool name is reported as
    such, which is both shorter and more accurate than quoting it.
    """
    name = str(raw or "").strip()
    if not name:
        return "tool"
    plausible = (
        len(name) <= 64
        and "\n" not in name
        and not any(ch.isspace() for ch in name.strip())
    )
    if plausible:
        return name
    return f"'{name[:40].strip()}...' (not a valid tool name)"


def _first_failure_reason(result: Any) -> str:
    """Return a short, model-facing reason for the first failed tool call.

    The tool executor already explains itself ("Unknown tool: ...", "Access
    denied: ..."). Dropping that text left the coordinator guessing, so the
    retry note blamed verification for what was really a bad tool call.
    """
    for tool_result in getattr(result, "tool_results", None) or []:
        status = resolve_tool_result_verification(tool_result).status
        broken = (
            getattr(tool_result, "success", None) is not True
            or status == VerificationStatus.VERIFICATION_FAILED
        )
        if not broken:
            continue
        name = _display_tool_name(getattr(tool_result, "tool_name", ""))
        detail = " ".join(str(getattr(tool_result, "content", "") or "").split())[:160]
        if status == VerificationStatus.VERIFICATION_FAILED:
            # The call "succeeded" but an independent check disagreed. That is
            # the stronger statement, so it wins over the tool's own message.
            return f"{name} failed independent verification"
        if getattr(tool_result, "success", None) is not True:
            return f"{name}: {detail}" if detail else f"{name} failed"
        return f"{name} failed"
    return ""


class OrchestrationCoordinator:
    """Plan, dispatch, verify and synthesise across specialist agents."""

    def __init__(
        self,
        *,
        engine: Any,
        model: str,
        engine_key: str = "",
        bus: Any = None,
        tools: Sequence[Any] = (),
        capability_policy: Any = None,
        rate_limiter: Any = None,
        max_turns: int = 4,
        max_steps: int = 4,
        self_agent_key: str = "jarvis",
        planner: Optional[TaskPlanner] = None,
        router: Optional[ModelRouter] = None,
        model_health: Any = None,
        memory_provider: Optional[Callable[[str], List[Any]]] = None,
        permission_check: Optional[Callable[[PlanStep], Optional[str]]] = None,
        max_parallel: int = 2,
        prompt_builder: Any = None,
        interactive: bool = False,
        confirm_callback: Any = None,
        enforce_confirmation: Optional[bool] = None,
        residency: Any = None,
        pin_configured_model: bool = True,
        fast_lane_enabled: bool = False,
        state_store: Any = None,
        resource_manager: Any = None,
        resource_timeout_s: Optional[float] = 5.0,
    ) -> None:
        self._engine = engine
        self._model = model
        self._engine_key = engine_key
        self._bus = bus
        self._tools = list(tools)
        self._capability_policy = capability_policy
        self._rate_limiter = rate_limiter
        self._max_turns = max(1, int(max_turns))
        #: Approval channel for consequential tools. A step agent is built here,
        #: so this is the only way the user's consent reaches it; ``None`` keeps
        #: the fail-closed default (a confirmation tool refuses to run).
        self._interactive = bool(interactive)
        self._confirm_callback = confirm_callback
        self._enforce_confirmation = enforce_confirmation
        self._self_agent_key = self_agent_key
        self._planner = planner or TaskPlanner(engine, model, max_steps=max_steps)
        self._router = router or ModelRouter()
        #: Real availability observations (see ``intelligence.model_health``).
        #: ``None`` keeps the previous behaviour exactly: every advertised
        #: candidate is routed to, with no health filtering.
        self._model_health = model_health
        #: What is loaded right now, and what a switch costs. Measured on this
        #: host, a reload is 13-21 s, so a router that cannot see residency picks
        #: a model by swapping it in - the most expensive thing it could do.
        #: Built lazily for local engines only; a scripted or cloud engine gets
        #: ``None`` and routing stays capability-only, exactly as before.
        self._residency = residency
        if self._residency is None and is_local_engine(engine_key):
            base = _engine_base_url(engine)
            if base:
                self._residency = ResidencyProbe(base)
        #: Whether the run stays on the configured model when it can do the
        #: step. See ``_pinned_decision``: on a small GPU a swap is the single
        #: most expensive thing routing can choose.
        self._pin_configured = bool(pin_configured_model)
        # Automatic 2B step routing is opt-in; default stays on the default tier.
        self._fast_lane_enabled = bool(fast_lane_enabled)
        # A residency hint, not a routing decision: the configured model keeps
        # its long keep-alive; a model swapped in for one step releases VRAM
        # sooner. Silently skipped for engines that do not model residency.
        prefer = getattr(engine, "prefer_model", None)
        if callable(prefer):
            try:
                prefer(model)
            except Exception as exc:  # noqa: BLE001 - a hint must never break setup
                logger.debug("engine prefer_model hint failed: %s", exc)
        self._memory_provider = memory_provider
        # Concurrency is capped deliberately: this host has 4 GB of VRAM and a
        # single resident model, so "parallel" means a handful of in-flight
        # requests, not unconstrained fan-out. 1 disables concurrency entirely.
        # The process resource manager can tighten this limit further so the
        # coordinator never schedules more steps than the host can admit.
        self._resource_manager = _resolve_resource_manager(resource_manager)
        self._resource_timeout_s = resource_timeout_s
        parallel = max(1, int(max_parallel))
        policy = getattr(self._resource_manager, "policy", None)
        policy_parallel = getattr(policy, "max_parallel", None)
        if isinstance(policy_parallel, int) and policy_parallel > 0:
            parallel = min(parallel, policy_parallel)
        self._max_parallel = parallel
        self._permission_check = permission_check
        #: One persona for the whole assistant. Every specialist gets the same
        #: SOUL.md / MEMORY.md / USER.md sections the direct chat path injects;
        #: without it the default planning path silently answered as a generic
        #: assistant while `--agent simple` kept the user's persona.
        self._prompt_builder = prompt_builder
        if self._permission_check is None and capability_policy is not None:
            # A configured policy is always enforced at the orchestration
            # boundary too; the executor's per-tool check is not a substitute
            # for refusing to dispatch work to an agent that may not do it.
            self._permission_check = PermissionEnforcer(
                capability_policy,
                orchestration_agent=self_agent_key,
            )
        # Durable orchestration reuses the workflow run store as the checkpoint
        # database. ``None`` preserves the existing in-memory behaviour exactly.
        # Optional per-token callback for the final synthesis answer. Set by
        # streaming callers (``JarvisAgent.run(on_token=...)``); when None the
        # synthesis path is byte-for-byte the previous blocking generate call.
        self._token_callback: Optional[Callable[[str], None]] = None
        self._state_store = state_store
        if state_store is not None:
            from openjarvis.workflow.state import WorkflowRunStore

            if not isinstance(state_store, WorkflowRunStore):
                self._state_store = WorkflowRunStore(state_store)

    # -- discovery ---------------------------------------------------------
    def specialist_keys(self) -> List[str]:
        """Agents the planner may name for a step.

        A registered agent is not automatically a specialist: the planner puts
        the name into a user-visible plan, so offering one that cannot run here
        makes JARVIS promise a step and then fail it. Each class declares its own
        answer through ``is_delegable()`` (see ``BaseAgent``), and the skipped
        ones are logged with the reason so a missing capability is diagnosable
        rather than silent.
        """
        keys: List[str] = []
        seen_classes: set[int] = set()
        for key in AgentRegistry.keys():
            if key in _NON_DELEGABLE_AGENTS or key == self._self_agent_key:
                continue
            delegable, reason = _delegable(key)
            if not delegable:
                logger.debug("Specialist %s not offered: %s", key, reason)
                continue
            # Names are not responsibilities. ``react`` is a backward-compatible
            # alias for ``native_react`` (same class object), and offering both
            # gives the planner two names for one capability. Keep the first,
            # which is the concrete implementation, and drop the alias.
            try:
                identity = id(AgentRegistry.get(key))
            except Exception:  # noqa: BLE001 - a broken lookup is not a duplicate
                identity = 0
            if identity and identity in seen_classes:
                continue
            if identity:
                seen_classes.add(identity)
            keys.append(str(key))
        return keys

    def unavailable_specialists(self) -> Dict[str, str]:
        """Registered agents withheld from the planner, with the reason."""
        skipped: Dict[str, str] = {}
        for key in AgentRegistry.keys():
            if key in _NON_DELEGABLE_AGENTS or key == self._self_agent_key:
                continue
            delegable, reason = _delegable(key)
            if not delegable:
                skipped[str(key)] = reason
        return skipped

    def _default_specialist(self) -> str:
        """The agent used when the plan names none, or names an unusable one.

        Availability is checked here too: preferring ``native_react`` by name is
        only correct if it can actually run, otherwise the default would land on
        exactly the agent ``specialist_keys`` just withheld.
        """
        for key in ("native_react", "react", "simple"):
            if not AgentRegistry.contains(key) or key in _NON_DELEGABLE_AGENTS:
                continue
            if _delegable(key)[0]:
                return key
        keys = self.specialist_keys()
        return keys[0] if keys else ""

    def _agent_class(self, key: str) -> Any:
        if not key or not AgentRegistry.contains(key):
            return None
        return AgentRegistry.get(key)

    def _direct_chat_agent(self) -> str:
        """Return ``"simple"`` when the lightweight chat agent can run here.

        The direct-chat fast path skips the planner model call and the
        tool-description prompt, so it is only offered when a single-turn,
        no-tool specialist is actually registered and delegable. When it is
        not, the normal planner path runs unchanged.
        """
        key = "simple"
        if (
            key in _NON_DELEGABLE_AGENTS
            or key == self._self_agent_key
            or not AgentRegistry.contains(key)
        ):
            return ""
        delegable, _reason = _delegable(key)
        return key if delegable else ""

    def _build_agent(self, key: str, model_id: str) -> Any:
        agent_cls = self._agent_class(key)
        if agent_cls is None:
            raise LookupError(f"agent {key!r} is not registered")
        accepted = set(inspect.signature(agent_cls.__init__).parameters)
        kwargs: Dict[str, Any] = {}
        if "bus" in accepted:
            kwargs["bus"] = self._bus
        if getattr(agent_cls, "accepts_tools", False) and "tools" in accepted:
            kwargs["tools"] = list(self._tools)
        if "max_turns" in accepted:
            kwargs["max_turns"] = self._max_turns
        if "capability_policy" in accepted:
            kwargs["capability_policy"] = self._capability_policy
        if "rate_limiter" in accepted:
            kwargs["rate_limiter"] = self._rate_limiter
        if "agent_id" in accepted:
            kwargs["agent_id"] = key
        if self._prompt_builder is not None and "prompt_builder" in accepted:
            kwargs["prompt_builder"] = self._prompt_builder
        # Forward the approval channel: a consequential tool inside a planned
        # step needs the same consent path as a direct call. Passing ``None``
        # for ``enforce_confirmation`` lets the agent resolve its own default
        # rather than silently widening it here.
        if "interactive" in accepted:
            kwargs["interactive"] = self._interactive
        if "confirm_callback" in accepted:
            kwargs["confirm_callback"] = self._confirm_callback
        if "enforce_confirmation" in accepted:
            kwargs["enforce_confirmation"] = self._enforce_confirmation
        return agent_cls(self._engine, model_id, **kwargs)

    # -- routing -----------------------------------------------------------
    def _model_costs(self, model_ids: Sequence[str]) -> Optional[Dict[str, Any]]:
        """Measured cost per candidate, or ``None`` when evidence is missing."""
        if self._model_health is None:
            return None
        snapshot = None
        if self._residency is not None:
            try:
                snapshot = self._residency.snapshot()
            except Exception as exc:  # noqa: BLE001 - a probe must not block a run
                logger.debug("residency probe failed: %s", exc)
        costs = costs_from(
            model_ids,
            health=self._model_health,
            residency=snapshot,
            engine_key=self._engine_key,
        )
        return costs or None

    def _route(self, step: PlanStep, candidates: Sequence[Any]) -> RoutingDecision:
        requirements = requirements_for_step(step)
        pinned = self._pinned_decision(step, requirements, candidates)
        if pinned is not None:
            return pinned
        routed_candidates = filter_fast_lane_candidates(
            candidates,
            configured_model=self._model,
            enabled=self._fast_lane_enabled,
            # The coordinator routes by capability and may deliberately qualify a
            # step onto the deep tier (e.g. a code floor above the pinned 2B).
            allow_deep=True,
        )
        return self._router.route_from_ids(
            requirements,
            routed_candidates,
            fallback_model=self._model,
            latency_ms=(
                self._model_health.latencies()
                if self._model_health is not None
                else None
            ),
            costs=self._model_costs([str(m.model_id) for m in candidates]),
        )

    def _timeout_fallback(
        self,
        step: PlanStep,
        candidates: Sequence[Any],
        failed_model: str,
    ) -> Optional[Tuple[Any, RoutingDecision]]:
        """Choose another eligible local model after *failed_model* timed out.

        The failed model is excluded so this is a real fallback, not a retry on
        the same candidate. Capability and local-only requirements still apply:
        a timeout never justifies routing to a model that cannot do the step.
        """
        others = [
            model
            for model in candidates
            if str(getattr(model, "model_id", "")) != failed_model
        ]
        if not others:
            return None
        requirements = requirements_for_step(step)
        routed_others = filter_fast_lane_candidates(
            others,
            configured_model=self._model,
            enabled=self._fast_lane_enabled,
            # A timeout is an explicit recovery; the eligible deep model is the
            # honest fallback for a step the small model could not finish.
            allow_deep=True,
        )
        if not routed_others:
            return None
        decision = self._router.route_from_ids(
            requirements,
            routed_others,
            fallback_model="",
            latency_ms=(
                self._model_health.latencies()
                if self._model_health is not None
                else None
            ),
            costs=self._model_costs([str(m.model_id) for m in others]),
        )
        if not decision.ok:
            return None
        chosen = next(
            (
                model
                for model in routed_others
                if str(getattr(model, "model_id", "")) == decision.model_id
            ),
            None,
        )
        if chosen is None:
            return None
        return chosen, decision

    def _pinned_decision(
        self,
        step: PlanStep,
        requirements: TaskRequirements,
        candidates: Sequence[Any],
    ) -> Optional[RoutingDecision]:
        """Keep the run on the model the user configured, when it can do the step.

        Measured on the reference laptop: the plan is written by the configured
        2B model, then a ``quality`` step swaps in a 9B that cannot fit in 4 GB
        of VRAM (13-21 s reload, 6.4 tok/s), and synthesis swaps the 2B back.
        Nothing in the user's request asked for three loads. Routing away from
        the configured model is the expensive, surprising choice; the burden of
        proof belongs on the swap.

        A step whose requirements the configured model cannot meet still routes
        elsewhere, and the decision records which requirement forced it.
        """
        if not self._pin_configured:
            return None
        for model in candidates:
            if model.model_id != self._model:
                continue
            ok, reasons = model.supports_requirement(
                needs_chat=requirements.needs_chat,
                needs_tools=requirements.needs_tools,
                needs_vision=requirements.needs_vision,
                min_context=requirements.min_context,
            )
            if not ok:
                return None
            params = model.parameter_count_b
            floor = requirements.min_parameters_b
            if floor is not None and (params is None or params < floor):
                return None
            return RoutingDecision(
                model_id=model.model_id,
                engine_key=model.engine_key,
                score=0.0,
                reasons=tuple(reasons)
                + (
                    "configured model; it satisfies this step, so no reload",
                ),
                rejected=(),
                requirements=requirements,
                cost={"pinned": True, "model": model.model_id},
            )
        return None

    # -- execution ---------------------------------------------------------
    def _step_memory(
        self, goal: str, *, turn_goal: str = ""
    ) -> Tuple[List[Message], Dict[str, Any], List[Any]]:
        """Return (messages to prepend, provenance, raw results) for one step.

        Two provider shapes are accepted so existing callers keep working:

        * a :class:`~openjarvis.orchestration.memory_context.StepMemoryProvider`
          (or anything returning ``StepMemory``), which produces a ready system
          message plus counts;
        * a bare sequence of ``RetrievalResult``, the older contract, which is
          rendered here through the same formatter the chat path uses.

        Memory is best effort in both cases: a failure costs context, never the
        step, and the reason is reported rather than swallowed.
        """
        if self._memory_provider is None:
            return [], {}, []
        try:
            try:
                provided = self._memory_provider(goal, turn_goal=turn_goal)
            except TypeError:
                # A third-party provider with the older single-argument
                # signature keeps working; only the fallback query is lost.
                # Logged, because this branch also catches a provider that
                # *meant* to accept the keyword and does not - which silently
                # disabled the turn fallback once already.
                logger.debug(
                    "Memory provider does not accept turn_goal; "
                    "falling back to the step goal only"
                )
                provided = self._memory_provider(goal)
        except Exception as exc:  # noqa: BLE001 - memory is best effort
            logger.warning("memory provider failed: %s", exc)
            return [], {"used": False, "error": f"{type(exc).__name__}: {exc}"[:200]}, []

        from openjarvis.orchestration.memory_context import StepMemory

        if isinstance(provided, StepMemory):
            return list(provided.messages), provided.to_dict(), []

        if isinstance(provided, (list, tuple)):
            results = [item for item in provided if item is not None]
            if not results:
                return [], {}, []
            from openjarvis.tools.storage.context import format_context

            message = Message(
                role=Role.SYSTEM,
                content="Retrieved context from memory:\n" + format_context(results),
                metadata={"memory_context": True},
            )
            return [message], {"used": True, "results": len(results)}, results

        return [], {"used": False, "error": "memory provider returned no usable value"}, []

    def _admission(self):
        """Return a resource admission context for one agent execution."""
        if self._resource_manager is None:
            return nullcontext()
        return self._resource_manager.admit(timeout=self._resource_timeout_s)

    def _run_step(
        self,
        step: PlanStep,
        *,
        agent_key: str,
        model_id: str,
        conversation: Conversation,
        retry_note: str = "",
        turn_goal: str = "",
        step_input: str = "",
        retry_history: tuple[dict[str, str], ...] = (),
        request_memory: Any = None,
    ) -> StepOutcome:
        from openjarvis.agents._stubs import AgentContext

        vision_required = any(
            getattr(message, "images", None) for message in conversation.messages
        )

        # ``step_input`` is the step's own instruction, already scoped by the
        # coordinator (multi-step plans do not hand a step the whole user goal).
        # A retry note is appended, never substituted: losing the step contract
        # is how a retry ends up answering a different question.
        base = step_input or step.goal
        goal = base if not retry_note else f"{base}\n\n{retry_note}"
        available_tools = [
            spec.name
            for tool in self._tools
            for spec in (getattr(tool, "spec", None),)
            if spec is not None
        ]
        goal += _unavailable_tool_note(goal, available_tools)
        outcome = StepOutcome(step=step, agent=agent_key, model_id=model_id)
        outcome.correlation_id = make_correlation_id(
            task_id=current_operation_context().task_id,
            step_index=step.index,
        )
        memory_messages, memory_provenance, memory_results = self._step_memory(
            step.goal, turn_goal=turn_goal
        )
        if not memory_messages:
            # The request already retrieved a bounded, trust-filtered,
            # project-scoped memory block and showed it to the planner. Without
            # this fallback that block stopped at planning: measured live, the
            # model was asked a question answered by a remembered fact and said
            # it had no context, because the step prompt never carried it. The
            # block is reference data (it says so) and stays step-local, so it
            # cannot leak into the shared conversation or another step.
            request_message = getattr(request_memory, "message", None)
            if request_message is not None and str(
                getattr(request_message, "content", "") or ""
            ).strip():
                memory_messages = [request_message]
                provenance = dict(memory_provenance or {})
                provenance.update(
                    {
                        "used": True,
                        "source": "request_memory",
                        "project": str(getattr(request_memory, "project", "") or ""),
                    }
                )
                memory_provenance = provenance
        outcome.memory = memory_provenance
        # Memory goes into a *step-local* copy of the conversation. Putting it in
        # the shared conversation would accumulate one step's retrieved context
        # into the next step's prompt, and then into the final synthesis, so a
        # fact that was relevant to step 1 would look authoritative for step 3.
        step_conversation = conversation
        if memory_messages:
            step_conversation = Conversation(
                messages=[*memory_messages, *conversation.messages],
                max_messages=conversation.max_messages,
            )
        context = AgentContext(
            conversation=step_conversation,
            tools=[getattr(t, "spec", None).name for t in self._tools if getattr(t, "spec", None)],
            memory_results=memory_results,
            metadata={
                "orchestration": True,
                "vision_required": vision_required,
                "plan_goal": step.goal,
                "step_kind": step.kind,
                "acceptance": step.acceptance,
                # A dependent arithmetic step gets its inputs as verified facts,
                # so one numeric tool result is the answer. Letting the ReAct
                # loop continue made the model double its own result again:
                # measured live, step 2 computed 1776*2 = 3552 and then doubled
                # that to 7104 in the same step.
                "stop_after_numeric_tool": bool(
                    "[independently verified" in step_input
                    and _looks_arithmetic(step.goal)
                ),
            },
        )
        outer = current_operation_context()
        agent = None
        try:
            with self._admission():
                agent = self._build_agent(agent_key, model_id)
                # Re-bind so receipts from this attempt carry the attempt history.
                # ``retry_history`` is empty on a first attempt, in which case the
                # ambient record (if any) is kept rather than erased.
                with _capture_step_usage() as usage_records:
                    with operation_context(
                        task_id=outer.task_id,
                        project=outer.project,
                        retry_history=retry_history or outer.retry_history,
                    ):
                        result = agent.run(goal, context)
            _record_step_usage(outcome, usage_records)
        except Exception as exc:  # noqa: BLE001 - report, never crash the run
            resource_blocked = _is_resource_admission_error(exc)
            if resource_blocked:
                logger.warning(
                    "Step %s blocked by resource admission: %s", step.index, exc
                )
            else:
                logger.exception(
                    "Specialist %s failed on step %s", agent_key, step.index
                )
            outcome.actual_models = list(
                getattr(agent, "_actual_model_ids", []) or []
            )
            outcome.error = f"{type(exc).__name__}: {exc}"
            if resource_blocked:
                outcome.blocked = True
                outcome.error = (
                    f"resource exhausted: {type(exc).__name__}: {exc}"
                )
            return _annotate_failure(outcome)
        outcome.actual_models = list(getattr(agent, "_actual_model_ids", []) or [])
        outcome.vision_inference_succeeded = bool(
            getattr(agent, "_vision_inference_succeeded", False)
        )
        if vision_required and not outcome.vision_inference_succeeded:
            outcome.error = (
                "Vision inference did not complete; refusing to use an "
                "ungrounded agent response."
            )
            outcome.content = ""
            return _annotate_failure(outcome)
        outcome.content = getattr(result, "content", "") or ""
        outcome.tool_results = list(getattr(result, "tool_results", None) or [])
        metadata = getattr(result, "metadata", None) or {}
        if isinstance(metadata, Mapping):
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = metadata.get(key)
                if isinstance(value, int) and value > 0:
                    outcome.usage[key] = outcome.usage.get(key, 0) + value
        if (
            isinstance(metadata, Mapping)
            and metadata.get("max_turns_exceeded")
            and outcome.content.strip() == _MAX_TURNS_PLACEHOLDER
        ):
            # The step has no final answer, but it may have real evidence. Hand
            # that to synthesis instead of the placeholder, which read as "the
            # page was never opened".
            evidence = _tool_evidence_summary(outcome.tool_results)
            if evidence:
                outcome.content = (
                    "The step ran out of turns before writing a final answer, but "
                    "its completed tool calls returned this evidence:\n" + evidence
                )
        verified, failed, unverified = _tool_counts(
            result, evidence_free=self._evidence_free_tools()
        )
        outcome.verified, outcome.failed, outcome.unverified = (
            verified,
            failed,
            unverified,
        )
        # What a dependent step is allowed to treat as a fact.
        outcome.verified_values = verified_numeric_outputs(outcome.tool_results)
        # A failed tool call is a failure, and its own message is the honest
        # reason. Without this the retry note blamed "verification" for an
        # unknown tool name.
        if failed and not outcome.error:
            outcome.tool_error = _first_failure_reason(result)
        return _annotate_failure(outcome, verification_failed=_verification_failed(outcome))

    # -- scheduling --------------------------------------------------------
    def _ready_steps(
        self,
        pending: Sequence[PlanStep],
        completed: Mapping[int, StepOutcome],
    ) -> Tuple[List[PlanStep], List[PlanStep]]:
        """Split *pending* into steps that may run now, and steps that are dead.

        A step is ready when every step it depends on has finished and none of
        them failed. It is blocked when a dependency finished badly: running it
        anyway would feed garbage into the next step and, worse, produce an
        answer built on work that never happened.
        """
        ready: List[PlanStep] = []
        blocked: List[PlanStep] = []
        for step in pending:
            deps = step.dependencies
            unresolved = [d for d in deps if d not in completed]
            if unresolved:
                continue  # still waiting on a step that has not run
            broken = [d for d in deps if not completed[d].provides_a_result]
            if broken:
                if self._fallback_relaxation(step, completed):
                    # The step exists to handle this failure; blocking it would
                    # make the failure defeat its own remedy.
                    ready.append(step)
                else:
                    blocked.append(step)
            else:
                ready.append(step)
        return ready, blocked

    @staticmethod
    def _fallback_relaxation(
        step: PlanStep,
        completed: Mapping[int, StepOutcome],
    ) -> Tuple[int, ...]:
        """Dependencies a fallback step may run without.

        The planner is instructed to leave a fallback independent (the prompt
        says a failed primary must not block the fallback), but measured live a
        2B planner wrote ``depends_on: [1]`` for "Read X; if it is unreachable,
        get the same report from Y". The run then blocked step 2 and answered
        "the goal could not be achieved" - truthful, but the user's explicit
        remedy was never attempted.

        The relaxation is deliberately narrow:

        * every dependency must be broken (a step that still consumes another
          step's output keeps waiting or stays blocked);
        * the step must be phrased as handling that failure ("alternative",
          "fallback", "otherwise", "instead", "if it is unreachable", ...).

        It is not silent: the outcome carries ``relaxed_dependencies`` and the
        run records that a backup path was taken.
        """
        deps = step.dependencies
        if not deps:
            return ()
        broken = tuple(
            d for d in deps if d in completed and not completed[d].provides_a_result
        )
        if not broken or len(broken) != len(deps):
            return ()
        if not _FALLBACK_MARKERS.search(step.goal or ""):
            return ()
        return broken

    @staticmethod
    def _blocked_reason(step: PlanStep, completed: Mapping[int, StepOutcome]) -> str:
        broken = [
            d
            for d in step.dependencies
            if d in completed and not completed[d].provides_a_result
        ]
        abandoned = [d for d in broken if completed[d].ok]
        failed = [d for d in broken if not completed[d].ok]
        if abandoned and not failed:
            names = ", ".join(f"step {d}" for d in abandoned)
            return (
                f"depends on {names}, which dropped its tool: the answer it "
                "left is unverified prose, not a result to build on"
            )
        names = ", ".join(f"step {d}" for d in broken)
        return f"depends on {names}, which did not succeed"

    def _step_input(
        self,
        step: PlanStep,
        plan: Plan,
        completed: Mapping[int, StepOutcome],
    ) -> str:
        """The instruction this step alone receives.

        A single-step plan passes the user's goal through unchanged. A
        multi-step plan passes **only** the step's own goal, plus the results of
        the steps it depends on. Handing every step the whole user goal made a
        2B model do the whole task in step 1, which is what produced the
        compounding 1776 -> 3552 -> 7104 -> 14,208 chain.
        """
        base = plan.goal if len(plan.steps) == 1 else step.goal
        relaxed = self._fallback_relaxation(step, completed)
        if relaxed:
            # Name the situation instead of quoting the failed step's prose.
            base += (
                "\n\nThe earlier step this one was linked to did not succeed. "
                "You are running as its fallback: do the work yourself from the "
                "instruction above, and do not wait for or repeat that step."
            )
        facts = self._dependency_facts(step, completed, skip=relaxed)
        return f"{base}\n\n{facts}" if facts else base

    def _dependency_facts(
        self,
        step: PlanStep,
        completed: Mapping[int, StepOutcome],
        skip: Sequence[int] = (),
    ) -> str:
        """Verified values from this step's prerequisites, as explicit facts.

        A dependent step needs the *result* of its prerequisite, not a
        transcript of it. Verified numeric outputs are used when available;
        otherwise the prerequisite's own text is quoted so the step is not
        silently starved of context. ``skip`` names dependencies that were
        relaxed (their failure is the reason this step is running).
        """
        lines: List[str] = []
        for dep in step.dependencies:
            if dep in skip:
                continue
            outcome = completed.get(dep)
            if outcome is None:
                continue
            goal = (outcome.step.goal or "").strip()
            values = ", ".join(format_number(v) for v in outcome.verified_values)
            if values:
                lines.append(
                    f"- step {dep} ({goal}): {values} "
                    "[independently verified - use this value]"
                )
                continue
            text = " ".join((outcome.content or "").split())
            lines.append(f"- step {dep} ({goal}): {text[:400] or '(no result)'}")
        if not lines:
            return ""
        return (
            "Facts from the earlier steps this one depends on. They are already "
            "computed; use them as the inputs to this step and do not redo the "
            "earlier step. If this step requires a new calculation, call a tool "
            "with these values rather than doing mental arithmetic:\n"
            + "\n".join(lines)
        )

    def _parallel_safe(
        self, steps: Sequence[PlanStep], candidates: Sequence[Any]
    ) -> Tuple[bool, str]:
        """Whether these steps may share the GPU at the same time.

        Concurrency only helps when the steps contend for the *same* resident
        weights. Two different models on one card is the opposite: the larger
        evicts the smaller, then the next step evicts it back, which measured
        13-21 s per swap. A model that spills to system RAM is the same problem
        in miniature - two concurrent contexts multiply PCIe traffic - so one
        step at a time is faster than two in parallel.

        Same model, fits VRAM: safe, and that is the common case because the
        configured model is pinned whenever it satisfies the step.
        """
        models = {self._route(step, candidates).model_id for step in steps}
        if len(models) > 1:
            return False, (
                f"{len(models)} different models in one group would reload each other"
            )
        model_id = next(iter(models), "")
        if not model_id or self._residency is None:
            return True, ""
        try:
            snapshot = self._residency.snapshot()
        except Exception as exc:  # noqa: BLE001 - a probe must not block a run
            logger.debug("residency probe failed during parallel check: %s", exc)
            return True, ""
        resident = snapshot.get(model_id)
        if resident is not None and resident.spills:
            return False, (
                f"{model_id} spills to system RAM; concurrent contexts would "
                "multiply PCIe traffic"
            )
        return True, ""

    def _run_group(
        self,
        steps: Sequence[PlanStep],
        candidates: Sequence[Any],
        conversation: Conversation,
        plan_agents: frozenset = frozenset(),
        turn_goal: str = "",
        step_inputs: Optional[Mapping[int, str]] = None,
        *,
        task_id: str = "",
        project: str = "",
        request_memory: Any = None,
        allow_parallel: bool = True,
        on_step_start: Optional[Callable[[PlanStep, str], None]] = None,
        on_step_finish: Optional[Callable[[PlanStep, StepOutcome], None]] = None,
    ) -> List[StepOutcome]:
        """Run independent steps at once, dependent work one at a time.

        Parallel steps each get a *copy* of the conversation as it stood when
        the group started, so a step never observes another step's half-written
        output and the merged order stays deterministic (plan order), regardless
        of which request happens to finish first.

        Each worker also gets a *copy of the operation context*, so a tool call
        inside a parallel step records the same ``parent_task_id`` as the run.
        Context variables do not propagate into a ``ThreadPoolExecutor`` thread
        by themselves, and a receipt that lost its parent would look like an
        orphaned action.
        """
        inputs = step_inputs or {}
        ordered = sorted(steps, key=lambda s: s.index)
        if len(ordered) <= 1 or self._max_parallel <= 1 or not allow_parallel:
            outcomes: List[StepOutcome] = []
            with operation_context(task_id=task_id, project=project):
                for step in ordered:
                    started = time.perf_counter()
                    step_input = inputs.get(step.index, "")
                    if on_step_start is not None:
                        on_step_start(step, step_input)
                    outcome = self._execute_step(
                        step,
                        candidates,
                        conversation,
                        plan_agents,
                        turn_goal=turn_goal,
                        step_input=step_input,
                        request_memory=request_memory,
                    )
                    outcome.duration_ms = round(
                        (time.perf_counter() - started) * 1000.0, 3
                    )
                    if on_step_finish is not None:
                        on_step_finish(step, outcome)
                    outcomes.append(outcome)
            return outcomes

        snapshot = list(conversation.messages)
        limit = min(self._max_parallel, len(ordered))

        def _worker(job: tuple[PlanStep, Any]) -> StepOutcome:
            step, context = job
            local = Conversation(
                messages=list(snapshot),
                max_messages=conversation.max_messages,
            )
            started = time.perf_counter()
            step_input = inputs.get(step.index, "")
            if on_step_start is not None:
                on_step_start(step, step_input)
            outcome = context.run(
                self._execute_step,
                step,
                candidates,
                local,
                plan_agents,
                turn_goal=turn_goal,
                step_input=step_input,
                request_memory=request_memory,
            )
            outcome.duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            if on_step_finish is not None:
                on_step_finish(step, outcome)
            return outcome

        with operation_context(task_id=task_id, project=project):
            # Captured in the calling thread, where the context was just bound.
            jobs = [(step, copy_context()) for step in ordered]
            with ThreadPoolExecutor(max_workers=limit) as pool:
                # ``map`` preserves input order, so results stay aligned with the
                # plan even though completion order is arbitrary.
                return list(pool.map(_worker, jobs))

    # -- one step ----------------------------------------------------------
    def _execute_step(
        self,
        step: PlanStep,
        candidates: Sequence[Any],
        conversation: Conversation,
        plan_agents: frozenset = frozenset(),
        turn_goal: str = "",
        step_input: str = "",
        request_memory: Any = None,
    ) -> StepOutcome:
        """Resolve the specialist, check permission, route, run and recover."""
        agent_key = (
            step.agent
            if step.agent and self._agent_class(step.agent)
            else self._default_specialist()
        )
        if not agent_key:
            return _annotate_failure(
                StepOutcome(
                    step=step,
                    agent="",
                    error="no specialist agent available",
                    correlation_id=make_correlation_id(
                        task_id=current_operation_context().task_id,
                        step_index=step.index,
                    ),
                )
            )
        if self._permission_check is not None:
            resolved_step = dataclasses.replace(step, agent=agent_key)
            denial = self._permission_check(resolved_step)
            if denial:
                # A refused step is blocked, not failed: the agent never ran, so
                # reporting it as a failure would blame the agent for work it was
                # not allowed to start.
                return _annotate_failure(
                    StepOutcome(
                        step=step,
                        agent=agent_key,
                        blocked=True,
                        error=f"permission denied: {denial}",
                        correlation_id=make_correlation_id(
                            task_id=current_operation_context().task_id,
                            step_index=step.index,
                        ),
                    )
                )

        decision = self._route(step, candidates)
        vision_required = any(
            getattr(message, "images", None) for message in conversation.messages
        )
        if vision_required and decision.requirements is not None:
            decision = dataclasses.replace(
                decision,
                requirements=dataclasses.replace(
                    decision.requirements,
                    needs_vision=True,
                    allow_cloud=False,
                ),
            )
        model_id = decision.model_id or self._model
        outcome = self._run_step(
            step,
            agent_key=agent_key,
            model_id=model_id,
            conversation=conversation,
            turn_goal=turn_goal,
            step_input=step_input,
            request_memory=request_memory,
        )
        outcome.routing = decision.to_dict()
        if vision_required:
            outcome.routing["vision_required"] = True
        if not (outcome.failed or outcome.error):
            return self._escalate_if_unfounded(
                outcome,
                step,
                candidates,
                agent_key,
                conversation,
                turn_goal=turn_goal,
                step_input=step_input,
                request_memory=request_memory,
            )

        failure = _failure_for_outcome(
            outcome, verification_failed=_verification_failed(outcome)
        )
        declined = _human_refusal(outcome)
        if declined:
            # A person said no. That is an answer, not a fault: retrying would
            # ask them the same question again and, unwatched, could run a
            # different action in place of the one they stopped. Measured live:
            # treating a refusal as an ordinary retryable failure turned a
            # declined click into a "recovered" step and a zero exit code.
            blocked_retry = failure.to_dict() if failure is not None else {}
            blocked_retry["message"] = (
                f"{declined}; the decision stands, so the step was not retried"
            )
            blocked_retry["retryable"] = False
            outcome.recovery = {
                "attempts": 1,
                "recovered": False,
                "retry_blocked": blocked_retry,
            }
            return outcome
        if (
            failure is not None
            and failure.category == CATEGORY_RESOURCE_EXHAUSTED
        ):
            # Capacity refused the step before any agent work started. Retrying
            # or reassigning would just wait for the same exhausted resource;
            # report the blocked step so the run stays honest and bounded.
            outcome.recovery = {
                "attempts": 1,
                "recovered": False,
                "retry_blocked": failure.to_dict(),
            }
            return outcome
        if (
            failure is not None
            and failure.category == CATEGORY_TIMEOUT
            and not outcome.tool_results
            and not outcome.tool_error
        ):
            fallback = self._timeout_fallback(step, candidates, model_id)
            if fallback is not None:
                fallback_model, fallback_decision = fallback
                fallback_id = str(fallback_model.model_id)
                prior = outcome.error or failure.message
                timeout_record = {
                    "attempt": "1",
                    "agent": agent_key,
                    "status": "timeout",
                    "reason": prior[:200],
                }
                outer = current_operation_context()
                retry_history = tuple(
                    dict(item) for item in outer.retry_history
                ) + (timeout_record,)
                retry = self._run_step(
                    step,
                    agent_key=agent_key,
                    model_id=fallback_id,
                    conversation=conversation,
                    retry_note=(
                        f"The previous attempt on {model_id} timed out before any "
                        f"tool call returned. Retry the step on {fallback_id} and "
                        "report honestly what it returns."
                    ),
                    turn_goal=turn_goal,
                    step_input=step_input,
                    retry_history=retry_history,
                    request_memory=request_memory,
                )
                routing = fallback_decision.to_dict()
                routing["reasons"] = list(routing.get("reasons") or ()) + [
                    f"timeout fallback from {model_id}"
                ]
                retry.routing = routing
                fallback_note = {
                    "from": model_id,
                    "to": fallback_id,
                    "reason": "timeout before any tool call returned",
                }
                if retry.ok:
                    retry.recovered = True
                    retry.prior_failure = prior
                    retry.recovery = {
                        "attempts": 2,
                        "recovered": True,
                        "initial_failure": dict(outcome.failure),
                        "timeout_fallback": fallback_note,
                    }
                    self._attribute_recovery(retry, prior, outcome)
                    return self._escalate_if_unfounded(
                        retry,
                        step,
                        candidates,
                        agent_key,
                        conversation,
                        turn_goal=turn_goal,
                        step_input=step_input,
                        request_memory=request_memory,
                        first_attempt=outcome,
                    )
                retry_failure = _failure_for_outcome(
                    retry, verification_failed=_verification_failed(retry)
                )
                if (
                    retry_failure is not None
                    and retry_failure.category == CATEGORY_RESOURCE_EXHAUSTED
                ):
                    retry.recovery = {
                        "attempts": 2,
                        "recovered": False,
                        "initial_failure": dict(outcome.failure),
                        "timeout_fallback": fallback_note,
                        "retry_blocked": retry_failure.to_dict(),
                    }
                    return retry
                retry.recovery = {
                    "attempts": 2,
                    "recovered": False,
                    "initial_failure": dict(outcome.failure),
                    "timeout_fallback": fallback_note,
                }
                return retry
        if failure is not None and retry_can_duplicate_effect(failure):
            # Retrying a write after it may already have taken effect can
            # duplicate the effect. Only an attempt that provably had no tool
            # at all is exempt; everything else is reported with the blocked
            # retry attached so the reason is visible, not silent.
            if not self._tools and not outcome.tool_results and not outcome.tool_error:
                pass
            else:
                outcome.recovery = {
                    "attempts": 1,
                    "recovered": False,
                    "retry_blocked": failure.to_dict(),
                }
                return outcome

        note_parts: List[str] = []
        if outcome.tool_error:
            note_parts.append(
                f"The previous tool call failed: {outcome.tool_error}. "
                "Call a real, registered tool with valid arguments, or "
                "answer without it and say so."
            )
        elif outcome.failed:
            note_parts.append(
                "A tool effect from the previous attempt failed independent "
                "verification."
            )
        if outcome.error:
            note_parts.append(f"The previous attempt raised: {outcome.error}.")
        note_parts.append(
            "Retry the step and correct the problem; report honestly if it "
            "cannot be fixed."
        )

        # A retry is not a fresh request: it is the same step, tried again with
        # the previous failure in hand. Receipts minted during the retry must say
        # so, otherwise the ledger shows one successful call and silently drops
        # the attempt that failed first.
        prior = outcome.tool_error or outcome.error
        attempt_record = {
            "attempt": "1",
            "agent": agent_key,
            # Three distinct facts: a verifier disagreed, a tool call never
            # succeeded, or the agent raised. The old code could not tell the
            # first two apart because both set ``tool_error``.
            "status": (
                "verification_failed"
                if _verification_failed(outcome)
                else "tool_failed"
                if outcome.tool_error
                else "failed"
            ),
            "reason": (prior or "")[:200],
        }
        outer = current_operation_context()
        retry_history = tuple(
            dict(item) for item in outer.retry_history
        ) + (attempt_record,)

        retry = self._run_step(
            step,
            agent_key=agent_key,
            model_id=model_id,
            conversation=conversation,
            retry_note="\n".join(note_parts),
            turn_goal=turn_goal,
            step_input=step_input,
            retry_history=retry_history,
            # The retry is the same step for the same request, so it needs the
            # same retrieved memory. Dropping it here meant a step that failed
            # once re-ran *without* the remembered fact: measured live, L5's
            # first attempt named a tool this run lacked, and the retry then
            # invented "SQLite" for a database the memory block answers.
            request_memory=request_memory,
        )
        retry.routing = decision.to_dict()
        if retry.ok:
            retry.recovered = True
            retry.recovery = {
                "attempts": 2,
                "recovered": True,
                "initial_failure": dict(outcome.failure),
            }
            self._attribute_recovery(retry, prior, outcome)
            return self._escalate_if_unfounded(
                retry,
                step,
                candidates,
                agent_key,
                conversation,
                turn_goal=turn_goal,
                step_input=step_input,
                request_memory=request_memory,
                first_attempt=outcome,
            )

        retry_failure = _failure_for_outcome(
            retry, verification_failed=_verification_failed(retry)
        )
        if (
            retry_failure is not None
            and retry_failure.category == CATEGORY_RESOURCE_EXHAUSTED
        ):
            retry.recovery = {
                "attempts": 2,
                "recovered": False,
                "initial_failure": dict(outcome.failure),
                "retry_blocked": retry_failure.to_dict(),
            }
            return retry

        # Still broken. Reassigning to a different specialist is the honest
        # meaning of "reassign when a model or agent is unsuitable": with one
        # local model installed there is no other *model* to switch to, but
        # another agent can still own the step. An agent that already owns a
        # different step in this plan is not a candidate: borrowing it would run
        # that step's work early and hide the dependency that should have blocked
        # it.
        alternative = self._alternative_specialist(
            agent_key, forbidden=plan_agents - {agent_key}
        )
        if alternative:
            second_record = {
                "attempt": "2",
                "agent": agent_key,
                "status": (
                    "verification_failed"
                    if _verification_failed(retry)
                    else "tool_failed"
                    if retry.tool_error
                    else "failed"
                ),
                "reason": (retry.tool_error or retry.error or "")[:200],
            }
            reassigned = self._run_step(
                step,
                agent_key=alternative,
                model_id=model_id,
                conversation=conversation,
                retry_note=(
                    "\n".join(note_parts)
                    + f"\nA different specialist ({alternative}) is taking over."
                ),
                turn_goal=turn_goal,
                step_input=step_input,
                retry_history=retry_history + (second_record,),
                # Same step, same request: the takeover agent needs the same
                # retrieved memory as the agent it replaced.
                request_memory=request_memory,
            )
            reassigned.routing = decision.to_dict()
            reassigned.reassigned_from = agent_key
            if reassigned.ok:
                reassigned.recovered = True
                reassigned.recovery = {
                    "attempts": 3,
                    "recovered": True,
                    "reassigned_from": agent_key,
                    "initial_failure": dict(outcome.failure),
                }
                self._attribute_recovery(reassigned, prior, outcome)
                return self._escalate_if_unfounded(
                    reassigned,
                    step,
                    candidates,
                    alternative,
                    conversation,
                    turn_goal=turn_goal,
                    step_input=step_input,
                    request_memory=request_memory,
                    first_attempt=outcome,
                )
            reassigned_failure = _failure_for_outcome(
                reassigned, verification_failed=_verification_failed(reassigned)
            )
            reassigned.prior_failure = prior
            reassigned.recovery = {
                "attempts": 3,
                "recovered": False,
                "reassigned_from": agent_key,
                "initial_failure": dict(outcome.failure),
            }
            if (
                reassigned_failure is not None
                and reassigned_failure.category == CATEGORY_RESOURCE_EXHAUSTED
            ):
                reassigned.recovery["retry_blocked"] = reassigned_failure.to_dict()
            return reassigned
        if retry.error or retry.failed:
            retry.recovery = {
                "attempts": 2,
                "recovered": False,
                "initial_failure": dict(outcome.failure),
            }
            return retry
        return self._escalate_if_unfounded(
            outcome,
            step,
            candidates,
            agent_key,
            conversation,
            turn_goal=turn_goal,
            step_input=step_input,
            request_memory=request_memory,
        )

    # -- escalation --------------------------------------------------------
    def _stronger_candidate(
        self, step: PlanStep, candidates: Sequence[Any], current_model: str
    ) -> Optional[Any]:
        """The most capable candidate that can run *step*, if it beats the current one.

        Escalation is the alternative to guessing. Pinning the configured model
        is a large speed win, but measured live the pinned 2B sometimes *claimed*
        a browser call it never made, and the run then answered from nothing.
        Rather than routing every tool step to the slow model up front, the run
        starts fast and pays for the bigger model only where the fast one
        provably did no work.
        """
        requirements = requirements_for_step(step)
        current = next(
            (m for m in candidates if str(m.model_id) == current_model), None
        )
        current_params = getattr(current, "parameter_count_b", None)
        if current_params is None:
            return None
        best = None
        for model in candidates:
            if str(model.model_id) == current_model:
                continue
            params = getattr(model, "parameter_count_b", None)
            if params is None or params <= current_params:
                continue
            ok, _ = model.supports_requirement(
                needs_tools=requirements.needs_tools,
                needs_vision=requirements.needs_vision,
                min_context=requirements.min_context,
            )
            if not ok:
                continue
            if best is None or params > getattr(best, "parameter_count_b", 0):
                best = model
        return best

    def _abandoned_tool_recovery(
        self, outcome: "StepOutcome", first_attempt: Optional["StepOutcome"]
    ) -> bool:
        """Whether a step "recovered" by dropping the tool it was supposed to call.

        The successful retry used no tool at all (``abandoned_tool``), so it
        verified nothing. Re-running it on a stronger model is only safe when the
        failed first attempt provably had no effect - a retry that could have
        already written or sent something must not be replayed on another model.

        The failed call must also have been to a tool **this run offers**. A step
        that invented ``skill_web_search`` has not abandoned a working tool; it
        guessed a name, and the bigger model is handed the same tool list. Live,
        escalating that case spent a full 1024-token pass on the 9B and did not
        change the answer, on a step whose retrieved memory already answered it.
        """
        if not outcome.abandoned_tool or first_attempt is None:
            return False
        if not self._tool_is_offered(_failed_tool_name(first_attempt)):
            return False
        failure = _failure_for_outcome(first_attempt)
        return failure is not None and not retry_can_duplicate_effect(failure)

    def _tool_is_offered(self, name: str) -> bool:
        """Whether this run actually provides *name*."""
        if not name:
            return False
        return any(
            str(getattr(getattr(tool, "spec", None), "name", "")) == name
            for tool in self._tools
        )

    def _unfounded_tools(self, outcome: "StepOutcome") -> List[str]:
        """Tools this step *says* it used when it never called anything.

        Only a step with **no tool activity at all** qualifies. Once any call has
        run - verified, failed or merely unverified - the step may have produced
        an effect, so it is never re-run on another model.

        The other signal, "this step's instruction named a tool it did not
        call", is deliberately *not* escalated. Measured live, every tool step in
        a browser workflow names one, so re-running each of them on the larger
        model made the run slower than the Phase 10 baseline (280 s vs 213 s) for
        the same answer. A false claim costs reliability and is repaired; an
        instruction the small model answered in prose is a routing question, and
        answering it by swapping models for every such step is not a win.
        """
        if outcome.verified or outcome.failed or outcome.unverified:
            return []
        available = [
            str(getattr(tool.spec, "name", ""))
            for tool in self._tools
            if getattr(getattr(tool, "spec", None), "name", None)
        ]
        if not available:
            return []
        return self._claimed_tool_names(outcome.content, available)

    def _escalate_if_unfounded(
        self,
        outcome: "StepOutcome",
        step: PlanStep,
        candidates: Sequence[Any],
        agent_key: str,
        conversation: Conversation,
        *,
        turn_goal: str,
        step_input: str,
        request_memory: Any,
        first_attempt: Optional["StepOutcome"] = None,
    ) -> "StepOutcome":
        """Re-run a step on a stronger model when it produced no real work.

        Two narrow cases qualify, and both mean the step has **no tool effect of
        its own to duplicate**:

        * it *says* it used a tool it never called, or
        * it tried a tool, the call failed without an effect, and the retry
          "recovered" by answering in prose with no tool at all.

        A step that really did something is never retried on another model,
        however wrong its prose looks. Measured live, the pinned 2B produced both
        failure modes on L2 while the 9B baseline did not, and each one is cheap
        to repair *after* the fact instead of paying a reload on every step.
        """
        if not outcome.ok or outcome.escalated_from or outcome.escalated_to:
            return outcome
        tools = self._unfounded_tools(outcome)
        abandoned = not tools and self._abandoned_tool_recovery(outcome, first_attempt)
        if not tools and not abandoned:
            return outcome
        stronger = self._stronger_candidate(step, candidates, outcome.model_id)
        if stronger is None:
            # Nothing better is installed. The problem is left for the run's
            # claimed-tool audit to report; inventing a recovery here would
            # suggest the step was repaired.
            return outcome

        if tools:
            note = (
                f"The previous attempt wrote that it used {', '.join(tools)}, but no "
                "such tool call ran in this step, so nothing was retrieved or "
                "verified. Do the step now: call the real tool with valid arguments "
                "and report what it actually returned."
            )
            reason = f"claimed {', '.join(tools)} without calling it"
        else:
            note = (
                "The previous attempt tried a tool call, it did not succeed, and the "
                "retry then answered without calling any tool, so nothing was "
                "retrieved or verified. Do the step now: call the real tool with "
                "valid arguments and report what it actually returned."
            )
            reason = "answered without calling a tool after its call failed"
        escalated = self._run_step(
            step,
            agent_key=agent_key,
            model_id=str(stronger.model_id),
            conversation=conversation,
            retry_note=note,
            turn_goal=turn_goal,
            step_input=step_input,
            request_memory=request_memory,
        )
        repaired = (
            escalated.ok
            and not self._unfounded_tools(escalated)
            and not escalated.abandoned_tool
            and escalated.tool_results
        )
        if not repaired:
            # The bigger model did not fix it either. Keep the *first* outcome so
            # the claim stays visible to the audit, and record that a stronger
            # model was already tried.
            outcome.escalated_to = str(stronger.model_id)
            outcome.recovery = {
                "attempts": 2,
                "recovered": False,
                "escalation_failed": {
                    "from": outcome.model_id or "",
                    "to": str(stronger.model_id),
                    "reason": reason,
                },
            }
            return outcome

        escalated.escalated_from = outcome.model_id or ""
        escalated.escalated_to = str(stronger.model_id)
        # The escalated step ran on a different model, so its routing record has
        # to say so. Leaving the original decision in place would report the
        # step as pinned to the model that failed to do the work.
        routing = dict(outcome.routing or {})
        routing["model"] = str(stronger.model_id)
        routing["reasons"] = list(routing.get("reasons") or ()) + [
            f"escalated: {reason}"
        ]
        routing["cost"] = {"pinned": False, "escalated_by": outcome.model_id or ""}
        escalated.routing = routing
        escalated.recovery = {
            "attempts": 2,
            "recovered": True,
            "escalation": {
                "from": outcome.model_id or "",
                "to": str(stronger.model_id),
                "reason": reason,
            },
        }
        return escalated

    @staticmethod
    def _attribute_recovery(
        recovered: StepOutcome, prior_failure: str, first_attempt: StepOutcome
    ) -> None:
        """Record what the recovery kept, and what it gave up.

        A recovery is not automatically a repair. Live, a step whose tool call
        failed was "recovered" by an agent that answered in prose with no tool at
        all, so the block said ``recovered: true`` next to zero tool evidence and
        the answer claimed the calculation had been executed. Keeping the earlier
        reason and flagging the abandoned tool lets every surface say what really
        happened: the tool was dropped, so nothing was verified.
        """
        recovered.prior_failure = prior_failure
        used_a_tool = recovered.verified + recovered.failed + recovered.unverified > 0
        tried_a_tool = bool(first_attempt.tool_error) or first_attempt.failed > 0
        recovered.abandoned_tool = tried_a_tool and not used_a_tool

    #: Words that turn a use-verb into advice rather than a claim. "You could use
    #: the calculator for this" describes an option; it does not assert the tool
    #: ran, and treating it as a claim would append a caveat the answer never
    #: needed - an accusation in place of a lie.
    _SUGGESTION_CUES = ("could", "would", "should", "might", "may", "can", "if")

    #: Tool names that are also ordinary English words. A plain "used ... think"
    #: is not a tool call ("I used to think that"), so these need the stronger
    #: evidence of an explicit ``tool`` suffix or a quote. Same collision §24.1
    #: had to bound for tool-name resolution, and it must be bounded in both
    #: directions or the detector accuses correct answers.
    _AMBIGUOUS_TOOL_WORDS = frozenset({"think", "search", "read", "write", "run"})

    @classmethod
    def _claimed_tool_names(cls, content: str, available: Sequence[str]) -> List[str]:
        """Tool names *content* says it used. Only names that were available.

        A local model regularly writes "the calculation has been completed using
        the calculator" and then stops, having never called anything. The
        metadata already grades that step ``none``, but the text the user reads
        asserts the work happened, so the claim has to be detected to be denied.

        Four bounds keep this from becoming guesswork:

        * **the name must have been available to the step**, so a sentence that
          happens to contain an unrelated word is not reported;
        * **a claim marker must accompany it** - a use-verb adjacent to the name
          ("using the calculator", "with the calculator tool", "I ran the
          calculator") or an attribution ("from the calculator", "by the
          calculator") - so a passing mention is not treated as a claim;
        * **advice is not a claim**: a modal ("you could use the calculator")
          makes the sentence a suggestion, so it is skipped;
        * **a word that is also ordinary English needs certainty**: for names in
          ``_AMBIGUOUS_TOOL_WORDS`` the sentence must say ``<name> tool``, quote
          the name, or use a call verb, so "I used to think that" is not read as
          a ``think`` claim.
        """
        text = (content or "").strip()
        if not text:
            return []
        found: List[str] = []
        for name in available:
            name = str(name or "").strip()
            if not name or name in found:
                continue
            # A use-verb (optionally negated) anywhere within a short span before
            # the name.
            verb = re.compile(
                r"\b(?:us(?:e|ed|ing)|via|with|through|ran|run|running|calling|"
                r"called|invok(?:e|ed|ing))\b[^.!?\n]{0,24}?\b"
                + re.escape(name)
                + r"\b",
                re.IGNORECASE,
            )
            # An attribution: "from the calculator", "by the calculator".
            attribution = re.compile(
                r"\b(?:from|by|per)\s+(?:the\s+)?" + re.escape(name) + r"\b",
                re.IGNORECASE,
            )
            explicit = re.compile(
                r"(?:\bthe\s+|\bcall\s+)?"
                + re.escape(name)
                + r"\s+tool\b|[`\"']"
                + re.escape(name)
                + r"[`\"']",
                re.IGNORECASE,
            )
            needs_explicit = name.lower() in cls._AMBIGUOUS_TOOL_WORDS
            claimed = False
            for match in verb.finditer(text):
                before = text[max(0, match.start() - 24) : match.start()].lower()
                if any(cue in before for cue in cls._SUGGESTION_CUES):
                    continue
                claimed = True
                break
            if not claimed and attribution.search(text):
                claimed = True
            if claimed and needs_explicit and not explicit.search(text):
                claimed = False
            if claimed:
                found.append(name)
        return found

    def _record_tool_claims(
        self, outcome: StepOutcome, result: OrchestrationResult
    ) -> None:
        """Flag prose that says a tool ran when none of its calls succeeded.

        Only *successful* calls count as having used a tool. A failed call is a
        real attempt and is already graded ``failed``; the defect this targets is
        the step that never called anything yet describes the tool's work.
        """
        if not outcome.content:
            return
        succeeded = {
            str(getattr(tool_result, "tool_name", "") or "")
            for tool_result in (getattr(outcome, "tool_results", None) or [])
            if getattr(tool_result, "success", None) is True
        }
        available = sorted(
            {
                str(getattr(tool, "spec", None).name)
                for tool in self._tools
                if getattr(getattr(tool, "spec", None), "name", None)
            }
            - succeeded
        )
        if not available:
            return
        claimed = self._claimed_tool_names(outcome.content, available)
        if not claimed:
            return
        outcome.claimed_tools = claimed
        names = ", ".join(claimed)
        result.needs_attention.append(
            f"step {outcome.step.index} says it used {names}, "
            "but no such tool call succeeded in this run"
        )

    def _evidence_free_tools(self) -> List[str]:
        """Names of tools whose output cannot attest anything.

        Declared by the tool itself (``contributes_evidence = False``), not by a
        list here, so a new scratchpad is classified where it is defined. A tool
        that does not declare the attribute is treated as evidence-bearing, which
        is the safe default: it keeps the stricter grade.
        """
        names: List[str] = []
        for tool in self._tools or []:
            if getattr(tool, "contributes_evidence", True) is not False:
                continue
            name = getattr(getattr(tool, "spec", None), "name", None)
            if isinstance(name, str) and name and name not in names:
                names.append(name)
        return names

    def _alternative_specialist(self, exclude: str, forbidden: Any = ()) -> str:
        """Pick a different registered specialist, preferring plain ones.

        *forbidden* names agents that already own another step in this plan.
        Skipping them keeps reassignment from silently running a dependent
        step's work ahead of its dependency.
        """
        blocked = set(forbidden) | {exclude}
        for key in ("simple", "native_react", "react"):
            if key not in blocked and self._agent_class(key):
                return key
        for key in self.specialist_keys():
            if key not in blocked:
                return key
        return ""

    # -- conflicts ---------------------------------------------------------
    def _detect_conflicts(self, outcomes: Sequence[StepOutcome]) -> List[str]:
        """Report steps that contradict each other about the same artifact.

        Only contradictions that can actually be checked are reported: two
        steps writing the *same path* with different sizes. That is a real
        disagreement, visible in data each tool already reports, so it cannot be
        a false alarm about prose. Judging free-text contradictions would need a
        second model and would be guesswork, so it is not claimed here.
        """
        writes: Dict[str, List[Tuple[int, int]]] = {}
        for outcome in outcomes:
            if not outcome.ok:
                continue
            for tool_result in getattr(outcome, "tool_results", None) or []:
                metadata = getattr(tool_result, "metadata", None)
                if not isinstance(metadata, Mapping):
                    continue
                path = metadata.get("path")
                size = metadata.get("size_bytes")
                if not isinstance(path, str) or not isinstance(size, int):
                    continue
                if getattr(tool_result, "success", None) is not True:
                    continue
                writes.setdefault(path, []).append((outcome.step.index, size))
        conflicts: List[str] = []
        for path, entries in writes.items():
            sizes = {size for _, size in entries}
            if len(sizes) > 1:
                detail = ", ".join(f"step {idx} wrote {size} bytes" for idx, size in entries)
                conflicts.append(f"{path}: {detail}")
        return conflicts

    def run(
        self,
        goal: str,
        *,
        history: Sequence[Message] = (),
        images: Sequence[Any] = (),
        planning_context: str = "",
        project: str = "",
        task_id: str = "",
        request_memory: Any = None,
        direct_chat: bool = False,
    ) -> OrchestrationResult:
        """Execute *goal* end to end, honouring step dependencies.

        *history* is the conversation the request arrived with (every message
        except the current one). Steps and synthesis see it, so a follow-up such
        as "and double that" is not answered as if the earlier turn never
        happened. Planning itself still works from *goal*: the planner prompt is
        deliberately narrow so a 2B model is not asked to summarise a transcript
        and produce strict JSON at the same time.

        *planning_context* is a small, already-trusted block of remembered
        decisions and past episodes from the request's project scope. It is
        handed to the planner for disambiguation only - never as steps and never
        as instructions - so a plan can use a previous decision without the
        memory store leaking into every prompt in full.

        *request_memory* is the already-retrieved :class:`RequestMemory` for
        this request. Its trust-filtered, project-scoped system block is used
        by a step only when that step's own retrieval found nothing, so the
        same fact the planner saw is available to the work that needs it.
        """
        goal = (goal or "").strip()
        task_id = task_id if isinstance(task_id, str) and task_id else new_task_id()
        project = project.strip() if isinstance(project, str) else ""
        if not goal:
            return OrchestrationResult(
                goal="",
                plan=Plan.single(""),
                answer="",
                needs_attention=["empty goal"],
                task_id=task_id,
                project=project,
            )
        vision_images, history = _prepare_vision_history(
            self._engine, self._engine_key, goal, history, images
        )
        if self._state_store is not None:
            existing = self._state_store.get_run(task_id)
            if existing is not None:
                if existing["status"] in {RUN_PENDING, RUN_RUNNING}:
                    raise WorkflowRunBusyError(
                        f"Workflow run {task_id} is already active "
                        f"(status={existing['status']}); resume or inspect it "
                        "instead of starting a duplicate run"
                    )
                raise WorkflowStateError(
                    f"Workflow run {task_id} already exists "
                    f"(status={existing['status']}); inspect or resume it "
                    "instead of starting a duplicate run"
                )
        run_started = time.perf_counter()
        keys = self.specialist_keys()
        default_agent = self._default_specialist()
        tool_names = [
            name
            for tool in self._tools
            if (name := getattr(getattr(tool, "spec", None), "name", ""))
        ]
        direct_agent = ""
        if direct_chat and self._state_store is None:
            direct_agent = self._direct_chat_agent()
        if direct_agent:
            # Simple conversational turns do not need a planner model call or
            # a tool-description prompt. This is a deterministic, heuristic
            # plan whose provenance is recorded as "heuristic"; every tool,
            # research, coding and multi-step request still goes through the
            # model planner below.
            plan = Plan.single(
                goal,
                source="heuristic",
                notes=(
                    "direct chat fast-path: planner bypassed for a simple "
                    "conversational request"
                ),
                agent=direct_agent,
                kind="general",
                acceptance="a direct conversational answer",
            )
        else:
            plan = self._planner.plan(
                goal,
                available_agents=keys,
                available_tools=tool_names,
                agent_hint=default_agent or "general",
                context=planning_context,
            )
        plan_done = time.perf_counter()
        plan_ms = round((plan_done - run_started) * 1000.0, 3)
        result = OrchestrationResult(
            goal=goal, plan=plan, task_id=task_id, project=project
        )
        if self._state_store is None:
            return self._execute_plan(
                plan,
                result,
                history=history,
                request_memory=request_memory,
                task_id=task_id,
                project=project,
                plan_ms=plan_ms,
            )

        # Durable path: persist the validated plan and its DAG definition, then
        # checkpoint every step through the coordinator's existing scheduler.
        run_id = task_id
        self._state_store.create_run(
            run_id=run_id,
            graph=plan_graph(plan),
            initial_input=goal,
            context={
                "orchestration": True,
                "plan_source": plan.source,
                "plan_notes": plan.notes,
                "project": project,
                "vision_required": bool(vision_images),
            },
            project=project,
        )
        result.run_id = run_id
        with self._state_store.execution_lock(run_id):
            self._state_store.transition_run(
                run_id, RUN_RUNNING, event="run_started"
            )
            return self._execute_plan(
                plan,
                result,
                history=history,
                request_memory=request_memory,
                task_id=task_id,
                project=project,
                plan_ms=plan_ms,
                run_id=run_id,
            )

    def _execute_plan(
        self,
        plan: Plan,
        result: OrchestrationResult,
        *,
        history: Sequence[Message] = (),
        request_memory: Any = None,
        task_id: str = "",
        project: str = "",
        plan_ms: float = 0.0,
        run_id: str = "",
        restored: Optional[Mapping[int, StepOutcome]] = None,
    ) -> OrchestrationResult:
        """Run a validated plan through the scheduler and synthesise an answer.

        Shared by :meth:`run` and :meth:`resume`. With no durable run id this is
        exactly the original in-memory execution path; with one, every attempted
        step is checkpointed and already-completed steps are supplied via
        *restored* rather than re-executed.
        """
        execute_started = time.perf_counter()
        goal = result.goal
        result.unavailable_agents = self.unavailable_specialists()
        candidates = available_models(self._engine, self._engine_key)
        vision_required = any(
            getattr(message, "images", None) for message in history
        )
        if vision_required:
            candidates = [
                model
                for model in candidates
                if model.local and model.supports_vision is True
            ]
            if not candidates:
                from openjarvis.vision.provider import VisionUnavailableError

                raise VisionUnavailableError(
                    "no available local model has confirmed vision capability"
                )
        if self._model_health is not None:
            # Drop only models this process measured as failing recently. A
            # model with no observation stays a candidate: no evidence is not
            # evidence of failure.
            health_filter = self._model_health.filter(candidates)
            candidates = health_filter.candidates
            result.model_health = health_filter.to_dict()
            if vision_required and not candidates:
                from openjarvis.vision.provider import VisionUnavailableError

                raise VisionUnavailableError(
                    "all confirmed local vision models are currently unhealthy"
                )
        # Shared history only - deliberately *not* the current goal. Each step
        # gets its own scoped instruction in ``step_inputs`` below. Measured
        # live: putting the whole user goal in the shared conversation made a
        # step whose goal was "compute 37*48" also perform the plan's second
        # step, so the dependent step doubled an already-doubled value (3552 ->
        # 7104) and synthesis doubled again (14,208). A step must not see work
        # that belongs to another step.
        conversation = Conversation(max_messages=24)
        # The step agent supplies its own system prompt/persona; replaying a
        # previous one would stack two sets of instructions in front of the
        # model. Only the user/assistant turns belong in shared memory.
        history_messages = [
            message
            for message in history
            if getattr(message, "role", None) != Role.SYSTEM
        ]
        if len(history_messages) > 24:
            image_ids = {
                id(message)
                for message in history_messages
                if getattr(message, "images", None)
            }
            if image_ids:
                # Conversation's sliding window would drop the attached image
                # from an older turn; it is mandatory context for this vision
                # request, so keep image-bearing messages plus the newest
                # remaining turns within the same bound.
                remaining_budget = max(0, 24 - len(image_ids))
                recent = [
                    message
                    for message in history_messages
                    if id(message) not in image_ids
                ]
                recent = recent[-remaining_budget:] if remaining_budget else []
                keep_ids = image_ids | {id(message) for message in recent}
                history_messages = [
                    message
                    for message in history_messages
                    if id(message) in keep_ids
                ]
        for message in history_messages:
            conversation.add(message)

        completed: Dict[int, StepOutcome] = dict(restored or {})
        pending: List[PlanStep] = [
            step for step in plan.steps if step.index not in completed
        ]
        # Agents the plan assigns to its own steps. Reassignment must not borrow
        # one of these: that would run another step's work out of order.
        plan_agents = frozenset(step.agent for step in plan.steps if step.agent)

        on_step_start: Optional[Callable[[PlanStep, str], None]] = None
        on_step_finish: Optional[Callable[[PlanStep, StepOutcome], None]] = None
        if self._state_store is not None and run_id:

            def _checkpoint_start(step: PlanStep, step_input: str) -> None:
                self._state_store.start_attempt(
                    run_id,
                    step_node_id(step.index),
                    input_text=step_input,
                )

            def _checkpoint_finish(step: PlanStep, outcome: StepOutcome) -> None:
                self._persist_step_outcome(run_id, step, outcome)

            on_step_start = _checkpoint_start
            on_step_finish = _checkpoint_finish

        guard = 0
        max_rounds = len(pending) + 2
        cancelled = False

        while pending and guard < max_rounds:
            guard += 1
            if (
                self._state_store is not None
                and run_id
                and self._state_store.is_cancelled(run_id)
            ):
                cancelled = True
                # cancel_run already persisted remaining non-running steps as
                # CANCELLED. Include them in the result so the missing work is
                # explicit rather than a silently shorter step list.
                stored_steps = {
                    row["node_id"]: row
                    for row in self._state_store.get_steps(run_id)
                }
                for step in pending:
                    row = stored_steps.get(step_node_id(step.index))
                    if row is None or row["status"] != STEP_CANCELLED:
                        continue
                    outcome = StepOutcome(
                        step=step,
                        agent="",
                        cancelled=True,
                        error=row["error"] or "run cancelled",
                        correlation_id=make_correlation_id(
                            task_id=task_id, step_index=step.index
                        ),
                    )
                    completed[step.index] = outcome
                    result.steps.append(outcome)
                result.needs_attention.append(
                    "run cancelled; remaining steps were not executed"
                )
                pending = []
                break
            ready, blocked = self._ready_steps(pending, completed)

            for step in sorted(blocked, key=lambda s: s.index):
                reason = self._blocked_reason(step, completed)
                outcome = _annotate_failure(
                    StepOutcome(
                        step=step,
                        agent="",
                        blocked=True,
                        error=reason,
                        correlation_id=make_correlation_id(
                            task_id=task_id, step_index=step.index
                        ),
                    )
                )
                completed[step.index] = outcome
                result.steps.append(outcome)
                result.needs_attention.append(f"step {step.index} blocked: {reason}")
                # A blocked step has no tool call to mint a receipt, so record
                # one explicitly. Partial completion must be visible as missing
                # work, not as a silently shorter receipt list.
                record_receipt(
                    blocked_receipt(
                        step_index=step.index,
                        reason=reason,
                        agent="",
                        project=project,
                        task_id=task_id,
                    )
                )
                self._persist_blocked_step(run_id, step, reason)

            pending = [
                step
                for step in pending
                if step.index not in completed
            ]
            if not ready:
                if not blocked:
                    # Every remaining step depends on something that is neither
                    # finished nor runnable. Never spin: report it as a plan
                    # defect instead of looping forever.
                    for step in pending:
                        reason = "unresolved dependency in plan"
                        outcome = _annotate_failure(
                            StepOutcome(
                                step=step,
                                agent="",
                                blocked=True,
                                error=reason,
                                correlation_id=make_correlation_id(
                                    task_id=task_id, step_index=step.index
                                ),
                            )
                        )
                        completed[step.index] = outcome
                        result.steps.append(outcome)
                        result.needs_attention.append(
                            f"step {step.index} blocked: {reason}"
                        )
                        record_receipt(
                            blocked_receipt(
                                step_index=step.index,
                                reason=reason,
                                agent="",
                                project=project,
                                task_id=task_id,
                            )
                        )
                        self._persist_blocked_step(run_id, step, reason)
                    pending = []
                continue

            step_inputs = {
                step.index: self._step_input(step, plan, completed) for step in ready
            }
            relaxed_by_step = {
                step.index: self._fallback_relaxation(step, completed) for step in ready
            }
            parallel_ok, why_serial = self._parallel_safe(ready, candidates)
            if not parallel_ok and len(ready) > 1:
                # Prevent simultaneous model loads from thrashing the card.
                # Recorded at debug because it is a performance decision, not a
                # problem the run needs the user to resolve.
                logger.debug(
                    "running %d ready steps serially: %s", len(ready), why_serial
                )
            outcomes = self._run_group(
                ready,
                candidates,
                conversation,
                plan_agents,
                turn_goal=goal,
                step_inputs=step_inputs,
                task_id=task_id,
                project=project,
                request_memory=request_memory,
                allow_parallel=parallel_ok,
                on_step_start=on_step_start,
                on_step_finish=on_step_finish,
            )
            # Only claim concurrency when it actually happened. With
            # ``max_parallel == 1`` or a residency guard that forced serial
            # execution, the group is run serially, and recording a "parallel
            # group" would be a claim the run cannot back up.
            if len(outcomes) > 1 and self._max_parallel > 1 and parallel_ok:
                result.parallel_groups.append(
                    [outcome.step.index for outcome in outcomes]
                )
            for outcome in sorted(outcomes, key=lambda o: o.step.index):
                completed[outcome.step.index] = outcome
                result.steps.append(outcome)
                self._record_outcome_report(
                    result,
                    outcome,
                    relaxed_by_step.get(outcome.step.index) or (),
                )
            pending = [step for step in pending if step.index not in completed]

        steps_done = time.perf_counter()
        if self._model_health is not None:
            # A step that raised or was blocked never reached the model; a step
            # whose *tool* failed did. Judging on ``error``/``blocked`` keeps a
            # tool failure from being recorded as a model outage.
            self._model_health.observe_outcomes(
                result.steps,
                engine_key=self._engine_key,
                success=lambda outcome: not outcome.error and not outcome.blocked,
                # The engine's own counters: this is what lets the next run price
                # a reload instead of discovering it 20 s into a step.
                metrics=lambda outcome: {
                    "load_ms": outcome.perf.get("load_ms"),
                    "decode_ms_per_token": outcome.perf.get("decode_ms_per_token"),
                },
            )
        result.steps.sort(key=lambda outcome: outcome.step.index)
        result.conflicts = self._detect_conflicts(result.steps)
        for conflict in result.conflicts:
            result.needs_attention.append(f"conflicting results: {conflict}")

        if (
            self._state_store is not None
            and run_id
            and self._state_store.is_cancelled(run_id)
        ):
            cancelled = True
        synthesis_usage: Dict[str, int] = {}
        if cancelled:
            completed_count = sum(
                1
                for outcome in result.steps
                if outcome.ok and not outcome.blocked and not outcome.cancelled
            )
            result.answer = (
                f"Run cancelled after {completed_count} of {len(plan.steps)} "
                "step(s). Completed work is preserved; remaining steps were not "
                "executed."
            )
            result.synthesis = {"performed": False, "reason": "run cancelled"}
            if not any(
                "cancel" in note.lower() for note in result.needs_attention
            ):
                result.needs_attention.append(
                    "run cancelled; remaining steps were not executed"
                )
        else:
            # Sources are assessed before synthesis, because the material handed
            # to the synthesiser is where rejection has to happen: a source
            # quoted into the final prose cannot be taken back afterwards.
            assessment = assess_sources(self._all_tool_results(result), result.goal)
            if vision_required and not any(
                outcome.vision_inference_succeeded for outcome in result.steps
            ):
                result.answer = (
                    "I couldn't inspect the attached image because no Vision "
                    "inference completed successfully."
                )
                result.synthesis = {
                    "performed": False,
                    "reason": "no successful image-bearing agent inference",
                }
                synthesis_usage = {}
                result.needs_attention.append(
                    "No image-grounded agent inference succeeded; synthesis was "
                    "skipped."
                )
            else:
                result.answer, synthesis_usage = self._synthesise(result, assessment)
                result.synthesis = self._check_answer(result)
            result.answer = self._add_consistency_caveat(result)
            result.answer = self._add_tool_claim_caveat(result)
            result.answer = self._add_evidence_caveat(result)
            result.answer = self._add_memory_caveat(result, request_memory)
            # Receipt honesty: a sentence saying the work was "verified" is the
            # model's own text unless a tool call carried a trusted receipt.
            result.answer = self._add_verification_claim_caveat(result)
            # Research honesty: a URL that only appeared in a search response was
            # not read. Recorded even when nothing is wrong, so "all citations
            # were retrieved" is a measured statement rather than silence.
            research = check_research(result.answer, self._all_tool_results(result))
            result.research = research.to_dict()
            notice = research.caveat()
            if notice:
                result.answer = f"{result.answer.rstrip()}\n\n{notice}"
            # Was each source *about* the question, and does each claim in the
            # delivered answer have a retrieved passage behind it? Measured from
            # the same receipts and tool content as the check above, never prose.
            if assessment.checked:
                attach_claims(assessment, result.answer)
                result.research_quality = assessment.to_dict()
        for outcome in result.steps:
            for key, value in outcome.usage.items():
                result.usage[key] = result.usage.get(key, 0) + value
        for key, value in synthesis_usage.items():
            result.usage[key] = result.usage.get(key, 0) + value
        if self._state_store is not None and run_id:
            self._finalize_run(run_id, result)
        finished = time.perf_counter()
        result.timings = {
            "plan_ms": plan_ms,
            "steps_ms": round((steps_done - execute_started) * 1000.0, 3),
            "synthesis_ms": round((finished - steps_done) * 1000.0, 3),
            "total_ms": round(
                plan_ms + (finished - execute_started) * 1000.0, 3
            ),
        }
        return result

    def _persist_blocked_step(
        self, run_id: str, step: PlanStep, reason: str
    ) -> None:
        if self._state_store is None or not run_id:
            return
        self._state_store.transition_step(
            run_id,
            step_node_id(step.index),
            STEP_BLOCKED,
            error=reason,
            output=f"Blocked: {reason}",
            event="blocked",
        )

    def _persist_step_outcome(
        self, run_id: str, step: PlanStep, outcome: StepOutcome
    ) -> None:
        """Checkpoint one completed (or refused) step into the shared store."""
        if self._state_store is None or not run_id:
            return
        node_id = step_node_id(step.index)
        if outcome.blocked:
            self._state_store.transition_step(
                run_id,
                node_id,
                STEP_BLOCKED,
                error=outcome.error or "step was blocked",
                output=outcome.content or "",
                event="blocked",
            )
            return
        success = outcome.ok
        verification_failed = _verification_failed(outcome)
        if verification_failed:
            verification_status = VerificationStatus.VERIFICATION_FAILED.value
        elif outcome.verified > 0 and outcome.failed == 0:
            verification_status = VerificationStatus.VERIFIED.value
        else:
            verification_status = VerificationStatus.NOT_VERIFIED.value
        if success:
            status = STEP_SUCCEEDED
        elif verification_failed:
            status = STEP_VERIFICATION_FAILED
        else:
            status = STEP_FAILED
        error = "" if success else (
            outcome.error or outcome.tool_error or "step did not succeed"
        )
        self._state_store.persist_step_result(
            run_id,
            node_id,
            status=status,
            success=success,
            output=outcome.content,
            raw_output=outcome.content,
            tainted=False,
            duration_seconds=max(0.0, float(outcome.duration_ms) / 1000.0),
            verification_status=verification_status,
            metadata=serialize_outcome_metadata(outcome),
            tool_results=[
                serialize_tool_result(tool_result)
                for tool_result in (outcome.tool_results or [])
            ],
            error=error,
        )

    def _finalize_run(self, run_id: str, result: OrchestrationResult) -> None:
        if self._state_store is None or not run_id:
            return
        current = self._state_store.get_run(run_id)
        if current is not None and current["status"] == RUN_CANCELLED:
            # Cancellation is a terminal user decision: never overwrite it with
            # a later completion status.
            return
        failed = [
            outcome
            for outcome in result.steps
            if not outcome.ok and not outcome.blocked
        ]
        blocked = [outcome for outcome in result.steps if outcome.blocked]
        if failed:
            status = RUN_FAILED
            first = failed[0]
            reason = (
                f"step {first.step.index} failed: "
                f"{first.error or first.tool_error or 'step did not succeed'}"
            )
        elif blocked:
            status = RUN_BLOCKED
            first = blocked[0]
            reason = (
                f"step {first.step.index} blocked: "
                f"{first.error or 'step was not attempted'}"
            )
        else:
            status = RUN_SUCCEEDED
            reason = ""
        self._state_store.transition_run(
            run_id,
            status,
            error=reason,
            event=f"run_{status.lower()}",
        )

    def _record_outcome_report(
        self,
        result: OrchestrationResult,
        outcome: StepOutcome,
        relaxed: Sequence[int] = (),
    ) -> None:
        """Add the honest attention notes for one finished step outcome."""
        if relaxed:
            outcome.relaxed_dependencies = list(relaxed)
            names = ", ".join(f"step {d}" for d in relaxed)
            result.needs_attention.append(
                f"step {outcome.step.index} ran as a fallback after "
                f"{names} failed; the dependency was relaxed because the "
                "step exists to handle that failure"
            )
        if outcome.blocked:
            reason = outcome.error or "step was not attempted"
            result.needs_attention.append(
                f"step {outcome.step.index} blocked: {reason}"
            )
        elif not outcome.ok:
            reason = (
                outcome.tool_error
                or outcome.error
                or "step did not succeed"
            )
            result.needs_attention.append(
                f"step {outcome.step.index} ({outcome.agent or 'unassigned'}) "
                f"failed: {reason}"
            )
            blocked_retry = outcome.recovery.get("retry_blocked")
            if isinstance(blocked_retry, dict) and blocked_retry.get("message"):
                result.needs_attention.append(
                    f"step {outcome.step.index} was not retried: "
                    f"{blocked_retry['message']}"
                )
        elif outcome.unverified and not outcome.verified and not outcome.failed:
            result.needs_attention.append(
                f"step {outcome.step.index} ran {outcome.unverified} tool "
                "call(s) with no independent verification"
            )
        elif (
            outcome.ok
            and not outcome.tool_results
            and outcome.step.dependencies
            and _looks_arithmetic(outcome.step.goal)
        ):
            # Measured live: a dependent "double the previous result"
            # step answered 3552 in prose with zero tool calls. The run
            # then offered step 1's value as the only verified result
            # and still exited 0, which reads as "the task finished".
            # This step declared a calculation on a verified input; it
            # produced no receipt, so the run is unresolved.
            result.needs_attention.append(
                f"step {outcome.step.index} needed a calculation from an "
                "earlier verified result but called no tool; its answer "
                "is unverified"
            )
        if outcome.abandoned_tool:
            # Recovery by dropping the tool is not a repair. Say so, with
            # the reason the tool was dropped in the first place.
            reason = outcome.prior_failure or "the earlier tool call failed"
            result.needs_attention.append(
                f"step {outcome.step.index} recovered without using a tool "
                f"({reason}); its answer is not verified"
            )
        self._record_tool_claims(outcome, result)

    def resume(
        self,
        run_id: str,
        *,
        retry_steps: Optional[Sequence[Any]] = None,
        approval_reason: str = "",
        history: Sequence[Message] = (),
        images: Sequence[Any] = (),
        request_memory: Any = None,
        project: str = "",
        task_id: str = "",
    ) -> OrchestrationResult:
        """Resume a persisted orchestration run safely.

        Succeeded steps are restored from their checkpoints and never re-executed.
        A step interrupted mid-action, or one that failed after starting, requires
        explicit review and approval (named in *retry_steps* with a non-empty
        *approval_reason*); until then the run is moved to ``NEEDS_REVIEW`` and
        :class:`WorkflowResumeBlockedError` is raised. Restored tool evidence is
        re-graded deny-by-default: process-bound receipts are gone, so previously
        verified calls become unverified rather than manufacturing proof.
        """
        if not isinstance(run_id, str) or not run_id.strip():
            raise WorkflowStateError("A workflow run id is required")
        run_id = run_id.strip()
        if self._state_store is None:
            self._state_store = WorkflowRunStore()
        store = self._state_store
        run = store.get_run(run_id)
        if run is None:
            raise WorkflowStateError(f"Workflow run not found: {run_id}")
        if run["status"] == RUN_CANCELLED:
            raise WorkflowStateError(
                f"Workflow run {run_id} was cancelled and cannot be resumed"
            )
        try:
            saved_context = json.loads(run.get("context_json") or "{}")
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError("Saved orchestration context is corrupt") from exc
        if not isinstance(saved_context, Mapping):
            raise WorkflowStateError("Saved orchestration context is not an object")
        stored_vision = bool(saved_context.get("vision_required", False))
        history_has_images = any(
            getattr(message, "images", None) for message in history
        )
        if stored_vision and not images and not history_has_images:
            raise WorkflowStateError(
                "This run used an attached image; reattach it to safely resume."
            )
        goal = str(run.get("initial_input") or "")
        if images or history_has_images:
            _validated, history = _prepare_vision_history(
                self._engine, self._engine_key, goal, history, images
            )
        plan, graph = plan_from_run(run)
        store.verify_definition(run_id, graph)
        with store.execution_lock(run_id):
            run = store.verify_definition(run_id, graph)
            if run["status"] == RUN_SUCCEEDED:
                raise WorkflowStateError(
                    f"Workflow run {run_id} already succeeded"
                )
            if run["status"] == RUN_CANCELLED:
                raise WorkflowStateError(
                    f"Workflow run {run_id} was cancelled and cannot be resumed"
                )
            if run["status"] == RUN_RUNNING:
                store.recover_stale_steps(run_id)
                store.transition_run(run_id, RUN_INTERRUPTED, event="recovered")
            # Every orchestration step is an action that can have external
            # effects, so a step that failed after starting cannot be retried
            # until a person has inspected it.
            for step in store.get_steps(run_id):
                if step["status"] not in {STEP_FAILED, STEP_VERIFICATION_FAILED}:
                    continue
                store.transition_step(
                    run_id,
                    step["node_id"],
                    STEP_NEEDS_REVIEW,
                    error=(
                        "The step failed after it started; its external effect "
                        "cannot be ruled out. Inspect before retrying."
                    ),
                    event="recovery_review_required",
                )
            persisted_ids = {
                step["node_id"] for step in store.get_steps(run_id)
            }
            normalized_retry: set[str] = set()
            for raw_node in retry_steps or ():
                node_id = ""
                if isinstance(raw_node, int) and not isinstance(raw_node, bool):
                    node_id = step_node_id(raw_node)
                elif isinstance(raw_node, str):
                    candidate = raw_node.strip()
                    if candidate.isdigit():
                        node_id = step_node_id(int(candidate))
                    else:
                        node_id = candidate
                if not node_id or node_id not in persisted_ids:
                    raise WorkflowStateError(
                        "Unknown orchestration step(s): "
                        + ", ".join(str(item) for item in (retry_steps or ()))
                    )
                normalized_retry.add(node_id)
            for node_id in sorted(normalized_retry):
                store.approve_retry(run_id, node_id, approval=approval_reason)
            unresolved = sorted(
                step["node_id"]
                for step in store.get_steps(run_id)
                if step["status"] == STEP_NEEDS_REVIEW
            )
            if unresolved:
                current = store.get_run(run_id)
                if current is not None and current["status"] != RUN_NEEDS_REVIEW:
                    if current["status"] == RUN_PENDING:
                        # PENDING cannot transition directly to NEEDS_REVIEW.
                        store.transition_run(
                            run_id,
                            RUN_FAILED,
                            error="review required",
                            event="recovered",
                        )
                    store.transition_run(
                        run_id,
                        RUN_NEEDS_REVIEW,
                        error="Uncertain action outcomes require review.",
                        event="review_required",
                    )
                raise WorkflowResumeBlockedError(
                    "Cannot safely resume; inspect and explicitly approve retry for: "
                    + ", ".join(unresolved)
                )
            store.reset_blocked_for_recheck(run_id)
            current = store.get_run(run_id)
            if current is None:
                raise WorkflowStateError(f"Workflow run not found: {run_id}")
            if current["status"] == RUN_RUNNING:
                store.transition_run(run_id, RUN_INTERRUPTED, event="recovered")
            store.transition_run(run_id, RUN_RUNNING, event="resume_started")

            records = {
                step["node_id"]: step for step in store.get_steps(run_id)
            }
            resolved_task_id = (
                task_id if isinstance(task_id, str) and task_id else run_id
            )
            resolved_project = (
                project.strip()
                if isinstance(project, str) and project.strip()
                else str(run.get("project") or "")
            )
            goal = str(run.get("initial_input") or plan.goal or "")
            result = OrchestrationResult(
                goal=goal,
                plan=plan,
                task_id=resolved_task_id,
                project=resolved_project,
                run_id=run_id,
            )
            completed: Dict[int, StepOutcome] = {}
            for plan_step in plan.steps:
                node_id = step_node_id(plan_step.index)
                row = records.get(node_id)
                if row is None:
                    raise WorkflowStateError(
                        f"Saved orchestration step missing: {node_id}"
                    )
                if row["status"] != STEP_SUCCEEDED:
                    continue
                outcome = restore_step_outcome(plan_step, row)
                # Recompute with the deny-by-default resolver. Stored counts and
                # verified values are audit data only and are never trusted.
                (
                    outcome.verified,
                    outcome.failed,
                    outcome.unverified,
                ) = _tool_counts(
                    outcome, evidence_free=self._evidence_free_tools()
                )
                outcome.verified_values = verified_numeric_outputs(
                    outcome.tool_results
                )
                completed[plan_step.index] = outcome
                result.steps.append(outcome)
                self._record_outcome_report(result, outcome)
            if any(outcome.tool_results for outcome in completed.values()):
                result.needs_attention.append(
                    "restored steps were evaluated from saved records without "
                    "in-process verification receipts; their tool calls are "
                    "reported unverified until re-checked"
                )
            return self._execute_plan(
                plan,
                result,
                history=history,
                request_memory=request_memory,
                task_id=resolved_task_id,
                project=resolved_project,
                plan_ms=0.0,
                run_id=run_id,
                restored=completed,
            )

    def _add_tool_claim_caveat(self, result: OrchestrationResult) -> str:
        """Deny a tool claim in the text the user actually reads.

        ``needs_attention`` is real but tucked into the X-Ray; the answer is what
        a user believes. Measured live, a step answered "the computation has been
        completed using the calculator:" with no number and no tool call. Leaving
        that sentence untouched and only marking a collapsed footer would let the
        false claim stand.

        The model's words are not rewritten - that would be inventing. One
        machine-generated sentence is appended, naming the tool that did not run,
        so the reader is told which part of the answer is the model's own text.
        """
        claimed = sorted(
            {name for outcome in result.steps for name in outcome.claimed_tools}
        )
        if not claimed:
            return result.answer
        note = (
            "Note: no "
            + " or ".join(claimed)
            + " call succeeded in this run, so any result above attributed to it "
            "is the model's own text, not a tool result."
        )
        answer = (result.answer or "").rstrip()
        return f"{answer}\n\n{note}" if answer else note

    def _add_verification_claim_caveat(self, result: OrchestrationResult) -> str:
        """Link the final answer's verification wording to the run's receipts.

        The answer is what the user believes; a sentence saying the result was
        "verified" when no tool call carried a trusted receipt is the model's own
        text. The words are kept and one machine-generated note is appended, the
        same way the other consistency checks handle a mismatch.
        """
        verified = sum(int(getattr(outcome, "verified", 0) or 0) for outcome in result.steps)
        failed = sum(int(getattr(outcome, "failed", 0) or 0) for outcome in result.steps)
        unverified = sum(
            int(getattr(outcome, "unverified", 0) or 0) for outcome in result.steps
        )
        check = check_verification_claims(
            result.answer,
            verified_tools=verified,
            failed_tools=failed,
            unverified_tools=unverified,
        )
        result.verification_claims = check.to_dict()
        if check.consistent:
            return result.answer
        caveat = check.caveat()
        answer = (result.answer or "").rstrip()
        return f"{answer}\n\n{caveat}" if answer else caveat

    #: Phrases that deny the run had usable evidence. Deliberately about the
    #: whole run ("no alternative source", "none of the results"), not about one
    #: call: "no data was retrieved from that URL" is a true statement about a
    #: failed step and must not trigger anything.
    _EVIDENCE_DENIALS = (
        "no alternative source",
        "no fallback source",
        "no alternative was",
        "no fallback was",
        "no results were provided",
        "no results were available",
        "none of the results",
        "no source was available",
        "no available source",
    )

    def _add_evidence_caveat(self, result: OrchestrationResult) -> str:
        """Refuse an answer that denies evidence the run actually has.

        Measured live: an unreachable primary failed, the alternative step then
        fetched the page and verified its reading, and the synthesised answer
        still said "no alternative source was provided in the results" - denying
        its own record. The reader got a failure report instead of the reading
        that had been retrieved.

        Only a receipt-backed contradiction triggers this: at least one step must
        have verified a call, and the denial must be about the run's evidence
        rather than one URL. The model's words are kept; the evidence is quoted
        beneath them and labelled as a tool result.
        """
        answer = str(result.answer or "")
        lowered = answer.lower()
        if not any(phrase in lowered for phrase in self._EVIDENCE_DENIALS):
            return answer
        established = ""
        for outcome in result.steps:
            if not outcome.verified:
                continue
            quoted = _tool_evidence_summary(outcome.tool_results)
            if quoted:
                established = quoted
                break
        if not established:
            return answer
        note = (
            "Correction: the answer above says no usable result was available, "
            "but a tool call in this run did succeed and verified this: "
            f"{established[:400]}"
        )
        stripped = answer.rstrip()
        return f"{stripped}\n\n{note}" if stripped else note

    #: Phrases that deny the run had any answer at all.
    _NO_ANSWER_DENIALS = (
        "no direct answer",
        "no answer can be",
        "cannot be given",
        "cannot be derived",
        "cannot be provided",
        "no verified values",
        "unable to answer",
        "no specific information",
        "no information is available",
        "no information was",
        "there is no information",
    )

    #: A remembered fact line, as the memory block renders it.
    _MEMORY_FACT_LINE = re.compile(r"^-\s+(?P<text>.+?)\s+\(fact,\s+source:", re.MULTILINE)

    #: Words that name no subject on their own, so sharing one is not a match.
    _SUBJECT_STOPWORDS = frozenset(
        """
        about above after again against also another answer answers around
        because been before being both cannot could does doing done down during
        each either else even ever every from further have having here itself
        just keep like made make many more most much must need needs neither
        never only other otherwise over own same shall should since some still
        such than that their them then there these they this those though
        through under until upon very want wants well were what when where
        whether which while will with within without would your yourself
        """.split()
    )

    @classmethod
    def _subject_terms(cls, text: str) -> set:
        """Lowercase subject tokens: numbers and ordinary words of 4+ letters."""
        terms = set()
        for token in re.findall(r"[a-z0-9][a-z0-9+#._-]*", str(text or "").lower()):
            token = token.strip("._-")
            if not token:
                continue
            if token.isdigit() or (
                len(token) >= 4 and token not in cls._SUBJECT_STOPWORDS
            ):
                terms.add(token)
        return terms

    def _add_memory_caveat(
        self, result: OrchestrationResult, request_memory: Any
    ) -> str:
        """Answer from a remembered fact when the run denies having an answer.

        Measured live on L5: the request retrieved the trusted fact "the atlas
        staging database is PostgreSQL 16" and the planner saw it, but the step
        hunted for a tool instead, so the delivered answer was "no direct answer
        can be given because Step 1 failed... there are no verified values".
        The system had the answer in hand and told the user it had nothing.

        Two conditions keep this narrow: the request must carry a memory block,
        and **no** step may have verified a tool call (a tool result outranks
        memory). The fact is quoted from the already trust-filtered,
        project-scoped block and labelled as memory, not as a tool result.

        The same block is used for the opposite failure. Measured live on the
        same scenario: the step answered "The Atlas staging environment typically
        uses Amazon Aurora Postgres", a guess with no tool behind it, while the
        memory it was handed said PostgreSQL 16. An answer that *talks about* a
        remembered subject, without any verification, and omits the value memory
        holds is corrected the same way - two calls to "no answer" and "an
        invented answer" are the same problem from the reader's side.
        """
        message = getattr(request_memory, "message", None)
        content = str(getattr(message, "content", "") or "") if message else ""
        if not content.strip():
            return result.answer
        if any(outcome.verified for outcome in result.steps):
            return result.answer
        answer = str(result.answer or "")
        facts = [
            match.group("text").strip()
            for match in self._MEMORY_FACT_LINE.finditer(content)
        ]
        if not facts:
            return answer

        lowered = answer.lower()
        if any(phrase in lowered for phrase in self._NO_ANSWER_DENIALS):
            quoted = "; ".join(facts[:2])
            note = (
                "Remembered fact"
                + ("s" if len(facts) > 1 else "")
                + " from this project's memory, not a tool result: "
                + quoted
                + "."
            )
            return self._append_note(answer, note)

        # The answer speaks about a remembered subject but leaves out what
        # memory records for it. Requiring two shared subject terms keeps this
        # off unrelated questions asked in the same project.
        goal_terms = self._subject_terms(result.goal)
        answer_terms = self._subject_terms(answer)
        for fact in facts:
            fact_terms = self._subject_terms(fact)
            if len(fact_terms & answer_terms) < 2:
                continue
            omitted = fact_terms - goal_terms - answer_terms
            if not omitted:
                continue
            note = (
                "Correction: no tool verified an answer in this run, and this "
                "project's memory records something different: "
                + fact
                + "."
            )
            return self._append_note(answer, note)
        return answer

    @staticmethod
    def _append_note(answer: str, note: str) -> str:
        stripped = str(answer or "").rstrip()
        return f"{stripped}\n\n{note}" if stripped else note

    # -- synthesis ---------------------------------------------------------
    @staticmethod
    def _all_tool_results(result: OrchestrationResult) -> list:
        """Return every tool result from every step, in step order."""
        return [
            tool_result
            for outcome in result.steps
            for tool_result in outcome.tool_results
        ]

    def _check_answer(self, result: OrchestrationResult) -> Dict[str, Any]:
        """Compare the synthesised answer with the run's verified tool values.

        Only arithmetic runs are checked (every verified receipt numeric). The
        result is recorded even when consistent, so a surface can say the check
        happened instead of implying it from silence.
        """
        tool_results = [
            tool_result
            for outcome in result.steps
            for tool_result in outcome.tool_results
        ]
        if not arithmetic_evidence(tool_results):
            return {}
        values = verified_numeric_outputs(tool_results)
        check = check_synthesis(
            result.answer,
            verified_values=values,
            task_values=[value for _, value in numbers_in(result.goal)],
        )
        payload = check.to_dict()
        if check.checked and not check.consistent:
            # The model's sentence is not shown as the answer. It is withheld
            # and replaced below with the verified values, so no number it
            # invented can be read as the result of a verified call. This is a
            # resolved run: the delivered answer is fully grounded.
            payload["withheld"] = True
        return payload

    def _verified_only_answer(self, result: OrchestrationResult) -> str:
        """Build an answer exclusively from verified tool values.

        Every number here came from a receipt. The wording is machine-generated
        and labelled as such; nothing is inferred from the model's prose.

        Only the *last* step's value may be called final. When that step
        produced no verified value (a dropped tool, a blocked step), saying
        "final verified result: <an earlier value>" would answer a two-step
        question with step 1's number and present it as the conclusion.
        """
        lines: List[str] = []
        for outcome in result.steps:
            if not outcome.verified_values:
                continue
            values = ", ".join(format_number(v) for v in outcome.verified_values)
            lines.append(f"- step {outcome.step.index}: {values}")
        body = "Verified results:\n" + "\n".join(lines) if lines else "Verified results: none."
        last = max(result.steps, key=lambda item: item.step.index, default=None)
        if last is not None and last.verified_values:
            body += (
                "\n\nFinal verified result: "
                f"{format_number(last.verified_values[-1])}"
            )
        elif lines:
            body += (
                "\n\nNo verified value covers the final step, so there is no "
                "final verified result."
            )
        return body

    def _add_consistency_caveat(self, result: OrchestrationResult) -> str:
        """Withhold model text that contradicts the receipts.

        Measured live: every receipt said ``1776`` and ``3552`` and the model
        still wrote ``7104`` (or ``14,208``) because it doubled again at
        synthesis. The model's sentence is not shown as fact; the verified
        values are, and the disagreement is stated plainly.
        """
        check = result.synthesis or {}
        if not check.get("checked") or check.get("consistent", True):
            return result.answer
        stated = ", ".join(check.get("conflicts") or ["a value"])
        notice = (
            f"Verification notice: the model's synthesis stated {stated}, which "
            "matches no independently verified tool result, so it was withheld."
        )
        verified = self._verified_only_answer(result)
        return f"{notice}\n\n{verified}" if verified else notice

    @staticmethod
    def _step_sources(outcome: StepOutcome) -> List[str]:
        """URLs and paths this step actually retrieved, from tool metadata.

        Provenance, not prose: only a successful call's recorded url/path is
        listed, so the synthesiser can cite what was read instead of guessing.
        """
        sources: List[str] = []
        for tool_result in getattr(outcome, "tool_results", None) or []:
            if getattr(tool_result, "success", None) is not True:
                continue
            metadata = getattr(tool_result, "metadata", None)
            if not isinstance(metadata, Mapping):
                continue
            for key in ("final_url", "url", "requested_url", "path"):
                value = metadata.get(key)
                if isinstance(value, str) and value and value not in sources:
                    sources.append(value)
        return sources

    def _stream_synthesis(
        self,
        messages: List[Message],
        token_callback: Callable[[str], None],
        result: OrchestrationResult,
    ) -> Optional[str]:
        """Stream the synthesis answer token by token when the engine can.

        Returns the assembled text, or ``None`` when the engine has no usable
        stream so the caller falls back to the existing blocking ``generate``.
        Partially emitted tokens are never discarded silently: if the stream
        breaks after emitting, whatever was produced is returned rather than
        regenerating and duplicating it.
        """
        collected: List[str] = []

        async def _consume() -> Any:
            model = self._model
            gen = self._engine.stream(
                messages,
                model=model,
                temperature=0.2,
                max_tokens=800,
            )
            if inspect.isawaitable(gen):
                gen = await gen
            if hasattr(gen, "__aiter__"):
                async for token in gen:
                    if token:
                        collected.append(str(token))
                        token_callback(str(token))
            else:
                for token in gen:
                    if token:
                        collected.append(str(token))
                        token_callback(str(token))

        try:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                asyncio.run(_consume())
            else:
                import threading

                error: List[BaseException] = []

                def _runner() -> None:
                    try:
                        asyncio.run(_consume())
                    except BaseException as exc:  # noqa: BLE001
                        error.append(exc)

                thread = threading.Thread(target=_runner, daemon=True)
                thread.start()
                thread.join()
                if error:
                    raise error[0]
        except Exception as exc:  # noqa: BLE001 - fall back to blocking generate
            if not collected:
                logger.debug("Synthesis token stream unavailable: %s", exc)
                return None
            logger.warning("Synthesis token stream ended early: %s", exc)
        content = "".join(collected).strip()
        if not content:
            return None
        return content

    def _synthesise(
        self,
        result: OrchestrationResult,
        assessment: Any = None,
    ) -> Tuple[str, Dict[str, int]]:
        completed = [s for s in result.steps if s.content]
        if not completed:
            if result.needs_attention:
                return (
                    "I could not complete that: " + "; ".join(result.needs_attention),
                    {},
                )
            return "", {}
        if (
            len(completed) == 1
            and result.steps
            and len(result.steps) == 1
            and result.ok
        ):
            if completed[0].actual_models:
                result.response_model = completed[0].actual_models[-1]
                result.response_model_source = "provider"
            return completed[0].content, {}
        summaries = []
        for outcome in completed:
            label = f"Step {outcome.step.index} ({outcome.agent})"
            text = outcome.content.strip()
            removed: List[str] = []
            if assessment is not None and getattr(assessment, "checked", False):
                # A source that mentions none of the question's terms, or repeats
                # an earlier one, is not shown to the synthesiser at all. Filtering
                # the answer afterwards would be too late: the sentence is already
                # written by the time anyone can see it.
                text, removed = filter_irrelevant_sources(text, assessment)
                if removed:
                    assessment.withheld_from_synthesis.extend(removed)
                    text = (
                        text.rstrip()
                        + "\n\n[withheld: text from sources that do not address "
                        "the question]"
                    ).strip()
            summaries.append(f"{label}:\n{text}")
            sources = self._step_sources(outcome)
            if sources:
                summaries[-1] += "\nSources retrieved: " + ", ".join(sources)
        # Verified values are stated separately and marked authoritative. A 2B
        # model handed only prose re-derives the arithmetic; handed the receipts,
        # it can repeat them. The instruction is explicit because "combine these"
        # alone was read as "do the maths again".
        facts = [
            f"- step {outcome.step.index}: "
            + ", ".join(format_number(v) for v in outcome.verified_values)
            for outcome in completed
            if outcome.verified_values
        ]
        facts_block = ""
        if facts:
            facts_block = (
                "\n\nVerified tool values (authoritative; repeat them exactly and "
                "do not recalculate):\n" + "\n".join(facts)
            )
        prompt = (
            "Combine these specialist results into one direct answer for the user. "
            "Do not invent facts that are not in the results. Do not perform "
            "arithmetic: when a verified tool value is given, use that number "
            "exactly as written. If a step's text disagrees with a verified value, "
            "say they disagree instead of picking one. "
            # Measured live: two fetched pages reported 42 and 50 MW, both
            # verified, and the synthesis stated them side by side without
            # saying they disagreed or naming either source. The evidence was
            # in the record; the answer dropped it.
            "When two retrieved sources report different values for the same "
            "fact, state both values and say that the sources disagree; never "
            "present one as settled. "
            "When a result comes from a URL or a file, name that URL or path in "
            "the answer so the reader can check it."
            # Measured live: an unreachable primary failed, the alternative
            # retrieved 42 MW, and the synthesis reported only the failure and
            # that the answer was "based solely on" the successful page - with
            # no value. A failure must not hide an established result.
            " If a step failed, open with what the successful steps established, "
            "including their values and sources; then state what failed and what "
            "remains unknown. Never omit a verified result because another step "
            "failed."
        )
        if result.needs_attention:
            prompt += (
                " Be explicit about these unresolved problems: "
                + "; ".join(result.needs_attention)
            )
        messages = [
            Message(role=Role.SYSTEM, content=prompt),
            Message(
                role=Role.USER,
                content=(
                    f"Goal: {result.goal}{facts_block}\n\n"
                    "Step results:\n" + "\n\n".join(summaries)
                ),
            ),
        ]
        token_callback = getattr(self, "_token_callback", None)
        if callable(token_callback):
            streamed = self._stream_synthesis(
                messages, token_callback, result
            )
            if streamed is not None:
                return streamed, {}
        try:
            response = self._engine.generate(
                messages,
                model=self._model,
                temperature=0.2,
                max_tokens=800,
            )
            actual_model = (
                response.get("model") if isinstance(response, Mapping) else None
            )
            if isinstance(actual_model, str) and actual_model.strip():
                result.response_model = actual_model.strip()
                result.response_model_source = "provider"
            content = (
                response.get("content", "") if isinstance(response, Mapping) else ""
            )
            usage = response.get("usage", {}) if isinstance(response, Mapping) else {}
            usage_out: Dict[str, int] = {}
            if isinstance(usage, Mapping):
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    value = usage.get(key)
                    if isinstance(value, int) and value > 0:
                        usage_out[key] = value
            if isinstance(content, str) and content.strip():
                return content.strip(), usage_out
        except Exception as exc:  # noqa: BLE001 - fall back to a plain summary
            logger.warning("Final synthesis failed: %s", exc)
        joined = "\n\n".join(s.content.strip() for s in completed)
        if result.needs_attention:
            joined += "\n\nUnresolved: " + "; ".join(result.needs_attention)
        return joined, {}


__all__ = [
    "OrchestrationCoordinator",
    "OrchestrationResult",
    "StepOutcome",
    "requirements_for_step",
]
