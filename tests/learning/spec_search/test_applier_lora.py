"""Tests for the real LORA_FINETUNE applier."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.types import Trace
from openjarvis.learning.spec_search.execute.base import ApplyContext
from openjarvis.learning.spec_search.models import (
    Edit,
    EditOp,
    EditPillar,
    EditRiskTier,
)
from openjarvis.traces.store import TraceStore


def _make_lora_edit(**payload_overrides: Any) -> Edit:
    payload: Dict[str, Any] = {
        "target_model": "qwen2.5-coder:7b",
        "data_source": "trace_filter:*",
    }
    payload.update(payload_overrides)
    return Edit(
        id="edit-lora",
        pillar=EditPillar.INTELLIGENCE,
        op=EditOp.LORA_FINETUNE,
        target="models.qwen2.5-coder:7b",
        payload=payload,
        rationale="Fine-tune for math",
        expected_improvement="cluster-001",
        risk_tier=EditRiskTier.MANUAL,
    )


def _make_ctx(tmp_path: Path, session_id: str = "s1") -> ApplyContext:
    return ApplyContext(openjarvis_home=tmp_path, session_id=session_id)


def _seed_traces(home: Path) -> None:
    store = TraceStore(home / "traces.db")
    try:
        store.save(
            Trace(
                query="Solve 2+2",
                result="4",
                model="qwen3:8b",
                agent="simple",
                outcome="success",
                feedback=0.9,
            )
        )
        store.save(
            Trace(
                query="Write def add(a, b): return a + b",
                result="def add(a, b): return a + b",
                model="qwen3:8b",
                agent="simple",
                outcome="success",
                feedback=0.8,
            )
        )
        # Low-quality feedback must be excluded.
        store.save(
            Trace(
                query="What is 3+3?",
                result="6",
                model="qwen3:8b",
                agent="simple",
                outcome="success",
                feedback=0.2,
            )
        )
        # Non-success outcome must be excluded even with high feedback.
        store.save(
            Trace(
                query="Solve the integral",
                result="0",
                model="qwen3:8b",
                agent="simple",
                outcome="failure",
                feedback=1.0,
            )
        )
    finally:
        store.close()


class _FakeSFTTrainer:
    instances: List["_FakeSFTTrainer"] = []
    result: Dict[str, Any] = {
        "status": "completed",
        "mode": "lora",
        "adapter_path": "/tmp/fake-adapter",
    }

    def __init__(self, config: Any) -> None:
        self.config = config
        self.pairs: List[Dict[str, Any]] = []
        _FakeSFTTrainer.instances.append(self)

    def train_on_pairs(self, pairs: List[Dict[str, Any]]) -> Dict[str, Any]:
        self.pairs = pairs
        return dict(self.result)


@pytest.fixture
def fake_trainer():
    _FakeSFTTrainer.instances = []
    _FakeSFTTrainer.result = {
        "status": "completed",
        "mode": "lora",
        "adapter_path": "/tmp/fake-adapter",
    }
    with patch(
        "openjarvis.learning.intelligence.sft_trainer.SFTTrainer",
        _FakeSFTTrainer,
    ):
        yield _FakeSFTTrainer


class TestLoraFinetuneValidation:
    def test_valid_payloads_accepted(self, tmp_path: Path) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        applier = LoraFinetuneApplier()
        ctx = _make_ctx(tmp_path)
        for data_source in ("all", "trace_filter:*", "trace_filter:math"):
            edit = _make_lora_edit(data_source=data_source)
            assert applier.validate(edit, ctx).ok, data_source

        full = _make_lora_edit(
            data_source="all",
            min_quality=0.5,
            min_pairs=2,
            output_dir="my-adapters",
            agent_filter="simple",
            use_4bit=True,
            num_epochs=2,
            batch_size=2,
            learning_rate=1e-4,
            max_seq_length=512,
            lora_rank=8,
            lora_alpha=16,
            lora_dropout=0.1,
        )
        assert applier.validate(full, ctx).ok

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"target_model": ""},
            {"target_model": "   "},
            {"target_model": 123},
            {"target_model": "m", "data_source": "weird"},
            {"target_model": "m", "data_source": "trace_filter:"},
            {"target_model": "m", "data_source": "trace_filter:   "},
            {"target_model": "m", "data_source": 5},
            {"target_model": "m", "unknown_key": True},
            {"target_model": "m", "min_pairs": 0},
            {"target_model": "m", "min_pairs": True},
            {"target_model": "m", "min_quality": 1.5},
            {"target_model": "m", "min_quality": True},
            {"target_model": "m", "learning_rate": 0},
            {"target_model": "m", "lora_dropout": 1.0},
            {"target_model": "m", "use_4bit": "yes"},
            {"target_model": "m", "output_dir": "  "},
            {"target_model": "m", "agent_filter": 7},
            {"target_model": "m", "lora_rank": 0},
            {"target_model": "m", "batch_size": 0},
        ],
    )
    def test_invalid_payloads_rejected(
        self, tmp_path: Path, payload: Dict[str, Any]
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        edit = _make_lora_edit()
        edit.payload = payload
        result = LoraFinetuneApplier().validate(edit, _make_ctx(tmp_path))
        assert result.ok is False
        assert result.reason


class TestLoraFinetuneApply:
    def test_apply_trains_on_all_quality_pairs(
        self, tmp_path: Path, fake_trainer
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        _seed_traces(tmp_path)
        ctx = _make_ctx(tmp_path, "session-42")
        result = LoraFinetuneApplier().apply(
            _make_lora_edit(data_source="all"), ctx
        )

        assert result.changed_files == ["/tmp/fake-adapter"]
        assert len(fake_trainer.instances) == 1
        trainer = fake_trainer.instances[0]
        assert trainer.config.model_name == "qwen2.5-coder:7b"
        assert trainer.config.use_lora is True
        assert trainer.config.min_pairs == 1
        assert trainer.config.agent_filter == ""
        assert trainer.config.checkpoint_dir == str(
            tmp_path / "checkpoints" / "lora" / "session-42"
        )
        # Two good traces survive; low-feedback and failed traces are dropped.
        assert len(trainer.pairs) == 2
        assert {p["input"] for p in trainer.pairs} == {
            "Solve 2+2",
            "Write def add(a, b): return a + b",
        }

    def test_apply_filters_by_query_class(
        self, tmp_path: Path, fake_trainer
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        _seed_traces(tmp_path)
        result = LoraFinetuneApplier().apply(
            _make_lora_edit(data_source="trace_filter:math"),
            _make_ctx(tmp_path),
        )
        assert result.changed_files
        pairs = fake_trainer.instances[0].pairs
        assert len(pairs) == 1
        assert pairs[0]["query_class"] == "math"
        assert pairs[0]["input"] == "Solve 2+2"

    def test_apply_passes_optional_overrides(
        self, tmp_path: Path, fake_trainer
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        _seed_traces(tmp_path)
        edit = _make_lora_edit(
            data_source="all",
            min_quality=0.85,
            min_pairs=1,
            output_dir="my-adapters",
            agent_filter="simple",
            use_4bit=True,
            num_epochs=2,
            batch_size=2,
            learning_rate=1e-4,
            max_seq_length=512,
            lora_rank=8,
            lora_alpha=16,
            lora_dropout=0.1,
        )
        result = LoraFinetuneApplier().apply(edit, _make_ctx(tmp_path))
        assert result.changed_files
        trainer = fake_trainer.instances[0]
        cfg = trainer.config
        assert cfg.checkpoint_dir == str(tmp_path / "my-adapters")
        assert cfg.use_4bit is True
        assert cfg.num_epochs == 2
        assert cfg.batch_size == 2
        assert cfg.learning_rate == 1e-4
        assert cfg.max_seq_length == 512
        assert cfg.lora_rank == 8
        assert cfg.lora_alpha == 16
        assert cfg.lora_dropout == 0.1
        assert cfg.target_modules == "q_proj,v_proj"
        # min_quality=0.85 keeps only the 0.9 trace.
        assert len(trainer.pairs) == 1

    def test_missing_trace_store_raises(self, tmp_path: Path) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        with pytest.raises(RuntimeError, match="Trace store not found"):
            LoraFinetuneApplier().apply(_make_lora_edit(), _make_ctx(tmp_path))

    def test_no_matching_pairs_raises(
        self, tmp_path: Path, fake_trainer
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        # A trace store with no qualifying traces.
        TraceStore(tmp_path / "traces.db").close()
        with pytest.raises(RuntimeError, match="No SFT training pairs matched"):
            LoraFinetuneApplier().apply(_make_lora_edit(), _make_ctx(tmp_path))
        assert fake_trainer.instances == []

    def test_filter_with_no_pairs_raises(
        self, tmp_path: Path, fake_trainer
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        _seed_traces(tmp_path)
        with pytest.raises(RuntimeError, match="No SFT training pairs matched"):
            LoraFinetuneApplier().apply(
                _make_lora_edit(data_source="trace_filter:long"),
                _make_ctx(tmp_path),
            )

    def test_min_pairs_shortfall_raises(
        self, tmp_path: Path, fake_trainer
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        _seed_traces(tmp_path)
        with pytest.raises(RuntimeError, match="min_pairs=5"):
            LoraFinetuneApplier().apply(
                _make_lora_edit(data_source="all", min_pairs=5),
                _make_ctx(tmp_path),
            )
        assert fake_trainer.instances == []

    def test_trainer_failure_surfaces_error(
        self, tmp_path: Path, fake_trainer
    ) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        _seed_traces(tmp_path)
        fake_trainer.result = {
            "status": "error",
            "reason": "peft is required for LoRA training",
        }
        with pytest.raises(RuntimeError, match="peft is required"):
            LoraFinetuneApplier().apply(
                _make_lora_edit(data_source="all"), _make_ctx(tmp_path)
            )

    def test_apply_without_valid_payload_raises(self, tmp_path: Path) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        edit = _make_lora_edit()
        edit.payload = {"data_source": "all"}
        with pytest.raises(ValueError, match="target_model"):
            LoraFinetuneApplier().apply(edit, _make_ctx(tmp_path))

    def test_rollback_is_noop(self, tmp_path: Path) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )

        assert (
            LoraFinetuneApplier().rollback(_make_lora_edit(), _make_ctx(tmp_path))
            is None
        )


class TestLoraRegistration:
    def test_default_registry_supports_lora_finetune(self) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )
        from openjarvis.learning.spec_search.execute.loop import _build_registry

        registry = _build_registry()
        assert registry.is_supported(EditOp.LORA_FINETUNE)
        assert isinstance(registry.get(EditOp.LORA_FINETUNE), LoraFinetuneApplier)

    def test_legacy_stub_import_is_real_applier(self) -> None:
        from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
            LoraFinetuneApplier,
        )
        from openjarvis.learning.spec_search.execute.appliers.lora_stub import (
            LoraStubApplier,
        )

        assert LoraStubApplier is LoraFinetuneApplier

    def test_manual_tier_loop_still_skips_without_dispatch(
        self, tmp_path: Path
    ) -> None:
        from openjarvis.learning.spec_search.execute.loop import execute_edits
        from openjarvis.learning.spec_search.models import AutonomyMode

        outcomes = execute_edits(
            edits=[_make_lora_edit()],
            ctx=_make_ctx(tmp_path),
            autonomy_mode=AutonomyMode.AUTO,
        )
        assert outcomes[0].status == "skipped"
        assert "manual tier" in (outcomes[0].error or "")
