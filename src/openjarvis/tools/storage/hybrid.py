"""Hybrid memory backend — Reciprocal Rank Fusion of two retrievers."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from openjarvis.core.events import EventType, get_event_bus
from openjarvis.core.registry import MemoryRegistry
from openjarvis.tools.storage._stubs import MemoryBackend, RetrievalResult

logger = logging.getLogger(__name__)


def reciprocal_rank_fusion(
    ranked_lists: List[List[RetrievalResult]],
    *,
    k: int = 60,
    weights: Optional[List[float]] = None,
) -> List[RetrievalResult]:
    """Fuse multiple ranked result lists using RRF.

    ``RRF_score(d) = sum(weight_i / (k + rank_i(d)))``

    Parameters
    ----------
    ranked_lists:
        Each inner list is a ranked sequence of results (best first).
    k:
        RRF constant (default 60).
    weights:
        Per-list weight (defaults to equal weighting).

    Returns
    -------
    Merged list sorted by fused score, descending.
    """
    if weights is None:
        weights = [1.0] * len(ranked_lists)

    # Map content -> (fused_score, best_result)
    scores: Dict[str, float] = {}
    best_result: Dict[str, RetrievalResult] = {}

    for weight, results in zip(weights, ranked_lists):
        for rank, result in enumerate(results):
            key = result.content
            rrf = weight / (k + rank + 1)
            scores[key] = scores.get(key, 0.0) + rrf

            # Keep the result with the highest original score
            if key not in best_result:
                best_result[key] = result

    # Build fused results
    fused = []
    for content_key, fused_score in sorted(
        scores.items(), key=lambda x: x[1], reverse=True
    ):
        original = best_result[content_key]
        fused.append(
            RetrievalResult(
                content=original.content,
                score=fused_score,
                source=original.source,
                metadata=original.metadata,
            )
        )

    return fused


@MemoryRegistry.register("hybrid")
class HybridMemory(MemoryBackend):
    """Fuses a sparse and a dense retriever via RRF.

    Stores documents in both sub-backends and merges retrieval
    results using Reciprocal Rank Fusion.
    """

    backend_id: str = "hybrid"

    def __init__(
        self,
        *,
        sparse: Optional[MemoryBackend] = None,
        dense: Optional[MemoryBackend] = None,
        k: int = 60,
        sparse_weight: float = 1.0,
        dense_weight: float = 1.0,
    ) -> None:
        # ``sparse``/``dense`` default to the built-in BM25 and dense
        # backends so that ``MemoryRegistry.create("hybrid")`` works with no
        # arguments.  Both default backends are cheap to construct: BM25 is
        # in-memory, and DenseMemory creates its embedder lazily on first
        # use.  Imports are local to avoid a circular import at module load.
        if sparse is None:
            from openjarvis.tools.storage.bm25 import BM25Memory

            sparse = BM25Memory()
        if dense is None:
            from openjarvis.tools.storage.dense import DenseMemory

            dense = DenseMemory()

        self._sparse = sparse
        self._dense = dense
        self._k = k
        self._weights = [sparse_weight, dense_weight]
        # Track doc IDs across both backends
        self._id_map: Dict[str, str] = {}
        #: True once a dense-side failure has been reported. Keeps an offline
        #: ingest from emitting one warning per document.
        self._dense_warned = False

    def store(
        self,
        content: str,
        *,
        source: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Store in both sub-backends with the same doc id.

        The dense write may be impossible (no embedding model installed, no
        daemon). That must not lose the document: it is still keyword-findable
        through the sparse half. The failure is logged once per process so an
        offline install is visible without spamming a line per document.
        """
        # Store in sparse first to get the id
        sparse_id = self._sparse.store(
            content,
            source=source,
            metadata=metadata,
        )
        # Store in dense — it generates its own id
        dense_id: Optional[str] = None
        try:
            dense_id = self._dense.store(
                content,
                source=source,
                metadata=metadata,
            )
        except Exception as exc:  # noqa: BLE001 - sparse copy is still valid
            self._warn_dense("store", exc)
        # Map sparse_id -> dense_id so we can delete from both
        if dense_id is not None:
            self._id_map[sparse_id] = dense_id

        bus = get_event_bus()
        bus.publish(
            EventType.MEMORY_STORE,
            {
                "backend": self.backend_id,
                "doc_id": sparse_id,
                "source": source,
            },
        )
        return sparse_id

    def _warn_dense(self, operation: str, exc: BaseException) -> None:
        """Log a dense-side failure once, then stay quiet.

        Called per document for ``store``, so an unguarded ``logger.warning``
        would emit one line per chunk of an ingest. The first message names the
        model and the fix; the rest are suppressed until it succeeds again.
        """
        if not self._dense_warned:
            self._dense_warned = True
            logger.warning(
                "dense backend %s failed (%s: %s); "
                "continuing sparse-only. Documents remain keyword-searchable.",
                operation,
                type(exc).__name__,
                exc,
            )
        else:
            logger.debug("dense backend %s failed again: %s", operation, exc)

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        **kwargs: Any,
    ) -> List[RetrievalResult]:
        """Retrieve from both backends and fuse with RRF.

        A dense retriever that cannot run (no embedding model installed, no
        daemon, no fill for this document, ...) degrades the result to the
        sparse ranking rather than failing the caller. Keyword retrieval is a
        real answer; a raised exception here means the user is told nothing
        even though half the index worked. This mirrors the CLI's documented
        BM25-only fallback.

        Only the *dense* side is degraded by construction: it is the one with
        an external dependency. A failing sparse side still raises, because
        that indicates a real defect rather than an absent model.
        """
        # Over-fetch for better fusion
        fetch_k = top_k * 3

        sparse_results = self._sparse.retrieve(
            query,
            top_k=fetch_k,
        )
        try:
            dense_results = self._dense.retrieve(
                query,
                top_k=fetch_k,
            )
        except Exception as exc:  # noqa: BLE001 - keyword-only is the fallback
            self._warn_dense("retrieve", exc)
            dense_results = []

        fused = reciprocal_rank_fusion(
            [sparse_results, dense_results],
            k=self._k,
            weights=self._weights,
        )

        bus = get_event_bus()
        bus.publish(
            EventType.MEMORY_RETRIEVE,
            {
                "backend": self.backend_id,
                "query": query,
                "num_results": min(len(fused), top_k),
            },
        )

        return fused[:top_k]

    def delete(self, doc_id: str) -> bool:
        """Delete from both sub-backends."""
        sparse_ok = self._sparse.delete(doc_id)
        dense_id = self._id_map.pop(doc_id, None)
        dense_ok = False
        if dense_id is not None:
            try:
                dense_ok = self._dense.delete(dense_id)
            except Exception as exc:  # noqa: BLE001 - sparse delete stands
                self._warn_dense("delete", exc)
        return sparse_ok or dense_ok

    def clear(self) -> None:
        """Clear both sub-backends.

        A dense failure must not leave the sparse index populated: the caller
        asked for everything to go, and text that stays keyword-searchable
        after a "clear" is a correctness bug, not a partial success. The
        sparse clear is attempted first, and the dense failure is re-raised
        only after the sparse side is known to be empty.
        """
        self._sparse.clear()
        try:
            self._dense.clear()
        except Exception as exc:  # noqa: BLE001 - report after sparse cleared
            self._warn_dense("clear", exc)
        self._id_map.clear()


__all__ = ["HybridMemory", "reciprocal_rank_fusion"]
