"""Tests for CDP attach mode in the browser session (TD-05)."""

from __future__ import annotations

import sys
import types

import pytest


def _fake_playwright_module(
    monkeypatch, *, contexts, connect_error=None, launch_error=None
):
    seen: dict = {"stopped": False, "launch": [], "cdp": []}

    class FakePage:
        def __init__(self, name: str):
            self.name = name
            self.closed = False

        def close(self):
            self.closed = True

    class FakeContext:
        def __init__(self):
            self.pages = list(contexts)
            self.new_pages: list[FakePage] = []

        def new_page(self):
            page = FakePage("new")
            self.pages.append(page)
            self.new_pages.append(page)
            return page

    class FakeBrowser:
        def __init__(self):
            self.contexts = [FakeContext()]
            self.closed = False
            self.new_context_calls = 0

        def new_context(self):
            self.new_context_calls += 1
            context = FakeContext()
            self.contexts.append(context)
            return context

        def new_page(self):
            return self.contexts[0].new_page()

        def close(self):
            self.closed = True

    fake_browser = FakeBrowser()
    fake_pw = types.SimpleNamespace()

    class Chromium:
        def connect_over_cdp(self, url):
            seen["cdp"].append(url)
            if connect_error is not None:
                raise connect_error
            return fake_browser

        def launch(self, **kwargs):
            seen["launch"].append(kwargs)
            if launch_error is not None:
                raise launch_error
            browser = FakeBrowser()
            return browser

    class Playwright:
        chromium = Chromium()

        def stop(self):
            seen["stopped"] = True

    fake_pw.start = lambda: Playwright()

    module = types.ModuleType("playwright.sync_api")
    module.sync_playwright = lambda: fake_pw
    package = types.ModuleType("playwright")
    package.sync_api = module
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", module)
    return seen, fake_browser


def test_cdp_attach_reuses_existing_tab_and_does_not_close_browser(
    monkeypatch,
):
    from openjarvis.tools.browser import _BrowserSession

    seen_existing: list[str] = []
    existing = types.SimpleNamespace(close=lambda: seen_existing.append("closed"))
    seen, browser = _fake_playwright_module(
        monkeypatch, contexts=[existing]
    )
    session = _BrowserSession(cdp_url="http://127.0.0.1:9222")
    session._ensure_browser()

    assert seen["cdp"] == ["http://127.0.0.1:9222"]
    assert seen["launch"] == []
    assert session._page is existing
    assert session._attached is True
    assert session._transport == "cdp"
    state = session.state()
    assert state["transport"] == "cdp"
    assert state["cdp_attached"] is True

    # Closing the OpenJarvis session must not close the user's existing tab or
    # browser; it only stops the Playwright driver.
    session.close()
    assert seen_existing == []
    assert browser.closed is False
    assert seen["stopped"] is True
    assert session._page is None
    assert session._attached is False


def test_cdp_attach_opens_own_tab_when_none_exist_and_closes_only_that(
    monkeypatch,
):
    from openjarvis.tools.browser import _BrowserSession

    seen, browser = _fake_playwright_module(monkeypatch, contexts=[])
    session = _BrowserSession(cdp_url="ws://127.0.0.1:9222/devtools/browser/x")
    session._ensure_browser()

    created = browser.contexts[0].pages[0]
    assert session._page is created
    assert session._owns_page is True
    session.close()
    assert created.closed is True
    assert browser.closed is False
    assert seen["stopped"] is True


def test_env_cdp_url_is_used_when_not_explicit(monkeypatch):
    from openjarvis.tools.browser import _BrowserSession

    monkeypatch.setenv("OPENJARVIS_BROWSER_CDP_URL", "http://localhost:9333")
    seen, _browser = _fake_playwright_module(monkeypatch, contexts=[])
    session = _BrowserSession()
    session._ensure_browser()
    assert seen["cdp"] == ["http://localhost:9333"]
    assert session._transport == "cdp"
    session.close()


def test_default_launch_is_headless_and_env_can_disable(monkeypatch):
    from openjarvis.tools.browser import _BrowserSession

    monkeypatch.delenv("OPENJARVIS_BROWSER_CDP_URL", raising=False)
    monkeypatch.delenv("OPENJARVIS_BROWSER_HEADLESS", raising=False)
    seen, _browser = _fake_playwright_module(monkeypatch, contexts=[])
    session = _BrowserSession()
    session._ensure_browser()
    assert seen["launch"] == [{"headless": True}]
    assert session._transport == "launch"
    session.close()

    monkeypatch.setenv("OPENJARVIS_BROWSER_HEADLESS", "false")
    seen2, _browser2 = _fake_playwright_module(monkeypatch, contexts=[])
    session2 = _BrowserSession()
    session2._ensure_browser()
    assert seen2["launch"] == [{"headless": False}]
    session2.close()


def test_cdp_connect_failure_closes_driver_and_raises(monkeypatch):
    from openjarvis.tools.browser import _BrowserSession

    seen, _browser = _fake_playwright_module(
        monkeypatch, contexts=[], connect_error=RuntimeError("cannot connect")
    )
    session = _BrowserSession(cdp_url="http://127.0.0.1:9222")
    with pytest.raises(RuntimeError, match="cannot connect"):
        session._ensure_browser()
    assert seen["stopped"] is True
    assert session._page is None


def test_capability_reports_cdp_transport(monkeypatch):
    from openjarvis.tools.browser import browser_capability

    monkeypatch.setenv("OPENJARVIS_BROWSER_CDP_URL", "http://127.0.0.1:9222")
    report = browser_capability()
    assert report["backend"] == "playwright"
    assert report["simulated"] is False
    assert report["cdp_configured"] is True
    assert report["transport"] == "cdp"
