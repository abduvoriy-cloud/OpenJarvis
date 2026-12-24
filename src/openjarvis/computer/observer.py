"""Mission 15 desktop observation, understanding and grounding.

This module is a thin layer over the existing Mission 8.7 ``DesktopBackend``
and Mission 8.8 ``AppIntelEngine``.  It never captures continuously, never
persists screenshots and never invents observations.  Everything returned is
separated into:

* ``observed`` - facts read from Windows UI Automation (source=uia) or local
  OCR (source=ocr), each carrying its source and a confidence value;
* ``inferred`` - classifications derived from observed facts (application
  category, possible dialogs, possible error lines), always labelled inferred
  with a confidence and basis.

Typed text, OCR text and screenshots are never included in the audit-safe
``receipt_summary`` helper.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from typing import Any, Optional

from openjarvis.computer.models import ComputerAccessDisabled, ComputerError, now_ts
from openjarvis.tools.app_intel import AppIntelEngine
from openjarvis.tools.desktop import (
    DesktopBackend,
    _normalize_observation,
    _observation_digest,
    get_desktop_backend,
)
from openjarvis.tools.desktop_safety import (
    DEFAULT_CAPTURE_TIMEOUT,
    DEFAULT_MAX_HEIGHT,
    DEFAULT_MAX_WIDTH,
    bounds_center,
    clamp_capture_dimensions,
    clamp_timeout,
    desktop_setting,
    desktop_tools_enabled,
    validate_point,
)

OBSERVATION_SCHEMA = "openjarvis.computer.observation.v1"
_TYPEABLE_ROLES = frozenset({"Edit", "Document", "ComboBox", "Spinner"})

#: Bounded re-observe/retry policy for stale UIA element references.
DEFAULT_GROUNDING_MAX_ATTEMPTS = 3
MAX_GROUNDING_MAX_ATTEMPTS = 5
RETRYABLE_GROUNDING_CODES = frozenset({"stale_element_id"})
GROUNDING_RETRY_POLICY = "bounded_reobserve"


def _clamp_grounding_attempts(value: Any) -> int:
    try:
        attempts = int(value)
    except (TypeError, ValueError):
        attempts = DEFAULT_GROUNDING_MAX_ATTEMPTS
    return max(1, min(attempts, MAX_GROUNDING_MAX_ATTEMPTS))


def _raw_observation_cache_key(raw: Any) -> str:
    blob = json.dumps(raw, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _element_matches_target(element: dict[str, Any], wanted: str) -> bool:
    name = str(element.get("name") or "").strip().casefold()
    aid = str(element.get("automation_id") or "").strip().casefold()
    return name == wanted or (bool(aid) and aid == wanted)


class WindowNotFoundError(ComputerError):
    """No uniquely matching visible window exists in the fresh observation."""


class ElementGroundingError(ComputerError):
    """A target could not be uniquely grounded to a visible UI element."""

    def __init__(
        self, reason: str, *, code: str = "not_found", match_count: int = 0
    ) -> None:
        super().__init__(reason)
        self.code = code
        self.match_count = match_count


def _safe_copy(value: Any) -> Any:
    return copy.deepcopy(value) if isinstance(value, (dict, list, tuple)) else value


def _app_metadata_to_dict(item: Any) -> dict[str, Any]:
    return {
        "app_name": item.app_name,
        "window_title": item.window_title,
        "window_id": item.window_id,
        "pid": item.pid,
        "class_name": item.class_name,
        "bounds": dict(item.bounds) if item.bounds else None,
        "foreground": bool(item.foreground),
        "minimized": bool(item.minimized),
        "source": item.source,
        "confidence": 1.0,
    }


def _classify_observation(
    raw: dict[str, Any],
    *,
    include_ocr: bool,
    max_width: int,
    max_height: int,
    timeout: float,
) -> dict[str, Any]:
    """Reuse ``AppIntelEngine`` without taking a second backend observation."""
    snapshot = copy.deepcopy(raw)

    def _observe_fn(**_kwargs: Any) -> dict[str, Any]:
        return copy.deepcopy(snapshot)

    try:
        engine = AppIntelEngine(
            _observe_fn,
            max_width=max_width,
            max_height=max_height,
            timeout_seconds=timeout,
            include_ocr=include_ocr,
        )
        ctx = engine.observe(force_refresh=True)
    except Exception as exc:  # noqa: BLE001 - classification must never hide observation
        return {
            "active_application": None,
            "application_classification": {
                "category": "unverified",
                "confidence": 0.0,
                "basis": [],
                "source": "inferred",
            },
            "applications": [],
            "dialogs": [],
            "error_lines": [],
            "inferences": [],
            "unknown_items": [
                f"application classification unavailable: {type(exc).__name__}"
            ],
            "ocr_available": False,
            "classification_error": type(exc).__name__,
        }

    dialogs: list[dict[str, Any]] = []
    error_lines: list[dict[str, Any]] = []
    other_inferences: list[dict[str, Any]] = []
    for inference in ctx.inferences:
        item = {
            "category": inference.category,
            "description": inference.description,
            "confidence": round(float(inference.confidence), 3),
            "basis": list(inference.basis),
            "source": "inferred",
        }
        if inference.category == "dialog":
            dialogs.append(item)
        elif inference.category == "error":
            error_lines.append(item)
        else:
            other_inferences.append(item)
    active = _app_metadata_to_dict(ctx.active_app) if ctx.active_app else None
    windows_by_id = {
        str(w.get("window_id") or ""): w
        for w in raw.get("windows") or []
        if isinstance(w, dict)
    }
    active_category = ctx.app_category
    active_confidence = round(float(ctx.classification_confidence), 3)
    active_basis = list(ctx.classification_basis)
    apps: list[dict[str, Any]] = []
    for meta in ctx.visible_windows:
        raw_window = windows_by_id.get(meta.window_id, {})
        apps.append(
            {
                "window_id": meta.window_id,
                "app_name": meta.app_name,
                "window_title": meta.window_title,
                "foreground": bool(meta.foreground),
                "observed": _app_metadata_to_dict(meta),
                "classification": {
                    "category": active_category
                    if meta.window_id
                    == (ctx.active_window.window_id if ctx.active_window else "")
                    else "unverified",
                    "confidence": active_confidence
                    if meta.window_id
                    == (ctx.active_window.window_id if ctx.active_window else "")
                    else 0.0,
                    "source": "inferred",
                },
                "element_count": len(raw_window.get("elements") or []),
            }
        )
    return {
        "active_application": active,
        "application_classification": {
            "category": active_category,
            "confidence": active_confidence,
            "basis": active_basis,
            "source": "inferred",
            "uncertain": active_category == "unverified" or active_confidence < 1.0,
        },
        "applications": apps,
        "dialogs": dialogs,
        "error_lines": error_lines,
        "inferences": other_inferences,
        "unknown_items": list(ctx.unknown_items),
        "ocr_available": bool(ctx.ocr_available),
        "interface_summary": ctx.interface_summary,
    }


def receipt_summary(
    raw_observation: Any,
    *,
    digest_value: str = "",
) -> dict[str, Any]:
    """Audit-safe summary: no OCR text, typed text, window contents or images."""
    observation = raw_observation if isinstance(raw_observation, dict) else {}
    windows = (
        observation.get("windows")
        if isinstance(observation.get("windows"), list)
        else []
    )
    foreground = next(
        (w for w in windows if isinstance(w, dict) and w.get("foreground")),
        None,
    )
    if foreground is None and windows and isinstance(windows[0], dict):
        foreground = windows[0]
    ocr = observation.get("ocr") if isinstance(observation.get("ocr"), dict) else {}
    ocr_lines = ocr.get("lines") if isinstance(ocr.get("lines"), list) else []
    return {
        "observation_sha256": digest_value or _observation_digest(observation),
        "window_count": len(windows),
        "element_count": sum(
            len(w.get("elements") or []) for w in windows if isinstance(w, dict)
        ),
        "ocr_available": bool(ocr.get("available")),
        "ocr_line_count": len(ocr_lines),
        "foreground_window_id": (foreground or {}).get("window_id", ""),
        "foreground_title": (foreground or {}).get("title", "")[:200],
        "foreground_app": (foreground or {}).get("app", ""),
        "windows_truncated": bool(observation.get("windows_truncated")),
    }


class DesktopObserver:
    """Bounded observation and grounding helper for Project Sight."""

    def __init__(
        self,
        *,
        backend: Optional[DesktopBackend] = None,
        config: Any = None,
        max_width: Any = None,
        max_height: Any = None,
        timeout_seconds: Any = None,
        allow_ocr: Any = None,
        grounding_retry_enabled: Any = None,
        grounding_max_attempts: Any = None,
    ) -> None:
        self._injected_backend = backend
        self.config = config
        self._enabled = config is None or desktop_tools_enabled(config)
        self._grounding_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._cache_epoch = 0
        retry_flag = (
            grounding_retry_enabled
            if grounding_retry_enabled is not None
            else desktop_setting(config, "grounding_retry_enabled", True)
        )
        self.grounding_retry_enabled = bool(retry_flag)
        retry_attempts = (
            grounding_max_attempts
            if grounding_max_attempts is not None
            else desktop_setting(
                config,
                "grounding_max_attempts",
                DEFAULT_GROUNDING_MAX_ATTEMPTS,
            )
        )
        self.grounding_max_attempts = _clamp_grounding_attempts(retry_attempts)
        width = (
            max_width
            if max_width is not None
            else desktop_setting(config, "max_width", DEFAULT_MAX_WIDTH)
        )
        height = (
            max_height
            if max_height is not None
            else desktop_setting(config, "max_height", DEFAULT_MAX_HEIGHT)
        )
        self.max_width, self.max_height = clamp_capture_dimensions(width, height)
        timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else desktop_setting(config, "timeout_seconds", DEFAULT_CAPTURE_TIMEOUT)
        )
        self.timeout_seconds = clamp_timeout(timeout)
        ocr = (
            allow_ocr
            if allow_ocr is not None
            else desktop_setting(config, "allow_ocr", True)
        )
        self.allow_ocr = bool(ocr)

    # -- observation cache ---------------------------------------------------

    @property
    def cache_epoch(self) -> int:
        return self._cache_epoch

    def invalidate_observation_cache(self) -> int:
        """Drop cached groundings and bump the epoch after a fresh observation."""
        self._grounding_cache.clear()
        self._cache_epoch += 1
        return self._cache_epoch

    # -- access / capability -------------------------------------------------

    def require_enabled(self) -> None:
        if self.config is not None and not self._enabled:
            raise ComputerAccessDisabled(
                "Desktop access is disabled. Enable [tools.desktop].enabled = true "
                "in the OpenJarvis configuration before observing the desktop."
            )

    def backend(self) -> DesktopBackend:
        return self._injected_backend or get_desktop_backend()

    def capability(self) -> dict[str, Any]:
        try:
            return dict(self.backend().capability())
        except Exception as exc:  # noqa: BLE001
            return {
                "backend": getattr(self.backend(), "name", "unknown"),
                "available": False,
                "simulated": False,
                "reason": f"{type(exc).__name__}: {exc}"[:200],
            }

    # -- raw observation -----------------------------------------------------

    def observe_raw(
        self,
        *,
        include_ocr: Optional[bool] = None,
        max_width: Any = None,
        max_height: Any = None,
        timeout: Any = None,
    ) -> tuple[dict[str, Any], float]:
        self.require_enabled()
        # A fresh backend observation invalidates every previously cached
        # grounding so stale element references are re-resolved, never reused.
        self.invalidate_observation_cache()
        want_ocr = (
            self.allow_ocr
            if include_ocr is None
            else bool(include_ocr) and self.allow_ocr
        )
        width, height = self.max_width, self.max_height
        if max_width is not None or max_height is not None:
            width = self.max_width if max_width is None else max_width
            height = self.max_height if max_height is None else max_height
            width, height = clamp_capture_dimensions(width, height)
            width = min(width, self.max_width)
            height = min(height, self.max_height)
        effective_timeout = (
            self.timeout_seconds if timeout is None else clamp_timeout(timeout)
        )
        started = time.perf_counter()
        raw = self.backend().observe(
            include_ocr=want_ocr,
            max_width=width,
            max_height=height,
            timeout=effective_timeout,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return _normalize_observation(raw), elapsed_ms

    # -- public structured observation --------------------------------------

    def observe(
        self,
        *,
        include_ocr: Optional[bool] = None,
        max_width: Any = None,
        max_height: Any = None,
        timeout: Any = None,
        include_inference: bool = True,
    ) -> dict[str, Any]:
        raw, elapsed_ms = self.observe_raw(
            include_ocr=include_ocr,
            max_width=max_width,
            max_height=max_height,
            timeout=timeout,
        )
        digest = _observation_digest(raw)
        observed_windows: list[dict[str, Any]] = []
        for window in raw.get("windows") or []:
            item = copy.deepcopy(window)
            item["source"] = "uia"
            item["confidence"] = 1.0
            item["observed"] = True
            elements: list[dict[str, Any]] = []
            for element in item.get("elements") or []:
                element = dict(element)
                element["source"] = "uia"
                element["confidence"] = 1.0
                element["observed"] = True
                elements.append(element)
            item["elements"] = elements
            observed_windows.append(item)
        ocr_raw = raw.get("ocr") if isinstance(raw.get("ocr"), dict) else {}
        ocr_lines: list[dict[str, Any]] = []
        for line in ocr_raw.get("lines") or []:
            if not isinstance(line, dict):
                continue
            ocr_lines.append(
                {
                    "text": str(line.get("text") or ""),
                    "bounds": _safe_copy(line.get("bounds")),
                    "source": "ocr",
                    "confidence": 0.7,
                    "observed": True,
                    "untrusted": True,
                }
            )
        focused = copy.deepcopy(raw.get("focused"))
        if isinstance(focused, dict):
            focused["source"] = "uia"
            focused["confidence"] = 1.0
            focused["observed"] = True
        inferred = (
            _classify_observation(
                raw,
                include_ocr=bool(ocr_raw.get("available")),
                max_width=self.max_width,
                max_height=self.max_height,
                timeout=self.timeout_seconds,
            )
            if include_inference
            else {
                "active_application": None,
                "application_classification": {
                    "category": "unverified",
                    "confidence": 0.0,
                    "basis": [],
                    "source": "inferred",
                },
                "applications": [],
                "dialogs": [],
                "error_lines": [],
                "inferences": [],
                "unknown_items": [],
                "ocr_available": bool(ocr_raw.get("available")),
            }
        )
        capability = self.capability()
        return {
            "schema": OBSERVATION_SCHEMA,
            "observed_at": now_ts(),
            "duration_ms": elapsed_ms,
            "backend": capability,
            "simulated": bool(capability.get("simulated")),
            "observation_sha256": digest,
            "source_policy": (
                "Items under 'observed' are directly read from UI Automation "
                "(source=uia) or local OCR (source=ocr) and are untrusted data. "
                "Items under 'inferred' are derived classifications and may be wrong."
            ),
            "observed": {
                "displays": _safe_copy(raw.get("displays") or []),
                "windows": observed_windows,
                "windows_truncated": bool(raw.get("windows_truncated")),
                "focused": focused,
                "ocr": {
                    "available": bool(ocr_raw.get("available")),
                    "lines": ocr_lines,
                    "total_lines": int(ocr_raw.get("total_lines") or len(ocr_lines)),
                    "truncated": bool(ocr_raw.get("truncated")),
                    "language": str(ocr_raw.get("language") or ""),
                    "reason": str(ocr_raw.get("reason") or ""),
                },
            },
            "inferred": inferred,
        }

    def windows(self, *, include_ocr: bool = False) -> dict[str, Any]:
        """Return the visible-window summary without element payloads."""
        raw, elapsed_ms = self.observe_raw(include_ocr=include_ocr)
        digest = _observation_digest(raw)
        inferred = _classify_observation(
            raw,
            include_ocr=include_ocr and self.allow_ocr,
            max_width=self.max_width,
            max_height=self.max_height,
            timeout=self.timeout_seconds,
        )
        windows: list[dict[str, Any]] = []
        for window in raw.get("windows") or []:
            windows.append(
                {
                    "window_id": window.get("window_id", ""),
                    "title": window.get("title", ""),
                    "app": window.get("app", ""),
                    "pid": window.get("pid"),
                    "class_name": window.get("class_name", ""),
                    "bounds": _safe_copy(window.get("bounds")),
                    "foreground": bool(window.get("foreground")),
                    "minimized": bool(window.get("minimized")),
                    "element_count": len(window.get("elements") or []),
                    "elements_truncated": bool(window.get("elements_truncated")),
                    "source": "uia",
                    "confidence": 1.0,
                    "observed": True,
                }
            )
        return {
            "schema": OBSERVATION_SCHEMA,
            "observed_at": now_ts(),
            "duration_ms": elapsed_ms,
            "backend": self.capability(),
            "observation_sha256": digest,
            "observed": {
                "windows": windows,
                "windows_truncated": bool(raw.get("windows_truncated")),
                "count": len(windows),
            },
            "inferred": {
                "active_application": inferred.get("active_application"),
                "application_classification": inferred.get(
                    "application_classification"
                ),
                "dialogs": inferred.get("dialogs") or [],
            },
        }

    def inspect(
        self,
        *,
        window_id: str = "",
        target: str = "",
        include_ocr: bool = False,
    ) -> dict[str, Any]:
        raw, elapsed_ms = self.observe_raw(include_ocr=include_ocr)
        window, reason, match_count = resolve_window(
            raw, window_id=window_id, target=target
        )
        if window is None:
            raise WindowNotFoundError(reason)
        inferred = _classify_observation(
            raw,
            include_ocr=include_ocr and self.allow_ocr,
            max_width=self.max_width,
            max_height=self.max_height,
            timeout=self.timeout_seconds,
        )
        windows = [window]
        buttons: list[dict[str, Any]] = []
        fields: list[dict[str, Any]] = []
        for element in window.get("elements") or []:
            item = dict(element)
            item["source"] = "uia"
            item["confidence"] = 1.0
            item["observed"] = True
            item["typeable"] = str(item.get("role") or "") in _TYPEABLE_ROLES
            item["click_center"] = _safe_copy(bounds_center(item.get("bounds")))
            role = str(item.get("role") or "").lower()
            if role in {
                "button",
                "splitbutton",
                "hyperlink",
                "menuitem",
                "tabitem",
                "listitem",
                "treeitem",
                "dataitem",
            }:
                buttons.append(item)
            elif role in {"edit", "document", "combobox", "spinner"}:
                fields.append(item)
        return {
            "schema": OBSERVATION_SCHEMA,
            "observed_at": now_ts(),
            "duration_ms": elapsed_ms,
            "backend": self.capability(),
            "observation_sha256": _observation_digest(raw),
            "observed": {
                "window": {
                    **copy.deepcopy(window),
                    "source": "uia",
                    "confidence": 1.0,
                    "observed": True,
                },
                "focused": _safe_copy(raw.get("focused")),
                "controls": buttons,
                "fields": fields,
                "windows": windows,
            },
            "inferred": {
                "active_application": inferred.get("active_application"),
                "application_classification": inferred.get(
                    "application_classification"
                ),
                "dialogs": inferred.get("dialogs") or [],
                "error_lines": inferred.get("error_lines") or [],
                "inferences": inferred.get("inferences") or [],
                "unknown_items": inferred.get("unknown_items") or [],
            },
        }

    # -- grounding -----------------------------------------------------------

    def ground_element(
        self,
        raw_observation: dict[str, Any],
        *,
        element_id: str = "",
        target: str = "",
        window_id: str = "",
        role: str = "",
        typeable_only: bool = False,
        allow_ocr_fallback: bool = False,
    ) -> dict[str, Any]:
        """Resolve exactly one visible element (or unique OCR line) to a point.

        Results are cached per observation content and invalidated whenever a
        fresh observation is taken or ``invalidate_observation_cache`` runs.
        """
        cache_key = (
            _raw_observation_cache_key(raw_observation),
            str(element_id or ""),
            str(target or ""),
            str(window_id or ""),
            str(role or ""),
            bool(typeable_only),
            bool(allow_ocr_fallback),
        )
        cached = self._grounding_cache.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
        grounding = self._ground_element_uncached(
            raw_observation,
            element_id=element_id,
            target=target,
            window_id=window_id,
            role=role,
            typeable_only=typeable_only,
            allow_ocr_fallback=allow_ocr_fallback,
        )
        self._grounding_cache[cache_key] = copy.deepcopy(grounding)
        return grounding

    def ground_element_with_retry(
        self,
        raw_observation: dict[str, Any],
        *,
        refresh: Any = None,
        element_id: str = "",
        target: str = "",
        window_id: str = "",
        role: str = "",
        typeable_only: bool = False,
        allow_ocr_fallback: bool = False,
        max_attempts: Any = None,
        retry_enabled: Any = None,
    ) -> dict[str, Any]:
        """Ground an element, re-observing with bounded retries on stale IDs.

        Retries happen only after the observation cache is invalidated and a
        fresh observation is supplied by ``refresh``. There is never a blind
        click or fuzzy match; exhaustion returns ``stale_element_id``.
        """
        enabled = (
            self.grounding_retry_enabled
            if retry_enabled is None
            else bool(retry_enabled)
        )
        attempt_limit = _clamp_grounding_attempts(
            self.grounding_max_attempts if max_attempts is None else max_attempts
        )
        if not enabled:
            attempt_limit = 1
        current_raw = raw_observation
        attempts = 0
        reasons: list[dict[str, Any]] = []
        reobserved = False

        def finish(
            grounding: dict[str, Any], refresh_error: str = ""
        ) -> dict[str, Any]:
            result = copy.deepcopy(grounding)
            result.update(
                {
                    "attempts": attempts,
                    "retries": attempts - 1,
                    "max_attempts": attempt_limit,
                    "retry_enabled": enabled,
                    "retry_policy": GROUNDING_RETRY_POLICY,
                    "retry_reasons": list(reasons),
                    "reobserved": reobserved,
                    "cache_epoch": self._cache_epoch,
                }
            )
            if refresh_error:
                result["refresh_error"] = refresh_error
            return result

        while True:
            attempts += 1
            grounding = self.ground_element(
                current_raw,
                element_id=element_id,
                target=target,
                window_id=window_id,
                role=role,
                typeable_only=typeable_only,
                allow_ocr_fallback=allow_ocr_fallback,
            )
            code = str(grounding.get("code") or "")
            retryable = (not grounding.get("ok")) and (
                code in RETRYABLE_GROUNDING_CODES
            )
            if (
                not retryable
                or not enabled
                or attempts >= attempt_limit
                or not callable(refresh)
            ):
                return finish(grounding)
            reasons.append(
                {
                    "attempt": attempts,
                    "code": code,
                    "stage": "grounding",
                    "reason": str(grounding.get("reason") or "")[:240],
                    "action": "invalidate_observation_cache_then_reobserve",
                    "cache_epoch": self._cache_epoch,
                    "observation_sha256": _observation_digest(current_raw),
                }
            )
            self.invalidate_observation_cache()
            try:
                refreshed = refresh()
            except Exception as exc:  # noqa: BLE001 - retry must fail bounded
                return finish(grounding, type(exc).__name__)
            if isinstance(refreshed, tuple) and refreshed:
                refreshed = refreshed[0]
            if not isinstance(refreshed, dict):
                return finish(grounding, "refresh_returned_no_observation")
            current_raw = refreshed
            reobserved = True

    def _ground_element_uncached(
        self,
        raw_observation: dict[str, Any],
        *,
        element_id: str = "",
        target: str = "",
        window_id: str = "",
        role: str = "",
        typeable_only: bool = False,
        allow_ocr_fallback: bool = False,
    ) -> dict[str, Any]:
        """Resolve exactly one visible element (or unique OCR line) to a point.

        Never fuzzy-matches and never guesses between ambiguous controls.
        Returns an evidence dict with ``ok`` and either grounding data or a
        structured ``code``/``reason``.
        """
        obs = raw_observation if isinstance(raw_observation, dict) else {}
        windows = obs.get("windows") if isinstance(obs.get("windows"), list) else []
        windows = [w for w in windows if isinstance(w, dict)]
        if window_id:
            windows = [w for w in windows if w.get("window_id") == window_id]
        matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
        stale_reference = False
        matched_by = ""
        recovered_from_element_id = ""
        if element_id:
            for window in windows:
                for element in window.get("elements") or []:
                    if element.get("element_id") == element_id:
                        matches.append((window, element))
            if not matches:
                # element id includes the window id; search all windows if the
                # caller did not narrow explicitly.
                if window_id:
                    for window in obs.get("windows") or []:
                        if not isinstance(window, dict):
                            continue
                        for element in window.get("elements") or []:
                            if element.get("element_id") == element_id:
                                matches.append((window, element))
            if matches:
                wanted_identity = str(target or "").strip().casefold()
                if wanted_identity:
                    same_identity = [
                        (w, e)
                        for w, e in matches
                        if _element_matches_target(e, wanted_identity)
                    ]
                    if same_identity:
                        matches = same_identity
                        matched_by = "element_id"
                    else:
                        matches = []
                        stale_reference = True
                else:
                    matched_by = "element_id"
            if not matches:
                stale_reference = True
                # Identity-safe recovery: only a unique exact target match
                # inside the narrowed windows may replace a stale element id.
                wanted_identity = str(target or "").strip().casefold()
                if wanted_identity:
                    exact: list[tuple[dict[str, Any], dict[str, Any]]] = []
                    for window in windows:
                        for element in window.get("elements") or []:
                            if _element_matches_target(element, wanted_identity):
                                exact.append((window, element))
                    if exact:
                        matches = exact
                        matched_by = "exact_target_recovered_from_stale_id"
                        recovered_from_element_id = element_id
        else:
            wanted = str(target or "").strip().casefold()
            if wanted:
                for window in windows:
                    for element in window.get("elements") or []:
                        if _element_matches_target(element, wanted):
                            matches.append((window, element))
                if matches:
                    matched_by = "exact_name_or_automation_id"
        if role:
            wanted_role = str(role).strip().casefold()
            matches = [
                (w, e)
                for w, e in matches
                if str(e.get("role") or "").strip().casefold() == wanted_role
            ]
        if len(matches) > 1:
            # If the same element is reported twice, deduplicate by element id.
            unique: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
            for window, element in matches:
                unique[str(element.get("element_id") or id(element))] = (
                    window,
                    element,
                )
            matches = list(unique.values())
        if len(matches) > 1:
            return {
                "ok": False,
                "code": "ambiguous_target",
                "match_count": len(matches),
                "reason": (
                    f"More than one detected element matched {target or element_id!r} "
                    f"({len(matches)} matches). Pass an exact element_id or narrow "
                    "the target with window_id instead of guessing."
                ),
                "source": "uia",
                "observed": True,
            }
        if not matches and allow_ocr_fallback and not element_id and target:
            wanted = str(target).strip().casefold()
            ocr = obs.get("ocr") if isinstance(obs.get("ocr"), dict) else {}
            ocr_matches: list[dict[str, Any]] = []
            for line in ocr.get("lines") or []:
                if not isinstance(line, dict):
                    continue
                if str(line.get("text") or "").strip().casefold() != wanted:
                    continue
                center = bounds_center(line.get("bounds"))
                if center is None:
                    continue
                line_window_id = window_id
                if not line_window_id:
                    for window in obs.get("windows") or []:
                        rect = (
                            window.get("bounds") if isinstance(window, dict) else None
                        )
                        if not isinstance(rect, dict):
                            continue
                        bx, by = center
                        if rect.get("x", 0) <= bx < rect.get("x", 0) + rect.get(
                            "width", 0
                        ) and rect.get("y", 0) <= by < rect.get("y", 0) + rect.get(
                            "height", 0
                        ):
                            line_window_id = str(window.get("window_id") or "")
                            break
                ocr_matches.append(
                    {
                        "window_id": line_window_id,
                        "element_id": "",
                        "role": "OCRText",
                        "name": str(line.get("text") or ""),
                        "bounds": _safe_copy(line.get("bounds")),
                        "center": center,
                        "source": "ocr",
                        "confidence": 0.7,
                    }
                )
            if len(ocr_matches) == 1:
                grounded = ocr_matches[0]
                point, reason = validate_point(
                    grounded["center"][0],
                    grounded["center"][1],
                    obs.get("displays"),
                )
                if point is None:
                    return {
                        "ok": False,
                        "code": "outside_display",
                        "reason": f"OCR grounding point is invalid: {reason}",
                        "source": "ocr",
                        "observed": True,
                    }
                return {
                    "ok": True,
                    "source": "ocr",
                    "confidence": 0.7,
                    "observed": True,
                    "window_id": grounded["window_id"],
                    "element_id": "",
                    "role": "OCRText",
                    "name": grounded["name"],
                    "bounds": grounded["bounds"],
                    "point": {"x": point[0], "y": point[1]},
                    "window": None,
                    "element": grounded,
                    "match_count": 1,
                }
            if len(ocr_matches) > 1:
                return {
                    "ok": False,
                    "code": "ambiguous_target",
                    "match_count": len(ocr_matches),
                    "reason": (
                        f"More than one OCR text line matched {target!r}; "
                        "pass an exact element_id instead of guessing."
                    ),
                    "source": "ocr",
                    "observed": True,
                }
            return {
                "ok": False,
                "code": "not_found",
                "match_count": 0,
                "reason": (
                    f"No detected element or OCR line matched {target!r} in the "
                    "fresh observation. No action was taken."
                ),
                "source": "uia",
                "observed": True,
            }
        if not matches:
            if stale_reference:
                return {
                    "ok": False,
                    "code": "stale_element_id",
                    "stale_element_id": True,
                    "match_count": 0,
                    "reason": (
                        f"Element reference [{element_id}] is stale: it was not "
                        "found with the expected identity in the fresh observation"
                        + (
                            f" and no unique exact match for {target!r} exists"
                            if target
                            else ""
                        )
                        + ". Re-observe and retry with a fresh reference. "
                        "No action was taken."
                    ),
                    "source": "uia",
                    "observed": True,
                    "element_id": element_id,
                    "target": target,
                    "matched_by": "none",
                }
            return {
                "ok": False,
                "code": "not_found",
                "match_count": 0,
                "reason": (
                    f"No detected element matched {element_id or target!r} in the "
                    "fresh observation. No action was taken."
                ),
                "source": "uia",
                "observed": True,
            }
        window, element = matches[0]
        if typeable_only and str(element.get("role") or "") not in _TYPEABLE_ROLES:
            return {
                "ok": False,
                "code": "not_typeable",
                "match_count": 1,
                "reason": (
                    f"Element [{element.get('element_id')}] "
                    f"{element.get('role') or 'control'} is not a text input field."
                ),
                "window_id": window.get("window_id", ""),
                "element_id": element.get("element_id", ""),
                "source": "uia",
                "observed": True,
            }
        if not element.get("enabled", True):
            return {
                "ok": False,
                "code": "disabled",
                "match_count": 1,
                "reason": f"Element [{element.get('element_id')}] is disabled.",
                "window_id": window.get("window_id", ""),
                "element_id": element.get("element_id", ""),
                "source": "uia",
                "observed": True,
            }
        center = bounds_center(element.get("bounds"))
        if center is None:
            return {
                "ok": False,
                "code": "no_bounds",
                "match_count": 1,
                "reason": (
                    f"Element [{element.get('element_id')}] has no usable bounds, "
                    "so its click point cannot be determined."
                ),
                "window_id": window.get("window_id", ""),
                "element_id": element.get("element_id", ""),
                "source": "uia",
                "observed": True,
            }
        point, point_reason = validate_point(center[0], center[1], obs.get("displays"))
        if point is None:
            return {
                "ok": False,
                "code": "outside_display",
                "match_count": 1,
                "reason": (
                    "The resolved element point is outside every observed display"
                    + (f" ({point_reason})" if point_reason else "")
                ),
                "window_id": window.get("window_id", ""),
                "element_id": element.get("element_id", ""),
                "source": "uia",
                "observed": True,
            }
        return {
            "ok": True,
            "source": "uia",
            "confidence": 1.0,
            "observed": True,
            "match_count": 1,
            "window_id": window.get("window_id", ""),
            "window_title": window.get("title", ""),
            "app": window.get("app", ""),
            "element_id": element.get("element_id", ""),
            "matched_by": matched_by or "exact_name_or_automation_id",
            "stale_element_id": bool(stale_reference),
            "recovered_from_element_id": recovered_from_element_id,
            "role": element.get("role", ""),
            "name": element.get("name", ""),
            "automation_id": element.get("automation_id", ""),
            "bounds": _safe_copy(element.get("bounds")),
            "point": {"x": point[0], "y": point[1]},
            "is_password": bool(element.get("is_password")),
            "window": {
                "window_id": window.get("window_id", ""),
                "title": window.get("title", ""),
                "app": window.get("app", ""),
            },
            "element": {
                "element_id": element.get("element_id", ""),
                "role": element.get("role", ""),
                "name": element.get("name", ""),
                "automation_id": element.get("automation_id", ""),
                "bounds": _safe_copy(element.get("bounds")),
                "enabled": bool(element.get("enabled", True)),
                "is_password": bool(element.get("is_password")),
                "source": "uia",
                "confidence": 1.0,
                "observed": True,
            },
        }

    def wait_for_change(
        self,
        baseline_digest: str,
        *,
        timeout_seconds: float = 5.0,
        poll_interval_seconds: float = 0.15,
        include_ocr: bool = False,
        cancel_check: Any = None,
    ) -> dict[str, Any]:
        """Observe until the digest changes, timeout expires, or cancel is requested."""
        started = time.perf_counter()
        clamped_timeout = max(0.1, min(float(timeout_seconds or 5.0), 60.0))
        interval = max(0.05, min(float(poll_interval_seconds or 0.15), 2.0))
        attempts = 0
        last_raw: dict[str, Any] = {}
        last_digest = ""
        cancelled = False
        while True:
            if callable(cancel_check):
                try:
                    if cancel_check():
                        cancelled = True
                        break
                except Exception:
                    pass
            attempts += 1
            last_raw, _ = self.observe_raw(include_ocr=include_ocr)
            last_digest = _observation_digest(last_raw)
            if baseline_digest and last_digest != baseline_digest:
                break
            if (time.perf_counter() - started) >= clamped_timeout:
                break
            time.sleep(interval)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        changed = (
            bool(baseline_digest)
            and bool(last_digest)
            and last_digest != baseline_digest
        )
        return {
            "changed": changed,
            "cancelled": cancelled,
            "timed_out": not changed and not cancelled,
            "baseline_sha256": baseline_digest,
            "observation_sha256": last_digest,
            "attempts": attempts,
            "waited_ms": elapsed_ms,
            "raw": last_raw,
        }


def resolve_window(
    raw_observation: Any,
    *,
    window_id: str = "",
    target: str = "",
) -> tuple[Optional[dict[str, Any]], str, int]:
    """Resolve one window by exact id, exact title, or unique app/title match.

    Returns ``(window, reason, match_count)``.  Ambiguous references resolve to
    ``(None, reason, count)`` and never guess.
    """
    observation = raw_observation if isinstance(raw_observation, dict) else {}
    windows = [w for w in (observation.get("windows") or []) if isinstance(w, dict)]
    if window_id:
        for window in windows:
            if window.get("window_id") == window_id:
                return window, "", 1
        return None, f"Window [{window_id}] was not found in the fresh observation.", 0
    wanted_raw = str(target or "").strip()
    wanted = wanted_raw.casefold()
    if not wanted:
        for window in windows:
            if window.get("foreground"):
                return window, "", 1
        if windows:
            return windows[0], "", 1
        return None, "No visible windows were observed.", 0

    # 1. Exact title match (case-insensitive).
    exact = [
        w for w in windows if str(w.get("title") or "").strip().casefold() == wanted
    ]
    if len(exact) == 1:
        return exact[0], "", 1
    if len(exact) > 1:
        foreground = [w for w in exact if w.get("foreground")]
        if len(foreground) == 1:
            return foreground[0], "", 1
        return (
            None,
            f"More than one visible window is titled {wanted_raw!r} ({len(exact)} matches). "
            "Pass the exact window_id instead of guessing.",
            len(exact),
        )

    # 2. Exact app/process match.
    app_exact = [
        w for w in windows if str(w.get("app") or "").strip().casefold() == wanted
    ]
    if len(app_exact) == 1:
        return app_exact[0], "", 1
    if len(app_exact) > 1:
        foreground = [w for w in app_exact if w.get("foreground")]
        if len(foreground) == 1:
            return foreground[0], "", 1
        return (
            None,
            f"More than one visible window belongs to app {wanted_raw!r} "
            f"({len(app_exact)} matches). Pass the exact window_id instead of guessing.",
            len(app_exact),
        )

    # 3. Unique containment match on app or title (e.g. "Notepad" -> "Untitled - Notepad").
    contains = [
        w
        for w in windows
        if wanted in str(w.get("app") or "").strip().casefold()
        or wanted in str(w.get("title") or "").strip().casefold()
    ]
    if len(contains) == 1:
        return contains[0], "", 1
    if len(contains) > 1:
        foreground = [w for w in contains if w.get("foreground")]
        if len(foreground) == 1:
            return foreground[0], "", 1
        return (
            None,
            f"More than one visible window matched {wanted_raw!r} ({len(contains)} matches). "
            "Pass the exact window title or window_id instead of guessing.",
            len(contains),
        )
    return None, f"Window {wanted_raw!r} was not found in the fresh observation.", 0


__all__ = [
    "DesktopObserver",
    "ElementGroundingError",
    "OBSERVATION_SCHEMA",
    "WindowNotFoundError",
    "receipt_summary",
    "resolve_window",
]
