"""Tests for the background asyncio loop runner."""

from __future__ import annotations

import asyncio
import threading

from openjarvis.engine._async_loop import AsyncLoopRunner


def test_shutdown_finalises_async_generators_left_suspended():
    """A generator suspended outside any task still gets ``aclose`` on shutdown."""
    runner = AsyncLoopRunner(name="test-runner")
    closed = threading.Event()
    holder = []

    async def generator():
        try:
            yield "token"
            await asyncio.sleep(60)
        finally:
            closed.set()

    async def start():
        agen = generator()
        holder.append(agen)
        return await agen.__anext__()

    assert runner.run(start()) == "token"
    assert closed.is_set() is False

    runner.shutdown()

    assert runner.is_closed is True
    assert closed.is_set(), "shutdown did not close the suspended async generator"
    holder.clear()
