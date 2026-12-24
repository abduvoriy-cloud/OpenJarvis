"""SkillExecutor — runs skill steps sequentially through ToolExecutor."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import (
    SkillStepOutcome,
    ToolCall,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import (
    normalize_verification_result,
    resolve_tool_result_verification,
    resolve_verification,
    resolve_verification_fields,
)
from openjarvis.skills.security import validate_capabilities
from openjarvis.skills.types import SkillManifest
from openjarvis.tools._stubs import ToolExecutor

logger = logging.getLogger(__name__)
_MAX_SKILL_OUTCOME_DEPTH = 32


@dataclass(slots=True)
class SkillResult:
    skill_name: str = ""
    success: bool = True
    step_results: List[ToolResult] = field(default_factory=list)
    context: Dict[str, Any] = field(default_factory=dict)


# Resolver callback: given a skill name and the current context, returns a SkillResult.
SkillResolver = Callable[[str, Dict[str, Any]], SkillResult]


class SkillExecutor:
    """Execute a skill manifest step-by-step.

    Each step's arguments_template supports ``{key}`` placeholders
    that are resolved from the context dict (populated by prior step outputs).
    """

    def __init__(
        self,
        tool_executor: ToolExecutor,
        *,
        bus: Optional[EventBus] = None,
        allowed_capabilities: Optional[Set[str]] = None,
    ) -> None:
        self._tool_executor = tool_executor
        self._bus = bus
        self._skill_resolver: Optional[SkillResolver] = None
        # None means "no capability policy" — every skill runs, matching the
        # behavior before capability enforcement existed. Pass a set (even an
        # empty one) to enforce: skills whose required_capabilities are not a
        # subset of it are blocked before any step runs.
        self._allowed_capabilities: Optional[Set[str]] = allowed_capabilities

    def set_skill_resolver(self, resolver: SkillResolver) -> None:
        """Register a callback used to delegate ``skill_name`` steps."""
        self._skill_resolver = resolver

    def run(
        self,
        manifest: SkillManifest,
        *,
        initial_context: Optional[Dict[str, Any]] = None,
    ) -> SkillResult:
        """Execute all steps in a skill manifest."""
        missing = (
            validate_capabilities(manifest, self._allowed_capabilities)
            if self._allowed_capabilities is not None
            else []
        )
        if missing:
            if self._bus:
                self._bus.publish(
                    EventType.SKILL_EXECUTE_START,
                    {"skill": manifest.name, "steps": len(manifest.steps)},
                )
                self._bus.publish(
                    EventType.SKILL_EXECUTE_END,
                    {"skill": manifest.name, "success": False},
                )
            return SkillResult(
                skill_name=manifest.name,
                success=False,
                step_results=[
                    ToolResult(
                        tool_name=manifest.name,
                        content=(
                            f"Blocked: skill '{manifest.name}' requires "
                            f"capabilities {missing} that were not granted "
                            "for this session."
                        ),
                        success=False,
                    )
                ],
                context=dict(initial_context or {}),
            )

        ctx: Dict[str, Any] = dict(initial_context or {})
        all_results: List[ToolResult] = []

        if self._bus:
            self._bus.publish(
                EventType.SKILL_EXECUTE_START,
                {"skill": manifest.name, "steps": len(manifest.steps)},
            )

        for i, step in enumerate(manifest.steps):
            step_id = step.tool_name or step.skill_name

            # Render template
            try:
                rendered = self._render_template(step.arguments_template, ctx)
            except Exception as exc:
                result = ToolResult(
                    tool_name=step_id,
                    content=f"Template rendering error: {exc}",
                    success=False,
                )
                all_results.append(result)
                break

            if step.skill_name:
                # Delegate to sub-skill resolver
                result = self._run_sub_skill(
                    step.skill_name, rendered, ctx, manifest.name, i
                )
            else:
                # Execute via tool executor
                tool_call = ToolCall(
                    id=f"skill_{manifest.name}_{i}",
                    name=step.tool_name,
                    arguments=rendered,
                )
                result = self._tool_executor.execute(tool_call)

            if not _valid_tool_result(result):
                result = ToolResult(
                    tool_name=step_id,
                    content="Skill step returned an invalid tool result.",
                    success=False,
                )
            all_results.append(result)

            if not result.success:
                break

            # Store output in context
            if step.output_key:
                ctx[step.output_key] = result.content

        success = all(r.success for r in all_results)

        if self._bus:
            self._bus.publish(
                EventType.SKILL_EXECUTE_END,
                {"skill": manifest.name, "success": success},
            )

        return SkillResult(
            skill_name=manifest.name,
            success=success,
            step_results=all_results,
            context=ctx,
        )

    def _run_sub_skill(
        self,
        skill_name: str,
        rendered_args: str,
        parent_ctx: Dict[str, Any],
        parent_skill: str,
        step_index: int,
    ) -> ToolResult:
        """Invoke the skill resolver and convert its result to a ToolResult."""
        if self._skill_resolver is None:
            return ToolResult(
                tool_name=skill_name,
                content=f"No skill resolver registered for sub-skill '{skill_name}'",
                success=False,
            )

        # Parse rendered args and merge into a copy of the parent context.
        try:
            args: Dict[str, Any] = json.loads(rendered_args)
        except (json.JSONDecodeError, TypeError):
            return ToolResult(
                tool_name=skill_name,
                content=f"Invalid arguments for sub-skill '{skill_name}'.",
                success=False,
            )
        if not isinstance(args, dict):
            return ToolResult(
                tool_name=skill_name,
                content=f"Invalid arguments for sub-skill '{skill_name}'.",
                success=False,
            )

        child_ctx = {**parent_ctx, **args}

        try:
            sub_result = self._skill_resolver(skill_name, child_ctx)
        except Exception:
            logger.exception("Sub-skill resolver failed for %s", skill_name)
            return ToolResult(
                tool_name=skill_name,
                content=f"Sub-skill '{skill_name}' failed.",
                success=False,
            )
        if not _valid_skill_result(sub_result):
            logger.error(
                "Sub-skill resolver returned an invalid result for %s",
                skill_name,
            )
            return ToolResult(
                tool_name=skill_name,
                content=f"Sub-skill '{skill_name}' returned an invalid result.",
                success=False,
            )

        # Expose the final context value under the first output_key, or the
        # last step's content, as the synthetic "content" of this ToolResult.
        content: Any = ""
        if sub_result.context:
            # Return the last stored value from the child's context that is
            # not already in the parent context (i.e. the output of the sub-skill).
            new_keys = [k for k in sub_result.context if k not in parent_ctx]
            if new_keys:
                content = sub_result.context[new_keys[-1]]
            else:
                content = (
                    list(sub_result.context.values())[-1] if sub_result.context else ""
                )
        elif sub_result.step_results:
            content = sub_result.step_results[-1].content

        return ToolResult(
            tool_name=skill_name,
            content=content,
            success=sub_result.success,
            skill_outcomes=[
                _skill_step_outcome(step_result)
                for step_result in sub_result.step_results
            ],
        )

    @staticmethod
    def _render_template(template: str, ctx: Dict[str, Any]) -> str:
        """Simple {key} placeholder rendering."""

        def _replace(match: re.Match) -> str:
            key = match.group(1)
            val = ctx.get(key, match.group(0))
            if isinstance(val, str):
                return val
            return json.dumps(val)

        return re.sub(r"\{(\w+)\}", _replace, template)


def _valid_skill_result(result: Any) -> bool:
    if (
        not isinstance(result, SkillResult)
        or type(result.success) is not bool
        or not isinstance(result.context, dict)
        or not isinstance(result.step_results, list)
    ):
        return False
    if not all(_valid_tool_result(step) for step in result.step_results):
        return False
    return not result.success or all(step.success for step in result.step_results)


def _valid_tool_result(result: Any) -> bool:
    return (
        isinstance(result, ToolResult)
        and isinstance(result.tool_name, str)
        and bool(result.tool_name)
        and type(result.success) is bool
        and isinstance(result.skill_outcomes, list)
        and all(_valid_skill_step_outcome(outcome) for outcome in result.skill_outcomes)
    )


def _valid_skill_step_outcome(outcome: Any, depth: int = 0) -> bool:
    if (
        depth >= _MAX_SKILL_OUTCOME_DEPTH
        or not isinstance(outcome, SkillStepOutcome)
        or not isinstance(outcome.tool_name, str)
        or not outcome.tool_name
        or type(outcome.success) is not bool
        or not isinstance(outcome.verification_status, VerificationStatus)
        or type(outcome.verifier) is not str
        or type(outcome.evidence) is not dict
        or not isinstance(outcome.children, list)
    ):
        return False

    verification = _normalize_skill_verification(
        outcome.verification_status,
        outcome.verifier,
        outcome.evidence,
        outcome.success,
        outcome.verification_receipt,
        outcome.tool_name,
    )
    return (
        verification.status == outcome.verification_status
        and verification.verifier == outcome.verifier
        and verification.evidence == outcome.evidence
        and all(
            _valid_skill_step_outcome(child, depth + 1)
            for child in outcome.children
        )
    )


def _normalize_skill_verification(
    status: Any,
    verifier: Any,
    evidence: Any,
    execution_success: Any,
    receipt: Any = None,
    tool_name: Any = None,
) -> VerificationResult:
    return resolve_verification_fields(
        status=status,
        verifier=verifier,
        evidence=evidence,
        execution_success=execution_success,
        receipt=receipt,
        tool_name=tool_name,
    )


def _skill_step_outcome(
    result: ToolResult,
    depth: int = 0,
) -> SkillStepOutcome:
    if not _valid_tool_result(result) or depth >= _MAX_SKILL_OUTCOME_DEPTH:
        return SkillStepOutcome(tool_name="unknown", success=False)

    # Resolve against the executor-minted receipt. A ToolResult built by hand
    # (or by a plugin) carries no receipt and resolves to not_verified.
    verification = resolve_tool_result_verification(result)

    return SkillStepOutcome(
        tool_name=result.tool_name,
        success=result.success,
        verification_status=verification.status,
        verifier=verification.verifier,
        evidence=dict(verification.evidence),
        children=[
            _safe_skill_step_outcome(child, depth + 1)
            for child in result.skill_outcomes
        ],
        verification_receipt=getattr(result, "verification_receipt", None),
    )


def _safe_skill_step_outcome(
    outcome: SkillStepOutcome,
    depth: int,
) -> SkillStepOutcome:
    if (
        depth >= _MAX_SKILL_OUTCOME_DEPTH
        or not isinstance(outcome, SkillStepOutcome)
        or not isinstance(outcome.tool_name, str)
        or not outcome.tool_name
        or type(outcome.success) is not bool
        or not isinstance(outcome.children, list)
    ):
        return SkillStepOutcome(tool_name="unknown", success=False)

    verification = _normalize_skill_verification(
        outcome.verification_status,
        outcome.verifier,
        outcome.evidence,
        outcome.success,
        outcome.verification_receipt,
        outcome.tool_name,
    )

    return SkillStepOutcome(
        tool_name=outcome.tool_name,
        success=outcome.success,
        verification_status=verification.status,
        verifier=verification.verifier,
        evidence=dict(verification.evidence),
        children=[
            _safe_skill_step_outcome(child, depth + 1)
            for child in outcome.children
        ],
    )


__all__ = ["SkillExecutor", "SkillResolver", "SkillResult"]
