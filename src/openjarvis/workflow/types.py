"""Workflow type definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List

from openjarvis.core.types import VerificationStatus


class NodeType(str, Enum):
    AGENT = "agent"
    TOOL = "tool"
    CONDITION = "condition"
    PARALLEL = "parallel"
    LOOP = "loop"
    TRANSFORM = "transform"


@dataclass(slots=True)
class WorkflowNode:
    id: str
    node_type: NodeType
    agent: str = ""
    tools: List[str] = field(default_factory=list)
    config: Dict[str, Any] = field(default_factory=dict)
    # For condition nodes
    condition_expr: str = ""
    # For loop nodes
    max_iterations: int = 10
    # For transform nodes
    transform_expr: str = ""


@dataclass(slots=True)
class WorkflowEdge:
    source: str
    target: str
    condition: str = ""  # optional condition for conditional routing


@dataclass(slots=True)
class WorkflowToolResult:
    tool_name: str
    success: bool
    verification_status: VerificationStatus = VerificationStatus.NOT_VERIFIED
    verifier: str = ""
    evidence: Dict[str, bool] = field(default_factory=dict)


@dataclass(slots=True)
class WorkflowStepResult:
    node_id: str
    success: bool = True
    output: str = ""
    duration_seconds: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)
    verification_status: VerificationStatus = VerificationStatus.NOT_VERIFIED
    tool_results: List[WorkflowToolResult] = field(default_factory=list)
    #: True when a dependency failed, so this node was never attempted.
    #: Distinguishing blocked from failed keeps a partial pipeline honest: the
    #: node produced no work, and its own configuration was never at fault.
    blocked: bool = False
    #: Why the node failed or was blocked, without folding it into ``output``.
    error: str = ""
    #: Attempts actually made, when the node opted into retries.
    attempts: int = 0
    #: True when the run was cancelled before this node could be attempted.
    cancelled: bool = False


@dataclass(slots=True)
class WorkflowResult:
    workflow_name: str = ""
    success: bool = True
    steps: List[WorkflowStepResult] = field(default_factory=list)
    final_output: str = ""
    total_duration_seconds: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)
    verification_status: VerificationStatus = VerificationStatus.NOT_VERIFIED
    #: Nodes that were never attempted because a dependency failed.
    blocked_nodes: List[str] = field(default_factory=list)
    #: Human-readable reasons for blocked or failed nodes, in pipeline order.
    needs_attention: List[str] = field(default_factory=list)
    #: Identity of this run. Blocked-node receipts carry it as
    #: ``parent_task_id``, so missing work joins the run that skipped it.
    task_id: str = ""


__all__ = [
    "NodeType",
    "WorkflowEdge",
    "WorkflowNode",
    "WorkflowResult",
    "WorkflowStepResult",
    "WorkflowToolResult",
]
