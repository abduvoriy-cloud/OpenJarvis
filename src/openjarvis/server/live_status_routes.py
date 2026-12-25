"""Live system status for the GUI overview page.

``GET /v1/live-status`` composes a read-only, best-effort snapshot of the
machine and runtime:

* system hardware and live CPU / RAM / GPU load
* microphone device, ownership guard, wake listener and voice capabilities
* configured speech backends
* connectors and their connection state
* scheduled jobs and running managed agents

Every section is isolated: a failure in one probe becomes an ``error`` field
on that section instead of failing the request. Unavailable measurements are
reported as ``null`` (or ``available: false``) with a reason, never invented.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, is_dataclass
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["live-status"])

_HARDWARE_TTL_SECONDS = 300.0
_TTS_TTL_SECONDS = 15.0
_HARDWARE_CACHE: Dict[str, Any] = {}
_TTS_CACHE: Dict[str, Any] = {}


def _reset_caches() -> None:
    """Clear memoized probes (used by tests)."""
    _HARDWARE_CACHE.clear()
    _TTS_CACHE.clear()


def _request_config(request: Request) -> Any:
    config = getattr(request.app.state, "config", None)
    if config is not None:
        return config
    try:
        from openjarvis.core.config import load_config

        return load_config()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


def _hardware_snapshot() -> Dict[str, Any]:
    """Detect hardware once and memoize it (detection spawns subprocesses)."""
    now = time.monotonic()
    cached = _HARDWARE_CACHE.get("value")
    cached_at = _HARDWARE_CACHE.get("at", 0.0)
    if cached is not None and now - cached_at < _HARDWARE_TTL_SECONDS:
        return cached

    from openjarvis.core.config import detect_hardware

    hw = detect_hardware()
    gpu = getattr(hw, "gpu", None)
    value: Dict[str, Any] = {
        "platform": str(getattr(hw, "platform", "") or ""),
        "cpu_brand": str(getattr(hw, "cpu_brand", "") or ""),
        "cpu_count": int(getattr(hw, "cpu_count", 0) or 0),
        "ram_gb": float(getattr(hw, "ram_gb", 0.0) or 0.0),
        "gpu": (
            {
                "vendor": str(getattr(gpu, "vendor", "") or ""),
                "name": str(getattr(gpu, "name", "") or ""),
                "vram_gb": float(getattr(gpu, "vram_gb", 0.0) or 0.0),
                "compute_capability": str(
                    getattr(gpu, "compute_capability", "") or ""
                ),
                "count": int(getattr(gpu, "count", 0) or 0),
            }
            if gpu is not None
            else None
        ),
    }
    _HARDWARE_CACHE["value"] = value
    _HARDWARE_CACHE["at"] = now
    return value


def _empty_gpu_live(reason: str = "") -> Dict[str, Any]:
    return {
        "live": False,
        "utilization_percent": None,
        "memory_used_mb": None,
        "memory_total_mb": None,
        "temperature_c": None,
        "power_w": None,
        "reason": reason,
    }


def _sample_gpu_live() -> Dict[str, Any]:
    """Sample live NVIDIA metrics through pynvml; never raises."""
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import pynvml  # type: ignore
    except Exception as exc:
        return _empty_gpu_live(f"pynvml not installed: {exc}")

    try:
        pynvml.nvmlInit()
    except Exception as exc:
        return _empty_gpu_live(f"NVML unavailable: {exc}")

    try:
        try:
            count = int(pynvml.nvmlDeviceGetCount())
        except Exception as exc:
            return _empty_gpu_live(f"NVML device count failed: {exc}")
        if count <= 0:
            return _empty_gpu_live("no NVIDIA GPU visible")

        try:
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception as exc:
            return _empty_gpu_live(f"NVML handle failed: {exc}")

        result = _empty_gpu_live("")
        result["live"] = True
        for key, getter in (
            ("utilization_percent", lambda: float(
                pynvml.nvmlDeviceGetUtilizationRates(handle).gpu
            )),
            ("temperature_c", lambda: float(
                pynvml.nvmlDeviceGetTemperature(
                    handle, pynvml.NVML_TEMPERATURE_GPU
                )
            )),
            ("power_w", lambda: round(
                pynvml.nvmlDeviceGetPowerUsage(handle) / 1000.0, 1
            )),
        ):
            try:
                result[key] = getter()
            except Exception:
                result[key] = None
        try:
            mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
            result["memory_used_mb"] = round(float(mem.used) / (1024**2), 1)
            result["memory_total_mb"] = round(float(mem.total) / (1024**2), 1)
        except Exception:
            result["memory_used_mb"] = None
            result["memory_total_mb"] = None
        return result
    finally:
        try:
            pynvml.nvmlShutdown()
        except Exception:
            pass


def _system_section() -> Dict[str, Any]:
    section: Dict[str, Any] = {
        "cpu": {"percent": None, "count": None, "brand": "", "platform": ""},
        "memory": {"percent": None, "used_gb": None, "total_gb": None},
        "gpu": None,
        "error": None,
    }
    errors: list[str] = []
    hardware_gpu: Optional[Dict[str, Any]] = None

    try:
        hw = _hardware_snapshot()
        section["cpu"]["count"] = hw.get("cpu_count")
        section["cpu"]["brand"] = hw.get("cpu_brand", "")
        section["cpu"]["platform"] = hw.get("platform", "")
        if hw.get("ram_gb"):
            section["memory"]["total_gb"] = hw.get("ram_gb")
        if hw.get("gpu"):
            hardware_gpu = dict(hw["gpu"])
    except Exception as exc:
        errors.append(f"hardware detection: {exc}")

    try:
        import psutil

        section["cpu"]["percent"] = round(
            float(psutil.cpu_percent(interval=None)), 1
        )
        mem = psutil.virtual_memory()
        section["memory"]["percent"] = round(float(mem.percent), 1)
        section["memory"]["used_gb"] = round(float(mem.used) / (1024**3), 1)
        section["memory"]["total_gb"] = round(float(mem.total) / (1024**3), 1)
    except Exception as exc:
        errors.append(f"psutil: {exc}")

    gpu: Dict[str, Any] = hardware_gpu or {
        "vendor": "",
        "name": "",
        "vram_gb": 0.0,
        "compute_capability": "",
        "count": 0,
    }
    try:
        live = _sample_gpu_live()
    except Exception as exc:
        live = _empty_gpu_live(f"GPU sampling failed: {exc}")
    gpu.update(live)
    if not gpu.get("name") and live.get("live"):
        gpu["name"] = "NVIDIA GPU"
    section["gpu"] = gpu
    if errors:
        section["error"] = "; ".join(errors)
    return section


# ---------------------------------------------------------------------------
# Microphone / voice
# ---------------------------------------------------------------------------


def _microphone_section(config: Any) -> Dict[str, Any]:
    section: Dict[str, Any] = {
        "input": None,
        "guard_owner": None,
        "guard_held": False,
        "wake": {"state": "unknown", "reason": "", "details": {}},
        "voice": {"ready": False, "capabilities": []},
        "error": None,
    }
    errors: list[str] = []

    try:
        from openjarvis.speech._voice_diagnostics import check_capabilities

        reports = check_capabilities()
        capabilities = [report.as_dict() for report in reports]
        section["voice"] = {
            "ready": bool(capabilities)
            and all(bool(item.get("ready")) for item in capabilities),
            "capabilities": capabilities,
        }
    except Exception as exc:
        errors.append(f"voice diagnostics: {exc}")

    try:
        from openjarvis.speech._audio_device import AudioDeviceManager

        info = AudioDeviceManager().describe()
        if is_dataclass(info):
            payload = asdict(info)
        else:
            payload = {
                key: getattr(info, key, None)
                for key in (
                    "index",
                    "name",
                    "default_samplerate",
                    "max_input_channels",
                    "supports_target_format",
                    "resolved",
                    "error",
                    "resolved_sample_rate",
                    "resolved_channels",
                )
            }
        resolved = bool(payload.get("resolved"))
        payload["resolved"] = resolved
        payload["unavailable"] = not resolved
        section["input"] = payload
    except Exception as exc:
        errors.append(f"audio device: {exc}")

    try:
        from openjarvis.speech._audio_device import AudioDeviceGuard

        guard = AudioDeviceGuard.instance()
        section["guard_owner"] = guard.owner
        section["guard_held"] = bool(guard.is_held)
    except Exception as exc:
        errors.append(f"audio guard: {exc}")

    try:
        from openjarvis.observability.status_registry import probe_wake

        state, reason, details = probe_wake(config)
        section["wake"] = {
            "state": state,
            "reason": reason,
            "details": details if isinstance(details, dict) else {},
        }
    except Exception as exc:
        errors.append(f"wake probe: {exc}")

    if errors:
        section["error"] = "; ".join(errors)
    return section


# ---------------------------------------------------------------------------
# Speech configuration + TTS availability
# ---------------------------------------------------------------------------


def _tts_probe(preferred: str) -> Dict[str, Any]:
    now = time.monotonic()
    cached = _TTS_CACHE.get("value")
    if (
        cached is not None
        and _TTS_CACHE.get("key") == preferred
        and now - _TTS_CACHE.get("at", 0.0) < _TTS_TTL_SECONDS
    ):
        return cached

    try:
        from openjarvis.speech._tts_discovery import (
            default_voice_for,
            get_tts_backend,
        )

        backend = get_tts_backend(preferred)
        if backend is None:
            value: Dict[str, Any] = {
                "available": False,
                "backend": preferred,
                "default_voice": default_voice_for(preferred),
                "reason": "no usable text-to-speech backend found",
            }
        else:
            backend_id = str(getattr(backend, "backend_id", "") or preferred)
            value = {
                "available": True,
                "backend": backend_id,
                "default_voice": default_voice_for(backend_id),
                "reason": "",
            }
    except Exception as exc:
        value = {
            "available": False,
            "backend": preferred,
            "default_voice": "",
            "reason": str(exc),
        }

    _TTS_CACHE["value"] = value
    _TTS_CACHE["key"] = preferred
    _TTS_CACHE["at"] = now
    return value


def _speech_section(config: Any) -> Dict[str, Any]:
    speech = getattr(config, "speech", None)
    stt_backend = str(getattr(speech, "backend", "") or "")
    stt_model = str(getattr(speech, "model", "") or "")
    language = str(getattr(speech, "language", "") or "")
    tts_backend = str(getattr(speech, "tts_backend", "") or "")
    voice_id = str(getattr(speech, "voice_id", "") or "")
    probe = _tts_probe(tts_backend)
    return {
        "stt": {
            "backend": stt_backend,
            "model": stt_model,
            "language": language,
        },
        "tts": {
            "backend": tts_backend,
            "configured_voice_id": voice_id,
            "available": bool(probe.get("available")),
            "active_backend": str(probe.get("backend", "") or ""),
            "default_voice": str(probe.get("default_voice", "") or ""),
            "reason": str(probe.get("reason", "") or ""),
        },
    }


# ---------------------------------------------------------------------------
# Integrations (connectors)
# ---------------------------------------------------------------------------


def _integrations_section() -> Dict[str, Any]:
    section: Dict[str, Any] = {
        "total": 0,
        "connected": 0,
        "items": [],
        "error": None,
    }
    try:
        from openjarvis.core.registry import ConnectorRegistry
        from openjarvis.server.connectors_router import (
            _ensure_connectors_registered,
            get_or_create_connector,
            summarize_connector,
        )

        _ensure_connectors_registered()
        items: list[Dict[str, Any]] = []
        for key in sorted(ConnectorRegistry.keys()):
            try:
                instance = get_or_create_connector(key)
                summary = summarize_connector(key, instance)
                items.append(
                    {
                        "connector_id": str(summary.get("connector_id", key)),
                        "display_name": str(summary.get("display_name", key)),
                        "auth_type": str(summary.get("auth_type", "unknown")),
                        "connected": bool(summary.get("connected", False)),
                        "chunks": int(summary.get("chunks", 0) or 0),
                    }
                )
            except Exception as exc:
                items.append(
                    {
                        "connector_id": key,
                        "display_name": key,
                        "auth_type": "unknown",
                        "connected": False,
                        "chunks": 0,
                        "error": str(exc),
                    }
                )
        section["items"] = items
        section["total"] = len(items)
        section["connected"] = sum(1 for item in items if item.get("connected"))
    except Exception as exc:
        section["error"] = str(exc)
    return section


# ---------------------------------------------------------------------------
# Jobs (scheduler tasks + managed agents)
# ---------------------------------------------------------------------------


def _jobs_section(request: Request) -> Dict[str, Any]:
    section: Dict[str, Any] = {
        "scheduler": {
            "total": 0,
            "active": 0,
            "paused": 0,
            "completed": 0,
            "cancelled": 0,
            "upcoming": [],
            "error": None,
        },
        "agents": {"total": 0, "running": 0, "names": [], "error": None},
    }

    try:
        from openjarvis.scheduler.store import SchedulerStore
        from openjarvis.tools.reminder_tools import _scheduler_db_path

        store = SchedulerStore(_scheduler_db_path())
        try:
            tasks = store.list_tasks()
        finally:
            store.close()

        scheduler = section["scheduler"]
        upcoming: list[Dict[str, Any]] = []
        for task in tasks:
            status = str(task.get("status", "") or "")
            scheduler["total"] += 1
            if status in ("active", "paused", "completed", "cancelled"):
                scheduler[status] += 1
            if status != "active" or not task.get("next_run"):
                continue
            metadata = task.get("metadata") or {}
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except Exception:
                    metadata = {}
            if not isinstance(metadata, dict):
                metadata = {}
            upcoming.append(
                {
                    "id": str(task.get("id", "") or ""),
                    "prompt": str(task.get("prompt", "") or "")[:200],
                    "schedule_type": str(task.get("schedule_type", "") or ""),
                    "schedule_value": str(task.get("schedule_value", "") or ""),
                    "next_run": task.get("next_run"),
                    "last_run": task.get("last_run"),
                    "agent": str(task.get("agent", "") or ""),
                    "kind": str(metadata.get("kind", "") or ""),
                }
            )
        upcoming.sort(key=lambda item: str(item.get("next_run") or ""))
        scheduler["upcoming"] = upcoming[:5]
    except Exception as exc:
        section["scheduler"]["error"] = str(exc)

    try:
        manager = getattr(request.app.state, "agent_manager", None)
        if manager is not None:
            agents = manager.list_agents() or []
            running: list[str] = []
            for agent in agents:
                if isinstance(agent, dict):
                    status = agent.get("status", "")
                    name = agent.get("name") or agent.get("id") or ""
                else:
                    status = getattr(agent, "status", "")
                    name = getattr(agent, "name", "") or getattr(
                        agent, "id", ""
                    )
                if str(status) == "running":
                    running.append(str(name))
            section["agents"] = {
                "total": len(agents),
                "running": len(running),
                "names": running,
                "error": None,
            }
    except Exception as exc:
        section["agents"]["error"] = str(exc)

    return section


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


def _safe_section(func: Any, default_factory: Any) -> Dict[str, Any]:
    """Run one section probe, turning any escape into an ``error`` field."""
    try:
        return func()
    except Exception as exc:
        logger.debug("live-status section failed: %s", exc, exc_info=True)
        result = default_factory()
        if isinstance(result, dict):
            result["error"] = str(exc)
        return result


@router.get("/live-status")
def live_status(request: Request) -> Dict[str, Any]:
    """Return a live, best-effort snapshot for the GUI overview page."""
    config = _request_config(request)
    return {
        "generated_at": time.time(),
        "system": _safe_section(
            _system_section,
            lambda: {
                "cpu": {
                    "percent": None,
                    "count": None,
                    "brand": "",
                    "platform": "",
                },
                "memory": {"percent": None, "used_gb": None, "total_gb": None},
                "gpu": None,
                "error": None,
            },
        ),
        "microphone": _safe_section(
            lambda: _microphone_section(config),
            lambda: {
                "input": None,
                "guard_owner": None,
                "guard_held": False,
                "wake": {"state": "unknown", "reason": "", "details": {}},
                "voice": {"ready": False, "capabilities": []},
                "error": None,
            },
        ),
        "speech": _safe_section(
            lambda: _speech_section(config),
            lambda: {
                "stt": {"backend": "", "model": "", "language": ""},
                "tts": {
                    "backend": "",
                    "configured_voice_id": "",
                    "available": False,
                    "active_backend": "",
                    "default_voice": "",
                    "reason": "",
                },
            },
        ),
        "integrations": _safe_section(
            _integrations_section,
            lambda: {"total": 0, "connected": 0, "items": [], "error": None},
        ),
        "jobs": _safe_section(
            lambda: _jobs_section(request),
            lambda: {
                "scheduler": {
                    "total": 0,
                    "active": 0,
                    "paused": 0,
                    "completed": 0,
                    "cancelled": 0,
                    "upcoming": [],
                    "error": None,
                },
                "agents": {
                    "total": 0,
                    "running": 0,
                    "names": [],
                    "error": None,
                },
            },
        ),
    }


__all__ = ["router", "live_status"]
