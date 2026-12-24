"""A configured memory backend must not fail silently.

``jarvis ask``, the SDK and ``SystemBuilder`` all instantiate
``memory.default_backend``. They used to swallow every failure, so a backend
that could not be opened produced a turn with no memory and no signal -
indistinguishable from a store that simply had no matching document. They also
disagreed: one passed ``db_path`` only to sqlite, the other to every backend,
which raised ``TypeError`` for ``bm25``.

These tests pin the shared implementation in
``openjarvis.tools.storage.resolve``.
"""

from __future__ import annotations

import logging

import pytest

from openjarvis.core.config import JarvisConfig, MemoryConfig
from openjarvis.core.registry import MemoryRegistry
from openjarvis.tools.storage.resolve import (
    reset_memory_backend_warnings,
    resolve_memory_backend,
)


@pytest.fixture(autouse=True)
def _sqlite_registered():
    import openjarvis.tools.storage  # noqa: F401 - registers the built-in backends
    from openjarvis.tools.storage.sqlite import SQLiteMemory

    if not MemoryRegistry.contains("sqlite"):
        MemoryRegistry.register_value("sqlite", SQLiteMemory)
    reset_memory_backend_warnings()
    yield
    reset_memory_backend_warnings()


def _config(db_path, backend: str = "sqlite") -> JarvisConfig:
    config = JarvisConfig()
    config.memory = MemoryConfig(default_backend=backend, db_path=str(db_path))
    return config


def test_a_working_backend_is_returned(tmp_path):
    backend = resolve_memory_backend(_config(tmp_path / "memory.db"))

    assert backend is not None
    # An empty store is a valid store: zero hits, not "unavailable".
    assert backend.retrieve("anything", top_k=3) == []
    close = getattr(backend, "close", None)
    if callable(close):
        close()


def test_a_backend_that_cannot_open_is_reported(tmp_path, caplog):
    """A directory is not a database - sqlite refuses it."""
    not_a_db = tmp_path / "not-a-db"
    not_a_db.mkdir()

    with caplog.at_level(logging.WARNING, logger="openjarvis.tools.storage.resolve"):
        backend = resolve_memory_backend(_config(not_a_db), purpose="memory context")

    assert backend is None
    messages = [r.getMessage() for r in caplog.records]
    assert any("could not be opened" in m for m in messages), messages
    assert any("disabled for this run" in m for m in messages), messages
    # The reason and the path must be in the message, or the user cannot act.
    assert any(str(not_a_db) in m for m in messages), messages


def test_the_same_failure_is_reported_once(tmp_path, caplog):
    not_a_db = tmp_path / "not-a-db"
    not_a_db.mkdir()
    config = _config(not_a_db)

    with caplog.at_level(logging.WARNING, logger="openjarvis.tools.storage.resolve"):
        resolve_memory_backend(config)
        resolve_memory_backend(config)
        resolve_memory_backend(config)

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1, [r.getMessage() for r in warnings]


def test_an_unknown_backend_names_what_is_available(caplog):
    config = _config("unused.db", backend="sqlite_typo")

    with caplog.at_level(logging.WARNING, logger="openjarvis.tools.storage.resolve"):
        backend = resolve_memory_backend(config)

    assert backend is None
    message = "\n".join(r.getMessage() for r in caplog.records)
    assert "sqlite_typo" in message
    assert "not available" in message
    assert "sqlite" in message  # the available list, so the typo is visible


def test_a_non_sqlite_backend_is_not_given_a_path(tmp_path):
    """The builder's TypeError: bm25's constructor takes no arguments."""

    class _NoArgsBackend:
        def __init__(self):
            self.received = ()

    MemoryRegistry.register_value("noargs", _NoArgsBackend)
    reset_memory_backend_warnings()

    backend = resolve_memory_backend(
        _config(tmp_path / "memory.db", backend="noargs")
    )

    assert isinstance(backend, _NoArgsBackend)


def test_warn_false_keeps_a_probe_silent(tmp_path, caplog):
    not_a_db = tmp_path / "not-a-db"
    not_a_db.mkdir()

    with caplog.at_level(logging.WARNING, logger="openjarvis.tools.storage.resolve"):
        backend = resolve_memory_backend(_config(not_a_db), warn=False)

    assert backend is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_an_empty_backend_name_is_reported(caplog):
    config = _config("unused.db", backend="")

    with caplog.at_level(logging.WARNING, logger="openjarvis.tools.storage.resolve"):
        backend = resolve_memory_backend(config)

    assert backend is None
    assert any("empty" in r.getMessage() for r in caplog.records)
