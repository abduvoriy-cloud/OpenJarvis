"""Keep pre-existing HACKLESS tests fast; Tier 1 adapter tests use real tools."""

from __future__ import annotations

import pytest

import openjarvis.hackless.engines as engines_mod


@pytest.fixture(autouse=True)
def _isolate_external_tools(request, monkeypatch):
    if "test_tier1_adapters" in request.module.__name__:
        return
    monkeypatch.setattr(engines_mod, "_resolve_tool", lambda name: None)
