"""Regression tests for the GUI startup crash.

``ValueError: Only an imported built-in tool can register a verifier`` killed
``jarvis serve`` at import time whenever a tool module was loaded a second time
under a non-canonical package path (duplicate tree on ``sys.path``, stale
editable + installed copies, a namespace-package import).

The contract these tests pin down:

1. The strict registrar still refuses untrusted classes -- trust is unchanged.
2. Import-time registration can never take the process down.
3. A tool whose verifier failed to register stays honest: ``NOT_VERIFIED``.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
import textwrap

import pytest

from openjarvis.core import verification


@pytest.fixture(autouse=True)
def _restore_verifier_problems():
    """Undo this module's deliberate process-global writes.

    Two tests here register verifiers that are *supposed* to be refused, which
    appends to ``_VERIFIER_REGISTRATION_PROBLEMS``. That list is process-global
    and never reset, so without this fixture ``jarvis doctor`` reports a
    "registration problem" warning for every later test in the same process --
    making the suite order-dependent even though each test is correct alone.
    """
    snapshot = verification.verifier_registration_problems()
    yield
    problems = verification._VERIFIER_REGISTRATION_PROBLEMS
    problems.clear()
    problems.extend(snapshot)


def test_strict_registrar_still_rejects_untrusted_classes():
    # ``calculator`` is on the audited allowlist now, so it can no longer stand
    # in for "untrusted". ``think`` echoes input, needs no verifier, and is
    # deliberately not allowlisted.
    from openjarvis.tools.think import ThinkTool

    with pytest.raises(ValueError, match="not on the audited"):
        verification._register_builtin_verifier(
            ThinkTool, "verify", "think.read_back"
        )


def test_error_message_names_the_failing_condition():
    from openjarvis.tools.think import ThinkTool

    with pytest.raises(ValueError) as excinfo:
        verification._register_builtin_verifier(
            ThinkTool, "verify", "think.read_back"
        )
    message = str(excinfo.value)
    assert "Only an imported built-in tool can register a verifier" in message
    assert "openjarvis.tools.think.ThinkTool" in message


def test_safe_registration_records_a_problem_instead_of_raising():
    from openjarvis.tools.think import ThinkTool

    before = verification.verifier_registration_problems()
    verification._register_builtin_verifier_safely(
        ThinkTool, "verify", "think.read_back"
    )
    after = verification.verifier_registration_problems()
    assert len(after) == len(before) + 1
    assert "ThinkTool" in after[-1]
    # Never registered, so it can never be trusted.
    assert ThinkTool not in verification._TRUSTED_BUILTIN_VERIFIERS


def test_a_rejected_registration_creates_no_phantom_verifier():
    """A refused class must not appear in diagnostics as a missing verifier.

    ``_register_builtin_verifier`` used to record the intent before validating,
    so a rejected attempt (this module's first test) left ``think.read_back`` in
    the process-global expectations. ``verifier_health_report`` then listed a
    MISSING verifier for a tool that is never supposed to have one, and an
    unrelated test asserting "a tool without a verifier records nothing" failed
    only when this module ran first.
    """
    from openjarvis.core.verifier_health import verifier_health_report
    from openjarvis.tools.think import ThinkTool

    before = dict(verification._EXPECTED_VERIFIERS)
    with pytest.raises(ValueError, match="not on the audited"):
        verification._register_builtin_verifier(
            ThinkTool, "verify", "think.read_back"
        )
    assert verification._EXPECTED_VERIFIERS == before
    assert not any("think" in row.verifier_id for row in verifier_health_report())


def test_safe_registration_is_idempotent_for_the_same_class():
    from openjarvis.tools.apply_patch import ApplyPatchTool

    before = dict(verification._TRUSTED_BUILTIN_VERIFIERS)
    verification._register_builtin_verifier_safely(
        ApplyPatchTool,
        "verify",
        before[ApplyPatchTool][0],
    )
    assert dict(verification._TRUSTED_BUILTIN_VERIFIERS) == before
    assert not any(
        "ApplyPatchTool" in problem
        for problem in verification.verifier_registration_problems()
    )


def test_a_stale_twin_cannot_mask_a_registration_gap(tmp_path, monkeypatch):
    """A stale twin must not answer for the live class in the health report.

    A reloaded tool module yields a new class object. Older instances may still
    hold the previous object, so the registry keeps both: dropping the twin
    would make a legitimate in-flight tool report ``not_verified``. The health
    report is instead asked about the class *the module exposes right now*, so
    a stale entry cannot make a registration gap read ``UNKNOWN`` instead of
    ``MISSING``.
    """
    from openjarvis.core.verifier_health import verifier_health_report
    from openjarvis.tools.file_write import FileWriteTool

    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    snapshot = dict(verification._TRUSTED_BUILTIN_VERIFIERS)
    stale = type(
        FileWriteTool.__name__,
        (FileWriteTool,),
        {"__module__": FileWriteTool.__module__},
    )
    try:
        # A stale twin that shares the identity but is not the module attribute.
        verification._TRUSTED_BUILTIN_VERIFIERS[stale] = (
            "file_write.read_back",
            FileWriteTool._verify_with_context,
        )
        # A genuine re-import registers the live class beside the stale one.
        verification._register_builtin_verifier(
            FileWriteTool, "_verify_with_context", "file_write.read_back"
        )
        identities = [
            key
            for key in verification._TRUSTED_BUILTIN_VERIFIERS
            if (key.__module__, key.__name__)
            == (FileWriteTool.__module__, FileWriteTool.__name__)
        ]
        assert stale in identities and FileWriteTool in identities

        # Removing the live registration leaves only the obsolete twin, and the
        # report must still call that a gap rather than trusting the twin.
        monkeypatch.delitem(
            verification._TRUSTED_BUILTIN_VERIFIERS, FileWriteTool
        )
        row = next(
            item
            for item in verifier_health_report()
            if item.verifier_id == "file_write.read_back"
        )
        assert row.state == "MISSING"
    finally:
        verification._TRUSTED_BUILTIN_VERIFIERS.clear()
        verification._TRUSTED_BUILTIN_VERIFIERS.update(snapshot)


def test_duplicate_package_import_does_not_raise_and_grants_no_trust():
    """Importing the same source tree as ``src.openjarvis`` must not crash."""
    from openjarvis.core.registry import ToolRegistry

    snapshot = dict(verification._TRUSTED_BUILTIN_VERIFIERS)
    ToolRegistry.clear()
    try:
        module = importlib.import_module("src.openjarvis.tools.apply_patch")
    except ModuleNotFoundError:  # pragma: no cover - different checkout layout
        pytest.skip("repository root is not importable as a package root")
    finally:
        ToolRegistry.clear()

    # No new trusted verifier was minted from the duplicate tree...
    new_keys = set(verification._TRUSTED_BUILTIN_VERIFIERS) - set(snapshot)
    assert all(
        key.__module__.startswith("openjarvis.")
        for key in new_keys
    )
    # ...and the duplicate class is explicitly untrusted.
    duplicate = module.ApplyPatchTool
    assert duplicate.__module__.startswith("src.openjarvis")
    assert verification._trusted_builtin_verifier_identity(
        duplicate.__new__(duplicate), "verify", None
    ) is None


def test_serve_startup_survives_a_duplicate_package_import():
    """End-to-end guard: importing the tools package twice stays non-fatal."""
    script = textwrap.dedent(
        """
        import importlib, sys
        sys.path.insert(0, ".")
        import openjarvis.tools
        from openjarvis.core import verification
        from openjarvis.core.registry import ToolRegistry
        ToolRegistry.clear()
        try:
            importlib.import_module("src.openjarvis.tools.apply_patch")
        except ModuleNotFoundError:
            print("SKIP")
            raise SystemExit(0)
        print("OK", len(verification._TRUSTED_BUILTIN_VERIFIERS))
        """
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=".",
        timeout=300,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().startswith(("OK", "SKIP"))


@pytest.mark.live
def test_cli_starts_and_binds_with_the_gui_flags(tmp_path):
    """The exact flags the desktop shell passes must reach a bound port."""
    import os
    import socket
    import time

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    env = {
        "PYTHONIOENCODING": "utf-8",
        "OPENJARVIS_HOME": str(tmp_path / "home"),
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "openjarvis.cli",
            "serve",
            "--port",
            str(port),
            "--engine",
            "ollama",
            "--model",
            "qwen3.5:2b",
            "--agent",
            "orchestrator",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**os.environ, **env},
        text=True,
    )
    try:
        deadline = time.time() + 180
        bound = False
        while time.time() < deadline:
            if process.poll() is not None:
                break
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    bound = True
                    break
            except OSError:
                time.sleep(0.5)
        assert bound, "jarvis serve never bound its port"
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
