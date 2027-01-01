"""Shared fixtures — clear all registries and the event bus between tests."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Set BEFORE importing openjarvis.core.config: DEFAULT_CONFIG_DIR /
# DEFAULT_CONFIG_PATH are resolved once at import time (the install-script
# model, where OPENJARVIS_HOME is set before the process starts). Without
# this, the very first import of openjarvis.core.config in the session --
# this file imports it below, and it's transitively imported by nearly
# everything -- permanently binds those constants (and the ~45 modules that
# reference them) to the developer's real ~/.openjarvis for the rest of the
# run, so tests touching e.g. AgentConfigEvolver or LearningOrchestrator
# read/write real files under the developer's home directory (#787).
_MISSING = object()
_ORIGINAL_OPENJARVIS_HOME = os.environ.get("OPENJARVIS_HOME", _MISSING)
_ORIGINAL_OPENJARVIS_CONFIG = os.environ.get("OPENJARVIS_CONFIG", _MISSING)
_ORIGINAL_CREDENTIAL_BACKEND = os.environ.get(
    "OPENJARVIS_CREDENTIAL_BACKEND", _MISSING
)
_ORIGINAL_RESOURCE_MIN_FREE_RAM_MB = os.environ.get(
    "OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB", _MISSING
)
# Never pop a real browser window when a test drives `jarvis wake assist`
# through a wake event. Tests that exercise the HUD launcher set it to "1".
os.environ["OPENJARVIS_HUD_ON_WAKE"] = "0"
_TEST_HOME = Path(tempfile.mkdtemp(prefix="openjarvis-test-home-"))
_TEST_HOME_CLEANED = False
os.environ["OPENJARVIS_HOME"] = str(_TEST_HOME)
# An explicit config path takes precedence inside load_config(). It may point
# at a developer's real file even when OPENJARVIS_HOME is isolated, so remove
# it before config.py and its import-time constants are initialized.
os.environ.pop("OPENJARVIS_CONFIG", None)
# Never touch the developer's real OS keyring from the test suite. Tests that
# exercise the keyring backend inject a synthetic in-memory backend.
os.environ["OPENJARVIS_CREDENTIAL_BACKEND"] = "file"
# Keep the real-RAM admission gate out of tests that are not about resource
# admission: parallel pytest workers on a 16 GB host can dip below the 1 GB
# hard floor and make unrelated CLI/agent tests fail. Dedicated resource tests
# construct their own ResourcePolicy/probes (or set the env explicitly).
os.environ["OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB"] = "0"

from openjarvis.core.config import GpuInfo, HardwareInfo, load_config  # noqa: E402
from openjarvis.core.events import EventBus, reset_event_bus  # noqa: E402
from openjarvis.core.registry import (  # noqa: E402
    AgentRegistry,
    BenchmarkRegistry,
    ChannelRegistry,
    CompressionRegistry,
    ConnectorRegistry,
    EngineRegistry,
    FactStoreRegistry,
    MemoryRegistry,
    MinerRegistry,
    ModelRegistry,
    RouterPolicyRegistry,
    SkillRegistry,
    SpeechRegistry,
    ToolRegistry,
    TTSRegistry,
)


def _cleanup_test_home() -> None:
    """Restore import-time process state exactly once.

    A session fixture is not instantiated for ``--collect-only`` and may not
    be instantiated when collection fails.  Keep the cleanup in a normal
    function so both fixture teardown and pytest's unconditional unconfigure
    hook can call it safely.
    """
    global _TEST_HOME_CLEANED

    if _TEST_HOME_CLEANED:
        return
    _TEST_HOME_CLEANED = True

    load_config.cache_clear()
    shutil.rmtree(_TEST_HOME, ignore_errors=True)

    if _ORIGINAL_OPENJARVIS_HOME is _MISSING:
        os.environ.pop("OPENJARVIS_HOME", None)
    else:
        os.environ["OPENJARVIS_HOME"] = str(_ORIGINAL_OPENJARVIS_HOME)
    if _ORIGINAL_OPENJARVIS_CONFIG is _MISSING:
        os.environ.pop("OPENJARVIS_CONFIG", None)
    else:
        os.environ["OPENJARVIS_CONFIG"] = str(_ORIGINAL_OPENJARVIS_CONFIG)
    if _ORIGINAL_CREDENTIAL_BACKEND is _MISSING:
        os.environ.pop("OPENJARVIS_CREDENTIAL_BACKEND", None)
    else:
        os.environ["OPENJARVIS_CREDENTIAL_BACKEND"] = str(
            _ORIGINAL_CREDENTIAL_BACKEND
        )
    if _ORIGINAL_RESOURCE_MIN_FREE_RAM_MB is _MISSING:
        os.environ.pop("OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB", None)
    else:
        os.environ["OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB"] = str(
            _ORIGINAL_RESOURCE_MIN_FREE_RAM_MB
        )


def pytest_unconfigure(config: pytest.Config) -> None:
    """Clean up even when pytest never starts the session fixture."""
    _cleanup_test_home()


def _redirect_temp_root_if_needed(config: pytest.Config) -> None:
    """Point pytest at a writable temp root when the default one is unusable.

    Without this, a stale or foreign-owned ``<tempdir>/pytest-of-<user>`` makes
    every ``tmp_path`` test error at setup, so ``tests/memory`` could only run
    with a hand-passed ``--basetemp``. See :mod:`tests._pytest_temproot`.
    """
    if getattr(config.option, "basetemp", None):
        return  # an explicit --basetemp is the developer's decision
    if os.environ.get("PYTEST_DEBUG_TEMPROOT"):
        return  # already redirected deliberately

    from tests._pytest_temproot import substitute_temproot

    root, note = substitute_temproot()
    if root is None:
        return
    os.environ["PYTEST_DEBUG_TEMPROOT"] = str(root)
    config.issue_config_time_warning(UserWarning(note), stacklevel=2)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Adjust the temp and cache roots before pytest creates either one.

    ``tryfirst`` matters for the cache directory: the cache provider resolves
    ``cache_dir`` in its own ``pytest_configure``, so the ini value has to be
    replaced before that hook runs. Both redirects are no-ops on a healthy
    host. They live in one function because pytest only treats module-level
    ``pytest_*`` names as hook implementations.
    """
    _clear_ambient_git_config()
    _redirect_cache_dir_if_needed(config)
    _redirect_temp_root_if_needed(config)


def _clear_ambient_git_config() -> None:
    """Keep injected numbered Git config overrides out of the test process.

    Desktop runners can inject ``GIT_CONFIG_COUNT`` and numbered key/value
    variables for their own Git commands. If one value is absent, every Git
    subprocess in pytest fails with "missing config value". Tests that need a
    Git override must pass a complete environment to that subprocess instead.
    """
    for name in tuple(os.environ):
        if name == "GIT_CONFIG_COUNT" or name.startswith(
            ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
        ):
            os.environ.pop(name, None)


def _redirect_cache_dir_if_needed(config: pytest.Config) -> None:
    """Move pytest's cache directory when the checkout's copy is unwritable.

    Without this, every run emits two ``PytestCacheWarning`` lines and ``--lf``
    quietly stops working, because ``.pytest_cache`` was left behind by an
    elevated process this account cannot write to.
    """
    # ``-p no:cacheprovider`` removes both the option and the ini key; a
    # missing option must not turn pytest's startup into a traceback.
    try:
        if config.getoption("cacheclear", default=False):
            return  # the user asked for this directory; let it report the failure
        configured_raw = config.getini("cache_dir")
    except (ValueError, KeyError):  # pragma: no cover - cache provider disabled
        return

    from _pytest.pathlib import resolve_from_str

    from tests._pytest_temproot import substitute_cache_dir

    try:
        configured = resolve_from_str(configured_raw, config.rootpath)
    except Exception:  # pragma: no cover - unexpected ini value
        return
    alternate, note = substitute_cache_dir(
        configured,
        rootpath=config.rootpath,
    )
    if alternate is None:
        return

    # The only supported way to change it this late is the ini value the cache
    # provider is about to read. Keep it absolute so it cannot be re-resolved
    # against the checkout.
    config._inicache["cache_dir"] = str(alternate)
    config.issue_config_time_warning(UserWarning(note), stacklevel=2)


@pytest.fixture(scope="session", autouse=True)
def _cleanup_session_test_home():
    """Keep the import-time home alive through normal fixture teardown."""
    yield
    _cleanup_test_home()


@pytest.fixture(autouse=True)
def _no_update_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never let the CLI's PyPI update-check nag run during tests.

    ``check_for_updates`` writes its banner to stderr, which ``CliRunner``
    merges into ``result.output`` — polluting JSON/CSV output of any test
    that invokes a CLI command. It already self-disables when ``CI`` is
    set, but that only helps in CI; locally (e.g. a dev with a stale
    version-check cache and network access) it fires for real.
    """
    monkeypatch.setenv("OPENJARVIS_NO_UPDATE_CHECK", "1")


@pytest.fixture(autouse=True)
def _isolated_openjarvis_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """Re-assert OPENJARVIS_HOME and clear load_config()'s cache per test.

    Two related leaks (#787): (1) something changing OPENJARVIS_HOME
    without going through monkeypatch, so it never gets reverted for later
    tests -- re-asserting it here every test is a cheap defense regardless
    of cause; (2) load_config()'s functools.lru_cache(maxsize=1) serving a
    config computed under a *different* test's environment/monkeypatched
    values instead of the current test's.
    """
    monkeypatch.setenv("OPENJARVIS_HOME", str(_TEST_HOME))
    monkeypatch.delenv("OPENJARVIS_CONFIG", raising=False)
    monkeypatch.setenv("OPENJARVIS_CREDENTIAL_BACKEND", "file")
    load_config.cache_clear()
    yield
    load_config.cache_clear()


@pytest.fixture(autouse=True)
def _clean_registries() -> None:
    """Ensure each test starts with empty registries and a fresh event bus."""
    ModelRegistry.clear()
    EngineRegistry.clear()
    MemoryRegistry.clear()
    FactStoreRegistry.clear()
    MinerRegistry.clear()
    AgentRegistry.clear()
    ToolRegistry.clear()
    RouterPolicyRegistry.clear()
    BenchmarkRegistry.clear()
    ChannelRegistry.clear()
    SpeechRegistry.clear()
    CompressionRegistry.clear()
    ConnectorRegistry.clear()
    TTSRegistry.clear()
    SkillRegistry.clear()
    reset_event_bus()

    # Observed verifier health is process-global and persists in a snapshot under
    # OPENJARVIS_HOME. Clear both so one test's tool calls cannot make another
    # test's doctor report `HEALTHY`. The home here is the throwaway test home.
    from openjarvis.core.verifier_health import reset_verifier_health

    reset_verifier_health(remove_snapshots=True)

    # Observed model health is process-global too. A live/desktop workflow test
    # that records an observation would otherwise leave the default registry
    # populated for the next test, making the default-snapshot test order
    # dependent.
    from openjarvis.intelligence.model_health import reset_default_registry

    reset_default_registry(remove_snapshots=True)


@pytest.fixture(autouse=True)
def _detach_execution_history():
    """Keep the durable receipt store from leaking between tests.

    The server and CLI attach it explicitly; a test that forgets to detach
    would otherwise write its receipts into the next test's store. Detaching
    (and closing) here makes the process-wide attachment test-local by default.
    """
    from openjarvis.core.history import detach_history_store

    detach_history_store()
    yield
    store = detach_history_store()
    if store is not None:
        try:
            store.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Hardware fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def nvidia_gpu() -> GpuInfo:
    """NVIDIA A100 GPU fixture."""
    return GpuInfo(vendor="nvidia", name="NVIDIA A100-SXM4-80GB", vram_gb=80.0, count=1)


@pytest.fixture
def nvidia_consumer_gpu() -> GpuInfo:
    """NVIDIA consumer GPU fixture."""
    return GpuInfo(
        vendor="nvidia",
        name="NVIDIA GeForce RTX 4090",
        vram_gb=24.0,
        count=1,
    )


@pytest.fixture
def nvidia_multi_gpu() -> GpuInfo:
    """NVIDIA multi-GPU fixture."""
    return GpuInfo(vendor="nvidia", name="NVIDIA H100", vram_gb=80.0, count=4)


@pytest.fixture
def amd_gpu() -> GpuInfo:
    """AMD MI300X GPU fixture."""
    return GpuInfo(vendor="amd", name="AMD Instinct MI300X", vram_gb=192.0, count=1)


@pytest.fixture
def apple_gpu() -> GpuInfo:
    """Apple Silicon GPU fixture."""
    return GpuInfo(vendor="apple", name="Apple M4 Max", vram_gb=128.0, count=1)


@pytest.fixture
def hardware_nvidia(nvidia_gpu: GpuInfo) -> HardwareInfo:
    """Full NVIDIA hardware profile."""
    return HardwareInfo(
        platform="linux",
        cpu_brand="AMD EPYC 7763",
        cpu_count=64,
        ram_gb=512.0,
        gpu=nvidia_gpu,
    )


@pytest.fixture
def hardware_nvidia_consumer(nvidia_consumer_gpu: GpuInfo) -> HardwareInfo:
    """Consumer NVIDIA hardware profile."""
    return HardwareInfo(
        platform="linux",
        cpu_brand="Intel Core i9-14900K",
        cpu_count=24,
        ram_gb=64.0,
        gpu=nvidia_consumer_gpu,
    )


@pytest.fixture
def hardware_amd(amd_gpu: GpuInfo) -> HardwareInfo:
    """Full AMD hardware profile."""
    return HardwareInfo(
        platform="linux",
        cpu_brand="AMD EPYC 9654",
        cpu_count=96,
        ram_gb=768.0,
        gpu=amd_gpu,
    )


@pytest.fixture
def hardware_apple(apple_gpu: GpuInfo) -> HardwareInfo:
    """Apple Silicon hardware profile."""
    return HardwareInfo(
        platform="darwin",
        cpu_brand="Apple M4 Max",
        cpu_count=16,
        ram_gb=128.0,
        gpu=apple_gpu,
    )


@pytest.fixture
def hardware_cpu_only() -> HardwareInfo:
    """CPU-only hardware profile (no GPU)."""
    return HardwareInfo(
        platform="linux",
        cpu_brand="Intel Xeon E5-2686 v4",
        cpu_count=8,
        ram_gb=32.0,
        gpu=None,
    )


# ---------------------------------------------------------------------------
# Engine availability fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def has_ollama() -> bool:
    """Check if Ollama is running locally."""
    try:
        import httpx

        resp = httpx.get("http://localhost:11434/api/tags", timeout=2.0)
        return resp.status_code == 200
    except Exception:
        return False


@pytest.fixture
def has_vllm() -> bool:
    """Check if vLLM is running locally."""
    try:
        import httpx

        resp = httpx.get("http://localhost:8000/v1/models", timeout=2.0)
        return resp.status_code == 200
    except Exception:
        return False


@pytest.fixture
def has_llamacpp() -> bool:
    """Check if llama.cpp server is running locally."""
    try:
        import httpx

        resp = httpx.get("http://localhost:8080/v1/models", timeout=2.0)
        return resp.status_code == 200
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Cloud API key fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def has_openai_key() -> bool:
    """Check if OPENAI_API_KEY is set."""
    return bool(os.environ.get("OPENAI_API_KEY"))


@pytest.fixture
def has_anthropic_key() -> bool:
    """Check if ANTHROPIC_API_KEY is set."""
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


@pytest.fixture
def has_gemini_key() -> bool:
    """Check if GEMINI_API_KEY or GOOGLE_API_KEY is set."""
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))


# ---------------------------------------------------------------------------
# Mock engine factory
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_engine():
    """Factory for mock InferenceEngine instances."""

    def _factory(
        engine_id: str = "mock",
        model_response: str = "Hello!",
        tool_calls: list | None = None,
        models: list[str] | None = None,
    ) -> MagicMock:
        engine = MagicMock()
        engine.engine_id = engine_id
        engine.health.return_value = True
        engine.list_models.return_value = models or ["test-model"]

        result = {
            "content": model_response,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "model": "test-model",
            "finish_reason": "stop",
        }
        if tool_calls:
            result["tool_calls"] = tool_calls
            result["finish_reason"] = "tool_calls"
        engine.generate.return_value = result
        return engine

    return _factory


@pytest.fixture
def event_bus() -> EventBus:
    """Fresh EventBus with history recording enabled."""
    return EventBus(record_history=True)


# ---------------------------------------------------------------------------
# Mining sidecar fixtures (shared across tests/mining/ and tests/engine/)
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_sidecar_payload() -> dict:
    """A valid vllm-pearl sidecar payload with all expected fields."""
    return {
        "provider": "vllm-pearl",
        "vllm_endpoint": "http://127.0.0.1:8000/v1",
        "model": "pearl-ai/Llama-3.3-70B-Instruct-pearl",
        "gateway_url": "http://127.0.0.1:8337",
        "gateway_metrics_url": "http://127.0.0.1:8339",
        "container_id": "abc123def456",
        "wallet_address": "prl1qexampleaddress",
        "started_at": 1714867200,
    }


@pytest.fixture
def sidecar_path(tmp_path: Path) -> Path:
    """Path to a (not-yet-written) mining sidecar JSON file."""
    return tmp_path / "mining.json"


@pytest.fixture
def written_sidecar(sidecar_path: Path, sample_sidecar_payload: dict) -> Path:
    """A written mining sidecar JSON file; returns the path."""
    sidecar_path.write_text(json.dumps(sample_sidecar_payload))
    return sidecar_path
