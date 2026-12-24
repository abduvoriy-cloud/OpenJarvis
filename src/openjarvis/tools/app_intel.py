"""Mission 8.8 — Desktop Application Intelligence & Context Awareness.

Builds application-level understanding on top of Mission 8.7 screen
intelligence (``openjarvis.tools.desktop``).  Never rebuilds screen capture
or OCR; it consumes Mission 8.7 observations and derives application context:

* active-window identification
* application / process metadata
* window title extraction
* application classification
* visible interface context extraction
* context normalization
* application-specific context adapters
* screen observation correlation
* context freshness and invalidation
* structured application context responses

Every observation distinguishes *directly observed facts* from *inferences*,
and never presents an inference as a verified fact.  Sensitive window titles
and visible text are treated as untrusted input.

The engine is dependency-free and testable: it accepts any callable that
returns a Mission 8.7 normalized observation dict (the schema produced by
``desktop.py``'s ``_normalize_observation``), so tests can drive it with the
in-memory ``FixtureDesktopBackend`` without touching a real desktop.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from openjarvis.tools.desktop_safety import (
    clamp_capture_dimensions,
    clamp_timeout,
)

# ---------------------------------------------------------------------------
# Application classification categories
# ---------------------------------------------------------------------------

APP_CATEGORY_BROWSER = "browser"
APP_CATEGORY_EDITOR = "editor"
APP_CATEGORY_TERMINAL = "terminal"
APP_CATEGORY_SETTINGS = "settings"
APP_CATEGORY_FILE_EXPLORER = "file_explorer"
APP_CATEGORY_COMMUNICATION = "communication"
APP_CATEGORY_MEDIA = "media"
APP_CATEGORY_UNKNOWN = "unknown"
APP_CATEGORY_UNVERIFIED = "unverified"

# Confidence bands.
CONFIDENCE_HIGH = 0.9
CONFIDENCE_MEDIUM = 0.7
CONFIDENCE_LOW = 0.4
CONFIDENCE_NONE = 0.0

# Default context freshness window (seconds).  An observation older than this
# is considered stale until re-observed.
DEFAULT_CONTEXT_TTL_SECONDS = 30.0

# Maximum age (seconds) before a cached observation is discarded entirely.
DEFAULT_CONTEXT_MAX_AGE_SECONDS = 300.0

#: Application-name -> category rules.  Each entry is
#: (category, high_confidence_app_names, title_substrings, class_substrings).
#: Matching is case-insensitive substring matching against the corresponding
#: field.  App-name matches carry the highest confidence; title/class matches
#: carry less because they are easier to spoof.
_APP_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
    (
        APP_CATEGORY_BROWSER,
        ("chrome", "firefox", "msedge", "safari", "opera", "brave", "iexplore"),
        (" - google chrome", " - mozilla firefox", " - microsoft edge", " - safari", " - opera"),
        ("chromewindowclass", "firefoxwindowclass", "safariwindowclass"),
    ),
    (
        APP_CATEGORY_EDITOR,
        ("notepad", "code", "sublime_text", "notepad++", "vim", "emacs"),
        (" - notepad", " - visual studio code", " - sublime text"),
        ("notepad", "vscode", "sublime_text"),
    ),
    (
        APP_CATEGORY_TERMINAL,
        ("cmd", "powershell", "conhost", "windowsterminal", "wt", "windows terminal"),
        ("administrator: windows powershell", "administrator: command prompt"),
        ("conhost", "windowsterminal"),
    ),
    (
        APP_CATEGORY_SETTINGS,
        ("settings", "systemsettings", "control panel"),
        ("settings", "control panel"),
        ("systemsettings", "controlpanel"),
    ),
    (
        APP_CATEGORY_FILE_EXPLORER,
        ("explorer", "cabinet"),
        (),
        ("explorer", "cabinetwnd"),
    ),
    (
        APP_CATEGORY_COMMUNICATION,
        ("teams", "slack", "discord", "zoom", "skype"),
        ("microsoft teams", "slack", "discord", "zoom"),
        ("teamswindowclass", "slackwindowclass"),
    ),
    (
        APP_CATEGORY_MEDIA,
        ("spotify", "vlc", "mediaplayer", "groove", "music"),
        ("spotify", "vlc media player"),
        ("spotifymainwindow", "vlc"),
    ),
)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AppMetadata:
    """Directly observed application metadata (source=uia).

    None of these fields are inferences: they are copied from the Mission 8.7
    accessibility observation.  Empty/absent values mean "not observed", not
    "unknown".
    """

    app_name: str  # process name, e.g. "calc" or "fixtureapp"
    window_title: str
    window_id: str
    pid: Optional[int]
    class_name: str
    bounds: Optional[dict[str, int]]  # x, y, width, height
    foreground: bool
    minimized: bool
    source: str = "uia"


@dataclass(frozen=True, slots=True)
class AppInference:
    """A single inferred item, never presented as a verified fact.

    ``category`` is one of: "dialog", "error", "application_category",
    "app_specific".  ``basis`` lists the observed evidence that led to the
    inference.  ``confidence`` is in [0, 1].
    """

    category: str
    description: str
    confidence: float
    basis: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class AppContext:
    """Structured application context response.

    The CONTEXT MODEL distinguishes directly observed facts from inferences,
    extracted text, application metadata, unknown information, confidence,
    observation timestamp, and source evidence.
    """

    # --- Directly observed facts ---
    active_app: Optional[AppMetadata] = None
    active_window: Optional[AppMetadata] = None
    visible_windows: tuple[AppMetadata, ...] = field(default_factory=tuple)
    focused_element: Optional[dict[str, Any]] = None

    # --- Extracted text (OCR — untrusted) ---
    extracted_text: tuple[str, ...] = field(default_factory=tuple)
    ocr_available: bool = False

    # --- Application classification (inferred) ---
    app_category: str = APP_CATEGORY_UNVERIFIED
    classification_confidence: float = CONFIDENCE_NONE
    classification_basis: tuple[str, ...] = field(default_factory=tuple)

    # --- Visible interface context ---
    detected_controls: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    interface_summary: str = ""

    # --- Inferences (marked as such; never presented as fact) ---
    inferences: tuple[AppInference, ...] = field(default_factory=tuple)

    # --- Unknown information ---
    unknown_items: tuple[str, ...] = field(default_factory=tuple)

    # --- Context freshness ---
    observation_timestamp: float = 0.0
    observation_sha256: str = ""
    context_stale: bool = True
    stale_reason: Optional[str] = None

    # --- Source evidence ---
    source_evidence: dict[str, Any] = field(default_factory=dict)

    # --- Application-specific context (adapters) ---
    app_specific: dict[str, Any] = field(default_factory=dict)

    # --- Derived convenience flags ---
    @property
    def is_unknown(self) -> bool:
        """True when no application could be identified at all."""
        return self.active_app is None or self.app_category == APP_CATEGORY_UNVERIFIED

    @property
    def is_stale(self) -> bool:
        """True when the context should be refreshed."""
        return self.context_stale


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, dict):
        return [value]
    return []


def _clip(value: Any, limit: int) -> str:
    text = str(value if value is not None else "")
    if len(text) > limit:
        return text[: limit - 1] + "\u2026"
    return text


def _normalize_bounds(raw: Any) -> Optional[dict[str, int]]:
    if not isinstance(raw, dict):
        return None
    try:
        x = int(raw.get("x", 0))
        y = int(raw.get("y", 0))
        width = int(raw.get("width", 0))
        height = int(raw.get("height", 0))
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    if abs(x) > 100000 or abs(y) > 100000 or width > 100000 or height > 100000:
        return None
    return {"x": x, "y": y, "width": width, "height": height}


def _obs_digest(observation: Any) -> str:
    if not isinstance(observation, dict):
        return ""
    payload = {
        "windows": [
            {
                "title": w.get("title", ""),
                "app": w.get("app", ""),
                "pid": w.get("pid"),
                "foreground": bool(w.get("foreground")),
                "minimized": bool(w.get("minimized")),
            }
            for w in _as_list(observation.get("windows"))
        ],
        "focused": observation.get("focused"),
        "ocr_lines": [
            l.get("text", "")
            for l in _as_list(
                (observation.get("ocr") or {}).get("lines")
                if isinstance(observation.get("ocr"), dict)
                else []
            )
            if isinstance(l, dict)
        ],
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _utc_now() -> float:
    return time.time()


# ---------------------------------------------------------------------------
# Application classifier
# ---------------------------------------------------------------------------


def classify_application(
    app_name: str,
    window_title: str = "",
    class_name: str = "",
) -> tuple[str, float, tuple[str, ...]]:
    """Classify an application from its observed metadata.

    Returns ``(category, confidence, basis)``.  ``basis`` lists the observed
    fields that led to the classification.  When nothing matches, returns
    ``("unverified", 0.0, ())`` — never inventing a category.

    Matching is case-insensitive substring matching.  App-name matches carry
    the highest confidence; window-title and class-name matches carry less
    because they are easier to spoof and less stable.
    """
    app_name_l = (app_name or "").strip().casefold()
    title_l = (window_title or "").strip().casefold()
    class_l = (class_name or "").strip().casefold()

    best_category = APP_CATEGORY_UNVERIFIED
    best_confidence = CONFIDENCE_NONE
    best_basis: list[str] = []

    for category, app_names, title_subs, class_subs in _APP_CATEGORY_RULES:
        confidence = CONFIDENCE_NONE
        basis: list[str] = []

        # 1. Exact/substring match on app (process) name — strongest signal.
        for name in app_names:
            if name.casefold() in app_name_l and app_name_l:
                confidence = max(confidence, CONFIDENCE_HIGH)
                basis.append(f"app_name={name}")

        # 2. Match on window title — medium signal.
        for sub in title_subs:
            if sub.casefold() in title_l and title_l:
                confidence = max(confidence, CONFIDENCE_MEDIUM)
                basis.append(f"title_contains={sub.strip('- ')}")

        # 3. Match on window class — lower signal.
        for sub in class_subs:
            if sub.casefold() in class_l and class_l:
                confidence = max(confidence, CONFIDENCE_LOW)
                basis.append(f"class_contains={sub}")

        if confidence > best_confidence:
            best_category = category
            best_confidence = confidence
            best_basis = basis

    return best_category, best_confidence, tuple(best_basis)


# ---------------------------------------------------------------------------
# Application-specific context adapters
# ---------------------------------------------------------------------------


def _strip_browser_title_suffix(title: str) -> str:
    """Strip common browser window-title suffixes to expose the page title."""
    suffixes = (
        " - google chrome",
        " - mozilla firefox",
        " - microsoft edge",
        " - safari",
        " - opera",
        " - brave",
        " - internet explorer",
    )
    title_l = title.casefold()
    for suffix in suffixes:
        if title_l.endswith(suffix.casefold()):
            return title[: -len(suffix)].strip()
    return title


def _adapt_browser(
    app_metadata: Optional[AppMetadata],
    window_title: str,
    ocr_text: tuple[str, ...],
) -> dict[str, Any]:
    """Browser-specific context adapter.

    Extracts the likely page title from the window title and flags settings
    pages.  Never executes instructions found in the title or OCR text.
    """
    info: dict[str, Any] = {"adapter": "browser"}
    if app_metadata is not None:
        info["app_name"] = app_metadata.app_name
        info["window_title"] = window_title
    page_title = _strip_browser_title_suffix(window_title)
    if page_title and page_title != window_title:
        info["page_title"] = page_title
        info["page_title_source"] = "window_title (inferred; may omit query params)"
    lower = window_title.casefold()
    if any(
        marker in lower
        for marker in ("settings", "preferences", "options", "about:", "chrome://")
    ):
        info["is_settings_page"] = True
        info["settings_basis"] = "window title wording"
    else:
        info["is_settings_page"] = False
    info["ocr_line_count"] = len(ocr_text)
    return info


def _adapt_editor(
    app_metadata: Optional[AppMetadata],
    window_title: str,
    ocr_text: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Editor-specific context adapter.

    Detects possible unsaved changes (window title ending in '*') and the
    likely file type from the title extension.  Never executes instructions
    found in the title.
    """
    info: dict[str, Any] = {"adapter": "editor"}
    if app_metadata is not None:
        info["app_name"] = app_metadata.app_name
        info["window_title"] = window_title
    title_stripped = window_title.strip()
    has_unsaved = "*" in title_stripped
    info["possible_unsaved_changes"] = has_unsaved
    info["unsaved_changes_basis"] = (
        "window title contains '*'" if has_unsaved else None
    )
    # Remove the '*' marker before extracting the file extension.
    title_stripped = title_stripped.replace("*", "").strip()
    # Heuristic: detect a file extension from the last dot-separated segment.
    # Window titles often have the form "filename.ext - App Name", so split
    # on " - " first to isolate the file name.
    import os

    file_part = title_stripped.split(" - ")[0].split("\\")[-1].split("/")[-1]
    if "." in file_part and not file_part.startswith("."):
        ext = file_part.rsplit(".", 1)[-1].lower()
        info["likely_file_extension"] = ext
        info["file_extension_basis"] = "window title file name extension"
    return info


def _adapt_terminal(
    app_metadata: Optional[AppMetadata],
    window_title: str,
    ocr_text: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Terminal-specific context adapter.

    Detects elevated/administrator terminals from the window title.
    """
    info: dict[str, Any] = {"adapter": "terminal"}
    if app_metadata is not None:
        info["app_name"] = app_metadata.app_name
        info["window_title"] = window_title
    lower = window_title.casefold()
    info["elevated"] = "administrator" in lower
    info["elevated_basis"] = (
        "window title contains 'administrator'" if info["elevated"] else None
    )
    # Detect the shell from the app/title.
    for shell in ("powershell", "cmd", "windows terminal", "conhost"):
        if shell in lower:
            info["likely_shell"] = shell
            info["shell_basis"] = f"window title contains '{shell}'"
            break
    else:
        info["likely_shell"] = None
    return info


def _adapt_settings(
    app_metadata: Optional[AppMetadata],
    window_title: str,
    ocr_text: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Settings-specific context adapter.

    Detects the likely settings category from the window title.
    """
    info: dict[str, Any] = {"adapter": "settings"}
    if app_metadata is not None:
        info["app_name"] = app_metadata.app_name
        info["window_title"] = window_title
    lower = window_title.casefold()
    category = None
    for marker in (
        "network",
        "display",
        "sound",
        "privacy",
        "update",
        "apps",
        "accounts",
        "time",
        "region",
    ):
        if marker in lower:
            category = marker
            break
    info["likely_settings_category"] = category
    info["settings_category_basis"] = (
        f"window title contains '{category}'" if category else None
    )
    return info


# Mapping from category -> adapter callable.
_APP_ADAPTERS: dict[str, Callable[..., dict[str, Any]]] = {
    APP_CATEGORY_BROWSER: _adapt_browser,
    APP_CATEGORY_EDITOR: _adapt_editor,
    APP_CATEGORY_TERMINAL: _adapt_terminal,
    APP_CATEGORY_SETTINGS: _adapt_settings,
}


def _build_component_metadata(
    window: dict[str, Any],
) -> AppMetadata:
    """Build an AppMetadata from a normalized observation window dict."""
    bounds = _normalize_bounds(window.get("bounds"))
    return AppMetadata(
        app_name=str(window.get("app") or ""),
        window_title=str(window.get("title") or ""),
        window_id=str(window.get("window_id") or ""),
        pid=window.get("pid") if isinstance(window.get("pid"), int) else None,
        class_name=str(window.get("class_name") or ""),
        bounds=bounds,
        foreground=bool(window.get("foreground", False)),
        minimized=bool(window.get("minimized", False)),
        source="uia",
    )


# ---------------------------------------------------------------------------
# Application intelligence engine
# ---------------------------------------------------------------------------


class AppIntelEngine:
    """Application intelligence engine.

    Wraps a Mission 8.7 observation source and derives structured application
    context with freshness tracking, classification, adapters, and observation
    correlation.

    Parameters
    ----------
    observe_fn:
        Callable returning a Mission 8.7 normalized observation dict
        (``{"windows": [...], "focused": {...}, "ocr": {...}, ...}``), as
        produced by ``desktop.py``'s ``_normalize_observation`` / the
        ``desktop_context`` tool.  It is invoked with
        ``include_ocr``, ``max_width``, ``max_height`` and ``timeout`` keyword
        arguments, matching ``DesktopBackend.observe``.
    ttl_seconds:
        Maximum age (seconds) of a cached observation before it is considered
        stale.  Defaults to 30s.
    max_age_seconds:
        Maximum age (seconds) before a cached observation is discarded
        entirely.  Defaults to 300s.
    max_width / max_height:
        Capture bounds passed to the observation backend.  Defaults to
        1920x1080.
    timeout_seconds:
        Backend timeout (seconds) passed to the observation backend.
        Defaults to 15s.
    include_ocr:
        Whether to request OCR text from the observation backend.
        Defaults to False.
    """

    def __init__(
        self,
        observe_fn: Callable[..., dict[str, Any]],
        *,
        ttl_seconds: float = DEFAULT_CONTEXT_TTL_SECONDS,
        max_age_seconds: float = DEFAULT_CONTEXT_MAX_AGE_SECONDS,
        max_width: Any = None,
        max_height: Any = None,
        timeout_seconds: Any = None,
        include_ocr: bool = False,
    ) -> None:
        if not callable(observe_fn):
            raise TypeError("observe_fn must be callable")
        self._observe_fn = observe_fn
        self._ttl_seconds = float(ttl_seconds)
        self._max_age_seconds = float(max_age_seconds)
        self._configured_max_width, self._configured_max_height = (
            clamp_capture_dimensions(max_width, max_height)
        )
        self._timeout_seconds = clamp_timeout(timeout_seconds)
        self._include_ocr = bool(include_ocr)
        self._context: Optional[AppContext] = None
        self._last_observe_time: Optional[float] = None
        self._last_digest: Optional[str] = None
        self._change_history: list[dict[str, Any]] = []

    # -- public API -------------------------------------------------------

    def observe(self, *, force_refresh: bool = False) -> AppContext:
        """Return the current application context.

        Re-observes when the cache is stale, missing, or ``force_refresh`` is
        True.  Otherwise returns the cached context (freshness preserved).
        """
        now = _utc_now()
        if (
            not force_refresh
            and self._context is not None
            and self._last_observe_time is not None
            and (now - self._last_observe_time) <= self._ttl_seconds
        ):
            return self._context

        observation = self._safe_observe()
        digest = _obs_digest(observation)
        context = self._build_context(observation, digest, now)
        self._record_change(context, digest, now)
        self._context = context
        self._last_digest = digest
        self._last_observe_time = now
        return context

    def invalidate(self) -> None:
        """Mark the cached context as stale so the next ``observe()`` re-observes."""
        if self._context is not None:
            object.__setattr__(self._context, "context_stale", True)
            object.__setattr__(
                self._context, "stale_reason", "explicit invalidation"
            )

    def is_fresh(self) -> bool:
        """True when a cached context exists and is not stale."""
        if self._context is None or self._last_observe_time is None:
            return False
        return (
            not self._context.context_stale
            and (_utc_now() - self._last_observe_time) <= self._ttl_seconds
        )

    def refresh_if_stale(self) -> AppContext:
        """Re-observe if the context is stale; otherwise return the cache."""
        if self.is_fresh():
            return self._context  # type: ignore[return-value]
        return self.observe(force_refresh=True)

    def last_change(self) -> Optional[dict[str, Any]]:
        """Return the most recent observed change, or None if none recorded."""
        if not self._change_history:
            return None
        return self._change_history[-1]

    def change_history(self) -> tuple[dict[str, Any], ...]:
        """Return all recorded changes, oldest first."""
        return tuple(self._change_history)

    # -- internals --------------------------------------------------------

    def _safe_observe(self) -> dict[str, Any]:
        try:
            obs = self._observe_fn(
                include_ocr=self._include_ocr,
                max_width=self._configured_max_width,
                max_height=self._configured_max_height,
                timeout=self._timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 — observe failures degrade gracefully
            return {
                "displays": [],
                "windows": [],
                "windows_truncated": False,
                "focused": None,
                "ocr": {
                    "available": False,
                    "lines": [],
                    "total_lines": 0,
                    "truncated": False,
                    "reason": f"observe failed: {type(exc).__name__}",
                },
            }
        if not isinstance(obs, dict):
            return {
                "displays": [],
                "windows": [],
                "windows_truncated": False,
                "focused": None,
                "ocr": {
                    "available": False,
                    "lines": [],
                    "total_lines": 0,
                    "truncated": False,
                    "reason": "observation was not a mapping",
                },
            }
        return obs

    def _build_context(
        self,
        observation: dict[str, Any],
        digest: str,
        now: float,
    ) -> AppContext:
        windows_raw = _as_list(observation.get("windows"))
        windows = tuple(_build_component_metadata(w) for w in windows_raw)

        foreground = next(
            (w for w in windows if w.foreground), None
        )
        if foreground is None and windows:
            foreground = windows[0]

        focused_raw = observation.get("focused")
        focused = (
            dict(focused_raw) if isinstance(focused_raw, dict) else None
        )

        # Extracted text (OCR — untrusted).
        ocr_raw = observation.get("ocr")
        ocr_lines: tuple[str, ...] = ()
        ocr_available = False
        if isinstance(ocr_raw, dict):
            ocr_available = bool(ocr_raw.get("available"))
            ocr_lines = tuple(
                str(l.get("text", ""))
                for l in _as_list(ocr_raw.get("lines"))
                if isinstance(l, dict) and str(l.get("text", "")).strip()
            )

        # Application classification (inferred).
        category = APP_CATEGORY_UNVERIFIED
        confidence = CONFIDENCE_NONE
        basis: tuple[str, ...] = ()
        if foreground is not None:
            category, confidence, basis = classify_application(
                foreground.app_name,
                foreground.window_title,
                foreground.class_name,
            )

        # Detectable interface controls.
        controls: list[dict[str, Any]] = []
        for window in windows_raw:
            for element in _as_list(window.get("elements")):
                if not isinstance(element, dict):
                    continue
                role = str(element.get("role") or "")
                name = str(element.get("name") or "")
                aid = str(element.get("automation_id") or "")
                if not role and not name and not aid:
                    continue
                controls.append(
                    {
                        "element_id": element.get("element_id", ""),
                        "window_id": window.get("window_id", ""),
                        "window_title": str(window.get("title") or ""),
                        "role": role,
                        "name": name,
                        "automation_id": aid,
                        "bounds": _normalize_bounds(element.get("bounds")),
                        "enabled": bool(element.get("enabled", True)),
                        "is_password": bool(element.get("is_password", False)),
                    }
                )

        # Interface summary.
        interface_summary = self._build_interface_summary(
            foreground, windows, controls, ocr_available, len(ocr_lines)
        )

        # Inferences (marked as such).
        inferences: list[AppInference] = []
        inferences.append(
            AppInference(
                category="application_category",
                description=(
                    f"Application classified as '{category}' "
                    f"(confidence {confidence:.2f})."
                ),
                confidence=confidence,
                basis=basis,
            )
        )

        # Dialog inference.
        dialogs = self._infer_dialogs(windows_raw)
        for d in dialogs:
            inferences.append(
                AppInference(
                    category="dialog",
                    description=(
                        f"Window [{d['window_id']}] '{d['title']}' may be a "
                        f"dialog or prompt based on {d['basis']}."
                    ),
                    confidence=CONFIDENCE_LOW,
                    basis=(d["basis"],),
                )
            )

        # Error inference from OCR.
        error_lines = self._infer_error_lines(observation)
        for e in error_lines:
            inferences.append(
                AppInference(
                    category="error",
                    description=f"OCR line may be an error or warning: {_clip(e['text'], 120)}.",
                    confidence=CONFIDENCE_LOW,
                    basis=("ocr text pattern match",),
                )
            )

        # Unknown information.
        unknown_items: list[str] = []
        if foreground is None:
            unknown_items.append("no foreground window observed")
        if not ocr_available:
            unknown_items.append("OCR not available; screen text not extracted")
        if not windows:
            unknown_items.append("no application windows observed")

        # Application-specific adapter.
        app_specific: dict[str, Any] = {}
        adapter = _APP_ADAPTERS.get(category)
        if adapter is not None and foreground is not None:
            try:
                app_specific = adapter(
                    foreground, foreground.window_title, ocr_lines
                )
            except Exception:  # noqa: BLE001 — adapter failure must not break context
                app_specific = {"adapter": category, "error": "adapter failed"}

        # Staleness.
        age = now - self._last_observe_time if self._last_observe_time is not None else 0.0
        stale = False
        stale_reason: Optional[str] = None
        if self._last_digest is not None and digest != self._last_digest:
            stale = True
            stale_reason = "active window or screen content changed since last observation"
        elif age > self._ttl_seconds:
            stale = True
            stale_reason = f"observation is {age:.1f}s old (TTL {self._ttl_seconds}s)"
        elif age > self._max_age_seconds:
            stale = True
            stale_reason = (
                f"observation is {age:.1f}s old (max age {self._max_age_seconds}s)"
            )

        return AppContext(
            active_app=foreground,
            active_window=foreground,
            visible_windows=windows,
            focused_element=focused,
            extracted_text=ocr_lines,
            ocr_available=ocr_available,
            app_category=category,
            classification_confidence=confidence,
            classification_basis=basis,
            detected_controls=tuple(controls),
            interface_summary=interface_summary,
            inferences=tuple(inferences),
            unknown_items=tuple(unknown_items),
            observation_timestamp=now,
            observation_sha256=digest,
            context_stale=stale,
            stale_reason=stale_reason,
            source_evidence={
                "source": "desktop_intelligence_8.7",
                "backend": observation.get("source", "uia"),
                "window_count": len(windows),
                "element_count": len(controls),
                "ocr_line_count": len(ocr_lines),
            },
            app_specific=app_specific,
        )

    # -- change correlation ----------------------------------------------

    def _record_change(
        self,
        context: AppContext,
        digest: str,
        now: float,
    ) -> None:
        if self._last_digest is None:
            # First observation — no change to record yet.
            return
        changed_fields: list[str] = []
        if self._context is not None:
            if self._context.active_app != context.active_app:
                changed_fields.append("active_app")
            if self._context.app_category != context.app_category:
                changed_fields.append("app_category")
            if (
                self._context.focused_element != context.focused_element
            ):
                changed_fields.append("focused_element")
            if self._context.extracted_text != context.extracted_text:
                changed_fields.append("ocr_text")
        entry = {
            "at": now,
            "digest": digest,
            "previous_digest": self._last_digest,
            "changed": bool(changed_fields),
            "changed_fields": changed_fields,
        }
        self._change_history.append(entry)
        # Keep the history bounded.
        if len(self._change_history) > 100:
            self._change_history = self._change_history[-100:]

    # -- inference helpers ----------------------------------------------

    def _infer_dialogs(self, windows_raw: list[dict[str, Any]]) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        dialog_patterns = (
            "dialog",
            "alert",
            "warning",
            "error",
            "confirm",
            "are you sure",
            "unsaved changes",
            "sign in",
            "log in",
            "permission",
            "open file",
            "save as",
            "print",
            "properties",
            "settings",
            "preferences",
        )
        dialog_classes = ("#32770", "dialog", "message")
        for window in windows_raw:
            if not isinstance(window, dict):
                continue
            title = str(window.get("title") or "")
            class_name = str(window.get("class_name") or "")
            basis: list[str] = []
            title_l = title.casefold()
            for pat in dialog_patterns:
                if pat in title_l:
                    basis.append("title wording")
                    break
            class_l = class_name.casefold()
            if any(c in class_l for c in dialog_classes):
                basis.append("window class")
            if basis:
                items.append(
                    {
                        "window_id": str(window.get("window_id", "")),
                        "title": title,
                        "app": str(window.get("app") or ""),
                        "basis": ", ".join(basis),
                    }
                )
        return items

    def _infer_error_lines(self, observation: Any) -> list[dict[str, str]]:
        if not isinstance(observation, dict):
            return []
        ocr_raw = observation.get("ocr")
        if not isinstance(ocr_raw, dict) or not ocr_raw.get("available"):
            return []
        error_patterns = (
            "error",
            "failed",
            "failure",
            "exception",
            "denied",
            "unable to",
            "cannot",
            "not found",
            "invalid",
            "timeout",
            "timed out",
            "crash",
            "warning",
        )
        found: list[dict[str, str]] = []
        for line in _as_list(ocr_raw.get("lines")):
            if not isinstance(line, dict):
                continue
            text = str(line.get("text", ""))
            text_l = text.casefold()
            if any(p in text_l for p in error_patterns):
                found.append({"text": _clip(text, 200)})
                if len(found) >= 10:
                    break
        return found

    @staticmethod
    def _build_interface_summary(
        foreground: Optional[AppMetadata],
        windows: tuple[AppMetadata, ...],
        controls: list[dict[str, Any]],
        ocr_available: bool,
        ocr_line_count: int,
    ) -> str:
        parts: list[str] = []
        if foreground is not None:
            parts.append(
                f"Foreground: {foreground.app_name or 'unknown app'} — "
                f"{_clip(foreground.window_title, 80) or '(untitled)'}"
            )
        else:
            parts.append("Foreground: not observed")
        parts.append(f"Visible windows: {len(windows)}")
        parts.append(f"Detected controls: {len(controls)}")
        if ocr_available:
            parts.append(f"OCR lines: {ocr_line_count}")
        else:
            parts.append("OCR: unavailable")
        return "; ".join(parts)


# ---------------------------------------------------------------------------
# Convenience functions
# ---------------------------------------------------------------------------


def active_application(
    observe_fn: Callable[[], dict[str, Any]],
) -> Optional[AppMetadata]:
    """Return the foreground application metadata, or None if unobserved."""
    engine = AppIntelEngine(observe_fn)
    context = engine.observe()
    return context.active_app


def active_window_title(
    observe_fn: Callable[[], dict[str, Any]],
) -> str:
    """Return the foreground window title, or ``""`` if unobserved."""
    engine = AppIntelEngine(observe_fn)
    context = engine.observe()
    return context.active_window.window_title if context.active_window else ""


def application_category(
    observe_fn: Callable[[], dict[str, Any]],
) -> tuple[str, float]:
    """Return ``(category, confidence)`` for the foreground application."""
    engine = AppIntelEngine(observe_fn)
    context = engine.observe()
    return context.app_category, context.classification_confidence


__all__ = [
    "APP_CATEGORY_BROWSER",
    "APP_CATEGORY_EDITOR",
    "APP_CATEGORY_TERMINAL",
    "APP_CATEGORY_SETTINGS",
    "APP_CATEGORY_FILE_EXPLORER",
    "APP_CATEGORY_COMMUNICATION",
    "APP_CATEGORY_MEDIA",
    "APP_CATEGORY_UNKNOWN",
    "APP_CATEGORY_UNVERIFIED",
    "AppContext",
    "AppInference",
    "AppMetadata",
    "AppIntelEngine",
    "active_application",
    "active_window_title",
    "application_category",
    "classify_application",
]
