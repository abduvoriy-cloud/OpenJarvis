"""Workflow loader — load workflows from TOML files."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from openjarvis.core.paths import get_config_dir
from openjarvis.workflow.graph import WorkflowGraph
from openjarvis.workflow.types import NodeType, WorkflowEdge, WorkflowNode

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib  # type: ignore[no-redef]


def load_workflow(path: str | Path) -> WorkflowGraph:
    """Load a workflow definition from a TOML file.

    Expected format:
    ```toml
    [workflow]
    name = "my_workflow"

    [[workflow.nodes]]
    id = "researcher"
    type = "agent"
    agent = "orchestrator"
    tools = ["web_search"]

    [[workflow.nodes]]
    id = "summarizer"
    type = "agent"
    agent = "simple"

    [[workflow.edges]]
    source = "researcher"
    target = "summarizer"
    ```
    """
    path = Path(path)
    with open(path, "rb") as fh:
        data = tomllib.load(fh)

    wf_data = data.get("workflow", {})
    name = wf_data.get("name", path.stem)

    graph = WorkflowGraph(name=name)

    for node_data in wf_data.get("nodes", []):
        node = _parse_node(node_data)
        graph.add_node(node)

    for edge_data in wf_data.get("edges", []):
        edge = WorkflowEdge(
            source=edge_data["source"],
            target=edge_data["target"],
            condition=edge_data.get("condition", ""),
        )
        graph.add_edge(edge)

    valid, msg = graph.validate()
    if not valid:
        raise ValueError(f"Invalid workflow in {path}: {msg}")

    return graph


def discover_workflows(directory: str | Path | None = None) -> Dict[str, WorkflowGraph]:
    """Load workflow TOML files from *directory*.

    The default is ``<OpenJarvis config dir>/workflows``. Discovery is shallow
    and deterministic: nested folders are not searched, and duplicate names or
    malformed definitions fail visibly instead of silently selecting a graph.
    A missing directory is an empty workflow library.
    """
    root = Path(directory) if directory is not None else get_config_dir() / "workflows"
    if not root.exists():
        return {}
    if not root.is_dir():
        raise ValueError(f"Workflow path is not a directory: {root}")

    workflows: Dict[str, WorkflowGraph] = {}
    for path in sorted(root.glob("*.toml")):
        graph = load_workflow(path)
        if graph.name in workflows:
            raise ValueError(f"Duplicate workflow name {graph.name!r} in {path.name}")
        workflows[graph.name] = graph
    return workflows


def _parse_node(data: Dict[str, Any]) -> WorkflowNode:
    """Parse a single node from TOML data."""
    node_type = NodeType(data.get("type", "agent"))
    return WorkflowNode(
        id=data["id"],
        node_type=node_type,
        agent=data.get("agent", ""),
        tools=data.get("tools", []),
        config=data.get("config", {}),
        condition_expr=data.get("condition_expr", data.get("condition", "")),
        max_iterations=data.get("max_iterations", 10),
        transform_expr=data.get("transform_expr", data.get("transform", "")),
    )


__all__ = ["discover_workflows", "load_workflow"]
