"""MCP tools for knowledge graph operations."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult, VerificationResult, VerificationStatus
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._stubs import BaseTool, ToolSpec


def _read_only_graph(db_path: Any) -> Optional[sqlite3.Connection]:
    """Open the knowledge graph read-only, or ``None`` when not possible.

    A verifier must not create the database or any tables: if the file is gone
    the write did not survive, and that is a failure, not an invitation to
    recreate it.
    """
    if not isinstance(db_path, (str, Path)) or not str(db_path):
        return None
    try:
        uri = Path(db_path).resolve().as_uri() + "?mode=ro"
        return sqlite3.connect(uri, uri=True)
    except (sqlite3.Error, OSError, ValueError):
        return None


@ToolRegistry.register("kg_add_entity")
class KGAddEntityTool(BaseTool):
    """Add an entity to the knowledge graph."""

    tool_id = "kg_add_entity"

    def __init__(self, backend: Optional[Any] = None) -> None:
        self._backend = backend

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="kg_add_entity",
            description="Add an entity to the knowledge graph.",
            parameters={
                "type": "object",
                "properties": {
                    "entity_id": {
                        "type": "string",
                        "description": "Unique entity ID.",
                    },
                    "entity_type": {
                        "type": "string",
                        "description": (
                            "Entity type (e.g., 'concept', 'tool', 'user')."
                        ),
                    },
                    "name": {
                        "type": "string",
                        "description": "Entity name.",
                    },
                    "properties": {
                        "type": "object",
                        "description": ("Additional properties."),
                    },
                },
                "required": ["entity_id", "entity_type", "name"],
            },
            category="knowledge_graph",
            required_capabilities=["memory:write"],
        )

    def execute(self, **params: Any) -> ToolResult:
        if not self._backend or not hasattr(
            self._backend,
            "add_entity",
        ):
            return ToolResult(
                tool_name="kg_add_entity",
                content="No knowledge graph backend available.",
                success=False,
            )
        from openjarvis.tools.storage.knowledge_graph import Entity

        entity = Entity(
            entity_id=params["entity_id"],
            entity_type=params["entity_type"],
            name=params["name"],
            properties=params.get("properties", {}),
        )
        self._backend.add_entity(entity)
        name = params["name"]
        return ToolResult(
            tool_name="kg_add_entity",
            content=f"Entity '{name}' added.",
            success=True,
            metadata={
                "_verification_entity": {
                    "entity_id": entity.entity_id,
                    "entity_type": entity.entity_type,
                    "name": entity.name,
                    # Stored form: comparing it avoids JSON round-trip drift
                    # (tuple -> list, int keys -> str) producing false failures.
                    "properties_json": json.dumps(entity.properties),
                }
            },
        )

    def verify(
        self,
        params: dict[str, Any],
        result: ToolResult,
    ) -> Optional[VerificationResult]:
        """Re-read the entity from the graph with a separate read-only handle."""
        expected = result.metadata.get("_verification_entity")
        if not isinstance(expected, dict):
            return None
        matched = False
        conn = _read_only_graph(getattr(self._backend, "_db_path", None))
        if conn is not None:
            try:
                row = conn.execute(
                    "SELECT entity_type, name, properties FROM entities"
                    " WHERE entity_id = ?",
                    (str(expected.get("entity_id")),),
                ).fetchone()
                if row is not None:
                    matched = (
                        row[0] == expected.get("entity_type")
                        and row[1] == expected.get("name")
                        and (row[2] or "") == expected.get("properties_json")
                    )
            except (sqlite3.Error, ValueError, TypeError):
                matched = False
            finally:
                conn.close()

        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="kg_add_entity.read_back",
            evidence={"state_read_back_matched": matched},
        )


@ToolRegistry.register("kg_add_relation")
class KGAddRelationTool(BaseTool):
    """Add a relation between two entities in the knowledge graph."""

    tool_id = "kg_add_relation"

    def __init__(self, backend: Optional[Any] = None) -> None:
        self._backend = backend

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="kg_add_relation",
            description="Add a relation between two entities in the knowledge graph.",
            parameters={
                "type": "object",
                "properties": {
                    "source_id": {
                        "type": "string",
                        "description": "Source entity ID.",
                    },
                    "target_id": {
                        "type": "string",
                        "description": "Target entity ID.",
                    },
                    "relation_type": {
                        "type": "string",
                        "description": ("Relation type (e.g., 'used', 'depends_on')."),
                    },
                    "weight": {
                        "type": "number",
                        "description": ("Relation weight (default 1.0)."),
                    },
                },
                "required": ["source_id", "target_id", "relation_type"],
            },
            category="knowledge_graph",
            required_capabilities=["memory:write"],
        )

    def execute(self, **params: Any) -> ToolResult:
        if not self._backend or not hasattr(
            self._backend,
            "add_relation",
        ):
            return ToolResult(
                tool_name="kg_add_relation",
                content="No knowledge graph backend available.",
                success=False,
            )
        from openjarvis.tools.storage.knowledge_graph import Relation

        relation = Relation(
            source_id=params["source_id"],
            target_id=params["target_id"],
            relation_type=params["relation_type"],
            weight=params.get("weight", 1.0),
        )
        # A duplicate insert is legal (no unique constraint), so existence
        # alone cannot prove this call wrote anything. Count identical edges
        # first and require the durable count to grow by at least one.
        try:
            pattern = self._backend.query_pattern(
                relation_type=relation.relation_type,
                limit=1_000_000,
            )
            before = sum(
                1
                for existing in pattern.relations
                if existing.source_id == relation.source_id
                and existing.target_id == relation.target_id
                and existing.relation_type == relation.relation_type
                and float(existing.weight) == float(relation.weight)
            )
        except Exception:  # noqa: BLE001 - verification stays optional
            before = None

        self._backend.add_relation(relation)
        rtype = params["relation_type"]
        return ToolResult(
            tool_name="kg_add_relation",
            content=f"Relation '{rtype}' added.",
            success=True,
            metadata={
                "_verification_relation": {
                    "source_id": relation.source_id,
                    "target_id": relation.target_id,
                    "relation_type": relation.relation_type,
                    "weight": float(relation.weight),
                    "before": before,
                }
            },
        )

    def verify(
        self,
        params: dict[str, Any],
        result: ToolResult,
    ) -> Optional[VerificationResult]:
        """Count matching edges again on a fresh read-only handle."""
        expected = result.metadata.get("_verification_relation")
        if not isinstance(expected, dict) or expected.get("before") is None:
            return None
        matched = False
        conn = _read_only_graph(getattr(self._backend, "_db_path", None))
        if conn is not None:
            try:
                (count,) = conn.execute(
                    "SELECT COUNT(*) FROM relations"
                    " WHERE source_id = ? AND target_id = ?"
                    " AND relation_type = ? AND weight = ?",
                    (
                        str(expected.get("source_id")),
                        str(expected.get("target_id")),
                        str(expected.get("relation_type")),
                        float(expected.get("weight")),
                    ),
                ).fetchone()
                matched = count > int(expected["before"])
            except (sqlite3.Error, ValueError, TypeError):
                matched = False
            finally:
                conn.close()

        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier="kg_add_relation.read_back",
            evidence={"state_read_back_matched": matched},
        )


@ToolRegistry.register("kg_query")
class KGQueryTool(BaseTool):
    """Query the knowledge graph by entity/relation type patterns."""

    tool_id = "kg_query"

    def __init__(self, backend: Optional[Any] = None) -> None:
        self._backend = backend

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="kg_query",
            description="Query the knowledge graph by entity or relation type.",
            parameters={
                "type": "object",
                "properties": {
                    "entity_type": {
                        "type": "string",
                        "description": ("Filter by entity type."),
                    },
                    "relation_type": {
                        "type": "string",
                        "description": ("Filter by relation type."),
                    },
                    "limit": {
                        "type": "integer",
                        "description": ("Max results (default 50)."),
                    },
                },
            },
            category="knowledge_graph",
            required_capabilities=["memory:read"],
        )

    def execute(self, **params: Any) -> ToolResult:
        if not self._backend or not hasattr(
            self._backend,
            "query_pattern",
        ):
            return ToolResult(
                tool_name="kg_query",
                content="No knowledge graph backend available.",
                success=False,
            )
        result = self._backend.query_pattern(
            entity_type=params.get("entity_type"),
            relation_type=params.get("relation_type"),
            limit=params.get("limit", 50),
        )
        output = {
            "entities": [
                {"id": e.entity_id, "type": e.entity_type, "name": e.name}
                for e in result.entities
            ],
            "relations": [
                {
                    "source": r.source_id,
                    "target": r.target_id,
                    "type": r.relation_type,
                    "weight": r.weight,
                }
                for r in result.relations
            ],
        }
        return ToolResult(
            tool_name="kg_query",
            content=json.dumps(output, indent=2),
            success=True,
        )


@ToolRegistry.register("kg_neighbors")
class KGNeighborsTool(BaseTool):
    """Find neighboring entities in the knowledge graph."""

    tool_id = "kg_neighbors"

    def __init__(self, backend: Optional[Any] = None) -> None:
        self._backend = backend

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="kg_neighbors",
            description="Find entities connected to a given entity.",
            parameters={
                "type": "object",
                "properties": {
                    "entity_id": {
                        "type": "string",
                        "description": ("Entity ID to find neighbors for."),
                    },
                    "relation_type": {
                        "type": "string",
                        "description": ("Filter by relation type."),
                    },
                    "direction": {
                        "type": "string",
                        "description": (
                            "Direction: 'in', 'out', or 'both' (default 'both')."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "description": ("Max results (default 50)."),
                    },
                },
                "required": ["entity_id"],
            },
            category="knowledge_graph",
            required_capabilities=["memory:read"],
        )

    def execute(self, **params: Any) -> ToolResult:
        if not self._backend or not hasattr(
            self._backend,
            "neighbors",
        ):
            return ToolResult(
                tool_name="kg_neighbors",
                content="No knowledge graph backend available.",
                success=False,
            )
        neighbors = self._backend.neighbors(
            params["entity_id"],
            relation_type=params.get("relation_type"),
            direction=params.get("direction", "both"),
            limit=params.get("limit", 50),
        )
        output = [
            {
                "id": e.entity_id,
                "type": e.entity_type,
                "name": e.name,
            }
            for e in neighbors
        ]
        return ToolResult(
            tool_name="kg_neighbors",
            content=json.dumps(output, indent=2),
            success=True,
        )


_register_builtin_verifier_safely(
    KGAddEntityTool,
    "verify",
    "kg_add_entity.read_back",
)
_register_builtin_verifier_safely(
    KGAddRelationTool,
    "verify",
    "kg_add_relation.read_back",
)


__all__ = ["KGAddEntityTool", "KGAddRelationTool", "KGNeighborsTool", "KGQueryTool"]
