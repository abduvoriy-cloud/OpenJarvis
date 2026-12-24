"""Permission enforcement at the orchestration boundary.

The tool executor already checks every individual tool call.  Orchestration adds
a second, coarser gate that the executor cannot provide: *may this delegated step
run at all?*

Two failures this prevents:

* a plan step routed to a specialist that has no ``tool:invoke`` capability
  still running and burning tokens before the first tool call is denied;
* an operator denying ``system:admin`` (or any capability) for an agent and the
  coordinator cheerfully dispatching work to it anyway.

This module is additive: it can only ever deny more than the executor, never
grant more.  With no policy configured (the default in a personal install), the
check is inert.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

from openjarvis.security.capabilities import Capability

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PermissionDenial:
    """A step that orchestration refused to dispatch."""

    step_index: int
    agent: str
    capability: str
    reason: str


def required_capabilities_for_step(step: Any) -> tuple[str, ...]:
    """Capabilities a step needs before it can be dispatched.

    ``verify`` steps inspect state, so they need the read side; every other
    kind may need to act, so ``tool:invoke`` is required.  ``system:admin`` is
    never *required* by orchestration -- it is only ever checked if the operator
    explicitly denies it.
    """
    kind = getattr(step, "kind", "general")
    if kind == "verify":
        return (Capability.TOOL_INVOKE.value, Capability.FILE_READ.value)
    return (Capability.TOOL_INVOKE.value,)


class PermissionEnforcer:
    """Turn a :class:`CapabilityPolicy` into a coordinator ``permission_check``."""

    def __init__(
        self,
        policy: Any = None,
        *,
        orchestration_agent: str = "jarvis",
        denied_capabilities: Iterable[str] = (),
        approval_callback: Optional[Callable[[Any], bool]] = None,
    ) -> None:
        self._policy = policy
        self._orchestration_agent = orchestration_agent
        self._hard_denied = tuple(str(item) for item in denied_capabilities)
        self._approval_callback = approval_callback
        self.denials: list[PermissionDenial] = []

    def _policy_allows(self, agent_id: str, capability: str, resource: str = "") -> bool:
        if self._policy is None:
            return True
        try:
            return bool(self._policy.check(agent_id, capability, resource))
        except Exception:  # noqa: BLE001 - a broken policy must deny, not open
            logger.warning(
                "Capability policy raised for %s/%s; denying", agent_id, capability,
                exc_info=True,
            )
            return False

    def check(self, step: Any) -> Optional[str]:
        """Return a denial reason for *step*, or ``None`` to allow it."""
        agent = getattr(step, "agent", "") or ""
        index = getattr(step, "index", 0)

        for capability in self._hard_denied:
            if not self._policy_allows(agent, capability, ""):
                reason = f"{agent or 'agent'} lacks {capability}"
                self.denials.append(
                    PermissionDenial(index, agent, capability, reason)
                )
                return reason

        for capability in required_capabilities_for_step(step):
            # Both the orchestrator handing work out AND the specialist doing it
            # must hold the capability. Checking only the orchestrator would let
            # a step escalate to an agent the operator explicitly denied.
            for holder in (self._orchestration_agent, agent):
                if self._policy_allows(holder, capability, ""):
                    continue
                reason = f"{holder or 'agent'} lacks {capability}"
                self.denials.append(
                    PermissionDenial(index, agent, capability, reason)
                )
                return reason

        if self._approval_callback is not None:
            try:
                approved = self._approval_callback(step)
            except Exception:  # noqa: BLE001 - an approval failure must deny
                logger.warning("Approval callback raised; denying step", exc_info=True)
                approved = False
            if not approved:
                reason = "requires interactive approval that was not granted"
                self.denials.append(
                    PermissionDenial(index, agent, "approval", reason)
                )
                return reason
        return None

    def __call__(self, step: Any) -> Optional[str]:
        return self.check(step)


__all__ = ["PermissionDenial", "PermissionEnforcer", "required_capabilities_for_step"]
