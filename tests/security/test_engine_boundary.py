"""P0-12 — the local/cloud boundary in engine selection.

What is pinned here, and why
----------------------------
``get_engine(config, None)`` is used by ``jarvis serve``, ``jarvis ask``
(without ``--engine``) and ``sdk.py``. It used to substitute *any* healthy
engine when the default was unavailable. A cloud engine counts as healthy as
soon as one provider client exists, and that client exists because its API key
is in the environment — so on a local-default install with a cloud key set, a
stopped local engine was enough to send a prompt to a paid provider.

The implicit fallback now stays inside the default engine's local/cloud class
and fails closed with a reason when no same-class engine is available. An
explicit ``engine_key`` (and a default that itself names a cloud engine) still
works, because choosing cloud is then a consent decision rather than a
recovery guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from openjarvis.core.registry import EngineRegistry
from openjarvis.engine._discovery import get_engine, resolve_engine
from openjarvis.engine._stubs import InferenceEngine


class _FakeEngine(InferenceEngine):
    """Minimal engine whose health is fixed, so no probe touches the network."""

    def __init__(self, *, up: bool, cloud: bool, engine_id: str) -> None:
        self._up = up
        self.is_cloud = cloud
        self.engine_id = engine_id
        self._host = f"fake://{engine_id}"

    def health(self) -> bool:
        return self._up

    def list_models(self):
        return ["model-a"]

    def generate(self, messages, **kwargs):  # pragma: no cover - never called
        raise AssertionError("generation must not run in a selection test")

    def stream(self, messages, **kwargs):  # pragma: no cover - never called
        raise AssertionError("generation must not run in a selection test")


@dataclass
class _EngineConfig:
    default: str = "localbox"
    ollama_host: str = ""
    vllm_host: str = ""
    llamacpp_host: str = ""
    sglang_host: str = ""
    mlx_host: str = ""
    lmstudio_host: str = ""
    exo_host: str = ""
    nexa_host: str = ""
    uzu_host: str = ""
    apple_fm_host: str = ""
    lemonade_host: str = ""
    gemma_cpp: object = field(default_factory=object)
    afm: object = field(default_factory=object)


@dataclass
class _Intelligence:
    preferred_engine: str = ""
    default_model: str = ""
    provider: str = ""


@dataclass
class _Config:
    engine: _EngineConfig = field(default_factory=_EngineConfig)
    intelligence: _Intelligence = field(default_factory=_Intelligence)


@pytest.fixture
def registry():
    """Swap in a two-engine registry, then restore the real one."""
    saved = {key: EngineRegistry.get(key) for key in EngineRegistry.keys()}
    EngineRegistry.clear()
    try:
        yield EngineRegistry
    finally:
        EngineRegistry.clear()
        for key, value in saved.items():
            EngineRegistry.register_value(key, value)


def _register(registry, *, local_up: bool, cloud_up: bool) -> None:
    registry.register_value(
        "localbox", lambda: _FakeEngine(up=local_up, cloud=False, engine_id="localbox")
    )
    registry.register_value(
        "cloudup", lambda: _FakeEngine(up=cloud_up, cloud=True, engine_id="cloudup")
    )


def test_explicit_local_engine_beats_a_healthy_cloud_engine(registry):
    """An explicit key is authoritative: a cross-boundary substitution must not happen."""
    _register(registry, local_up=False, cloud_up=True)

    assert get_engine(_Config(), "localbox") is None


def test_local_default_is_used_when_it_is_healthy(registry):
    _register(registry, local_up=True, cloud_up=True)

    resolved = get_engine(_Config(), None)

    assert resolved is not None
    assert resolved[0] == "localbox"


def test_default_fallback_never_crosses_to_cloud(registry):
    """A down local default plus a healthy cloud engine must fail closed.

    This is the measured "unexpected cloud usage" path: ``jarvis serve`` and
    plain ``jarvis ask`` call ``get_engine(config, None)``.
    """
    _register(registry, local_up=False, cloud_up=True)

    resolution = resolve_engine(_Config(), None)

    assert resolution.engine is None
    assert get_engine(_Config(), None) is None
    assert "refusing to fall back" in resolution.reason
    assert "localbox" in resolution.reason
    assert "cloudup" in resolution.reason


def test_unknown_default_never_falls_back_to_cloud(registry):
    """No configured default is treated as local, not as "anything goes"."""
    _register(registry, local_up=False, cloud_up=True)
    config = _Config()
    config.engine.default = ""

    resolution = resolve_engine(config, None)

    assert resolution.engine is None
    assert "refusing to fall back" in resolution.reason


def test_explicit_cloud_engine_key_is_honoured(registry):
    """Choosing cloud explicitly is consent, so it must keep working."""
    _register(registry, local_up=False, cloud_up=True)

    resolved = get_engine(_Config(), "cloudup")

    assert resolved is not None
    assert resolved[0] == "cloudup"
    assert getattr(resolved[1], "is_cloud", False) is True


def test_explicit_cloud_default_falls_back_within_cloud(registry):
    """An explicitly-cloud default may use another cloud engine."""
    registry.register_value(
        "clouddown", lambda: _FakeEngine(up=False, cloud=True, engine_id="clouddown")
    )
    registry.register_value(
        "cloudbackup",
        lambda: _FakeEngine(up=True, cloud=True, engine_id="cloudbackup"),
    )
    registry.register_value(
        "localbox", lambda: _FakeEngine(up=True, cloud=False, engine_id="localbox")
    )
    config = _Config()
    config.engine.default = "clouddown"

    resolved = get_engine(config, None)

    assert resolved is not None
    assert resolved[0] == "cloudbackup"


def test_no_engine_at_all_is_reported_as_unavailable(registry):
    """Fail closed: nothing healthy means no engine, never an exception."""
    _register(registry, local_up=False, cloud_up=False)

    assert get_engine(_Config(), None) is None
    assert get_engine(_Config(), "localbox") is None


def test_unknown_engine_key_is_not_substituted(registry):
    _register(registry, local_up=True, cloud_up=True)

    assert get_engine(_Config(), "not-registered") is None


def test_model_requirement_skips_engines_that_cannot_serve_it(registry):
    """``can_serve`` keeps a fallback from being chosen for the wrong model."""

    class _CloudThatServesOneModel(_FakeEngine):
        def __init__(self) -> None:
            super().__init__(up=True, cloud=True, engine_id="cloudup")

        def can_serve(self, model: str) -> bool:
            return model == "different-model"

    registry.register_value(
        "localbox", lambda: _FakeEngine(up=False, cloud=False, engine_id="localbox")
    )
    registry.register_value("cloudup", _CloudThatServesOneModel)

    assert get_engine(_Config(), None, model="model-a") is None


# -- the audit report no longer warns about a crossing that cannot happen ----


def _report_ids(config, root):
    from openjarvis.security.data_boundary_audit import build_data_boundary_report

    return {f.id for f in build_data_boundary_report(config, root).findings}


def test_audit_no_longer_flags_an_implicit_cloud_fallback(tmp_path, monkeypatch):
    """A present cloud key is not a risk while the default engine is local.

    The old ``cloud-inference-fallback-reachable`` finding described a real
    defect; after the fail-closed fallback it would be a false alarm, so it is
    gone. This test pins the absence so the warning cannot quietly return.
    """
    from openjarvis.core.config import JarvisConfig

    for name in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENROUTER_API_KEY",
        "ATLASCLOUD_API_KEY",
        "MINIMAX_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_CODEX_API_KEY",
        "NIM_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-not-a-real-key")

    config = JarvisConfig()
    config.engine.default = "ollama"
    config.intelligence.preferred_engine = ""

    assert "cloud-inference-fallback-reachable" not in _report_ids(config, tmp_path)


def test_audit_still_reports_an_explicit_cloud_default(tmp_path, monkeypatch):
    from openjarvis.core.config import JarvisConfig

    monkeypatch.setenv("OPENAI_API_KEY", "dummy-not-a-real-key")
    config = JarvisConfig()
    config.engine.default = "cloud"
    config.intelligence.preferred_engine = ""

    ids = _report_ids(config, tmp_path)
    assert "cloud-default-engine-configured" in ids
    assert "cloud-inference-fallback-reachable" not in ids
