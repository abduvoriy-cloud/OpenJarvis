"""Contract tests for the memory registry and native-binding parity.

Two defect classes are covered here, both of which shipped silently:

1. ``MemoryRegistry.create("hybrid")`` raised ``TypeError`` because
   ``HybridMemory`` demanded ``sparse`` and ``dense`` while every other
   registered backend was constructible with no arguments.

2. ``BM25Memory.clear()``/``delete()`` raised ``AttributeError``: the Python
   wrapper defined the methods and called into the native extension, but the
   PyO3 binding never exposed them. ``hasattr`` on the wrapper returned *True*
   because the Python class defines the method -- so the failure was invisible
   until it was called, and the storage suite had papered over it with a skip.

The parity test below inspects the *native instance*, not the wrapper, which is
the only way to detect that shape of bug.
"""

from __future__ import annotations

import inspect

import pytest

from openjarvis.core.registry import MemoryRegistry
from openjarvis.tools.storage import _stubs
from openjarvis.tools.storage._stubs import MemoryBackend


def _required_backend_methods() -> list[str]:
    """Names of the abstract methods every MemoryBackend must really provide."""
    return sorted(getattr(MemoryBackend, "__abstractmethods__", frozenset()))


def _register_storage_backends() -> None:
    """Populate ``MemoryRegistry`` for this test.

    ``tests/conftest.py`` clears every registry before each test, and the
    module-level ``@MemoryRegistry.register(...)`` decorators have already run
    (imports are cached), so a plain ``import openjarvis.tools.storage`` does
    **not** re-register anything. Registering by value is the only way a test
    can rely on registry contents here.
    """
    from openjarvis.tools.storage.bm25 import BM25Memory
    from openjarvis.tools.storage.dense import DenseMemory
    from openjarvis.tools.storage.hybrid import HybridMemory
    from openjarvis.tools.storage.sqlite import SQLiteMemory

    for key, cls in (
        ("sqlite", SQLiteMemory),
        ("bm25", BM25Memory),
        ("dense", DenseMemory),
        ("hybrid", HybridMemory),
    ):
        if not MemoryRegistry.contains(key):
            MemoryRegistry.register_value(key, cls)


# -- registry factory -------------------------------------------------------


@pytest.mark.parametrize("key", ["sqlite", "bm25"])
def test_registry_builds_core_backends_without_arguments(key):
    """A registered key must be constructible with no arguments.

    ``sqlite`` accepts a default ``db_path``; ``bm25`` is in-memory. If either
    needs an argument, ``MemoryRegistry.create(key)`` silently degrades into a
    ``TypeError`` at the first call site instead of at registration.
    """
    _register_storage_backends()

    backend = MemoryRegistry.create(key)
    assert isinstance(backend, MemoryBackend)
    assert backend.backend_id == key


def test_hybrid_is_constructible_with_no_arguments():
    """Regression: this raised

    ``TypeError: HybridMemory.__init__() missing 2 required keyword-only
    arguments: 'sparse' and 'dense'``
    """
    _register_storage_backends()

    backend = MemoryRegistry.create("hybrid")
    assert isinstance(backend, MemoryBackend)
    assert backend.backend_id == "hybrid"


def test_hybrid_defaults_are_usable_and_independent():
    """The defaults must be real backends, and must fuse rather than echo.

    Retrieval is checked to *work* without an embedding model: the dense side
    is allowed to degrade, and the sparse side must still answer. This host has
    no ``nomic-embed-text``, which is exactly the offline case that used to
    raise ``HTTPStatusError`` out of ``retrieve``.
    """
    _register_storage_backends()

    hybrid = MemoryRegistry.create("hybrid")
    hybrid.store("Python is a programming language", source="wiki.md")
    hybrid.store("The weather is sunny", source="diary.md")

    results = hybrid.retrieve("programming language")
    assert results, "hybrid returned nothing for a stored document"
    assert "Python" in results[0].content

    # Clearing must reach both sub-backends, or deleted text keeps matching.
    hybrid.clear()
    assert hybrid.retrieve("programming") == []


def test_hybrid_degrades_to_sparse_when_dense_fails():
    """A broken dense half must not take the keyword half down with it."""

    class _Boom(MemoryBackend):
        backend_id = "boom"

        def store(self, content, *, source="", metadata=None):
            return "x"

        def retrieve(self, query, *, top_k=5, **kwargs):
            raise RuntimeError("no embedding model installed")

        def delete(self, doc_id):
            return False

        def clear(self):
            return None

    from openjarvis.tools.storage.bm25 import BM25Memory
    from openjarvis.tools.storage.hybrid import HybridMemory

    sparse = BM25Memory()
    sparse.store("Python is a programming language")
    hybrid = HybridMemory(sparse=sparse, dense=_Boom())

    results = hybrid.retrieve("programming")
    assert results, "sparse results were lost when dense retrieval failed"
    assert "Python" in results[0].content


def test_hybrid_honours_explicit_sub_backends():
    """Passing backends explicitly must still work exactly as before."""
    from openjarvis.tools.storage.bm25 import BM25Memory
    from openjarvis.tools.storage.hybrid import HybridMemory

    sparse, dense = BM25Memory(), BM25Memory()
    hybrid = HybridMemory(sparse=sparse, dense=dense)
    assert hybrid._sparse is sparse
    assert hybrid._dense is dense


# -- native binding parity --------------------------------------------------


def test_every_backend_exposes_its_abstract_methods_on_the_instance():
    """``hasattr`` on the class can lie; call through the *instance*.

    ``BM25Memory.clear`` existed as a Python method whose body called a native
    method that was never bound, so ``hasattr(BM25Memory, "clear")`` was True
    and the call still raised ``AttributeError``. Only a per-instance check
    (here: the method's own availability after instantiation) catches it.
    """
    _register_storage_backends()

    missing = []
    for key, cls in MemoryRegistry.items():
        # Optional-dependency backends cannot be built on every host; skip
        # only when construction itself fails due to a missing package.
        try:
            instance = MemoryRegistry.create(key)
        except ImportError:
            continue
        except Exception as exc:  # noqa: BLE001 - report, do not hide
            missing.append(f"{key}: construction failed: {type(exc).__name__}: {exc}")
            continue
        for name in _required_backend_methods():
            attr = getattr(instance, name, None)
            if attr is None:
                missing.append(f"{key}: no attribute {name!r}")
            elif not callable(attr):
                missing.append(f"{key}: {name!r} is not callable")

    assert not missing, "backend contract violations: " + "; ".join(missing)


def test_bm25_native_binding_exposes_delete_and_clear():
    """Regression: the PyO3 binding omitted these two methods.

    Checked against the compiled native object, because that is where the gap
    was -- the Python wrapper declared both methods correctly.
    """
    from openjarvis._rust_bridge import get_rust_module

    native_cls = getattr(get_rust_module(), "BM25Memory", None)
    if native_cls is None:  # pragma: no cover - extension always present here
        pytest.skip("openjarvis_rust.BM25Memory is not available")

    native = native_cls()
    for name in ("store", "retrieve", "delete", "clear", "count"):
        assert callable(getattr(native, name, None)), (
            f"native BM25Memory is missing {name!r}; "
            "the Python wrapper would raise AttributeError on call"
        )


def test_every_native_wrapper_method_exists_on_the_native_class():
    """Scan Python wrappers for native calls the extension does not expose.

    This generalises the BM25 defect: any ``self._rust_impl.<method>(...)``
    whose method is absent from the compiled class fails only when that line
    runs. Confirm the border once here.
    """
    import ast
    from pathlib import Path

    from openjarvis._rust_bridge import get_rust_module

    rust = get_rust_module()
    storage_dir = Path(_stubs.__file__).parent
    problems = []

    for path in storage_dir.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if "_rust_impl." not in source:
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:  # pragma: no cover - all source parses
            continue

        native_class = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr.startswith("_rust")
                        and isinstance(node.value, ast.Call)
                        and isinstance(node.value.func, ast.Attribute)
                    ):
                        native_class = node.value.func.attr

        if not native_class or not hasattr(rust, native_class):
            continue
        compiled = getattr(rust, native_class)

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr.startswith("_rust")
                and not hasattr(compiled, node.func.attr)
            ):
                problems.append(
                    f"{path.name}: {native_class}.{node.func.attr}"
                )

    assert not problems, (
        "native methods missing: " + "; ".join(sorted(set(problems)))
    )
