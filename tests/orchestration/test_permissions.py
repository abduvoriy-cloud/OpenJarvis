"""Permission enforcement tests for the orchestration boundary."""

from __future__ import annotations

import pytest

from openjarvis.orchestration.permissions import (
    PermissionEnforcer,
    required_capabilities_for_step,
)
from openjarvis.orchestration.planner import PlanStep
from openjarvis.security.capabilities import Capability, CapabilityPolicy


class BoomPolicy:
    def check(self, *args, **kwargs):
        raise RuntimeError("policy backend offline")


def _step(**kwargs):
    return PlanStep(index=1, goal="g", **kwargs)


def test_no_policy_is_inert():
    enforcer = PermissionEnforcer(None)
    assert enforcer.check(_step(agent="native_react")) is None
    assert enforcer.denials == []


def test_default_open_policy_allows():
    policy = CapabilityPolicy()
    assert PermissionEnforcer(policy).check(_step(agent="native_react")) is None


def test_default_deny_policy_blocks_dispatch():
    policy = CapabilityPolicy(default_deny=True)
    denial = PermissionEnforcer(policy).check(_step(agent="native_react"))
    assert denial is not None
    assert "tool:invoke" in denial


def test_explicit_specialist_denial_wins_even_when_the_orchestrator_is_open():
    """Delegation must never escalate to an agent the operator denied."""
    policy = CapabilityPolicy()
    policy.grant("native_react", "tool:invoke")
    policy.deny("native_react", "tool:invoke")
    enforcer = PermissionEnforcer(policy)
    denial = enforcer.check(_step(agent="native_react"))
    assert denial is not None
    assert "native_react" in denial


def test_orchestrator_without_the_capability_blocks_dispatch():
    policy = CapabilityPolicy(default_deny=True)
    policy.grant("native_react", Capability.TOOL_INVOKE.value)
    enforcer = PermissionEnforcer(policy, orchestration_agent="jarvis")
    # The specialist is allowed, but the orchestrator itself is not, so it may
    # not hand work out.
    denial = enforcer.check(_step(agent="native_react"))
    assert denial is not None
    assert "jarvis" in denial


def test_both_holders_granted_allows_dispatch():
    policy = CapabilityPolicy(default_deny=True)
    policy.grant("jarvis", Capability.TOOL_INVOKE.value)
    policy.grant("native_react", Capability.TOOL_INVOKE.value)
    enforcer = PermissionEnforcer(policy, orchestration_agent="jarvis")
    assert enforcer.check(_step(agent="native_react")) is None


def test_broken_policy_fails_closed():
    denial = PermissionEnforcer(BoomPolicy()).check(_step(agent="a"))
    assert denial is not None


def test_verify_steps_require_read_as_well_as_invoke():
    caps = required_capabilities_for_step(_step(kind="verify"))
    assert caps == (Capability.TOOL_INVOKE.value, Capability.FILE_READ.value)
    assert required_capabilities_for_step(_step(kind="general")) == (
        Capability.TOOL_INVOKE.value,
    )


def test_hard_denied_capability_blocks_even_with_an_open_policy():
    policy = CapabilityPolicy()
    policy.deny("native_react", Capability.SYSTEM_ADMIN.value)
    enforcer = PermissionEnforcer(policy, denied_capabilities=[Capability.SYSTEM_ADMIN.value])
    denial = enforcer.check(_step(agent="native_react"))
    assert denial is not None
    assert "system:admin" in denial
    assert enforcer.denials[0].capability == Capability.SYSTEM_ADMIN.value


def test_approval_callback_can_block_and_failure_denies():
    assert (
        PermissionEnforcer(None, approval_callback=lambda step: False).check(_step())
        is not None
    )
    assert PermissionEnforcer(None, approval_callback=lambda step: True).check(_step()) is None

    def boom(_step):
        raise RuntimeError("dialog closed")

    assert PermissionEnforcer(None, approval_callback=boom).check(_step()) is not None


def test_coordinator_enforces_a_configured_policy_by_default():
    from openjarvis.orchestration.coordinator import OrchestrationCoordinator

    class Engine:
        engine_id = "ollama"

        def list_models(self):
            return []

    policy = CapabilityPolicy(default_deny=True)
    coordinator = OrchestrationCoordinator(
        engine=Engine(), model="m", engine_key="ollama", capability_policy=policy
    )
    assert coordinator._permission_check is not None
    assert coordinator._permission_check(_step(agent="native_react")) is not None


def test_coordinator_without_a_policy_has_no_gate():
    from openjarvis.orchestration.coordinator import OrchestrationCoordinator

    class Engine:
        engine_id = "ollama"

        def list_models(self):
            return []

    assert (
        OrchestrationCoordinator(engine=Engine(), model="m", engine_key="ollama")._permission_check
        is None
    )
