"""Tests for ``GET /v1/live-status`` — the GUI live status snapshot."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server import live_status_routes as ls  # noqa: E402


def _speech_cfg():
    return SimpleNamespace(
        backend="faster-whisper",
        model="small",
        language="uz",
        tts_backend="piper",
        voice_id="uz_UZ-cv30fd02-medium",
    )


def _make_client(monkeypatch, config=None):
    ls._reset_caches()
    app = FastAPI()
    app.include_router(ls.router)
    app.state.config = config if config is not None else SimpleNamespace(
        speech=_speech_cfg()
    )
    return TestClient(app)


# ---------------------------------------------------------------------------
# Route shape
# ---------------------------------------------------------------------------


def test_route_returns_all_sections(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ls,
        "_system_section",
        lambda: {
            "cpu": {"percent": 10.0, "count": 8, "brand": "X", "platform": "test"},
            "memory": {"percent": 40.0, "used_gb": 4.0, "total_gb": 10.0},
            "gpu": {"name": "GPU", "live": False, "reason": "none"},
            "error": None,
        },
    )
    monkeypatch.setattr(
        ls,
        "_microphone_section",
        lambda config: {
            "input": None,
            "guard_owner": None,
            "guard_held": False,
            "wake": {"state": "unknown", "reason": "", "details": {}},
            "voice": {"ready": False, "capabilities": []},
            "error": None,
        },
    )
    monkeypatch.setattr(
        ls,
        "_speech_section",
        lambda config: {
            "stt": {"backend": "faster-whisper", "model": "small", "language": "uz"},
            "tts": {"backend": "piper", "available": True},
        },
    )
    monkeypatch.setattr(
        ls,
        "_integrations_section",
        lambda: {"total": 1, "connected": 0, "items": [], "error": None},
    )
    monkeypatch.setattr(
        ls,
        "_jobs_section",
        lambda request: {
            "scheduler": {"total": 0, "upcoming": [], "error": None},
            "agents": {"total": 0, "running": 0, "names": [], "error": None},
        },
    )

    client = _make_client(monkeypatch)
    resp = client.get("/v1/live-status")
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == {
        "generated_at",
        "system",
        "microphone",
        "speech",
        "integrations",
        "jobs",
    }
    assert data["system"]["cpu"]["percent"] == 10.0
    assert data["speech"]["tts"]["available"] is True
    assert isinstance(data["generated_at"], (int, float))


def test_route_isolates_escaping_section_failure(monkeypatch):
    def _boom():
        raise RuntimeError("system probe exploded")

    monkeypatch.setattr(ls, "_system_section", _boom)
    monkeypatch.setattr(
        ls,
        "_microphone_section",
        lambda config: {"input": None, "error": None},
    )
    monkeypatch.setattr(
        ls, "_speech_section", lambda config: {"stt": {}, "tts": {}}
    )
    monkeypatch.setattr(
        ls, "_integrations_section", lambda: {"total": 0, "connected": 0}
    )
    monkeypatch.setattr(
        ls, "_jobs_section", lambda request: {"scheduler": {}, "agents": {}}
    )

    resp = _make_client(monkeypatch).get("/v1/live-status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["system"]["error"] == "system probe exploded"
    assert data["system"]["gpu"] is None
    assert data["system"]["cpu"]["percent"] is None
    # Other sections are unaffected.
    assert data["integrations"]["total"] == 0


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


def test_system_section_reports_live_cpu_memory_and_gpu(monkeypatch):
    import psutil

    ls._reset_caches()
    monkeypatch.setattr(
        ls,
        "_hardware_snapshot",
        lambda: {
            "platform": "windows",
            "cpu_brand": "Test CPU",
            "cpu_count": 12,
            "ram_gb": 15.7,
            "gpu": {
                "vendor": "nvidia",
                "name": "NVIDIA GeForce RTX 2050",
                "vram_gb": 4.0,
                "compute_capability": "8.6",
                "count": 1,
            },
        },
    )
    monkeypatch.setattr(psutil, "cpu_percent", lambda interval=None: 23.46)
    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            percent=51.24,
            used=int(8.2 * 1024**3),
            total=int(16 * 1024**3),
        ),
    )
    monkeypatch.setattr(
        ls,
        "_sample_gpu_live",
        lambda: {
            "live": True,
            "utilization_percent": 7.0,
            "memory_used_mb": 512.0,
            "memory_total_mb": 4096.0,
            "temperature_c": 45.0,
            "power_w": 9.5,
            "reason": "",
        },
    )

    section = ls._system_section()
    assert section["error"] is None
    assert section["cpu"]["percent"] == 23.5
    assert section["cpu"]["count"] == 12
    assert section["cpu"]["brand"] == "Test CPU"
    assert section["memory"]["percent"] == 51.2
    assert section["memory"]["total_gb"] == 16.0
    gpu = section["gpu"]
    assert gpu["name"] == "NVIDIA GeForce RTX 2050"
    assert gpu["live"] is True
    assert gpu["utilization_percent"] == 7.0
    assert gpu["memory_total_mb"] == 4096.0
    assert gpu["temperature_c"] == 45.0
    assert gpu["power_w"] == 9.5


def test_system_section_without_gpu_reports_unavailable_honestly(monkeypatch):
    import psutil

    ls._reset_caches()
    monkeypatch.setattr(
        ls,
        "_hardware_snapshot",
        lambda: {
            "platform": "windows",
            "cpu_brand": "Test CPU",
            "cpu_count": 4,
            "ram_gb": 8.0,
            "gpu": None,
        },
    )
    monkeypatch.setattr(psutil, "cpu_percent", lambda interval=None: 1.0)
    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(percent=10.0, used=1 * 1024**3, total=8 * 1024**3),
    )
    monkeypatch.setattr(
        ls, "_sample_gpu_live", lambda: ls._empty_gpu_live("no NVIDIA GPU visible")
    )

    section = ls._system_section()
    gpu = section["gpu"]
    assert gpu["live"] is False
    assert gpu["name"] == ""
    assert gpu["utilization_percent"] is None
    assert gpu["memory_used_mb"] is None
    assert gpu["temperature_c"] is None
    assert gpu["power_w"] is None
    assert "no NVIDIA GPU visible" in gpu["reason"]


def test_system_section_survives_gpu_sampler_exception(monkeypatch):
    monkeypatch.setattr(
        ls,
        "_hardware_snapshot",
        lambda: {
            "platform": "test",
            "cpu_brand": "CPU",
            "cpu_count": 2,
            "ram_gb": 4.0,
            "gpu": None,
        },
    )
    monkeypatch.setattr(
        ls,
        "_sample_gpu_live",
        lambda: (_ for _ in ()).throw(RuntimeError("nvml crash")),
    )
    section = ls._system_section()
    assert section["gpu"]["live"] is False
    assert "nvml crash" in section["gpu"]["reason"]


def test_gpu_live_missing_pynvml_is_honest(monkeypatch):
    monkeypatch.setitem(sys.modules, "pynvml", None)
    result = ls._sample_gpu_live()
    assert result["live"] is False
    assert result["utilization_percent"] is None
    assert result["memory_total_mb"] is None
    assert result["reason"]


# ---------------------------------------------------------------------------
# Microphone / voice
# ---------------------------------------------------------------------------


def test_microphone_section_reports_device_guard_wake_and_capabilities(monkeypatch):
    from openjarvis.speech._audio_device import AudioDeviceInfo
    from openjarvis.speech._voice_diagnostics import CapabilityReport
    import openjarvis.speech._audio_device as audio_mod
    import openjarvis.speech._voice_diagnostics as diag_mod
    import openjarvis.observability.status_registry as registry

    info = AudioDeviceInfo(
        index=3,
        name="Microphone Array",
        default_samplerate=48000.0,
        max_input_channels=2,
        supports_target_format=True,
        resolved=True,
        error="",
        resolved_sample_rate=48000.0,
        resolved_channels=1,
    )

    class _Manager:
        def describe(self):
            return info

    class _Guard:
        owner = "wake"
        is_held = True

        @classmethod
        def instance(cls):
            return cls()

    monkeypatch.setattr(audio_mod, "AudioDeviceManager", _Manager)
    monkeypatch.setattr(audio_mod, "AudioDeviceGuard", _Guard)
    monkeypatch.setattr(
        diag_mod,
        "check_capabilities",
        lambda: [
            CapabilityReport(key="wake", label="Wake word", ready=True),
            CapabilityReport(
                key="tts",
                label="Text to speech",
                ready=True,
            ),
        ],
    )
    monkeypatch.setattr(
        registry,
        "probe_wake",
        lambda config=None: ("ready", "listening", {"armed": True}),
    )

    section = ls._microphone_section(SimpleNamespace())
    assert section["error"] is None
    assert section["input"]["resolved"] is True
    assert section["input"]["name"] == "Microphone Array"
    assert section["input"]["unavailable"] is False
    assert section["input"]["index"] == 3
    assert section["guard_owner"] == "wake"
    assert section["guard_held"] is True
    assert section["wake"]["state"] == "ready"
    assert section["wake"]["details"]["armed"] is True
    assert section["voice"]["ready"] is True
    assert [c["key"] for c in section["voice"]["capabilities"]] == ["wake", "tts"]


def test_microphone_section_reports_unresolved_input(monkeypatch):
    from openjarvis.speech._audio_device import AudioDeviceInfo
    import openjarvis.speech._audio_device as audio_mod
    import openjarvis.speech._voice_diagnostics as diag_mod
    import openjarvis.observability.status_registry as registry

    info = AudioDeviceInfo(
        index=None,
        name="",
        default_samplerate=None,
        max_input_channels=0,
        supports_target_format=False,
        resolved=False,
        error="PortAudio not available",
    )

    class _Manager:
        def describe(self):
            return info

    class _Guard:
        owner = None
        is_held = False

        @classmethod
        def instance(cls):
            return cls()

    monkeypatch.setattr(audio_mod, "AudioDeviceManager", _Manager)
    monkeypatch.setattr(audio_mod, "AudioDeviceGuard", _Guard)
    monkeypatch.setattr(
        diag_mod,
        "check_capabilities",
        lambda: [
            diag_mod.CapabilityReport(
                key="capture",
                label="Microphone capture",
                ready=False,
                missing_packages=("sounddevice",),
                reason="missing sounddevice",
            )
        ],
    )
    monkeypatch.setattr(
        registry, "probe_wake", lambda config=None: ("unknown", "no record", {})
    )

    section = ls._microphone_section(SimpleNamespace())
    assert section["input"]["resolved"] is False
    assert section["input"]["unavailable"] is True
    assert section["input"]["error"] == "PortAudio not available"
    assert section["guard_owner"] is None
    assert section["guard_held"] is False
    assert section["voice"]["ready"] is False


def test_microphone_section_isolates_probe_failures(monkeypatch):
    import openjarvis.speech._audio_device as audio_mod
    import openjarvis.speech._voice_diagnostics as diag_mod
    import openjarvis.observability.status_registry as registry

    def _raise(*args, **kwargs):
        raise RuntimeError("probe down")

    monkeypatch.setattr(diag_mod, "check_capabilities", _raise)
    monkeypatch.setattr(audio_mod.AudioDeviceManager, "describe", _raise)
    monkeypatch.setattr(
        audio_mod.AudioDeviceGuard, "instance", classmethod(lambda cls: _raise())
    )
    monkeypatch.setattr(registry, "probe_wake", _raise)

    section = ls._microphone_section(SimpleNamespace())
    assert section["input"] is None
    assert section["voice"] == {"ready": False, "capabilities": []}
    assert section["wake"] == {"state": "unknown", "reason": "", "details": {}}
    assert section["error"] is not None
    for expected in ("voice diagnostics", "audio device", "audio guard", "wake probe"):
        assert expected in section["error"]


# ---------------------------------------------------------------------------
# Speech
# ---------------------------------------------------------------------------


def test_speech_section_exposes_configured_backends(monkeypatch):
    monkeypatch.setattr(
        ls,
        "_tts_probe",
        lambda preferred: {
            "available": True,
            "backend": "piper",
            "default_voice": "uz_UZ-cv30fd02-medium",
            "reason": "",
        },
    )
    section = ls._speech_section(SimpleNamespace(speech=_speech_cfg()))
    assert section["stt"] == {
        "backend": "faster-whisper",
        "model": "small",
        "language": "uz",
    }
    assert section["tts"]["backend"] == "piper"
    assert section["tts"]["configured_voice_id"] == "uz_UZ-cv30fd02-medium"
    assert section["tts"]["available"] is True
    assert section["tts"]["active_backend"] == "piper"


def test_speech_section_handles_missing_config(monkeypatch):
    monkeypatch.setattr(
        ls,
        "_tts_probe",
        lambda preferred="": {
            "available": False,
            "backend": preferred,
            "default_voice": "",
            "reason": "no usable text-to-speech backend found",
        },
    )
    section = ls._speech_section(None)
    assert section["stt"] == {"backend": "", "model": "", "language": ""}
    assert section["tts"]["available"] is False


def test_tts_probe_reports_available_backend_and_caches(monkeypatch):
    import openjarvis.speech._tts_discovery as discovery

    ls._reset_caches()
    calls = []

    class _Backend:
        backend_id = "piper"

    def _get(preferred=""):
        calls.append(preferred)
        return _Backend()

    monkeypatch.setattr(discovery, "get_tts_backend", _get)

    first = ls._tts_probe("piper")
    second = ls._tts_probe("piper")
    assert first["available"] is True
    assert first["backend"] == "piper"
    assert first["default_voice"] == discovery.default_voice_for("piper")
    assert second == first
    assert calls == ["piper"]


def test_tts_probe_reports_unavailable(monkeypatch):
    import openjarvis.speech._tts_discovery as discovery

    ls._reset_caches()
    monkeypatch.setattr(discovery, "get_tts_backend", lambda preferred="": None)
    probe = ls._tts_probe("piper")
    assert probe["available"] is False
    assert probe["backend"] == "piper"
    assert probe["reason"]


# ---------------------------------------------------------------------------
# Integrations
# ---------------------------------------------------------------------------


def test_integrations_section_counts_connected_connectors(monkeypatch):
    import openjarvis.server.connectors_router as connectors_router
    from openjarvis.core.registry import ConnectorRegistry

    ConnectorRegistry.register_value("alpha", object)
    ConnectorRegistry.register_value("beta", object)
    summaries = {
        "alpha": {
            "connector_id": "alpha",
            "display_name": "Alpha",
            "auth_type": "oauth",
            "connected": True,
            "chunks": 42,
        },
        "beta": {
            "connector_id": "beta",
            "display_name": "Beta",
            "auth_type": "token",
            "connected": False,
            "chunks": 0,
        },
    }
    monkeypatch.setattr(
        connectors_router, "_ensure_connectors_registered", lambda: None
    )
    monkeypatch.setattr(
        connectors_router,
        "get_or_create_connector",
        lambda connector_id: SimpleNamespace(connector_id=connector_id),
    )
    monkeypatch.setattr(
        connectors_router,
        "summarize_connector",
        lambda connector_id, instance: summaries[connector_id],
    )

    section = ls._integrations_section()
    assert section["error"] is None
    assert section["total"] == 2
    assert section["connected"] == 1
    by_id = {item["connector_id"]: item for item in section["items"]}
    assert by_id["alpha"]["connected"] is True
    assert by_id["alpha"]["chunks"] == 42
    assert by_id["beta"]["connected"] is False


def test_integrations_section_marks_failing_connector(monkeypatch):
    import openjarvis.server.connectors_router as connectors_router
    from openjarvis.core.registry import ConnectorRegistry

    ConnectorRegistry.register_value("broken", object)
    monkeypatch.setattr(
        connectors_router, "_ensure_connectors_registered", lambda: None
    )

    def _fail(connector_id):
        raise RuntimeError("connector init failed")

    monkeypatch.setattr(connectors_router, "get_or_create_connector", _fail)

    section = ls._integrations_section()
    assert section["error"] is None
    assert section["total"] == 1
    assert section["connected"] == 0
    item = section["items"][0]
    assert item["connector_id"] == "broken"
    assert item["connected"] is False
    assert "connector init failed" in item["error"]


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


def test_jobs_section_summarizes_scheduler_and_agents(monkeypatch):
    import openjarvis.scheduler.store as scheduler_store
    import openjarvis.tools.reminder_tools as reminder_tools

    tasks = [
        {
            "id": "t-late",
            "prompt": "Late digest",
            "schedule_type": "cron",
            "schedule_value": "0 5 * * *",
            "next_run": "2026-12-27T00:00:00+00:00",
            "last_run": None,
            "status": "active",
            "agent": "morning_digest",
            "metadata": {"kind": "digest"},
        },
        {
            "id": "t-soon",
            "prompt": "Alarm",
            "schedule_type": "once",
            "schedule_value": "2026-12-26T10:00:00",
            "next_run": "2026-12-26T05:00:00+00:00",
            "last_run": None,
            "status": "active",
            "agent": "simple",
            "metadata": '{"kind": "alarm"}',
        },
        {
            "id": "t-done",
            "prompt": "Old alarm",
            "schedule_type": "once",
            "schedule_value": "x",
            "next_run": "2026-12-25T05:00:00+00:00",
            "last_run": "2026-12-25T05:00:00+00:00",
            "status": "cancelled",
            "agent": "simple",
            "metadata": {},
        },
        {
            "id": "t-paused",
            "prompt": "Paused",
            "schedule_type": "cron",
            "schedule_value": "* * * * *",
            "next_run": "2026-12-26T00:00:00+00:00",
            "last_run": None,
            "status": "paused",
            "agent": "simple",
            "metadata": None,
        },
    ]

    class _Store:
        def __init__(self, db_path):
            self.db_path = db_path

        def list_tasks(self):
            return tasks

        def close(self):
            pass

    monkeypatch.setattr(scheduler_store, "SchedulerStore", _Store)
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: "fake.db")

    app = SimpleNamespace(
        state=SimpleNamespace(
            agent_manager=SimpleNamespace(
                list_agents=lambda: [
                    {"id": "a1", "name": "Researcher", "status": "running"},
                    {"id": "a2", "name": "Idle one", "status": "idle"},
                ]
            )
        )
    )
    request = SimpleNamespace(app=app)

    section = ls._jobs_section(request)
    sched = section["scheduler"]
    assert sched["error"] is None
    assert sched["total"] == 4
    assert sched["active"] == 2
    assert sched["paused"] == 1
    assert sched["cancelled"] == 1
    assert sched["completed"] == 0
    upcoming = sched["upcoming"]
    assert [item["id"] for item in upcoming] == ["t-soon", "t-late"]
    assert upcoming[0]["kind"] == "alarm"
    assert upcoming[1]["kind"] == "digest"

    agents = section["agents"]
    assert agents["error"] is None
    assert agents["total"] == 2
    assert agents["running"] == 1
    assert agents["names"] == ["Researcher"]


def test_jobs_section_isolates_scheduler_and_agent_failures(monkeypatch):
    import openjarvis.scheduler.store as scheduler_store
    import openjarvis.tools.reminder_tools as reminder_tools

    def _boom(*args, **kwargs):
        raise RuntimeError("db locked")

    monkeypatch.setattr(scheduler_store, "SchedulerStore", _boom)
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: "fake.db")

    class _Manager:
        def list_agents(self):
            raise RuntimeError("agent db broken")

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(agent_manager=_Manager()))
    )
    section = ls._jobs_section(request)
    assert "db locked" in section["scheduler"]["error"]
    assert section["scheduler"]["total"] == 0
    assert "agent db broken" in section["agents"]["error"]
    assert section["agents"]["total"] == 0


def test_jobs_section_without_agent_manager_is_empty(monkeypatch):
    import openjarvis.tools.reminder_tools as reminder_tools
    import openjarvis.scheduler.store as scheduler_store

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))

    class _Store:
        def __init__(self, db_path):
            pass

        def list_tasks(self):
            return []

        def close(self):
            pass

    monkeypatch.setattr(scheduler_store, "SchedulerStore", _Store)
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: "fake.db")
    section = ls._jobs_section(request)
    assert section["scheduler"]["error"] is None
    assert section["scheduler"]["total"] == 0
    assert section["agents"] == {"total": 0, "running": 0, "names": [], "error": None}
