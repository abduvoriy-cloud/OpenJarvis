"""A2A server — exposes agents via /.well-known/agent.json and /a2a/tasks."""

from __future__ import annotations

import secrets
from typing import Any, Callable, Dict, List, Optional

from openjarvis.a2a.protocol import (
    A2AResponse,
    A2ATask,
    AgentCard,
    TaskState,
)
from openjarvis.core.events import EventBus, EventType


class A2AServer:
    """A2A server that processes incoming tasks via agent execution.

    Can be mounted as routes in the FastAPI server.

    When *auth_token* is set, every :meth:`handle_request` call must present a
    matching bearer token or it is rejected before any agent runs. The token
    is advertised on the agent card's ``authentication`` field. When unset,
    the server is unauthenticated — only mount it on a trusted network.
    """

    def __init__(
        self,
        agent_card: AgentCard,
        *,
        handler: Optional[Callable[[str], str]] = None,
        bus: Optional[EventBus] = None,
        auth_token: Optional[str] = None,
        store_path: Optional[str] = None,
        device_registry: Optional[Any] = None,
    ) -> None:
        self._card = agent_card
        self._handler = handler
        self._bus = bus
        self._auth_token = auth_token or None
        self._device_registry = device_registry
        self._tasks: Dict[str, A2ATask] = {}
        self._store = None
        if store_path:
            from openjarvis.a2a.store import A2ATaskStore

            self._store = A2ATaskStore(store_path)
        if self._auth_token or self._device_registry is not None:
            # Advertise the required scheme on the discovery card.
            self._card.authentication = {"schemes": ["bearer"]}

    @property
    def agent_card(self) -> AgentCard:
        return self._card

    def authenticate(self, token: Optional[str]) -> bool:
        """Validate a presented bearer *token*.

        Accepts the node's master ``auth_token`` (constant-time compare) or a
        paired-device token from the registry. Returns ``True`` when neither
        mechanism is configured (auth disabled).
        """
        if not self._auth_token and self._device_registry is None:
            return True
        if self._auth_token and token and secrets.compare_digest(
            token, self._auth_token
        ):
            return True
        if self._device_registry is not None:
            return self._device_registry.authenticate(token)
        return False

    def _save_task(self, task: A2ATask) -> Optional[A2ATask]:
        self._tasks[task.task_id] = task
        if self._store is not None:
            self._store.save(task)
        return task

    def _get_task(self, task_id: str) -> Optional[A2ATask]:
        task = self._tasks.get(task_id)
        if task is not None:
            return task
        if self._store is not None:
            task = self._store.get(task_id)
            if task is not None:
                self._tasks[task_id] = task
        return task

    def handle_request(
        self,
        request_data: Dict[str, Any],
        *,
        token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Process a JSON-RPC 2.0 A2A request.

        *token* is the bearer credential extracted by the transport (e.g. the
        HTTP ``Authorization`` header). It is validated before dispatch when
        the server is configured with an ``auth_token``.
        """
        req_id = request_data.get("id", "")
        if not self.authenticate(token):
            return A2AResponse(
                error={"code": -32001, "message": "Unauthorized"},
                request_id=req_id,
            ).to_dict()

        method = request_data.get("method", "")
        params = request_data.get("params", {})

        if method == "tasks/send":
            return self._handle_task_send(params, req_id)
        elif method == "tasks/get":
            return self._handle_task_get(params, req_id)
        elif method == "tasks/cancel":
            return self._handle_task_cancel(params, req_id)
        else:
            return A2AResponse(
                error={"code": -32601, "message": f"Method not found: {method}"},
                request_id=req_id,
            ).to_dict()

    def _handle_task_send(self, params: Dict[str, Any], req_id: str) -> Dict[str, Any]:
        """Handle tasks/send — create and execute a task."""
        input_text = params.get("message", {}).get("parts", [{}])[0].get("text", "")
        if not input_text:
            input_text = params.get("input", "")

        task = A2ATask(input_text=input_text)
        self._save_task(task)

        if self._bus:
            self._bus.publish(
                EventType.A2A_TASK_RECEIVED,
                {"task_id": task.task_id, "input": input_text},
            )

        # Execute
        task.state = TaskState.WORKING
        self._save_task(task)
        try:
            if self._handler:
                result = self._handler(input_text)
            else:
                result = f"No handler configured for A2A task: {input_text}"
            task.output_text = result
            task.state = TaskState.COMPLETED
            task.history.append({"role": "agent", "content": result})
        except Exception as exc:
            task.output_text = str(exc)
            task.state = TaskState.FAILED

        self._save_task(task)
        if self._bus:
            self._bus.publish(
                EventType.A2A_TASK_COMPLETED,
                {"task_id": task.task_id, "state": task.state.value},
            )

        return A2AResponse(result=task.to_dict(), request_id=req_id).to_dict()

    def _handle_task_get(self, params: Dict[str, Any], req_id: str) -> Dict[str, Any]:
        """Handle tasks/get — retrieve task status."""
        task_id = params.get("id", "")
        task = self._get_task(task_id)
        if not task:
            return A2AResponse(
                error={"code": -32602, "message": f"Task not found: {task_id}"},
                request_id=req_id,
            ).to_dict()
        return A2AResponse(result=task.to_dict(), request_id=req_id).to_dict()

    def _handle_task_cancel(
        self,
        params: Dict[str, Any],
        req_id: str,
    ) -> Dict[str, Any]:
        """Handle tasks/cancel — cancel a running task."""
        task_id = params.get("id", "")
        task = self._get_task(task_id)
        if not task:
            return A2AResponse(
                error={"code": -32602, "message": f"Task not found: {task_id}"},
                request_id=req_id,
            ).to_dict()
        task.state = TaskState.CANCELED
        self._save_task(task)
        return A2AResponse(result=task.to_dict(), request_id=req_id).to_dict()

    def get_routes(self) -> List[Dict[str, Any]]:
        """Return route definitions for mounting in a web framework."""
        return [
            {
                "path": "/.well-known/agent.json",
                "method": "GET",
                "handler": "agent_card",
            },
            {"path": "/a2a/tasks", "method": "POST", "handler": "handle_request"},
        ]


__all__ = ["A2AServer"]
