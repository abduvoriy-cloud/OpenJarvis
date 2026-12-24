"""Shared isolated helpers for Mission 15 tests.

Every test uses an explicit temporary ``ComputerStore`` root and, when a
backend is needed, the deterministic ``FixtureDesktopBackend``.  No test in
this package touches the developer's real desktop, configuration or memory.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from openjarvis.computer.engine import ComputerEngine
from openjarvis.computer.store import ComputerStore


def desktop_config(
    *,
    enabled: bool = True,
    max_width: int = 1920,
    max_height: int = 1080,
    timeout_seconds: float = 5.0,
    allow_ocr: bool = True,
    allowed_dirs: Any = None,
    browser_enabled: bool = False,
    vision_model: str = "",
) -> Any:
    """Minimal config object carrying isolated tool/security sections.

    ``allowed_dirs`` scopes the guarded file/terminal primitives.  Browser
    access stays deny-by-default unless a test explicitly passes
    ``browser_enabled=True``.  No ambient configuration is consulted.
    """
    desktop = SimpleNamespace(
        enabled=enabled,
        max_width=max_width,
        max_height=max_height,
        timeout_seconds=timeout_seconds,
        allow_ocr=allow_ocr,
    )
    browser = SimpleNamespace(enabled=browser_enabled)
    tools = SimpleNamespace(desktop=desktop, browser=browser)
    dirs = [str(path) for path in (allowed_dirs or [])]
    security = SimpleNamespace(allowed_dirs=dirs)
    intelligence = SimpleNamespace(
        preferred_engine="",
        default_model=str(vision_model or ""),
    )
    return SimpleNamespace(
        tools=tools,
        security=security,
        intelligence=intelligence,
    )


def make_engine(
    tmp_path: Path,
    *,
    backend: Any = None,
    config: Any = None,
    context: Any = None,
    store: ComputerStore | None = None,
    vision_provider: Any = None,
    browser_tools: Any = None,
) -> tuple[ComputerEngine, Any, ComputerStore]:
    """Build an isolated engine + store rooted at ``tmp_path/computer``."""
    store = store or ComputerStore(tmp_path / "computer")
    engine = ComputerEngine(
        backend=backend,
        config=config,
        store=store,
        context=context,
        vision_provider=vision_provider,
        browser_tools=browser_tools,
    )
    return engine, backend, store


def activate_state_change(
    backend: Any,
    *,
    click: bool = True,
    scroll: bool = False,
    shortcut: bool = False,
) -> list[int]:
    """Install deterministic state-changing hooks on the fixture backend.

    The hook mutates an observed window title (which is part of the desktop
    observation digest) so the existing desktop verifiers see a real,
    re-readable state change.  Returns a shared counter list.
    """
    counter = [0]

    def _bump(*_args: Any, **_kwargs: Any) -> None:
        counter[0] += 1
        windows = backend.state.get("windows") or []
        if windows:
            windows[0]["title"] = f"Fixture state change {counter[0]}"

    if click:
        backend.on_click = _bump
    if scroll:
        backend.on_scroll = _bump
    if shortcut:
        backend.on_shortcut = _bump
    return counter
