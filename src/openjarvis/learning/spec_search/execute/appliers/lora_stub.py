"""Backward-compatible import path for the LoRA fine-tuning applier.

The op used to be refused by a stub here; it now has a real implementation in
:mod:`openjarvis.learning.spec_search.execute.appliers.lora_finetune`. Keep
this module so older imports of ``LoraStubApplier`` / ``lora_stub`` resolve
to the real applier.
"""

from __future__ import annotations

from openjarvis.learning.spec_search.execute.appliers.lora_finetune import (
    LoraFinetuneApplier,
)

LoraStubApplier = LoraFinetuneApplier

__all__ = ["LoraFinetuneApplier", "LoraStubApplier"]
