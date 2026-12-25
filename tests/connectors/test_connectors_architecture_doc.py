"""Guards for `docs/architecture/connectors.md` (P3-2).

`src/openjarvis/connectors/` (40 modules, 27 registered adapters) had no
architecture page. The page's job is to describe a system whose surface is
mostly *data*: a registry of adapters, a schema, a sync watermark rule, and a
retrieval configuration. All of those can drift silently, so they are asserted
here against the code.

Prose is deliberately not asserted.
"""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "architecture" / "connectors.md"
PKG = REPO / "src" / "openjarvis" / "connectors"

_INVENTORY: dict[str, str] | None = None


def _inventory() -> dict[str, str]:
    """Map connector_id -> auth_type, from the real registry.

    Cached at module level because the autouse fixture clears registries before
    every test; repopulating 40 modules per test would only repeat the same work.
    """
    global _INVENTORY
    if _INVENTORY is None:
        from openjarvis.core.registry import ConnectorRegistry
        from openjarvis.server.connectors_router import _ensure_connectors_registered

        _ensure_connectors_registered()
        _INVENTORY = {
            key: getattr(ConnectorRegistry.get(key), "auth_type", "")
            for key in ConnectorRegistry.keys()
        }
    return _INVENTORY


@pytest.fixture(scope="module")
def text() -> str:
    return DOC.read_text(encoding="utf-8")


def _documented_rows(text: str) -> dict[str, str]:
    """Parse `| `id` | `auth_type` | … |` rows from the inventory table.

    The second cell must be a real `auth_type` value, which also excludes the
    optional-dependency table (`| `requests` | `OllamaEmbedder` |`) that uses the
    same Markdown shape.
    """
    auth_types = {"oauth", "token", "local", "filesystem"}
    rows = re.findall(r"^\| `([^`]+)` \| `([^`]+)` \|", text, re.M)
    return {key: auth for key, auth in rows if auth in auth_types}


class TestInventory:
    def test_the_page_lists_every_registered_connector(self, text: str) -> None:
        documented = _documented_rows(text)
        real = _inventory()
        assert real, "no connectors registered"
        missing = sorted(set(real) - set(documented))
        assert not missing, f"registered but not documented: {missing}"

    def test_the_page_invents_no_connector(self, text: str) -> None:
        documented = _documented_rows(text)
        real = _inventory()
        invented = sorted(set(documented) - set(real))
        assert not invented, f"documented but not registered: {invented}"

    def test_every_documented_auth_type_matches_the_class(self, text: str) -> None:
        from openjarvis.core.registry import ConnectorRegistry
        from openjarvis.server.connectors_router import _ensure_connectors_registered

        _ensure_connectors_registered()
        wrong = {}
        for key, documented_auth in _documented_rows(text).items():
            actual = getattr(ConnectorRegistry.get(key), "auth_type", "")
            if documented_auth != actual:
                wrong[key] = (documented_auth, actual)
        assert not wrong, f"auth_type drift: {wrong}"

    def test_the_documented_auth_type_counts_match(self, text: str) -> None:
        from collections import Counter

        real = Counter(_inventory().values())
        documented = {}
        for auth, count in re.findall(r"^\| `([a-z]+)` \| (\d+) \|", text, re.M):
            documented[auth] = int(count)
        # The summary table is the one with a numeric count column.
        assert documented, "no auth_type summary counts in the page"
        for auth, count in documented.items():
            assert real.get(auth) == count, (
                f"page says {count} {auth} connectors, registry has {real.get(auth)}"
            )


class TestSchema:
    def test_every_document_field_is_named(self, text: str) -> None:
        from openjarvis.connectors._stubs import Document

        missing = [f.name for f in fields(Document) if f.name not in text]
        assert not missing, f"Document fields never documented: {missing}"

    def test_every_sync_status_field_is_named(self, text: str) -> None:
        from openjarvis.connectors._stubs import SyncStatus

        missing = [f.name for f in fields(SyncStatus) if f.name not in text]
        assert not missing, f"SyncStatus fields never documented: {missing}"

    def test_every_abstract_method_is_documented(self, text: str) -> None:
        from openjarvis.connectors._stubs import BaseConnector

        for name in ("is_connected", "sync", "sync_status", "disconnect"):
            assert getattr(BaseConnector, name).__isabstractmethod__, name
            assert name in text, f"{name} is abstract but undocumented"

    def test_the_doc_id_prefix_rule_matches_the_code(self) -> None:
        """The page says `source_id` is `doc_id` minus the `{source}:` prefix."""
        from openjarvis.connectors._stubs import Document
        from openjarvis.connectors.pipeline import _derive_source_id

        doc = Document(
            doc_id="gmail:abc123",
            source="gmail",
            doc_type="email",
            content="x",
            title="t",
            author="a",
            participants=[],
            timestamp=None,  # type: ignore[arg-type]
        )
        assert _derive_source_id(doc) == "abc123"


class TestConstants:
    def test_store_backend_id_matches(self, text: str) -> None:
        from openjarvis.connectors.store import KnowledgeStore

        assert KnowledgeStore.backend_id == "knowledge"
        assert '"knowledge"' in text

    def test_default_database_names_match(self, text: str) -> None:
        source = (PKG / "store.py").read_text(encoding="utf-8")
        state = (PKG / "sync_engine.py").read_text(encoding="utf-8")
        assert '"knowledge.db"' in source
        assert '"sync_state.db"' in state
        assert "knowledge.db" in text and "sync_state.db" in text

    def test_the_batch_size_matches(self, text: str) -> None:
        from openjarvis.connectors.sync_engine import _BATCH_SIZE

        assert _BATCH_SIZE == 100
        assert "100" in text

    def test_the_scheduler_default_interval_matches(self, text: str) -> None:
        import inspect

        from openjarvis.connectors.scheduler import SyncScheduler

        default = inspect.signature(SyncScheduler.__init__).parameters[
            "interval_seconds"
        ].default
        assert default == 3600
        assert "3600" in text

    def test_the_chunker_defaults_match(self, text: str) -> None:
        from openjarvis.connectors.chunker import SemanticChunker

        chunker = SemanticChunker()
        assert chunker.max_tokens == 512
        assert chunker.max_chars == 2048
        assert chunker.overlap_tokens == 100
        assert "max_tokens=512" in text

    def test_the_hybrid_search_defaults_match(self, text: str) -> None:
        import inspect

        from openjarvis.connectors.hybrid_search import HybridSearch

        params = inspect.signature(HybridSearch.__init__).parameters
        assert params["bm25_weight"].default == 0.5
        assert params["vector_weight"].default == 0.5
        assert params["rrf_k"].default == 60
        assert params["recall_k"].default == 200
        assert "rrf_k=60" in text
        assert "recall_k=200" in text

    def test_the_two_stage_recall_rule_matches(self, text: str) -> None:
        import inspect

        from openjarvis.connectors.retriever import TwoStageRetriever

        params = inspect.signature(TwoStageRetriever.__init__).parameters
        assert params["recall_k"].default == 100
        source = (PKG / "retriever.py").read_text(encoding="utf-8")
        assert "max(self._recall_k, top_k * 3)" in source
        assert "max(recall_k, top_k * 3)" in text

    def test_the_documented_chunking_table_matches_the_code(self, text: str) -> None:
        source = (PKG / "chunker.py").read_text(encoding="utf-8")
        assert 'if doc_type in ("event", "contact")' in source
        for doc_type in ("event", "contact", "email", "message"):
            assert doc_type in text


class TestOAuth:
    def test_the_google_provider_covers_the_documented_connectors(
        self, text: str
    ) -> None:
        from openjarvis.connectors.oauth import OAUTH_PROVIDERS

        google = OAUTH_PROVIDERS["google"]
        expected = {"gdrive", "gcalendar", "gcontacts", "gmail", "google_tasks"}
        assert set(google.connector_ids) == expected
        for connector_id in expected:
            assert f"`{connector_id}`" in text

    def test_the_documented_callback_default_matches(self, text: str) -> None:
        from openjarvis.connectors.oauth import OAUTH_PROVIDERS

        provider = OAUTH_PROVIDERS["google"]
        assert provider.callback_host == "127.0.0.1"
        assert provider.callback_port == 8789
        assert "127.0.0.1:8789/callback" in text

    def test_a_missing_access_token_is_rejected(self) -> None:
        """The page claims a false success cannot be persisted."""
        from openjarvis.connectors.oauth import require_access_token

        with pytest.raises(RuntimeError):
            require_access_token({"error": "invalid_client"})
        with pytest.raises(RuntimeError):
            require_access_token({"access_token": "  "})
        assert require_access_token({"access_token": " ok "}) == "ok"


class TestOptionalDependencies:
    def test_every_documented_package_is_imported_by_the_package(
        self, text: str
    ) -> None:
        source = "\n".join(
            path.read_text(encoding="utf-8") for path in PKG.glob("*.py")
        )
        for package in ("httpx", "numpy", "pdfplumber", "requests"):
            assert f"import {package}" in source, package
            assert package in text, f"{package} is imported but undocumented"


class TestCliSurface:
    def test_the_documented_commands_exist_on_the_root_cli(self, text: str) -> None:
        from click.testing import CliRunner

        from openjarvis.cli import cli

        documented = set(re.findall(r"jarvis ([a-z-]+)", text))
        assert documented, "no `jarvis <cmd>` mentioned"
        # Every documented command must be invocable -- `--help` is enough.
        for name in sorted(documented):
            result = CliRunner().invoke(cli, [name, "--help"])
            assert result.exit_code == 0, (name, result.output[:300])

    def test_the_sync_claim_is_true(self, text: str) -> None:
        """The page says ``--sync`` runs the pipeline; the code must do that."""
        source = (REPO / "src" / "openjarvis" / "cli" / "connect_cmd.py").read_text(
            encoding="utf-8"
        )
        assert "Sync not yet implemented in CLI" not in source
        assert "SyncEngine" in source
        assert "KnowledgeStore" in source
        assert "`--sync` is a placeholder" not in text
        assert "jarvis connect --sync" in text
        assert "SyncEngine" in text

    def test_connect_dispatches_on_auth_type(self, text: str) -> None:
        source = (REPO / "src" / "openjarvis" / "cli" / "connect_cmd.py").read_text(
            encoding="utf-8"
        )
        for branch in ("filesystem", "oauth", "token"):
            assert f'auth_type == "{branch}"' in source, branch
            assert branch in text


class TestBoundaries:
    def test_the_page_separates_itself_from_facts_memory(self, text: str) -> None:
        """The three-subsystem table is the point of the page's opening."""
        assert "memory_facts.jsonl" in text
        assert "knowledge.db" in text
        assert "not the same memory" in text.lower()

    def test_the_scheduler_is_not_auto_started(self) -> None:
        """The page claims importing starts nothing. Check for module-level starts."""
        source = (PKG / "scheduler.py").read_text(encoding="utf-8")
        # Only comments and the method body may mention `.start()`; a call at
        # column 0 (module level) would violate the documented behaviour.
        module_level = [
            line
            for line in source.splitlines()
            if re.match(r"^SyncScheduler\(|^[a-z_]+\.start\(\)", line)
        ]
        assert not module_level, module_level
