"""OJ-P32-M07 isolated soak probe.

Starts the isolated soak server (real create_app + stub engine, temp
OPENJARVIS_HOME), polls /health on every sample, rotates through real
read-only endpoints, sends periodic stub chat completions, records
process resource samples with psutil, and verifies the live config hash
is unchanged. No live services, network listeners outside 127.0.0.1, or
live config/credentials edits.

Usage: python m7_soak_probe.py <output_json> [duration_seconds] [interval_seconds]
"""

from __future__ import annotations

import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER_SCRIPT = HERE / "m7_soak_server.py"
ROOT = HERE.parents[4]
LIVE_CONFIG = Path(os.path.expanduser("~")) / ".openjarvis" / "config.toml"

ROTATING_ENDPOINTS = [
    "/healthz",
    "/v1/status?source=gui",
    "/v1/live-status",
    "/v1/hud/mode",
    "/v1/hud/voice",
    "/v1/tools",
    "/v1/approvals/pending",
    "/v1/agents/health",
    "/v1/agents/errors",
    "/v1/traces?limit=10",
    "/v1/connectors",
    "/v1/channels/status",
    "/v1/security/scan",
    "/v1/info",
    "/v1/models",
    "/api/version",
]


def config_fingerprint() -> dict:
    if not LIVE_CONFIG.exists():
        return {"exists": False, "size": 0, "sha256": ""}
    raw = LIVE_CONFIG.read_bytes()
    return {
        "exists": True,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def live_related_pids(psutil) -> dict:
    result = {"ollama": [], "wake": []}
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or []).lower()
            name = (proc.info.get("name") or "").lower()
        except Exception:
            continue
        if "ollama" in name or "ollama" in cmd:
            result["ollama"].append(proc.info["pid"])
        if "wake" in cmd and ("openjarvis" in cmd or "jarvis" in cmd):
            result["wake"].append(proc.info["pid"])
    for key in result:
        result[key] = sorted(set(result[key]))
    return result


def http_request(url: str, *, method: str = "GET", payload: dict | None = None, timeout: float = 10.0):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return {
                "status": resp.status,
                "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "bytes": len(body),
                "ok": 200 <= resp.status < 300,
            }
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return {
            "status": exc.code,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "bytes": len(body),
            "ok": False,
            "error": f"http_{exc.code}",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": None,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "bytes": 0,
            "ok": False,
            "error": type(exc).__name__,
        }


def sample_tree(psutil, proc) -> dict:
    """Sample resource usage across the server launcher and any children.

    The venv python.exe launcher on Windows stays small and spawns the real
    interpreter as a child, while security-scan subprocesses are transient.
    Tree totals are reported, but leak checks use the largest-RSS process in
    the tree (the actual server interpreter).
    """
    try:
        root = psutil.Process(proc.pid)
        tree = [root] + root.children(recursive=True)
    except Exception:
        return {
            "rss_bytes": None,
            "cpu_percent": None,
            "threads": None,
            "open_files": -1,
            "children": 0,
            "main_pid": None,
            "main_rss_bytes": None,
            "main_cpu_percent": None,
            "main_threads": None,
            "main_open_files": -1,
        }
    rss = 0
    cpu = 0.0
    threads = 0
    handles = 0
    children = 0
    proc_metrics = []
    for p in tree:
        try:
            proc_rss = p.memory_info().rss
            proc_cpu = p.cpu_percent(interval=None)
            proc_threads = p.num_threads()
            try:
                proc_handles = len(p.open_files())
            except Exception:
                proc_handles = -1
            rss += proc_rss
            cpu += proc_cpu
            threads += proc_threads
            if proc_handles < 0:
                handles = -1 if handles >= 0 else handles
            else:
                handles += proc_handles
            proc_metrics.append(
                {
                    "pid": p.pid,
                    "rss_bytes": proc_rss,
                    "cpu_percent": round(proc_cpu, 2),
                    "threads": proc_threads,
                    "open_files": proc_handles,
                }
            )
        except Exception:
            continue
    if tree:
        children = len(tree) - 1
    main_metrics = (
        max(proc_metrics, key=lambda item: item["rss_bytes"]) if proc_metrics else None
    )
    return {
        "rss_bytes": rss,
        "cpu_percent": round(cpu, 2),
        "threads": threads,
        "open_files": handles,
        "children": children,
        "main_pid": main_metrics["pid"] if main_metrics else None,
        "main_rss_bytes": main_metrics["rss_bytes"] if main_metrics else None,
        "main_cpu_percent": main_metrics["cpu_percent"] if main_metrics else None,
        "main_threads": main_metrics["threads"] if main_metrics else None,
        "main_open_files": main_metrics["open_files"] if main_metrics else -1,
    }


def pick_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    duration = float(sys.argv[2]) if len(sys.argv) > 2 else 300.0
    interval = float(sys.argv[3]) if len(sys.argv) > 3 else 2.0
    errors: list[str] = []

    try:
        import psutil
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"verdict": "FAIL", "error": f"psutil missing: {exc}"}))
        return 1

    before_cfg = config_fingerprint()
    before_live = live_related_pids(psutil)

    home = Path(tempfile.mkdtemp(prefix="ojp32_m7_soak_home_"))
    port = pick_port()
    base = f"http://127.0.0.1:{port}"
    server_log = (out_path.with_suffix(".server.log") if out_path else Path(tempfile.gettempdir()) / "m7_soak_server.log")

    env = os.environ.copy()
    env["OPENJARVIS_HOME"] = str(home)
    env["OPENJARVIS_API_KEY"] = ""
    env["PYTHONUTF8"] = "1"
    env["OPENJARVIS_ANALYTICS_ENABLED"] = "false"

    log_handle = open(server_log, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(SERVER_SCRIPT), str(home), str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )

    startup_deadline = time.time() + 90
    ready = False
    while time.time() < startup_deadline:
        if proc.poll() is not None:
            errors.append(f"server exited early with rc={proc.returncode}")
            break
        res = http_request(f"{base}/health", timeout=2.0)
        if res.get("status") == 200:
            ready = True
            break
        time.sleep(0.5)

    samples = []
    health_total = 0
    health_ok = 0
    health_failures = []
    endpoint_stats: dict[str, dict] = {}
    chat_stats = {"attempts": 0, "ok": 0, "failures": []}
    rss_samples = []
    cpu_samples = []
    thread_samples = []
    handle_samples = []
    main_rss_samples = []
    main_thread_samples = []
    main_handle_samples = []
    started_at = time.time()

    if ready:
        # Prime cpu_percent counters on the whole server process tree.
        try:
            tree = [psutil.Process(proc.pid)]
            tree += tree[0].children(recursive=True)
            for p in tree:
                p.cpu_percent(interval=None)
        except Exception:
            pass
        elapsed = 0.0
        sample_idx = 0
        while elapsed < duration:
            t = time.time()
            h = http_request(f"{base}/health", timeout=5.0)
            health_total += 1
            if h.get("ok"):
                health_ok += 1
            else:
                health_failures.append(
                    {"t": round(time.time() - started_at, 2), "status": h.get("status"), "error": h.get("error")}
                )

            ep = ROTATING_ENDPOINTS[sample_idx % len(ROTATING_ENDPOINTS)]
            er = http_request(base + ep, timeout=15.0)
            stat = endpoint_stats.setdefault(ep, {"count": 0, "ok": 0, "statuses": {}, "max_ms": 0.0, "errors": []})
            stat["count"] += 1
            if er.get("ok"):
                stat["ok"] += 1
            else:
                stat["errors"].append({"status": er.get("status"), "error": er.get("error")})
            key = str(er.get("status"))
            stat["statuses"][key] = stat["statuses"].get(key, 0) + 1
            stat["max_ms"] = max(stat["max_ms"], er.get("elapsed_ms", 0.0))

            if sample_idx % 10 == 0:
                chat_stats["attempts"] += 1
                cr = http_request(
                    f"{base}/v1/chat/completions",
                    method="POST",
                    payload={
                        "model": "isolated-probe-model",
                        "messages": [{"role": "user", "content": f"soak sample {sample_idx}"}],
                        "stream": False,
                        "no_context": True,
                    },
                    timeout=20.0,
                )
                if cr.get("ok"):
                    chat_stats["ok"] += 1
                else:
                    chat_stats["failures"].append(
                        {"sample": sample_idx, "status": cr.get("status"), "error": cr.get("error")}
                    )

            res_sample = sample_tree(psutil, proc)
            if res_sample.get("rss_bytes") is None:
                errors.append("resource sample failed: process tree unavailable")
            else:
                rss_samples.append(res_sample["rss_bytes"])
                cpu_samples.append(res_sample["cpu_percent"] or 0.0)
                thread_samples.append(res_sample["threads"] or 0)
                handle_samples.append(res_sample["open_files"])
                main_rss_samples.append(res_sample.get("main_rss_bytes"))
                main_thread_samples.append(res_sample.get("main_threads") or 0)
                main_handle_samples.append(res_sample.get("main_open_files", -1))

            samples.append(
                {
                    "t": round(time.time() - started_at, 2),
                    "health_status": h.get("status"),
                    "health_ms": h.get("elapsed_ms"),
                    "endpoint": ep,
                    "endpoint_status": er.get("status"),
                    "endpoint_ms": er.get("elapsed_ms"),
                    "rss_bytes": res_sample.get("rss_bytes"),
                    "cpu_percent": res_sample.get("cpu_percent"),
                    "threads": res_sample.get("threads"),
                    "children": res_sample.get("children"),
                    "main_pid": res_sample.get("main_pid"),
                    "main_rss_bytes": res_sample.get("main_rss_bytes"),
                    "main_threads": res_sample.get("main_threads"),
                }
            )
            sample_idx += 1
            elapsed = time.time() - started_at
            remaining = interval - (time.time() - t)
            if remaining > 0:
                time.sleep(remaining)
    else:
        errors.append("server never became ready")

    # Graceful shutdown of the isolated server only.
    server_exit = None
    if proc.poll() is None:
        proc.terminate()
        try:
            server_exit = proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            server_exit = proc.wait(timeout=10)
    else:
        server_exit = proc.poll()
    log_handle.close()

    after_cfg = config_fingerprint()
    after_live = live_related_pids(psutil)
    if before_cfg != after_cfg:
        errors.append("live config changed during soak")
    if before_live != after_live:
        errors.append("live-related PIDs changed during soak")
    if proc.poll() is None:
        errors.append("isolated server did not exit")

    def _median(values):
        return statistics.median(values) if values else None

    rss_mb = [round(v / (1024 * 1024), 2) for v in rss_samples]
    main_rss_mb = [round(v / (1024 * 1024), 2) for v in main_rss_samples if v]
    summary = {
        "duration_requested_s": duration,
        "duration_actual_s": round(time.time() - started_at, 2),
        "interval_s": interval,
        "samples": len(samples),
        "health_total": health_total,
        "health_ok": health_ok,
        "health_failures": health_failures,
        "chat_attempts": chat_stats["attempts"],
        "chat_ok": chat_stats["ok"],
        "chat_failures": chat_stats["failures"],
        "endpoints": endpoint_stats,
        "rss_mb": {
            "first": rss_mb[0] if rss_mb else None,
            "min": min(rss_mb) if rss_mb else None,
            "median": round(_median(rss_mb), 2) if rss_mb else None,
            "max": max(rss_mb) if rss_mb else None,
            "last": rss_mb[-1] if rss_mb else None,
            "delta_last_minus_first": round(rss_mb[-1] - rss_mb[0], 2) if len(rss_mb) > 1 else None,
        },
        "cpu_percent": {
            "median": round(_median(cpu_samples), 2) if cpu_samples else None,
            "max": max(cpu_samples) if cpu_samples else None,
        },
        "main_rss_mb": {
            "first": main_rss_mb[0] if main_rss_mb else None,
            "min": min(main_rss_mb) if main_rss_mb else None,
            "median": round(_median(main_rss_mb), 2) if main_rss_mb else None,
            "max": max(main_rss_mb) if main_rss_mb else None,
            "last": main_rss_mb[-1] if main_rss_mb else None,
            "delta_last_minus_first": round(main_rss_mb[-1] - main_rss_mb[0], 2) if len(main_rss_mb) > 1 else None,
        },
        "threads": {
            "first": thread_samples[0] if thread_samples else None,
            "max": max(thread_samples) if thread_samples else None,
            "last": thread_samples[-1] if thread_samples else None,
        },
        "main_threads": {
            "first": main_thread_samples[0] if main_thread_samples else None,
            "max": max(main_thread_samples) if main_thread_samples else None,
            "last": main_thread_samples[-1] if main_thread_samples else None,
        },
        "open_files": {
            "first": handle_samples[0] if handle_samples else None,
            "max": max(handle_samples) if handle_samples else None,
            "last": handle_samples[-1] if handle_samples else None,
        },
        "main_open_files": {
            "first": main_handle_samples[0] if main_handle_samples else None,
            "max": max(main_handle_samples) if main_handle_samples else None,
            "last": main_handle_samples[-1] if main_handle_samples else None,
        },
        "server_exit_code": server_exit,
        "server_log_bytes": server_log.stat().st_size if server_log.exists() else 0,
        "isolated_home": str(home),
        "isolated_home_db_files": sorted(p.name for p in home.glob("*.db")),
        "live_config_before": before_cfg,
        "live_config_after": after_cfg,
        "live_config_unchanged": before_cfg == after_cfg,
        "live_related_pids_before": before_live,
        "live_related_pids_after": after_live,
        "live_related_pids_unchanged": before_live == after_live,
    }

    endpoint_failures = []
    for ep, stat in endpoint_stats.items():
        if stat["ok"] != stat["count"]:
            endpoint_failures.append({"endpoint": ep, "ok": stat["ok"], "count": stat["count"], "errors": stat["errors"][:3]})
    summary["endpoint_failures"] = endpoint_failures

    checks = {
        "server_ready": bool(ready),
        "health_all_ok": health_total > 0 and health_ok == health_total,
        "chat_all_ok": chat_stats["attempts"] > 0 and chat_stats["ok"] == chat_stats["attempts"],
        "endpoints_all_ok": bool(endpoint_stats) and not endpoint_failures,
        "duration_covered": (time.time() - started_at) >= duration * 0.9,
        "duration_not_excessive": (
            time.time() - started_at
        ) <= duration + max(30.0, interval * 10.0),
        "samples_cover_duration": len(samples) >= max(5, int(duration / interval * 0.8)),
        "rss_samples_present": (
            len(rss_samples) == len(samples)
            and len(main_rss_samples) == len(samples)
            and bool(rss_samples)
            and bool(main_rss_samples)
        ),
        "threads_bounded": (
            bool(main_thread_samples) and max(main_thread_samples) <= 32
        ),
        "threads_tail_stable": (
            max(main_thread_samples[-10:]) - min(main_thread_samples[-10:]) <= 4
        ) if len(main_thread_samples) >= 5 else False,
        "no_errors": not errors,
        "live_config_unchanged": before_cfg == after_cfg,
        "live_related_pids_unchanged": before_live == after_live,
        "server_exited": proc.poll() is not None,
    }
    verdict = "PASS" if all(checks.values()) else "FAIL"
    result = {
        "verdict": verdict,
        "scope": "isolated temp OPENJARVIS_HOME, real create_app, stub inference engine; live services/config untouched",
        "errors": errors,
        "checks": checks,
        "summary": summary,
    }
    text = json.dumps(result, indent=2)
    if out_path is not None:
        out_path.write_text(text + "\n", encoding="utf-8")
        # Also persist per-sample JSONL alongside the summary.
        with open(out_path.with_suffix(".samples.jsonl"), "w", encoding="utf-8") as fh:
            for s in samples:
                fh.write(json.dumps(s) + "\n")
    print(
        json.dumps(
            {
                "verdict": verdict,
                "failed_checks": [k for k, v in checks.items() if not v],
                "errors": errors[:5],
                "summary": {
                    "duration_actual_s": summary["duration_actual_s"],
                    "samples": summary["samples"],
                    "health_ok": summary["health_ok"],
                    "health_total": summary["health_total"],
                    "chat_ok": summary["chat_ok"],
                    "chat_attempts": summary["chat_attempts"],
                    "main_rss_mb": summary["main_rss_mb"],
                    "main_threads": summary["main_threads"],
                    "endpoint_failures": [
                        {
                            "endpoint": f["endpoint"],
                            "ok": f["ok"],
                            "count": f["count"],
                        }
                        for f in endpoint_failures
                    ],
                    "live_config_unchanged": summary["live_config_unchanged"],
                    "live_related_pids_unchanged": summary["live_related_pids_unchanged"],
                },
            },
            indent=2,
        )
    )
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
