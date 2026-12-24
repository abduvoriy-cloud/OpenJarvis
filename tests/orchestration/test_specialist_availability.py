"""The planner must only be offered specialists that can actually run here.

Measured live: the planner named ``minions`` for "According to my saved notes,
which drink do I prefer?", the step failed with
``ModuleNotFoundError: No module named 'anthropic'``, and only a recovery
reassignment answered the question. The registry is a list of everything that
*can be constructed*, not a list of what is *usable for a delegated step*, and
the planner was reading the first as if it were the second.
"""

from __future__ import annotations

import pytest

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.registry import AgentRegistry
from openjarvis.orchestration import coordinator as coordinator_module
from openjarvis.orchestration.coordinator import OrchestrationCoordinator


class _Engine:
    engine_id = "test"

    def list_models(self):
        return ["qwen3.5:2b"]


@pytest.fixture(autouse=True)
def _real_agents():
    """The real agents must be registered: this is a discovery test."""
    import openjarvis.agents  # noqa: F401  # trigger registration


@pytest.fixture(autouse=True)
def _local_only_models(monkeypatch):
    from openjarvis.orchestration.capabilities import ModelCapabilities

    monkeypatch.setattr(
        coordinator_module,
        "available_models",
        lambda engine, engine_key="": [
            ModelCapabilities(
                model_id="qwen3.5:2b",
                engine_key="test",
                local=True,
                parameter_count_b=2.0,
                context_length=131072,
                supports_tools=True,
                source="test",
            )
        ],
    )


def _coordinator() -> OrchestrationCoordinator:
    return OrchestrationCoordinator(engine=_Engine(), model="qwen3.5:2b", engine_key="test")


def _register(key, *, delegable=None, run=None):
    @AgentRegistry.register(key)
    class _Specialist(BaseAgent):
        agent_id = key

        def run(self, input, context=None, **kwargs):
            return (run or (lambda text: AgentResult(content="ok")))(input)

    if delegable is not None:
        _Specialist.is_delegable = classmethod(delegable)
    return _Specialist


def _always_yes(cls):
    return True, ""


def _always_no(cls):
    return False, "needs a cloud provider this host does not have"


def test_an_available_agent_is_offered():
    _register("deleg_yes", delegable=_always_yes)
    assert "deleg_yes" in _coordinator().specialist_keys()


def test_an_unavailable_agent_is_withheld_with_its_reason():
    _register("deleg_no", delegable=_always_no)
    coord = _coordinator()

    assert "deleg_no" not in coord.specialist_keys()
    assert coord.unavailable_specialists()["deleg_no"].startswith("needs a cloud")


def test_a_raising_probe_is_treated_as_unavailable():
    """A probe that cannot answer must not promise the user the step."""

    def explode(cls):
        raise RuntimeError("probe broke")

    _register("deleg_boom", delegable=explode)
    coord = _coordinator()

    assert "deleg_boom" not in coord.specialist_keys()
    assert "probe broke" in coord.unavailable_specialists()["deleg_boom"]


def test_an_agent_without_the_hook_is_still_offered():
    """Third-party agents that predate the hook keep working unchanged."""
    _register("deleg_legacy")
    assert "deleg_legacy" in _coordinator().specialist_keys()


def test_a_non_boolean_return_is_read_as_availability():
    _register("deleg_truthy", delegable=lambda cls: True)
    assert "deleg_truthy" in _coordinator().specialist_keys()


def test_the_planner_is_only_shown_available_agents():
    """The whole point: the name goes into a user-visible plan."""
    _register("deleg_shown", delegable=_always_yes)
    _register("deleg_hidden", delegable=_always_no)

    seen = {}

    class _Planner:
        def plan(self, goal, **kwargs):
            from openjarvis.orchestration.planner import Plan

            seen.update(kwargs)
            return Plan.single(goal, source="fallback")

    coord = _coordinator()
    coord._planner = _Planner()
    coord.run("do something")

    offered = seen["available_agents"]
    assert "deleg_shown" in offered
    assert "deleg_hidden" not in offered


def test_the_withheld_list_reaches_the_run_record():
    _register("deleg_recorded", delegable=_always_no)

    class _Planner:
        def plan(self, goal, **kwargs):
            from openjarvis.orchestration.planner import Plan

            return Plan.single(goal, source="fallback")

    coord = _coordinator()
    coord._planner = _Planner()
    result = coord.run("do something")

    assert "deleg_recorded" in result.unavailable_agents
    assert result.to_dict()["unavailable_agents"]["deleg_recorded"]


def test_the_default_agent_stays_a_specialist_that_can_answer():
    _register("native_react", delegable=_always_yes)
    coord = _coordinator()
    assert coord._default_specialist() == "native_react"


def test_the_default_never_falls_on_a_withheld_agent():
    """The preferred name is only a preference; availability wins."""
    _register("native_react", delegable=_always_no)
    _register("simple", delegable=_always_yes)

    coord = _coordinator()

    assert coord._default_specialist() == "simple"


def test_the_hybrid_bench_paradigms_are_not_advertised():
    """They need a cloud SDK and bench-shaped metadata, not a user goal.

    The registry is cleared between tests, so the declaration is asserted
    directly rather than through (re)registration.
    """
    from openjarvis.agents.hybrid._base import LocalCloudAgent

    available, reason = LocalCloudAgent.is_delegable()
    assert available is False
    assert "cloud" in reason


def test_the_hybrid_parity_agents_share_the_declaration():
    from openjarvis.agents.hybrid.minions import MinionsAgent

    available, reason = MinionsAgent.is_delegable()
    assert available is False
    assert "cloud" in reason


def test_an_external_cli_agent_reports_the_missing_binary(monkeypatch):
    """`opencode` must not be offered when its binary is absent."""
    import shutil

    from openjarvis.agents import opencode as opencode_module

    monkeypatch.setattr(shutil, "which", lambda name: None)
    available, reason = opencode_module.OpenCodeAgent.is_delegable()
    assert available is False
    assert "opencode" in reason
