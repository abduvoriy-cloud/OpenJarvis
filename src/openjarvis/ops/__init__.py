"""Mission 13 JARVIS Autonomous Operations Center.

A local, deterministic, read-only-by-default coordination layer above the
existing Mission 11 verified-task system, Mission 12 context/project
intelligence and Mission 16 memory trust/lifecycle.  It adds no parallel
approval system, no auto-execution, no paid/cloud dependency and no LLM calls
for monitoring, blockers, briefings or status refreshes.
"""

from openjarvis.ops.briefing import build_daily_briefing
from openjarvis.ops.monitor import (
    BlockerFinding,
    CONFIRMED_BLOCKER,
    INFO_WARNING,
    POSSIBLE_RISK,
    STATUS_BLOCKED,
    STATUS_HEALTHY,
    STATUS_NEEDS_ATTENTION,
    STATUS_STALE,
    STATUS_UNKNOWN,
    classify_project_status,
    detect_project_blockers,
)
from openjarvis.ops.schedule import (
    DEFAULT_BRIEFING_CRON,
    OPS_BRIEFING_KIND,
    OpsScheduleError,
    OpsScheduleManager,
    execute_scheduled_briefing,
)
from openjarvis.ops.service import OperationsCenter

__all__ = [
    "BlockerFinding",
    "CONFIRMED_BLOCKER",
    "DEFAULT_BRIEFING_CRON",
    "INFO_WARNING",
    "OPS_BRIEFING_KIND",
    "OperationsCenter",
    "OpsScheduleError",
    "OpsScheduleManager",
    "POSSIBLE_RISK",
    "STATUS_BLOCKED",
    "STATUS_HEALTHY",
    "STATUS_NEEDS_ATTENTION",
    "STATUS_STALE",
    "STATUS_UNKNOWN",
    "build_daily_briefing",
    "classify_project_status",
    "detect_project_blockers",
    "execute_scheduled_briefing",
]
