"""Serve the standalone JARVIS HUD page at ``GET /hud``.

The HUD is a single self-contained HTML document (no build step) that talks to
``/v1/info``, ``/v1/live-status`` and ``/v1/chat/completions``. Keeping the
route outside the SPA catch-all means it works even when the compiled frontend
``static/`` directory is absent.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(tags=["hud"])

_HUD_HTML = Path(__file__).with_name("hud.html")
_NO_STORE_HEADERS = {"Cache-Control": "no-store"}


@router.get("/hud", include_in_schema=False)
def hud_page() -> FileResponse:
    """Return the single-file HUD shell."""
    return FileResponse(
        _HUD_HTML,
        media_type="text/html; charset=utf-8",
        headers=_NO_STORE_HEADERS,
    )
