"""Isolated OJ-P4-M02 stale-ID fail -> recover probe.

Uses only the in-memory ``FixtureDesktopBackend`` (mocked interface, marked
``simulated``): no real user desktop, window or configuration file is touched.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from openjarvis.computer.observer import DesktopObserver  # noqa: E402
from tests.tools.desktop_fixtures import FixtureDesktopBackend  # noqa: E402


class StaleFirstBackend(FixtureDesktopBackend):
    """First observation lacks Cancel in hwnd:101; the next is fresh."""

    def __init__(self):
        super().__init__()
        self.stale_served = False

    def observe(self, **kwargs):
        data = super().observe(**kwargs)
        if not self.stale_served:
            self.stale_served = True
            window = data["windows"][0]
            window["elements"] = [
                element
                for element in window["elements"]
                if element.get("name") != "Cancel"
            ]
        return data


class AlwaysStaleBackend(FixtureDesktopBackend):
    """Every observation lacks Cancel in hwnd:101."""

    def observe(self, **kwargs):
        data = super().observe(**kwargs)
        window = data["windows"][0]
        window["elements"] = [
            element
            for element in window["elements"]
            if element.get("name") != "Cancel"
        ]
        return data


def main() -> int:
    recover_backend = StaleFirstBackend()
    observer = DesktopObserver(
        backend=recover_backend,
        grounding_retry_enabled=True,
        grounding_max_attempts=3,
    )
    stale_raw, _ = observer.observe_raw(include_ocr=False)
    stale = observer.ground_element(
        stale_raw,
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
    )
    assert stale["ok"] is False
    assert stale["code"] == "stale_element_id"
    print(
        "attempt-1-fail:",
        json.dumps(
            {
                "ok": stale["ok"],
                "code": stale["code"],
                "stale_element_id": stale["stale_element_id"],
                "simulated": True,
            },
            sort_keys=True,
        ),
    )
    recovered = observer.ground_element_with_retry(
        stale_raw,
        refresh=lambda: observer.observe_raw(include_ocr=False),
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
    )
    assert recovered["ok"] is True
    assert recovered["element_id"] == "hwnd:101:e2"
    assert recovered["name"] == "Cancel"
    assert recovered["point"] == {"x": 240, "y": 115}
    assert recovered["attempts"] == 2
    assert recovered["retries"] == 1
    assert recovered["reobserved"] is True
    assert recovered["retry_reasons"][0]["code"] == "stale_element_id"
    print(
        "recover-after-reobserve:",
        json.dumps(
            {
                "ok": recovered["ok"],
                "element_id": recovered["element_id"],
                "name": recovered["name"],
                "point": recovered["point"],
                "attempts": recovered["attempts"],
                "retries": recovered["retries"],
                "max_attempts": recovered["max_attempts"],
                "retry_policy": recovered["retry_policy"],
                "retry_reasons": recovered["retry_reasons"],
                "simulated": True,
            },
            sort_keys=True,
        ),
    )

    bounded_observer = DesktopObserver(
        backend=AlwaysStaleBackend(),
        grounding_retry_enabled=True,
        grounding_max_attempts=3,
    )
    bounded_raw, _ = bounded_observer.observe_raw(include_ocr=False)
    bounded = bounded_observer.ground_element_with_retry(
        bounded_raw,
        refresh=lambda: bounded_observer.observe_raw(include_ocr=False),
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
    )
    assert bounded["ok"] is False
    assert bounded["code"] == "stale_element_id"
    assert bounded["attempts"] == 3
    assert bounded["retries"] == 2
    assert len(bounded["retry_reasons"]) == 2
    print(
        "bounded-exhaustion:",
        json.dumps(
            {
                "ok": bounded["ok"],
                "code": bounded["code"],
                "attempts": bounded["attempts"],
                "retries": bounded["retries"],
                "max_attempts": bounded["max_attempts"],
                "reason_codes": [r["code"] for r in bounded["retry_reasons"]],
                "simulated": True,
            },
            sort_keys=True,
        ),
    )
    print("PROBE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
