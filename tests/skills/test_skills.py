"""Tests for skill system (Phase 15.2)."""

from __future__ import annotations

import pytest

from openjarvis.core.events import EventBus, EventType
from openjarvis.core.types import (
    SkillStepOutcome,
    ToolCall,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import normalize_verification_result
from openjarvis.skills.executor import (
    _MAX_SKILL_OUTCOME_DEPTH,
    _safe_skill_step_outcome,
    _skill_step_outcome,
    _valid_skill_step_outcome,
    SkillExecutor,
    SkillResult,
)
from openjarvis.skills.types import SkillManifest, SkillStep
from openjarvis.skills.tool_adapter import SkillTool
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec


class VerifiableTool(BaseTool):
    tool_id = "verifiable"

    @property
    def spec(self):
        return ToolSpec(name="verifiable", description="Test verification tool")

    def execute(self, **params):
        return ToolResult(
            tool_name="verifiable",
            content="private tool output",
            success=params.get("execution_success", True),
        )

    def verify(self, params, result):
        if params.get("verification_status") == "not_verified":
            return None
        status = VerificationStatus(
            params.get("verification_status", VerificationStatus.VERIFIED.value)
        )
        if (
            params.get("false_evidence")
            or status == VerificationStatus.VERIFICATION_FAILED
        ):
            evidence = {"content_read_back_matched": False}
        elif params.get("completed_only"):
            evidence = {"completed": True}
        else:
            evidence = {"completed": True, "content_read_back_matched": True}
        if params.get("no_evidence"):
            evidence = {}
        if params.get("unsafe_evidence"):
            evidence.update({"secret_value": 987654, "unlisted_flag": True})
        return VerificationResult(
            status=status,
            verifier=params.get("verifier", "test_verifier"),
            evidence=evidence,
        )


class EchoTool(BaseTool):
    """Simple tool that echoes input."""

    tool_id = "echo"

    @property
    def spec(self):
        return ToolSpec(name="echo", description="Echo input")

    def execute(self, **params):
        return ToolResult(
            tool_name="echo",
            content=params.get("text", ""),
            success=True,
        )


class UpperTool(BaseTool):
    """Simple tool that uppercases input."""

    tool_id = "upper"

    @property
    def spec(self):
        return ToolSpec(name="upper", description="Uppercase input")

    def execute(self, **params):
        return ToolResult(
            tool_name="upper",
            content=params.get("text", "").upper(),
            success=True,
        )


class TestSkillManifest:
    def test_create_manifest(self):
        manifest = SkillManifest(
            name="test_skill",
            version="0.1.0",
            steps=[SkillStep(tool_name="echo", output_key="result")],
        )
        assert manifest.name == "test_skill"
        assert len(manifest.steps) == 1

    def test_manifest_bytes(self):
        manifest = SkillManifest(name="test", steps=[])
        data = manifest.manifest_bytes()
        assert isinstance(data, bytes)
        assert b"test" in data


class TestSkillExecutor:
    def _make_executor(self):
        tools = [EchoTool(), UpperTool()]
        tool_executor = ToolExecutor(tools)
        return SkillExecutor(tool_executor)

    def test_single_step(self):
        executor = self._make_executor()
        manifest = SkillManifest(
            name="single",
            steps=[
                SkillStep(
                    tool_name="echo",
                    arguments_template='{"text": "hello"}',
                    output_key="result",
                )
            ],
        )
        result = executor.run(manifest)
        assert result.success
        assert result.context.get("result") == "hello"

    def test_multi_step_pipeline(self):
        executor = self._make_executor()
        manifest = SkillManifest(
            name="pipeline",
            steps=[
                SkillStep(
                    tool_name="echo",
                    arguments_template='{"text": "hello world"}',
                    output_key="echoed",
                ),
                SkillStep(
                    tool_name="upper",
                    arguments_template='{"text": "{echoed}"}',
                    output_key="uppered",
                ),
            ],
        )
        result = executor.run(manifest)
        assert result.success
        assert result.context.get("uppered") == "HELLO WORLD"

    def test_step_failure_stops_pipeline(self):
        executor = self._make_executor()
        manifest = SkillManifest(
            name="failing",
            steps=[
                SkillStep(tool_name="nonexistent", output_key="x"),
                SkillStep(tool_name="echo", output_key="y"),
            ],
        )
        result = executor.run(manifest)
        assert not result.success
        assert len(result.step_results) == 1

    def test_initial_context(self):
        executor = self._make_executor()
        manifest = SkillManifest(
            name="with_ctx",
            steps=[
                SkillStep(
                    tool_name="echo",
                    arguments_template='{"text": "{greeting}"}',
                    output_key="result",
                )
            ],
        )
        result = executor.run(manifest, initial_context={"greeting": "hi"})
        assert result.success
        assert result.context.get("result") == "hi"

    def test_events_emitted(self):
        bus = EventBus(record_history=True)
        tools = [EchoTool()]
        tool_executor = ToolExecutor(tools)
        executor = SkillExecutor(tool_executor, bus=bus)

        manifest = SkillManifest(
            name="evented",
            steps=[SkillStep(tool_name="echo", arguments_template='{"text": "x"}')],
        )
        executor.run(manifest)
        event_types = {e.event_type for e in bus.history}
        assert EventType.SKILL_EXECUTE_START in event_types
        assert EventType.SKILL_EXECUTE_END in event_types


class TestSkillExecutorCapabilities:
    def _manifest(self):
        return SkillManifest(
            name="capskill",
            required_capabilities=["network:fetch"],
            steps=[
                SkillStep(
                    tool_name="echo",
                    arguments_template='{"text": "hello"}',
                    output_key="result",
                )
            ],
        )

    def test_no_policy_runs_capability_skills(self):
        """Default construction (no allowed_capabilities) must not enforce —
        this is the pre-enforcement behavior every manager.py call site relies on."""
        executor = SkillExecutor(ToolExecutor([EchoTool()]))
        result = executor.run(self._manifest())
        assert result.success
        assert result.context.get("result") == "hello"

    def test_policy_blocks_missing_capability(self):
        executor = SkillExecutor(ToolExecutor([EchoTool()]), allowed_capabilities=set())
        result = executor.run(self._manifest())
        assert not result.success
        assert len(result.step_results) == 1
        assert "Blocked" in result.step_results[0].content
        assert "network:fetch" in result.step_results[0].content

    def test_policy_allows_granted_capability(self):
        executor = SkillExecutor(
            ToolExecutor([EchoTool()]),
            allowed_capabilities={"network:fetch"},
        )
        result = executor.run(self._manifest())
        assert result.success
        assert result.context.get("result") == "hello"

    def test_blocked_run_publishes_events(self):
        bus = EventBus(record_history=True)
        executor = SkillExecutor(
            ToolExecutor([EchoTool()]), bus=bus, allowed_capabilities=set()
        )
        executor.run(self._manifest())
        event_types = {e.event_type for e in bus.history}
        assert EventType.SKILL_EXECUTE_START in event_types
        assert EventType.SKILL_EXECUTE_END in event_types


class TestSkillStepExtended:
    def test_step_with_skill_name(self):
        step = SkillStep(skill_name="summarize", output_key="result")
        assert step.skill_name == "summarize"
        assert step.tool_name == ""

    def test_step_either_tool_or_skill(self):
        step_tool = SkillStep(tool_name="web_search")
        step_skill = SkillStep(skill_name="summarize")
        assert step_tool.tool_name == "web_search"
        assert step_tool.skill_name == ""
        assert step_skill.skill_name == "summarize"
        assert step_skill.tool_name == ""


class TestSkillManifestExtended:
    def test_manifest_with_tags_and_depends(self):
        manifest = SkillManifest(
            name="test",
            tags=["research"],
            depends=["summarize"],
        )
        assert manifest.tags == ["research"]
        assert manifest.depends == ["summarize"]

    def test_manifest_with_invocation_flags(self):
        manifest = SkillManifest(
            name="test",
            user_invocable=False,
            disable_model_invocation=True,
        )
        assert not manifest.user_invocable
        assert manifest.disable_model_invocation

    def test_manifest_with_markdown_content(self):
        manifest = SkillManifest(
            name="test",
            markdown_content="When asked to research...",
        )
        assert manifest.markdown_content == "When asked to research..."

    def test_manifest_bytes_includes_new_fields(self):
        manifest = SkillManifest(
            name="test",
            tags=["a"],
            depends=["b"],
            steps=[],
        )
        data = manifest.manifest_bytes()
        assert b"tags" in data
        assert b"depends" in data


class TestSkillExecutorSubSkills:
    def test_sub_skill_delegation(self):
        """Executor delegates skill_name steps to a skill resolver."""
        tools = [EchoTool(), UpperTool()]
        tool_executor = ToolExecutor(tools)
        executor = SkillExecutor(tool_executor)

        child_manifest = SkillManifest(
            name="upper_skill",
            steps=[
                SkillStep(
                    tool_name="upper",
                    arguments_template='{"text": "{text}"}',
                    output_key="uppered",
                ),
            ],
        )

        def resolve_skill(name, context):
            from openjarvis.skills.executor import SkillResult

            if name == "upper_skill":
                return executor.run(child_manifest, initial_context=context)
            return SkillResult(skill_name=name, success=False)

        executor.set_skill_resolver(resolve_skill)

        parent_manifest = SkillManifest(
            name="parent",
            steps=[
                SkillStep(
                    tool_name="echo",
                    arguments_template='{"text": "hello"}',
                    output_key="echoed",
                ),
                SkillStep(
                    skill_name="upper_skill",
                    arguments_template='{"text": "{echoed}"}',
                    output_key="result",
                ),
            ],
        )
        result = executor.run(parent_manifest)
        assert result.success
        assert result.context.get("result") == "HELLO"

    def test_sub_skill_failure_stops_pipeline(self):
        tools = [EchoTool()]
        tool_executor = ToolExecutor(tools)
        executor = SkillExecutor(tool_executor)

        def resolve_skill(name, context):
            from openjarvis.skills.executor import SkillResult

            return SkillResult(skill_name=name, success=False)

        executor.set_skill_resolver(resolve_skill)

        manifest = SkillManifest(
            name="parent",
            steps=[
                SkillStep(skill_name="nonexistent", output_key="x"),
                SkillStep(tool_name="echo", output_key="y"),
            ],
        )
        result = executor.run(manifest)
        assert not result.success
        assert len(result.step_results) == 1


class TestSkillVerificationOutcomes:
    @pytest.mark.parametrize(
        "status,verifier,evidence",
        [
            ("verified", "verifier", {"completed": True}),
            (VerificationStatus.VERIFIED, 42, {"completed": True}),
            (VerificationStatus.VERIFIED, "verifier", []),
            (
                VerificationStatus.VERIFIED,
                "verifier",
                {"completed": True, "unknown": False},
            ),
            (
                VerificationStatus.VERIFIED,
                "verifier",
                {"completed": 1},
            ),
        ],
    )
    def test_invalid_verification_fields_fail_closed(
        self,
        status,
        verifier,
        evidence,
    ):
        outcome = SkillStepOutcome(
            tool_name="verifiable",
            success=True,
            verification_status=status,
            verifier=verifier,
            evidence=evidence,
        )

        assert not _valid_skill_step_outcome(outcome)
        safe = _safe_skill_step_outcome(outcome, 0)
        assert safe.success is True
        assert safe.verification_status == VerificationStatus.NOT_VERIFIED
        assert safe.verifier == ""
        assert safe.evidence == {}

        result = ToolResult(
            tool_name="verifiable",
            content="private",
            success=True,
            verification=VerificationResult(
                status=status,
                verifier=verifier,
                evidence=evidence,
            ),
        )
        converted = _skill_step_outcome(result)
        assert converted.success is True
        assert converted.verification_status == VerificationStatus.NOT_VERIFIED
        assert converted.verifier == ""
        assert converted.evidence == {}

    def test_malformed_nested_child_fails_closed_without_losing_parent_success(self):
        child = SkillStepOutcome(
            tool_name="child",
            success=True,
            verification_status="verified",
            verifier="child_verifier",
            evidence={"completed": True},
        )
        parent = SkillStepOutcome(
            tool_name="parent",
            success=True,
            verification_status=VerificationStatus.NOT_VERIFIED,
            children=[child],
        )

        assert not _valid_skill_step_outcome(parent)
        safe = _safe_skill_step_outcome(parent, 0)

        assert safe.success is True
        assert len(safe.children) == 1
        assert safe.children[0].success is True
        assert safe.children[0].verification_status == VerificationStatus.NOT_VERIFIED

    def test_valid_verification_failed_outcome_is_preserved(self):
        outcome = SkillStepOutcome(
            tool_name="verifiable",
            success=True,
            verification_status=VerificationStatus.VERIFICATION_FAILED,
            verifier="test_verifier",
            evidence={"completed": False},
        )

        assert _valid_skill_step_outcome(outcome)
        safe = _safe_skill_step_outcome(outcome, 0)
        assert safe.verification_status == VerificationStatus.VERIFICATION_FAILED
        assert safe.verifier == "test_verifier"
        assert safe.evidence == {"completed": False}

    def test_missing_tool_verification_fails_closed(self):
        result = ToolResult(
            tool_name="verifiable",
            content="private",
            success=True,
            verification=None,
        )

        converted = _skill_step_outcome(result)

        assert converted.success is True
        assert converted.verification_status == VerificationStatus.NOT_VERIFIED
        assert converted.verifier == ""
        assert converted.evidence == {}

    def test_non_boolean_execution_success_fails_closed(self):
        result = ToolResult(
            tool_name="verifiable",
            content="private",
            success=1,
            verification=VerificationResult(
                status=VerificationStatus.VERIFIED,
                verifier="test_verifier",
                evidence={"content_read_back_matched": True},
            ),
        )

        converted = _skill_step_outcome(result)

        assert converted.success is False
        assert converted.verification_status == VerificationStatus.NOT_VERIFIED
        assert converted.verifier == ""
        assert converted.evidence == {}

    def test_depth_limit_marks_truncated_nested_outcome_failed(self):
        nested = SkillStepOutcome(
            tool_name="leaf",
            success=True,
            verification_status=VerificationStatus.NOT_VERIFIED,
        )
        for depth in range(_MAX_SKILL_OUTCOME_DEPTH + 1):
            nested = SkillStepOutcome(
                tool_name=f"parent_{depth}",
                success=True,
                verification_status=VerificationStatus.NOT_VERIFIED,
                children=[nested],
            )

        assert not _valid_skill_step_outcome(nested)
        safe = _safe_skill_step_outcome(nested, 0)
        current = safe
        while current.children:
            current = current.children[0]
        assert safe.success is True
        assert current.tool_name == "unknown"
        assert current.success is False

    def test_skill_tool_preserves_safe_direct_step_outcomes(self):
        # VerifiableTool is not a registered built-in verifier, so ToolExecutor
        # never accepts its self-reported verification. Only the step's
        # execution outcome survives; no verification status is inherited.
        executor = SkillExecutor(ToolExecutor([VerifiableTool()]))
        manifest = SkillManifest(
            name="verification_pipeline",
            steps=[
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"verification_status": "verified", '
                        '"secret_argument": "private argument"}'
                    ),
                    output_key="verified",
                ),
                SkillStep(
                    tool_name="verifiable",
                    arguments_template='{"verification_status": "not_verified"}',
                    output_key="unverified",
                ),
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"verification_status": "verification_failed"}'
                    ),
                    output_key="verification_failed",
                ),
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"verification_status": "verified", "verifier": ""}'
                    ),
                    output_key="missing_verifier",
                ),
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"verification_status": "verified", "no_evidence": true}'
                    ),
                    output_key="missing_evidence",
                ),
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"verification_status": "verified", '
                        '"unsafe_evidence": true}'
                    ),
                    output_key="unsafe_evidence",
                ),
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"verification_status": "invalid_status"}'
                    ),
                    output_key="invalid_verification",
                ),
            ],
        )

        result = SkillTool(manifest, executor).execute()

        assert result.success is True
        # A skill never aggregates its steps into an affirmative claim.
        assert result.verification.status == VerificationStatus.NOT_VERIFIED
        assert [
            outcome.verification_status for outcome in result.skill_outcomes
        ] == [
            VerificationStatus.NOT_VERIFIED,
        ] * 7
        assert all(outcome.success for outcome in result.skill_outcomes)
        assert result.skill_outcomes[0].tool_name == "verifiable"
        assert result.skill_outcomes[0].success is True
        assert result.skill_outcomes[0].verifier == ""
        assert result.skill_outcomes[0].evidence == {}
        outcomes_repr = repr(result.skill_outcomes)
        assert "private tool output" not in outcomes_repr
        assert "private argument" not in outcomes_repr
        assert "secret_value" not in outcomes_repr
        assert "987654" not in outcomes_repr
        assert "unlisted_flag" not in outcomes_repr

    def test_completed_true_alone_does_not_verify_skill_step(self):
        executor = SkillExecutor(ToolExecutor([VerifiableTool()]))
        manifest = SkillManifest(
            name="completed_only",
            steps=[
                SkillStep(
                    tool_name="verifiable",
                    arguments_template='{"completed_only": true}',
                )
            ],
        )

        result = SkillTool(manifest, executor).execute()

        assert result.success is True
        assert result.skill_outcomes[0].success is True
        assert (
            result.skill_outcomes[0].verification_status
            == VerificationStatus.NOT_VERIFIED
        )
        assert result.skill_outcomes[0].evidence == {}

    def test_false_affirmative_evidence_remains_verification_failed(self):
        """A registered verifier's negative read-back is reported as failed.

        Trusted verification requires a registered built-in verifier, so the
        negative outcome is asserted at the normalization boundary that every
        serialized path uses.
        """
        normalized = normalize_verification_result(
            {
                "status": "verified",
                "verifier": "file_write.read_back",
                "evidence": {"content_read_back_matched": False},
            },
            execution_success=True,
        )

        assert normalized.status == VerificationStatus.VERIFICATION_FAILED
        assert normalized.evidence == {"content_read_back_matched": False}

    def test_execution_failure_is_distinct_from_verification_failure(self):
        executor = SkillExecutor(ToolExecutor([VerifiableTool()]))
        manifest = SkillManifest(
            name="execution_failure",
            steps=[
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"execution_success": false, '
                        '"verification_status": "verified"}'
                    ),
                )
            ],
        )

        result = SkillTool(manifest, executor).execute()

        assert result.success is False
        assert result.skill_outcomes[0].success is False
        assert (
            result.skill_outcomes[0].verification_status
            == VerificationStatus.NOT_VERIFIED
        )

    def test_nested_sub_skill_outcomes_are_preserved_without_aggregate_verified(self):
        tool_executor = ToolExecutor([VerifiableTool()])
        child_executor = SkillExecutor(tool_executor)
        child_manifest = SkillManifest(
            name="child",
            steps=[
                SkillStep(
                    tool_name="verifiable",
                    arguments_template=(
                        '{"verification_status": "{verification_status}"}'
                    ),
                    output_key="child_output",
                )
            ],
        )
        parent_executor = SkillExecutor(tool_executor)
        parent_executor.set_skill_resolver(
            lambda name, context: child_executor.run(
                child_manifest,
                initial_context=context,
            )
        )
        parent_manifest = SkillManifest(
            name="parent",
            steps=[
                SkillStep(
                    skill_name="child",
                    arguments_template='{"verification_status": "verified"}',
                    output_key="parent_output",
                )
            ],
        )
        skill_tool = SkillTool(parent_manifest, parent_executor)

        result = ToolExecutor([skill_tool]).execute(
            ToolCall(
                id="parent-call",
                name=skill_tool.spec.name,
                arguments="{}",
            )
        )

        assert result.success is True
        assert result.verification.status == VerificationStatus.NOT_VERIFIED
        assert len(result.skill_outcomes) == 1
        sub_skill = result.skill_outcomes[0]
        assert sub_skill.tool_name == "child"
        assert sub_skill.success is True
        assert sub_skill.verification_status == VerificationStatus.NOT_VERIFIED
        assert len(sub_skill.children) == 1
        assert sub_skill.children[0].tool_name == "verifiable"
        # The child step ran through ToolExecutor, which does not accept
        # unregistered verifier claims, so no affirmative status survives.
        assert (
            sub_skill.children[0].verification_status
            == VerificationStatus.NOT_VERIFIED
        )
        assert sub_skill.children[0].evidence == {}

    def test_parent_skill_does_not_upgrade_unverified_child(self):
        child_result = SkillResult(
            skill_name="child",
            success=True,
            step_results=[
                ToolResult(
                    tool_name="verifiable",
                    content="child output",
                    success=True,
                    verification=VerificationResult(
                        status=VerificationStatus.VERIFIED,
                        verifier="child_verifier",
                        evidence={"completed": True},
                    ),
                )
            ],
        )
        parent_executor = SkillExecutor(ToolExecutor([VerifiableTool()]))
        parent_executor.set_skill_resolver(lambda _name, _context: child_result)
        parent_tool = SkillTool(
            SkillManifest(
                name="parent",
                steps=[SkillStep(skill_name="child", output_key="child_output")],
            ),
            parent_executor,
        )

        result = parent_tool.execute()

        assert result.success is True
        parent_outcome = result.skill_outcomes[0]
        assert parent_outcome.success is True
        assert parent_outcome.verification_status == VerificationStatus.NOT_VERIFIED
        assert len(parent_outcome.children) == 1
        child_outcome = parent_outcome.children[0]
        assert child_outcome.success is True
        assert child_outcome.verification_status == VerificationStatus.NOT_VERIFIED
        assert child_outcome.verifier == ""
        assert child_outcome.evidence == {}

    def test_parent_skill_does_not_upgrade_failed_child_execution(self):
        child_result = SkillResult(
            skill_name="child",
            success=False,
            step_results=[
                ToolResult(
                    tool_name="verifiable",
                    content="child output",
                    success=False,
                    verification=VerificationResult(
                        status=VerificationStatus.VERIFIED,
                        verifier="child_verifier",
                        evidence={"content_read_back_matched": True},
                    ),
                )
            ],
        )
        parent_executor = SkillExecutor(ToolExecutor([VerifiableTool()]))
        parent_executor.set_skill_resolver(lambda _name, _context: child_result)
        parent_tool = SkillTool(
            SkillManifest(
                name="parent",
                steps=[SkillStep(skill_name="child", output_key="child_output")],
            ),
            parent_executor,
        )

        result = parent_tool.execute()

        assert result.success is False
        parent_outcome = result.skill_outcomes[0]
        assert parent_outcome.success is False
        assert parent_outcome.verification_status == VerificationStatus.NOT_VERIFIED
        assert len(parent_outcome.children) == 1
        assert parent_outcome.children[0].success is False
        assert (
            parent_outcome.children[0].verification_status
            == VerificationStatus.NOT_VERIFIED
        )

    @pytest.mark.parametrize(
        "resolver_result",
        [
            None,
            {"success": True},
            SkillResult(success="true"),
            SkillResult(
                success=True,
                step_results=[ToolResult("failed", "failed", success=False)],
            ),
        ],
    )
    def test_malformed_sub_skill_resolver_results_fail_closed(self, resolver_result):
        executor = SkillExecutor(ToolExecutor([EchoTool()]))
        executor.set_skill_resolver(lambda name, context: resolver_result)
        manifest = SkillManifest(
            name="parent",
            steps=[SkillStep(skill_name="child")],
        )

        result = executor.run(manifest)

        assert result.success is False
        assert len(result.step_results) == 1
        assert result.step_results[0].success is False
        assert result.step_results[0].verification.status == (
            VerificationStatus.NOT_VERIFIED
        )

    def test_sub_skill_resolver_exception_fails_closed(self):
        def resolver(name, context):
            raise RuntimeError("private resolver error")

        executor = SkillExecutor(ToolExecutor([EchoTool()]))
        executor.set_skill_resolver(resolver)
        result = executor.run(
            SkillManifest(name="parent", steps=[SkillStep(skill_name="child")])
        )

        assert result.success is False
        assert result.step_results[0].success is False
        assert result.step_results[0].content == "Sub-skill 'child' failed."

    def test_result_constructors_remain_positionally_compatible(self):
        old_tool_result = ToolResult(
            "legacy",
            "content",
            True,
            {},
            0.0,
            0.0,
            {},
            VerificationResult(),
        )
        old_skill_result = SkillResult("legacy", True, [], {})

        assert old_tool_result.skill_outcomes == []
        assert old_skill_result.step_results == []
        assert old_skill_result.context == {}


class TestSkillTool:
    def test_skill_as_tool(self):
        from openjarvis.skills.tool_adapter import SkillTool

        tools = [EchoTool()]
        tool_executor = ToolExecutor(tools)
        executor = SkillExecutor(tool_executor)
        manifest = SkillManifest(
            name="tool_skill",
            description="A skill exposed as a tool",
            steps=[
                SkillStep(
                    tool_name="echo",
                    arguments_template='{"text": "{input}"}',
                    output_key="result",
                )
            ],
        )
        skill_tool = SkillTool(manifest, executor)
        assert skill_tool.spec.name == "skill_tool_skill"
        result = skill_tool.execute(input="hello")
        assert result.success
