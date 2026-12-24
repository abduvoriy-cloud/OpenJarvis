"""Learning primitive -- router policies, reward functions, learning.

Public names are resolved lazily (PEP 562). Every module below this package --
``learning.routing.complexity`` in particular, which the CLI's router and the
server use on the request path -- needs only the light router/metadata classes.
Re-exporting the heavy training surfaces eagerly made *any* ``learning.*``
import pay for ``torch`` and ``transformers``: a cold ``import
openjarvis.learning.routing.complexity`` took ~14 s and queued ~13 s inside the
CLI while torch initialised. Looking a name up here still imports exactly the
module that defines it, so the public API is unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from openjarvis.learning._stubs import (
    QueryAnalyzer,
    RewardFunction,
    RouterPolicy,
    RoutingContext,
)

if TYPE_CHECKING:  # pragma: no cover - import surface for type checkers only
    from openjarvis.learning.agents.agent_evolver import AgentConfigEvolver
    from openjarvis.learning.learning_orchestrator import LearningOrchestrator
    from openjarvis.learning.optimize.llm_optimizer import LLMOptimizer
    from openjarvis.learning.optimize.optimizer import OptimizationEngine
    from openjarvis.learning.optimize.store import OptimizationStore
    from openjarvis.learning.routing.complexity import (
        ComplexityQueryAnalyzer,
        score_complexity,
    )
    from openjarvis.learning.routing.heuristic_reward import HeuristicRewardFunction
    from openjarvis.learning.routing.router import HeuristicRouter, build_routing_context
    from openjarvis.learning.training.data import TrainingDataMiner
    from openjarvis.learning.training.lora import (
        HAS_TORCH,
        LoRATrainer,
        LoRATrainingConfig,
    )

#: ``name -> (module, attribute)`` for every lazily re-exported public symbol.
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "AgentConfigEvolver": (
        "openjarvis.learning.agents.agent_evolver",
        "AgentConfigEvolver",
    ),
    "ComplexityQueryAnalyzer": (
        "openjarvis.learning.routing.complexity",
        "ComplexityQueryAnalyzer",
    ),
    "HAS_TORCH": ("openjarvis.learning.training.lora", "HAS_TORCH"),
    "HeuristicRewardFunction": (
        "openjarvis.learning.routing.heuristic_reward",
        "HeuristicRewardFunction",
    ),
    "HeuristicRouter": ("openjarvis.learning.routing.router", "HeuristicRouter"),
    "LLMOptimizer": (
        "openjarvis.learning.optimize.llm_optimizer",
        "LLMOptimizer",
    ),
    "LearningOrchestrator": (
        "openjarvis.learning.learning_orchestrator",
        "LearningOrchestrator",
    ),
    "LoRATrainer": ("openjarvis.learning.training.lora", "LoRATrainer"),
    "LoRATrainingConfig": (
        "openjarvis.learning.training.lora",
        "LoRATrainingConfig",
    ),
    "OptimizationEngine": (
        "openjarvis.learning.optimize.optimizer",
        "OptimizationEngine",
    ),
    "OptimizationStore": ("openjarvis.learning.optimize.store", "OptimizationStore"),
    "TrainingDataMiner": (
        "openjarvis.learning.training.data",
        "TrainingDataMiner",
    ),
    "build_routing_context": (
        "openjarvis.learning.routing.router",
        "build_routing_context",
    ),
    "score_complexity": (
        "openjarvis.learning.routing.complexity",
        "score_complexity",
    ),
}


def __getattr__(name: str) -> Any:
    """Resolve a public re-export on first access (PEP 562)."""
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    import importlib

    module_name, attribute = target
    value = getattr(importlib.import_module(module_name), attribute)
    # Cache on the module so later lookups skip the import machinery.
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """Keep ``dir(openjarvis.learning)`` and tab-completion complete."""
    return sorted(set(globals()) | set(_LAZY_EXPORTS))


def ensure_registered() -> None:
    """Ensure all learning policies are registered in RouterPolicyRegistry."""
    from openjarvis.learning.routing.heuristic_policy import (
        ensure_registered as _reg_heuristic,
    )

    _reg_heuristic()

    from openjarvis.learning.routing.learned_router import (
        ensure_registered as _reg_learned,
    )

    _reg_learned()

    from openjarvis.learning.routing.tiered_policy import (
        ensure_registered as _reg_tiered,
    )

    _reg_tiered()

    # Intelligence training (optional deps)
    try:
        import openjarvis.learning.intelligence  # noqa: F401
    except ImportError:
        pass

    # Orchestrator-specific training (optional deps)
    try:
        import openjarvis.learning.intelligence.orchestrator  # noqa: F401
    except ImportError:
        pass

    # Agent optimizers (optional deps)
    try:
        import openjarvis.learning.agents.dspy_optimizer  # noqa: F401
    except ImportError:
        pass
    try:
        import openjarvis.learning.agents.gepa_optimizer  # noqa: F401
    except ImportError:
        pass
    try:
        import openjarvis.learning.agents.ace_optimizer  # noqa: F401
    except ImportError:
        pass


__all__ = [
    "AgentConfigEvolver",
    "ComplexityQueryAnalyzer",
    "HAS_TORCH",
    "HeuristicRewardFunction",
    "HeuristicRouter",
    "LLMOptimizer",
    "LearningOrchestrator",
    "LoRATrainer",
    "LoRATrainingConfig",
    "OptimizationEngine",
    "OptimizationStore",
    "QueryAnalyzer",
    "RewardFunction",
    "RouterPolicy",
    "RoutingContext",
    "TrainingDataMiner",
    "build_routing_context",
    "ensure_registered",
    "score_complexity",
]
