"""Live orchestration checks against the real local engine.

Run with::

    pytest tests/integration/test_orchestration_live.py -m live -q

Skipped automatically when no local engine or no chat model is available.
Nothing here talks to a cloud provider.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

_MODEL = "qwen3.5:2b"


def _engine():
    import importlib

    from openjarvis.core.config import load_config
    from openjarvis.core.registry import EngineRegistry
    from openjarvis.engine._discovery import get_engine

    # tests/conftest.py clears EngineRegistry before every test, so re-run the
    # engine's registration decorator the way a fresh process would.
    import openjarvis.engine.ollama as ollama_module

    if not EngineRegistry.contains("ollama"):
        importlib.reload(ollama_module)

    config = load_config()
    resolved = get_engine(config, "ollama")
    if resolved is None:
        pytest.skip("ollama is not reachable")
    engine_key, engine = resolved
    if engine_key != "ollama" or not engine.health():
        pytest.skip("ollama is not reachable")
    if _MODEL not in engine.list_models():
        pytest.skip(f"{_MODEL} is not installed")
    return engine


def _ensure_agents():
    """Re-register at least one specialist after the conftest registry wipe."""
    import importlib

    from openjarvis.core.registry import AgentRegistry

    import openjarvis.agents.simple as simple_module

    try:
        importlib.reload(simple_module)
    except ValueError:
        # 'simple' is already registered in this process; nothing to repair.
        pass
    assert AgentRegistry.keys(), "no agents registered"


def test_real_capabilities_come_from_the_running_engine():
    engine = _engine()
    from openjarvis.orchestration.capabilities import clear_cache, describe

    clear_cache()
    described = describe(_MODEL, engine_key="ollama", engine=engine)
    assert described.source == "ollama:/api/show"
    assert described.local is True
    assert described.context_length and described.context_length > 0
    assert described.supports_tools is True  # real evidence for a tool-calling chat model
    assert described.to_dict()["engine"] == "ollama"


def test_router_picks_the_installed_model_for_a_real_task():
    engine = _engine()
    from openjarvis.orchestration.capabilities import available_models
    from openjarvis.orchestration.router import ModelRouter, TaskRequirements

    candidates = available_models(engine, "ollama")
    assert candidates, "engine listed no models"
    decision = ModelRouter().route(
        TaskRequirements(needs_tools=True, min_context=8192, prefer="speed"),
        candidates,
    )
    assert decision.ok, decision.reasons
    assert decision.model_id == _MODEL
    assert decision.to_dict()["rejected"] is not None


def test_coordinator_runs_a_real_goal_end_to_end():
    engine = _engine()
    _ensure_agents()
    from openjarvis.orchestration.coordinator import OrchestrationCoordinator

    coordinator = OrchestrationCoordinator(
        engine=engine,
        model=_MODEL,
        engine_key="ollama",
        tools=[],
        max_steps=2,
    )
    result = coordinator.run("In one short sentence, explain what a for loop does.")
    assert result.plan.steps, "planner returned no steps"
    assert result.answer.strip(), "coordinator produced no answer"
    assert result.steps, "no step was executed"
    first = result.steps[0]
    assert first.content.strip()
    assert first.routing is not None
    assert first.routing["engine"] == "ollama"
    assert first.error == ""


def test_jarvis_agent_answers_through_the_real_pipeline():
    engine = _engine()
    _ensure_agents()
    from openjarvis.agents.jarvis import JarvisAgent

    agent = JarvisAgent(engine, _MODEL, tools=[], max_steps=1)
    result = agent.run("Reply with exactly: pipeline ok")
    assert result.content.strip()
    metadata = result.metadata.get("orchestration", {})
    assert metadata.get("degraded") is not True
    assert metadata.get("plan", {}).get("steps")
