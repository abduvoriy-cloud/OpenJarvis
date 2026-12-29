"""Optional import failures must be logged by actual package initialization."""

from __future__ import annotations

import importlib
import importlib.util
import logging

import pytest


@pytest.mark.parametrize(
    "package_name,target,message",
    [
        (
            "openjarvis.tools",
            "openjarvis.tools.calculator",
            "Optional tool calculator not loaded",
        ),
        (
            "openjarvis.tools.storage",
            "openjarvis.tools.storage.faiss_backend",
            "Optional storage backend faiss_backend not loaded",
        ),
    ],
)
def test_package_initialization_logs_optional_import_failure(
    package_name, target, message, monkeypatch, caplog
):
    package = importlib.import_module(package_name)
    original_import = importlib.import_module
    attempted = []

    def controlled_import(name, package=None):
        resolved = (
            importlib.util.resolve_name(name, package) if name.startswith(".") else name
        )
        attempted.append(resolved)
        if resolved == target:
            raise ImportError("simulated optional dependency failure")
        return original_import(name, package)

    monkeypatch.setattr(importlib, "import_module", controlled_import)
    with caplog.at_level(logging.DEBUG, logger=package_name):
        importlib.reload(package)

    assert target in attempted
    assert any(
        message in record.getMessage()
        and "simulated optional dependency failure" in record.getMessage()
        for record in caplog.records
    )
    assert attempted.index(target) < len(attempted) - 1


@pytest.mark.parametrize(
    "key,module_name,target,message",
    [
        (
            "faster-whisper",
            "faster_whisper",
            "openjarvis.speech.faster_whisper",
            "Optional speech backend faster_whisper not loaded",
        ),
        (
            "cartesia",
            "cartesia_tts",
            "openjarvis.speech.cartesia_tts",
            "Optional speech backend cartesia_tts not loaded",
        ),
    ],
)
def test_lazy_speech_loader_logs_optional_import_failure(
    key, module_name, target, message, monkeypatch, caplog
):
    """Speech backends are lazy: the requested one must log its own failure."""

    import openjarvis.speech as speech_package

    original_import = importlib.import_module
    attempted = []

    def controlled_import(name, package=None):
        resolved = (
            importlib.util.resolve_name(name, package) if name.startswith(".") else name
        )
        attempted.append(resolved)
        if resolved == target:
            raise ImportError("simulated optional dependency failure")
        return original_import(name, package)

    monkeypatch.setattr(importlib, "import_module", controlled_import)
    loader = (
        speech_package.ensure_stt_backend
        if module_name in speech_package.STT_BACKEND_MODULES.values()
        else speech_package.ensure_tts_backend
    )
    with caplog.at_level(logging.DEBUG, logger="openjarvis.speech"):
        loaded = loader(key)

    assert loaded is False
    assert target in attempted
    assert any(
        message in record.getMessage()
        and "simulated optional dependency failure" in record.getMessage()
        for record in caplog.records
    )


def test_speech_package_initialization_stays_lazy(monkeypatch, caplog):
    """Reloading the package must not eagerly import every speech backend."""

    package = importlib.import_module("openjarvis.speech")
    original_import = importlib.import_module
    attempted = []

    def controlled_import(name, package=None):
        resolved = (
            importlib.util.resolve_name(name, package) if name.startswith(".") else name
        )
        attempted.append(resolved)
        return original_import(name, package)

    monkeypatch.setattr(importlib, "import_module", controlled_import)
    with caplog.at_level(logging.DEBUG, logger="openjarvis.speech"):
        importlib.reload(package)

    assert not any(item.startswith("openjarvis.speech.") for item in attempted)


def test_optional_loader_does_not_swallow_programming_errors(monkeypatch):
    import openjarvis.tools as package

    original_import = importlib.import_module

    def broken_import(name, package=None):
        if name == "openjarvis.tools.calculator":
            raise RuntimeError("programming error")
        return original_import(name, package)

    monkeypatch.setattr(importlib, "import_module", broken_import)
    with pytest.raises(RuntimeError, match="programming error"):
        importlib.reload(package)
