"""Regression tests for Ollama ``keep_alive`` (model residency across turns).

Why: Ollama unloads a model 5 minutes after the last request by default. On
this host (RTX 2050, 4 GB) the reload was measured at 5.2-11.4 s and voice
turns arrive minutes apart, so every pause re-paid the load. ``keep_alive`` is
sent on every request body now.

``keep_alive`` is one of the few Ollama fields that lives at the TOP level of
the body rather than inside ``options``, and ``generate``/``stream``/
``stream_full`` each build their own payload -- so all three need pinning.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from openjarvis.core.types import Message, Role
from openjarvis.engine.ollama import (
    OllamaEngine,
    _apply_keep_alive,
    _default_keep_alive,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("JARVIS_OLLAMA_KEEP_ALIVE", raising=False)
    monkeypatch.delenv("JARVIS_OLLAMA_SWAP_KEEP_ALIVE", raising=False)
    yield


def _capture_transport(seen: list[dict]) -> httpx.MockTransport:
    """Record every request body and answer like a minimal Ollama."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if b'"stream": true' in request.content or b'"stream":true' in request.content:
            body = (
                '{"message": {"content": "hi"}, "done": true, '
                '"prompt_eval_count": 1, "eval_count": 1}\n'
            )
            return httpx.Response(200, text=body)
        return httpx.Response(
            200,
            json={
                "message": {"content": "hi"},
                "prompt_eval_count": 1,
                "eval_count": 1,
                "done": True,
            },
        )

    return httpx.MockTransport(handler)


# --------------------------------------------------------------------------
# The default itself
# --------------------------------------------------------------------------


def test_default_keep_alive_is_not_ollama_five_minutes():
    """A voice assistant must outlive Ollama's 5-minute unload window."""
    assert _default_keep_alive() == "30m"


def test_keep_alive_is_overridable_by_env(monkeypatch):
    """Operators on tight VRAM must be able to shorten or disable it."""
    monkeypatch.setenv("JARVIS_OLLAMA_KEEP_ALIVE", "5m")
    assert _default_keep_alive() == "5m"

    monkeypatch.setenv("JARVIS_OLLAMA_KEEP_ALIVE", "0")
    assert _default_keep_alive() == "0"


# --------------------------------------------------------------------------
# The helper
# --------------------------------------------------------------------------


def test_explicit_keep_alive_wins_over_the_default():
    payload: dict = {}
    _apply_keep_alive(payload, {"keep_alive": "1h"})
    assert payload["keep_alive"] == "1h"


def test_explicit_zero_is_respected_not_treated_as_missing():
    """``0`` means 'unload now'; a falsy check would silently overwrite it."""
    payload: dict = {}
    _apply_keep_alive(payload, {"keep_alive": 0})
    assert payload["keep_alive"] == 0


def test_the_default_is_applied_when_absent():
    payload: dict = {}
    _apply_keep_alive(payload, {})
    assert payload["keep_alive"] == "30m"


# --------------------------------------------------------------------------
# Every request path actually sends it
# --------------------------------------------------------------------------


def test_generate_sends_keep_alive_at_top_level():
    seen: list[dict] = []
    engine = OllamaEngine(host="http://localhost:11434")
    engine._client = httpx.Client(
        base_url="http://localhost:11434", transport=_capture_transport(seen)
    )

    engine.generate(
        [Message(role=Role.USER, content="hi")], model="qwen3.5:2b", max_tokens=8
    )

    assert seen, "no request was made"
    body = seen[0]
    assert body["keep_alive"] == "30m"
    # Not inside options: Ollama would ignore it there.
    assert "keep_alive" not in body.get("options", {})


def test_stream_sends_keep_alive():
    seen: list[dict] = []
    engine = OllamaEngine(host="http://localhost:11434")
    engine._async_transport = _capture_transport(seen)

    async def drain():
        async for _ in engine.stream(
            [Message(role=Role.USER, content="hi")], model="qwen3.5:2b"
        ):
            pass

    # pytest-asyncio is not a dependency of this project; the engine's async
    # surface is already exercised through asyncio.run in tests/engine.
    asyncio.run(drain())

    assert seen[0]["keep_alive"] == "30m"


def test_stream_full_sends_keep_alive():
    seen: list[dict] = []
    engine = OllamaEngine(host="http://localhost:11434")
    engine._async_transport = _capture_transport(seen)

    async def drain():
        async for _ in engine.stream_full(
            [Message(role=Role.USER, content="hi")], model="qwen3.5:2b"
        ):
            pass

    asyncio.run(drain())

    assert seen[0]["keep_alive"] == "30m"


def test_caller_can_override_on_a_single_request():
    seen: list[dict] = []
    engine = OllamaEngine(host="http://localhost:11434")
    engine._client = httpx.Client(
        base_url="http://localhost:11434", transport=_capture_transport(seen)
    )

    engine.generate(
        [Message(role=Role.USER, content="hi")],
        model="qwen3.5:2b",
        max_tokens=8,
        keep_alive="0",
    )

    assert seen[0]["keep_alive"] == "0"


# --------------------------------------------------------------------------
# A swap-in must not camp in VRAM (Phase 11)
# --------------------------------------------------------------------------


def test_a_swap_model_gets_the_short_keep_alive():
    """A model swapped in for one step must release VRAM back to the configured one.

    Otherwise one ``code`` step that needs the 9B leaves a 6.7 GB model
    resident for 30 minutes, evicting the configured 2B for the next request.
    """
    payload = {"model": "qwen3.5:9b"}
    _apply_keep_alive(payload, {}, preferred_model="qwen3.5:2b")
    assert payload["keep_alive"] == "5m"


def test_the_configured_model_keeps_the_long_keep_alive():
    payload = {"model": "qwen3.5:2b"}
    _apply_keep_alive(payload, {}, preferred_model="qwen3.5:2b")
    assert payload["keep_alive"] == "30m"


def test_a_tagless_preferred_id_still_matches_its_latest_tag():
    """``qwen3.5`` in config and ``qwen3.5:latest`` from the engine are one file."""
    payload = {"model": "qwen3.5:latest"}
    _apply_keep_alive(payload, {}, preferred_model="qwen3.5")
    assert payload["keep_alive"] == "30m"


def test_a_different_size_tag_is_a_swap_not_the_preferred_model():
    payload = {"model": "qwen3.5:2b"}
    _apply_keep_alive(payload, {}, preferred_model="qwen3.5:9b")
    assert payload["keep_alive"] == "5m"


def test_a_swap_keep_alive_is_overridable_by_env(monkeypatch):
    monkeypatch.setenv("JARVIS_OLLAMA_SWAP_KEEP_ALIVE", "1m")
    payload = {"model": "qwen3.5:9b"}
    _apply_keep_alive(payload, {}, preferred_model="qwen3.5:2b")
    assert payload["keep_alive"] == "1m"


def test_explicit_keep_alive_still_wins_over_the_swap_policy():
    payload = {"model": "qwen3.5:9b"}
    _apply_keep_alive(payload, {"keep_alive": "1h"}, preferred_model="qwen3.5:2b")
    assert payload["keep_alive"] == "1h"


def test_prefer_model_reaches_a_generate_request():
    seen: list[dict] = []
    engine = OllamaEngine(host="http://localhost:11434")
    engine._client = httpx.Client(
        base_url="http://localhost:11434", transport=_capture_transport(seen)
    )
    engine.prefer_model("qwen3.5:2b")

    engine.generate(
        [Message(role=Role.USER, content="hi")], model="qwen3.5:9b", max_tokens=8
    )

    assert seen[0]["keep_alive"] == "5m"


def test_swap_keep_alive_default_is_short():
    from openjarvis.engine.ollama import _swap_keep_alive

    assert _swap_keep_alive() == "5m"
