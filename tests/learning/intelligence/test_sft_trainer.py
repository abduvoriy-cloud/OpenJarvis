"""Tests for the general-purpose SFT trainer."""

from __future__ import annotations

from unittest.mock import MagicMock, patch


class TestSFTTrainerConfig:
    def test_default_config(self) -> None:
        from openjarvis.core.config import SFTConfig

        cfg = SFTConfig()
        assert cfg.model_name == "Qwen/Qwen3-1.7B"
        assert cfg.use_lora is True
        assert cfg.lora_rank == 16
        assert cfg.min_pairs == 10

    def test_trainer_init(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer

        cfg = SFTConfig()
        trainer = SFTTrainer(cfg)
        assert trainer.config is cfg

    def test_target_modules_parsing(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer

        cfg = SFTConfig(target_modules="q_proj,v_proj,k_proj")
        trainer = SFTTrainer(cfg)
        assert trainer.target_module_list == ["q_proj", "v_proj", "k_proj"]


class TestSFTTrainerTrainOnPairs:
    def test_empty_pairs_skipped(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer

        trainer = SFTTrainer(SFTConfig())
        result = trainer.train_on_pairs([])
        assert result["status"] == "skipped"

    def test_too_few_pairs_skipped(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer

        trainer = SFTTrainer(SFTConfig(min_pairs=5))
        pairs = [{"input": "hi", "output": "hello"}]
        result = trainer.train_on_pairs(pairs)
        assert result["status"] == "skipped"
        assert "min_pairs" in result.get("reason", "")


class TestSFTTrainerTraceMining:
    def test_train_delegates_to_miner(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer

        trainer = SFTTrainer(SFTConfig(min_pairs=1))
        mock_store = MagicMock()

        with patch.object(trainer, "_mine_pairs", return_value=[]) as mock_mine:
            result = trainer.train(mock_store)
            mock_mine.assert_called_once_with(mock_store)
            assert result["status"] == "skipped"


class TestSFTTrainerTrainingModes:
    @staticmethod
    def _pairs():
        return [{"input": "hi", "output": "hello"}]

    def test_lora_mode_calls_trainer_with_lora_enabled(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer
        import openjarvis.learning.training.lora as lora_mod

        captured = {}

        class FakeTrainer:
            def __init__(self, config, *, model_name, use_lora):
                captured.update(
                    config=config, model_name=model_name, use_lora=use_lora
                )

            def train(self, pairs):
                return {"status": "completed", "mode": "lora", "adapter_path": "/a"}

        with (
            patch.object(lora_mod, "HAS_TORCH", True),
            patch.object(lora_mod, "LoRATrainer", FakeTrainer),
        ):
            trainer = SFTTrainer(
                SFTConfig(min_pairs=1, model_name="org/model", checkpoint_dir="ckpt")
            )
            result = trainer.train_on_pairs(self._pairs())

        assert result["status"] == "completed"
        assert result["adapter_path"] == "/a"
        assert captured["use_lora"] is True
        assert captured["model_name"] == "org/model"
        assert captured["config"].output_dir == "ckpt"

    def test_full_mode_calls_trainer_with_lora_disabled(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer
        import openjarvis.learning.training.lora as lora_mod

        captured = {}

        class FakeTrainer:
            def __init__(self, config, *, model_name, use_lora):
                captured.update(
                    config=config, model_name=model_name, use_lora=use_lora
                )

            def train(self, pairs):
                return {
                    "status": "completed",
                    "mode": "full",
                    "checkpoint_path": "/x/final",
                }

        with (
            patch.object(lora_mod, "HAS_TORCH", True),
            patch.object(lora_mod, "LoRATrainer", FakeTrainer),
        ):
            trainer = SFTTrainer(
                SFTConfig(
                    use_lora=False,
                    min_pairs=1,
                    model_name="org/model",
                    checkpoint_dir="out-dir",
                    lora_rank=8,
                    lora_alpha=12,
                    lora_dropout=0.1,
                    target_modules="q_proj,k_proj",
                    num_epochs=2,
                    batch_size=2,
                    learning_rate=1e-4,
                    max_seq_length=256,
                    use_4bit=True,
                    gradient_checkpointing=False,
                )
            )
            result = trainer.train_on_pairs(self._pairs())

        assert result["status"] == "completed"
        assert result["mode"] == "full"
        assert result["checkpoint_path"] == "/x/final"
        assert captured["use_lora"] is False
        assert captured["model_name"] == "org/model"
        cfg = captured["config"]
        assert cfg.output_dir == "out-dir"
        assert cfg.lora_rank == 8
        assert cfg.lora_alpha == 12
        assert cfg.lora_dropout == 0.1
        assert cfg.target_modules == ["q_proj", "k_proj"]
        assert cfg.num_epochs == 2
        assert cfg.batch_size == 2
        assert cfg.learning_rate == 1e-4
        assert cfg.max_seq_length == 256
        assert cfg.use_4bit is True
        assert cfg.gradient_checkpointing is False

    def test_full_mode_missing_torch_returns_error(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer
        import openjarvis.learning.training.lora as lora_mod

        with patch.object(lora_mod, "HAS_TORCH", False):
            trainer = SFTTrainer(SFTConfig(use_lora=False, min_pairs=1))
            result = trainer.train_on_pairs(self._pairs())
        assert result["status"] == "error"
        assert "torch" in result["reason"]

    def test_full_mode_trainer_exception_returns_error(self) -> None:
        from openjarvis.core.config import SFTConfig
        from openjarvis.learning.intelligence.sft_trainer import SFTTrainer
        import openjarvis.learning.training.lora as lora_mod

        class FailingTrainer:
            def __init__(self, config, *, model_name, use_lora):
                pass

            def train(self, pairs):
                raise RuntimeError("out of memory")

        with (
            patch.object(lora_mod, "HAS_TORCH", True),
            patch.object(lora_mod, "LoRATrainer", FailingTrainer),
        ):
            trainer = SFTTrainer(SFTConfig(use_lora=False, min_pairs=1))
            result = trainer.train_on_pairs(self._pairs())
        assert result["status"] == "error"
        assert "out of memory" in result["reason"]
