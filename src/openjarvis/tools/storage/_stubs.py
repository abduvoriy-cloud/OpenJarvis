"""ABC for memory / retrieval backends.

Phase 2 will provide concrete implementations (SQLite/FTS5, FAISS,
ColBERTv2, BM25, Hybrid).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

#: Actionable message surfaced whenever a Rust-backed memory backend cannot be
#: constructed because the mandatory ``openjarvis_rust`` extension is missing
#: from the *current* venv. Kept as a single constant so the server routes, the
#: SDK and the regression tests all surface exactly the same wording.
RUST_MISSING_HINT = (
    "Memory backend unavailable: the native `openjarvis_rust` extension is not "
    "installed in this environment. Build it into the venv that runs the server "
    "with `uv run maturin develop -m rust/crates/openjarvis-python/Cargo.toml` "
    "(needs rustc >= 1.88), then restart. Verify with "
    '`python -c "from openjarvis._rust_bridge import RUST_AVAILABLE; '
    'print(RUST_AVAILABLE)"`.'
)


class MemoryBackendUnavailable(RuntimeError):
    """Raised when a memory backend cannot be built because the mandatory
    ``openjarvis_rust`` extension is missing from the current environment.

    This is deliberately distinct from "memory is intentionally disabled": a
    missing native extension is an environment/install error that must be
    surfaced loudly and actionably, never swallowed into a silent no-op.
    """

    def __init__(self, message: str = RUST_MISSING_HINT) -> None:
        super().__init__(message)


@dataclass(slots=True)
class RetrievalResult:
    """A single result returned by a memory backend query."""

    content: str
    score: float = 0.0
    source: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class StoredDocument:
    """A stored document as seen by the lifecycle (ageing/erasure) paths.

    ``created_at`` is **Unix seconds**, or ``None`` when the stored timestamp
    cannot be interpreted. ``None`` means "unknown age", never "very old": the
    expiry path preserves such documents. ``trust`` uses the same vocabulary as
    facts (``auto`` / ``trusted`` / ``untrusted`` / ``""`` for legacy).
    """

    id: str
    content: str
    source: str = ""
    trust: str = ""
    created_at: Optional[float] = None


class MemoryBackend(ABC):
    """Base class for all memory / retrieval backends.

    Subclasses must be registered via
    ``@MemoryRegistry.register("name")`` to become discoverable.
    """

    backend_id: str

    @abstractmethod
    def store(
        self,
        content: str,
        *,
        source: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Persist *content* and return a unique document id."""

    @abstractmethod
    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        **kwargs: Any,
    ) -> List[RetrievalResult]:
        """Search for *query* and return the top-k results."""

    @abstractmethod
    def delete(self, doc_id: str) -> bool:
        """Delete a document by id. Return ``True`` if it existed."""

    @abstractmethod
    def clear(self) -> None:
        """Remove all stored documents."""

    # -- document lifecycle -------------------------------------------------
    # These are deliberately *not* abstract: they were added after several
    # backends existed (FAISS, BM25, Hybrid, ColBERT), and ageing/erasure is a
    # host maintenance operation, not a retrieval requirement. A backend that
    # doesn't implement them inherits an honest NotImplementedError, which the
    # CLI and the automatic sweep report instead of pretending the store is
    # empty or already clean.

    def list_documents(self, *, limit: Optional[int] = None) -> List[StoredDocument]:
        """Return stored documents with interpreted trust and age.

        ``limit`` caps the number returned (``None`` = all). Ordering is the
        backend's storage order.
        """
        raise NotImplementedError(
            f"memory backend {getattr(self, 'backend_id', type(self).__name__)!r} "
            "cannot list documents for the lifecycle commands"
        )

    def forget_documents(
        self, query: str, *, dry_run: bool = False
    ) -> List[StoredDocument]:
        """Remove documents whose **content** contains *query*.

        Human-initiated erasure. A blank query raises ``ValueError`` rather than
        matching everything. With ``dry_run=True`` the matching documents are
        returned and nothing is removed.
        """
        raise NotImplementedError(
            f"memory backend {getattr(self, 'backend_id', type(self).__name__)!r} "
            "does not support document erasure"
        )

    def expire_documents(
        self,
        *,
        ttl_seconds: float,
        now: Optional[float] = None,
        dry_run: bool = False,
    ) -> List[StoredDocument]:
        """Return (and unless dry-run, remove) ``auto`` documents past *ttl*.

        Only ``trust == "auto"`` documents expire. ``trusted``, ``untrusted``
        and legacy (no tier) documents, and documents with an unknown timestamp,
        are always preserved. A non-positive TTL raises ``ValueError``.
        """
        raise NotImplementedError(
            f"memory backend {getattr(self, 'backend_id', type(self).__name__)!r} "
            "does not support document expiry"
        )

    def retag_documents(self, *, dry_run: bool = False) -> List[StoredDocument]:
        """Backfill a trust tier on documents that have none.

        Repairs stores written by ``jarvis memory index`` before it stamped
        provenance: untiered chunks are unreachable under strict recall. Each
        document is classified from its stored **content** with the same
        scanner the writer uses (``auto`` if clean, ``untrusted`` if flagged).
        An existing tier is never overwritten, and content is not modified.
        With ``dry_run=True`` the proposed tier is returned in ``trust`` and
        nothing is written.
        """
        raise NotImplementedError(
            f"memory backend {getattr(self, 'backend_id', type(self).__name__)!r} "
            "cannot backfill document trust tiers"
        )


__all__ = [
    "RUST_MISSING_HINT",
    "MemoryBackend",
    "MemoryBackendUnavailable",
    "RetrievalResult",
    "StoredDocument",
]
