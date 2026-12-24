"""Live smoke test — full pipeline with real markdown files.

NOT mocked. Uses the actual OpenJarvis docs/ directory as an Obsidian-like vault.
Exercises: ObsidianConnector → SyncEngine → KnowledgeStore → knowledge_search tool.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from openjarvis.connectors.obsidian import ObsidianConnector
from openjarvis.connectors.pipeline import IngestionPipeline
from openjarvis.connectors.store import KnowledgeStore
from openjarvis.connectors.sync_engine import SyncEngine
from openjarvis.tools.knowledge_search import KnowledgeSearchTool

# Use the real OpenJarvis docs directory
DOCS_DIR = Path(__file__).resolve().parents[2] / "docs"


@pytest.mark.live
def test_live_obsidian_full_pipeline() -> None:
    """Smoke test: index real .md files, then search them."""
    assert DOCS_DIR.is_dir(), f"Docs dir not found: {DOCS_DIR}"

    # Both objects hold open SQLite handles. On Windows an open handle makes
    # ``TemporaryDirectory.cleanup()`` fail with WinError 32, which surfaced as
    # a spurious test failure under ``-k connector`` and in the full suite.
    # The context managers exist for exactly this reason.
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        with KnowledgeStore(db_path=str(tmp_path / "live.db")) as store:
            _run_pipeline(store, tmp_path)


def _run_pipeline(store: KnowledgeStore, tmp_path: Path) -> None:
    """Index the docs directory and assert the search path works end to end."""
    pipeline = IngestionPipeline(store=store, max_tokens=256)
    with SyncEngine(
        pipeline=pipeline,
        state_db=str(tmp_path / "state.db"),
    ) as engine:
        connector = ObsidianConnector(vault_path=str(DOCS_DIR))

        # 1. Verify connection
        assert connector.is_connected(), "Connector should see docs dir"

        # 2. Sync — this reads real files
        items = engine.sync(connector)
        print(f"\n  Synced {items} chunks from {DOCS_DIR}")
        assert items > 0, "Should have indexed some chunks"

        # 3. Verify checkpoint
        cp = engine.get_checkpoint("obsidian")
        assert cp is not None
        assert cp["items_synced"] > 0
        print(f"  Checkpoint: {cp['items_synced']} items synced")

    # 4. Search via knowledge_search tool
    tool = KnowledgeSearchTool(store=store)

    # Search for architecture concepts (should be in docs/)
    result = tool.execute(query="agent")
    assert result.success, f"Search failed: {result.content}"
    assert result.metadata["num_results"] > 0
    print(f"  'agent' query: {result.metadata['num_results']} results")

    # Search for engine/inference
    result = tool.execute(query="inference engine")
    assert result.success
    print(
        f"  'inference engine' query: "
        f"{result.metadata['num_results']} results"
    )

    # Search with source filter
    result = tool.execute(query="agent", source="obsidian")
    assert result.success
    assert result.metadata["num_results"] > 0

    # Search for nonexistent content
    result = tool.execute(query="xyzzy999nonexistent")
    assert result.success
    assert "No relevant results" in result.content

    # 5. Verify result quality — check that results have metadata
    result = tool.execute(query="registry pattern")
    if result.metadata["num_results"] > 0:
        # Results should have source attribution
        assert "[obsidian]" in result.content
        print("  'registry pattern': found with attribution")

    print(
        f"\n  SMOKE TEST PASSED — "
        f"search working end-to-end over {DOCS_DIR}"
    )
