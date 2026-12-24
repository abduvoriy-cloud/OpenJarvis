"""HTTP transport for the A2A server (FastAPI).

Exposes an :class:`A2AServer` over the two well-known routes:

* ``GET /.well-known/agent.json`` — agent discovery card
* ``POST /a2a/tasks`` — JSON-RPC 2.0 task endpoint

Bearer authentication is enforced on the task endpoint when the server was
configured with an ``auth_token``; a missing or wrong token yields HTTP 401
with a JSON-RPC ``-32001`` body. Discovery stays readable so peers can learn
which authentication scheme the node requires.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from openjarvis.a2a.protocol import A2AResponse
from openjarvis.a2a.server import A2AServer


def _bearer_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = value.strip()
    return token or None


def create_a2a_app(server: A2AServer) -> FastAPI:
    """Return a FastAPI app exposing *server* over HTTP."""
    app = FastAPI(
        title="OpenJarvis A2A",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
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
