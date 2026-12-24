"""Tests for ``jarvis ask --agent`` CLI integration."""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from openjarvis.agents._stubs import AgentContext, AgentResult, ToolUsingAgent
from openjarvis.cli import cli
from openjarvis.core.types import (
    Role,
    StepType,
    ToolCall,
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.tools._stubs import BaseTool, ToolSpec

_ask_mod = importlib.import_module("openjarvis.cli.ask")

_receipt_seq = 0
# Unique per module: receipts bind to an executor instance, and a shared fixed
# id would collide with other test modules' invocation counters, which the
# replay guard then (correctly) rejects.
_receipt_executor = "test-executor-cli-ask"


def _issued_receipt(result, *, status, verifier, evidence):
    """Mint a receipt as a trusted verifier would, for propagation tests.

    ``--json`` output is what this module asserts about, and a receipt cannot
    otherwise exist without a real filesystem write.
    """
    global _receipt_seq
    from openjarvis.core.verification import (
        _RECEIPT_ISSUER_CAPABILITY,
        _issue_verification_receipt,
    )

    _receipt_seq += 1
    receipt = _issue_verification_receipt(
        _capability=_RECEIPT_ISSUER_CAPABILITY,
        executor_instance=_receipt_executor,
        invocation_id=f"{_receipt_seq:016x}",
        tool_name=result.tool_name,
        tool_call_id="test-call",
        verification=VerificationResult(
            status=status,
            verifier=verifier,
            evidence=evidence,
        ),
        trusted_verifier_id=verifier,
        execution_success=result.success,
    )
    assert receipt is not None, "test setup failed to mint a receipt"
    return receipt


def _mock_engine(content="Hello from engine"):
    """Create a mock engine that returns content."""
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    engine.generate.return_value = {
        "content": content,
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        "model": "test-model",
        "finish_reason": "stop",
    }
    return engine


def _register_agents():
    """Re-register agents after registry clear."""
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.agents.orchestrator import OrchestratorAgent
    from openjarvis.agents.simple import SimpleAgent
    from openjarvis.core.registry import AgentRegistry

    for name, cls in [
        ("jarvis", JarvisAgent),
        ("simple", SimpleAgent),
        ("orchestrator", OrchestratorAgent),
    ]:
        if not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)


def _register_tools():
    """Re-register tools after registry clear."""
    from openjarvis.core.registry import ToolRegistry
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.file_read import FileReadTool
    from openjarvis.tools.llm_tool import LLMTool
    from openjarvis.tools.retrieval import RetrievalTool
    from openjarvis.tools.think import ThinkTool

    for name, cls in [
        ("calculator", CalculatorTool),
        ("think", ThinkTool),
        ("retrieval", RetrievalTool),
        ("llm", LLMTool),
        ("file_read", FileReadTool),
    ]:
        if not ToolRegistry.contains(name):
            ToolRegistry.register_value(name, cls)


class _DangerousTool(BaseTool):
    tool_id = "dangerous"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="dangerous",
            description="Confirmation-gated test tool.",
            requires_confirmation=True,
        )

    def execute(self, **params) -> ToolResult:
        return ToolResult(
            tool_name="dangerous",
            content="executed!",
            success=True,
        )


class _ConfirmingAgent(ToolUsingAgent):
    agent_id = "confirming_agent"

    def run(self, input, context: AgentContext | None = None, **kwargs):
        result = self._executor.execute(
            ToolCall(id="confirm", name="dangerous", arguments="{}")
        )
        return AgentResult(
            content=result.content,
            tool_results=[result],
            turns=1,
        )


@dataclass
class _EngineSetup:
    engine: MagicMock
    config: object


@pytest.fixture
def agent_setup():
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.registry import AgentRegistry, ToolRegistry

    engine = _mock_engine("unused")
    config = JarvisConfig()
    config.intelligence.default_model = "test-model"
    config.agent.max_turns = 3
    config.traces.enabled = False

    AgentRegistry.register_value("confirming_agent", _ConfirmingAgent)
    ToolRegistry.register_value("dangerous", _DangerousTool)

    with (
        patch.object(_ask_mod, "load_config", return_value=config),
        patch.object(_ask_mod, "resolve_engine", return_value=("mock", engine)),
        patch.object(_ask_mod, "discover_engines", return_value=[("mock", engine)]),
        patch.object(
            _ask_mod,
            "discover_models",
            return_value={"mock": ["test-model"]},
        ),
        patch.object(_ask_mod, "register_builtin_models"),
        patch.object(_ask_mod, "merge_discovered_models"),
    ):
        yield _EngineSetup(engine=engine, config=config)


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def mock_setup():
    """Patch engine discovery to avoid needing a running engine."""
    engine = _mock_engine()
    _register_agents()
    _register_tools()
    with (
        patch.object(_ask_mod, "load_config") as mock_cfg,
        patch.object(_ask_mod, "resolve_engine") as mock_ge,
        patch.object(_ask_mod, "discover_engines") as mock_de,
        patch.object(_ask_mod, "discover_models") as mock_dm,
        patch.object(_ask_mod, "register_builtin_models"),
        patch.object(_ask_mod, "merge_discovered_models"),
    ):
        from openjarvis.core.config import JarvisConfig

        config = JarvisConfig()
        config.traces.enabled = False
        mock_cfg.return_value = config
        mock_ge.return_value = ("mock", engine)
        mock_de.return_value = [("mock", engine)]
        mock_dm.return_value = {"mock": ["test-model"]}
        yield engine


class TestAskAgentOption:
    def test_help_shows_agent_option(self, runner):
        result = runner.invoke(cli, ["ask", "--help"])
        assert "--agent" in result.output or "-a" in result.output

    def test_help_shows_tools_option(self, runner):
        result = runner.invoke(cli, ["ask", "--help"])
        assert "--tools" in result.output

    def test_agent_simple(self, runner, mock_setup):
        result = runner.invoke(cli, ["ask", "--agent", "simple", "Hello"])
        assert result.exit_code == 0
        assert "Hello from engine" in result.output

    def test_agent_orchestrator_no_tools(self, runner, mock_setup):
        result = runner.invoke(
            cli,
            ["ask", "--agent", "orchestrator", "Hello"],
        )
        assert result.exit_code == 0

    def test_explicit_m_is_forwarded_as_explicit_model(
        self, runner, mock_setup, monkeypatch
    ):
        seen = {}

        def fake_run_agent(*args, **kwargs):
            seen.clear()
            seen.update(kwargs)
            return AgentResult(content="ok", turns=1)

        monkeypatch.setattr(_ask_mod, "_run_agent", fake_run_agent)

        explicit = runner.invoke(
            cli,
            ["ask", "--agent", "simple", "-m", "qwen3.5:4b", "Hi"],
        )
        assert explicit.exit_code == 0, explicit.output
        assert seen["explicit_model"] is True

        default = runner.invoke(cli, ["ask", "--agent", "simple", "Hi"])
        assert default.exit_code == 0, default.output
        assert seen["explicit_model"] is False

    def test_agent_orchestrator_with_tools(self, runner, mock_setup):
        result = runner.invoke(
            cli,
            [
                "ask",
                "--agent",
                "orchestrator",
                "--tools",
                "calculator,think",
                "What is 2+2?",
            ],
        )
        assert result.exit_code == 0

    def test_agent_json_output(self, runner, mock_setup):
        result = runner.invoke(
            cli,
            ["ask", "--agent", "simple", "--json", "Hello"],
        )
        assert result.exit_code == 0
        assert '"content"' in result.output
        assert '"turns"' in result.output

    def test_agent_json_reports_execution_and_verification_separately(
        self, runner, mock_setup, monkeypatch
    ):
        verified = ToolResult(
            tool_name="verified",
            content="done",
            success=True,
            verification=VerificationResult(
                status=VerificationStatus.VERIFIED,
                verifier="test.read_back",
                evidence={
                    "content_read_back_matched": True,
                    "access_token": 987654321,
                },
            ),
        )
        # ``--json`` now resolves against executor provenance, so the genuine
        # case attaches the receipt a real executor would have minted.
        verified.verification_receipt = _issued_receipt(
            verified,
            status=VerificationStatus.VERIFIED,
            verifier="test.read_back",
            evidence=verified.verification.evidence,
        )
        results = [
            verified,
            ToolResult(tool_name="unverified", content="sent", success=True),
            ToolResult(
                tool_name="verification_failed",
                content="write returned",
                success=True,
                verification=VerificationResult(
                    status=VerificationStatus.VERIFICATION_FAILED,
                    verifier="test.read_back",
                    evidence={
                        "content_read_back_matched": False,
                        "private_key": 123456789,
                    },
                ),
            ),
            ToolResult(
                tool_name="execution_failed",
                content="execution error",
                success=False,
                verification=VerificationResult(
                    status=VerificationStatus.VERIFIED,
                    verifier="forged.verifier",
                    evidence={"matched": True},
                ),
            ),
        ]
        monkeypatch.setattr(
            _ask_mod,
            "_run_agent",
            lambda *args, **kwargs: AgentResult(
                content="The requested action is complete.",
                turns=2,
                tool_results=results,
            ),
        )

        result = runner.invoke(
            cli,
            ["ask", "--agent", "simple", "--json", "Run it"],
        )

        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["content"] == "The requested action is complete."
        assert payload["turns"] == 2
        assert payload["tool_results"] == [
            {
                "tool_name": "verified",
                "content": "done",
                "success": True,
                "verification": {
                    "status": "verified",
                    "verifier": "test.read_back",
                    "evidence": {"content_read_back_matched": True},
                },
            },
            {
                "tool_name": "unverified",
                "content": "sent",
                "success": True,
                "verification": {
                    "status": "not_verified",
                    "verifier": "",
                    "evidence": {},
                },
            },
            {
                "tool_name": "verification_failed",
                "content": "write returned",
                "success": True,
                "verification": {
                    "status": "verification_failed",
                    "verifier": "test.read_back",
                    "evidence": {"content_read_back_matched": False},
                },
            },
            {
                "tool_name": "execution_failed",
                "content": "execution error",
                "success": False,
                "verification": {
                    "status": "not_verified",
                    "verifier": "",
                    "evidence": {},
                },
            },
        ]

    def test_agent_text_marks_tool_outcomes_separately_from_model_text(
        self, runner, mock_setup, monkeypatch
    ):
        monkeypatch.setattr(
            _ask_mod,
            "_run_agent",
            lambda *args, **kwargs: AgentResult(
                content="I verified the action is complete.",
                turns=1,
                tool_results=[
                    ToolResult(
                        tool_name="file_write",
                        content="written",
                        success=True,
                    )
                ],
            ),
        )

        result = runner.invoke(cli, ["ask", "--agent", "simple", "Run it"])

        assert result.exit_code == 0, result.output
        assert "I verified the action is complete." in result.output
        assert "Tool outcomes (execution / independent verification):" in result.output
        assert "file_write: execution succeeded; verification not_verified" in (
            result.output
        )

    def test_unknown_agent(self, runner, mock_setup):
        result = runner.invoke(
            cli,
            ["ask", "--agent", "nonexistent", "Hello"],
        )
        assert result.exit_code != 0

    def test_no_agent_flag_falls_back_to_config_default_agent(self, runner, mock_setup):
        """When --agent is omitted, ``config.agent.default_agent`` is used.

        The default ``JarvisConfig`` sets ``default_agent = "jarvis"``, so
        ``jarvis ask "..."`` goes through the planning agent rather than the
        direct-to-engine path. Without this fallback the coordinator, whose
        whole job is planning and evidence, would be unreachable for the most
        common command.
        """
        result = runner.invoke(cli, ["ask", "Hello"])
        assert result.exit_code == 0, f"{result.output}\n{result.exception!r}"
        assert "Hello from engine" in result.output
        # The coordinator's X-Ray is part of the default answer now: the user
        # can see what ran and what was (not) proven.
        assert "Execution plan" in result.output
        assert "Evidence:" in result.output

    def test_explicit_empty_agent_opts_out_of_agent_mode(self, runner, mock_setup):
        """``--agent ""`` is the explicit opt-out: use direct-to-engine."""
        result = runner.invoke(cli, ["ask", "--agent", "", "Hello"])
        assert result.exit_code == 0
        assert "Hello from engine" in result.output

    def test_no_agent_with_blank_config_default_uses_direct_mode(
        self, runner, mock_setup, monkeypatch
    ):
        """When config's ``default_agent`` is blank and --agent is omitted,
        the original direct-to-engine path is preserved."""
        from openjarvis.core.config import JarvisConfig

        cfg = JarvisConfig()
        cfg.traces.enabled = False
        cfg.agent.default_agent = ""
        monkeypatch.setattr(_ask_mod, "load_config", lambda *a, **kw: cfg)
        result = runner.invoke(cli, ["ask", "Hello"])
        assert result.exit_code == 0
        assert "Hello from engine" in result.output

    def test_agent_simple_with_model(self, runner, mock_setup):
        result = runner.invoke(
            cli,
            ["ask", "--agent", "simple", "-m", "test-model", "Hello"],
        )
        assert result.exit_code == 0

    def test_agent_simple_with_temperature(self, runner, mock_setup):
        result = runner.invoke(
            cli,
            ["ask", "--agent", "simple", "-t", "0.1", "Hello"],
        )
        assert result.exit_code == 0

    @pytest.mark.parametrize(
        ("tools_enabled", "agent_tools"),
        [
            (["dangerous"], ""),
            ("dangerous", ""),
            ("", "dangerous"),
        ],
    )
    def test_agent_uses_configured_tools_by_default(
        self,
        runner,
        agent_setup,
        tools_enabled,
        agent_tools,
    ):
        agent_setup.config.tools.enabled = tools_enabled
        agent_setup.config.agent.tools = agent_tools

        result = runner.invoke(
            cli,
            ["ask", "--agent", "confirming_agent", "Hello"],
            input="y\n",
        )

        assert result.exit_code == 0
        assert "executed!" in result.output
        agent_setup.engine.generate.assert_not_called()

    def test_confirmation_cancellation_denies_tool_execution(
        self,
        runner,
        agent_setup,
    ):
        agent_setup.config.tools.enabled = ["dangerous"]

        result = runner.invoke(
            cli,
            ["ask", "--agent", "confirming_agent", "Hello"],
            input="n\n",
        )

        assert result.exit_code == 0
        assert "denied by user" in result.output
        assert "executed!" not in result.output
        agent_setup.engine.generate.assert_not_called()

    def test_missing_confirmation_input_denies_tool_execution(
        self,
        runner,
        agent_setup,
    ):
        agent_setup.config.tools.enabled = ["dangerous"]

        result = runner.invoke(
            cli,
            ["ask", "--agent", "confirming_agent", "Hello"],
        )

        assert result.exit_code == 0
        assert "denied by user" in result.output
        assert "executed!" not in result.output
        agent_setup.engine.generate.assert_not_called()

    def test_disabling_enforcement_reaches_agents_that_take_it_via_kwargs(
        self,
        runner,
        agent_setup,
    ):
        """``security.enforce_tool_confirmation = false`` must actually land.

        ``JarvisAgent`` takes the setting through ``**kwargs`` rather than
        naming it, and forwards it to the coordinator's step agents. A check
        that only looked for a named parameter silently dropped it, so the
        agent fell back to global config and asked for approval in a run that
        had turned the gate off - the executor in the same run did not. The
        observable difference is a prompt that should not appear.
        """
        agent_setup.config.tools.enabled = ["dangerous"]
        agent_setup.config.security.enforce_tool_confirmation = False

        result = runner.invoke(
            cli,
            ["ask", "--agent", "confirming_agent", "Hello"],
        )

        assert result.exit_code == 0, result.output
        # No question was asked, so nothing was denied and the tool really ran.
        assert "Allow execution of tool" not in result.output
        assert "denied by user" not in result.output
        assert "executed!" in result.output


class TestAskToolFallbackRouting:
    """``--tools`` must not be accepted and then silently ignored.

    ``simple`` is the config default agent and it does not accept tools. Measured
    live before the fix: ``jarvis ask --tools calculator "compute 331 * 7"``
    returned only prose with ``tool_results: []``, because ``--tools`` resolved a
    toolkit that the agent then discarded.
    """

    def test_tools_with_the_default_agent_do_not_get_discarded(
        self, runner, mock_setup
    ):
        used: dict = {}

        class _RecordingOrchestrator:
            agent_id = "orchestrator"
            accepts_tools = True

            def __init__(self, engine, model, **kwargs):
                used.update(kwargs)

            def run(self, input, context=None, **kwargs):
                return AgentResult(content="used a tool", turns=1)

        from openjarvis.agents.simple import SimpleAgent

        with patch.object(
            SimpleAgent,
            "resolve_tool_execution_class",
            return_value=(_RecordingOrchestrator, True),
        ):
            result = runner.invoke(
                cli,
                ["ask", "--agent", "simple", "--tools", "calculator", "2+2"],
            )

        assert result.exit_code == 0, result.output
        # The toolkit survived the substitution; without it the model would have
        # been handed an empty list and answered in prose.
        assert [t.spec.name for t in used.get("tools", [])] == ["calculator"]

    def test_the_substitution_is_explained_to_the_user(self, runner, mock_setup):
        class _Exec:
            accepts_tools = True

            def __init__(self, engine, model, **kwargs):
                pass

            def run(self, input, context=None, **kwargs):
                return AgentResult(content="ok", turns=1)

        from openjarvis.agents.simple import SimpleAgent

        with patch.object(
            SimpleAgent,
            "resolve_tool_execution_class",
            return_value=(_Exec, True),
        ):
            result = runner.invoke(
                cli,
                ["ask", "--agent", "simple", "--tools", "calculator", "q"],
            )

        assert result.exit_code == 0, result.output
        assert "does not accept tools" in result.output

    def test_no_tools_means_the_configured_agent_is_kept(self, runner, mock_setup):
        result = runner.invoke(cli, ["ask", "--agent", "simple", "Hello"])

        assert result.exit_code == 0
        assert "does not accept tools" not in result.output


class TestAskSkillsAndTraces:
    def test_orchestrator_discovers_invokes_and_traces_skill(
        self,
        runner,
        tmp_path,
    ):
        from openjarvis.core.config import JarvisConfig
        from openjarvis.traces.store import TraceStore

        skill_dir = tmp_path / "skills" / "hermes" / "llm-wiki"
        skill_dir.mkdir(parents=True)
        sentinel = "LLM_WIKI_INSTRUCTIONS_SENTINEL"
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: llm-wiki\n"
            "description: Maintain a local LLM knowledge wiki\n"
            "---\n"
            f"{sentinel}: update the wiki carefully.\n",
            encoding="utf-8",
        )
        (skill_dir / ".source").write_text(
            'source = "hermes:llm-wiki"\n',
            encoding="utf-8",
        )

        config = JarvisConfig()
        config.intelligence.default_model = "test-model"
        config.agent.context_from_memory = False
        config.security.enabled = False
        config.telemetry.enabled = False
        config.skills.enabled = True
        config.skills.skills_dir = str(tmp_path / "skills")
        config.traces.enabled = True
        config.traces.db_path = str(tmp_path / "traces.db")

        engine = _mock_engine()
        engine.generate.side_effect = [
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_skill",
                        "name": "skill_llm-wiki",
                        "arguments": '{"task": "Update the model page"}',
                    }
                ],
                "usage": {"total_tokens": 8},
            },
            {
                "content": "Wiki updated",
                "tool_calls": [],
                "usage": {"total_tokens": 8},
            },
        ]
        _register_agents()

        with (
            patch.object(_ask_mod, "load_config", return_value=config),
            patch.object(_ask_mod, "resolve_engine", return_value=("mock", engine)),
            patch.object(
                _ask_mod,
                "discover_engines",
                return_value=[("mock", engine)],
            ),
            patch.object(
                _ask_mod,
                "discover_models",
                return_value={"mock": ["test-model"]},
            ),
            patch.object(_ask_mod, "register_builtin_models"),
            patch.object(_ask_mod, "merge_discovered_models"),
        ):
            result = runner.invoke(
                cli,
                ["ask", "--agent", "orchestrator", "Update my LLM wiki"],
            )

        assert result.exit_code == 0, result.output
        first_call = engine.generate.call_args_list[0]
        assert any(
            schema["function"]["name"] == "skill_llm-wiki"
            for schema in first_call.kwargs["tools"]
        )
        assert "<available_skills>" in first_call.args[0][0].content

        tool_messages = [
            message
            for message in engine.generate.call_args_list[1].args[0]
            if message.role == Role.TOOL
        ]
        assert any(sentinel in message.content for message in tool_messages)

        store = TraceStore(config.traces.db_path)
        traces = store.list_traces()
        store.close()
        assert len(traces) == 1
        assert [step.step_type for step in traces[0].steps] == [
            StepType.GENERATE,
            StepType.TOOL_CALL,
            StepType.GENERATE,
            StepType.RESPOND,
        ]
        assert traces[0].steps[1].metadata["skill"] == "llm-wiki"
        assert traces[0].steps[1].metadata["skill_source"] == "hermes"


class TestBuildTools:
    def test_build_calculator(self, mock_setup):
        from openjarvis.cli.ask import _build_tools
        from openjarvis.core.config import JarvisConfig

        _register_tools()
        config = JarvisConfig()
        tools = _build_tools(["calculator"], config, mock_setup, "test-model")
        assert len(tools) == 1
        assert tools[0].tool_id == "calculator"

    def test_build_think(self, mock_setup):
        from openjarvis.cli.ask import _build_tools
        from openjarvis.core.config import JarvisConfig

        _register_tools()
        config = JarvisConfig()
        tools = _build_tools(["think"], config, mock_setup, "test-model")
        assert len(tools) == 1
        assert tools[0].tool_id == "think"

    def test_build_unknown_tool_skipped(self, mock_setup):
        from openjarvis.cli.ask import _build_tools
        from openjarvis.core.config import JarvisConfig

        config = JarvisConfig()
        tools = _build_tools(["nonexistent"], config, mock_setup, "test-model")
        assert len(tools) == 0

    def test_build_empty_names(self, mock_setup):
        from openjarvis.cli.ask import _build_tools
        from openjarvis.core.config import JarvisConfig

        config = JarvisConfig()
        tools = _build_tools(["", " "], config, mock_setup, "test-model")
        assert len(tools) == 0

    def test_build_multiple_tools(self, mock_setup):
        from openjarvis.cli.ask import _build_tools
        from openjarvis.core.config import JarvisConfig

        _register_tools()
        config = JarvisConfig()
        tools = _build_tools(["calculator", "think"], config, mock_setup, "test-model")
        assert len(tools) == 2


class TestPersonaFilesReachModel:
    """End-to-end coverage for SOUL.md / MEMORY.md / USER.md integration.

    Without these tests, the ``SystemPromptBuilder`` and the persona files
    documented in the README are present in the codebase but never reach
    the model — the bug this suite is meant to prevent regressing into.
    """

    def test_soul_md_content_reaches_engine_in_simple_agent(
        self, runner, monkeypatch, tmp_path
    ):
        """SOUL.md content must appear in the system message sent to the engine."""
        from openjarvis.core.config import JarvisConfig

        # Write a SOUL.md with a unique sentinel string we can grep for
        soul = tmp_path / "SOUL.md"
        soul.write_text("PERSONA_SENTINEL_zh_jarvis", encoding="utf-8")
        memory = tmp_path / "MEMORY.md"
        memory.write_text("MEMORY_SENTINEL", encoding="utf-8")
        user = tmp_path / "USER.md"
        user.write_text("USER_SENTINEL", encoding="utf-8")

        cfg = JarvisConfig()
        cfg.traces.enabled = False
        cfg.memory_files.soul_path = str(soul)
        cfg.memory_files.memory_path = str(memory)
        cfg.memory_files.user_path = str(user)
        cfg.agent.default_system_prompt = "BASELINE_TEMPLATE"
        # Disable memory context injection so it doesn't add another SYSTEM
        # message and confuse the assertion.
        cfg.agent.context_from_memory = False

        engine = _mock_engine()
        _register_agents()
        _register_tools()
        with (
            patch.object(_ask_mod, "load_config", return_value=cfg),
            patch.object(_ask_mod, "resolve_engine", return_value=("mock", engine)),
            patch.object(_ask_mod, "discover_engines", return_value=[("mock", engine)]),
            patch.object(
                _ask_mod, "discover_models", return_value={"mock": ["test-model"]}
            ),
            patch.object(_ask_mod, "register_builtin_models"),
            patch.object(_ask_mod, "merge_discovered_models"),
        ):
            result = runner.invoke(cli, ["ask", "--agent", "simple", "Hello"])

        assert result.exit_code == 0, result.output
        # Grab the messages passed to engine.generate
        engine.generate.assert_called()
        call_args = engine.generate.call_args
        messages = (
            call_args.args[0] if call_args.args else call_args.kwargs.get("messages")
        )
        assert messages is not None and len(messages) >= 2
        system_messages = [m for m in messages if str(m.role).endswith("SYSTEM")]
        assert system_messages, f"No SYSTEM message in {messages!r}"
        joined = "\n".join(m.content for m in system_messages)
        assert "BASELINE_TEMPLATE" in joined
        assert "PERSONA_SENTINEL_zh_jarvis" in joined
        assert "MEMORY_SENTINEL" in joined
        assert "USER_SENTINEL" in joined

    def test_orchestrator_accepts_persona_prompt_builder(
        self, runner, monkeypatch, tmp_path
    ):
        """Orchestrator explicitly accepts and applies persona wiring."""
        from openjarvis.core.config import JarvisConfig

        soul = tmp_path / "SOUL.md"
        soul.write_text("ORCH_PERSONA_SENTINEL", encoding="utf-8")

        cfg = JarvisConfig()
        cfg.memory_files.soul_path = str(soul)
        cfg.agent.context_from_memory = False

        engine = _mock_engine()
        _register_agents()
        _register_tools()
        with (
            patch.object(_ask_mod, "load_config", return_value=cfg),
            patch.object(_ask_mod, "resolve_engine", return_value=("mock", engine)),
            patch.object(_ask_mod, "discover_engines", return_value=[("mock", engine)]),
            patch.object(
                _ask_mod, "discover_models", return_value={"mock": ["test-model"]}
            ),
            patch.object(_ask_mod, "register_builtin_models"),
            patch.object(_ask_mod, "merge_discovered_models"),
        ):
            result = runner.invoke(cli, ["ask", "--agent", "orchestrator", "Hello"])

        assert result.exit_code == 0, result.output
        messages = engine.generate.call_args.args[0]
        assert "ORCH_PERSONA_SENTINEL" in messages[0].content


class _StopAfterMcpLoad(Exception):
    pass


def test_ask_resolves_mcp_servers_file_against_config_dir(tmp_path, monkeypatch):
    """A file-based ``servers`` value is resolved next to the loaded config."""
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.events import EventBus
    from openjarvis.core.registry import AgentRegistry

    ask_module = importlib.import_module("openjarvis.cli.ask")
    AgentRegistry.register_value("mcp_config_dir_agent", _ConfirmingAgent)
    seen = {}

    def fake_loader(mcp_cfg, **kwargs):
        seen.update(kwargs)
        raise _StopAfterMcpLoad

    monkeypatch.setattr("openjarvis.mcp.loader.load_mcp_tools_from_config", fake_loader)
    config = JarvisConfig()
    config._config_dir = tmp_path

    with pytest.raises(_StopAfterMcpLoad):
        ask_module._run_agent(
            "mcp_config_dir_agent",
            "hi",
            MagicMock(),
            "m",
            [],
            config,
            EventBus(),
            0.1,
            32,
        )

    assert seen["config_dir"] == tmp_path
