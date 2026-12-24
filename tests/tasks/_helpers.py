"""Shared test tools for the verified task workflow.

The fake tools deliberately reuse real low-risk tool names when a test needs
planning to auto-approve them, so the test exercises the real planner risk
policy instead of bypassing it.  Their execution behavior is observable:
calls are recorded and optional events let a test coordinate parallelism or a
mid-flight cancellation.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


class FakeTool(BaseTool):
    """A controllable tool with a real ``ToolSpec``."""

    def __init__(
        self,
        name: str,
        *,
        requires_confirmation: bool = False,
        behavior: Callable[[dict[str, Any]], ToolResult] | None = None,
        parameters: dict[str, Any] | None = None,
    ) -> None:
        self._name = name
        self._requires_confirmation = requires_confirmation
        self._behavior = behavior
        self._parameters = parameters or {
            "type": "object",
            "properties": {
                "value": {"type": "string"},
                "path": {"type": "string"},
                "content": {"type": "string"},
                "expression": {"type": "string"},
                "thought": {"type": "string"},
            },
        }
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self._name,
            description=f"Fake tool {self._name} used by task tests.",
            parameters=self._parameters,
            requires_confirmation=self._requires_confirmation,
        )

    def execute(self, **params: Any) -> ToolResult:
        with self._lock:
            self.calls.append(dict(params))
        if self._behavior is not None:
            return self._behavior(dict(params))
        return ToolResult(tool_name=self._name, content=f"{self._name}: ok", success=True)


class BarrierTool(FakeTool):
    """Waits at a barrier so two actions can only pass if they run in parallel."""

    def __init__(
        self,
        name: str,
        barrier: threading.Barrier,
        *,
        on_start: Callable[[str], None] | None = None,
        on_finish: Callable[[str], None] | None = None,
    ) -> None:
        self.barrier = barrier
        self.on_start = on_start
        self.on_finish = on_finish

        def behavior(_params: dict[str, Any]) -> ToolResult:
            if self.on_start is not None:
                self.on_start(name)
            self.barrier.wait(timeout=3.0)
            if self.on_finish is not None:
                self.on_finish(name)
            return ToolResult(tool_name=name, content=f"{name}: parallel ok", success=True)

        super().__init__(name, behavior=behavior)


class BlockingTool(FakeTool):
    """Blocks in ``execute`` until released, signalling when it starts."""

    def __init__(self, name: str) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

        def behavior(_params: dict[str, Any]) -> ToolResult:
            self.started.set()
            self.release.wait(timeout=5.0)
            return ToolResult(tool_name=name, content=f"{name}: released", success=True)

        super().__init__(name, behavior=behavior)


class RaisingTool(FakeTool):
    """Raises from ``execute`` so the executor has to report a real failure."""

    def __init__(self, name: str) -> None:
        def behavior(_params: dict[str, Any]) -> ToolResult:
            raise RuntimeError("simulated tool crash")

        super().__init__(name, behavior=behavior)


def slow_success(name: str, delay: float = 0.05, counter: dict[str, int] | None = None):
    def behavior(_params: dict[str, Any]) -> ToolResult:
        if counter is not None:
            counter["calls"] = counter.get("calls", 0) + 1
        time.sleep(delay)
        return ToolResult(tool_name=name, content=f"{name}: done", success=True)

    return behavior
