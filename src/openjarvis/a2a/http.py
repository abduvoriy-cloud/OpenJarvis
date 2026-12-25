"""HTTP transport for the A2A server (FastAPI).

Exposes an :class:`A2AServer` over the two well-known routes:

* ``GET /.well-known/agent.json`` — agent discovery card
* ``POST /a2a/tasks`` — JSON-RPC 2.0 task endpoint

It also serves an installable mobile web client (PWA) for browsers on the
same network: ``GET /`` (chat form), ``GET /manifest.webmanifest``,
``GET /sw.js`` and the icons. The shell is public and static; the bearer
token is entered in the browser and sent only to ``/a2a/tasks``.

Bearer authentication is enforced on the task endpoint when the server was
configured with an ``auth_token``; a missing or wrong token yields HTTP 401
with a JSON-RPC ``-32001`` body. Discovery stays readable so peers can learn
which authentication scheme the node requires.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from openjarvis.a2a.protocol import A2AResponse
from openjarvis.a2a.server import A2AServer


def _bearer_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = value.strip()
    return token or None


def create_a2a_app(server: A2AServer, *, web_enabled: bool = True) -> FastAPI:
    """Return a FastAPI app exposing *server* over HTTP.

    With *web_enabled* (the default) the app also serves the mobile PWA shell
    and its static assets. Pass ``False`` for a protocol-only node.
    """
    app = FastAPI(
        title="OpenJarvis A2A",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    if web_enabled:
        from openjarvis.a2a.web import (
            ICON_SVG,
            SERVICE_WORKER_JS,
            WEB_HTML,
            icon_png,
            manifest_json,
        )

        @app.get("/", include_in_schema=False)
        def web_client() -> Response:
            return Response(
                content=WEB_HTML,
                media_type="text/html; charset=utf-8",
                headers={"Cache-Control": "no-cache"},
            )

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def web_manifest() -> Response:
            card = server.agent_card
            return Response(
                content=manifest_json(card.name, card.description),
                media_type="application/manifest+json",
                headers={"Cache-Control": "no-cache"},
            )

        @app.get("/sw.js", include_in_schema=False)
        def service_worker() -> Response:
            return Response(
                content=SERVICE_WORKER_JS,
                media_type="application/javascript",
                headers={
                    "Cache-Control": "no-cache",
                    "Service-Worker-Allowed": "/",
                },
            )

        @app.get("/icon.svg", include_in_schema=False)
        def icon_svg() -> Response:
            return Response(
                content=ICON_SVG,
                media_type="image/svg+xml",
                headers={"Cache-Control": "public, max-age=86400"},
            )

        @app.get("/icons/icon-{size}.png", include_in_schema=False)
        def icon(size: int) -> Response:
            if size not in (192, 512):
                return Response(status_code=404)
            return Response(
                content=icon_png(size),
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=86400"},
            )

    @app.get("/.well-known/agent.json")
    def agent_card() -> Dict[str, Any]:
        return server.agent_card.to_dict()

    @app.post("/a2a/tasks")
    async def tasks(request: Request) -> Any:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                status_code=400,
                content=A2AResponse(
                    error={"code": -32700, "message": "Parse error"},
                ).to_dict(),
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                status_code=400,
                content=A2AResponse(
                    error={"code": -32600, "message": "Invalid Request"},
                ).to_dict(),
            )
        token = _bearer_token(request)
        if not server.authenticate(token):
            return JSONResponse(
                status_code=401,
                content=A2AResponse(
                    error={"code": -32001, "message": "Unauthorized"},
                    request_id=str(payload.get("id", "")),
                ).to_dict(),
            )
        return server.handle_request(payload, token=token)

    return app


__all__ = ["create_a2a_app"]
