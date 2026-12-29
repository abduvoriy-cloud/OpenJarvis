"""Serve the JARVIS HUD pages and their small control API.

* ``GET /hud`` -- the minimal wake HUD (opens when "Jarvis" is heard).
* ``GET /hud/full`` -- the full-system control HUD (opens on "run full system").
* ``GET/POST /v1/hud/mode`` -- shared wake/full selection so the wake listener
  (a separate process) can switch an already-open HUD.
* ``POST /v1/hud/wake`` -- start / pause / resume / stop the persistent wake
  listener from the full HUD.
* ``GET/POST /v1/hud/voice`` -- read / switch the TTS voice (Piper Uzbek or
  Kokoro English) from the full HUD.

The HUD pages are single self-contained HTML documents (no build step) that
talk to the existing ``/v1/*`` routes. Keeping these routes outside the SPA
catch-all means they work even when the compiled frontend ``static/``
directory is absent.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse

from openjarvis.server.error_utils import internal_error_detail

logger = logging.getLogger(__name__)

router = APIRouter(tags=["hud"])

_BASE_DIR = Path(__file__).parent
_HUD_HTML = _BASE_DIR / "hud.html"
_HUD_FULL_HTML = _BASE_DIR / "hud_full.html"
_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_VALID_MODES = {"wake", "full"}
_WAKE_ACTIONS = {"start", "pause", "resume", "stop"}
_VOICE_CHOICES: Dict[str, Dict[str, str]] = {
    "piper": {"backend": "piper", "voice_id": "uz_UZ-cv30fd02-medium", "label": "Piper · Uzbek"},
    "kokoro": {"backend": "kokoro", "voice_id": "bm_george", "label": "Kokoro · English"},
}


def _mode_path() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "run" / "hud-mode.json"


def read_hud_mode() -> str:
    """Return the stored HUD mode (``wake`` or ``full``); default ``wake``."""
    try:
        payload = json.loads(_mode_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return "wake"
    mode = str(payload.get("mode", "")).strip().lower()
    return mode if mode in _VALID_MODES else "wake"


def write_hud_mode(mode: str) -> Dict[str, Any]:
    """Persist the HUD mode atomically so both HUD pages can follow it."""
    normalised = str(mode or "").strip().lower()
    if normalised not in _VALID_MODES:
        raise ValueError(f"mode must be one of {sorted(_VALID_MODES)}")
    path = _mode_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"mode": normalised, "updated_at": time.time()}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, path)
    return payload


@router.get("/hud", include_in_schema=False)
def hud_page() -> FileResponse:
    """Return the minimal wake HUD shell."""
    return FileResponse(
        _HUD_HTML,
        media_type="text/html; charset=utf-8",
        headers=_NO_STORE_HEADERS,
    )


@router.get("/hud/full", include_in_schema=False)
def hud_full_page() -> FileResponse:
    """Return the full-system control HUD shell."""
    return FileResponse(
        _HUD_FULL_HTML,
        media_type="text/html; charset=utf-8",
        headers=_NO_STORE_HEADERS,
    )


@router.get("/v1/hud/mode")
def get_hud_mode() -> Dict[str, Any]:
    return {"mode": read_hud_mode()}


@router.post("/v1/hud/mode")
def set_hud_mode(body: Dict[str, Any] = Body(default_factory=dict)) -> Dict[str, Any]:
    mode = str(body.get("mode", "")).strip().lower()
    if mode not in _VALID_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"mode must be one of {sorted(_VALID_MODES)}",
        )
    return write_hud_mode(mode)


def _wake_executable() -> list[str]:
    """Command line that launches the persistent voice assistant."""
    exe_name = "jarvis.exe" if os.name == "nt" else "jarvis"
    candidate = Path(sys.executable).with_name(exe_name)
    if candidate.is_file():
        return [str(candidate), "wake", "assist"]
    return [sys.executable, "-m", "openjarvis.cli", "wake", "assist"]


def _spawn_wake_assist(model: str | None = None) -> int:
    """Launch ``jarvis wake assist`` detached and return its PID.

    *model* is the chat model the server is currently serving; passing it
    keeps voice mode on the same model the HUD uses instead of whatever the
    config happens to list first.
    """
    command = _wake_executable()
    model_name = str(model or "").strip()
    if model_name:
        command = [*command, "--model", model_name]
    log_path = _mode_path().parent / "hud-wake.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    # The full HUD is already open; a second window on the next wake would be
    # noise. The wake listener still posts "heard" phrases to the HUD mode.
    env["OPENJARVIS_HUD_ON_WAKE"] = "0"
    log_file = log_path.open("a", encoding="utf-8")
    try:
        kwargs: Dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": log_file,
            "stderr": log_file,
            "env": env,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(command, **kwargs)
    finally:
        log_file.close()
    return int(proc.pid)


def _live_wake_session() -> Dict[str, Any] | None:
    try:
        from openjarvis.speech._wake_runtime import get_live_session

        live = get_live_session()
    except Exception:  # noqa: BLE001 - status probe must not 500 the route
        logger.debug("wake session probe failed", exc_info=True)
        return None
    return live if isinstance(live, dict) else None




def _voice_config_path() -> Path:
    from openjarvis.core.paths import get_config_path
    env = os.environ.get("OPENJARVIS_CONFIG", "").strip()
    if env:
        return Path(env).expanduser()
    return get_config_path()


def _rewrite_voice_in_config(text: str, backend: str, voice_id: str) -> str:
    lines = text.splitlines()
    out = []
    section = ""
    seen = {"speech": set(), "digest": set()}
    targets = {"speech", "digest"}
    def close_section(sec):
        if sec in targets:
            for key, val in (("tts_backend", backend), ("voice_id", voice_id)):
                if key not in seen[sec]:
                    out.append(key + ' = "' + val + '"')
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            close_section(section)
            section = stripped[1:-1].strip()
            out.append(line)
            continue
        if section in targets:
            done = False
            for key, val in (("tts_backend", backend), ("voice_id", voice_id)):
                if stripped.startswith(key) and "=" in stripped:
                    indent = line[:len(line)-len(line.lstrip())]
                    out.append(indent + key + ' = "' + val + '"')
                    seen[section].add(key)
                    done = True
                    break
            if not done:
                out.append(line)
            continue
        out.append(line)
    close_section(section)
    result = "\n".join(out) + "\n"
    return result


def read_hud_voice() -> Dict[str, Any]:
    from openjarvis.core.config import load_config
    from openjarvis.speech._tts_discovery import voice_preferences
    cfg = load_config(_voice_config_path())
    backend, voice_id, _speed = voice_preferences(cfg)
    active = str(backend or "").strip().lower()
    key = active if active in _VOICE_CHOICES else ""
    choices = [{"id": cid, "backend": spec["backend"], "voice_id": spec["voice_id"], "label": spec["label"]} for cid, spec in _VOICE_CHOICES.items()]
    return {"backend": active, "voice_id": voice_id, "choice": key, "choices": choices}


def write_hud_voice(choice: str, request: Request | None = None) -> Dict[str, Any]:
    key = str(choice or "").strip().lower()
    if key not in _VOICE_CHOICES:
        raise ValueError("voice must be one of " + str(sorted(_VOICE_CHOICES)))
    spec = _VOICE_CHOICES[key]
    path = _voice_config_path()
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    updated = _rewrite_voice_in_config(text, spec["backend"], spec["voice_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(updated, encoding="utf-8")
    os.replace(tmp, path)
    try:
        from openjarvis.core.config import load_config as _lc

        cache_clear = getattr(_lc, "cache_clear", None)
        if callable(cache_clear):
            cache_clear()
    except Exception:
        logger.debug("HUD voice switch: config cache clear failed", exc_info=True)
    if request is not None:
        app = request.app
        app.state.tts_backend = None
        app.state.tts_resolved = False
        app.state.tts_resolution_task = None
        try:
            from openjarvis.server.live_status_routes import _TTS_CACHE

            _TTS_CACHE.clear()
        except Exception:
            logger.debug("HUD voice switch: live-status TTS cache clear failed", exc_info=True)
        try:
            from openjarvis.core.config import load_config
            app.state.config = load_config()
        except Exception:
            logger.debug("HUD voice switch: config reload failed", exc_info=True)
    return {"backend": spec["backend"], "voice_id": spec["voice_id"], "choice": key, "label": spec["label"]}


@router.get("/v1/hud/voice")
def get_hud_voice() -> Dict[str, Any]:
    return read_hud_voice()


@router.post("/v1/hud/voice")
def set_hud_voice(request: Request, body: Dict[str, Any] = Body(default_factory=dict)) -> Dict[str, Any]:
    choice = str(body.get("voice") or body.get("choice") or body.get("backend") or "")
    if choice.strip().lower() not in _VOICE_CHOICES:
        raise HTTPException(status_code=400, detail="voice must be one of " + str(sorted(_VOICE_CHOICES)))
    try:
        return write_hud_voice(choice, request)
    except (OSError, UnicodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail=internal_error_detail(
                500,
                exc,
                context="Could not persist HUD voice choice",
                message=(
                    "Could not save the voice choice. "
                    "Check the server logs for details."
                ),
            ),
        ) from exc


@router.post("/v1/hud/wake")
def control_wake(
    request: Request,
    body: Dict[str, Any] = Body(default_factory=dict),
) -> Dict[str, Any]:
    """Start, pause, resume or stop the persistent wake listener."""
    action = str(body.get("action", "")).strip().lower()
    if action not in _WAKE_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"action must be one of {sorted(_WAKE_ACTIONS)}",
        )

    live = _live_wake_session()
    if action == "start":
        if live is not None:
            return {
                "action": action,
                "status": "already_running",
                "pid": live.get("pid"),
            }
        try:
            server_model = str(getattr(request.app.state, "model", "") or "").strip()
            pid = _spawn_wake_assist(model=server_model or None)
        except Exception as exc:  # noqa: BLE001 - report launch failure cleanly
            raise HTTPException(
                status_code=500,
                detail=internal_error_detail(
                    500,
                    exc,
                    context="Could not start wake assistant",
                    message=(
                        "Could not start the wake assistant. "
                        "Check the server logs for details."
                    ),
                ),
            ) from exc
        return {"action": action, "status": "started", "pid": pid}

    if live is None:
        raise HTTPException(status_code=409, detail="No running wake session")

    try:
        from openjarvis.speech._wake_runtime import write_control_request

        write_control_request(
            action,
            session_id=str(live.get("session_id") or ""),
            pid=int(live.get("pid") or 0),
        )
    except Exception as exc:  # noqa: BLE001 - surface control errors to the HUD
        raise HTTPException(
            status_code=500,
            detail=internal_error_detail(
                500,
                exc,
                context="Could not send wake command",
                message=(
                    "Could not send the wake command. "
                    "Check the server logs for details."
                ),
            ),
        ) from exc
    return {"action": action, "status": "requested", "pid": live.get("pid")}
