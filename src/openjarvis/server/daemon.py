"""Register daemon state only after Uvicorn has opened its listening socket."""

from __future__ import annotations

import os
import socket
from typing import Any

import uvicorn

from openjarvis.cli.daemon_cmd import clear_server_state, record_server_state


class DaemonServer(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if not self.started:
            return
        listener = next(
            sock for server in self.servers for sock in (server.sockets or [])
        )
        host, port = listener.getsockname()[:2]
        try:
            record_server_state(os.getpid(), host, port)
        except Exception:
            # A second supervised server must not take over an existing live
            # daemon's entry. Close this listener and its application cleanly.
            await self.shutdown(sockets=sockets)
            raise


def run_server(app: Any, *, host: str, port: int, log_level: str = "info") -> None:
    # Defense in depth for embedders that built an app for loopback (or with a
    # hand-rolled ASGI app) and then chose a public interface here. The CLI
    # already checks before building; this is the last chokepoint before a
    # socket is opened.
    from openjarvis.server.auth_middleware import enforce_bind_safety

    state = getattr(app, "state", None)
    api_key = getattr(state, "api_key", "") if state is not None else ""
    if not isinstance(api_key, str):
        api_key = ""
    enforce_bind_safety(
        host,
        api_key=api_key or os.environ.get("OPENJARVIS_API_KEY", ""),
    )
    server = DaemonServer(
        uvicorn.Config(app, host=host, port=port, log_level=log_level)
    )
    try:
        server.run()
    finally:
        # Includes startup failure: remove a parent-created pending entry, but
        # never an entry belonging to a different server process.
        clear_server_state(os.getpid())
