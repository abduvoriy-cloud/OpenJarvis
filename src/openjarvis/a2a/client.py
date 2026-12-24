"""A2A client — discover and call external A2A agents."""

from __future__ import annotations

from typing import Any, Dict, Optional

from openjarvis.a2a.protocol import A2ARequest, A2ATask, AgentCard


class A2AClientError(RuntimeError):
    """Raised when a remote A2A node rejects a request.

    Covers both JSON-RPC error objects (``code``) and HTTP-level failures
    such as ``401`` when a bearer token is missing or wrong (``status_code``).
    """

    def __init__(
        self,
        message: str,
        *,
        code: Optional[int] = None,
        status_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class A2AClient:
    """Client for calling external A2A-compatible agents.

    Discovers agent capabilities via /.well-known/agent.json and
    sends tasks via /a2a/tasks. When *auth_token* is supplied it is sent as
    ``Authorization: Bearer <token>`` on every request (including discovery).
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 30.0,
        auth_token: Optional[str] = None,
        ca_cert: Optional[str] = None,
        verify_tls: bool = True,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._auth_token = auth_token or None
        self._verify: Any = ca_cert if ca_cert else verify_tls
        self._card: Optional[AgentCard] = None

    def _headers(self) -> Dict[str, str]:
        if self._auth_token:
            return {"Authorization": f"Bearer {self._auth_token}"}
        return {}

    @staticmethod
    def _http_error(resp: Any) -> A2AClientError:
        detail = ""
        try:
            body = resp.json()
            error = body.get("error") if isinstance(body, dict) else None
            if isinstance(error, dict):
                detail = str(error.get("message", "") or "")
        except Exception:
            detail = ""
        message = detail or f"HTTP {resp.status_code}"
        return A2AClientError(message, status_code=resp.status_code)

    def discover(self) -> AgentCard:
        """Fetch the agent card from /.well-known/agent.json."""
        import httpx

        resp = httpx.get(
            f"{self._base_url}/.well-known/agent.json",
            headers=self._headers(),
            timeout=self._timeout,
            verify=self._verify,
        )
        if resp.status_code >= 400:
            raise self._http_error(resp)
        data = resp.json()
        self._card = AgentCard(
            name=data.get("name", ""),
            description=data.get("description", ""),
            url=data.get("url", self._base_url),
            version=data.get("version", ""),
            capabilities=data.get("capabilities", []),
            skills=data.get("skills", []),
            authentication=data.get("authentication", {}) or {},
        )
        return self._card

    def _post(self, request: A2ARequest) -> Dict[str, Any]:
        import httpx

        resp = httpx.post(
            f"{self._base_url}/a2a/tasks",
            json=request.to_dict(),
            headers=self._headers(),
            timeout=self._timeout,
            verify=self._verify,
        )
        if resp.status_code >= 400:
            raise self._http_error(resp)
        try:
            data = resp.json()
        except Exception as exc:
            raise A2AClientError("A2A node returned invalid JSON") from exc
        error = data.get("error") if isinstance(data, dict) else None
        if error:
            raise A2AClientError(
                str(error.get("message", "A2A error")),
                code=error.get("code"),
            )
        result = data.get("result") if isinstance(data, dict) else None
        return result if isinstance(result, dict) else {}

    def send_task(self, input_text: str, **kwargs: Any) -> A2ATask:
        """Send a task to the remote agent and return the result."""
        request = A2ARequest(
            method="tasks/send",
            params={
                "message": {
                    "role": "user",
                    "parts": [{"text": input_text}],
                },
            },
        )
        result = self._post(request)
        return A2ATask(
            task_id=result.get("id", ""),
            state=result.get("state", "unknown"),
            input_text=result.get("input", input_text),
            output_text=result.get("output", ""),
            history=result.get("history", []),
            metadata=result.get("metadata", {}) or {},
        )

    def get_task(self, task_id: str) -> A2ATask:
        """Get the status of a previously submitted task."""
        request = A2ARequest(
            method="tasks/get",
            params={"id": task_id},
        )
        result = self._post(request)
        return A2ATask(
            task_id=result.get("id", task_id),
            state=result.get("state", "unknown"),
            input_text=result.get("input", ""),
            output_text=result.get("output", ""),
            history=result.get("history", []),
            metadata=result.get("metadata", {}) or {},
        )

    def cancel_task(self, task_id: str) -> A2ATask:
        """Cancel a running task."""
        request = A2ARequest(
            method="tasks/cancel",
            params={"id": task_id},
        )
        result = self._post(request)
        return A2ATask(
            task_id=result.get("id", task_id),
            state=result.get("state", "canceled"),
            output_text=result.get("output", ""),
        )


__all__ = ["A2AClient", "A2AClientError"]
