"""LoRA fine-tuning applier for the spec-search execute phase.

Turns a ``LORA_FINETUNE`` edit into a real adapter-training run:

1. Mine SFT pairs from ``<openjarvis_home>/traces.db`` with
   :class:`TrainingDataMiner` (successful traces whose feedback meets
   ``min_quality``).
2. Optionally filter by query class through the ``data_source`` payload
   field (``all``, ``trace_filter:*`` or ``trace_filter:<query_class>``).
3. Train with :class:`SFTTrainer` (LoRA path) using ``target_model`` and
   write the adapter under ``<openjarvis_home>/checkpoints/lora/<session>``
   unless ``output_dir`` overrides it.
4. Report the produced adapter directory in ``ApplyResult.changed_files``.

The edit stays in the ``manual`` risk tier: the execution loop never runs it
automatically, so it only executes when dispatched explicitly (for example
from an approval flow).

See spec §4.1.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.learning.spec_search.execute.base import (
    ApplyContext,
    ApplyResult,
    EditApplier,
    ValidationResult,
)
from openjarvis.learning.spec_search.models import Edit, EditOp

_REQUIRED_FIELDS = ("target_model",)
_STRING_FIELDS = ("data_source", "agent_filter", "output_dir")
_BOOL_FIELDS = ("use_4bit",)
_POSITIVE_INT_FIELDS = (
    "min_pairs",
    "num_epochs",
    "batch_size",
    "max_seq_length",
    "lora_rank",
    "lora_alpha",
)
_FLOAT_FIELDS = ("min_quality", "learning_rate", "lora_dropout")
_KNOWN_FIELDS = (
    set(_REQUIRED_FIELDS)
    | set(_STRING_FIELDS)
    | set(_BOOL_FIELDS)
    | set(_POSITIVE_INT_FIELDS)
    | set(_FLOAT_FIELDS)
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_data_source(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    value = value.strip()
    if value == "all":
        return True
    if value.startswith("trace_filter:"):
        return bool(value.split(":", 1)[1].strip())
    return False


class LoraFinetuneApplier(EditApplier):
    """Runs a real LoRA fine-tune from trace-derived SFT pairs."""

    op = EditOp.LORA_FINETUNE

    def validate(self, edit: Edit, ctx: ApplyContext) -> ValidationResult:
        payload = edit.payload or {}
        unknown = sorted(set(payload) - _KNOWN_FIELDS)
        if unknown:
            return ValidationResult(
                ok=False,
                reason=f"Unknown payload field(s): {', '.join(unknown)}",
            )

        target_model = payload.get("target_model")
        if not isinstance(target_model, str) or not target_model.strip():
            return ValidationResult(
                ok=False, reason="Missing or empty target_model in payload"
            )

        data_source = payload.get("data_source", "all")
        if not _valid_data_source(data_source):
            return ValidationResult(
                ok=False,
                reason=(
                    "data_source must be 'all', 'trace_filter:*' or "
                    f"'trace_filter:<query_class>', got {data_source!r}"
                ),
            )

        for key in _STRING_FIELDS:
            if key in payload and not isinstance(payload[key], str):
                return ValidationResult(
                    ok=False, reason=f"{key} must be a string"
                )
        if "agent_filter" in payload and payload["agent_filter"] and not payload[
            "agent_filter"
        ].strip():
            return ValidationResult(
                ok=False, reason="agent_filter must be empty or a non-empty string"
            )
        if "output_dir" in payload and not payload["output_dir"].strip():
            return ValidationResult(
                ok=False, reason="output_dir must be a non-empty string"
            )

        for key in _BOOL_FIELDS:
            if key in payload and not isinstance(payload[key], bool):
                return ValidationResult(
                    ok=False, reason=f"{key} must be a boolean"
                )

        for key in _POSITIVE_INT_FIELDS:
            if key in payload and (
                not _is_int(payload[key]) or payload[key] < 1
            ):
                return ValidationResult(
                    ok=False, reason=f"{key} must be an integer >= 1"
                )

        if "min_quality" in payload:
            value = payload["min_quality"]
            if not _is_number(value) or not 0.0 <= float(value) <= 1.0:
                return ValidationResult(
                    ok=False, reason="min_quality must be a number in [0, 1]"
                )
        if "learning_rate" in payload:
            value = payload["learning_rate"]
            if not _is_number(value) or float(value) <= 0.0:
                return ValidationResult(
                    ok=False, reason="learning_rate must be a number > 0"
                )
        if "lora_dropout" in payload:
            value = payload["lora_dropout"]
            if not _is_number(value) or not 0.0 <= float(value) < 1.0:
                return ValidationResult(
                    ok=False, reason="lora_dropout must be a number in [0, 1)"
                )

        return ValidationResult(ok=True)

    def apply(self, edit: Edit, ctx: ApplyContext) -> ApplyResult:
        validation = self.validate(edit, ctx)
        if not validation.ok:
            raise ValueError(validation.reason)

        payload = edit.payload
        target_model = payload["target_model"].strip()
        data_source = str(payload.get("data_source", "all")).strip()
        min_quality = float(payload.get("min_quality", 0.7))
        min_pairs = int(payload.get("min_pairs", 1))
        agent_filter: Optional[str] = payload.get("agent_filter") or None
        output_dir = self._output_dir(edit, ctx)

        pairs = self._load_pairs(
            ctx,
            data_source=data_source,
            min_quality=min_quality,
            agent_filter=agent_filter,
        )
        if not pairs:
            raise RuntimeError(
                "No SFT training pairs matched "
                f"data_source={data_source!r} (min_quality={min_quality})"
            )
        if len(pairs) < min_pairs:
            raise RuntimeError(
                f"Only {len(pairs)} SFT pair(s) matched "
                f"data_source={data_source!r}, need min_pairs={min_pairs}"
            )

        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer

        config_kwargs: Dict[str, Any] = {
            "model_name": target_model,
            "use_lora": True,
            "min_pairs": 1,
            "agent_filter": agent_filter or "",
            "checkpoint_dir": str(output_dir),
        }
        for key in (
            "use_4bit",
            "num_epochs",
            "batch_size",
            "learning_rate",
            "max_seq_length",
            "lora_rank",
            "lora_alpha",
            "lora_dropout",
        ):
            if key in payload:
                config_kwargs[key] = payload[key]

        trainer = SFTTrainer(SFTConfig(**config_kwargs))
        result = trainer.train_on_pairs(pairs)
        status = result.get("status") if isinstance(result, dict) else None
        if status != "completed":
            reason = (
                result.get("reason")
                if isinstance(result, dict)
                else "invalid trainer result"
            )
            raise RuntimeError(
                f"LoRA fine-tuning did not complete ({status or 'unknown'}): "
                f"{reason}"
            )

        artifact = (
            result.get("adapter_path")
            or result.get("checkpoint_path")
            or str(output_dir / "final")
        )
        return ApplyResult(changed_files=[str(artifact)])

    def rollback(self, edit: Edit, ctx: ApplyContext) -> None:
        """Adapter files live outside the git-tracked config; nothing to undo.

        The checkpoint store tracks only ``config.toml``, ``agents/`` and
        ``tools/``; trained adapters remain on disk for inspection.
        """
        return None

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _output_dir(edit: Edit, ctx: ApplyContext) -> Path:
        raw = edit.payload.get("output_dir")
        if raw:
            path = Path(str(raw)).expanduser()
            if not path.is_absolute():
                path = ctx.openjarvis_home / path
            return path
        return ctx.openjarvis_home / "checkpoints" / "lora" / ctx.session_id

    @staticmethod
    def _load_pairs(
        ctx: ApplyContext,
        *,
        data_source: str,
        min_quality: float,
        agent_filter: Optional[str],
    ) -> List[Dict[str, Any]]:
        db_path = ctx.openjarvis_home / "traces.db"
        if not db_path.exists():
            raise RuntimeError(f"Trace store not found at {db_path}")

        from openjarvis.learning.training.data import TrainingDataMiner
        from openjarvis.traces.store import TraceStore

        store = TraceStore(db_path)
        try:
            miner = TrainingDataMiner(store, min_quality=min_quality)
            pairs = miner.extract_sft_pairs(agent=agent_filter)
        finally:
            store.close()

        if data_source.startswith("trace_filter:"):
            query_filter = data_source.split(":", 1)[1].strip()
            if query_filter != "*":
                pairs = [
                    pair
                    for pair in pairs
                    if pair.get("query_class") == query_filter
                ]
        return pairs


__all__ = ["LoraFinetuneApplier"]
