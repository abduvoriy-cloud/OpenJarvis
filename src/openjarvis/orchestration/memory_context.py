"""Shared memory for orchestrated steps.

JARVIS is supposed to be one assistant with one memory, but until now each
delegated step ran with no memory at all. The coordinator accepted a
``memory_provider`` and put its results on ``AgentContext.memory_results``, and
``BaseAgent._build_messages`` never read that field - so the lists were built and
discarded. A specialist asked "what do I prefer for breakfast" had no way to
know.

This module gives every step the same retrieval path the chat path already uses:

* :func:`openjarvis.tools.storage.context.select_context` decides what fits the
  budget after the reviewed trust filters, so quarantined facts and untrusted
  documents cannot reach a step's prompt;
* the query is the *step's own goal*, so two steps retrieve what each of them
  needs instead of both inheriting one answer's context;
* provenance is returned as counts only. Memory content is never copied into
  metadata, a log line, or a UI field.

Everything here is read-only and fails soft: a broken memory backend must cost
a step some context, never the step itself.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, List, Optional, Sequence

from openjarvis.core.types import Message, Role
from openjarvis.tools.storage.context import (
    ContextConfig,
    build_context_message,
    select_context,
)

logger = logging.getLogger(__name__)

#: A step's context message is capped independently of the token budget. The
#: token estimate is approximate; a hard character ceiling keeps one pathological
#: document from dominating a small model's window.
_DEFAULT_MAX_CHARS = 6000


@dataclass(slots=True)
class StepMemory:
    """The memory offered to one step, plus what it cost."""

    messages: List[Message] = field(default_factory=list)
    results: int = 0
    facts: int = 0
    tokens: int = 0
    #: Why memory could not be read, when it could not. Never the content.
    error: str = ""
    #: Which query produced this memory: ``"step"`` or ``"turn"``. The step's own
    #: goal is the better query when it names something concrete; when the model
    #: paraphrases it into something generic, the user's words are. Recorded so a
    #: weak retrieval is diagnosable from the outside.
    query_source: str = ""
    #: Documents the score threshold removed. A positive ``min_score`` is
    #: compared against a backend-specific scale, so this is how a threshold
    #: that silently emptied the recall becomes visible.
    dropped: int = 0
    #: Documents and facts the token budget removed. Separate from ``dropped``
    #: because the fix differs: this one wants a bigger budget, that one wants a
    #: lower threshold.
    dropped_by_budget: int = 0
    facts_dropped: int = 0

    @property
    def used(self) -> bool:
        return bool(self.messages)

    def to_dict(self) -> dict:
        """Plain-data provenance for the server block. Counts only."""
        data = {
            "used": self.used,
            "results": self.results,
            "facts": self.facts,
            "tokens": self.tokens,
            "error": self.error,
        }
        if self.query_source:
            data["query"] = self.query_source
        if self.dropped:
            data["dropped"] = self.dropped
        if self.dropped_by_budget:
            data["dropped_by_budget"] = self.dropped_by_budget
        if self.facts_dropped:
            data["facts_dropped"] = self.facts_dropped
        return data


class StepMemoryProvider:
    """Retrieve memory per step, bounded and trust-filtered.

    Construct it once per orchestrated run. Facts are read through
    ``load_configured_facts``, which fails closed on quarantined provenance, and
    documents go through ``select_context``, which applies the same filtering and
    budgeting the chat path uses.
    """

    def __init__(
        self,
        backend: Any = None,
        *,
        facts: Sequence[Any] = (),
        config: Optional[ContextConfig] = None,
        max_chars: int = _DEFAULT_MAX_CHARS,
        enabled: bool = True,
    ) -> None:
        self._backend = backend
        self._facts = list(facts)
        self._config = config or ContextConfig()
        self._max_chars = max(0, int(max_chars))
        self._enabled = enabled

    @classmethod
    def from_config(
        cls,
        config: Any,
        backend: Any = None,
        *,
        project: str = "",
    ) -> "StepMemoryProvider":
        """Build from the app config, honouring the user's own switches.

        ``agent.context_from_memory`` is the switch that turns *retrieval* on or
        off, and it is the only one that disables this layer. ``memory.enabled``
        starts the background fact-extraction service; the chat path still
        retrieves documents when that service is off, so gating on it here would
        make delegated steps weaker than the turn that started them. Facts are
        read through ``load_configured_facts``, which already returns nothing
        when the service is disabled.

        *project* is the request's resolved scope. Leaving it empty keeps the
        older behaviour (global facts only); passing a project lets a step see
        that project's decisions, which is the whole point of project contexts.
        """
        agent_cfg = getattr(config, "agent", None)
        memory_cfg = getattr(config, "memory", None)
        if not getattr(agent_cfg, "context_from_memory", False):
            return cls(backend, enabled=False)

        ctx_config = ContextConfig(
            top_k=getattr(memory_cfg, "context_top_k", 5),
            min_score=getattr(memory_cfg, "context_min_score", 0.0),
            max_context_tokens=getattr(memory_cfg, "context_max_tokens", 2048),
        )
        facts: List[Any] = []
        try:
            from openjarvis.memory import load_configured_facts

            facts = list(load_configured_facts(config, project=project))
        except Exception as exc:  # noqa: BLE001 - memory is best effort
            logger.warning("Could not load memory facts for orchestration: %s", exc)
        return cls(backend, facts=facts, config=ctx_config)

    def for_step(self, goal: str, *, turn_goal: str = "") -> StepMemory:
        """Return the memory that fits for *goal*. Never raises.

        The step's own goal is the primary query. If it retrieves nothing and
        *turn_goal* is set, that is tried too: the planner paraphrases, and a
        paraphrase can lose the only words that matter. Measured live - "which
        drink do I prefer" became the step goal "Retrieve your saved notes",
        which shares no term with the indexed note, so a step that could have
        answered said "I don't have access to your saved notes".
        """
        if not self._enabled:
            return StepMemory()
        query = (goal or "").strip()
        if not query:
            return StepMemory()
        memory = self._retrieve(query, source="step")
        if memory.used or memory.error:
            return memory
        fallback = (turn_goal or "").strip()
        if not fallback or fallback == query:
            return memory
        return self._retrieve(fallback, source="turn")

    def _retrieve(self, query: str, *, source: str) -> StepMemory:
        """One bounded, trust-filtered retrieval. Never raises."""
        try:
            selection = select_context(
                query,
                self._backend,
                config=self._config,
                facts=self._facts,
            )
            if selection.empty:
                # Preserve the drop counts: an empty selection because the score
                # threshold removed everything is a different story from "the
                # index had no match", and a budget that deleted the only match
                # is a third story. The caller should be able to tell them apart.
                if (
                    selection.dropped_by_score
                    or selection.dropped_by_budget
                    or selection.facts_dropped
                ):
                    return StepMemory(
                        dropped=selection.dropped_by_score,
                        dropped_by_budget=selection.dropped_by_budget,
                        facts_dropped=selection.facts_dropped,
                        query_source=source,
                    )
                return StepMemory()
            message = build_context_message(selection.results, selection.facts)
            text = message.text or ""
            if self._max_chars and len(text) > self._max_chars:
                # Truncate the rendered context, not the budgets: the selection
                # already decided what is allowed, this only bounds the text.
                message = Message(
                    role=Role.SYSTEM,
                    content=text[: self._max_chars] + "\n[memory context truncated]",
                    metadata=dict(message.metadata or {}),
                )
            return StepMemory(
                messages=[message],
                results=len(selection.results),
                facts=len(selection.facts),
                tokens=selection.total_tokens,
                query_source=source,
                dropped=selection.dropped_by_score,
                dropped_by_budget=selection.dropped_by_budget,
                facts_dropped=selection.facts_dropped,
            )
        except Exception as exc:  # noqa: BLE001 - a step must survive bad memory
            logger.warning("Step memory retrieval failed: %s", exc)
            return StepMemory(error=f"{type(exc).__name__}: {exc}"[:200])

    def __call__(self, goal: str, *, turn_goal: str = "") -> StepMemory:
        """Callable form used by the coordinator's ``memory_provider``.

        The keyword must be accepted here, not only on :meth:`for_step`: the
        coordinator calls the provider as ``provider(goal, turn_goal=...)``, and
        a signature that rejected it silently fell back to the single-query
        path - which is why the live turn still reported ``used: false`` while
        this object probed correctly in isolation.
        """
        return self.for_step(goal, turn_goal=turn_goal)


__all__ = ["StepMemory", "StepMemoryProvider"]
