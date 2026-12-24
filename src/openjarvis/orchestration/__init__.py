"""JARVIS orchestration: capability metadata, routing, planning, coordination.

The public entry points are:

* :func:`openjarvis.orchestration.capabilities.describe` -- evidence-backed
  model capabilities (never guessed).
* :class:`openjarvis.orchestration.router.ModelRouter` -- pick a model for a
  task, with reasons and rejections.
* :class:`openjarvis.orchestration.planner.TaskPlanner` -- validate a plan
  before it drives execution.
* :class:`openjarvis.orchestration.coordinator.OrchestrationCoordinator` --
  plan, dispatch, verify, recover, synthesise.
* :class:`openjarvis.orchestration.computer_tasks.ComputerTaskOrchestrator` --
  one permission-aware, verifiable layer over existing workspace, browser,
  screen, application-context and desktop tools (Mission 9.0).
"""

from __future__ import annotations

from openjarvis.orchestration.capabilities import (
    ModelCapabilities,
    available_models,
    describe,
)
from openjarvis.orchestration.consistency import SynthesisCheck, check_synthesis
from openjarvis.orchestration.computer_routing import (
    ALL_FAMILIES,
    CAPABILITY_ROUTES,
    CapabilityAvailability,
    CapabilityRoute,
    CapabilityRouter,
)
from openjarvis.orchestration.computer_tasks import (
    TERMINAL_TASK_STATES,
    VALID_TRANSITIONS,
    CompletionReport,
    ComputerTaskOrchestrator,
    ComputerTaskPlan,
    ComputerTaskPlanner,
    ComputerTaskResult,
    ComputerTaskState,
    ComputerTaskStep,
    ComputerTaskStepResult,
    StateTransition,
    TaskLifecycleState,
    run_computer_task,
)
from openjarvis.orchestration.coordinator import (
    OrchestrationCoordinator,
    OrchestrationResult,
    StepOutcome,
)
from openjarvis.orchestration.planner import Plan, PlanStep, TaskPlanner
from openjarvis.orchestration.router import ModelRouter, RoutingDecision, TaskRequirements
from openjarvis.orchestration.summary import summarise_orchestration

__all__ = [
    "ALL_FAMILIES",
    "CAPABILITY_ROUTES",
    "TERMINAL_TASK_STATES",
    "VALID_TRANSITIONS",
    "CapabilityAvailability",
    "CapabilityRoute",
    "CapabilityRouter",
    "CompletionReport",
    "ComputerTaskOrchestrator",
    "ComputerTaskPlan",
    "ComputerTaskPlanner",
    "ComputerTaskResult",
    "ComputerTaskState",
    "ComputerTaskStep",
    "ComputerTaskStepResult",
    "ModelCapabilities",
    "ModelRouter",
    "OrchestrationCoordinator",
    "OrchestrationResult",
    "Plan",
    "PlanStep",
    "RoutingDecision",
    "StateTransition",
    "StepOutcome",
    "SynthesisCheck",
    "TaskLifecycleState",
    "TaskPlanner",
    "TaskRequirements",
    "available_models",
    "check_synthesis",
    "describe",
    "run_computer_task",
    "summarise_orchestration",
]
