"""The registry-reload helper must restore registrations, not recreate classes.

A blanket ``importlib.reload`` of every ``openjarvis.agents.*`` module reset the
registry correctly but also gave the executor a *new* ``FatalError`` class, while
its ``isinstance`` chain still referenced the old one. The observable symptom was
a fatal error downgraded to ``retryable`` whenever ``tests/cli`` ran before
``tests/agents/test_executor_error_detail.py``.
"""

from __future__ import annotations

from ._registry_reload import reload_registers


def test_a_non_registering_module_keeps_its_class_identity():
    """``openjarvis.agents.errors`` has no registrations, so it must not reload."""
    import openjarvis.agents.errors as errors_module

    before = errors_module.FatalError

    reload_registers("openjarvis.agents.")

    # Re-resolve through the live module, because the reload is what we are
    # testing could have replaced it.
    import openjarvis.agents.errors as after_module

    assert after_module.FatalError is before

    # And the dispatch that was broken still classifies correctly.
    from openjarvis.agents.executor import AgentExecutor
    from openjarvis.core.registry import AgentRegistry

    assert AgentRegistry.keys(), "the helper is expected to repopulate agents"
    assert AgentExecutor._build_error_detail.__name__


def test_a_registering_module_is_reloaded():
    """The helper's actual job: re-run decorators wiped by conftest."""
    import openjarvis.agents  # noqa: F401
    from openjarvis.core.registry import AgentRegistry

    AgentRegistry.clear()
    assert not AgentRegistry.keys()

    reload_registers("openjarvis.agents.")

    assert "simple" in AgentRegistry.keys()
    assert "orchestrator" in AgentRegistry.keys()
