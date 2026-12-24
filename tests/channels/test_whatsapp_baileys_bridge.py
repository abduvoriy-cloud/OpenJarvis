"""Tests for the WhatsApp Baileys bridge setup path (P2-2).

Three defects lived here, all invisible without a Windows host that has Node:

* ``subprocess.run(["npm", ...])`` cannot start on Windows -- npm is the
  ``npm.cmd`` shim and ``CreateProcess`` does not resolve ``.cmd`` from a bare
  name. The old code therefore reported *"npm was not found on PATH, install
  Node.js 22+"* on machines that already had it.
* only ``RuntimeError`` was caught, so an ``OSError`` from the copy or the
  subprocess escaped ``connect()`` as a traceback.
* ``dist/`` is gitignored, so a fresh checkout ships TypeScript with no compiled
  JavaScript. The old code copied only ``dist/``, never ``src/``, and then
  failed with *"Ensure the bridge TypeScript has been compiled"* -- true, but
  unactionable, because the sources it needed were not copied and no command
  was named.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from openjarvis.channels import whatsapp_baileys as module
from openjarvis.channels._stubs import ChannelStatus
from openjarvis.channels.whatsapp_baileys import WhatsAppBaileysChannel


class TestNpmResolution:
    def test_windows_resolves_the_cmd_shim(self):
        ch = WhatsAppBaileysChannel()
        shim = r"C:\Program Files\nodejs\npm.CMD"
        with (
            patch.object(os, "name", "nt"),
            patch(
                "shutil.which",
                side_effect=lambda name: shim if name == "npm.cmd" else None,
            ),
        ):
            assert ch._npm_executable() == [shim]

    def test_posix_uses_plain_npm(self):
        ch = WhatsAppBaileysChannel()
        with (
            patch.object(os, "name", "posix"),
            patch(
                "shutil.which",
                side_effect=lambda name: (
                    "/usr/local/bin/npm" if name == "npm" else None
                ),
            ),
        ):
            assert ch._npm_executable() == ["/usr/local/bin/npm"]

    def test_a_missing_npm_says_so_instead_of_assuming(self):
        ch = WhatsAppBaileysChannel()
        with patch("shutil.which", return_value=None):
            with pytest.raises(RuntimeError, match="npm was not found on PATH"):
                ch._npm_executable()


def _make_bundle(root: Path, *, with_dist: bool) -> Path:
    """Write a minimal bridge bundle the way a git checkout has it."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text('{"name":"bridge"}', encoding="utf-8")
    (root / "tsconfig.json").write_text('{"compilerOptions":{}}', encoding="utf-8")
    src = root / "src"
    src.mkdir()
    (src / "bridge.ts").write_text("// source", encoding="utf-8")
    if with_dist:
        dist = root / "dist"
        dist.mkdir()
        (dist / "bridge.js").write_text("// compiled", encoding="utf-8")
    return root


class _RecordingRun:
    """Stand-in for ``subprocess.run`` that records argv and fakes ``tsc``."""

    def __init__(self, runtime: Path, *, fail_with: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self.runtime = runtime
        self.fail_with = fail_with

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        if self.fail_with is not None:
            raise self.fail_with
        if argv[1:] == ["run", "build"]:
            dist = self.runtime / "dist"
            dist.mkdir(parents=True, exist_ok=True)
            (dist / "bridge.js").write_text("// compiled", encoding="utf-8")
        return None


def _patch_env(bundle: Path):
    """Patch the bundled source path and the node/npm lookups."""
    return (
        patch.object(module, "_BRIDGE_SRC", bundle),
        patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"),
    )


class TestEnsureBridge:
    def test_a_bundle_without_dist_is_compiled(self, tmp_path):
        """A fresh checkout has sources only; the bridge must build itself."""
        bundle = _make_bundle(tmp_path / "bundle", with_dist=False)
        runtime = tmp_path / "runtime"
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = runtime
        runner = _RecordingRun(runtime)

        src_patch, which_patch = _patch_env(bundle)
        with src_patch, which_patch, patch("subprocess.run", runner):
            result = ch._ensure_bridge()

        assert result == runtime / "dist" / "bridge.js"
        assert result.exists()
        # ``src`` was copied -- without it the compile step has no input.
        assert (runtime / "src" / "bridge.ts").exists()
        commands = [call[1:] for call in runner.calls]
        # A full install (TypeScript is a devDependency) then a build.
        assert ["install"] in commands
        assert ["run", "build"] in commands
        assert ["install", "--production"] not in commands
        # Every invocation used a resolved npm path, never a bare "npm".
        assert all("/usr/bin/" in call[0] for call in runner.calls)

    def test_a_compiled_bundle_only_installs_runtime_deps(self, tmp_path):
        bundle = _make_bundle(tmp_path / "bundle", with_dist=True)
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = runtime
        runner = _RecordingRun(runtime)

        src_patch, which_patch = _patch_env(bundle)
        with src_patch, which_patch, patch("subprocess.run", runner):
            result = ch._ensure_bridge()

        assert result.exists()
        assert [call[1:] for call in runner.calls] == [["install", "--production"]]

    def test_an_existing_install_skips_npm_entirely(self, tmp_path):
        bundle = _make_bundle(tmp_path / "bundle", with_dist=True)
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "node_modules").mkdir()
        # Copy the compiled output in place so no npm step is needed.
        (runtime / "dist").mkdir()
        (runtime / "dist" / "bridge.js").write_text("// prebuilt", encoding="utf-8")
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = runtime
        runner = _RecordingRun(runtime)

        src_patch, which_patch = _patch_env(bundle)
        with src_patch, which_patch, patch("subprocess.run", runner):
            ch._ensure_bridge()

        assert runner.calls == []

    def test_a_bundle_with_neither_dist_nor_source_explains_itself(self, tmp_path):
        bundle = tmp_path / "bundle"
        bundle.mkdir()
        (bundle / "package.json").write_text("{}", encoding="utf-8")
        runtime = tmp_path / "runtime"
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = runtime

        src_patch, which_patch = _patch_env(bundle)
        with src_patch, which_patch:
            with pytest.raises(RuntimeError, match="neither .*bridge.js.* nor"):
                ch._ensure_bridge()

    def test_a_failed_build_names_the_command_and_the_directory(self, tmp_path):
        bundle = _make_bundle(tmp_path / "bundle", with_dist=False)
        runtime = tmp_path / "runtime"
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = runtime
        failure = module.subprocess.CalledProcessError(
            2, "npm", stderr=b"error TS2304: Cannot find name 'x'"
        )
        runner = _RecordingRun(runtime, fail_with=failure)

        src_patch, which_patch = _patch_env(bundle)
        with src_patch, which_patch, patch("subprocess.run", runner):
            with pytest.raises(RuntimeError) as excinfo:
                ch._ensure_bridge()

        message = str(excinfo.value)
        assert "npm install" in message
        assert "TS2304" in message
        assert str(runtime) in message


class TestShippedBundle:
    """The bundle that ships must contain what the compile step needs."""

    def test_the_bundled_bridge_ships_typescript_and_a_build_script(self):
        import json

        bundle = module._BRIDGE_SRC
        assert (bundle / "src" / "bridge.ts").exists()
        assert (bundle / "tsconfig.json").exists()
        assert (bundle / "package-lock.json").exists()
        package = json.loads((bundle / "package.json").read_text(encoding="utf-8"))
        assert package["scripts"]["build"]
        assert package["main"] == "dist/bridge.js"
        # TypeScript must stay a real dependency of the build, or `npm ci`
        # leaves nothing to compile with.
        assert "typescript" in package["devDependencies"]


class TestConnectReportsInsteadOfRaising:
    def test_a_start_failure_is_reported_with_its_reason(self, tmp_path):
        """``OSError`` from ``Popen`` used to escape connect() as a traceback."""
        bundle = _make_bundle(tmp_path / "bundle", with_dist=True)
        runtime = tmp_path / "runtime"
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = runtime
        ch._auth_dir = str(tmp_path / "auth")

        src_patch, which_patch = _patch_env(bundle)
        with (
            src_patch,
            which_patch,
            patch("subprocess.run"),
            patch("subprocess.Popen", side_effect=PermissionError("access denied")),
        ):
            ch.connect()  # must not raise

        assert ch.status() == ChannelStatus.ERROR
        assert "could not be started" in ch.status_reason()
        assert "access denied" in ch.status_reason()

    def test_a_setup_oserror_names_the_runtime_directory(self, tmp_path):
        """A copy failure is a setup problem, not a start problem."""
        bundle = _make_bundle(tmp_path / "bundle", with_dist=False)
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        # A file where the directory belongs makes copytree raise OSError.
        (runtime / "src").write_text("not a directory", encoding="utf-8")
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = runtime

        src_patch, which_patch = _patch_env(bundle)
        with src_patch, which_patch:
            ch.connect()  # must not raise

        assert ch.status() == ChannelStatus.ERROR
        assert "could not be prepared" in ch.status_reason()
        assert str(runtime) in ch.status_reason()

    def test_a_setup_failure_is_visible_through_the_reason(self, tmp_path):
        ch = WhatsAppBaileysChannel()
        ch._runtime_dir = tmp_path / "runtime"
        with patch("shutil.which", return_value=None):
            ch.connect()

        assert ch.status() == ChannelStatus.ERROR
        assert "Node.js is required" in ch.status_reason()


class TestStatusReasons:
    def test_a_bridge_error_event_keeps_the_message(self):
        ch = WhatsAppBaileysChannel()
        ch._handle_bridge_event({"type": "error", "message": "logged out"})
        assert ch.status() == ChannelStatus.ERROR
        assert "logged out" in ch.status_reason()

    def test_a_bridge_disconnect_says_what_to_do(self):
        ch = WhatsAppBaileysChannel()
        ch._handle_bridge_event({"type": "status", "status": "disconnected"})
        # The bridge process is alive and reconnecting, so the inbound path is
        # not confirmed rather than gone: DEGRADED, with the rescan advice.
        assert ch.status() == ChannelStatus.DEGRADED
        assert "reconnect" in ch.status_reason().lower()
        assert "QR code" in ch.status_reason()

    def test_waiting_for_a_qr_scan_is_degraded(self):
        ch = WhatsAppBaileysChannel()
        ch._handle_bridge_event({"type": "qr", "data": "qr-string"})
        assert ch.status() == ChannelStatus.DEGRADED
        assert "scan" in ch.status_reason().lower()

    def test_reconnecting_clears_a_stale_reason(self):
        ch = WhatsAppBaileysChannel()
        ch._handle_bridge_event({"type": "error", "message": "boom"})
        ch._handle_bridge_event({"type": "status", "status": "connected"})
        assert ch.status() == ChannelStatus.CONNECTED
        assert ch.status_reason() == ""

    def test_a_deliberate_disconnect_clears_the_reason(self):
        ch = WhatsAppBaileysChannel()
        ch._handle_bridge_event({"type": "error", "message": "boom"})
        ch.disconnect()
        assert ch.status() == ChannelStatus.DISCONNECTED
        assert ch.status_reason() == ""
