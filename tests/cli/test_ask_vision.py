"""CLI-level regression tests for validated, local-only vision requests."""

from __future__ import annotations

import base64
import importlib
from pathlib import Path
from typing import Any

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import Role
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.vision import provider as vision_provider_module

# Import the module (not the Click command attribute) so we can monkeypatch
# the names it looks up at call time.
_ask_mod = importlib.import_module("openjarvis.cli.ask")

# A minimal but valid 1x1 PNG so ``click.Path(exists=True)`` is satisfied and
# the bytes are deterministic.
_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class _RecordingEngine:
    """A fake engine that records the messages handed to ``generate()``."""

    def __init__(self) -> None:
        self.engine_id = "ollama"
        self._host = "http://127.0.0.1:11434"
        self.received: list[Any] = []

    def health(self) -> bool:
        return True

    def list_models(self) -> list[str]:
        return ["test-model"]

    def generate(self, messages, *, model=None, **kwargs):
        # Capture the exact Message objects the CLI built so the test can
        # assert the image bytes reached the engine boundary.
        self.received = list(messages)
        return {
            "content": "a 1x1 pixel",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            "model": "test-model",
            "finish_reason": "stop",
        }


def _patch_ask(
    monkeypatch,
    tmp_path: Path,
    *,
    engine_name: str,
    default_agent: str | None = None,
) -> _RecordingEngine:
    """Wire ``jarvis ask`` to a recording engine reported under ``engine_name``."""
    cfg = JarvisConfig()
    cfg.telemetry.db_path = str(tmp_path / "telemetry.db")
    # Keep memory context out of the picture so the user message we inspect is
    # the one the CLI built directly from the query + image.
    cfg.agent.context_from_memory = False
    if default_agent is not None:
        cfg.agent.default_agent = default_agent
    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)

    engine = _RecordingEngine()
    monkeypatch.setattr(
        _ask_mod, "resolve_engine", lambda *a, **kw: (engine_name, engine)
    )
    monkeypatch.setattr(_ask_mod, "discover_engines", lambda c: [(engine_name, engine)])
    monkeypatch.setattr(
        _ask_mod, "discover_models", lambda e: {engine_name: ["test-model"]}
    )
    if engine_name == "ollama":
        monkeypatch.setattr(
            vision_provider_module,
            "available_models",
            lambda _engine, _engine_key: [
                ModelCapabilities(
                    model_id="test-model",
                    engine_key="ollama",
                    local=True,
                    supports_vision=True,
                    source="test",
                )
            ],
        )
    return engine


def _write_png(tmp_path: Path) -> tuple[Path, str]:
    img = tmp_path / "pixel.png"
    img.write_bytes(_PNG_BYTES)
    return img, base64.b64encode(_PNG_BYTES).decode("ascii")


def test_image_reaches_local_vision_provider(monkeypatch, tmp_path: Path) -> None:
    engine = _patch_ask(monkeypatch, tmp_path, engine_name="ollama")
    img, expected_b64 = _write_png(tmp_path)

    result = CliRunner().invoke(
        cli,
        [
            "ask",
            "-i",
            str(img),
            "--no-context",
            "--agent",
            "",
            "--json",
            "describe this",
        ],
    )

    assert result.exit_code == 0, result.output
    # The CLI must call the existing instrumented engine through the local
    # capability-routed provider, preserving Ollama's Message.images payload.
    assert engine.received, "engine.generate() was never called"
    user_msgs = [m for m in engine.received if m.role == Role.USER]
    assert user_msgs, "no USER message reached the engine"
    assert user_msgs[-1].images == [expected_b64]
    assert '"actual_model": "test-model"' in result.output


def test_non_local_engine_is_rejected_before_image_inference(
    monkeypatch, tmp_path: Path
) -> None:
    engine = _patch_ask(monkeypatch, tmp_path, engine_name="openai")
    img, _expected_b64 = _write_png(tmp_path)

    result = CliRunner().invoke(
        cli,
        ["ask", "-i", str(img), "--no-context", "--agent", "", "describe this"],
    )

    assert result.exit_code != 0
    assert "requires a local inference engine" in result.output
    assert engine.received == []


def test_invalid_image_is_rejected_before_inference(
    monkeypatch, tmp_path: Path
) -> None:
    engine = _patch_ask(monkeypatch, tmp_path, engine_name="ollama")
    img = tmp_path / "not-an-image.png"
    img.write_bytes(b"not an image")

    result = CliRunner().invoke(
        cli,
        ["ask", "-i", str(img), "--no-context", "--agent", "", "describe this"],
    )

    assert result.exit_code != 0
    assert "unsupported image data" in result.output
    assert engine.received == []


def test_unavailable_vision_capability_is_reported_before_inference(
    monkeypatch, tmp_path: Path
) -> None:
    engine = _patch_ask(monkeypatch, tmp_path, engine_name="ollama")
    monkeypatch.setattr(
        vision_provider_module,
        "available_models",
        lambda _engine, _engine_key: [
            ModelCapabilities(
                model_id="text-only",
                engine_key="ollama",
                local=True,
                supports_vision=False,
                source="test",
            )
        ],
    )
    img, _expected_b64 = _write_png(tmp_path)

    result = CliRunner().invoke(
        cli,
        ["ask", "-i", str(img), "--no-context", "--agent", "", "describe this"],
    )

    assert result.exit_code != 0
    assert "no available local model has confirmed vision capability" in result.output
    assert engine.received == []


def test_explicit_agent_receives_validated_image(monkeypatch, tmp_path: Path) -> None:
    engine = _patch_ask(monkeypatch, tmp_path, engine_name="ollama")
    from openjarvis.agents.simple import SimpleAgent
    from openjarvis.core.registry import AgentRegistry

    # The shared test fixture clears registries between cases; restore the
    # already-implemented agent just as a fresh CLI process does at startup.
    AgentRegistry.register_value("simple", SimpleAgent)
    img, _expected_b64 = _write_png(tmp_path)

    result = CliRunner().invoke(
        cli,
        ["ask", "-i", str(img), "--no-context", "--agent", "simple", "describe this"],
    )

    assert result.exit_code == 0, result.output
    user_msgs = [m for m in engine.received if m.role == Role.USER]
    assert user_msgs[-1].images
    assert user_msgs[-1].images == engine.received[-1].images
    assert all("[Image attached to this request.]" not in m.text for m in user_msgs)
    assert "a 1x1 pixel" in result.output


def test_default_agent_receives_validated_image(
    monkeypatch, tmp_path: Path
) -> None:
    engine = _patch_ask(
        monkeypatch, tmp_path, engine_name="ollama", default_agent="simple"
    )
    from openjarvis.agents.simple import SimpleAgent
    from openjarvis.core.registry import AgentRegistry

    AgentRegistry.register_value("simple", SimpleAgent)
    img, expected_b64 = _write_png(tmp_path)

    result = CliRunner().invoke(
        cli,
        ["ask", "-i", str(img), "--no-context", "describe this"],
    )

    assert result.exit_code == 0, result.output
    user_msgs = [m for m in engine.received if m.role == Role.USER]
    assert user_msgs[-1].images == [expected_b64]
    assert "a 1x1 pixel" in result.output


def test_text_only_default_agent_has_no_image_payload(
    monkeypatch, tmp_path: Path
) -> None:
    engine = _patch_ask(
        monkeypatch, tmp_path, engine_name="ollama", default_agent="simple"
    )
    from openjarvis.agents.simple import SimpleAgent
    from openjarvis.core.registry import AgentRegistry

    AgentRegistry.register_value("simple", SimpleAgent)

    result = CliRunner().invoke(
        cli,
        ["ask", "--no-context", "say hello"],
    )

    assert result.exit_code == 0, result.output
    user_msgs = [m for m in engine.received if m.role == Role.USER]
    assert user_msgs[-1].images is None
    assert "a 1x1 pixel" in result.output


def test_local_engine_has_no_privacy_warning(monkeypatch, tmp_path: Path) -> None:
    _patch_ask(monkeypatch, tmp_path, engine_name="ollama")
    img, _ = _write_png(tmp_path)

    result = CliRunner().invoke(
        cli,
        ["ask", "-i", str(img), "--no-context", "--agent", "", "describe this"],
    )

    assert result.exit_code == 0, result.output
    assert "Privacy warning" not in result.output
