"""Tests for model resolution fallback chain in jarvis ask."""

from __future__ import annotations

import importlib
from unittest import mock

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig

_ask_mod = importlib.import_module("openjarvis.cli.ask")


def _mock_engine():
    """Create a mock engine that returns a simple response."""
    engine = mock.MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    engine.generate.return_value = {
        "content": "Hello!",
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        "model": "test-model",
        "finish_reason": "stop",
    }
    return engine


def _register_agents():
    """Re-register agents after the conftest registry clear.

    The default ``JarvisConfig().agent.default_agent`` is ``"jarvis"``, so
    ``jarvis ask "..."`` (without ``--agent``) plans through the coordinator
    and dispatches its step to a specialist (``simple`` here). Without this
    re-registration, that path raises ``Unknown agent: jarvis``.
    """
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.agents.simple import SimpleAgent
    from openjarvis.core.registry import AgentRegistry

    for name, cls in (("jarvis", JarvisAgent), ("simple", SimpleAgent)):
        if not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)


def _patch_engine(engine):
    """Return context managers that patch engine discovery to use our mock."""
    _register_agents()
    return (
        mock.patch.object(
            _ask_mod,
            "resolve_engine",
            return_value=("mock", engine),
        ),
        mock.patch.object(
            _ask_mod,
            "discover_engines",
            return_value={"mock": engine},
        ),
        mock.patch.object(
            _ask_mod,
            "discover_models",
            return_value={"mock": ["test-model"]},
        ),
        mock.patch.object(_ask_mod, "register_builtin_models"),
        mock.patch.object(_ask_mod, "merge_discovered_models"),
        mock.patch.object(_ask_mod, "TelemetryStore"),
    )


class TestAskModelResolution:
    def test_default_model_from_config(self) -> None:
        """When no -m flag, uses config.intelligence.default_model."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            result = CliRunner().invoke(cli, ["ask", "Hello"])
        assert result.exit_code == 0
        assert "Hello!" in result.output

    def test_explicit_model_flag(self) -> None:
        """The -m flag directly selects a model, bypassing fallback chain."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            result = CliRunner().invoke(
                cli,
                ["ask", "-m", "test-model", "Hello"],
            )
        assert result.exit_code == 0
        assert "Hello!" in result.output

    def test_fallback_to_engine_models(self) -> None:
        """When default_model is empty, falls back to first engine model."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            mock.patch.object(
                _ask_mod,
                "load_config",
                return_value=JarvisConfig(),
            ) as mock_config,
        ):
            cfg = mock_config.return_value
            cfg.telemetry.enabled = False
            cfg.intelligence.default_model = ""
            cfg.intelligence.fallback_model = ""
            cfg.intelligence.temperature = 0.7
            cfg.intelligence.max_tokens = 1024
            cfg.agent.context_from_memory = False
            cfg.agent.default_agent = ""
            result = CliRunner().invoke(cli, ["ask", "Hello"])
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "test-model"

    def test_fallback_to_fallback_model(self) -> None:
        """When default_model is empty and no engine models, uses fallback_model."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        # Override discover_models to return empty list
        with (
            patches[0],
            patches[1],
            mock.patch.object(
                _ask_mod,
                "discover_models",
                return_value={"mock": []},
            ),
            patches[3],
            patches[4],
            patches[5],
            mock.patch.object(
                _ask_mod,
                "load_config",
                return_value=JarvisConfig(),
            ) as mock_config,
        ):
            cfg = mock_config.return_value
            cfg.telemetry.enabled = False
            cfg.intelligence.default_model = ""
            cfg.intelligence.fallback_model = "fallback-model"
            cfg.intelligence.temperature = 0.7
            cfg.intelligence.max_tokens = 1024
            cfg.agent.context_from_memory = False
            cfg.agent.default_agent = ""
            result = CliRunner().invoke(cli, ["ask", "Hello"])
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "fallback-model"

    def test_router_selects_code_model_for_code_query(self) -> None:
        """When routing is enabled, a code query routes to coder model."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        models = ["llama3.2:3b", "qwen2.5-coder:7b"]
        with (
            patches[0],
            patches[1],
            mock.patch.object(
                _ask_mod,
                "discover_models",
                return_value={"mock": models},
            ),
            patches[3],
            patches[4],
            patches[5],
            mock.patch.object(
                _ask_mod,
                "load_config",
                return_value=JarvisConfig(),
            ) as mock_config,
        ):
            cfg = mock_config.return_value
            cfg.telemetry.enabled = False
            cfg.learning.enabled = True
            cfg.learning.routing.policy = "heuristic"
            cfg.intelligence.default_model = "llama3.2:3b"
            cfg.agent.default_agent = ""
            result = CliRunner().invoke(
                cli,
                ["ask", "Write a Python function to parse JSON: def parse(): pass"],
            )
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "qwen2.5-coder:7b"

    @pytest.mark.parametrize("unavailable_setting", ["default", "fallback"])
    def test_router_excludes_models_missing_from_active_engine(
        self, unavailable_setting: str
    ) -> None:
        """Routing must not choose a configured model absent from this engine."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        available_model = "llama3.2:3b"
        unavailable_model = "qwen2.5-coder:7b"
        with (
            patches[0],
            patches[1],
            mock.patch.object(
                _ask_mod,
                "discover_models",
                return_value={"mock": [available_model]},
            ),
            patches[3],
            patches[4],
            patches[5],
            mock.patch.object(
                _ask_mod,
                "load_config",
                return_value=JarvisConfig(),
            ) as mock_config,
        ):
            cfg = mock_config.return_value
            cfg.telemetry.enabled = False
            cfg.learning.enabled = True
            cfg.learning.routing.policy = "heuristic"
            cfg.intelligence.default_model = (
                unavailable_model
                if unavailable_setting == "default"
                else available_model
            )
            cfg.intelligence.fallback_model = (
                unavailable_model
                if unavailable_setting == "fallback"
                else available_model
            )
            cfg.agent.default_agent = ""
            result = CliRunner().invoke(
                cli,
                ["ask", "Write a Python function to parse JSON: def parse(): pass"],
            )
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == available_model

    def test_router_selects_small_model_for_simple_query(self) -> None:
        """When routing is enabled, a low complexity query routes to smallest model."""
        from openjarvis.intelligence.model_catalog import register_builtin_models

        register_builtin_models()
        engine = _mock_engine()
        patches = _patch_engine(engine)
        models = ["llama3.2:3b", "qwen2.5-coder:7b"]
        with (
            patches[0],
            patches[1],
            mock.patch.object(
                _ask_mod,
                "discover_models",
                return_value={"mock": models},
            ),
            patches[3],
            patches[4],
            patches[5],
            mock.patch.object(
                _ask_mod,
                "load_config",
                return_value=JarvisConfig(),
            ) as mock_config,
        ):
            cfg = mock_config.return_value
            cfg.telemetry.enabled = False
            cfg.learning.enabled = True
            cfg.learning.routing.policy = "heuristic"
            cfg.intelligence.default_model = "qwen2.5-coder:7b"
            cfg.agent.default_agent = ""
            result = CliRunner().invoke(cli, ["ask", "hi"])
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "llama3.2:3b"

    def test_cli_route_flag_overrides_config(self) -> None:
        """The --route flag enables router even when learning is disabled in config."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        models = ["llama3.2:3b", "qwen2.5-coder:7b"]
        with (
            patches[0],
            patches[1],
            mock.patch.object(
                _ask_mod,
                "discover_models",
                return_value={"mock": models},
            ),
            patches[3],
            patches[4],
            patches[5],
            mock.patch.object(
                _ask_mod,
                "load_config",
                return_value=JarvisConfig(),
            ) as mock_config,
        ):
            cfg = mock_config.return_value
            cfg.telemetry.enabled = False
            cfg.learning.enabled = False
            cfg.intelligence.default_model = "llama3.2:3b"
            cfg.agent.default_agent = ""
            result = CliRunner().invoke(
                cli,
                [
                    "ask",
                    "--route",
                    "heuristic",
                    "Write a Python function to parse JSON: def parse(): pass",
                ],
            )
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "qwen2.5-coder:7b"

    def test_explicit_model_flag_bypasses_router(self) -> None:
        """The -m flag overrides router policy completely."""
        engine = _mock_engine()
        patches = _patch_engine(engine)
        models = ["llama3.2:3b", "qwen2.5-coder:7b"]
        with (
            patches[0],
            patches[1],
            mock.patch.object(
                _ask_mod,
                "discover_models",
                return_value={"mock": models},
            ),
            patches[3],
            patches[4],
            patches[5],
            mock.patch.object(
                _ask_mod,
                "load_config",
                return_value=JarvisConfig(),
            ) as mock_config,
        ):
            cfg = mock_config.return_value
            cfg.telemetry.enabled = False
            cfg.learning.enabled = True
            cfg.learning.routing.policy = "heuristic"
            cfg.agent.default_agent = ""
            result = CliRunner().invoke(
                cli,
                [
                    "ask",
                    "-m",
                    "forced-model",
                    "Write a Python function: def parse(): pass",
                ],
            )
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "forced-model"


QWEN = ["qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b"]


def _run_ask(
    engine,
    argv: list[str],
    *,
    models: list[str],
    configure=None,
):
    """Invoke ``jarvis ask`` against the mock engine with a chosen model set."""
    patches = _patch_engine(engine)
    with (
        patches[0],
        patches[1],
        mock.patch.object(
            _ask_mod, "discover_models", return_value={"mock": models}
        ),
        patches[3],
        patches[4],
        patches[5],
        mock.patch.object(
            _ask_mod, "load_config", return_value=JarvisConfig()
        ) as mock_config,
    ):
        cfg = mock_config.return_value
        cfg.telemetry.enabled = False
        cfg.agent.default_agent = ""
        cfg.learning.routing.policy = "tiered"
        cfg.intelligence.default_model = "qwen3.5:4b"
        if configure is not None:
            configure(cfg)
        return CliRunner().invoke(cli, ["ask", *argv])


class TestTieredRoutingInTheCli:
    """The tiered policy must be reachable from the real ``jarvis ask`` path."""

    def test_tiered_policy_is_used_with_learning_disabled(self) -> None:
        """``learning.enabled`` gates the learning loop, not routing.

        The fast lane stays disabled unless explicitly enabled, so the default
        tier serves a trivial request."""
        engine = _mock_engine()
        result = _run_ask(engine, ["hi"], models=QWEN)
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "qwen3.5:4b"

    def test_fast_lane_requires_explicit_enablement(self) -> None:
        engine = _mock_engine()
        result = _run_ask(
            engine,
            ["hi"],
            models=QWEN,
            configure=lambda cfg: setattr(
                cfg.learning.routing, "enable_fast_lane", True
            ),
        )
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "qwen3.5:2b"

    def test_word_problem_uses_the_default_tier(self) -> None:
        engine = _mock_engine()
        result = _run_ask(
            engine,
            [
                "A tank holds 2500 liters and is 1825 liters full. It gains "
                "500 liters. What percentage is full now?"
            ],
            models=QWEN,
        )
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "qwen3.5:4b"

    def test_deep_flag_reaches_the_9b(self) -> None:
        engine = _mock_engine()
        result = _run_ask(engine, ["--deep", "hard question"], models=QWEN)
        assert result.exit_code == 0, result.output
        assert engine.generate.call_args.kwargs["model"] == "qwen3.5:9b"

    def test_deep_flag_warns_when_the_9b_is_absent(self) -> None:
        engine = _mock_engine()
        result = _run_ask(
            engine, ["--deep", "hard question"], models=["qwen3.5:2b", "qwen3.5:4b"]
        )
        assert result.exit_code == 0, result.output
        assert "not granted" in result.output.lower()
        assert engine.generate.call_args.kwargs["model"] == "qwen3.5:4b"

    def test_json_receipt_records_the_decision(self) -> None:
        import json

        engine = _mock_engine()
        result = _run_ask(engine, ["--deep", "--json", "hard"], models=QWEN)
        assert result.exit_code == 0, result.output
        start = result.output.find("{")
        payload = json.loads(result.output[start:])
        receipt = payload["routing"]
        assert receipt["policy"] == "tiered"
        assert receipt["selected"] == "qwen3.5:9b"
        assert receipt["escalation_requested"] is True
        assert receipt["escalation_granted"] is True

    def test_json_receipt_records_a_refused_escalation(self) -> None:
        import json

        engine = _mock_engine()
        result = _run_ask(
            engine,
            ["--deep", "--json", "hard"],
            models=["qwen3.5:2b", "qwen3.5:4b"],
        )
        assert result.exit_code == 0, result.output
        start = result.output.find("{")
        payload = json.loads(result.output[start:])
        receipt = payload["routing"]
        assert receipt["escalation_requested"] is True
        assert receipt["escalation_granted"] is False
        assert "9b" in receipt["escalation_error"]

    def test_session_id_pins_when_one_policy_instance_spans_turns(self) -> None:
        """Stickiness is a property of a policy instance, not of the CLI.

        A one-shot ``jarvis ask`` makes one decision, so there is no second turn
        to pin; this covers the caller that does hold one instance (a multi-turn
        loop or a server that caches it)."""
        from openjarvis.learning.routing.router import build_routing_context
        from openjarvis.learning.routing.tiered_policy import TieredRouterPolicy

        policy = TieredRouterPolicy(
            QWEN, default_model="qwen3.5:4b", fast_lane_enabled=True
        )
        first = policy.decide(build_routing_context("hi", session_id="cli-1"))
        second = policy.decide(
            build_routing_context("prove the theorem", session_id="cli-1")
        )
        assert first.model == "qwen3.5:2b"
        assert second.model == "qwen3.5:2b"
        assert second.sticky is True

    def test_default_policy_with_learning_off_still_skips_routing(self) -> None:
        """Backward compatibility, end to end through the CLI."""
        engine = _mock_engine()
        result = _run_ask(
            engine,
            ["hi"],
            models=QWEN,
            configure=lambda cfg: setattr(
                cfg.learning.routing, "policy", "heuristic"
            ),
        )
        assert result.exit_code == 0, result.output
        # No routing: the configured default model is used.
        assert engine.generate.call_args.kwargs["model"] == "qwen3.5:4b"
