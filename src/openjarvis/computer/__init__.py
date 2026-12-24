"""Mission 15 Project Sight: grounded computer observation and control.

This package is an additive layer over OpenJarvis' existing desktop backend,
safe-interaction rules, built-in verifiers, task/context engines and
``jarvis computer`` CLI.  It never captures continuously, never persists
screenshots, never bypasses confirmation and never treats a screenshot as
proof.
"""

from openjarvis.computer.engine import ComputerEngine
from openjarvis.computer.integrations import (
    MISSION11_DESKTOP_TOOL_MAP,
    adapt_task_service_plan,
    mission11_task_to_plan,
    receipt_evidence_ref,
    record_verified_completion,
)
from openjarvis.computer.models import (
    ActionRecord,
    ActionStatus,
    Approval,
    ComputerAccessDisabled,
    ComputerError,
    ComputerPlan,
    ComputerPlanError,
    ComputerStateError,
    PlanStatus,
    PlanStep,
    Receipt,
    SafetyLevel,
)
from openjarvis.computer.observer import DesktopObserver, receipt_summary
from openjarvis.computer.planner import ComputerPlanner
from openjarvis.computer.safety import (
    ALLOWED_APPS,
    ALLOWED_KEYS,
    SafetyDecision,
    classify_step,
)
from openjarvis.computer.store import ComputerStore, format_plan, format_receipt

__all__ = [
    "ALLOWED_APPS",
    "ALLOWED_KEYS",
    "ActionRecord",
    "ActionStatus",
    "Approval",
    "ComputerAccessDisabled",
    "ComputerEngine",
    "ComputerError",
    "ComputerPlan",
    "ComputerPlanError",
    "ComputerPlanner",
    "ComputerStateError",
    "ComputerStore",
    "DesktopObserver",
    "MISSION11_DESKTOP_TOOL_MAP",
    "PlanStatus",
    "PlanStep",
    "Receipt",
    "SafetyDecision",
    "SafetyLevel",
    "adapt_task_service_plan",
    "classify_step",
    "format_plan",
    "format_receipt",
    "mission11_task_to_plan",
    "receipt_evidence_ref",
    "receipt_summary",
    "record_verified_completion",
]
