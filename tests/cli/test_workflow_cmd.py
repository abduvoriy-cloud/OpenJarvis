"""Tests for the ``jarvis workflow`` CLI commands."""

from __future__ import annotations

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.workflow import WorkflowEngine, WorkflowGraph, WorkflowNode
from openjarvis.workflow.types import NodeType


class TestWorkflowCmd:
    def test_workflow_list_help(self) -> None:
        result = CliRunner().invoke(cli, ["workflow", "list", "--help"])
        assert result.exit_code == 0

    def test_workflow_run_help(self) -> None:
        result = CliRunner().invoke(cli, ["workflow", "run", "--help"])
        assert result.exit_code == 0

    def test_workflow_status_help(self) -> None:
        result = CliRunner().invoke(cli, ["workflow", "status", "--help"])
        assert result.exit_code == 0

    def test_workflow_group_help(self) -> None:
        result = CliRunner().invoke(cli, ["workflow", "--help"])
        assert result.exit_code == 0
        assert "list" in result.output
        assert "run" in result.output
        assert "status" in result.output

    def test_workflow_run_executes_and_reports_real_step_outcomes(
        self, monkeypatch
    ) -> None:
        import openjarvis.system.builder as builder_module
        import openjarvis.workflow.loader as loader

        graph = WorkflowGraph("release")
        graph.add_node(WorkflowNode(id="publish", node_type=NodeType.AGENT))
        monkeypatch.setattr(loader, "discover_workflows", lambda: {"release": graph})
        observed = {}

        class _System:
            workflow_engine = WorkflowEngine()

            def ask(self, input_text, *, agent=None, tools=None):
                observed["input_text"] = input_text
                return {"content": "Release completed.", "tool_results": []}

            def close(self):
                observed["closed"] = True

        class _Builder:
            def workflow(self, enabled):
                observed["workflow_enabled"] = enabled
                return self

            def build(self):
                return _System()

        monkeypatch.setattr(builder_module, "SystemBuilder", _Builder, raising=False)
        result = CliRunner().invoke(
            cli, ["workflow", "run", "release", "--input", "ship version 2"]
        )

        assert result.exit_code == 0, result.output
        assert observed["input_text"] == "ship version 2"
        assert observed["workflow_enabled"] is True
        assert observed["closed"] is True
        assert "publish: succeeded; verification=not_verified" in result.output
        assert "Release completed." in result.output

    def test_workflow_run_returns_nonzero_for_incomplete_execution(
        self, monkeypatch
    ) -> None:
        import openjarvis.system.builder as builder_module
        import openjarvis.workflow.loader as loader

        graph = WorkflowGraph("release")
        graph.add_node(WorkflowNode(id="deploy", node_type=NodeType.AGENT))
        monkeypatch.setattr(loader, "discover_workflows", lambda: {"release": graph})

        class _System:
            workflow_engine = WorkflowEngine()

            def ask(self, *args, **kwargs):
                return {"content": "refused", "error": True, "tool_results": []}

            def close(self):
                pass

        class _Builder:
            def workflow(self, enabled):
                return self

            def build(self):
                return _System()

        monkeypatch.setattr(builder_module, "SystemBuilder", _Builder, raising=False)
        result = CliRunner().invoke(cli, ["workflow", "run", "release"])

        assert result.exit_code != 0
        assert "Workflow incomplete" in result.output
        assert "deploy: failed: refused" in result.output

    def test_workflow_status_reads_durable_tracking(self) -> None:
        result = CliRunner().invoke(cli, ["workflow", "status"])
        assert result.exit_code == 0
        assert "No matching workflow runs." in result.output

    def test_workflow_cancel_persists_and_blocks_resume_then_show_lists_event(
        self, monkeypatch, tmp_path
    ) -> None:
        import openjarvis.workflow.state as state_module

        store, graph = self._interrupted_store(tmp_path)
        # The interrupted step is waiting for review; cancellation is allowed
        # and must remain visible to a fresh CLI invocation.
        monkeypatch.setattr(
            state_module, "WorkflowRunStore", lambda *a, **k: store
        )
        runner = CliRunner()

        cancelled = runner.invoke(
            cli, ["workflow", "cancel", "cli-review", "--reason", "stop now"]
        )
        assert cancelled.exit_code == 0, cancelled.output
        assert "CANCELLED" in cancelled.output
        assert "cannot be resumed" in cancelled.output
        assert store.get_run("cli-review")["status"] == "CANCELLED"
        assert all(
            step["status"] == "CANCELLED"
            for step in store.get_steps("cli-review")
        )

        again = runner.invoke(cli, ["workflow", "cancel", "cli-review"])
        assert again.exit_code == 0, again.output
        assert (
            [e["event"] for e in store.get_events("cli-review")].count(
                "run_cancelled"
            )
            == 1
        )

        shown = runner.invoke(cli, ["workflow", "show", "cli-review"])
        assert shown.exit_code == 0, shown.output
        assert "CANCELLED" in shown.output
        assert "run_cancelled" in shown.output

        missing = runner.invoke(cli, ["workflow", "cancel", "does-not-exist"])
        assert missing.exit_code != 0
        assert "not found" in missing.output

    @staticmethod
    def _interrupted_store(tmp_path):
        from openjarvis.workflow.state import WorkflowRunStore

        store = WorkflowRunStore(tmp_path / "workflow_runs.db")
        graph = WorkflowGraph("release")
        graph.add_node(
            WorkflowNode(id="act", node_type=NodeType.AGENT, agent="stub")
        )
        store.create_run(
            run_id="cli-review",
            graph=graph,
            initial_input="ship",
            context={},
            project="",
        )
        store.transition_run("cli-review", "RUNNING", event="run_started")
        store.start_attempt("cli-review", "act", input_text="ship")
        store.recover_stale_steps("cli-review")
        store.transition_run("cli-review", "INTERRUPTED", event="recovered")
        return store, graph

    def test_workflow_resume_requires_confirmation_and_retries_once(
        self, monkeypatch, tmp_path
    ) -> None:
        import openjarvis.system.builder as builder_module
        import openjarvis.workflow.loader as loader
        import openjarvis.workflow.state as state_module

        store, graph = self._interrupted_store(tmp_path)
        monkeypatch.setattr(loader, "discover_workflows", lambda: {"release": graph})
        monkeypatch.setattr(
            state_module, "WorkflowRunStore", lambda *a, **k: store
        )
        calls = []

        class _System:
            workflow_engine = WorkflowEngine(state_store=store)

            def ask(self, *args, **kwargs):
                calls.append(1)
                return {"content": "done", "tool_results": []}

            def close(self):
                pass

        class _Builder:
            def workflow(self, enabled):
                return self

            def build(self):
                return _System()

        monkeypatch.setattr(builder_module, "SystemBuilder", _Builder, raising=False)
        runner = CliRunner()

        blocked = runner.invoke(cli, ["workflow", "resume", "cli-review"])
        assert blocked.exit_code != 0
        assert "Cannot safely resume" in blocked.output
        assert calls == []

        declined = runner.invoke(
            cli,
            ["workflow", "resume", "cli-review", "--retry-step", "act"],
            input="n\n",
        )
        assert declined.exit_code != 0
        assert "not approved" in declined.output
        assert calls == []
        assert store.get_steps("cli-review")[0]["status"] == "NEEDS_REVIEW"

        approved = runner.invoke(
            cli,
            ["workflow", "resume", "cli-review", "--retry-step", "act"],
            input="y\n",
        )
        assert approved.exit_code == 0, approved.output
        assert calls == [1]
        assert store.get_run("cli-review")["status"] == "SUCCEEDED"
        assert store.get_steps("cli-review")[0]["attempts"] == 2
        assert "act: succeeded" in approved.output

    def test_workflow_show_lists_persisted_review_state(
        self, monkeypatch, tmp_path
    ) -> None:
        import openjarvis.workflow.state as state_module

        store, _graph = self._interrupted_store(tmp_path)
        monkeypatch.setattr(
            state_module, "WorkflowRunStore", lambda *a, **k: store
        )
        runner = CliRunner()

        shown = runner.invoke(cli, ["workflow", "show", "cli-review"])
        assert shown.exit_code == 0, shown.output
        assert "NEEDS_REVIEW" in shown.output
        assert "recovered" in shown.output

        listed = runner.invoke(cli, ["workflow", "runs"])
        assert listed.exit_code == 0
        assert "cli-review" in listed.output

        status = runner.invoke(cli, ["workflow", "status"])
        assert status.exit_code == 0
        assert "cli-review" in status.output

    def test_workflow_resume_handles_persisted_orchestration_run(
        self, monkeypatch, tmp_path
    ) -> None:
        import openjarvis.system.builder as builder_module
        import openjarvis.workflow.state as state_module
        from openjarvis.agents._stubs import AgentResult, BaseAgent
        from openjarvis.core.registry import AgentRegistry
        from openjarvis.orchestration import coordinator as coordinator_module
        from openjarvis.orchestration.capabilities import ModelCapabilities
        from openjarvis.orchestration.durable import plan_graph
        from openjarvis.orchestration.planner import Plan, PlanStep
        from openjarvis.workflow.state import WorkflowRunStore

        db_path = tmp_path / "workflow_runs.db"
        store = WorkflowRunStore(db_path)
        plan = Plan(
            goal="do the thing",
            steps=(
                PlanStep(
                    index=1,
                    goal="Say done",
                    agent="cli_orch_agent",
                    kind="general",
                ),
            ),
            source="test",
        )
        store.create_run(
            run_id="cli-orchestration",
            graph=plan_graph(plan),
            initial_input="do the thing",
            context={"orchestration": True},
            project="",
        )
        store.transition_run("cli-orchestration", "RUNNING", event="run_started")
        store.start_attempt(
            "cli-orchestration", "step-1", input_text="Say done"
        )

        class _ScopedStore(WorkflowRunStore):
            def __init__(self, *args, **kwargs):
                super().__init__(db_path)

        monkeypatch.setattr(state_module, "WorkflowRunStore", _ScopedStore)
        monkeypatch.setattr(
            coordinator_module,
            "available_models",
            lambda engine, engine_key="": [
                ModelCapabilities(
                    model_id="qwen3.5:2b",
                    engine_key="ollama",
                    local=True,
                    parameter_count_b=2.0,
                    context_length=131072,
                    supports_tools=True,
                    source="test",
                )
            ],
        )
        calls = []

        @AgentRegistry.register("cli_orch_agent")
        class _Specialist(BaseAgent):
            agent_id = "cli_orch_agent"

            def run(self, input, context=None, **kwargs):
                calls.append(input)
                return AgentResult(content="done")

        class _Engine:
            engine_id = "ollama"

            def list_models(self):
                return ["qwen3.5:2b"]

        class _System:
            engine = _Engine()
            engine_key = "ollama"
            model = "qwen3.5:2b"
            bus = None
            tools = []
            capability_policy = None
            rate_limiter = None

            def close(self):
                pass

        class _Builder:
            def workflow(self, enabled):
                return self

            def build(self):
                return _System()

        monkeypatch.setattr(builder_module, "SystemBuilder", _Builder, raising=False)
        runner = CliRunner()

        blocked = runner.invoke(cli, ["workflow", "resume", "cli-orchestration"])
        assert blocked.exit_code != 0
        assert "Cannot safely resume" in blocked.output
        assert calls == []

        approved = runner.invoke(
            cli,
            [
                "workflow",
                "resume",
                "cli-orchestration",
                "--retry-step",
                "step-1",
            ],
            input="y\n",
        )
        assert approved.exit_code == 0, approved.output
        assert calls and len(calls) == 1
        assert "Orchestration cli-orchestration: completed" in approved.output
        assert "step-1: succeeded" in approved.output
        assert store.get_run("cli-orchestration")["status"] == "SUCCEEDED"
        assert store.get_steps("cli-orchestration")[0]["attempts"] == 2
