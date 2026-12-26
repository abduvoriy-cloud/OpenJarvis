"""Serve the JARVIS HUD pages and their small control API.

* ``GET /hud`` -- the minimal wake HUD (opens when "Jarvis" is heard).
* ``GET /hud/full`` -- the full-system control HUD (opens on "run full system").
* ``GET/POST /v1/hud/mode`` -- shared wake/full selection so the wake listener
  (a separate process) can switch an already-open HUD.
* ``POST /v1/hud/wake`` -- start / pause / resume / stop the persistent wake
  listener from the full HUD.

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

logger = logging.getLogger(__name__)

router = APIRouter(tags=["hud"])

_BASE_DIR = Path(__file__).parent
_HUD_HTML = _BASE_DIR / "hud.html"
_HUD_FULL_HTML = _BASE_DIR / "hud_full.html"
_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_VALID_MODES = {"wake", "full"}
_WAKE_ACTIONS = {"start", "pause", "resume", "stop"}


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
            logger.warning("Could not start wake assistant: %s", exc)
            raise HTTPException(
                status_code=500, detail=f"Could not start wake assistant: {exc}"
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
            status_code=500, detail=f"Could not send wake command: {exc}"
        ) from exc
    return {"action": action, "status": "requested", "pid": live.get("pid")}
