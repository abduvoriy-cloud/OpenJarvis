"""Mission 9.0 — Unified Computer Intelligence & Task Orchestration.

One permission-aware, verifiable orchestration layer that coordinates the
existing Browser intelligence, Screen perception, Application context
(``openjarvis.tools.app_intel``), Controlled desktop interaction and Workspace
intelligence tools.  It does not implement any of their behaviour: every
capability routes to an existing tool and every action still passes through
the real ``ToolExecutor`` gates (rate limit, boundary, capability policy,
taint, confirmation, cancellation) and trusted verifiers.

Separation of concerns:

* **Plan** — :class:`ComputerTaskPlanner` turns a trusted user request into a
  bounded list of semantic steps.  Untrusted screen / page / file content is
  never an input to planning.
* **Authorize** — :class:`CapabilityRouter` checks route availability, family
  opt-in gates and the capability policy before anything runs.
* **Execute** — :class:`ComputerTaskOrchestrator` dispatches one bounded step
  at a time through ``ToolExecutor`` inside an ``OperationContext`` so receipts
  join by task id.
* **Verify** — trusted verifiers resolve each tool result; a step that cannot
  be verified is never reported as a verified completion.  Unknown outcomes
  stop the task and are never auto-resumed.

Task lifecycle states are exactly:
PLANNED, AUTHORIZATION_REQUIRED, AUTHORIZED, RUNNING, VERIFYING, VERIFIED,
FAILED, BLOCKED, UNKNOWN.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence
from urllib.parse import urlparse

from openjarvis.core.execution import (
    blocked_receipt,
    new_task_id,
    operation_context,
    record_receipt,
)
from openjarvis.core.types import ToolCall, ToolResult, VerificationStatus
from openjarvis.core.verification import resolve_tool_result_verification
from openjarvis.orchestration.computer_routing import (
    CAP_APP_CONTEXT,
    CAP_BROWSER_FILL,
    CAP_BROWSER_OPEN,
    CAP_BROWSER_READ,
    CAP_BROWSER_SEARCH,
    CAP_DESKTOP_ACTIVATE,
    CAP_DESKTOP_CLICK,
    CAP_DESKTOP_MOVE,
    CAP_DESKTOP_SCROLL,
    CAP_DESKTOP_TYPE,
    CAP_DOCUMENT_OPEN,
    CAP_SCREEN_OBSERVE,
    CAP_SCREEN_UNDERSTAND,
    CAP_WORKSPACE_ANALYZE,
    CAP_WORKSPACE_LIST,
    CAP_WORKSPACE_READ,
    CAP_WORKSPACE_SEARCH,
    CapabilityAvailability,
    CapabilityRouter,
)
from openjarvis.tools._stubs import ToolExecutor

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


class ComputerTaskState(str, Enum):
    """Exact task lifecycle states for Mission 9.0."""

    PLANNED = "PLANNED"
    AUTHORIZATION_REQUIRED = "AUTHORIZATION_REQUIRED"
    AUTHORIZED = "AUTHORIZED"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"


#: Alias kept for callers that prefer the shorter name.
TaskLifecycleState = ComputerTaskState

TERMINAL_TASK_STATES = frozenset(
    {
        ComputerTaskState.VERIFIED,
        ComputerTaskState.FAILED,
        ComputerTaskState.BLOCKED,
        ComputerTaskState.UNKNOWN,
    }
)

#: Legal transitions.  ``VERIFYING -> RUNNING`` exists for multi-step plans:
#: each step's evidence is resolved before the next bounded step executes.
VALID_TRANSITIONS: dict[ComputerTaskState, frozenset[ComputerTaskState]] = {
    ComputerTaskState.PLANNED: frozenset(
        {
            ComputerTaskState.AUTHORIZATION_REQUIRED,
            ComputerTaskState.AUTHORIZED,
            ComputerTaskState.BLOCKED,
            ComputerTaskState.FAILED,
            ComputerTaskState.UNKNOWN,
        }
    ),
    ComputerTaskState.AUTHORIZATION_REQUIRED: frozenset(
        {
            ComputerTaskState.AUTHORIZED,
            ComputerTaskState.BLOCKED,
            ComputerTaskState.FAILED,
            ComputerTaskState.UNKNOWN,
        }
    ),
    ComputerTaskState.AUTHORIZED: frozenset(
        {
            ComputerTaskState.AUTHORIZATION_REQUIRED,
            ComputerTaskState.RUNNING,
            ComputerTaskState.BLOCKED,
            ComputerTaskState.FAILED,
            ComputerTaskState.UNKNOWN,
        }
    ),
    ComputerTaskState.RUNNING: frozenset(
        {
            ComputerTaskState.AUTHORIZATION_REQUIRED,
            ComputerTaskState.VERIFYING,
            ComputerTaskState.BLOCKED,
            ComputerTaskState.FAILED,
            ComputerTaskState.UNKNOWN,
        }
    ),
    ComputerTaskState.VERIFYING: frozenset(
        {
            ComputerTaskState.AUTHORIZATION_REQUIRED,
            ComputerTaskState.AUTHORIZED,
            ComputerTaskState.RUNNING,
            ComputerTaskState.VERIFIED,
            ComputerTaskState.BLOCKED,
            ComputerTaskState.FAILED,
            ComputerTaskState.UNKNOWN,
        }
    ),
    ComputerTaskState.VERIFIED: frozenset(),
    ComputerTaskState.FAILED: frozenset(),
    ComputerTaskState.BLOCKED: frozenset(),
    ComputerTaskState.UNKNOWN: frozenset(),
}


@dataclass(frozen=True, slots=True)
class StateTransition:
    state: ComputerTaskState
    reason: str
    timestamp: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "reason": self.reason,
            "timestamp": self.timestamp,
        }


# ---------------------------------------------------------------------------
# Plan model
# ---------------------------------------------------------------------------


@dataclass
class ComputerTaskStep:
    """One semantic step, bound to an existing tool."""

    index: int
    capability: str
    tool: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    step_id: str = ""
    depends_on: tuple[int, ...] = ()
    read_only: Optional[bool] = None
    requires_confirmation: Optional[bool] = None
    #: Optional semantic acceptance rule evaluated from trusted observations.
    expect_active_window_contains: str = ""

    def effective_step_id(self) -> str:
        return self.step_id or f"s{self.index}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.effective_step_id(),
            "index": self.index,
            "capability": self.capability,
            "tool": self.tool,
            "params": dict(self.params),
            "description": self.description,
            "depends_on": list(self.depends_on),
            "read_only": self.read_only,
            "requires_confirmation": self.requires_confirmation,
            "expect_active_window_contains": self.expect_active_window_contains,
        }


@dataclass
class ComputerTaskPlan:
    goal: str
    steps: tuple[ComputerTaskStep, ...] = ()
    source: str = "rules"
    notes: str = ""

    @property
    def multi_step(self) -> bool:
        return len(self.steps) > 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "source": self.source,
            "notes": self.notes,
            "steps": [step.to_dict() for step in self.steps],
        }


# ---------------------------------------------------------------------------
# Planner (deterministic, trusted-input only)
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_QUOTED_RE = re.compile(r"['\"]([^'\"]{1,300})['\"]")
_SEARCH_QUERY_RE = re.compile(
    r"(?:find|search(?:\s+the\s+page)?\s+for|search|locate|look for)\s+"
    r"(?:the\s+|my\s+|page\s+for\s+)?"
    r"(.+?)(?:\s+(?:i was|i've been|that|on|in|and|to open|please)\b|[.?!]|$)",
    re.IGNORECASE,
)
_CLICK_TARGET_RE = re.compile(
    r"click(?:\s+on)?\s+(?:the\s+)?(.+?)(?:\s+(?:button|element|link))?"
    r"(?:\s+in\s+(.+?))?[.?!]?$",
    re.IGNORECASE,
)
_TOPIC_RE = re.compile(
    r"\b(?:about|on|regarding)\b\s+(?:the\s+)?(.+?)(?:[.?!]|$)", re.IGNORECASE
)
_ACTIVATE_RE = re.compile(
    r"(?:switch to|focus|activate)\s+(?:the\s+)?(?:window\s+)?(.+?)[.?!]?$",
    re.IGNORECASE,
)


def _clean_goal(goal: str) -> str:
    text = str(goal or "").strip()
    text = re.sub(r"^(?:jarvis|hey jarvis)[,\s]+", "", text, flags=re.IGNORECASE)
    return text.strip()


def _extract_url(text: str) -> str:
    match = _URL_RE.search(text)
    if not match:
        return ""
    return match.group(0).rstrip(").,;!?")


def _extract_query(text: str, context: Mapping[str, Any]) -> str:
    explicit = context.get("query")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    match = _SEARCH_QUERY_RE.search(text)
    if match:
        value = match.group(1).strip().strip("'\"")
        # Drop a leading "the" and trailing filler words only; never invent.
        value = re.sub(r"^(?:the|my)\s+", "", value, flags=re.IGNORECASE).strip()
        if value:
            return value[:120]
    # Fall back to well-known document words present in the request.
    for word in ("report", "document", "file", "notes", "plan"):
        if re.search(rf"\b{word}s?\b", text, re.IGNORECASE):
            return word
    return ""


def _extract_topic(text: str, context: Mapping[str, Any]) -> str:
    explicit = context.get("topic")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()[:200]
    quoted = _QUOTED_RE.search(text)
    if quoted:
        return quoted.group(1).strip()[:200]
    match = _TOPIC_RE.search(text)
    if match:
        value = match.group(1).strip()
        if value and value.lower() not in {"this topic", "it", "that"}:
            return value[:200]
    return ""


class ComputerTaskPlanner:
    """Rule-based planner for computer tasks.

    It consumes only the user's request and trusted caller-supplied context
    (e.g. an explicit URL/target).  Screen text, page text and file contents
    are never read here, so untrusted content cannot change which capabilities
    or permissions a task uses.
    """

    def __init__(self, router: Optional[CapabilityRouter] = None) -> None:
        self._router = router or CapabilityRouter()

    def make_step(
        self,
        index: int,
        capability: str,
        params: Optional[Mapping[str, Any]] = None,
        *,
        description: str = "",
        tool: str = "",
        depends_on: Iterable[int] = (),
        read_only: Optional[bool] = None,
        requires_confirmation: Optional[bool] = None,
        expect_active_window_contains: str = "",
    ) -> ComputerTaskStep:
        route = self._router.route(capability)
        if not tool and route is not None:
            tool = route.tool
        return ComputerTaskStep(
            index=index,
            capability=capability,
            tool=tool,
            params=dict(params or {}),
            description=description,
            step_id=f"s{index}",
            depends_on=tuple(depends_on),
            read_only=read_only if read_only is not None else (
                route.read_only if route is not None else True
            ),
            requires_confirmation=(
                requires_confirmation
                if requires_confirmation is not None
                else (route.requires_confirmation if route is not None else None)
            ),
            expect_active_window_contains=expect_active_window_contains,
        )

    def plan(
        self,
        goal: str,
        *,
        context: Optional[Mapping[str, Any]] = None,
    ) -> ComputerTaskPlan:
        ctx = dict(context or {})
        raw_goal = str(goal or "").strip()
        text = _clean_goal(raw_goal)
        lower = text.casefold()

        # Explicit structured steps supplied by the caller (trusted).
        if isinstance(ctx.get("steps"), Sequence) and not isinstance(
            ctx.get("steps"), (str, bytes)
        ):
            steps = self._from_context_steps(ctx["steps"])
            return ComputerTaskPlan(
                goal=raw_goal,
                steps=steps,
                source="explicit",
                notes="steps supplied by caller",
            )

        url = str(ctx.get("url") or "").strip() or _extract_url(text)
        browser_words = any(
            w in lower
            for w in (
                "browser",
                "web page",
                "webpage",
                "website",
                "online",
                "internet",
                "http://",
                "https://",
            )
        )

        # --- Browser: open URL + read page --------------------------------
        if url and (browser_words or "open" in lower or "read" in lower):
            steps: list[ComputerTaskStep] = [
                self.make_step(
                    1,
                    CAP_BROWSER_OPEN,
                    {"url": url},
                    description="Open the requested URL with browser intelligence.",
                )
            ]
            if "search" in lower:
                query = _extract_query(text, ctx) or _extract_topic(text, ctx)
                if query:
                    steps.append(
                        self.make_step(
                            2,
                            CAP_BROWSER_SEARCH,
                            {"query": query, "mode": "page"},
                            description="Search the opened page for the requested text.",
                            depends_on=(1,),
                        )
                    )
            if "read" in lower or "information" in lower or "summar" in lower or len(steps) == 1:
                idx = len(steps) + 1
                steps.append(
                    self.make_step(
                        idx,
                        CAP_BROWSER_READ,
                        {},
                        description="Read the current page with browser intelligence.",
                        depends_on=(idx - 1,),
                    )
                )
            return ComputerTaskPlan(
                goal=raw_goal,
                steps=tuple(steps),
                source="rules:rules-browser",
            )

        # --- Browser: web search (needs configured search template or URL) -
        if browser_words:
            topic = _extract_topic(text, ctx)
            if not topic:
                candidate = _extract_query(text, ctx)
                if candidate:
                    candidate = re.sub(
                        r"^(?:information|info)\s+about\s+",
                        "",
                        candidate,
                        flags=re.IGNORECASE,
                    ).strip()
                    generic = candidate.casefold() in {
                        "this topic",
                        "that topic",
                        "it",
                        "this",
                        "that",
                        "information about this topic",
                    }
                    if candidate and not generic:
                        topic = candidate
            if topic:
                steps = [
                    self.make_step(
                        1,
                        CAP_BROWSER_SEARCH,
                        {"query": topic, "mode": "web"},
                        description="Search the web through the configured browser search template.",
                    ),
                    self.make_step(
                        2,
                        CAP_BROWSER_READ,
                        {},
                        description="Read the resulting page with browser intelligence.",
                        depends_on=(1,),
                    ),
                ]
                return ComputerTaskPlan(
                    goal=raw_goal,
                    steps=tuple(steps),
                    source="rules:browser-search",
                )
            return ComputerTaskPlan(
                goal=raw_goal,
                steps=(),
                source="rules:browser-search",
                notes=(
                    "browser request has no URL or topic; no search destination"
                    " is configured in the request"
                ),
            )

        # --- Workspace find + open ----------------------------------------
        wants_document = any(
            w in lower for w in ("report", "document", "file", "notes", "plan")
        )
        wants_find = any(
            w in lower for w in ("find", "search", "locate", "look for")
        )
        wants_open = "open" in lower and not any(
            w in lower for w in ("open on my screen", "currently open", "what is open")
        )
        if wants_document and wants_find:
            query = _extract_query(text, ctx)
            if not query:
                return ComputerTaskPlan(
                    goal=raw_goal,
                    steps=(),
                    source="rules:workspace",
                    notes="no search term could be taken from the request",
                )
            search_params: dict[str, Any] = {"query": query, "mode": "both"}
            for key in ("path", "workspace_id"):
                if isinstance(ctx.get(key), str) and ctx[key]:
                    search_params[key] = ctx[key]
            steps = [
                self.make_step(
                    1,
                    CAP_WORKSPACE_SEARCH,
                    search_params,
                    description="Search only authorized workspace locations for the requested document.",
                )
            ]
            if wants_open:
                steps.append(
                    self.make_step(
                        2,
                        CAP_WORKSPACE_READ,
                        {"path": "$selected_path"},
                        description="Read the selected workspace file and bind its evidence.",
                        depends_on=(1,),
                    )
                )
                steps.append(
                    self.make_step(
                        3,
                        CAP_DOCUMENT_OPEN,
                        {"path": "$selected_path"},
                        description="Open the selected document through an authorized desktop interaction path.",
                        depends_on=(2,),
                    )
                )
            else:
                steps.append(
                    self.make_step(
                        2,
                        CAP_WORKSPACE_READ,
                        {"path": "$selected_path"},
                        description="Read the selected workspace file and bind its evidence.",
                        depends_on=(1,),
                    )
                )
            return ComputerTaskPlan(
                goal=raw_goal,
                steps=tuple(steps),
                source="rules:workspace",
            )

        # --- Desktop actions (explicit verbs win over generic context) ---
        if "click" in lower:
            target = str(ctx.get("target") or "").strip()
            if not target:
                match = _CLICK_TARGET_RE.search(text)
                if match:
                    target = match.group(1).strip().strip("'\"")
            if target:
                params: dict[str, Any] = {"target": target}
                if isinstance(ctx.get("window_id"), str) and ctx["window_id"]:
                    params["window_id"] = ctx["window_id"]
                return ComputerTaskPlan(
                    goal=raw_goal,
                    steps=(
                        self.make_step(
                            1,
                            CAP_DESKTOP_CLICK,
                            params,
                            description=f"Click the explicitly requested target: {target}.",
                        ),
                    ),
                    source="rules:desktop",
                )

        activate = _ACTIVATE_RE.search(text)
        if activate or (
            lower.startswith(("activate ", "focus ", "switch to "))
        ):
            title = str(ctx.get("target") or "").strip()
            if not title and activate:
                title = activate.group(1).strip().strip("'\"")
                # "Switch to the Calculator window." names the window, not a
                # literal title that ends with the word "window".
                title = re.sub(
                    r"\s+window$", "", title, flags=re.IGNORECASE
                ).strip()
            if title:
                return ComputerTaskPlan(
                    goal=raw_goal,
                    steps=(
                        self.make_step(
                            1,
                            CAP_DESKTOP_ACTIVATE,
                            {"target": title},
                            description=f"Activate the explicitly requested window: {title}.",
                        ),
                    ),
                    source="rules:desktop",
                )

        # --- Screen observation / understanding / app context -------------
        screen_words = any(
            w in lower
            for w in (
                "screen",
                "display",
                "visible",
                "on my desktop",
                "what is open",
                "currently open",
            )
        )
        app_words = any(
            w in lower for w in ("application", "app", "window", "foreground", "focused")
        )
        if screen_words or app_words or "error message" in lower:
            if any(w in lower for w in ("explain", "understand", "error message", "what does")):
                return ComputerTaskPlan(
                    goal=raw_goal,
                    steps=(
                        self.make_step(
                            1,
                            CAP_SCREEN_UNDERSTAND,
                            {},
                            description="Observe and explain the visible screen state.",
                        ),
                    ),
                    source="rules:screen",
                )
            if screen_words and any(w in lower for w in ("read", "text", "shown", "says")):
                return ComputerTaskPlan(
                    goal=raw_goal,
                    steps=(
                        self.make_step(
                            1,
                            CAP_SCREEN_OBSERVE,
                            {"include_ocr": True},
                            description="Observe the screen and read visible text (untrusted).",
                        ),
                    ),
                    source="rules:screen",
                )
            if app_words or "what is open" in lower or "currently open" in lower or screen_words:
                return ComputerTaskPlan(
                    goal=raw_goal,
                    steps=(
                        self.make_step(
                            1,
                            CAP_APP_CONTEXT,
                            {},
                            description="Observe the screen and identify the active application/window.",
                        ),
                    ),
                    source="rules:app-context",
                )

        return ComputerTaskPlan(
            goal=raw_goal,
            steps=(),
            source="rules:none",
            notes="no existing computer capability matches this request",
        )

    def _from_context_steps(self, raw_steps: Sequence[Any]) -> tuple[ComputerTaskStep, ...]:
        steps: list[ComputerTaskStep] = []
        for position, item in enumerate(raw_steps, start=1):
            if isinstance(item, ComputerTaskStep):
                step = item
                if not step.tool:
                    route = self._router.route(step.capability)
                    if route is not None:
                        # Never mutate the caller's instance; return a routed copy.
                        step = replace(step, tool=route.tool)
            elif isinstance(item, Mapping):
                capability = str(item.get("capability") or "").strip()
                route = self._router.route(capability)
                tool = str(item.get("tool") or "").strip()
                if not tool and route is not None:
                    tool = route.tool
                step = ComputerTaskStep(
                    index=int(item.get("index") or position),
                    capability=capability,
                    tool=tool,
                    params=dict(item.get("params") or {}),
                    description=str(item.get("description") or ""),
                    step_id=str(item.get("step_id") or f"s{position}"),
                    depends_on=tuple(int(x) for x in (item.get("depends_on") or ())),
                    read_only=item.get("read_only"),
                    requires_confirmation=item.get("requires_confirmation"),
                    expect_active_window_contains=str(
                        item.get("expect_active_window_contains") or ""
                    ),
                )
            else:
                raise TypeError(
                    "steps must be ComputerTaskStep instances or mappings"
                )
            steps.append(step)
        return tuple(steps)


# ---------------------------------------------------------------------------
# Results & reporting
# ---------------------------------------------------------------------------


@dataclass
class ComputerTaskStepResult:
    step_id: str
    index: int
    capability: str
    tool: str
    state: ComputerTaskState
    execution_status: str = "not_run"
    verification_status: str = "not_run"
    verifier: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    content_preview: str = ""
    error: str = ""
    duration_seconds: float = 0.0
    receipt: Any = None
    confirmation: Optional[dict[str, Any]] = None
    stale_observation: bool = False
    provenance: dict[str, Any] = field(default_factory=dict)
    expected_active_window: str = ""
    #: True when ``content_preview`` contains external text (page, file,
    #: screen/OCR or app context).  That text is data only and never drives a
    #: later step's capability choice or parameters.
    untrusted_output: bool = False

    @property
    def succeeded(self) -> bool:
        return self.execution_status == "succeeded"

    @property
    def verified(self) -> bool:
        return self.verification_status == "verified"

    def to_dict(self) -> dict[str, Any]:
        receipt = self.receipt
        receipt_dict = (
            receipt.to_dict()
            if hasattr(receipt, "to_dict")
            else (dict(receipt) if isinstance(receipt, Mapping) else None)
        )
        return {
            "step_id": self.step_id,
            "index": self.index,
            "capability": self.capability,
            "tool": self.tool,
            "state": self.state.value,
            "execution_status": self.execution_status,
            "verification_status": self.verification_status,
            "verifier": self.verifier,
            "evidence": dict(self.evidence),
            "content_preview": self.content_preview,
            "error": self.error,
            "duration_seconds": round(self.duration_seconds, 6),
            "receipt": receipt_dict,
            "confirmation": self.confirmation,
            "stale_observation": self.stale_observation,
            "provenance": dict(self.provenance),
            "expected_active_window": self.expected_active_window,
            "untrusted_output": self.untrusted_output,
        }


@dataclass
class CompletionReport:
    state: ComputerTaskState
    goal: str
    summary: str = ""
    steps_total: int = 0
    steps_completed: int = 0
    steps_verified: int = 0
    steps_blocked: int = 0
    steps_failed: int = 0
    steps_unknown: int = 0
    verified: bool = False
    evidence: tuple[dict[str, Any], ...] = ()
    blocked_reason: str = ""
    verification_summary: str = ""
    untrusted_content_used_for_control: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "goal": self.goal,
            "summary": self.summary,
            "steps_total": self.steps_total,
            "steps_completed": self.steps_completed,
            "steps_verified": self.steps_verified,
            "steps_blocked": self.steps_blocked,
            "steps_failed": self.steps_failed,
            "steps_unknown": self.steps_unknown,
            "verified": self.verified,
            "evidence": [dict(item) for item in self.evidence],
            "blocked_reason": self.blocked_reason,
            "verification_summary": self.verification_summary,
            "untrusted_content_used_for_control": (
                self.untrusted_content_used_for_control
            ),
        }


@dataclass
class ComputerTaskResult:
    task_id: str
    goal: str
    plan: ComputerTaskPlan
    state: ComputerTaskState
    transitions: tuple[StateTransition, ...] = ()
    steps: tuple[ComputerTaskStepResult, ...] = ()
    receipts: tuple[Any, ...] = ()
    evidence: tuple[dict[str, Any], ...] = ()
    observations: tuple[dict[str, Any], ...] = ()
    completion: CompletionReport = field(
        default_factory=lambda: CompletionReport(
            state=ComputerTaskState.BLOCKED, goal=""
        )
    )
    duration_seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.state is ComputerTaskState.VERIFIED

    @property
    def task_state(self) -> ComputerTaskState:
        return self.state

    def to_dict(self) -> dict[str, Any]:
        receipts = []
        for receipt in self.receipts:
            if hasattr(receipt, "to_dict"):
                receipts.append(receipt.to_dict())
            elif isinstance(receipt, Mapping):
                receipts.append(dict(receipt))
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "plan": self.plan.to_dict(),
            "state": self.state.value,
            "transitions": [item.to_dict() for item in self.transitions],
            "steps": [step.to_dict() for step in self.steps],
            "receipts": receipts,
            "evidence": [dict(item) for item in self.evidence],
            "observations": [dict(item) for item in self.observations],
            "completion": self.completion.to_dict(),
            "duration_seconds": round(self.duration_seconds, 6),
        }


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


_ALLOWED_TOOL_OVERRIDES = {
    CAP_DOCUMENT_OPEN: frozenset({"desktop_activate", "desktop_click"}),
}

#: Capabilities whose tool output carries external text (file content, page
#: text, OCR, window/app context).  It is returned as data only.
_UNTRUSTED_CONTENT_CAPABILITIES = frozenset(
    {
        CAP_WORKSPACE_READ,
        CAP_BROWSER_OPEN,
        CAP_BROWSER_READ,
        CAP_BROWSER_SEARCH,
        CAP_SCREEN_OBSERVE,
        CAP_SCREEN_UNDERSTAND,
        CAP_APP_CONTEXT,
    }
)


class ComputerTaskOrchestrator:
    """Permission-aware, verifiable orchestrator for bounded computer tasks."""

    def __init__(
        self,
        tools: Sequence[Any],
        *,
        app_config: Any = None,
        capability_policy: Any = None,
        agent_id: str = "jarvis",
        interactive: bool = False,
        confirm_callback: Optional[Callable[[str], bool]] = None,
        enforce_confirmation: bool = True,
        confirmation_broker: Any = None,
        bus: Any = None,
        planner: Optional[ComputerTaskPlanner] = None,
        router: Optional[CapabilityRouter] = None,
        max_steps: int = 8,
        app_intel: Any = None,
        observe_fn: Optional[Callable[..., dict[str, Any]]] = None,
        permission_check: Optional[Callable[[ComputerTaskStep], Optional[str]]] = None,
        on_state_change: Optional[Callable[[ComputerTaskState, str], None]] = None,
    ) -> None:
        self._tools = list(tools)
        self._tools_by_name: dict[str, Any] = {}
        for tool in self._tools:
            try:
                name = tool.spec.name
            except Exception:  # noqa: BLE001 - ignore malformed tools
                continue
            if name:
                self._tools_by_name[name] = tool
        self._app_config = app_config
        self._capability_policy = capability_policy
        self._agent_id = str(agent_id or "jarvis")
        self._interactive = bool(interactive)
        self._user_confirm_callback = confirm_callback
        self._enforce_confirmation = bool(enforce_confirmation)
        self._planner = planner or ComputerTaskPlanner(router or CapabilityRouter())
        self._router = router or CapabilityRouter()
        self._max_steps = max(1, int(max_steps))
        self._permission_check = permission_check
        self._on_state_change = on_state_change
        self._task_records: dict[str, ComputerTaskResult] = {}
        self._task_results_by_id: dict[str, ComputerTaskResult] = {}
        self._observe_fn = observe_fn or self._discover_observe_fn()
        if app_intel is not None:
            self._app_intel = app_intel
        elif self._observe_fn is not None:
            from openjarvis.tools.app_intel import AppIntelEngine

            self._app_intel = AppIntelEngine(self._observe_fn)
        else:
            self._app_intel = None
        # Confirmation wrapper: mark the task's authorization state when the
        # executor asks the human, without changing the executor's gate.
        self._active_transition: Optional[Callable[[ComputerTaskState, str], None]] = None
        self._confirmation_prompted = False
        self._confirmation_approved = False

        def _confirm(prompt: str) -> bool:
            callback = self._active_transition
            if callback is not None:
                callback(
                    ComputerTaskState.AUTHORIZATION_REQUIRED,
                    "awaiting explicit user confirmation",
                )
            if self._user_confirm_callback is None:
                return False
            try:
                approved = bool(self._user_confirm_callback(prompt))
            except Exception:  # noqa: BLE001 - a broken prompt must deny
                logger.warning("Computer task confirmation callback raised; denying", exc_info=True)
                approved = False
            if callback is not None and approved:
                callback(
                    ComputerTaskState.AUTHORIZED,
                    "user confirmed the step",
                )
                callback(
                    ComputerTaskState.RUNNING,
                    "user confirmed; executing the approved step",
                )
            return approved

        self._executor = ToolExecutor(
            self._tools,
            bus=bus,
            interactive=self._interactive,
            confirm_callback=(
                _confirm
                if (self._interactive and self._user_confirm_callback is not None)
                else self._user_confirm_callback
            ),
            enforce_confirmation=self._enforce_confirmation,
            capability_policy=capability_policy,
            agent_id=self._agent_id,
            confirmation_broker=confirmation_broker,
        )

    # -- discovery --------------------------------------------------------

    def _discover_observe_fn(self) -> Optional[Callable[..., dict[str, Any]]]:
        # Prefer the read-only context observer, then fall back to any existing
        # desktop tool's observation helper (they all share the same contract).
        names = (
            "desktop_context",
            "desktop_screen",
            "desktop_capture",
            "desktop_understand",
            "desktop_activate",
            "desktop_click",
            "desktop_type",
            "desktop_scroll",
            "desktop_move",
        )
        ordered = [self._tools_by_name[name] for name in names if name in self._tools_by_name]
        ordered.extend(
            tool for tool in self._tools if tool not in ordered
        )
        for tool in ordered:
            observe = getattr(tool, "_observe", None)
            if callable(observe):
                return observe
        return None

    def routing_table(self) -> list[dict[str, Any]]:
        return self._router.routing_table()

    def available_capabilities(self) -> tuple[str, ...]:
        return self._router.available_capabilities(
            tools=self._tools_by_name,
            app_config=self._app_config,
            capability_policy=self._capability_policy,
            agent_id=self._agent_id,
        )

    # -- public API -------------------------------------------------------

    def plan(
        self,
        goal: str,
        *,
        context: Optional[Mapping[str, Any]] = None,
    ) -> ComputerTaskPlan:
        return self._planner.plan(goal, context=context)

    def get_result(self, task_id: str) -> Optional[ComputerTaskResult]:
        return self._task_results_by_id.get(task_id)

    def resume(self, task_id: str) -> Optional[ComputerTaskResult]:
        """Refuse to resume a task whose outcome is unknown or terminal.

        Mission 9.0 never auto-resumes tasks with unknown outcomes (nor failed,
        blocked or already verified ones).  The stored result is returned
        unchanged so the caller can see why nothing was retried.
        """
        existing = self._task_results_by_id.get(task_id)
        if existing is None:
            return None
        if existing.state in TERMINAL_TASK_STATES:
            return existing
        # Only a plan that never started executing is resumable; it is re-run
        # from scratch under fresh authorization checks.
        if existing.state in {
            ComputerTaskState.PLANNED,
            ComputerTaskState.AUTHORIZATION_REQUIRED,
            ComputerTaskState.AUTHORIZED,
        }:
            return self.run(existing.plan)
        return existing

    def run(
        self,
        goal_or_plan: Any,
        *,
        context: Optional[Mapping[str, Any]] = None,
        task_id: Optional[str] = None,
    ) -> ComputerTaskResult:
        started = time.perf_counter()
        task_id = task_id or new_task_id()
        ctx = dict(context or {})
        if isinstance(goal_or_plan, ComputerTaskPlan):
            plan = goal_or_plan
            goal = plan.goal
        else:
            goal = str(goal_or_plan or "")
            plan = self._planner.plan(goal, context=ctx)

        transitions: list[StateTransition] = []
        state = ComputerTaskState.PLANNED
        state_ref: dict[str, ComputerTaskState] = {"state": state}

        def transition(new_state: ComputerTaskState, reason: str) -> None:
            nonlocal state
            if new_state is state:
                return
            allowed = VALID_TRANSITIONS.get(state, frozenset())
            if new_state not in allowed:
                logger.debug(
                    "Computer task %s: transition %s -> %s not in table (%s)",
                    task_id,
                    state.value,
                    new_state.value,
                    reason,
                )
            state = new_state
            state_ref["state"] = new_state
            transitions.append(
                StateTransition(
                    state=new_state,
                    reason=str(reason)[:240],
                    timestamp=time.time(),
                )
            )
            if self._on_state_change is not None:
                try:
                    self._on_state_change(new_state, reason)
                except Exception:  # noqa: BLE001 - observer must not break run
                    logger.debug("on_state_change callback failed", exc_info=True)

        self._active_transition = transition
        step_results: list[ComputerTaskStepResult] = []
        receipts: list[Any] = []
        observations: list[dict[str, Any]] = []
        variables: dict[str, Any] = {
            "selected_path": "",
            "selected_name": "",
            "active_window_title": "",
            "active_window_id": "",
            "active_app": "",
            "active_category": "",
        }
        tool_calls = 0

        try:
            with operation_context(task_id=task_id, operation_type="computer_task"):
                # --- Plan bounds ----------------------------------------
                if not plan.steps:
                    reason = plan.notes or "no capability route matched the request"
                    transition(ComputerTaskState.BLOCKED, reason)
                    blocked = blocked_receipt(
                        step_index=0,
                        reason=reason,
                        agent=f"computer_task:{self._agent_id}",
                        task_id=task_id,
                    )
                    record_receipt(blocked)
                    receipts.append(blocked)
                    return self._finish(
                        task_id,
                        goal,
                        plan,
                        state,
                        transitions,
                        step_results,
                        receipts,
                        observations,
                        variables,
                        started,
                    )
                if len(plan.steps) > self._max_steps:
                    reason = (
                        f"plan has {len(plan.steps)} steps, exceeding the"
                        f" bound of {self._max_steps}"
                    )
                    transition(ComputerTaskState.BLOCKED, reason)
                    blocked = blocked_receipt(
                        step_index=0,
                        reason=reason,
                        agent=f"computer_task:{self._agent_id}",
                        task_id=task_id,
                    )
                    record_receipt(blocked)
                    receipts.append(blocked)
                    return self._finish(
                        task_id,
                        goal,
                        plan,
                        state,
                        transitions,
                        step_results,
                        receipts,
                        observations,
                        variables,
                        started,
                    )

                # --- Authorization / permission-aware planning ----------
                failures = self._precheck(plan)
                if failures:
                    first_step, availability = failures[0]
                    reason = (
                        availability.reason
                        or f"capability '{availability.capability}' is unavailable"
                    )
                    transition(ComputerTaskState.BLOCKED, reason)
                    blocked = blocked_receipt(
                        step_index=first_step.index,
                        reason=reason,
                        agent=f"computer_task:{self._agent_id}",
                        task_id=task_id,
                    )
                    record_receipt(blocked)
                    receipts.append(blocked)
                    for step in plan.steps:
                        if step is first_step:
                            step_results.append(
                                ComputerTaskStepResult(
                                    step_id=step.effective_step_id(),
                                    index=step.index,
                                    capability=step.capability,
                                    tool=step.tool,
                                    state=ComputerTaskState.BLOCKED,
                                    execution_status="blocked",
                                    verification_status="not_verified",
                                    error=reason,
                                    evidence={"code": availability.code},
                                    receipt=blocked,
                                    provenance={"availability": availability.to_dict()},
                                )
                            )
                        else:
                            step_results.append(
                                ComputerTaskStepResult(
                                    step_id=step.effective_step_id(),
                                    index=step.index,
                                    capability=step.capability,
                                    tool=step.tool,
                                    state=ComputerTaskState.PLANNED,
                                    execution_status="not_run",
                                    verification_status="not_run",
                                    error="not run: earlier capability check blocked the plan",
                                )
                            )
                    return self._finish(
                        task_id,
                        goal,
                        plan,
                        state,
                        transitions,
                        step_results,
                        receipts,
                        observations,
                        variables,
                        started,
                    )

                # --- Bounded sequential execution -----------------------
                for step in plan.steps:
                    if tool_calls >= self._max_steps:
                        transition(
                            ComputerTaskState.BLOCKED,
                            "tool-call bound reached before the plan completed",
                        )
                        step_results.append(
                            ComputerTaskStepResult(
                                step_id=step.effective_step_id(),
                                index=step.index,
                                capability=step.capability,
                                tool=step.tool,
                                state=ComputerTaskState.BLOCKED,
                                execution_status="not_run",
                                verification_status="not_run",
                                error="not run: bound reached",
                            )
                        )
                        break

                    params, missing = self._resolve_params(step, variables, plan)
                    if missing:
                        transition(ComputerTaskState.BLOCKED, missing)
                        blocked = blocked_receipt(
                            step_index=step.index,
                            reason=missing,
                            agent=f"computer_task:{self._agent_id}",
                            task_id=task_id,
                        )
                        record_receipt(blocked)
                        receipts.append(blocked)
                        step_results.append(
                            ComputerTaskStepResult(
                                step_id=step.effective_step_id(),
                                index=step.index,
                                capability=step.capability,
                                tool=step.tool,
                                state=ComputerTaskState.BLOCKED,
                                execution_status="blocked",
                                verification_status="not_verified",
                                error=missing,
                                receipt=blocked,
                            )
                        )
                        break

                    if step.capability == CAP_DOCUMENT_OPEN:
                        result = self._execute_document_open(
                            step,
                            params,
                            task_id,
                            transition,
                            state_ref,
                            variables,
                            observations,
                        )
                    else:
                        result, observations = self._execute_standard_step(
                            step,
                            params,
                            task_id,
                            transition,
                            state_ref,
                            observations,
                            tool_calls,
                        )
                    tool_calls += 1
                    step_results.append(result)
                    if result.receipt is not None:
                        receipts.append(result.receipt)
                    self._propagate_variables(step, result, variables, plan)

                    if result.state in {
                        ComputerTaskState.BLOCKED,
                        ComputerTaskState.FAILED,
                        ComputerTaskState.UNKNOWN,
                    }:
                        break
                    # Verification succeeded for this step; continue if more.
                    if result.verified and step is not plan.steps[-1]:
                        transition(
                            ComputerTaskState.RUNNING,
                            f"continuing to step {step.index + 1}",
                        )

                # --- Final state ----------------------------------------
                self._settle_final_state(transition, plan, step_results)
                return self._finish(
                    task_id,
                    goal,
                    plan,
                    state,
                    transitions,
                    step_results,
                    receipts,
                    observations,
                    variables,
                    started,
                )
        finally:
            self._active_transition = None

    # -- precheck ---------------------------------------------------------

    def _precheck(
        self, plan: ComputerTaskPlan
    ) -> list[tuple[ComputerTaskStep, CapabilityAvailability]]:
        failures: list[tuple[ComputerTaskStep, CapabilityAvailability]] = []
        for step in plan.steps:
            route = self._router.route(step.capability)
            if route is None:
                failures.append(
                    (
                        step,
                        CapabilityAvailability(
                            capability=step.capability,
                            available=False,
                            reason=(
                                f"no capability route for '{step.capability}'"
                            ),
                            code="unknown_capability",
                        ),
                    )
                )
                return failures
            tool_name = step.tool or route.tool
            allowed_tools = _ALLOWED_TOOL_OVERRIDES.get(step.capability)
            if tool_name != route.tool and not (
                allowed_tools is not None and tool_name in allowed_tools
            ):
                failures.append(
                    (
                        step,
                        CapabilityAvailability(
                            capability=step.capability,
                            available=False,
                            tool=tool_name,
                            family=route.family,
                            reason=(
                                f"step tool '{tool_name}' does not match the"
                                f" routed tool '{route.tool}' for"
                                f" capability '{step.capability}'"
                            ),
                            code="invalid_route",
                        ),
                    )
                )
                return failures
            availability = self._router.check(
                step.capability,
                tools=self._tools_by_name,
                app_config=self._app_config,
                capability_policy=self._capability_policy,
                agent_id=self._agent_id,
                resource=tool_name,
            )
            if not availability.available:
                failures.append((step, availability))
                return failures
            if self._permission_check is not None:
                try:
                    denial = self._permission_check(step)
                except Exception:  # noqa: BLE001 - failing check denies
                    logger.warning(
                        "permission_check raised for step %s; denying",
                        step.index,
                        exc_info=True,
                    )
                    denial = "permission check failed"
                if denial:
                    failures.append(
                        (
                            step,
                            CapabilityAvailability(
                                capability=step.capability,
                                available=False,
                                tool=tool_name,
                                family=route.family,
                                reason=str(denial)[:240],
                                code="permission_denied",
                            ),
                        )
                    )
                    return failures
            # Validate explicit tool-specific requirements that the planner can
            # know from trusted context only (never from untrusted content).
            if step.capability == CAP_BROWSER_OPEN:
                url = str((step.params or {}).get("url") or "").strip()
                parsed = urlparse(url)
                if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                    failures.append(
                        (
                            step,
                            CapabilityAvailability(
                                capability=step.capability,
                                available=False,
                                tool=tool_name,
                                family=route.family,
                                reason=(
                                    "browser.open needs a trusted http(s) URL in"
                                    " the request or caller context"
                                ),
                                code="missing_parameter",
                            ),
                        )
                    )
                    return failures
            if step.capability == CAP_BROWSER_SEARCH:
                mode = str((step.params or {}).get("mode") or "page").lower()
                if mode == "web":
                    from openjarvis.tools.browser_safety import (
                        browser_search_template,
                    )

                    template = browser_search_template(self._app_config)
                    if self._app_config is not None and not template:
                        failures.append(
                            (
                                step,
                                CapabilityAvailability(
                                    capability=step.capability,
                                    available=False,
                                    tool=tool_name,
                                    family=route.family,
                                    reason=(
                                        "web search needs [tools.browser]."
                                        "search_url_template configured"
                                    ),
                                    code="missing_capability",
                                ),
                            )
                        )
                        return failures
        return failures

    def _step_requires_confirmation(self, step: ComputerTaskStep) -> bool:
        if step.requires_confirmation is not None:
            return bool(step.requires_confirmation)
        route = self._router.route(step.capability)
        if route is not None and route.requires_confirmation:
            return True
        tool = self._tools_by_name.get(step.tool or (route.tool if route else ""))
        try:
            return bool(getattr(tool.spec, "requires_confirmation", False))
        except Exception:  # noqa: BLE001
            return True

    # -- parameter resolution --------------------------------------------

    def _resolve_params(
        self,
        step: ComputerTaskStep,
        variables: Mapping[str, Any],
        plan: ComputerTaskPlan,
    ) -> tuple[dict[str, Any], str]:
        resolved: dict[str, Any] = {}
        for key, value in dict(step.params or {}).items():
            if isinstance(value, str) and value.startswith("$"):
                var = value[1:]
                actual = variables.get(var)
                if actual is None or actual == "":
                    return {}, (
                        f"step {step.index} needs '{var}' from an earlier step's"
                        " trusted evidence, but none is available"
                    )
                resolved[key] = actual
            else:
                resolved[key] = value
        if step.capability == CAP_DOCUMENT_OPEN:
            path = str(resolved.get("path") or "").strip()
            if not path:
                return {}, (
                    "document.open needs the selected workspace file path from"
                    " an earlier workspace step"
                )
        return resolved, ""

    # -- standard step execution -----------------------------------------

    def _execute_standard_step(
        self,
        step: ComputerTaskStep,
        params: dict[str, Any],
        task_id: str,
        transition: Callable[[ComputerTaskState, str], None],
        state_ref: dict[str, ComputerTaskState],
        observations: list[dict[str, Any]],
        tool_calls: int,
    ) -> tuple[ComputerTaskStepResult, list[dict[str, Any]]]:
        route = self._router.route(step.capability)
        tool_name = step.tool or (route.tool if route else "")
        try:
            tool_spec = self._tools_by_name[tool_name].spec
            declared_confirmation = bool(tool_spec.requires_confirmation)
        except Exception:  # noqa: BLE001
            declared_confirmation = True
        needs_confirmation = declared_confirmation or self._step_requires_confirmation(step)
        confirmation_gate = needs_confirmation and self._enforce_confirmation
        if confirmation_gate:
            transition(
                ComputerTaskState.AUTHORIZATION_REQUIRED,
                f"step {step.index} ({tool_name}) requires confirmation",
            )
        elif state_ref["state"] is ComputerTaskState.PLANNED:
            transition(
                ComputerTaskState.AUTHORIZED,
                "capability, policy and availability checks passed",
            )

        if not confirmation_gate:
            # When a human gate is required the confirmation callback moves
            # AUTHORIZATION_REQUIRED -> AUTHORIZED -> RUNNING right before the
            # executor actually starts the tool body.
            transition(
                ComputerTaskState.RUNNING,
                f"executing step {step.index}: {tool_name}",
            )
        started = time.perf_counter()
        call = ToolCall(
            id=f"computer-{task_id[:12]}-{step.index}-{tool_calls}",
            name=tool_name,
            arguments=json.dumps(params, ensure_ascii=False, sort_keys=True),
        )
        try:
            result = self._executor.execute(call)
        except Exception as exc:  # noqa: BLE001 - executor should not raise
            logger.exception("Computer task tool execution failed unexpectedly")
            duration = time.perf_counter() - started
            transition(
                ComputerTaskState.UNKNOWN,
                f"step {step.index} raised unexpectedly; outcome unknown",
            )
            return (
                ComputerTaskStepResult(
                    step_id=step.effective_step_id(),
                    index=step.index,
                    capability=step.capability,
                    tool=tool_name,
                    state=ComputerTaskState.UNKNOWN,
                    execution_status="unknown",
                    verification_status="not_verified",
                    error=f"execution error: {type(exc).__name__}",
                    duration_seconds=duration,
                ),
                observations,
            )
        duration = time.perf_counter() - started

        # Resolve verification through the deny-by-default resolver.
        try:
            resolved = resolve_tool_result_verification(result)
            resolved_status = getattr(resolved, "status", VerificationStatus.NOT_VERIFIED)
        except Exception:  # noqa: BLE001
            resolved_status = VerificationStatus.NOT_VERIFIED

        metadata = result.metadata if isinstance(result.metadata, dict) else {}
        blocked = metadata.get("blocked") is True
        if blocked:
            execution_status = "blocked"
        elif getattr(result, "success", None) is True:
            execution_status = "succeeded"
        else:
            execution_status = "failed"

        if resolved_status is VerificationStatus.VERIFIED:
            verification_status = "verified"
        elif resolved_status is VerificationStatus.VERIFICATION_FAILED:
            verification_status = "verification_failed"
        else:
            verification_status = "not_verified"

        verification_receipt = getattr(result, "verification_receipt", None)
        verifier = ""
        if verification_receipt is not None:
            verifier = str(getattr(verification_receipt, "verifier", "") or "")
        if not verifier:
            try:
                verifier = str(getattr(resolved, "verifier", "") or "")
            except Exception:  # noqa: BLE001
                verifier = ""
        evidence = _safe_evidence(result, resolved_status)
        provenance = _provenance(result, params)
        receipt = getattr(result, "operation_receipt", None)
        confirmation = metadata.get("confirmation") if isinstance(
            metadata.get("confirmation"), dict
        ) else None

        # Lifecycle after execution.
        state = self._step_state_from_outcome(
            execution_status, verification_status, metadata, result
        )
        if not blocked:
            transition(
                ComputerTaskState.VERIFYING,
                f"resolving verification evidence for step {step.index}",
            )
        if state is ComputerTaskState.VERIFIED:
            pass  # task-level VERIFIED is settled after all steps
        elif state is ComputerTaskState.FAILED:
            transition(
                ComputerTaskState.FAILED,
                f"step {step.index} failed: {_short_error(result, metadata)}",
            )
        elif state is ComputerTaskState.BLOCKED:
            transition(
                ComputerTaskState.BLOCKED,
                f"step {step.index} blocked: {_short_error(result, metadata)}",
            )
        elif state is ComputerTaskState.UNKNOWN:
            transition(
                ComputerTaskState.UNKNOWN,
                f"step {step.index} outcome could not be verified",
            )

        # Preserve observation evidence for cross-capability context.
        observation = _observation_record(result, params, evidence, provenance)
        if observation is not None:
            observations = [*observations, observation]

        return (
            ComputerTaskStepResult(
                step_id=step.effective_step_id(),
                index=step.index,
                capability=step.capability,
                tool=tool_name,
                state=state,
                execution_status=execution_status,
                verification_status=verification_status,
                verifier=verifier,
                evidence=evidence,
                content_preview=_preview(result.content),
                error=("" if execution_status == "succeeded" else _short_error(result, metadata)),
                duration_seconds=duration,
                receipt=receipt,
                confirmation=confirmation,
                provenance=provenance,
                expected_active_window=step.expect_active_window_contains,
                untrusted_output=step.capability in _UNTRUSTED_CONTENT_CAPABILITIES,
            ),
            observations,
        )

    def _confirmation_required_for_state(self, step: ComputerTaskStep) -> bool:
        return self._step_requires_confirmation(step)

    def _step_state_from_outcome(
        self,
        execution_status: str,
        verification_status: str,
        metadata: Mapping[str, Any],
        result: ToolResult,
    ) -> ComputerTaskState:
        if execution_status == "blocked":
            return ComputerTaskState.BLOCKED
        if execution_status == "failed":
            failure = str(metadata.get("failure_category") or "")
            if failure in {
                "permission_denied",
                "confirmation_denied",
                "denied",
                "ambiguous_target",
            }:
                return ComputerTaskState.BLOCKED
            return ComputerTaskState.FAILED
        if verification_status == "verification_failed":
            return ComputerTaskState.FAILED
        if verification_status == "verified":
            return ComputerTaskState.VERIFIED
        # Succeeded but no trusted proof of the effect: never claim success.
        return ComputerTaskState.UNKNOWN

    # -- document open (dynamic, evidence-driven) -------------------------

    def _execute_document_open(
        self,
        step: ComputerTaskStep,
        params: dict[str, Any],
        task_id: str,
        transition: Callable[[ComputerTaskState, str], None],
        state_ref: dict[str, ComputerTaskState],
        variables: Mapping[str, Any],
        observations: list[dict[str, Any]],
    ) -> ComputerTaskStepResult:
        started = time.perf_counter()
        path = str(params.get("path") or "").strip()
        basename = str(variables.get("selected_name") or "").strip()
        if not basename:
            basename = path.replace("\\", "/").rsplit("/", 1)[-1]
        if not basename:
            return ComputerTaskStepResult(
                step_id=step.effective_step_id(),
                index=step.index,
                capability=step.capability,
                tool="desktop_activate",
                state=ComputerTaskState.BLOCKED,
                execution_status="blocked",
                verification_status="not_verified",
                error="document.open has no selected file name",
            )

        # Route availability was already checked for the capability; also check
        # the concrete interaction tool chosen at runtime.
        if (
            "desktop_activate" not in self._tools_by_name
            and "desktop_click" not in self._tools_by_name
        ):
            reason = (
                "no authorized desktop interaction tool is available to open"
                " the document"
            )
            transition(ComputerTaskState.BLOCKED, reason)
            blocked = blocked_receipt(
                step_index=step.index,
                reason=reason,
                agent=f"computer_task:{self._agent_id}",
                task_id=task_id,
            )
            record_receipt(blocked)
            return ComputerTaskStepResult(
                step_id=step.effective_step_id(),
                index=step.index,
                capability=step.capability,
                tool="desktop_activate",
                state=ComputerTaskState.BLOCKED,
                execution_status="blocked",
                verification_status="not_verified",
                error=reason,
                receipt=blocked,
                provenance={"selected_path": path, "selected_name": basename},
            )

        # Fresh observation via AppIntelEngine (Mission 8.8): stale context is
        # never acted upon.  One bounded re-observation refreshes a context
        # marked stale by a content/TTL change; if it is still stale we stop.
        context_obj = None
        stale = False
        if self._app_intel is not None:
            try:
                context_obj, stale = self._fresh_app_observation(
                    step.index, "app_context", observations
                )
            except Exception:  # noqa: BLE001
                context_obj = None
                stale = False
        if context_obj is not None and stale:
            reason = "screen observation is stale; refusing to act on outdated state"
            transition(ComputerTaskState.BLOCKED, reason)
            blocked = blocked_receipt(
                step_index=step.index,
                reason=reason,
                agent=f"computer_task:{self._agent_id}",
                task_id=task_id,
            )
            record_receipt(blocked)
            return ComputerTaskStepResult(
                step_id=step.effective_step_id(),
                index=step.index,
                capability=step.capability,
                tool="desktop_activate",
                state=ComputerTaskState.BLOCKED,
                execution_status="blocked",
                verification_status="not_verified",
                error="screen observation is stale; no action was taken",
                receipt=blocked,
                stale_observation=True,
                provenance={"selected_path": path, "selected_name": basename},
            )

        target_window_id = ""
        target_element_id = ""
        chosen_tool = ""
        click_params: dict[str, Any] = {}
        if context_obj is not None:
            wanted = basename.casefold()

            # --- Window matching: collect ALL candidates, never guess on
            # ambiguous matches. ---
            matching_windows: list[Any] = []
            for window in getattr(context_obj, "visible_windows", ()) or ():
                if not isinstance(window, Mapping):
                    # Window entries from the MISSION 7F EventBus are dicts;
                    # entries from MISSION 8.8 AppIntelEngine are AppMetadata
                    # dataclasses.  Read via getattr to support both.
                    title = str(getattr(window, "window_title", "") or "")
                    if wanted in title.casefold():
                        matching_windows.append(window)
                    continue
                title = str(window.get("window_title", "") or "")
                if wanted in title.casefold():
                    matching_windows.append(window)

            if len(matching_windows) == 1:
                target_window_id = str(
                    getattr(matching_windows[0], "window_id", "") or ""
                )
                if target_window_id:
                    chosen_tool = "desktop_activate"
            elif len(matching_windows) > 1:
                # Multiple windows match the requested name.  Report ambiguity
                # instead of guessing which document to open.
                matched_titles = [
                    str(getattr(w, "window_title", "") or "")
                    for w in matching_windows
                ]
                reason = (
                    f"multiple windows match '{basename}': "
                    + ", ".join(f'"{t}"' for t in matched_titles[:5])
                    + (
                        f" (+{len(matched_titles) - 5} more)"
                        if len(matched_titles) > 5
                        else ""
                    )
                )
                transition(ComputerTaskState.BLOCKED, reason)
                blocked = blocked_receipt(
                    step_index=step.index,
                    reason=reason,
                    agent=f"computer_task:{self._agent_id}",
                    task_id=task_id,
                )
                record_receipt(blocked)
                return ComputerTaskStepResult(
                    step_id=step.effective_step_id(),
                    index=step.index,
                    capability=step.capability,
                    tool="desktop_activate",
                    state=ComputerTaskState.BLOCKED,
                    execution_status="blocked",
                    verification_status="not_verified",
                    error=(
                        f"multiple windows match '{basename}'; specify the"
                        " exact window title to disambiguate"
                    ),
                    receipt=blocked,
                    provenance={"selected_path": path, "selected_name": basename},
                )

            # --- Control matching: collect ALL candidates, never guess on
            # ambiguous matches. ---
            if not target_window_id:
                matching_controls: list[dict[str, Any]] = []
                for control in getattr(context_obj, "detected_controls", ()) or (
                ):
                    if not isinstance(control, Mapping):
                        continue
                    name = str(control.get("name") or "")
                    role = str(control.get("role") or "")
                    if (
                        wanted in name.casefold()
                        and role.casefold()
                        in {
                            "button",
                            "listitem",
                            "menuitem",
                            "treeitem",
                            "hyperlink",
                            "text",
                            "item",
                        }
                    ):
                        matching_controls.append(control)

                if len(matching_controls) == 1:
                    control = matching_controls[0]
                    target_element_id = str(
                        control.get("element_id") or ""
                    )
                    wid = str(control.get("window_id") or "")
                    if target_element_id and "desktop_click" in self._tools_by_name:
                        chosen_tool = "desktop_click"
                        click_params = {"element_id": target_element_id}
                        if wid:
                            click_params["window_id"] = wid
                elif len(matching_controls) > 1:
                    matched_names = [
                        str(c.get("name", "") or "")
                        for c in matching_controls[:5]
                    ]
                    reason = (
                        f"multiple controls match '{basename}': "
                        + ", ".join(f'"{n}"' for n in matched_names)
                        + (
                            f" (+{len(matched_names) - 5} more)"
                            if len(matched_names) > 5
                            else ""
                        )
                    )
                    transition(ComputerTaskState.BLOCKED, reason)
                    blocked = blocked_receipt(
                        step_index=step.index,
                        reason=reason,
                        agent=f"computer_task:{self._agent_id}",
                        task_id=task_id,
                    )
                    record_receipt(blocked)
                    return ComputerTaskStepResult(
                        step_id=step.effective_step_id(),
                        index=step.index,
                        capability=step.capability,
                        tool="desktop_activate",
                        state=ComputerTaskState.BLOCKED,
                        execution_status="blocked",
                        verification_status="not_verified",
                        error=(
                            f"multiple controls match '{basename}'; specify the"
                            " exact control name to disambiguate"
                        ),
                        receipt=blocked,
                        provenance={"selected_path": path, "selected_name": basename},
                    )

        if chosen_tool == "desktop_activate" and target_window_id:
            action_params: dict[str, Any] = {"window_id": target_window_id}
            tool_name = "desktop_activate"
        elif chosen_tool == "desktop_click" and click_params:
            action_params = click_params
            tool_name = "desktop_click"
        else:
            transition(
                ComputerTaskState.BLOCKED,
                f"no visible window or control matches '{basename}'; no authorized"
                " opening path is available",
            )
            blocked = blocked_receipt(
                step_index=step.index,
                reason=f"no visible window or control matches '{basename}'",
                agent=f"computer_task:{self._agent_id}",
                task_id=task_id,
            )
            record_receipt(blocked)
            return ComputerTaskStepResult(
                step_id=step.effective_step_id(),
                index=step.index,
                capability=step.capability,
                tool="desktop_activate",
                state=ComputerTaskState.BLOCKED,
                execution_status="blocked",
                verification_status="not_verified",
                error=(
                    f"no visible window or control matches '{basename}'; the"
                    " document cannot be opened through an authorized path"
                ),
                receipt=blocked,
                provenance={"selected_path": path, "selected_name": basename},
            )

        # Confirmation gate: use the real executor with the chosen tool.
        tool_declares_confirmation = bool(
            getattr(
                self._tools_by_name[tool_name].spec,
                "requires_confirmation",
                False,
            )
        )
        confirmation_gate = self._enforce_confirmation and (
            tool_declares_confirmation or self._step_requires_confirmation(step)
        )
        if confirmation_gate:
            transition(
                ComputerTaskState.AUTHORIZATION_REQUIRED,
                f"step {step.index} ({tool_name}) requires confirmation",
            )
        elif state_ref["state"] is ComputerTaskState.PLANNED:
            transition(
                ComputerTaskState.AUTHORIZED,
                "capability, policy and availability checks passed",
            )
        if not confirmation_gate:
            transition(
                ComputerTaskState.RUNNING,
                f"executing step {step.index}: {tool_name} for {basename}",
            )
        call = ToolCall(
            id=f"computer-{task_id[:12]}-{step.index}-doc",
            name=tool_name,
            arguments=json.dumps(action_params, ensure_ascii=False, sort_keys=True),
        )
        try:
            result = self._executor.execute(call)
        except Exception as exc:  # noqa: BLE001
            return ComputerTaskStepResult(
                step_id=step.effective_step_id(),
                index=step.index,
                capability=step.capability,
                tool=tool_name,
                state=ComputerTaskState.UNKNOWN,
                execution_status="unknown",
                verification_status="not_verified",
                error=f"execution error: {type(exc).__name__}",
                duration_seconds=time.perf_counter() - started,
                provenance={"selected_path": path, "selected_name": basename},
            )
        duration = time.perf_counter() - started
        try:
            resolved = resolve_tool_result_verification(result)
            resolved_status = getattr(resolved, "status", VerificationStatus.NOT_VERIFIED)
        except Exception:  # noqa: BLE001
            resolved_status = VerificationStatus.NOT_VERIFIED
        metadata = result.metadata if isinstance(result.metadata, dict) else {}
        blocked = metadata.get("blocked") is True
        execution_status = (
            "blocked"
            if blocked
            else ("succeeded" if getattr(result, "success", None) is True else "failed")
        )
        if resolved_status is VerificationStatus.VERIFIED:
            verification_status = "verified"
        elif resolved_status is VerificationStatus.VERIFICATION_FAILED:
            verification_status = "verification_failed"
        else:
            verification_status = "not_verified"
        evidence = _safe_evidence(result, resolved_status)
        provenance = _provenance(result, action_params)
        provenance.update({"selected_path": path, "selected_name": basename})
        receipt = getattr(result, "operation_receipt", None)
        confirmation = (
            metadata.get("confirmation")
            if isinstance(metadata.get("confirmation"), dict)
            else None
        )
        verifier = ""
        verification_receipt = getattr(result, "verification_receipt", None)
        if verification_receipt is not None:
            verifier = str(getattr(verification_receipt, "verifier", "") or "")

        state = self._step_state_from_outcome(
            execution_status, verification_status, metadata, result
        )
        if not blocked:
            transition(
                ComputerTaskState.VERIFYING,
                f"resolving verification evidence for step {step.index}",
            )

        # Post-action semantic verification: the foreground window must match
        # the selected document, read from a fresh trusted observation.
        semantic_ok = False
        semantic_reason = ""
        if state is ComputerTaskState.VERIFIED and self._app_intel is not None:
            try:
                after, after_stale = self._fresh_app_observation(
                    step.index, "post_action_app_context", observations
                )
                title = _window_title(after)
                active_app = _app_name(after)
                semantic_ok = (
                    not after_stale
                    and basename.casefold() in title.casefold()
                )
                if not semantic_ok:
                    semantic_reason = (
                        f"foreground window '{title}' does not match the selected"
                        f" document '{basename}'"
                    )
                evidence = {
                    **evidence,
                    "selected_document_is_foreground": semantic_ok,
                    "post_observation_sha256": str(
                        getattr(after, "observation_sha256", "") or ""
                    ),
                }
                provenance["post_active_window_title"] = title
                provenance["post_active_app"] = active_app
                observations.append(
                    {
                        "kind": "post_action_semantic_check",
                        "step_index": step.index,
                        "observation_sha256": str(
                            getattr(after, "observation_sha256", "") or ""
                        ),
                        "active_app": active_app,
                        "active_window_title": title,
                        "context_stale": after_stale,
                        "selected_document_is_foreground": semantic_ok,
                    }
                )
            except Exception:  # noqa: BLE001
                semantic_ok = False
                semantic_reason = "post-action observation failed"
        elif state is ComputerTaskState.VERIFIED and self._app_intel is None:
            semantic_ok = False
            semantic_reason = "no application context source is available to verify the opened document"

        if state is ComputerTaskState.VERIFIED and not semantic_ok:
            state = ComputerTaskState.FAILED
            verification_status = "verification_failed"
            evidence = {**evidence, "selected_document_is_foreground": False}

        if state is ComputerTaskState.VERIFIED:
            pass
        elif state is ComputerTaskState.FAILED:
            transition(
                ComputerTaskState.FAILED,
                semantic_reason
                or f"step {step.index} failed: {_short_error(result, metadata)}",
            )
        elif state is ComputerTaskState.BLOCKED:
            transition(
                ComputerTaskState.BLOCKED,
                f"step {step.index} blocked: {_short_error(result, metadata)}",
            )
        elif state is ComputerTaskState.UNKNOWN:
            transition(
                ComputerTaskState.UNKNOWN,
                f"step {step.index} outcome could not be verified",
            )

        return ComputerTaskStepResult(
            step_id=step.effective_step_id(),
            index=step.index,
            capability=step.capability,
            tool=tool_name,
            state=state,
            execution_status=execution_status,
            verification_status=verification_status,
            verifier=verifier,
            evidence=evidence,
            content_preview=_preview(result.content),
            error=(
                semantic_reason
                if semantic_reason
                else ("" if execution_status == "succeeded" else _short_error(result, metadata))
            ),
            duration_seconds=duration,
            receipt=receipt,
            confirmation=confirmation,
            stale_observation=False,
            provenance=provenance,
            expected_active_window=basename,
        )

    # -- observations -----------------------------------------------------

    def _fresh_app_observation(
        self,
        step_index: int,
        kind: str,
        observations: list[dict[str, Any]],
    ) -> tuple[Any, bool]:
        """Return a fresh AppContext, refreshing once if it reports stale.

        ``AppIntelEngine`` marks an observation stale when the screen changed
        since the cached one or when its TTL elapsed.  A single bounded
        re-observation confirms the current state; if it is still stale after
        that, the caller refuses to act on it.
        """
        context_obj = self._app_intel.observe(force_refresh=True)
        stale = bool(getattr(context_obj, "is_stale", False))
        observations.append(
            {
                "kind": kind,
                "step_index": step_index,
                "observation_sha256": str(
                    getattr(context_obj, "observation_sha256", "") or ""
                ),
                "active_app": _app_name(context_obj),
                "active_window_title": _window_title(context_obj),
                "context_stale": stale,
            }
        )
        if stale:
            context_obj = self._app_intel.observe(force_refresh=True)
            stale = bool(getattr(context_obj, "is_stale", False))
            observations.append(
                {
                    "kind": f"{kind}_refresh",
                    "step_index": step_index,
                    "observation_sha256": str(
                        getattr(context_obj, "observation_sha256", "") or ""
                    ),
                    "active_app": _app_name(context_obj),
                    "active_window_title": _window_title(context_obj),
                    "context_stale": stale,
                }
            )
        return context_obj, stale

    # -- evidence propagation & finish -----------------------------------

    def _propagate_variables(
        self,
        step: ComputerTaskStep,
        result: ComputerTaskStepResult,
        variables: dict[str, Any],
        plan: ComputerTaskPlan,
    ) -> None:
        if step.capability == CAP_WORKSPACE_SEARCH and result.execution_status == "succeeded":
            selected = _select_workspace_match(result)
            if selected:
                variables["selected_path"] = str(selected.get("path") or "")
                name = str(selected.get("name") or "")
                if not name:
                    name = variables["selected_path"].replace("\\", "/").rsplit("/", 1)[-1]
                variables["selected_name"] = name
                result.provenance["selected_path"] = variables["selected_path"]
                result.provenance["selected_name"] = variables["selected_name"]
        if step.capability in {CAP_APP_CONTEXT, CAP_SCREEN_OBSERVE, CAP_SCREEN_UNDERSTAND}:
            title = str(result.provenance.get("foreground_title") or "")
            wid = str(result.provenance.get("foreground_window_id") or "")
            app = str(result.provenance.get("foreground_app") or "")
            if title:
                variables["active_window_title"] = title
            if wid:
                variables["active_window_id"] = wid
            if app:
                variables["active_app"] = app
        if result.verified and step.capability == CAP_DOCUMENT_OPEN:
            variables["opened_document"] = variables.get("selected_name", "")
        # Record which capabilities were involved for the completion report.
        _ = plan

    def _settle_final_state(
        self,
        transition: Callable[[ComputerTaskState, str], None],
        plan: ComputerTaskPlan,
        step_results: list[ComputerTaskStepResult],
    ) -> None:
        if len(step_results) != len(plan.steps):
            # Stopped early; decide from the last step outcome.
            pass
        if not step_results:
            transition(ComputerTaskState.BLOCKED, "no step was executed")
            return
        last = step_results[-1]
        if any(
            r.state is ComputerTaskState.BLOCKED for r in step_results
        ):
            transition(ComputerTaskState.BLOCKED, "a step was blocked")
            return
        if any(r.state is ComputerTaskState.FAILED for r in step_results):
            transition(ComputerTaskState.FAILED, "a step failed or failed verification")
            return
        if any(r.state is ComputerTaskState.UNKNOWN for r in step_results):
            transition(
                ComputerTaskState.UNKNOWN,
                "a step's outcome could not be verified; no automatic retry",
            )
            return
        if len(step_results) == len(plan.steps) and all(
            r.state is ComputerTaskState.VERIFIED for r in step_results
        ):
            if last.state is ComputerTaskState.VERIFIED:
                transition(
                    ComputerTaskState.VERIFIED,
                    "all planned steps executed and were independently verified",
                )
            return
        transition(
            ComputerTaskState.BLOCKED,
            "plan did not complete all planned steps",
        )

    def _finish(
        self,
        task_id: str,
        goal: str,
        plan: ComputerTaskPlan,
        state: ComputerTaskState,
        transitions: list[StateTransition],
        step_results: list[ComputerTaskStepResult],
        receipts: list[Any],
        observations: list[dict[str, Any]],
        variables: Mapping[str, Any],
        started: float,
    ) -> ComputerTaskResult:
        duration = time.perf_counter() - started
        evidence: list[dict[str, Any]] = []
        for item in step_results:
            if item.evidence:
                evidence.append(
                    {
                        "step_id": item.step_id,
                        "capability": item.capability,
                        "tool": item.tool,
                        "verification_status": item.verification_status,
                        "evidence": dict(item.evidence),
                    }
                )
        completed = sum(1 for r in step_results if r.execution_status == "succeeded")
        verified = sum(1 for r in step_results if r.verified)
        blocked_count = sum(1 for r in step_results if r.state is ComputerTaskState.BLOCKED)
        failed_count = sum(1 for r in step_results if r.state is ComputerTaskState.FAILED)
        unknown_count = sum(1 for r in step_results if r.state is ComputerTaskState.UNKNOWN)
        blocked_reason = ""
        if state is ComputerTaskState.BLOCKED:
            for r in step_results:
                if r.state is ComputerTaskState.BLOCKED and r.error:
                    blocked_reason = r.error
                    break
            if not blocked_reason and transitions:
                blocked_reason = transitions[-1].reason
        summary = _completion_summary(
            state, plan, step_results, variables, blocked_reason
        )
        verification_summary = (
            f"{verified}/{len(plan.steps)} planned steps verified"
            f" ({completed} executed successfully)"
        )
        report = CompletionReport(
            state=state,
            goal=goal,
            summary=summary,
            steps_total=len(plan.steps),
            steps_completed=completed,
            steps_verified=verified,
            steps_blocked=blocked_count,
            steps_failed=failed_count,
            steps_unknown=unknown_count,
            verified=(state is ComputerTaskState.VERIFIED),
            evidence=tuple(evidence),
            blocked_reason=blocked_reason,
            verification_summary=verification_summary,
            untrusted_content_used_for_control=False,
        )
        result = ComputerTaskResult(
            task_id=task_id,
            goal=goal,
            plan=plan,
            state=state,
            transitions=tuple(transitions),
            steps=tuple(step_results),
            receipts=tuple(receipts),
            evidence=tuple(evidence),
            observations=tuple(observations),
            completion=report,
            duration_seconds=duration,
        )
        self._task_results_by_id[task_id] = result
        self._task_records[task_id] = result
        return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _app_name(context: Any) -> str:
    metadata = getattr(context, "active_app", None)
    if metadata is None:
        return ""
    return str(getattr(metadata, "app_name", "") or "")


def _window_title(context: Any) -> str:
    metadata = getattr(context, "active_window", None)
    if metadata is None:
        metadata = getattr(context, "active_app", None)
    if metadata is None:
        return ""
    return str(getattr(metadata, "window_title", "") or "")


def _preview(content: Any, limit: int = 400) -> str:
    text = str(content or "")
    if len(text) > limit:
        return text[: limit - 1] + "\u2026"
    return text


def _short_error(result: ToolResult, metadata: Mapping[str, Any]) -> str:
    category = str(metadata.get("failure_category") or "")
    refusal = str(metadata.get("refusal") or "")
    content = _preview(getattr(result, "content", ""), 200)
    if refusal and content:
        return f"{refusal}: {content}"
    if category and content:
        return f"{category}: {content}"
    return content or refusal or category or "tool reported failure"


def _safe_evidence(result: ToolResult, resolved_status: Any) -> dict[str, Any]:
    evidence: dict[str, Any] = {"verification_status": getattr(resolved_status, "value", str(resolved_status))}
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    for key in ("desktop_evidence", "browser_evidence"):
        value = metadata.get(key)
        if isinstance(value, Mapping):
            # Preserve digests and boolean facts only; never raw screen text.
            cleaned = {
                str(k): v
                for k, v in value.items()
                if isinstance(v, (bool, int, float, str)) and len(str(v)) <= 160
            }
            evidence[key] = cleaned
    # Trusted verifier evidence is already allowlisted by the verifier module.
    verification = getattr(result, "verification", None)
    if verification is not None:
        ver_evidence = getattr(verification, "evidence", None)
        if isinstance(ver_evidence, Mapping):
            evidence["verifier_evidence"] = {
                str(k): bool(v) if not isinstance(v, (int, str)) else v
                for k, v in ver_evidence.items()
                if isinstance(v, (bool, int, str))
            }
    if isinstance(metadata.get("failure_category"), str) and metadata["failure_category"]:
        evidence["failure_category"] = metadata["failure_category"]
    if isinstance(metadata.get("refusal"), str) and metadata["refusal"]:
        evidence["refusal"] = metadata["refusal"]
    if metadata.get("blocked") is True:
        evidence["blocked"] = True
    return evidence


def _provenance(result: ToolResult, params: Mapping[str, Any]) -> dict[str, Any]:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    evidence = {}
    for key in ("desktop_evidence", "browser_evidence"):
        value = metadata.get(key)
        if isinstance(value, Mapping):
            for digest_key in (
                "observation_sha256",
                "state_sha256_before",
                "state_sha256_after",
                "text_sha256",
                "page_sha256",
                "backend",
                "window_id",
                "app",
                "url",
                "final_url",
                "title",
            ):
                if digest_key in value and value[digest_key] not in ("", None):
                    evidence[digest_key] = value[digest_key]
    for key in (
        "path",
        "workspace_id",
        "workspace_root_id",
        "foreground_app",
        "foreground_title",
        "foreground_window_id",
        "window_id",
        "title",
        "url",
        "final_url",
        "changed",
    ):
        if key in metadata and metadata[key] not in ("", None):
            evidence[key] = metadata[key]
    if isinstance(params, Mapping) and params.get("path"):
        evidence.setdefault("requested_path", params["path"])
    # Workspace search hits are propagated as bounded path/name references so a
    # later step can resolve $selected_path without trusting file content.
    results = metadata.get("results")
    if getattr(result, "tool_name", "") == "workspace_search" and isinstance(
        results, list
    ):
        compact: list[dict[str, Any]] = []
        for item in results[:20]:
            if not isinstance(item, Mapping):
                continue
            compact.append(
                {
                    "path": str(item.get("path") or "")[:300],
                    "name": str(item.get("name") or ""),
                    "type": str(item.get("type") or ""),
                    "line": item.get("line") if isinstance(item.get("line"), int) else None,
                }
            )
        evidence["workspace_results"] = compact
    return evidence


def _observation_record(
    result: ToolResult,
    params: Mapping[str, Any],
    evidence: Mapping[str, Any],
    provenance: Mapping[str, Any],
) -> Optional[dict[str, Any]]:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    desktop_evidence = metadata.get("desktop_evidence")
    if isinstance(desktop_evidence, Mapping) and desktop_evidence.get("observation_sha256"):
        return {
            "kind": "desktop_observation",
            "tool": getattr(result, "tool_name", ""),
            "observation_sha256": desktop_evidence.get("observation_sha256"),
            "action": desktop_evidence.get("action", ""),
            "backend": desktop_evidence.get("backend", ""),
            "window_id": desktop_evidence.get("window_id", ""),
            "app": desktop_evidence.get("app", ""),
        }
    if isinstance(desktop_evidence, Mapping) and desktop_evidence.get("state_sha256_after"):
        return {
            "kind": "desktop_state_change",
            "tool": getattr(result, "tool_name", ""),
            "state_sha256_before": desktop_evidence.get("state_sha256_before", ""),
            "state_sha256_after": desktop_evidence.get("state_sha256_after", ""),
            "changed": bool(desktop_evidence.get("changed")),
        }
    return None


def _select_workspace_match(result: ComputerTaskStepResult) -> Optional[dict[str, Any]]:
    # Workspace search metadata is captured in provenance?  We only stored a
    # bounded subset there; re-read the results list carried in the step result
    # evidence if present.  ``_execute_standard_step`` stores a compact copy in
    # ``result.provenance`` for search hits.
    hits = result.provenance.get("workspace_results")
    if not isinstance(hits, list) or not hits:
        return None
    for hit in hits:
        if isinstance(hit, Mapping) and hit.get("type") == "filename":
            return dict(hit)
    first = hits[0]
    return dict(first) if isinstance(first, Mapping) else None


def _completion_summary(
    state: ComputerTaskState,
    plan: ComputerTaskPlan,
    step_results: Sequence[ComputerTaskStepResult],
    variables: Mapping[str, Any],
    blocked_reason: str,
) -> str:
    if state is ComputerTaskState.VERIFIED:
        opened = str(variables.get("opened_document") or "")
        if opened:
            return (
                f"Completed {len(plan.steps)} verified step(s); opened"
                f" '{opened}' and confirmed it is the foreground window."
            )
        tools = ", ".join(
            f"{r.tool} ({r.verification_status})" for r in step_results
        )
        return f"Completed {len(plan.steps)} verified step(s): {tools}."
    if state is ComputerTaskState.BLOCKED:
        return f"Task blocked before completion: {blocked_reason or 'capability unavailable'}"
    if state is ComputerTaskState.FAILED:
        errors = [r.error for r in step_results if r.state is ComputerTaskState.FAILED and r.error]
        detail = errors[0] if errors else "a step failed or failed verification"
        return f"Task failed: {detail}"
    if state is ComputerTaskState.UNKNOWN:
        return (
            "Task outcome is unknown: a step's effect could not be independently"
            " verified. No automatic retry was attempted."
        )
    return f"Task ended in state {state.value}."


# ---------------------------------------------------------------------------
# Public helper
# ---------------------------------------------------------------------------


def run_computer_task(
    goal_or_plan: Any,
    tools: Sequence[Any],
    *,
    app_config: Any = None,
    capability_policy: Any = None,
    context: Optional[Mapping[str, Any]] = None,
    **kwargs: Any,
) -> ComputerTaskResult:
    """Convenience wrapper: build an orchestrator and run one bounded task."""
    orchestrator = ComputerTaskOrchestrator(
        tools,
        app_config=app_config,
        capability_policy=capability_policy,
        **kwargs,
    )
    return orchestrator.run(goal_or_plan, context=context)


__all__ = [
    "CompletionReport",
    "ComputerTaskOrchestrator",
    "ComputerTaskPlan",
    "ComputerTaskPlanner",
    "ComputerTaskResult",
    "ComputerTaskState",
    "ComputerTaskStep",
    "ComputerTaskStepResult",
    "StateTransition",
    "TERMINAL_TASK_STATES",
    "TaskLifecycleState",
    "VALID_TRANSITIONS",
    "run_computer_task",
]
