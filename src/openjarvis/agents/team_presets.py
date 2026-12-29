"""Ten-role Agent Center team presets and parallel cross-check runner.

The Agent Center exposes a fixed set of ten specialist roles built on the
agent templates that ship with OpenJarvis.  A team preset names the roles
that should work on a task, and :func:`run_team` executes those roles in
parallel, collects structured receipts, and asks a verifier to cross-check
the combined output.

Nothing in this module talks to a model directly: callers pass a role
executor (and optionally a verifier executor).  That keeps the orchestration
logic deterministic and unit-testable, and lets the HTTP layer plug in the
runtime's configured inference engine without duplicating prompt handling.
"""

from __future__ import annotations

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from openjarvis.templates.agent_templates import AgentTemplate, load_template


# ---------------------------------------------------------------------------
# Role and preset model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TeamRole:
    """A specialist role in the Agent Center."""

    id: str
    name: str
    description: str
    primary_template: str
    supporting_templates: tuple[str, ...] = ()
    lane: str = "general"
    capabilities: tuple[str, ...] = ()
    extra_tools: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "primary_template": self.primary_template,
            "supporting_templates": list(self.supporting_templates),
            "lane": self.lane,
            "capabilities": list(self.capabilities),
            "extra_tools": list(self.extra_tools),
        }


@dataclass(frozen=True, slots=True)
class TeamPreset:
    """A named group of roles that can be instantiated or run as a team."""

    id: str
    name: str
    description: str
    role_ids: tuple[str, ...]
    verifier_role_id: Optional[str] = None
    max_parallel: int = 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "role_ids": list(self.role_ids),
            "verifier_role_id": self.verifier_role_id,
            "max_parallel": self.max_parallel,
            "role_count": len(self.role_ids),
        }


# ---------------------------------------------------------------------------
# The ten Agent Center roles
# ---------------------------------------------------------------------------

_ROLES: tuple[TeamRole, ...] = (
    TeamRole(
        id="main",
        name="Main Orchestrator",
        description=(
            "Owns the user goal, frames the work for the other roles, resolves "
            "conflicts between their findings, and produces the final answer."
        ),
        primary_template="assistant",
        supporting_templates=("architect", "meeting-prep"),
        lane="coordination",
        capabilities=("goal_framing", "routing", "synthesis", "user_alignment"),
        extra_tools=("memory_search", "memory_store"),
    ),
    TeamRole(
        id="research",
        name="Research Analyst",
        description=(
            "Gathers and structures facts, compares sources, and turns raw "
            "findings into a concise evidence-backed briefing."
        ),
        primary_template="deep-researcher",
        supporting_templates=("data-analyst",),
        lane="discovery",
        capabilities=("source_gathering", "comparison", "quantitative_analysis"),
    ),
    TeamRole(
        id="coding",
        name="Coding Engineer",
        description=(
            "Reviews, debugs, and designs code changes with explicit attention "
            "to correctness, maintainability, and tests."
        ),
        primary_template="code-reviewer",
        supporting_templates=("debugger", "architect"),
        lane="build",
        capabilities=("code_review", "debugging", "implementation_planning"),
    ),
    TeamRole(
        id="browser",
        name="Browser Operator",
        description=(
            "Navigates web pages, extracts structured information, and reports "
            "what a browser action actually returned instead of guessing."
        ),
        primary_template="deep-researcher",
        supporting_templates=("fact-checker",),
        lane="web",
        capabilities=("web_navigation", "page_extraction", "source_capture"),
        extra_tools=("browser_navigate", "browser_read", "browser_extract", "http_request"),
    ),
    TeamRole(
        id="computer",
        name="Computer Operator",
        description=(
            "Inspects the desktop, plans safe local actions, and reports tool "
            "results and failures precisely."
        ),
        primary_template="assistant",
        supporting_templates=("monitor", "debugger"),
        lane="desktop",
        capabilities=("desktop_observation", "local_action_planning", "shell_inspection"),
        extra_tools=(
            "desktop_screen",
            "desktop_click",
            "desktop_type",
            "desktop_open_app",
            "shell_exec",
        ),
    ),
    TeamRole(
        id="memory",
        name="Memory Curator",
        description=(
            "Captures important decisions, preferences, and open threads so "
            "later runs can retrieve durable context."
        ),
        primary_template="note-taker",
        supporting_templates=("summarizer",),
        lane="memory",
        capabilities=("note_taking", "summarization", "context_retention"),
        extra_tools=("memory_store", "memory_search"),
    ),
    TeamRole(
        id="planning",
        name="Planning Architect",
        description=(
            "Breaks ambiguous requests into milestones, dependencies, risks, "
            "and an executable sequence of next steps."
        ),
        primary_template="architect",
        supporting_templates=("meeting-prep",),
        lane="planning",
        capabilities=("decomposition", "dependency_mapping", "risk_planning"),
        extra_tools=("file_write",),
    ),
    TeamRole(
        id="security",
        name="Security Auditor",
        description=(
            "Looks for unsafe assumptions, credential exposure, permission "
            "gaps, and destructive operations before work is executed."
        ),
        primary_template="security-auditor",
        supporting_templates=("code-reviewer",),
        lane="security",
        capabilities=("threat_review", "permission_review", "safe_change_checks"),
    ),
    TeamRole(
        id="monitoring",
        name="Monitoring Operator",
        description=(
            "Watches recurring signals, triages incoming items, and reports "
            "only observable changes with timestamps and evidence."
        ),
        primary_template="monitor",
        supporting_templates=("inbox-triager",),
        lane="operations",
        capabilities=("watch_routines", "triage", "change_detection"),
    ),
    TeamRole(
        id="knowledge",
        name="Knowledge Synthesizer",
        description=(
            "Verifies claims, summarizes the result, clarifies wording, and "
            "teaches the key takeaway without inventing evidence."
        ),
        primary_template="fact-checker",
        supporting_templates=("summarizer", "translator", "tutor", "writer"),
        lane="knowledge",
        capabilities=("fact_checking", "synthesis", "explanation", "localization"),
        extra_tools=("file_read",),
    ),
)

_ROLE_BY_ID: dict[str, TeamRole] = {role.id: role for role in _ROLES}

_TEAM_PRESETS: tuple[TeamPreset, ...] = (
    TeamPreset(
        id="full-ecosystem",
        name="Full Ecosystem Team",
        description=(
            "All ten Agent Center roles: orchestration, research, coding, "
            "browser, computer, memory, planning, security, monitoring, and knowledge."
        ),
        role_ids=tuple(role.id for role in _ROLES),
        verifier_role_id="knowledge",
        max_parallel=2,
    ),
    TeamPreset(
        id="research-squad",
        name="Research & Fact-Check Team",
        description="Plans, researches, browses sources, checks facts, and stores durable notes.",
        role_ids=("main", "research", "browser", "knowledge", "memory", "planning"),
        verifier_role_id="knowledge",
        max_parallel=2,
    ),
    TeamPreset(
        id="engineering-squad",
        name="Engineering & Security Team",
        description="Plans, reviews and debugs code, checks desktop context, and audits safety.",
        role_ids=("main", "coding", "browser", "computer", "security", "knowledge"),
        verifier_role_id="security",
        max_parallel=2,
    ),
    TeamPreset(
        id="operations-squad",
        name="Operations & Monitoring Team",
        description="Watches signals, triages items, checks web/desktop state, and reports changes.",
        role_ids=("main", "monitoring", "browser", "computer", "memory", "security"),
        verifier_role_id="main",
        max_parallel=2,
    ),
    TeamPreset(
        id="personal-assistant",
        name="Personal Assistant Team",
        description="A lean daily-planning team for goals, schedule, browsing, notes, and concise answers.",
        role_ids=("main", "planning", "browser", "memory", "knowledge"),
        verifier_role_id="knowledge",
        max_parallel=2,
    ),
)

_PRESET_BY_ID: dict[str, TeamPreset] = {preset.id: preset for preset in _TEAM_PRESETS}


# ---------------------------------------------------------------------------
# Catalog helpers
# ---------------------------------------------------------------------------


def _builtin_templates_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "templates" / "data"


def get_role(role_id: str) -> TeamRole:
    """Return a role by id, raising ``KeyError`` when unknown."""
    try:
        return _ROLE_BY_ID[role_id]
    except KeyError as exc:
        raise KeyError(f"Unknown agent team role: {role_id}") from exc


def get_preset(preset_id: str) -> TeamPreset:
    """Return a team preset by id, raising ``KeyError`` when unknown."""
    try:
        return _PRESET_BY_ID[preset_id]
    except KeyError as exc:
        raise KeyError(f"Unknown agent team preset: {preset_id}") from exc


def load_role_template(role_id: str) -> AgentTemplate:
    """Load the built-in AgentTemplate backing *role_id*.

    Built-in templates are always read from the packaged ``templates/data``
    directory so team behaviour does not drift with a user's local files.
    """
    role = get_role(role_id)
    path = _builtin_templates_dir() / f"{role.primary_template}.toml"
    if not path.is_file():
        raise FileNotFoundError(
            f"Template {role.primary_template!r} for role {role_id!r} was not found at {path}"
        )
    return load_template(path)


def resolved_role_tools(role_id: str) -> tuple[str, ...]:
    """Return the ordered, de-duplicated tool list for *role_id*."""
    role = get_role(role_id)
    template = load_role_template(role_id)
    seen: set[str] = set()
    tools: list[str] = []
    for name in (*template.tools, *role.extra_tools):
        if name not in seen:
            seen.add(name)
            tools.append(name)
    return tuple(tools)


def describe_role(role_id: str) -> dict[str, Any]:
    role = get_role(role_id)
    template = load_role_template(role_id)
    entry = role.to_dict()
    entry.update(
        {
            "agent_type": template.agent_type,
            "tools": list(resolved_role_tools(role_id)),
            "template_name": template.name,
            "template_description": template.description,
        }
    )
    return entry


def list_roles() -> list[dict[str, Any]]:
    """Return the ten role definitions with their resolved template tools."""
    return [describe_role(role.id) for role in _ROLES]


def list_presets() -> list[dict[str, Any]]:
    """Return all team presets in catalog order."""
    return [preset.to_dict() for preset in _TEAM_PRESETS]


def get_team_catalog() -> dict[str, Any]:
    """Return ``{"roles": [...], "presets": [...]}`` for API/UI consumers."""
    return {"roles": list_roles(), "presets": list_presets()}


# ---------------------------------------------------------------------------
# Task planning
# ---------------------------------------------------------------------------

_ROLE_SYSTEM_SUFFIX = (
    "\n\nTeam discipline: contribute only what your role can support; state "
    "uncertainty and missing evidence explicitly; do not claim a tool ran "
    "unless you actually received its result."
)

_VERIFIER_SYSTEM_PROMPT = (
    "You are the independent cross-check verifier for a multi-role Jarvis "
    "team. You receive the original task and each role's output. Check that "
    "every required role produced a substantive answer, that key claims do "
    "not contradict each other, and that unsupported claims are called out. "
    "Return strict JSON only with keys: status (\"passed\" or \"failed\"), "
    "summary (short string), and issues (array of short strings). "
    "Pass only when the team output is coherent and sufficient for the task; "
    "otherwise fail with concrete issues."
)


@dataclass(frozen=True, slots=True)
class RoleTask:
    """Everything a role executor needs to answer one team contribution."""

    team_id: str
    preset_id: str
    task: str
    role: TeamRole
    index: int
    total: int
    template_name: str
    agent_type: str
    tools: tuple[str, ...]
    system_prompt: str
    prompt: str
    max_turns: int
    temperature: float
    is_verifier_role: bool = False

    def to_dict(self, *, include_prompts: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "team_id": self.team_id,
            "preset_id": self.preset_id,
            "index": self.index,
            "total": self.total,
            "is_verifier_role": self.is_verifier_role,
            "role": self.role.to_dict(),
            "template_name": self.template_name,
            "agent_type": self.agent_type,
            "tools": list(self.tools),
            "max_turns": self.max_turns,
            "temperature": self.temperature,
        }
        if include_prompts:
            payload["system_prompt"] = self.system_prompt
            payload["prompt"] = self.prompt
        return payload


@dataclass(frozen=True, slots=True)
class VerifierTask:
    """Input passed to an optional independent verifier executor."""

    team_id: str
    preset_id: str
    task: str
    system_prompt: str
    prompt: str
    role_outputs: tuple[dict[str, Any], ...]
    plan: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "team_id": self.team_id,
            "preset_id": self.preset_id,
            "task": self.task,
            "role_outputs": list(self.role_outputs),
            "plan": self.plan,
        }


def _normalise_task(task: str) -> str:
    cleaned = (task or "").strip()
    return cleaned or "Complete the requested task and report concrete, evidence-backed results."


def _normalise_max_parallel(value: Any, role_count: int, default: int) -> int:
    if value is None:
        requested = default
    else:
        try:
            requested = int(value)
        except (TypeError, ValueError):
            requested = default
    # The default is deliberately conservative for single-resident local
    # models; callers may explicitly request more workers up to the role count.
    return max(1, min(requested, max(1, role_count), 8))


def _select_role_ids(
    preset: TeamPreset, role_ids: Optional[Sequence[str]]
) -> list[str]:
    selected = list(preset.role_ids if role_ids is None else role_ids)
    if not selected:
        raise ValueError("A team run needs at least one role")
    deduped: list[str] = []
    for role_id in selected:
        if role_id not in _ROLE_BY_ID:
            raise KeyError(f"Unknown agent team role: {role_id}")
        if role_id not in deduped:
            deduped.append(role_id)
    return deduped


def _compose_role_prompt(
    role: TeamRole,
    task: str,
    *,
    index: int,
    total: int,
    is_verifier_role: bool,
) -> str:
    verifier_note = (
        " You also own the final fact-check perspective; flag unsupported "
        "claims and identify what should be cross-checked."
        if is_verifier_role
        else ""
    )
    return (
        f"You are role {index + 1} of {total} in an OpenJarvis Agent Center team.\n"
        f"Role: {role.name} ({role.id})\n"
        f"Focus: {role.description}{verifier_note}\n\n"
        f"User task:\n{task}\n\n"
        "Produce your contribution for this role. Keep it concise and "
        "actionable, separate observed facts from assumptions, and list any "
        "blocker or missing input."
    )


def _compose_role_system_prompt(template: AgentTemplate, role: TeamRole) -> str:
    base = (template.system_prompt or "").strip()
    if not base:
        base = f"You are the {role.name} specialist in an OpenJarvis team."
    return base + _ROLE_SYSTEM_SUFFIX


def build_role_tasks(
    preset_id: str,
    task: str,
    *,
    role_ids: Optional[Sequence[str]] = None,
    team_id: Optional[str] = None,
) -> list[RoleTask]:
    """Build executable role tasks for *preset_id* and *task*."""
    preset = get_preset(preset_id)
    selected = _select_role_ids(preset, role_ids)
    normalised_task = _normalise_task(task)
    actual_team_id = team_id or f"team-{uuid.uuid4().hex[:12]}"
    tasks: list[RoleTask] = []
    for index, role_id in enumerate(selected):
        role = get_role(role_id)
        template = load_role_template(role_id)
        is_verifier = preset.verifier_role_id == role_id
        tasks.append(
            RoleTask(
                team_id=actual_team_id,
                preset_id=preset.id,
                task=normalised_task,
                role=role,
                index=index,
                total=len(selected),
                template_name=template.name,
                agent_type=template.agent_type,
                tools=resolved_role_tools(role_id),
                system_prompt=_compose_role_system_prompt(template, role),
                prompt=_compose_role_prompt(
                    role,
                    normalised_task,
                    index=index,
                    total=len(selected),
                    is_verifier_role=is_verifier,
                ),
                max_turns=template.max_turns,
                temperature=template.temperature,
                is_verifier_role=is_verifier,
            )
        )
    return tasks


def build_team_plan(
    preset_id: str,
    task: str,
    *,
    role_ids: Optional[Sequence[str]] = None,
    max_parallel: Optional[int] = None,
    team_id: Optional[str] = None,
) -> dict[str, Any]:
    """Return a JSON-serialisable execution plan for a team preset."""
    preset = get_preset(preset_id)
    role_tasks = build_role_tasks(
        preset.id, task, role_ids=role_ids, team_id=team_id
    )
    workers = _normalise_max_parallel(max_parallel, len(role_tasks), preset.max_parallel)
    result: dict[str, Any] = {
        "team_id": role_tasks[0].team_id,
        "preset": preset.to_dict(),
        "task": role_tasks[0].task,
        "max_parallel": workers,
        "role_count": len(role_tasks),
        "roles": [rt.to_dict() for rt in role_tasks],
    }
    return result


# ---------------------------------------------------------------------------
# Execution receipts
# ---------------------------------------------------------------------------


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    return str(value)


def _text_of(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        for key in ("content", "text", "output", "message"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return json.dumps(_json_safe(value), ensure_ascii=False)
    if value is None:
        return ""
    return str(value).strip()


@dataclass(slots=True)
class RoleResult:
    role_id: str
    role_name: str
    status: str  # completed | empty | failed
    output: Any = None
    text: str = ""
    error: Optional[str] = None
    duration_ms: float = 0.0
    started_at_ms: int = 0
    finished_at_ms: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_id": self.role_id,
            "role_name": self.role_name,
            "status": self.status,
            "output": _json_safe(self.output),
            "text": self.text,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 2),
            "started_at_ms": self.started_at_ms,
            "finished_at_ms": self.finished_at_ms,
            "metadata": _json_safe(self.metadata),
        }


_FAILED_STATUSES = {"failed", "fail", "error", "cancelled", "canceled", "timeout"}


def _resource_parallel_limit(manager: Any) -> Optional[int]:
    policy = getattr(manager, "policy", None)
    limit = getattr(policy, "max_parallel", None)
    if isinstance(limit, int) and limit > 0:
        return limit
    return None


def _is_resource_admission_error(exc: BaseException) -> bool:
    return type(exc).__name__ in {"ResourceExhausted", "ResourceBusy"}


def _execute_role(
    role_task: RoleTask, executor: Callable[[RoleTask], Any]
) -> RoleResult:
    started_mono = time.perf_counter()
    started_at_ms = int(time.time() * 1000)
    try:
        raw = executor(role_task)
    except Exception as exc:  # noqa: BLE001 - role failures become receipts
        duration_ms = (time.perf_counter() - started_mono) * 1000
        metadata = (
            {"failure_category": "resource_exhausted", "retryable": False}
            if _is_resource_admission_error(exc)
            else {}
        )
        return RoleResult(
            role_id=role_task.role.id,
            role_name=role_task.role.name,
            status="failed",
            error=f"{type(exc).__name__}: {exc}",
            duration_ms=duration_ms,
            started_at_ms=started_at_ms,
            finished_at_ms=int(time.time() * 1000),
            metadata=metadata,
        )

    duration_ms = (time.perf_counter() - started_mono) * 1000
    metadata: dict[str, Any] = {}
    status = "completed"
    error: Optional[str] = None
    output: Any = raw

    if isinstance(raw, Mapping):
        raw_status = raw.get("status")
        if isinstance(raw_status, str) and raw_status.strip().lower() in _FAILED_STATUSES:
            status = "failed"
        raw_error = raw.get("error")
        if raw_error:
            error = str(raw_error)
        if "output" in raw:
            output = raw["output"]
        elif "text" in raw:
            output = raw["text"]
        elif "content" in raw:
            output = raw["content"]
        nested_meta = raw.get("metadata")
        if isinstance(nested_meta, Mapping):
            metadata.update(nested_meta)
        metadata.update(
            {
                str(k): _json_safe(v)
                for k, v in raw.items()
                if k
                not in {
                    "output",
                    "text",
                    "content",
                    "status",
                    "error",
                    "metadata",
                }
            }
        )

    text = _text_of(output)
    if status != "failed" and not text:
        status = "empty"
    if status != "failed" and isinstance(output, Mapping):
        # Keep JSON-safe output while preferring the extracted text for receipts.
        output = _json_safe(output)

    return RoleResult(
        role_id=role_task.role.id,
        role_name=role_task.role.name,
        status=status,
        output=_json_safe(output),
        text=text,
        error=error,
        duration_ms=duration_ms,
        started_at_ms=started_at_ms,
        finished_at_ms=int(time.time() * 1000),
        metadata=metadata,
    )


def _clip(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 20].rstrip() + "\n...[truncated]..."


def build_verifier_prompt(
    task: str, role_results: Sequence[RoleResult], *, total_chars: int = 12000
) -> str:
    """Build the cross-check prompt shown to an independent verifier."""
    task_clipped = _clip(task, 4000)
    sections = [f"Original task:\n{task_clipped}", "", "Role outputs:"]
    used = 0
    for result in role_results:
        block = (
            f"\n[{result.role_id} | {result.role_name} | {result.status}]\n"
            f"{_clip(result.text or '(empty)', 3000)}"
        )
        if used + len(block) > total_chars and used > 0:
            sections.append(
                f"\n[{result.role_id} omitted from prompt to stay in budget]"
            )
            continue
        sections.append(block)
        used += len(block)
    sections.append(
        "\nCross-check the outputs against the task. Reply with strict JSON: "
        '{"status":"passed|failed","summary":"...","issues":["..."]}'
    )
    return "\n".join(sections)


def _structural_cross_check(
    role_results: Sequence[RoleResult],
) -> dict[str, Any]:
    """Cheap, deterministic completeness check used when no verifier is supplied."""
    total = len(role_results)
    completed = [r for r in role_results if r.status == "completed"]
    failed = [r for r in role_results if r.status == "failed"]
    empty = [r for r in role_results if r.status == "empty"]
    checks = [
        {
            "name": "all_roles_completed",
            "ok": len(completed) == total,
            "detail": f"{len(completed)}/{total} roles completed",
        },
        {
            "name": "non_empty_outputs",
            "ok": len(empty) == 0,
            "detail": f"{len(empty)} empty outputs",
        },
    ]
    issues: list[str] = []
    for result in failed:
        issues.append(f"{result.role_id}: {result.error or 'role failed'}")
    for result in empty:
        issues.append(f"{result.role_id}: empty output")
    passed = all(check["ok"] for check in checks)
    return {
        "status": "passed" if passed else "failed",
        "kind": "structural",
        "independent": False,
        "checks": checks,
        "issues": issues,
        "summary": (
            f"Structural cross-check passed ({len(completed)}/{total} roles)"
            if passed
            else f"Structural cross-check failed ({len(completed)}/{total} roles, {len(issues)} issues)"
        ),
    }


_PASS_VERIFIER_STATUSES = {"passed", "pass", "ok", "verified", "success", "completed"}


def _normalise_verifier_result(raw: Any) -> dict[str, Any]:
    if isinstance(raw, bool):
        return {
            "status": "passed" if raw else "failed",
            "kind": "executor",
            "independent": True,
            "summary": "Verifier returned a boolean verdict",
            "issues": [] if raw else ["Verifier rejected the team output"],
        }
    if isinstance(raw, str):
        text = raw.strip()
        parsed: Any = None
        if text.startswith("```"):
            lines = text.splitlines()
            if len(lines) >= 2:
                text = "\n".join(lines[1:-1]).strip()
        try:
            parsed = json.loads(text)
        except Exception:  # noqa: BLE001 - plain-text verifier output is valid
            parsed = None
        if isinstance(parsed, Mapping):
            raw = parsed
        else:
            return {
                "status": "passed" if text else "failed",
                "kind": "executor",
                "independent": True,
                "summary": _clip(text, 1000) if text else "Verifier returned an empty response",
                "issues": [] if text else ["Verifier returned an empty response"],
            }
    if isinstance(raw, Mapping):
        raw_status = raw.get("status")
        issues = raw.get("issues")
        if isinstance(issues, str):
            issues = [issues]
        if not isinstance(issues, list):
            issues = []
        issues = [str(item) for item in issues]
        status_text = str(raw_status or "").strip().lower()
        if status_text in _PASS_VERIFIER_STATUSES:
            status = "passed"
        elif status_text in _FAILED_STATUSES or status_text in {"fail", "rejected", "blocked"}:
            status = "failed"
        elif issues:
            status = "failed"
        elif "summary" in raw or "output" in raw or "content" in raw:
            # A model returned prose without the requested status field. Keep
            # the verdict explicit as partial rather than inventing a pass.
            status = "partial"
        else:
            status = "failed"
        summary = _text_of(raw.get("summary") or raw.get("output") or raw.get("content"))
        result = {
            "status": status,
            "kind": "executor",
            "independent": True,
            "summary": _clip(summary, 1000),
            "issues": issues,
        }
        if isinstance(raw.get("checks"), list):
            result["checks"] = _json_safe(raw["checks"])
        return result
    return {
        "status": "failed",
        "kind": "executor",
        "independent": True,
        "summary": f"Unsupported verifier response type: {type(raw).__name__}",
        "issues": ["Verifier returned an unsupported response"],
    }


def _run_verifier(
    verifier: Optional[Callable[[VerifierTask], Any]],
    *,
    team_id: str,
    preset: TeamPreset,
    task: str,
    role_results: Sequence[RoleResult],
    plan: dict[str, Any],
) -> dict[str, Any]:
    if verifier is None:
        return _structural_cross_check(role_results)
    prompt = build_verifier_prompt(task, role_results)
    role_outputs = tuple(
        {
            "role_id": result.role_id,
            "role_name": result.role_name,
            "status": result.status,
            "text": _clip(result.text, 3000),
        }
        for result in role_results
    )
    vt = VerifierTask(
        team_id=team_id,
        preset_id=preset.id,
        task=task,
        system_prompt=_VERIFIER_SYSTEM_PROMPT,
        prompt=prompt,
        role_outputs=role_outputs,
        plan=plan,
    )
    started_mono = time.perf_counter()
    try:
        raw = verifier(vt)
    except Exception as exc:  # noqa: BLE001 - verifier failures become receipts
        return {
            "status": "failed",
            "kind": "executor",
            "independent": True,
            "summary": f"Verifier raised {type(exc).__name__}: {exc}",
            "issues": [f"verifier failed: {type(exc).__name__}"],
            "duration_ms": round((time.perf_counter() - started_mono) * 1000, 2),
        }
    result = _normalise_verifier_result(raw)
    result["duration_ms"] = round((time.perf_counter() - started_mono) * 1000, 2)
    return result


def run_team(
    preset_id: str,
    task: str,
    executor: Callable[[RoleTask], Any],
    *,
    verifier: Optional[Callable[[VerifierTask], Any]] = None,
    role_ids: Optional[Sequence[str]] = None,
    max_parallel: Optional[int] = None,
    team_id: Optional[str] = None,
    resource_manager: Any = None,
    resource_timeout_s: Optional[float] = 5.0,
) -> dict[str, Any]:
    """Run a team preset in parallel, cross-check it, and return a receipt.

    Executor exceptions are isolated per role: one failing role produces a
    failed receipt entry while the remaining roles still finish.  The receipt
    records measured wall time, per-role timing, parallel groups, and whether
    overlap was observed, so "parallel" is a measured claim rather than a
    design intention.
    """
    if not callable(executor):
        raise TypeError("executor must be callable")
    preset = get_preset(preset_id)
    selected_ids = _select_role_ids(preset, role_ids)
    actual_team_id = team_id or f"team-{uuid.uuid4().hex[:12]}"
    role_tasks = build_role_tasks(
        preset.id, task, role_ids=selected_ids, team_id=actual_team_id
    )
    workers = _normalise_max_parallel(max_parallel, len(role_tasks), preset.max_parallel)
    if resource_manager is not None:
        limit = _resource_parallel_limit(resource_manager)
        if limit is not None:
            workers = max(1, min(workers, limit))
    plan = build_team_plan(
        preset.id,
        task,
        role_ids=selected_ids,
        max_parallel=workers,
        team_id=actual_team_id,
    )

    role_executor = executor
    if resource_manager is not None:

        def role_executor(role_task: RoleTask, _executor=executor):
            with resource_manager.admit(timeout=resource_timeout_s):
                return _executor(role_task)

    started_at = _utc_now()
    started_mono = time.perf_counter()
    results_by_id: dict[str, RoleResult] = {}

    if len(role_tasks) == 1 or workers == 1:
        for rt in role_tasks:
            results_by_id[rt.role.id] = _execute_role(rt, role_executor)
    else:
        with ThreadPoolExecutor(
            max_workers=min(workers, len(role_tasks)),
            thread_name_prefix="jarvis-team",
        ) as pool:
            futures = {
                pool.submit(_execute_role, rt, role_executor): rt for rt in role_tasks
            }
            for future in as_completed(futures):
                rt = futures[future]
                try:
                    results_by_id[rt.role.id] = future.result()
                except Exception as exc:  # noqa: BLE001 - defensive; _execute_role catches
                    results_by_id[rt.role.id] = RoleResult(
                        role_id=rt.role.id,
                        role_name=rt.role.name,
                        status="failed",
                        error=f"{type(exc).__name__}: {exc}",
                    )

    ordered_results = [results_by_id[rt.role.id] for rt in role_tasks]
    wall_ms = round((time.perf_counter() - started_mono) * 1000, 2)
    finished_at = _utc_now()
    sum_role_ms = round(sum(result.duration_ms for result in ordered_results), 2)
    overlap_observed = (
        workers > 1
        and len(ordered_results) > 1
        and any(r.status == "completed" for r in ordered_results)
        and wall_ms + 5.0 < sum_role_ms
    )
    parallel_groups = (
        [list(selected_ids)] if workers > 1 and len(ordered_results) > 1 else [[rid] for rid in selected_ids]
    )

    verifier_executor = verifier
    if resource_manager is not None and verifier is not None:

        def verifier_executor(verifier_task: VerifierTask, _verifier=verifier):
            with resource_manager.admit(timeout=resource_timeout_s):
                return _verifier(verifier_task)

    verification = _run_verifier(
        verifier_executor,
        team_id=actual_team_id,
        preset=preset,
        task=role_tasks[0].task,
        role_results=ordered_results,
        plan=plan,
    )

    completed = [r for r in ordered_results if r.status == "completed"]
    failed = [r for r in ordered_results if r.status == "failed"]
    empty = [r for r in ordered_results if r.status == "empty"]
    if len(completed) == len(ordered_results) and verification.get("status") == "passed":
        overall_status = "passed"
    elif completed or empty:
        overall_status = "partial"
    else:
        overall_status = "failed"

    receipt: dict[str, Any] = {
        "schema_version": 1,
        "receipt_id": f"team-receipt-{uuid.uuid4().hex[:16]}",
        "team_id": actual_team_id,
        "preset": preset.to_dict(),
        "task": role_tasks[0].task,
        "started_at": started_at,
        "finished_at": finished_at,
        "wall_ms": wall_ms,
        "sum_role_ms": sum_role_ms,
        "max_parallel": workers,
        "parallel_groups": parallel_groups,
        "overlap_observed": overlap_observed,
        "status": overall_status,
        "roles": [result.to_dict() for result in ordered_results],
        "verification": verification,
        "summary": {
            "roles_total": len(ordered_results),
            "roles_completed": len(completed),
            "roles_failed": len(failed),
            "roles_empty": len(empty),
            "verification_status": verification.get("status"),
            "verification_kind": verification.get("kind"),
            "overall_status": overall_status,
        },
    }
    return receipt


# ---------------------------------------------------------------------------
# Managed-agent instantiation
# ---------------------------------------------------------------------------


def _compose_agent_system_prompt(
    role: TeamRole,
    template: AgentTemplate,
    task: str,
    *,
    preset: TeamPreset,
    is_verifier: bool,
) -> str:
    base = (template.system_prompt or "").strip() or (
        f"You are the {role.name} specialist in an OpenJarvis Agent Center team."
    )
    lines = [
        base,
        _ROLE_SYSTEM_SUFFIX.strip(),
        "",
        f"Team preset: {preset.name} ({preset.id})",
        f"Team role: {role.name} ({role.id})",
    ]
    if is_verifier:
        lines.append(
            "You are the designated cross-check role: flag unsupported claims "
            "and contradictions before the team result is accepted."
        )
    if task:
        lines.append(f"Current team task: {task}")
    return "\n".join(lines)


def instantiate_team_preset(
    manager: Any,
    preset_id: str,
    *,
    name_prefix: Optional[str] = None,
    task: str = "",
    role_ids: Optional[Sequence[str]] = None,
    overrides: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Create managed agents for every role in *preset_id*.

    The preset and all backing templates are validated before the first agent
    is created.  If a database write fails midway, already-created agents are
    archived so a broken team is not left half-active.
    """
    preset = get_preset(preset_id)
    selected_ids = _select_role_ids(preset, role_ids)
    normalised_task = (task or "").strip()
    prefix = (name_prefix or preset.name).strip() or preset.name
    prepared: list[tuple[TeamRole, AgentTemplate, tuple[str, ...], bool]] = []
    for role_id in selected_ids:
        role = get_role(role_id)
        template = load_role_template(role_id)
        tools = resolved_role_tools(role_id)
        prepared.append((role, template, tools, preset.verifier_role_id == role_id))

    team_id = f"team-{uuid.uuid4().hex[:12]}"
    created: list[dict[str, Any]] = []
    try:
        for role, template, tools, is_verifier in prepared:
            config: dict[str, Any] = {
                "system_prompt": _compose_agent_system_prompt(
                    role,
                    template,
                    normalised_task,
                    preset=preset,
                    is_verifier=is_verifier,
                ),
                "instruction": normalised_task,
                "tools": list(tools),
                "max_turns": template.max_turns,
                "temperature": template.temperature,
                "team": {
                    "id": team_id,
                    "preset_id": preset.id,
                    "preset_name": preset.name,
                    "role_id": role.id,
                    "role_name": role.name,
                    "is_verifier": is_verifier,
                    "max_parallel": preset.max_parallel,
                },
                "team_id": team_id,
                "team_role": role.id,
                "team_preset": preset.id,
            }
            if overrides:
                for key, value in overrides.items():
                    if key == "team" and isinstance(value, Mapping):
                        config["team"] = {**config["team"], **_json_safe(dict(value))}
                    else:
                        config[key] = _json_safe(value)
            agent = manager.create_agent(
                name=f"{prefix} - {role.name}",
                agent_type=template.agent_type,
                config=config,
            )
            created.append(agent)
    except Exception:
        for agent in created:
            try:
                manager.delete_agent(agent["id"])
            except Exception:  # noqa: BLE001 - best-effort rollback
                pass
        raise

    return {
        "team_id": team_id,
        "preset": preset.to_dict(),
        "task": normalised_task,
        "agents": created,
        "summary": {
            "agents_created": len(created),
            "role_ids": selected_ids,
            "verifier_role_id": preset.verifier_role_id,
            "max_parallel": preset.max_parallel,
        },
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def quick_team_plan_summary(preset_id: str) -> dict[str, Any]:
    """Small helper used by tests and status checks."""
    preset = get_preset(preset_id)
    return {
        "preset": preset.to_dict(),
        "roles": [describe_role(role_id) for role_id in preset.role_ids],
    }


__all__ = [
    "RoleResult",
    "RoleTask",
    "TeamPreset",
    "TeamRole",
    "VerifierTask",
    "build_role_tasks",
    "build_team_plan",
    "build_verifier_prompt",
    "describe_role",
    "get_preset",
    "get_role",
    "get_team_catalog",
    "instantiate_team_preset",
    "list_presets",
    "list_roles",
    "load_role_template",
    "quick_team_plan_summary",
    "resolved_role_tools",
    "run_team",
]