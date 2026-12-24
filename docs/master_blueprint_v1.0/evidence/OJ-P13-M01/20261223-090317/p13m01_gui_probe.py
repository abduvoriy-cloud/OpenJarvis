"""OJ-P13-M01 GUI probe: real Chromium over the 7 shipped routes.

Usage:
    python p13m01_gui_probe.py <base_url> <out_json> <screenshot_png>

Reads only; never modifies the app or its data. Writes the JSON report and one
screenshot to the paths given (the evidence directory).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> int:
    base = sys.argv[1].rstrip("/")
    out_path = Path(sys.argv[2])
    shot_path = Path(sys.argv[3])

    routes = [
        "/",
        "/dashboard",
        "/settings",
        "/get-started",
        "/data-sources",
        "/agents",
        "/logs",
    ]

    report: dict = {
        "base_url": base,
        "routes": [],
        "console_errors": [],
        "page_errors": [],
        "http_errors": [],
        "screenshot": str(shot_path),
        "screenshot_taken": False,
    }

    current = {"route": "/"}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})

        def on_console(msg):
            if msg.type == "error":
                report["console_errors"].append(
                    {"route": current["route"], "text": msg.text[:500]}
                )

        def on_pageerror(err):
            report["page_errors"].append(
                {"route": current["route"], "text": str(err)[:500]}
            )

        def on_response(resp):
            if resp.status >= 400:
                report["http_errors"].append(
                    {
                        "route": current["route"],
                        "url": resp.url,
                        "status": resp.status,
                        "method": resp.request.method,
                    }
                )

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("response", on_response)

        for route in routes:
            current["route"] = route
            n_console = len(report["console_errors"])
            n_page = len(report["page_errors"])
            n_http = len(report["http_errors"])
            entry = {"route": route, "ok": False, "title": "", "text_excerpt": ""}
            try:
                resp = page.goto(
                    base + route, wait_until="domcontentloaded", timeout=60000
                )
                page.wait_for_timeout(2500)
                entry["http_status"] = resp.status if resp is not None else None
                entry["final_url"] = page.url
                entry["title"] = page.title()
                try:
                    body_text = page.inner_text("body")
                except Exception:
                    body_text = ""
                entry["text_excerpt"] = " ".join((body_text or "").split())[:300]
                entry["ok"] = bool(
                    resp is not None
                    and resp.status == 200
                    and len(entry["text_excerpt"]) > 0
                )
                if route == "/" and not report["screenshot_taken"]:
                    shot_path.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shot_path), full_page=False)
                    report["screenshot_taken"] = (
                        shot_path.exists() and shot_path.stat().st_size > 0
                    )
            except Exception as exc:  # noqa: BLE001
                entry["error"] = str(exc)[:500]
            entry["console_errors"] = len(report["console_errors"]) - n_console
            entry["page_errors"] = len(report["page_errors"]) - n_page
            entry["http_errors"] = len(report["http_errors"]) - n_http
            report["routes"].append(entry)

        browser.close()

    out_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "routes": len(report["routes"]),
                "ok_routes": sum(1 for r in report["routes"] if r.get("ok")),
                "console_errors": len(report["console_errors"]),
                "page_errors": len(report["page_errors"]),
                "http_errors": len(report["http_errors"]),
                "screenshot_taken": report["screenshot_taken"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
