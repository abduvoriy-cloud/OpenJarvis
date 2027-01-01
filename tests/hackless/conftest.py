"""Keep pre-existing HACKLESS tests fast; Tier 1/2 adapter tests use real tools."""

from __future__ import annotations

import pytest

import openjarvis.hackless.engines as engines_mod


@pytest.fixture(autouse=True)
def _isolate_external_tools(request, monkeypatch):
    module = request.module.__name__.rsplit(".", 1)[-1]
    if module in ("test_tier1_adapters", "test_tier2_adapters"):
        return
    monkeypatch.setattr(engines_mod, "_resolve_tool", lambda name: None)
    monkeypatch.setattr(engines_mod, "_resolve_zap", lambda: None)
