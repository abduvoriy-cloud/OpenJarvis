"""OJ-P32-M04 Control Center isolated Chromium acceptance probe.

Usage: python p4_probe.py <out_dir> [isolated_home]

Starts the isolated backend (p4_server.py), drives headless Chromium through
/control-center and all nine tabs, records real API responses, console/page/
HTTP errors, screenshots and guard hashes. Writes p4_probe.json into out_dir.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
TMP = Path(r"C:\Users\i7\AppData\Local\Temp\opencode")
LIVE_CONFIG = Path(r"C:\Users\i7\.openjarvis\config.toml")

TABS = [
    {
        "id": "system",
        "label": "System Monitoring",
        "expected": ["Runtime components", "Host telemetry", "never fabricates a ready indicator"],
    },
    {
        "id": "voice",
        "label": "Voice Control",
        "expected": ["Voice pipeline", "HUD mode", "HUD voice", "wake"],
    },
    {
        "id": "computer",
        "label": "Computer Control",
        "expected": ["Desktop & system tools", "Pending approvals", "never fabricates a ready indicator"],
    },
    {
        "id": "vision",
        "label": "Vision Center",
        "expected": ["Vision runtime", "Vision tools", "never fabricates a ready indicator"],
    },
    {
        "id": "research",
        "label": "Browser & Research",
        "expected": ["Deep research route", "Browser tools", "Recent browser & research traces", "probe-browser-trace"],
    },
    {
        "id": "tasks",
        "label": "Task Manager",
        "expected": ["Scheduled jobs", "Managed agents", "0 running / 2 managed", "Probe Failing Agent"],
    },
    {
        "id": "integrations",
        "label": "Integrations",
        "expected": ["Data-connected sources", "Messaging channels", "Live integrations snapshot"],
    },
    {
        "id": "security",
        "label": "Security Center",
        "expected": ["Environment security scan", "Pending approvals", "Degraded or failed components"],
    },
    {
        "id": "activity",
        "label": "Activity History",
        "expected": ["Recent traces", "probe-browser-trace", "probe-generate-trace"],
    },
]

API_ENDPOINTS = [
    ("liveStatus", "/v1/live-status"),
    ("runtimeStatus", "/v1/status?source=gui"),
    ("tools", "/v1/tools"),
    ("connectors", "/v1/connectors"),
    ("channelStatus", "/v1/channels/status"),
    ("approvals", "/v1/approvals/pending"),
    ("securityScan", "/v1/security/scan"),
    ("hudMode", "/v1/hud/mode"),
    ("hudVoice", "/v1/hud/voice"),
    ("traces", "/v1/traces?limit=50"),
    ("agentsHealth", "/v1/agents/health"),
    ("errorAgents", "/v1/agents/errors"),
]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def sha256_file(path: Path) -> dict:
    if not path.exists():
        return {"exists": False}
    data = path.read_bytes()
    return {
        "exists": True,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def http_json(url: str, timeout: float = 120.0) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(body)
            except Exception:
                parsed = body[:100000]
            return {"status": resp.status, "body": parsed}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        return {"status": exc.code, "error": body}
    except Exception as exc:  # noqa: BLE001
        return {"status": None, "error": str(exc)[:500]}


def wait_ready(base: str, child: subprocess.Popen, timeout: float = 90.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if child.poll() is not None:
            return False
        probe = http_json(base + "/health", timeout=3.0)
        if probe.get("status") == 200:
            return True
        time.sleep(0.5)
    return False


def summarize_api(name: str, payload: dict) -> dict:
    body = payload.get("body")
    out: dict = {"status": payload.get("status")}
    if payload.get("error"):
        out["error"] = payload["error"]
        return out
    try:
        if name == "runtimeStatus":
            out.update(
                {
                    "overall": body.get("overall"),
                    "summary": body.get("summary"),
                    "components": [
                        {"name": c.get("name"), "state": c.get("state"), "stale": c.get("stale")}
                        for c in body.get("components", [])
                    ],
                }
            )
        elif name == "liveStatus":
            sysb = body.get("system", {})
            mic = body.get("microphone", {})
            jobs = body.get("jobs", {})
            out.update(
                {
                    "generated_at": bool(body.get("generated_at")),
                    "cpu_brand": (sysb.get("cpu") or {}).get("brand"),
                    "cpu_percent": (sysb.get("cpu") or {}).get("percent"),
                    "memory_percent": (sysb.get("memory") or {}).get("percent"),
                    "mic_resolved": (mic.get("input") or {}).get("resolved"),
                    "mic_name": (mic.get("input") or {}).get("name"),
                    "wake_state": (mic.get("wake") or {}).get("state"),
                    "voice_ready": (mic.get("voice") or {}).get("ready"),
                    "stt_backend": ((body.get("speech") or {}).get("stt") or {}).get("backend"),
                    "tts_backend": ((body.get("speech") or {}).get("tts") or {}).get("backend"),
                    "scheduler": {
                        k: (jobs.get("scheduler") or {}).get(k)
                        for k in ("total", "active", "paused", "cancelled")
                    },
                    "agents": {
                        k: (jobs.get("agents") or {}).get(k)
                        for k in ("total", "running", "names")
                    },
                    "integrations": {
                        k: (body.get("integrations") or {}).get(k)
                        for k in ("total", "connected")
                    },
                }
            )
        elif name == "tools":
            tools = body.get("tools", [])
            out.update(
                {
                    "count": len(tools),
                    "names": [t.get("name") for t in tools],
                    "unconfigured": [t.get("name") for t in tools if not t.get("configured")],
                }
            )
        elif name == "connectors":
            out.update({"connectors": [c.get("connector_id") for c in body.get("connectors", [])]})
        elif name == "channelStatus":
            out.update({"status_text": body.get("status"), "adapter_count": len(body.get("adapters", []))})
        elif name == "approvals":
            out.update({"count": len(body.get("actions", []))})
        elif name == "securityScan":
            out.update(
                {
                    "has_warnings": body.get("has_warnings"),
                    "has_failures": body.get("has_failures"),
                    "findings": [
                        {"name": f.get("name"), "status": f.get("status")}
                        for f in body.get("findings", [])
                    ],
                }
            )
        elif name in ("hudMode", "hudVoice"):
            out.update({"keys": sorted(body.keys()) if isinstance(body, dict) else None, "body": body})
        elif name == "traces":
            out.update({"trace_ids": [t.get("id") for t in body.get("traces", [])]})
        elif name == "agentsHealth":
            out.update({"total": body.get("total"), "by_status": body.get("by_status")})
        elif name == "errorAgents":
            out.update({"agents": [{"name": a.get("name"), "status": a.get("status")} for a in body.get("agents", [])]})
        else:
            out["length"] = len(body) if hasattr(body, "__len__") else None
    except Exception as exc:  # noqa: BLE001
        out["summary_error"] = str(exc)[:300]
    return out


def main() -> int:
    out_dir = Path(sys.argv[1]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    shots_dir = out_dir / "screenshots"
    shots_dir.mkdir(parents=True, exist_ok=True)
    home = (
        Path(sys.argv[2]).resolve()
        if len(sys.argv) > 2
        else TMP / "ojp32-p4-home-20261229"
    )
    home.mkdir(parents=True, exist_ok=True)
    config_path = home / "config.toml"
    if not config_path.exists():
        config_path.write_text(
            "[server]\nhost = \"127.0.0.1\"\n\n"
            "[engine]\ndefault = \"ollama\"\n\n"
            "[agent_manager]\nenabled = true\n\n"
            "[traces]\nenabled = true\n",
            encoding="utf-8",
        )

    server_log = out_dir / "p4_server.log"
    report: dict = {
        "mission": "OJ-P32-M04 Control Center isolated browser acceptance",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "isolated_home": str(home),
        "live_config_before": sha256_file(LIVE_CONFIG),
        "verdict": "FAIL",
    }

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    report["base_url"] = base
    env = dict(os.environ)
    env["OPENJARVIS_HOME"] = str(home)
    env["OPENJARVIS_API_KEY"] = ""
    env["PYTHONUTF8"] = "1"
    child = None
    log_handle = None
    try:
        log_handle = server_log.open("w", encoding="utf-8", errors="replace")
        child = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("p4_server.py")), str(home), str(port)],
            cwd=str(ROOT),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
        report["server_pid"] = child.pid
        ready = wait_ready(base, child)
        report["server_ready"] = ready
        if not ready:
            report["error"] = "server did not become ready"
            return finish(report, out_dir, child, log_handle)

        # Backend snapshot before browser drive.
        api_before = {}
        for name, path in API_ENDPOINTS:
            api_before[name] = summarize_api(name, http_json(base + path))
        report["api_before_browser"] = api_before

        # Media / asset checks.
        index = http_json(base + "/control-center", timeout=20)
        report["spa_route_http_status"] = index.get("status")
        index_html = index.get("body")
        report["spa_route_serves_index"] = isinstance(index_html, str) and "<div id=\"root\"" in index_html

        browser_console_errors: list = []
        page_errors: list = []
        http_errors: list = []
        failed_requests: list = []
        api_responses: list = []
        current = {"phase": "init"}

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.set_default_timeout(60000)

            def on_console(msg):
                if msg.type == "error":
                    browser_console_errors.append({"phase": current["phase"], "text": msg.text[:500]})

            def on_pageerror(err):
                page_errors.append({"phase": current["phase"], "text": str(err)[:500]})

            def on_response(resp):
                url = resp.url
                if resp.status >= 400:
                    http_errors.append(
                        {"phase": current["phase"], "url": url, "status": resp.status, "method": resp.request.method}
                    )
                if "/v1/" in url or "/api/" in url:
                    try:
                        parsed = urllib.parse.urlparse(url)
                        api_responses.append(
                            {
                                "phase": current["phase"],
                                "method": resp.request.method,
                                "path": parsed.path,
                                "query": parsed.query,
                                "status": resp.status,
                            }
                        )
                    except Exception:
                        pass

            def on_requestfailed(req):
                failed_requests.append(
                    {"phase": current["phase"], "url": req.url, "failure": (req.failure or "")[:300]}
                )

            page.on("console", on_console)
            page.on("pageerror", on_pageerror)
            page.on("response", on_response)
            page.on("requestfailed", on_requestfailed)

            current["phase"] = "load_control_center"
            page.goto(base + "/control-center", wait_until="domcontentloaded", timeout=60000)
            page.get_by_role("heading", level=1).wait_for(timeout=60000)
            # Wait until the initial Promise.allSettled batch has finished.
            page.wait_for_function(
                """() => {
                    const b = Array.from(document.querySelectorAll('button')).find(
                        (el) => (el.textContent || '').includes('Refresh')
                    );
                    return !!b && !b.disabled;
                }""",
                timeout=120000,
            )
            page.wait_for_timeout(500)

            # A fresh browser profile shows the optional sharing/telemetry
            # dialog on first launch. Dismiss it without enabling analytics so
            # the Control Center is unobstructed, and record that choice.
            sharing_dialog = page.get_by_role("dialog", name="Sharing choices")
            report["sharing_dialog_seen"] = sharing_dialog.count() > 0 and sharing_dialog.is_visible()
            report["sharing_dialog_dismissed"] = False
            if report["sharing_dialog_seen"]:
                page.get_by_role("button", name="Close sharing choices").click()
                sharing_dialog.wait_for(state="hidden", timeout=15000)
                report["sharing_dialog_dismissed"] = True
            page.wait_for_timeout(200)

            report["page_title"] = page.title()
            report["url_after_load"] = page.url
            tabs = page.get_by_role("tab")
            tab_labels = [tabs.nth(i).inner_text().strip() for i in range(tabs.count())]
            report["tab_labels"] = tab_labels
            report["tabs_expected_count"] = len(TABS)
            report["tabs_actual_count"] = tabs.count()

            # Sidebar nav check (nav items are router buttons, not anchors).
            nav_btn = page.locator("nav button").filter(has_text="Control Center")
            report["sidebar_link_count"] = nav_btn.count()
            report["sidebar_link_text"] = nav_btn.first.inner_text().strip() if nav_btn.count() else ""

            sections = []
            full_texts = []
            for tab in TABS:
                current["phase"] = "tab_" + tab["id"]
                tab_btn = page.get_by_role("tab", name=tab["label"], exact=True)
                tab_btn.click()
                page.wait_for_timeout(200)
                selected = tab_btn.get_attribute("aria-selected")
                body_text = page.locator("body").inner_text()
                compact = " ".join(body_text.split())
                full_texts.append(compact)
                missing = [needle for needle in tab["expected"] if needle not in compact]
                shot_path = shots_dir / f"{tab['id']}.png"
                page.screenshot(path=str(shot_path), full_page=True)
                sections.append(
                    {
                        "id": tab["id"],
                        "label": tab["label"],
                        "aria_selected": selected,
                        "expected_found": [n for n in tab["expected"] if n in compact],
                        "expected_missing": missing,
                        "ok": selected == "true" and len(missing) == 0,
                        "screenshot": str(shot_path.name),
                        "screenshot_bytes": shot_path.stat().st_size if shot_path.exists() else 0,
                        "text_excerpt": compact[:420],
                    }
                )
            report["sections"] = sections

            all_text = "\n".join(full_texts).lower()
            placeholder_tokens = ["lorem ipsum", "coming soon", "sample data", "dummy data"]
            report["placeholder_token_hits"] = [tok for tok in placeholder_tokens if tok in all_text]
            report["contains_readonly_note"] = "never fabricates a ready indicator" in all_text

            # Manual Refresh must issue a second batch of real API calls.
            current["phase"] = "refresh"
            before_refresh = len(api_responses)
            refresh_btn = page.get_by_role("button", name="Refresh")
            refresh_btn.click()
            page.wait_for_function(
                """() => {
                    const b = Array.from(document.querySelectorAll('button')).find(
                        (el) => (el.textContent || '').includes('Refresh')
                    );
                    return !!b && !b.disabled;
                }""",
                timeout=120000,
            )
            page.wait_for_timeout(300)
            report["refresh_api_calls"] = len(api_responses) - before_refresh

            # Return to System tab and take the canonical full-page screenshot.
            current["phase"] = "final_screenshot"
            page.get_by_role("tab", name="System Monitoring", exact=True).click()
            page.wait_for_timeout(200)
            main_shot = out_dir / "control-center.png"
            page.screenshot(path=str(main_shot), full_page=True)
            report["main_screenshot"] = main_shot.name
            report["main_screenshot_bytes"] = main_shot.stat().st_size if main_shot.exists() else 0

            browser.close()

        report["console_errors"] = browser_console_errors
        report["page_errors"] = page_errors
        report["http_errors"] = http_errors
        report["failed_requests"] = failed_requests
        report["api_responses"] = api_responses
        observed = {(r["path"], r["query"]) for r in api_responses if r["status"] == 200}
        observed_paths = {r["path"] for r in api_responses if r["status"] == 200}
        expected_paths = [path.split("?")[0] for _, path in API_ENDPOINTS]
        report["expected_api_paths"] = expected_paths
        report["observed_api_paths"] = sorted(observed_paths)
        report["missing_api_paths"] = [p for p in expected_paths if p not in observed_paths]
        report["status_query_gui_observed"] = any(
            r["path"] == "/v1/status" and r["query"] == "source=gui" and r["status"] == 200
            for r in api_responses
        )

        # Guard: live config must be unchanged.
        report["live_config_after"] = sha256_file(LIVE_CONFIG)
        report["live_config_unchanged"] = (
            report["live_config_before"] == report["live_config_after"]
        )

        all_sections_ok = all(s["ok"] for s in sections) and len(sections) == len(TABS)
        all_api_ok = (
            len(report["missing_api_paths"]) == 0
            and report["status_query_gui_observed"]
            and all(api_before[name]["status"] == 200 for name, _ in API_ENDPOINTS)
        )
        clean_browser = not (browser_console_errors or page_errors or http_errors or failed_requests)
        report["checks"] = {
            "tabs": len(tab_labels) == len(TABS) and tab_labels == [t["label"] for t in TABS],
            "all_sections_ok": all_sections_ok,
            "all_api_ok": all_api_ok,
            "clean_browser": clean_browser,
            "refresh_issued_calls": report["refresh_api_calls"] >= len(API_ENDPOINTS),
            "no_placeholder_tokens": len(report["placeholder_token_hits"]) == 0,
            "readonly_note_present": report["contains_readonly_note"],
            "live_config_unchanged": report["live_config_unchanged"],
            "spa_route_ok": report["spa_route_http_status"] == 200 and report["spa_route_serves_index"],
            "sidebar_link_ok": report["sidebar_link_count"] >= 1,
            "sharing_dialog_handled": (not report["sharing_dialog_seen"]) or report["sharing_dialog_dismissed"],
        }
        report["verdict"] = "PASS" if all(report["checks"].values()) else "FAIL"
        return finish(report, out_dir, child, log_handle)
    except Exception as exc:  # noqa: BLE001
        import traceback

        report["error"] = str(exc)[:1000]
        report["traceback"] = traceback.format_exc()[-3000:]
        report["verdict"] = "FAIL"
        return finish(report, out_dir, child, log_handle)


def finish(report: dict, out_dir: Path, child, log_handle) -> int:
    if child is not None and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=10)
        except Exception:
            child.kill()
            try:
                child.wait(timeout=5)
            except Exception:
                pass
    if log_handle is not None:
        try:
            log_handle.flush()
            log_handle.close()
        except Exception:
            pass
    log_path = out_dir / "p4_server.log"
    if log_path.exists():
        report["server_log_tail"] = log_path.read_text(encoding="utf-8", errors="replace")[-2500:]
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (out_dir / "p4_probe.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: report.get(k) for k in ("verdict", "error", "checks")}, ensure_ascii=False))
    print(
        json.dumps(
            {
                "sections_ok": sum(1 for s in report.get("sections", []) if s.get("ok")),
                "sections_total": len(report.get("sections", [])),
                "console_errors": len(report.get("console_errors", [])),
                "page_errors": len(report.get("page_errors", [])),
                "http_errors": len(report.get("http_errors", [])),
                "failed_requests": len(report.get("failed_requests", [])),
                "api_responses": len(report.get("api_responses", [])),
            }
        )
    )
    return 0 if report.get("verdict") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())