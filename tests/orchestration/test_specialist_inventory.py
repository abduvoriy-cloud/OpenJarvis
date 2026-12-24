"""Phase 5 J: the specialist set comes from the registry and tells the truth.

The coordinator does not keep a private list of specialists. ``specialist_keys``
walks ``AgentRegistry`` and asks each class whether it can serve an orchestrated
step *here*. That design is only safe if two things hold, and both are checked
below:

* a name offered to the planner resolves to exactly one capability - not an
  alias of another specialist, and not the coordinator itself;
* an agent that is withheld says why, and an agent that would fail on a missing
  optional dependency is withheld rather than promised.

No agent is added here. The point of this file is that a responsibility must
already be implemented by an existing component to be offered.
"""

from __future__ import annotations

import importlib.util

from openjarvis.agents.tool_resolver import ensure_registries_populated  # noqa: F401
from openjarvis.core.registry import AgentRegistry
from openjarvis.orchestration.coordinator import (
    OrchestrationCoordinator,
    _NON_DELEGABLE_AGENTS,
)
from tests.cli._registry_reload import reload_registers

#: Agents implemented in-process with no optional SDK or external CLI. If one of
#: these disappears from the offered set, the assistant lost a capability it can
#: actually exercise, and the plan will silently route around it.
_CORE_SPECIALISTS = {
    "simple",
    "native_react",
    "native_openhands",
    "operative",
    "deep_research",
    "morning_digest",
}


def _coordinator() -> OrchestrationCoordinator:
    """A coordinator with just enough state to answer discovery questions."""
    reload_registers("openjarvis.agents.")
    coord = OrchestrationCoordinator.__new__(OrchestrationCoordinator)
    coord._self_agent_key = "jarvis"
    return coord


def _register_alias() -> None:
    """Recreate the backward-compatible alias a fresh process would have.

    ``openjarvis.agents.__init__`` maps ``react`` to ``native_react`` on first
    import. The per-test registry wipe removes it, and a module reload does not
    re-run package-level code, so the alias is recreated here to test how the
    coordinator handles it.
    """
    if AgentRegistry.contains("native_react") and not AgentRegistry.contains("react"):
        AgentRegistry.register_value("react", AgentRegistry.get("native_react"))


def test_offered_specialists_are_unique_registered_responsibilities():
    coord = _coordinator()
    _register_alias()

    keys = coord.specialist_keys()

    assert keys, "a coordinator with no specialist could not plan anything"
    assert len(keys) == len(set(keys))
    assert coord._self_agent_key not in keys
    identities = set()
    for key in keys:
        assert AgentRegistry.contains(key), key
        identity = id(AgentRegistry.get(key))
        assert identity not in identities, f"{key} duplicates another specialist"
        identities.add(identity)


def test_the_react_alias_is_not_offered_twice():
    """Two names for one class is not two capabilities."""
    coord = _coordinator()
    _register_alias()
    assert "react" in AgentRegistry.keys()

    keys = coord.specialist_keys()

    assert "native_react" in keys
    assert "react" not in keys


def test_every_withheld_agent_names_a_reason():
    """A missing capability must be diagnosable, never silently dropped."""
    coord = _coordinator()
    offered = set(coord.specialist_keys())
    unavailable = coord.unavailable_specialists()
    offered_classes = {
        id(AgentRegistry.get(key)) for key in offered if AgentRegistry.contains(key)
    }

    for key in AgentRegistry.keys():
        if key in offered or key == coord._self_agent_key:
            continue
        if key in _NON_DELEGABLE_AGENTS:
            continue
        if AgentRegistry.contains(key) and id(AgentRegistry.get(key)) in offered_classes:
            continue  # an alias of an offered specialist
        assert unavailable.get(key, "").strip(), f"{key} was withheld without a reason"


def test_the_core_in_process_specialists_are_offered():
    keys = set(_coordinator().specialist_keys())
    missing = _CORE_SPECIALISTS - keys
    assert not missing, f"core specialists withheld: {sorted(missing)}"


def test_an_agent_that_needs_a_missing_optional_sdk_is_withheld():
    """``openhands`` imports its SDK inside ``run``; offering it would fail late."""
    coord = _coordinator()
    key = "openhands"
    if not AgentRegistry.contains(key):
        return
    sdk_present = False
    try:
        sdk_present = importlib.util.find_spec("openhands.sdk") is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        sdk_present = False

    if sdk_present:
        assert key in coord.specialist_keys()
    else:
        assert key not in coord.specialist_keys()
        assert "openhands-sdk" in coord.unavailable_specialists()[key]


def test_the_default_specialist_is_always_offered():
    coord = _coordinator()
    keys = coord.specialist_keys()
    if not keys:
        return
    assert coord._default_specialist() in keys


def test_the_specialist_set_is_derived_not_hand_listed():
    """Adding a delegable agent to the registry must be enough."""
    from openjarvis.agents._stubs import AgentContext, AgentResult, BaseAgent

    coord = _coordinator()

    @AgentRegistry.register("phase5_probe")
    class _Probe(BaseAgent):
        agent_id = "phase5_probe"

        def run(self, input, context: AgentContext | None = None, **kwargs):
            return AgentResult(content="ok")

    assert "phase5_probe" in coord.specialist_keys()
    assert "phase5_probe" not in coord.unavailable_specialists()
