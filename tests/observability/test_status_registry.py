"""Tests for the runtime status registry and its probes."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from openjarvis.observability import status_registry as registry


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("OPENJARVIS_STATUS_PUBLISHER", raising=False)
    registry.reset_status_cache()
    yield
    registry.reset_status_cache()


class TestPublishRead:
    def test_publish_read_roundtrip(self):
        published = registry.publish_component(
            "ollama",
            "ready",
            "Ollama responded",
            details={"version": "0.5.1"},
        )
        assert published is not None
        assert published.state == registry.READY

        read = registry.read_component("ollama")
        assert read.state == registry.READY
        assert read.reason == "Ollama responded"
        assert read.details == (("version", "0.5.1"),)
        assert read.stale is False

    def test_invalid_inputs_raise_value_error(self):
        with pytest.raises(ValueError):
            registry.publish_component("Bad Name", registry.READY)
        with pytest.raises(ValueError):
            registry.publish_component("../escape", registry.READY)
        with pytest.raises(ValueError):
            registry.publish_component("ollama", "GREEN")
        with pytest.raises(ValueError):
            registry.publish_component("ollama", registry.READY, ttl=0)
        with pytest.raises(ValueError):
            registry.publish_component("ollama", registry.READY, ttl=True)

    def test_missing_record_is_unknown_and_read_is_read_only(self, tmp_path):
        status = registry.read_component("ollama")
        assert status.state == registry.UNKNOWN
        assert status.reason == "no status published"
        assert status.updated_at is None

        snapshot = registry.status_snapshot()
        assert snapshot["overall"] == registry.UNKNOWN
        assert len(snapshot["components"]) >= len(registry.COMPONENTS)
        home = tmp_path / "home"
        assert not (home / "status").exists()

    def test_failure_isolation_on_unwritable_registry(self, tmp_path, monkeypatch):
        blocker = tmp_path / "blocked"
        blocker.write_text("not a directory", encoding="utf-8")
        monkeypatch.setattr(registry, "registry_dir", lambda: blocker / "child")

        assert registry.publish_component("ollama", registry.READY, "ok") is None

    def test_ttl_expiry_reports_unknown_stale(self):
        registry.publish_component("ollama", registry.READY, "ok", ttl=10, now=1000.0)
        fresh = registry.read_component("ollama", now=1005.0)
        assert fresh.state == registry.READY
        assert fresh.stale is False

        stale = registry.read_component("ollama", now=1012.0)
        assert stale.state == registry.UNKNOWN
        assert stale.stale is True
        assert stale.reason.startswith("stale:")
        assert stale.updated_at == 1000.0

    def test_future_timestamp_is_invalid(self):
        registry.publish_component("ollama", registry.READY, "ok", now=2000.0)
        status = registry.read_component("ollama", now=1000.0)
        assert status.state == registry.UNKNOWN
        assert "future" in status.reason

    def test_malformed_and_oversized_records_fail_closed(self, tmp_path):
        directory = tmp_path / "home" / "status" / "registry"
        directory.mkdir(parents=True)
        target = directory / "ollama.json"

        target.write_text("{not json", encoding="utf-8")
        assert registry.read_component("ollama").state == registry.UNKNOWN

        target.write_text(json.dumps({"schema_version": 1, "name": "other"}))
        assert registry.read_component("ollama").state == registry.UNKNOWN

        target.write_text("x" * (registry.MAX_FILE_BYTES + 1), encoding="utf-8")
        status = registry.read_component("ollama")
        assert status.state == registry.UNKNOWN
        assert "too large" in status.reason

    def test_reasons_and_details_are_sanitized(self):
        registry.publish_component(
            "ollama",
            registry.READY,
            "token=supersecret123 failed",
            details={
                "api_key": "abcd1234",
                "note": "password=hunter2",
                "count": 2,
                "ok": True,
            },
        )
        path = registry.registry_dir() / "ollama.json"
        raw = path.read_text(encoding="utf-8")
        assert "supersecret123" not in raw
        assert "hunter2" not in raw
        assert "abcd1234" not in raw

        status = registry.read_component("ollama")
        details = dict(status.details)
        assert "api_key" not in details
        assert details["count"] == "2"
        assert details["ok"] == "true"

    def test_publisher_flag_disables_writes(self, monkeypatch):
        monkeypatch.setenv("OPENJARVIS_STATUS_PUBLISHER", "0")
        assert registry.publisher_enabled() is False
        assert registry.publish_component("ollama", registry.READY, "ok") is None
        assert registry.refresh_runtime_status(force=True) == {}
        snapshot = registry.status_snapshot()
        assert snapshot["publisher_enabled"] is False
        assert snapshot["overall"] == registry.UNKNOWN


class TestOverallState:
    @staticmethod
    def _status(state: str) -> registry.ComponentStatus:
        return registry.ComponentStatus(
            name="x", state=state, reason="", updated_at=time.time(), ttl=60.0
        )

    def test_aggregation_is_conservative(self):
        overall = registry.overall_state
        ready = self._status(registry.READY)
        unknown = self._status(registry.UNKNOWN)
        degraded = self._status(registry.DEGRADED)
        failed = self._status(registry.FAILED)
        standby = self._status(registry.STANDBY)

        assert overall([]) == registry.UNKNOWN
        assert overall([ready, unknown]) == registry.UNKNOWN
        assert overall([unknown, degraded]) == registry.DEGRADED
        assert overall([degraded, failed]) == registry.FAILED
        assert overall([ready, standby]) == registry.READY
        assert overall([standby]) == registry.STANDBY


class TestRefresh:
    def test_probe_failure_is_isolated_and_published_as_unknown(self):
        def boom(config=None, now=None):
            raise RuntimeError("kaboom")

        probes = {
            "ollama": boom,
            "memory": lambda config=None, now=None: (registry.READY, "memory on", {}),
            "browser": lambda config=None, now=None: (
                registry.STANDBY,
                "no browser",
                {},
            ),
        }
        result = registry.refresh_runtime_status(force=True, probes=probes)
        assert result["ollama"].state == registry.UNKNOWN
        assert "RuntimeError" in result["ollama"].reason
        assert result["memory"].state == registry.READY
        assert result["browser"].state == registry.STANDBY
        assert registry.read_component("ollama").state == registry.UNKNOWN

    def test_refresh_is_throttled(self):
        calls = []

        def counted(config=None, now=None):
            calls.append(1)
            return (registry.READY, "ok", {})

        probes = {"memory": counted}
        registry.refresh_runtime_status(force=True, probes=probes)
        assert len(calls) == 1
        assert registry.refresh_runtime_status(probes=probes) == {}
        assert len(calls) == 1
        registry.refresh_runtime_status(force=True, probes=probes)
        assert len(calls) == 2


class TestProbes:
    def test_memory_probe_is_standby_when_disabled(self, tmp_path):
        cfg = SimpleNamespace(
            tools=SimpleNamespace(
                storage=SimpleNamespace(
                    enabled=False,
                    backend="local",
                    db_path=str(tmp_path / "memory.db"),
                )
            )
        )
        state, reason, details = registry.probe_memory(cfg)
        assert state == registry.STANDBY
        assert "disabled" in reason
        assert details["db_exists"] is False

        cfg.tools.storage.enabled = True
        state, _, _ = registry.probe_memory(cfg)
        assert state == registry.READY

        state, _, _ = registry.probe_memory(None)
        assert state == registry.UNKNOWN

    def test_browser_probe_maps_capability(self, monkeypatch):
        import openjarvis.tools.browser as browser_mod

        monkeypatch.setattr(
            browser_mod,
            "browser_capability",
            lambda: {"backend": "playwright", "available": True, "initialized": False},
        )
        state, reason, _ = registry.probe_browser()
        assert state == registry.STANDBY
        assert "no browser session" in reason

        monkeypatch.setattr(
            browser_mod,
            "browser_capability",
            lambda: {"backend": "playwright", "available": True, "initialized": True},
        )
        assert registry.probe_browser()[0] == registry.READY

        monkeypatch.setattr(
            browser_mod,
            "browser_capability",
            lambda: {"backend": "playwright", "available": False, "initialized": False},
        )
        assert registry.probe_browser()[0] == registry.DEGRADED

    def test_ollama_probe_success_failure_and_remote_skip(self, monkeypatch):
        class _Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _limit=-1):
                return b'{"version": "0.5.1"}'

        monkeypatch.setattr(
            "urllib.request.urlopen", lambda url, timeout=None: _Response()
        )
        state, _, details = registry.probe_ollama(None)
        assert state == registry.READY
        assert details["version"] == "0.5.1"

        def refuse(url, timeout=None):
            raise OSError("connection refused")

        monkeypatch.setattr("urllib.request.urlopen", refuse)
        assert registry.probe_ollama(None)[0] == registry.FAILED

        def must_not_call(url, timeout=None):
            raise AssertionError("remote endpoint must not be probed")

        monkeypatch.setattr("urllib.request.urlopen", must_not_call)
        remote_cfg = SimpleNamespace(
            engine=SimpleNamespace(ollama=SimpleNamespace(host="http://10.0.0.5:11434"))
        )
        assert registry.probe_ollama(remote_cfg)[0] == registry.UNKNOWN

    def test_vision_probe_maps_ocr_result(self, monkeypatch):
        calls = []

        def available_ocr(timeout=4.0):
            calls.append(1)
            return {
                "available": True,
                "languages": [{"tag": "en-US"}],
                "reason": "",
            }

        monkeypatch.setattr("openjarvis.vision.ocr.ocr_languages", available_ocr)
        state, _, details = registry.probe_vision()
        assert state == registry.READY
        assert details["languages"] == 1
        # Cached: the slow PowerShell probe runs once.
        assert registry.probe_vision()[0] == registry.READY
        assert len(calls) == 1

        def no_ocr(timeout=4.0):
            return {"available": False, "languages": [], "reason": "no ocr"}

        monkeypatch.setattr("openjarvis.vision.ocr.ocr_languages", no_ocr)
        registry.reset_status_cache()
        assert registry.probe_vision()[0] == registry.DEGRADED

        def boom(timeout=4.0):
            raise RuntimeError("ps failed")

        monkeypatch.setattr("openjarvis.vision.ocr.ocr_languages", boom)
        registry.reset_status_cache()
        assert registry.probe_vision()[0] == registry.UNKNOWN

    def test_vision_probe_timeout_and_negative_cache_policy(self, monkeypatch):
        calls = []
        state = {"available": False, "languages": [], "reason": "cold timeout"}

        def fake_ocr_languages(*, timeout=15.0):
            calls.append(timeout)
            return dict(state)

        monkeypatch.setattr("openjarvis.vision.ocr.ocr_languages", fake_ocr_languages)
        registry.reset_status_cache()
        try:
            # The probe must allow the real cold-start budget, not 4 s.
            assert registry.probe_vision(now=1000.0)[0] == registry.DEGRADED
            assert calls == [15.0]

            # A failure is reused only briefly within one run...
            assert registry.probe_vision(now=1010.0)[0] == registry.DEGRADED
            assert len(calls) == 1

            # ...and does not poison status for five minutes after recovery.
            state.update(
                {"available": True, "languages": [{"tag": "en-US"}], "reason": ""}
            )
            assert registry.probe_vision(now=1030.0)[0] == registry.READY
            assert len(calls) == 2

            # READY keeps the long cache TTL.
            assert registry.probe_vision(now=1200.0)[0] == registry.READY
            assert len(calls) == 2
            assert registry.probe_vision(now=1400.0)[0] == registry.READY
            assert len(calls) == 3
        finally:
            registry.reset_status_cache()

    def test_wake_probe_reads_session_state(self, tmp_path, monkeypatch):
        path = tmp_path / "wake-session.json"
        assert registry.probe_wake(state_path=path)[0] == registry.UNKNOWN

        def write(state: str, runtime_state: str) -> None:
            path.write_text(
                json.dumps(
                    {
                        "pid": 4242,
                        "state": state,
                        "runtime_state": runtime_state,
                    }
                ),
                encoding="utf-8",
            )

        write("listening", "STANDBY")
        monkeypatch.setattr(registry, "_pid_alive", lambda pid: True)
        state, reason, _ = registry.probe_wake(state_path=path)
        assert state == registry.STANDBY
        assert "STANDBY" in reason

        write("listening", "READY")
        assert registry.probe_wake(state_path=path)[0] == registry.READY

        write("failed", "ERROR")
        assert registry.probe_wake(state_path=path)[0] == registry.FAILED

        monkeypatch.setattr(registry, "_pid_alive", lambda pid: False)
        write("listening", "READY")
        assert registry.probe_wake(state_path=path)[0] == registry.STANDBY
