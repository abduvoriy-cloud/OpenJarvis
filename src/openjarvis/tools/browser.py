"""Browser automation tools - Playwright-based web interaction.

Browser automation is **not available** unless the optional ``browser`` extra is
installed; the adapter fails closed and says so. The module also owns the
boundary around that backend: capability discovery, a single lazily-started
session with an explicit close, structured per-action evidence, normalized
failure categories, and the verifiers that check the claims each action makes.

What a verifier can and cannot prove
------------------------------------
An action's result is self-reported: the tool says what it read. Verification is
a *second, separate* observation of the live page, compared with the first. That
is weaker than proof of a cause and stronger than repeating the tool's word, so
each verifier states exactly which claim it checked:

* ``browser_navigate`` / ``browser_extract`` - re-read the same DOM and compare
  digests. Verified means the text the caller received is on the page at that
  URL, then and now. A page whose content changes between the two reads fails
  the check, which is the truth rather than flakiness.
* ``browser_type`` - read the field's value back. Verified means the input
  really holds what was typed.
* ``browser_screenshot`` - hash the file that was written. Verified means the
  bytes on disk are the bytes that were reported. Without a file there is
  nothing independent to read, so an in-memory capture stays ``not_verified``.
* ``browser_click`` - compare the page state before and after. Verified means a
  real state change happened and the post-click state is as reported. It does
  **not** claim the click caused the change: a click is a side effect and is
  never replayed to check it.

Every verifier is gated on the page still being at the recorded URL. Once the
session has moved on, a re-read would compare against a different page, so the
honest answer is ``not_verified`` rather than a guess.
"""

from __future__ import annotations

import atexit
import base64
import contextlib
import hashlib
import importlib.util
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import (
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools._paths import resolve_allowed_dirs
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.browser_safety import (
    check_click_target,
    check_click_target_static,
    check_fill_target,
    check_fill_target_static,
    element_descriptor_for,
    field_descriptor_for,
)

logger = logging.getLogger(__name__)

#: Identifier carried on every structured browser observation.
BROWSER_EVIDENCE_CONTRACT = "openjarvis.browser.evidence.v1"


def browser_capability() -> dict[str, Any]:
    """Report whether browser automation can actually run here.

    Inspecting the environment is not the same as trying a browser action: the
    report says what is installed, and a call still fails closed if a required
    runtime piece is missing.  ``simulated`` is always ``False`` because this
    adapter has no simulation mode - claiming a page was driven without a
    browser is exactly the dishonesty Phase 3 exists to prevent.

    ``available`` means the Python package can be imported.  ``initialized``
    means a browser was actually launched in this process. The two are
    deliberately separate: an adapter object existing is not a ready browser.
    """
    try:
        installed = importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        installed = False
    session = _session.state()
    cdp_env = os.environ.get("OPENJARVIS_BROWSER_CDP_URL", "").strip()
    transport = (
        session.get("transport", "launch")
        if session.get("started")
        else ("cdp" if cdp_env else "launch")
    )
    return {
        "backend": "playwright",
        "available": installed,
        "initialized": bool(session.get("started")),
        "simulated": False,
        "transport": transport,
        "cdp_configured": bool(cdp_env),
        "session": session,
        "reason": (
            ""
            if installed
            else "playwright is not installed; install with: uv sync --extra browser"
        ),
    }


class _BrowserSession:
    """Manages a shared Playwright browser session (lazy init).

    One browser per process, started on first use. ``close()`` is idempotent and
    registered with ``atexit``; the server calls it on shutdown so a long-lived
    install does not leave a browser behind. A per-request browser would be
    slower and no safer, so one page is reused and every result records which
    session produced it.

    Why a private thread
    --------------------
    Playwright's synchronous API is bound to the thread that created it: calling
    ``page.click`` or reading ``page.url`` from another thread raises
    "Cannot switch to a different thread". Two parts of the runtime do exactly
    that. Verifiers run on the executor's verifier worker threads, and the
    coordinator can run independent plan steps concurrently. Both would break
    the page if they touched it directly, and the failure is not a clean error -
    it can wedge the driver for the thread that owns it.

    So the session owns one thread, and ``run()`` is the only way to touch
    Playwright. Calls made from the owning thread execute inline (no cost); calls
    from anywhere else are serialized through that thread, which also makes two
    parallel steps share the single page safely instead of corrupting it.
    """

    def __init__(
        self,
        *,
        cdp_url: Optional[str] = None,
        headless: Optional[bool] = None,
    ) -> None:
        self._playwright = None
        self._browser = None
        self._page = None
        self._started_at = 0.0
        self._last_used_at = 0.0
        self._lock = threading.RLock()
        self._worker: Optional[threading.Thread] = None
        self._work: "queue.Queue[Any]" = queue.Queue()
        # Optional explicit configuration (mainly for tests/embedding). When
        # unset, the environment is read lazily at launch time:
        # OPENJARVIS_BROWSER_CDP_URL attaches to an existing browser over CDP
        # instead of launching headless Chromium; OPENJARVIS_BROWSER_HEADLESS
        # controls the launch mode when no CDP endpoint is configured.
        self._configured_cdp_url = cdp_url
        self._configured_headless = headless
        self._attached = False
        self._owns_page = False
        self._transport = "launch"
        self._cdp_url = ""

    # -- single-owner thread -------------------------------------------------
    def _work_loop(self) -> None:
        while True:
            item = self._work.get()
            if item is None:
                return
            fn, box, done = item
            try:
                box["value"] = fn()
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
                box["error"] = exc
            finally:
                # Never leave the caller waiting if formatting the box failed.
                box.setdefault("done", True)
                done.set()

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(
                target=self._work_loop,
                name="openjarvis-browser",
                daemon=True,
            )
            self._worker.start()

    def _on_owner_thread(self) -> bool:
        worker = self._worker
        return worker is not None and threading.current_thread() is worker

    def run(self, fn: Any, *, timeout: float = 300.0) -> Any:
        """Run *fn* on the thread that owns Playwright and return its value.

        Exceptions propagate unchanged, so callers keep their existing
        ``except ImportError`` / ``except Exception`` handling.
        """
        if self._on_owner_thread():
            return fn()
        self._ensure_worker()
        box: Dict[str, Any] = {}
        done = threading.Event()
        self._work.put((fn, box, done))
        if not done.wait(timeout):
            raise TimeoutError("browser action did not finish in time")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    @property
    def started(self) -> bool:
        return self._page is not None

    def _resolve_cdp_url(self) -> str:
        if self._configured_cdp_url is not None:
            return str(self._configured_cdp_url).strip()
        return os.environ.get("OPENJARVIS_BROWSER_CDP_URL", "").strip()

    def _resolve_headless(self) -> bool:
        if self._configured_headless is not None:
            return bool(self._configured_headless)
        raw = os.environ.get("OPENJARVIS_BROWSER_HEADLESS", "").strip().lower()
        if raw in ("0", "false", "no", "off"):
            return False
        return True

    def _ensure_browser(self) -> None:
        with self._lock:
            if self._page is not None:
                return
            try:
                from playwright.sync_api import sync_playwright
            except ImportError:
                raise ImportError(
                    "playwright not installed. Install with: uv sync --extra browser"
                )
            self._playwright = sync_playwright().start()
            try:
                cdp_url = self._resolve_cdp_url()
                if cdp_url:
                    # Attach to the user's already-running Chromium/Chrome/Edge
                    # (started with --remote-debugging-port=9222) and reuse an
                    # existing tab when one is available. This is the CDP path
                    # used for logged-in browser sessions.
                    self._browser = self._playwright.chromium.connect_over_cdp(cdp_url)
                    self._attached = True
                    self._transport = "cdp"
                    self._cdp_url = cdp_url
                    contexts = list(getattr(self._browser, "contexts", None) or [])
                    context = (
                        contexts[0]
                        if contexts
                        else self._browser.new_context()
                    )
                    pages = list(getattr(context, "pages", None) or [])
                    if pages:
                        self._page = pages[-1]
                        self._owns_page = False
                    else:
                        self._page = context.new_page()
                        self._owns_page = True
                else:
                    self._browser = self._playwright.chromium.launch(
                        headless=self._resolve_headless()
                    )
                    self._page = self._browser.new_page()
                    self._attached = False
                    self._owns_page = True
                    self._transport = "launch"
                    self._cdp_url = ""
            except Exception:
                # A half-started browser must not linger: close what was started
                # before re-raising the normalized error the caller reports.
                self.close()
                raise
            self._started_at = self._last_used_at = time.time()

    @property
    def page(self):
        # Only the owning thread may touch this object. An off-thread access is
        # a programming error that would otherwise surface as a confusing
        # greenlet failure, or worse, bind the driver to the wrong thread.
        if not self._on_owner_thread():
            raise RuntimeError(
                "Playwright must be used through _BrowserSession.run()"
            )
        self._ensure_browser()
        with self._lock:
            self._last_used_at = time.time()
            return self._page

    def current_url(self) -> str:
        """URL of the live page, safe to call from any thread. Empty if idle."""
        if not self.started:
            return ""
        return self.run(lambda: str(getattr(self.page, "url", "") or ""))

    def state(self) -> Dict[str, Any]:
        """Snapshot of the session for capability reports and receipts."""
        started = self._page is not None
        return {
            "backend": "playwright",
            "transport": self._transport,
            "cdp_attached": bool(started and self._attached),
            "started": started,
            "started_at": round(self._started_at, 3),
            "last_used_at": round(self._last_used_at, 3),
            "idle_seconds": (
                round(max(0.0, time.time() - self._last_used_at), 3) if started else 0.0
            ),
        }

    def close(self) -> bool:
        """Close the browser and its Playwright driver. Returns True if open."""
        # Teardown is a Playwright call too, so it happens on the owning thread.
        if (
            self._worker is not None
            and self._worker.is_alive()
            and not self._on_owner_thread()
        ):
            try:
                return bool(self.run(self._close_on_owner, timeout=30.0))
            except Exception:  # noqa: BLE001 - shutdown must not raise
                logger.debug("Could not close the browser on its thread", exc_info=True)
        return self._close_on_owner()

    def _close_on_owner(self) -> bool:
        with self._lock:
            opened = any(
                resource is not None
                for resource in (self._page, self._browser, self._playwright)
            )
            if self._attached:
                # Never close the user's existing browser or tab when we only
                # attached over CDP. Close a tab we opened ourselves, then stop
                # the Playwright driver to disconnect.
                if self._owns_page and self._page is not None:
                    try:
                        self._page.close()
                    except Exception:
                        logger.debug("Could not close owned CDP page", exc_info=True)
            else:
                for attr in ("_page", "_browser"):
                    resource = getattr(self, attr)
                    if resource is None:
                        continue
                    try:
                        resource.close()
                    except Exception:
                        logger.debug("Could not close %s", attr, exc_info=True)
            if self._playwright is not None:
                try:
                    self._playwright.stop()
                except Exception:
                    logger.debug("Could not stop playwright", exc_info=True)
            self._playwright = self._browser = self._page = None
            self._attached = False
            self._owns_page = False
            self._transport = "launch"
            self._cdp_url = ""
            self._started_at = self._last_used_at = 0.0
            return opened


_session = _BrowserSession()

# A process that forgot to close still releases the browser at exit.
atexit.register(_session.close)


def close_browser_session() -> bool:
    """Close the process-global browser. Returns True if one was open."""
    return _session.close()


def browser_session_state() -> Dict[str, Any]:
    """Return the shared session's state without starting anything."""
    return _session.state()


@contextlib.contextmanager
def browser_session_scope() -> Iterator[_BrowserSession]:
    """Bound the shared browser to one request, closing it afterwards.

    The tools themselves use the shared page; a caller that owns a request end
    to end (the server, a one-shot CLI run) uses this so the browser's lifetime
    is the request's, not the process's.
    """
    try:
        yield _session
    finally:
        close_browser_session()


def _browser_evidence(**fields: Any) -> Dict[str, Any]:
    """Structured observation for one browser action.

    Hashes what was read so a later, independent fetch can be compared with it.
    It is evidence, not proof: nothing here says the page was what the answer
    claims.
    """
    text = str(fields.pop("text", "") or "")
    evidence: Dict[str, Any] = {
        "contract_id": BROWSER_EVIDENCE_CONTRACT,
        "backend": "playwright",
        "captured_at": round(time.time(), 3),
        "text_length": len(text),
        "text_sha256": (
            hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""
        ),
    }
    evidence.update(fields)
    return evidence


def _failure_category(exc: BaseException) -> str:
    """Normalize a backend exception into the shared failure vocabulary."""
    if isinstance(exc, ImportError):
        return "tool_unavailable"
    text = str(exc).lower()
    if "timeout" in type(exc).__name__.lower() or "timed out" in text:
        return "timeout"
    if "ssrf" in text:
        return "permission_denied"
    return "tool_error"


def _run_tool(tool_name: str, fn: Any) -> ToolResult:
    """Run *fn* on the browser thread, normalizing session-level failures.

    ``_BrowserSession.run`` can fail before the tool's own body starts: the
    session may already be closed, the owning thread may not answer in time, or
    the driver may have died. A tool must report a failed call, never raise into
    its caller, so those become an ordinary unsuccessful ``ToolResult`` here
    instead of an exception the executor has to paper over.
    """
    try:
        return _session.run(fn)
    except Exception as exc:  # noqa: BLE001 - a tool reports, it never raises
        logger.debug(
            "%s could not use the browser session: %s", tool_name, exc, exc_info=True
        )
        return ToolResult(
            tool_name=tool_name,
            content=f"Browser session unavailable: {exc}",
            success=False,
            metadata={"failure_category": _failure_category(exc)},
        )


#: Text caps used by the reading tools. The verifier re-reads through the same
#: helper so a truncation marker can never make an unchanged page look changed.
_NAVIGATE_TEXT_LIMIT = 5000
_EXTRACT_TEXT_LIMIT = 10000

#: Verifier ids. Kept next to the tools so a typo cannot silently leave a tool
#: declaring a verification path that nothing implements.
_NAVIGATE_VERIFIER_ID = "browser_navigate.reread_digest"
_EXTRACT_VERIFIER_ID = "browser_extract.reread_digest"
_TYPE_VERIFIER_ID = "browser_type.readback_value"
_CLICK_VERIFIER_ID = "browser_click.state_digest"
_SCREENSHOT_VERIFIER_ID = "browser_screenshot.file_digest"


def _truncate_text(text: str, limit: int) -> tuple[str, bool]:
    """Apply the reading tools' shared truncation, returning (text, truncated)."""
    if len(text) > limit:
        return text[:limit] + "\n\n[Content truncated]", True
    return text, False


def _text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _page_state(page: Any) -> Dict[str, Any]:
    """Snapshot the page closely enough to notice a real change.

    Body text alone is not enough: a click that fills a field or toggles a
    checkbox changes neither the text nor the URL. Input values are included so
    such a change is visible, and the URL is included so navigation is too.
    """
    payload = page.evaluate(
        """() => {
            const inputs = Array.from(
                document.querySelectorAll('input, textarea, select')
            ).map(el => `${el.name || el.id || el.type}=${el.value ?? ''}`);
            const body = document.body ? document.body.innerText : '';
            return `${location.href}\\n${body}\\n${inputs.join('|')}`;
        }"""
    )
    payload = str(payload)
    return {
        "url": str(getattr(page, "url", "") or ""),
        "state_sha256": _text_sha256(payload),
    }


def _not_verified(verifier_id: str, **evidence: Any) -> VerificationResult:
    """No independent observation was possible. Never ``VERIFIED``."""
    return VerificationResult(
        verifier=verifier_id,
        evidence=dict(evidence) if evidence else None,
    )


def _blocked_destination(page: Any) -> str:
    """Return an SSRF reason if the page has landed on a blocked address.

    ``browser_navigate`` validates the URL it is given, but a 30x redirect or a
    click on a link can carry the browser somewhere else afterwards. Checking
    only the requested URL left the far more likely route open: a public page
    that links to ``http://169.254.169.254/...`` would be followed by the browser
    and the result handed back as page content. Empty string means "still
    allowed".
    """
    from openjarvis.security.ssrf import check_ssrf

    try:
        current = str(getattr(page, "url", "") or "")
    except Exception:  # noqa: BLE001 - an unreadable URL is not a pass
        return "could not determine the page URL after navigation"
    if not current or current.startswith(("about:", "data:")):
        return ""
    return check_ssrf(current) or ""


def _abandon_page(page: Any) -> None:
    """Leave a blocked page without fetching anything further from it."""
    try:
        page.goto("about:blank", wait_until="commit", timeout=5000)
    except Exception:  # noqa: BLE001 - best effort; the session is closed after
        logger.debug("Could not reset the browser to about:blank", exc_info=True)


def _observe(fn: Any, *, timeout: float = 60.0) -> Any:
    """Run a read-only observation on the thread that owns Playwright.

    Verifiers are called by the executor on its own worker threads, and
    Playwright's synchronous API cannot be used from a thread other than the one
    that created it. Serializing every observation through the owner also has the
    side effect that a verification cannot interleave with a half-finished
    action, so what it reads is a coherent page rather than a mid-click DOM.
    """
    return _session.run(fn, timeout=timeout)


def _verify_reading(
    tool_name: str,
    verifier_id: str,
    params: Any,
    result: ToolResult,
    *,
    reread: Any,
) -> VerificationResult:
    """Shared check for a tool that reported text read from the live page.

    ``reread(page)`` performs the second, independent read. The page is only
    trusted for this comparison while it is still at the URL the tool recorded.
    """
    if not isinstance(params, dict) or getattr(result, "success", None) is not True:
        return _not_verified(verifier_id)
    metadata = getattr(result, "metadata", None)
    evidence = metadata.get("browser_evidence") if isinstance(metadata, dict) else None
    if not isinstance(evidence, dict):
        return _not_verified(verifier_id)
    recorded = str(evidence.get("text_sha256") or "")
    recorded_url = str(evidence.get("final_url") or evidence.get("url") or "")
    if not recorded or not recorded_url:
        return _not_verified(verifier_id)

    # Check for a started session *before* touching ``_session.page``, which
    # would otherwise launch a browser purely to verify something.
    if not _session.started:
        return _not_verified(verifier_id, browser_started=False)

    try:
        current_url, fresh = _observe(
            lambda: (
                str(getattr(_session.page, "url", "") or ""),
                _text_sha256(reread(_session.page)),
            )
        )
    except Exception as exc:  # noqa: BLE001 - a verifier must never escape
        logger.debug("%s verifier could not re-read the page: %s", tool_name, exc)
        return _not_verified(verifier_id, reread_failed=type(exc).__name__)

    if current_url != recorded_url:
        # The session navigated on; a re-read would describe another page.
        return _not_verified(
            verifier_id,
            page_moved=True,
            expected_url=recorded_url[:300],
            current_url=current_url[:300],
        )

    matched = fresh == recorded
    return VerificationResult(
        status=(
            VerificationStatus.VERIFIED
            if matched
            else VerificationStatus.VERIFICATION_FAILED
        ),
        verifier=verifier_id,
        evidence={"content_read_back_matched": matched},
    )


def verify_browser_evidence(
    evidence: Any,
    expected_sha256: str,
    *,
    verifier_id: str = "browser_evidence_sha256",
) -> VerificationResult:
    """Compare recorded evidence with an *independently obtained* digest.

    The tool verifiers below read the live page or the written file themselves,
    so the executor does not call this helper. It stays as the comparison for a
    caller that already holds a digest from somewhere else, and it keeps the
    same rule as everything else: missing input is ``NOT_VERIFIED``, never
    ``VERIFIED``.
    """
    recorded = evidence.get("text_sha256") if isinstance(evidence, dict) else ""
    expected = str(expected_sha256 or "").strip().lower()
    if not recorded or not expected:
        return VerificationResult(
            status=VerificationStatus.NOT_VERIFIED,
            verifier=verifier_id,
            evidence={"compared": False},
        )
    matched = str(recorded).lower() == expected
    return VerificationResult(
        status=(
            VerificationStatus.VERIFIED
            if matched
            else VerificationStatus.VERIFICATION_FAILED
        ),
        verifier=verifier_id,
        evidence={"compared": True, "matched": matched},
    )



def _safe_block(
    tool_name: str,
    verb: str,
    reason: str,
    **metadata: Any,
) -> ToolResult:
    """A refusal decided by the safe-interaction rules, before any page action."""
    return ToolResult(
        tool_name=tool_name,
        content=f"{verb} blocked: {reason}.",
        success=False,
        metadata={
            **metadata,
            "failure_category": "permission_denied",
            "blocked": True,
            "refusal": "safe_interaction",
        },
    )


def _navigate_live(tool_name: str, **params: Any) -> ToolResult:
    """Shared navigation body for ``browser_navigate`` and ``browser_open``.

    Runs on the browser's owning thread (callers wrap it in ``_run_tool``).
    Both tools must produce identical SSRF checks, bounds, failure categories
    and evidence; only the tool name (and verifier) differs.
    """
    url = params.get("url", "")
    if not url:
        return ToolResult(
            tool_name=tool_name,
            content="No URL provided.",
            success=False,
            metadata={"failure_category": "invalid_input"},
        )

    wait_for = params.get("wait_for", "load")
    if wait_for not in ("load", "domcontentloaded", "networkidle"):
        wait_for = "load"

    try:
        timeout_ms = int(params.get("timeout_ms", 30000))
    except (TypeError, ValueError):
        timeout_ms = 30000
    timeout_ms = max(1000, min(timeout_ms, 120000))

    # SSRF check — never skipped. check_ssrf falls back to a pure-Python
    # implementation when the Rust backend is unavailable, so an
    # uncompiled extension must not silently disable SSRF protection.
    from openjarvis.security.ssrf import check_ssrf

    ssrf_error = check_ssrf(url)
    if ssrf_error:
        return ToolResult(
            tool_name=tool_name,
            content=f"SSRF blocked: {ssrf_error}",
            success=False,
            metadata={
                "requested_url": url,
                "failure_category": "permission_denied",
            },
        )

    try:
        page = _session.page
        page.set_default_timeout(timeout_ms)
        response = page.goto(url, wait_until=wait_for, timeout=timeout_ms)
        # A redirect can land on a private address even though the URL we were
        # given was public. Validate where the browser actually ended up before
        # reading a single byte of it.
        blocked = _blocked_destination(page)
        if blocked:
            _abandon_page(page)
            return ToolResult(
                tool_name=tool_name,
                content=(
                    "Navigation blocked: the page redirected to a"
                    f" disallowed destination ({blocked})."
                ),
                success=False,
                metadata={
                    "requested_url": url,
                    "final_url": str(getattr(page, "url", "") or "")[:300],
                    "failure_category": "permission_denied",
                },
            )
        title = page.title()
        text_content = page.inner_text("body")
        text_content, truncated = _truncate_text(text_content, _NAVIGATE_TEXT_LIMIT)

        status = response.status if response else None
        final_url = str(getattr(page, "url", "") or url)
        return ToolResult(
            tool_name=tool_name,
            content=f"Title: {title}\n\n{text_content}",
            success=True,
            metadata={
                "url": url,
                "final_url": final_url,
                "title": title,
                "status": status,
                "truncated": truncated,
                "browser_evidence": _browser_evidence(
                    url=url,
                    final_url=final_url,
                    status=status,
                    title=title,
                    text=text_content,
                    truncated=truncated,
                ),
            },
        )
    except ImportError:
        return ToolResult(
            tool_name=tool_name,
            content=(
                "playwright not installed. Install with: uv sync --extra browser"
            ),
            success=False,
            metadata={"requested_url": url, "failure_category": "tool_unavailable"},
        )
    except Exception as exc:
        category = _failure_category(exc)
        if category == "timeout":
            return ToolResult(
                tool_name=tool_name,
                content=(
                    f"Navigation timed out after {timeout_ms / 1000:.0f}s: {url}"
                ),
                success=False,
                metadata={
                    "requested_url": url,
                    "timeout_ms": timeout_ms,
                    "failure_category": "timeout",
                },
            )
        return ToolResult(
            tool_name=tool_name,
            content=f"Navigation error: {exc}",
            success=False,
            metadata={"requested_url": url, "failure_category": category},
        )


# ---------------------------------------------------------------------------
# Tool 1: BrowserNavigateTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_navigate")
class BrowserNavigateTool(BaseTool):
    """Navigate to a URL in the browser."""

    tool_id = "browser_navigate"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_navigate",
            description=(
                "Navigate to a URL in the browser."
                " Returns the page title and text content."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL to navigate to.",
                    },
                    "wait_for": {
                        "type": "string",
                        "description": (
                            "Wait condition: 'load', 'domcontentloaded',"
                            " or 'networkidle'. Default: 'load'."
                        ),
                    },
                    "timeout_ms": {
                        "type": "integer",
                        "description": (
                            "Navigation timeout in milliseconds"
                            " (1000-120000). Default: 30000."
                        ),
                    },
                },
                "required": ["url"],
            },
            category="browser",
            required_capabilities=["network:fetch"],
            # Declared so the executor bounds the call even if the backend
            # ignores its own timeout; the adapter also passes this to goto().
            timeout_seconds=60.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        # All Playwright work happens on the session's owning thread; the
        # argument checks inside run there too, which costs one queue hop and
        # keeps a single rule instead of a subtle split.
        return _run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _execute_live(self, **params: Any) -> ToolResult:
        return _navigate_live("browser_navigate", **params)

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-read the page and confirm the text the caller got is still there.

        A successful ``goto`` proves a navigation did not raise, not that the
        returned text came from the page. Reading the DOM a second time - with
        the same truncation, so an unchanged page cannot look changed - compares
        two independent observations of the live document.
        """

        def reread(page: Any) -> str:
            return _truncate_text(page.inner_text("body"), _NAVIGATE_TEXT_LIMIT)[0]

        return _verify_reading(
            "browser_navigate", _NAVIGATE_VERIFIER_ID, params, result, reread=reread
        )


# ---------------------------------------------------------------------------
# Tool 2: BrowserClickTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_click")
class BrowserClickTool(BaseTool):
    """Click an element on the page."""

    tool_id = "browser_click"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_click",
            description=(
                "Click an element on the current page. Pass the text you see"
                " on the element (button label, link title), a CSS selector,"
                " or a short description like 'first video result'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": (
                            "Visible text of the element, a CSS selector, or"
                            " a short description (e.g. 'first video result')."
                        ),
                    },
                    "by_text": {
                        "type": "boolean",
                        "description": (
                            "If true, click by text content"
                            " instead of CSS selector. Default: false."
                        ),
                    },
                    "target": {
                        "type": "string",
                        "description": "Alias for selector.",
                    },
                    "text": {
                        "type": "string",
                        "description": "Alias for selector, for visible element text.",
                    },
                    "element": {
                        "type": "string",
                        "description": "Alias for selector.",
                    },
                    "query": {
                        "type": "string",
                        "description": "Alias for selector.",
                    },
                },
                # Require one accepted spelling without forcing callers to
                # use ``selector`` when an advertised alias is supplied.
                "anyOf": [
                    {"required": ["selector"]},
                    {"required": ["target"]},
                    {"required": ["text"]},
                    {"required": ["element"]},
                    {"required": ["query"]},
                ],
            },
            category="browser",
            required_capabilities=["network:fetch"],
            # A click can submit a form, place an order or send a message. That
            # is a side effect indistinguishable from a write, so it is gated on
            # an explicit, single-use confirmation rather than a page read.
            requires_confirmation=True,
            timeout_seconds=30.0,
        )

    _ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "last": -1}

    # Filler words stripped from natural-language descriptions before
    # keyword matching ("the first video result" -> "video"). Derive the
    # ordinal entries from the supported mapping so adding one cannot leave it
    # behind as a literal role-name keyword.
    _DESC_STOPWORDS = frozenset(
        "the a an top main big red blue green"
        " result results item element link button option entry row".split()
    ) | frozenset(_ORDINALS)

    def execute(self, **params: Any) -> ToolResult:
        return _run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _execute_live(self, **params: Any) -> ToolResult:
        # Models routinely name this param `target`, `text`, `element` or
        # `query` instead of `selector`; rejecting those costs the whole
        # workflow, so accept the common aliases.
        selector = str(
            params.get("selector")
            or params.get("target")
            or params.get("text")
            or params.get("element")
            or params.get("query")
            or ""
        ).strip()
        if not selector:
            return ToolResult(
                tool_name="browser_click",
                content=(
                    "No selector provided. Pass the visible text of the"
                    " element or a CSS selector."
                ),
                success=False,
            )

        by_text = params.get("by_text", False)

        # Safe-interaction rules run before any browser is touched.
        static_reason = check_click_target_static(selector)
        if static_reason:
            return _safe_block(
                "browser_click",
                "Click",
                static_reason,
                selector=selector,
                by_text=bool(by_text),
            )

        try:
            page = _session.page
            descriptor = element_descriptor_for(page, selector, by_text=bool(by_text))
            target_reason = check_click_target(selector, descriptor)
            if target_reason:
                return _safe_block(
                    "browser_click",
                    "Click",
                    target_reason,
                    selector=selector,
                    by_text=bool(by_text),
                )
            # Snapshot before the click: a click that changed nothing is a
            # different fact from one that navigated or filled a field, and only
            # the pre-click state can tell them apart afterwards.
            before = _page_state(page)
            strategy = self._resolve_and_click(page, selector, by_text)
            # The click itself may have followed a link to a private address.
            blocked = _blocked_destination(page)
            if blocked:
                _abandon_page(page)
                return ToolResult(
                    tool_name="browser_click",
                    content=(
                        "Click blocked: the element led to a disallowed"
                        f" destination ({blocked})."
                    ),
                    success=False,
                    metadata={
                        "selector": selector,
                        "by_text": by_text,
                        "failure_category": "permission_denied",
                    },
                )
            page_url = str(getattr(page, "url", "") or "")
            after = _page_state(page)
            return ToolResult(
                tool_name="browser_click",
                content=f"Clicked element: {selector}",
                success=True,
                metadata={
                    "selector": selector,
                    "by_text": by_text,
                    "strategy": strategy,
                    "page_url": page_url,
                    "changed": before["state_sha256"] != after["state_sha256"],
                    "browser_evidence": _browser_evidence(
                        url=page_url,
                        final_url=page_url,
                        action="click",
                        selector=selector,
                        strategy=strategy,
                        state_sha256_before=before["state_sha256"],
                        state_sha256_after=after["state_sha256"],
                        changed=before["state_sha256"] != after["state_sha256"],
                    ),
                },
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_click",
                content=(
                    "playwright not installed. Install with: uv sync --extra browser"
                ),
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_click",
                content=f"Click error: {exc}",
                success=False,
                metadata={
                    "selector": selector,
                    "failure_category": _failure_category(exc),
                },
            )

    def _resolve_and_click(self, page: Any, selector: str, by_text: bool) -> str:
        """Resolve *selector* through a strategy ladder and click it.

        LLMs pass anything from precise CSS to plain descriptions like
        "first video result". Strategies from most to least precise: CSS,
        exact text, fuzzy text, YouTube results video title, role-based
        keyword match. Existence is checked with ``count()`` (instant, no
        actionability wait) so bad strategies cost milliseconds; only a
        strategy that actually matched gets a real click timeout. Searches
        the main frame first, then child iframes (consent dialogs and ad
        overlays live there). Returns the name of the winning strategy;
        raises with a list of visible clickable elements when nothing
        matched, so the model can retry sensibly.
        """
        import re

        words = [w for w in re.split(r"\W+", selector.lower()) if w]
        ordinal = next((self._ORDINALS[w] for w in words if w in self._ORDINALS), None)

        def candidates(frame: Any) -> list:
            cands = []
            if not by_text:
                cands.append(("css", frame.locator(selector)))
            cands.append(("text-exact", frame.get_by_text(selector, exact=True)))
            cands.append(
                ("text-fuzzy", frame.get_by_text(re.compile(re.escape(selector), re.I)))
            )
            # YouTube search results: "first video result" must click a
            # video title, not the "Videos" filter chip — so this outranks
            # the generic role-based keyword match below.
            try:
                url = frame.url or ""
            except Exception:
                url = ""
            if "youtube." in url and ("video" in words or "result" in words):
                cands.append(("youtube-result", frame.locator("a#video-title")))
            keywords = [w for w in words if w not in self._DESC_STOPWORDS]
            if keywords:
                pat = re.compile(".*".join(re.escape(k) for k in keywords), re.I)
                for role in ("link", "button"):
                    cands.append((f"role-{role}", frame.get_by_role(role, name=pat)))
            return cands

        def actionable_matches(locator: Any) -> list[Any]:
            """Return click-ordered matches, excluding hidden or disabled ones."""
            count = locator.count()
            matches = []
            # A locator can match hidden mobile/desktop duplicates before the
            # visible control.  Build the actionable sequence first so an
            # ordinal such as "first" means the first element a user can
            # actually click, not the first raw DOM match.
            for index in range(count):
                match = locator.nth(index)
                try:
                    if not match.is_visible() or not match.is_enabled():
                        continue
                except Exception:
                    # The click remains the final Playwright actionability
                    # check, including stability and event-receivability.
                    pass
                matches.append(match)

            if ordinal is not None:
                index = len(matches) - 1 if ordinal == -1 else ordinal
                return [matches[index]] if 0 <= index < len(matches) else []
            return matches

        last_error: Exception | None = None
        for index, frame in enumerate(page.frames):
            for strategy, locator in candidates(frame):
                try:
                    matches = actionable_matches(locator)
                    if not matches:
                        continue
                except Exception:
                    continue  # e.g. selector isn't valid CSS — next rung
                for match in matches:
                    try:
                        match.click(timeout=8000 if index == 0 else 4000)
                        return strategy
                    except Exception as exc:
                        last_error = exc
                        continue

        hint = ""
        try:
            texts = page.evaluate(
                """(limit) => Array.from(
                    document.querySelectorAll('a, button, [role=button], [role=link]')
                ).map(e => (e.innerText || e.getAttribute('aria-label') || '').trim())
                 .filter(t => t && t.length < 80)
                 .filter((t, i, arr) => arr.indexOf(t) === i)
                 .slice(0, limit)""",
                15,
            )
            if texts:
                hint = " Visible clickable elements: " + "; ".join(texts)
        except Exception:
            pass
        detail = f" Last error: {last_error}" if last_error else ""
        raise RuntimeError(
            f"No element matched '{selector}' in the main page or its"
            f" {len(page.frames) - 1} iframe(s).{hint}{detail}"
        )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Confirm the page changed and still matches the reported after-state.

        A click is a side effect, so it is never replayed to check it: doing so
        could submit the form twice. What *can* be observed independently is the
        page the click left behind. Two things are checked - that the state
        actually differs from the pre-click snapshot the tool recorded, and that
        the live page still matches the post-click snapshot. A no-op click
        therefore fails, which is the truthful answer rather than "the click
        succeeded, so something must have happened".
        """
        if not isinstance(params, dict) or getattr(result, "success", None) is not True:
            return _not_verified(_CLICK_VERIFIER_ID)
        metadata = getattr(result, "metadata", None)
        evidence = metadata.get("browser_evidence") if isinstance(metadata, dict) else None
        if not isinstance(evidence, dict):
            return _not_verified(_CLICK_VERIFIER_ID)
        before = str(evidence.get("state_sha256_before") or "")
        after = str(evidence.get("state_sha256_after") or "")
        recorded_url = str(evidence.get("final_url") or evidence.get("url") or "")
        if not before or not after or not recorded_url:
            return _not_verified(_CLICK_VERIFIER_ID)
        if before == after:
            # Nothing observable changed. The element was clicked, but claiming
            # anything about the outcome would be inventing an effect.
            return VerificationResult(
                status=VerificationStatus.VERIFICATION_FAILED,
                verifier=_CLICK_VERIFIER_ID,
                evidence={"page_changed": False},
            )
        if not _session.started:
            return _not_verified(_CLICK_VERIFIER_ID, browser_started=False)

        try:
            current_url, current = _observe(
                lambda: (
                    str(getattr(_session.page, "url", "") or ""),
                    _page_state(_session.page)["state_sha256"],
                )
            )
        except Exception as exc:  # noqa: BLE001 - a verifier must never escape
            logger.debug("browser_click verifier could not re-read the page: %s", exc)
            return _not_verified(_CLICK_VERIFIER_ID, reread_failed=type(exc).__name__)

        if current_url != recorded_url:
            return _not_verified(
                _CLICK_VERIFIER_ID,
                page_moved=True,
                expected_url=recorded_url[:300],
                current_url=current_url[:300],
            )

        matched = current == after
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier=_CLICK_VERIFIER_ID,
            evidence={"page_changed": True, "state_read_back_matched": matched},
        )


# ---------------------------------------------------------------------------
# Tool 3: BrowserTypeTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_type")
class BrowserTypeTool(BaseTool):
    """Type text into a form field."""

    tool_id = "browser_type"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_type",
            description=(
                "Type text into a form field on the current page."
                " Can clear the field first or append to existing content."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": "CSS selector of the input field.",
                    },
                    "text": {
                        "type": "string",
                        "description": "Text to type into the field.",
                    },
                    "clear": {
                        "type": "boolean",
                        "description": (
                            "If true, clear the field before typing. Default: true."
                        ),
                    },
                },
                "required": ["selector", "text"],
            },
            category="browser",
            required_capabilities=["network:fetch"],
            # Typing into a field and submitting it changes external state, so
            # it needs the same single-use approval as a click.
            requires_confirmation=True,
            timeout_seconds=30.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        return _run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _execute_live(self, **params: Any) -> ToolResult:
        selector = params.get("selector", "")
        text = params.get("text", "")

        if not selector:
            return ToolResult(
                tool_name="browser_type",
                content="No selector provided.",
                success=False,
            )
        if not text:
            return ToolResult(
                tool_name="browser_type",
                content="No text provided.",
                success=False,
            )

        clear = params.get("clear", True)

        # Credential/payment/one-time-code fields are never written to.
        static_reason = check_fill_target_static(selector)
        if static_reason:
            return _safe_block(
                "browser_type",
                "Typing",
                static_reason,
                selector=selector,
                text_length=len(text),
            )

        try:
            page = _session.page
            descriptor = field_descriptor_for(page, selector)
            target_reason = check_fill_target(selector, descriptor)
            if target_reason:
                return _safe_block(
                    "browser_type",
                    "Typing",
                    target_reason,
                    selector=selector,
                    text_length=len(text),
                )
            if clear:
                page.fill(selector, text)
            else:
                page.type(selector, text)

            page_url = str(getattr(page, "url", "") or "")
            return ToolResult(
                tool_name="browser_type",
                content=f"Typed text into: {selector}",
                success=True,
                metadata={
                    "selector": selector,
                    "text_length": len(text),
                    "page_url": page_url,
                    # The text itself is deliberately not recorded: it may be a
                    # password, and a confirmation target must not log it.
                    "browser_evidence": _browser_evidence(
                        url=page_url,
                        final_url=page_url,
                        action="type",
                        selector=selector,
                        text_length=len(text),
                    ),
                },
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_type",
                content=(
                    "playwright not installed. Install with: uv sync --extra browser"
                ),
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_type",
                content=f"Type error: {exc}",
                success=False,
                metadata={
                    "selector": selector,
                    "failure_category": _failure_category(exc),
                },
            )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Read the field back and confirm it holds exactly what was typed.

        The tool reports that it typed; only the input's value says whether the
        keystrokes landed. The expected text comes from the call's own
        arguments, which the executor holds, and is compared with a fresh read
        of the live element - not with anything the tool returned.
        """
        if not isinstance(params, dict) or getattr(result, "success", None) is not True:
            return _not_verified(_TYPE_VERIFIER_ID)
        selector = str(params.get("selector", "") or "")
        expected = params.get("text", "")
        if not selector or not isinstance(expected, str) or not expected:
            return _not_verified(_TYPE_VERIFIER_ID)
        metadata = getattr(result, "metadata", None)
        recorded_url = ""
        if isinstance(metadata, dict):
            evidence = metadata.get("browser_evidence")
            if isinstance(evidence, dict):
                recorded_url = str(evidence.get("url") or "")
        if not _session.started:
            return _not_verified(_TYPE_VERIFIER_ID, browser_started=False)

        try:
            current_url, actual = _observe(
                lambda: (
                    str(getattr(_session.page, "url", "") or ""),
                    _session.page.input_value(selector),
                )
            )
        except Exception as exc:  # noqa: BLE001 - a verifier must never escape
            logger.debug("browser_type verifier could not read back: %s", exc)
            return _not_verified(_TYPE_VERIFIER_ID, readback_failed=type(exc).__name__)

        if recorded_url and current_url != recorded_url:
            return _not_verified(
                _TYPE_VERIFIER_ID,
                page_moved=True,
                current_url=current_url[:300],
            )

        matched = str(actual) == expected
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier=_TYPE_VERIFIER_ID,
            # ``content_read_back_matched`` is this codebase's declared signal
            # for "I read the same content back from an independent source".
            # Inventing a browser-specific key would be dropped by the
            # receipt vocabulary, turning a real match into "not verified".
            # The typed text itself is never recorded: it may be a password.
            evidence={
                "content_read_back_matched": matched,
                "expected_length": len(expected),
                "actual_length": len(str(actual)),
            },
        )


# ---------------------------------------------------------------------------
# Tool 4: BrowserScreenshotTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_screenshot")
class BrowserScreenshotTool(BaseTool):
    """Take a screenshot of the current page."""

    tool_id = "browser_screenshot"
    is_local = False

    def __init__(self, allowed_dirs: Optional[List[str]] = None) -> None:
        self._allowed_dirs = [
            Path(d).expanduser().resolve() for d in resolve_allowed_dirs(allowed_dirs)
        ]

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_screenshot",
            description=(
                "Take a screenshot of the current browser page."
                " Returns the screenshot as base64-encoded data."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Optional file path to save the screenshot.",
                    },
                    "full_page": {
                        "type": "boolean",
                        "description": (
                            "If true, capture the full scrollable page. Default: false."
                        ),
                    },
                },
            },
            category="browser",
            required_capabilities=["network:fetch"],
            timeout_seconds=30.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        return _run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _execute_live(self, **params: Any) -> ToolResult:
        path = params.get("path")
        full_page = params.get("full_page", False)

        try:
            save_path = None
            if path:
                save_path = Path(path).expanduser()
                if not save_path.is_absolute():
                    if not self._allowed_dirs:
                        return ToolResult(
                            tool_name="browser_screenshot",
                            content=(
                                "Access denied: no allowed directories are "
                                "configured. Add at least one directory to "
                                "[security] allowed_dirs to save screenshots."
                            ),
                            success=False,
                            metadata={"failure_category": "permission_denied"},
                        )
                    save_path = self._allowed_dirs[0] / save_path

                from openjarvis.security.file_policy import is_sensitive_file

                if is_sensitive_file(save_path):
                    return ToolResult(
                        tool_name="browser_screenshot",
                        content=f"Access denied: {path} is a sensitive file.",
                        success=False,
                        metadata={"failure_category": "permission_denied"},
                    )

                save_path = save_path.resolve()

                if not self._allowed_dirs or not any(
                    save_path == d or save_path.is_relative_to(d)
                    for d in self._allowed_dirs
                ):
                    return ToolResult(
                        tool_name="browser_screenshot",
                        content=(
                            f"Access denied: {path} is outside allowed directories."
                        ),
                        success=False,
                        metadata={"failure_category": "permission_denied"},
                    )

                if is_sensitive_file(save_path):
                    return ToolResult(
                        tool_name="browser_screenshot",
                        content=f"Access denied: {path} is a sensitive file.",
                        success=False,
                        metadata={"failure_category": "permission_denied"},
                    )

            page = _session.page
            screenshot_bytes = page.screenshot(full_page=full_page)
            if save_path is not None:
                save_path.parent.mkdir(parents=True, exist_ok=True)
                with save_path.open("wb") as f:
                    f.write(screenshot_bytes)

            b64_data = base64.b64encode(screenshot_bytes).decode("utf-8")

            description = "Screenshot taken"
            if full_page:
                description += " (full page)"
            if path:
                description += f", saved to {path}"

            return ToolResult(
                tool_name="browser_screenshot",
                content=description,
                success=True,
                metadata={
                    "screenshot_base64": b64_data,
                    "full_page": bool(full_page),
                    "saved_to": str(save_path) if save_path is not None else "",
                    # Evidence that a capture happened and exactly which bytes
                    # were produced - not evidence of what the page showed.
                    "browser_evidence": _browser_evidence(
                        action="screenshot",
                        full_page=bool(full_page),
                        image_bytes=len(screenshot_bytes),
                        image_sha256=hashlib.sha256(screenshot_bytes).hexdigest(),
                        saved_to=str(save_path) if save_path is not None else "",
                    ),
                },
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_screenshot",
                content=(
                    "playwright not installed. Install with: uv sync --extra browser"
                ),
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_screenshot",
                content=f"Screenshot error: {exc}",
                success=False,
                metadata={"failure_category": _failure_category(exc)},
            )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Hash the file on disk and compare it with the hash that was reported.

        A screenshot held only in memory has no second observer: reading it back
        would just return the same object. When a file was written, though, the
        bytes can be read independently and a mismatch is a real failure.
        """
        if not isinstance(params, dict) or getattr(result, "success", None) is not True:
            return _not_verified(_SCREENSHOT_VERIFIER_ID)
        metadata = getattr(result, "metadata", None)
        evidence = metadata.get("browser_evidence") if isinstance(metadata, dict) else None
        if not isinstance(evidence, dict):
            return _not_verified(_SCREENSHOT_VERIFIER_ID)
        saved_to = str(evidence.get("saved_to") or "")
        recorded = str(evidence.get("image_sha256") or "")
        if not saved_to or not recorded:
            # No file was written, so there is nothing independent to check.
            return _not_verified(_SCREENSHOT_VERIFIER_ID, written_to_disk=False)

        try:
            on_disk = hashlib.sha256(Path(saved_to).read_bytes()).hexdigest()
        except Exception as exc:  # noqa: BLE001 - a verifier must never escape
            logger.debug("browser_screenshot verifier could not read %s: %s", saved_to, exc)
            return _not_verified(
                _SCREENSHOT_VERIFIER_ID, readback_failed=type(exc).__name__
            )

        matched = on_disk == recorded
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier=_SCREENSHOT_VERIFIER_ID,
            # Declared vocabulary key, so this survives receipt normalization.
            evidence={"content_read_back_matched": matched},
        )


# ---------------------------------------------------------------------------
# Tool 5: BrowserExtractTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_extract")
class BrowserExtractTool(BaseTool):
    """Extract content from the current page."""

    tool_id = "browser_extract"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_extract",
            description=(
                "Extract content from the current browser page."
                " Supports extracting text, links, or tables."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": (
                            "CSS selector to extract from. Default: 'body'."
                        ),
                    },
                    "extract_type": {
                        "type": "string",
                        "description": (
                            "Type of extraction: 'text', 'links',"
                            " or 'tables'. Default: 'text'."
                        ),
                    },
                },
            },
            category="browser",
            required_capabilities=["network:fetch"],
            timeout_seconds=30.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        return _run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _execute_live(self, **params: Any) -> ToolResult:
        selector = params.get("selector", "body")
        extract_type = params.get("extract_type", "text")

        if extract_type not in ("text", "links", "tables"):
            return ToolResult(
                tool_name="browser_extract",
                content=(
                    f"Invalid extract_type: '{extract_type}'."
                    " Must be 'text', 'links', or 'tables'."
                ),
                success=False,
                metadata={"failure_category": "invalid_input"},
            )

        try:
            page = _session.page

            if extract_type == "text":
                content = page.inner_text(selector)
                truncated = len(content) > 10000
                if truncated:
                    content = content[:10000] + "\n\n[Content truncated]"
                page_url = str(getattr(page, "url", "") or "")
                return ToolResult(
                    tool_name="browser_extract",
                    content=content,
                    success=True,
                    metadata={
                        "selector": selector,
                        "extract_type": extract_type,
                        "truncated": truncated,
                        "browser_evidence": _browser_evidence(
                            url=page_url,
                            final_url=page_url,
                            action="extract",
                            extract_type=extract_type,
                            selector=selector,
                            text=content,
                            truncated=truncated,
                        ),
                    },
                )

            elif extract_type == "links":
                links = page.eval_on_selector_all(
                    f"{selector} a[href]",
                    """elements => elements.map(el => ({
                        href: el.href,
                        text: el.innerText.trim()
                    }))""",
                )
                lines = []
                for link in links:
                    text = link.get("text", "")
                    href = link.get("href", "")
                    lines.append(f"- [{text}]({href})")
                content = "\n".join(lines) if lines else "No links found."
                if len(content) > 10000:
                    content = content[:10000] + "\n\n[Content truncated]"
                page_url = str(getattr(page, "url", "") or "")
                return ToolResult(
                    tool_name="browser_extract",
                    content=content,
                    success=True,
                    metadata={
                        "selector": selector,
                        "extract_type": extract_type,
                        "num_links": len(links),
                        "browser_evidence": _browser_evidence(
                            url=page_url,
                            final_url=page_url,
                            action="extract",
                            extract_type=extract_type,
                            selector=selector,
                            num_links=len(links),
                            text=content,
                        ),
                    },
                )

            else:  # tables
                tables_text = page.eval_on_selector_all(
                    f"{selector} table",
                    """elements => elements.map(el => el.innerText)""",
                )
                if tables_text:
                    content = "\n\n---\n\n".join(tables_text)
                else:
                    content = "No tables found."
                if len(content) > 10000:
                    content = content[:10000] + "\n\n[Content truncated]"
                page_url = str(getattr(page, "url", "") or "")
                return ToolResult(
                    tool_name="browser_extract",
                    content=content,
                    success=True,
                    metadata={
                        "selector": selector,
                        "extract_type": extract_type,
                        "num_tables": len(tables_text),
                        "browser_evidence": _browser_evidence(
                            url=page_url,
                            final_url=page_url,
                            action="extract",
                            extract_type=extract_type,
                            selector=selector,
                            num_tables=len(tables_text),
                            text=content,
                        ),
                    },
                )

        except ImportError:
            return ToolResult(
                tool_name="browser_extract",
                content=(
                    "playwright not installed. Install with: uv sync --extra browser"
                ),
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_extract",
                content=f"Extract error: {exc}",
                success=False,
                metadata={
                    "selector": selector,
                    "failure_category": _failure_category(exc),
                },
            )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        """Re-extract the same selector/type and compare with what was reported.

        Only text extraction is compared. A link or table listing is derived
        from the DOM in a shape the verifier would have to reimplement, and a
        reimplementation agreeing with itself would prove nothing; those calls
        stay ``not_verified`` rather than being checked by a copy of the code
        under test.
        """
        if not isinstance(params, dict):
            return _not_verified(_EXTRACT_VERIFIER_ID)
        extract_type = str(params.get("extract_type", "text") or "text")
        if extract_type != "text":
            return _not_verified(_EXTRACT_VERIFIER_ID, extract_type=extract_type)
        selector = str(params.get("selector", "body") or "body")

        def reread(page: Any) -> str:
            return _truncate_text(
                page.inner_text(selector), _EXTRACT_TEXT_LIMIT
            )[0]

        return _verify_reading(
            "browser_extract", _EXTRACT_VERIFIER_ID, params, result, reread=reread
        )


_register_builtin_verifier_safely(
    BrowserNavigateTool,
    "_verify_with_context",
    _NAVIGATE_VERIFIER_ID,
)
_register_builtin_verifier_safely(
    BrowserExtractTool,
    "_verify_with_context",
    _EXTRACT_VERIFIER_ID,
)
_register_builtin_verifier_safely(
    BrowserTypeTool,
    "_verify_with_context",
    _TYPE_VERIFIER_ID,
)
_register_builtin_verifier_safely(
    BrowserClickTool,
    "_verify_with_context",
    _CLICK_VERIFIER_ID,
)
_register_builtin_verifier_safely(
    BrowserScreenshotTool,
    "_verify_with_context",
    _SCREENSHOT_VERIFIER_ID,
)


__all__ = [
    "BROWSER_EVIDENCE_CONTRACT",
    "BrowserNavigateTool",
    "BrowserClickTool",
    "BrowserTypeTool",
    "BrowserScreenshotTool",
    "BrowserExtractTool",
    "browser_capability",
    "browser_session_scope",
    "browser_session_state",
    "close_browser_session",
    "verify_browser_evidence",
]
