"""Repeatable performance baseline and P95 regression gate (OJ-P12-M01).

The benchmark covers the six product scenarios named by the mission:
``direct``, ``sse``, ``planner_tool``, ``voice_synthetic``, ``browser`` and
``vision``.  Every scenario is measured with repeated calls and summarized
with P50/P95 latencies, prompt/completion token counts where available, and
the environment conditions (config fingerprint, RAM, Ollama ``/api/ps`` and
git HEAD).

Two modes are supported:

* ``live`` exercises local components: Ollama HTTP for direct chat, the local
  OpenJarvis API for SSE, the planner parser + calculator tool, Kokoro TTS
  (``bm_george``), Playwright navigation against a local fixture page and
  real screen capture + OCR.  Scenario conditions record what was invoked so
  component-level measurements are never presented as end-to-end model runs.
* ``simulated`` runs a deterministic local workload and clearly labels every
  result as simulated.  It exists for CI and unit tests, not as evidence of
  real component performance.

The gate compares each scenario's P95 against a threshold (defaults are
derived from the M6 baseline with headroom) and fails when a scenario errors,
has no samples, exceeds its P95 budget, or when Ollama reports a loaded model
with non-zero ``size_vram`` (the CPU-only invariant).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import statistics
import subprocess
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

SCHEMA_VERSION = 1
MISSION_ID = "OJ-P12-M01"

SCENARIOS: tuple[str, ...] = (
    "direct",
    "sse",
    "planner_tool",
    "voice_synthetic",
    "browser",
    "vision",
)

#: M6 baseline measurements from the existing runtime evidence (milliseconds).
#: ``browser`` had no M6 latency baseline and stays ``None`` (unmeasured).
M6_BASELINE_MS: dict[str, float | None] = {
    "direct": 215.0,
    "sse": 5717.0,
    "planner_tool": 99068.0,
    "voice_synthetic": 21516.0,
    "browser": None,
    "vision": 129750.0,
}

#: CI-friendly P95 budgets (milliseconds).  They keep M6 baseline headroom
#: while still failing a clear regression.
DEFAULT_THRESHOLDS_MS: dict[str, float] = {
    "direct": 30000.0,
    "sse": 20000.0,
    "planner_tool": 180000.0,
    "voice_synthetic": 60000.0,
    "browser": 15000.0,
    "vision": 180000.0,
}

_DEFAULT_MODEL = "qwen3.5:4b"
_HTTP_TIMEOUT = 180.0
_PS_TIMEOUT = 3.0
_MAX_SAMPLES = 100


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _round(value: float | None, digits: int = 3) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _latency_stats(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {
            "p50_ms": None,
            "p95_ms": None,
            "mean_ms": None,
            "min_ms": None,
            "max_ms": None,
        }
    return {
        "p50_ms": _round(_percentile(values, 0.50)),
        "p95_ms": _round(_percentile(values, 0.95)),
        "mean_ms": _round(statistics.mean(values)),
        "min_ms": _round(min(values)),
        "max_ms": _round(max(values)),
    }


def _redact_error(exc: BaseException) -> str:
    message = f"{type(exc).__name__}: {exc}"
    try:
        from openjarvis.observability.redaction import redact_text

        return redact_text(message, max_length=240)
    except Exception:
        return message[:240]


def _config_fingerprint() -> dict[str, Any]:
    """Hash-only fingerprint of the live config; never returns file content."""
    try:
        from openjarvis.core.paths import get_config_dir

        path = get_config_dir() / "config.toml"
    except Exception:
        path = Path.home() / ".openjarvis" / "config.toml"
    try:
        if not path.exists():
            return {
                "path": str(path),
                "exists": False,
                "sha256": None,
                "mtime_utc": None,
            }
        data = path.read_bytes()
        return {
            "path": str(path),
            "exists": True,
            "sha256": hashlib.sha256(data).hexdigest(),
            "mtime_utc": datetime.fromtimestamp(
                path.stat().st_mtime, tz=timezone.utc
            ).isoformat(),
            "bytes": len(data),
        }
    except OSError as exc:
        return {
            "path": str(path),
            "exists": False,
            "sha256": None,
            "mtime_utc": None,
            "error": type(exc).__name__,
        }


def _ram_snapshot() -> dict[str, Any]:
    try:
        import psutil

        vm = psutil.virtual_memory()
        return {
            "available": True,
            "total_mb": _round(vm.total / (1024 * 1024), 1),
            "used_mb": _round((vm.total - vm.available) / (1024 * 1024), 1),
            "available_mb": _round(vm.available / (1024 * 1024), 1),
            "percent": _round(vm.percent, 1),
        }
    except Exception as exc:
        return {"available": False, "error": type(exc).__name__}


def _git_info() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[3]
    info: dict[str, Any] = {"branch": None, "head": None, "available": False}
    for key, args in (
        ("branch", ["branch", "--show-current"]),
        ("head", ["rev-parse", "--short", "HEAD"]),
    ):
        try:
            completed = subprocess.run(
                ["git", *args],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if completed.returncode == 0:
                info[key] = completed.stdout.strip()
                info["available"] = True
        except Exception:
            continue
    return info


def probe_ollama_ps(
    base_url: str = "http://127.0.0.1:11434", *, timeout: float = _PS_TIMEOUT
) -> dict[str, Any]:
    """Read-only Ollama ``/api/ps`` snapshot with honest failure reporting."""
    url = base_url.rstrip("/") + "/api/ps"
    try:
        import requests

        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        return {
            "reachable": False,
            "url": url,
            "error": _redact_error(exc),
            "models": [],
            "loaded_count": 0,
            "all_cpu_only": None,
            "size_vram": None,
        }

    models: list[dict[str, Any]] = []
    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if isinstance(raw_models, list):
        for entry in raw_models:
            if not isinstance(entry, Mapping):
                continue
            name = entry.get("name") or entry.get("model") or ""
            try:
                size_vram = int(entry.get("size_vram") or 0)
            except (TypeError, ValueError):
                size_vram = 0
            try:
                size = int(entry.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            models.append(
                {
                    "name": str(name),
                    "size_vram": size_vram,
                    "size": size,
                }
            )
    size_vram_total = sum(item["size_vram"] for item in models)
    return {
        "reachable": True,
        "url": url,
        "error": None,
        "models": models,
        "loaded_count": len(models),
        "all_cpu_only": all(item["size_vram"] == 0 for item in models)
        if models
        else None,
        "size_vram": size_vram_total,
    }


def _safe_extra(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return None


def measure_callable(
    fn: Callable[[], Mapping[str, Any] | None],
    *,
    samples: int,
    warmup: int,
) -> dict[str, Any]:
    """Time *fn* repeatedly with ``perf_counter`` and collect token totals."""
    warmup_ms: list[float] = []
    warmup_errors: list[str] = []
    for _ in range(max(0, warmup)):
        started = time.perf_counter()
        try:
            fn()
            warmup_ms.append((time.perf_counter() - started) * 1000.0)
        except Exception as exc:
            warmup_errors.append(_redact_error(exc))

    latencies_ms: list[float] = []
    errors: list[str] = []
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    for _ in range(max(1, samples)):
        started = time.perf_counter()
        try:
            payload = fn() or {}
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            latencies_ms.append(elapsed_ms)
            if isinstance(payload, Mapping):
                prompt = payload.get("prompt_tokens")
                completion = payload.get("completion_tokens")
                if isinstance(prompt, int) and not isinstance(prompt, bool):
                    prompt_tokens = prompt
                if isinstance(completion, int) and not isinstance(completion, bool):
                    completion_tokens = completion
        except Exception as exc:
            errors.append(_redact_error(exc))

    return {
        "latencies_ms": latencies_ms,
        "warmup_ms": warmup_ms,
        "warmup_errors": warmup_errors,
        "errors": errors,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


def _scenario_result(
    name: str,
    measured: Mapping[str, Any],
    *,
    budget_ms: float,
    conditions: Mapping[str, Any],
    simulated: bool,
) -> dict[str, Any]:
    latencies = list(measured.get("latencies_ms") or [])
    errors = list(measured.get("errors") or [])
    stats = _latency_stats(latencies)
    status = "PASS"
    if not latencies or errors:
        status = "ERROR"
    elif stats["p95_ms"] is not None and stats["p95_ms"] > budget_ms:
        status = "FAIL"
    return {
        "scenario": name,
        "status": status,
        "simulated": bool(simulated),
        "samples": len(latencies),
        "errors": len(errors),
        "error_samples": errors[:3],
        "p50_ms": stats["p50_ms"],
        "p95_ms": stats["p95_ms"],
        "mean_ms": stats["mean_ms"],
        "min_ms": stats["min_ms"],
        "max_ms": stats["max_ms"],
        "budget_ms": _round(budget_ms),
        "baseline_m6_ms": _round(M6_BASELINE_MS.get(name)),
        "prompt_tokens": measured.get("prompt_tokens"),
        "completion_tokens": measured.get("completion_tokens"),
        "warmup_ms": [_round(value) for value in measured.get("warmup_ms") or []],
        "warmup_errors": list(measured.get("warmup_errors") or [])[:3],
        "conditions": dict(conditions),
    }


def evaluate_gate(
    scenario_results: Mapping[str, Mapping[str, Any]],
    thresholds: Mapping[str, float],
    *,
    scenarios: Sequence[str] | None = None,
) -> dict[str, Any]:
    names = list(scenarios) if scenarios is not None else list(SCENARIOS)
    failures: list[dict[str, Any]] = []
    for name in names:
        result = scenario_results.get(name)
        if result is None:
            failures.append({"scenario": name, "reason": "missing_scenario"})
            continue
        if not result.get("samples") or result.get("errors"):
            failures.append(
                {
                    "scenario": name,
                    "reason": "errors_or_no_samples",
                    "samples": result.get("samples", 0),
                    "errors": result.get("errors", 0),
                    "error_samples": result.get("error_samples", []),
                }
            )
            continue
        limit = thresholds.get(name)
        p95 = result.get("p95_ms")
        if limit is not None and isinstance(p95, (int, float)) and p95 > limit:
            failures.append(
                {
                    "scenario": name,
                    "reason": "p95_over_budget",
                    "p95_ms": _round(p95),
                    "budget_ms": _round(limit),
                }
            )
    return {
        "status": "FAIL" if failures else "PASS",
        "failures": failures,
        "thresholds": {name: _round(thresholds.get(name)) for name in names},
        "evaluated_scenarios": names,
        "partial": set(names) != set(SCENARIOS),
    }


def _make_direct_runner(
    ollama_base: str, model: str
) -> tuple[Callable[[], dict[str, Any]], dict[str, Any], Callable[[], None] | None]:
    import requests

    url = ollama_base.rstrip("/") + "/api/generate"
    prompt = "Reply with only: ok"

    def run() -> dict[str, Any]:
        response = requests.post(
            url,
            json={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "options": {"num_gpu": 0},
            },
            timeout=_HTTP_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
        return {
            "prompt_tokens": data.get("prompt_eval_count"),
            "completion_tokens": data.get("eval_count"),
        }

    conditions = {
        "component": "ollama_http_generate",
        "endpoint": "/api/generate",
        "prompt": prompt,
        "num_gpu": 0,
        "warm_state": "warm_after_warmup",
    }
    return run, conditions, None


def _make_sse_runner(
    api_base: str, model: str
) -> tuple[Callable[[], dict[str, Any]], dict[str, Any], Callable[[], None] | None]:
    import requests

    url = api_base.rstrip("/") + "/v1/chat/completions"

    def run() -> dict[str, Any]:
        prompt_tokens = None
        completion_tokens = None
        with requests.post(
            url,
            json={
                "model": model,
                "messages": [{"role": "user", "content": "Reply with only: ok"}],
                "stream": True,
            },
            stream=True,
            timeout=_HTTP_TIMEOUT,
        ) as response:
            response.raise_for_status()
            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line or not raw_line.startswith("data:"):
                    continue
                chunk = raw_line[len("data:") :].strip()
                if not chunk or chunk == "[DONE]":
                    continue
                try:
                    payload = json.loads(chunk)
                except ValueError:
                    continue
                if not isinstance(payload, Mapping):
                    continue
                usage = payload.get("usage")
                if isinstance(usage, Mapping):
                    if isinstance(usage.get("prompt_tokens"), int):
                        prompt_tokens = usage["prompt_tokens"]
                    if isinstance(usage.get("completion_tokens"), int):
                        completion_tokens = usage["completion_tokens"]
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        }

    conditions = {
        "component": "openjarvis_api_sse",
        "endpoint": "/v1/chat/completions",
        "stream": True,
        "prompt": "Reply with only: ok",
        "warm_state": "warm_after_warmup",
    }
    return run, conditions, None


def _make_planner_tool_runner() -> tuple[
    Callable[[], dict[str, Any]], dict[str, Any], Callable[[], None] | None
]:
    from openjarvis.orchestration.planner import parse_plan
    from openjarvis.tools.calculator import CalculatorTool

    plan_text = json.dumps(
        {
            "steps": [
                {
                    "goal": "compute 6*7 with the calculator",
                    "agent": "jarvis",
                    "tool": "calculator",
                }
            ]
        }
    )
    calculator = CalculatorTool()

    def run() -> dict[str, Any]:
        plan = parse_plan(
            plan_text,
            goal="compute 6*7",
            available_agents=("jarvis",),
            available_tools=("calculator",),
        )
        if plan is None or len(plan.steps) != 1:
            raise RuntimeError("planner did not accept the calculator plan")
        result = calculator.execute(expression="6*7")
        if not result.success:
            raise RuntimeError(f"calculator failed: {result.content!r}")
        try:
            value = float(result.content)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"calculator returned non-numeric {result.content!r}"
            ) from exc
        if value != 42.0:
            raise RuntimeError(f"calculator returned {result.content!r}")
        return {"prompt_tokens": None, "completion_tokens": None}

    conditions = {
        "component": "planner_parse+calculator_tool",
        "model_invoked": False,
        "expression": "6*7",
    }
    return run, conditions, None


def _make_voice_runner() -> tuple[
    Callable[[], dict[str, Any]], dict[str, Any], Callable[[], None] | None
]:
    holder: dict[str, Any] = {"backend": None}

    def run() -> dict[str, Any]:
        if holder["backend"] is None:
            from openjarvis.speech._tts_discovery import get_tts_backend

            backend = get_tts_backend("kokoro")
            if backend is None:
                raise RuntimeError("no TTS backend available")
            holder["backend"] = backend
        result = holder["backend"].synthesize("Okay.", voice_id="bm_george")
        if not getattr(result, "audio", b""):
            raise RuntimeError("TTS returned empty audio")
        return {"prompt_tokens": None, "completion_tokens": None}

    def close() -> None:
        backend = holder.get("backend")
        closer = getattr(backend, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass

    conditions = {
        "component": "kokoro_tts_synthesize",
        "voice_id": "bm_george",
        "phrase": "Okay.",
    }
    return run, conditions, close


_FIXTURE_PAGE = (
    b"<!doctype html><html><head><title>OJ Perf Fixture</title></head>"
    b"<body><h1>Performance baseline</h1>"
    b"<p>Repeatable local benchmark page.</p></body></html>"
)


class _PerfFixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        if self.path.split("?")[0] not in ("/", "/index.html"):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(_FIXTURE_PAGE)))
        self.end_headers()
        self.wfile.write(_FIXTURE_PAGE)

    def log_message(self, *args: Any) -> None:
        return


def _make_browser_runner() -> tuple[
    Callable[[], dict[str, Any]], dict[str, Any], Callable[[], None] | None
]:
    """Drive real headless Chromium against a local fixture page.

    Uses Playwright directly rather than the ``browser_navigate`` tool so the
    SSRF guard (which intentionally blocks loopback targets) is never bypassed.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PerfFixtureHandler)
    thread = threading.Thread(
        target=server.serve_forever, name="oj-perf-fixture", daemon=True
    )
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/"
    holder: dict[str, Any] = {"playwright": None, "browser": None, "page": None}

    def run() -> dict[str, Any]:
        if holder["page"] is None:
            from playwright.sync_api import sync_playwright

            playwright = sync_playwright().start()
            browser = playwright.chromium.launch(headless=True)
            holder["playwright"] = playwright
            holder["browser"] = browser
            holder["page"] = browser.new_page()
        page = holder["page"]
        page.goto(base_url, wait_until="load", timeout=30000)
        if "Performance baseline" not in page.inner_text("body"):
            raise RuntimeError("browser fixture page did not render expected text")
        return {"prompt_tokens": None, "completion_tokens": None}

    def close() -> None:
        browser = holder.get("browser")
        closer = getattr(browser, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass
        holder["browser"] = None
        holder["page"] = None
        playwright = holder.get("playwright")
        stopper = getattr(playwright, "stop", None)
        if callable(stopper):
            try:
                stopper()
            except Exception:
                pass
        holder["playwright"] = None
        try:
            server.shutdown()
            server.server_close()
            thread.join(timeout=10)
        except Exception:
            pass

    conditions = {
        "component": "playwright_chromium_fixture",
        "fixture_url": "http://127.0.0.1:<ephemeral>/",
        "wait_for": "load",
        "measure": "page.goto+inner_text",
        "browser": "chromium_headless",
        "note": (
            "Playwright driven directly; "
            "the browser tool's SSRF guard is not bypassed"
        ),
    }
    return run, conditions, close


def _make_vision_runner() -> tuple[
    Callable[[], dict[str, Any]], dict[str, Any], Callable[[], None] | None
]:
    def run() -> dict[str, Any]:
        from openjarvis.vision.capture import capture_screen

        captured = capture_screen(include_ocr=True, include_windows=False, timeout=25.0)
        if captured.image.size_bytes <= 0:
            raise RuntimeError("screen capture returned no image bytes")
        if captured.metadata.get("simulated") is True:
            raise RuntimeError("screen capture unexpectedly reported simulated")
        return {"prompt_tokens": None, "completion_tokens": None}

    conditions = {
        "component": "vision_capture_screen",
        "include_ocr": True,
        "include_windows": False,
    }
    return run, conditions, None


def _live_runners(
    api_base: str, ollama_base: str, model: str
) -> dict[str, dict[str, Any]]:
    runners: dict[str, dict[str, Any]] = {}
    for name, factory in (
        ("direct", lambda: _make_direct_runner(ollama_base, model)),
        ("sse", lambda: _make_sse_runner(api_base, model)),
        ("planner_tool", _make_planner_tool_runner),
        ("voice_synthetic", _make_voice_runner),
        ("browser", _make_browser_runner),
        ("vision", _make_vision_runner),
    ):
        run, conditions, close = factory()
        runners[name] = {
            "fn": run,
            "conditions": conditions,
            "close": close,
            "simulated": False,
        }
    return runners


def _simulated_runners() -> dict[str, dict[str, Any]]:
    scale = {
        "direct": 4000,
        "sse": 8000,
        "planner_tool": 6000,
        "voice_synthetic": 10000,
        "browser": 7000,
        "vision": 9000,
    }
    runners: dict[str, dict[str, Any]] = {}
    for name in SCENARIOS:
        iterations = scale[name]

        def make_fn(count: int) -> Callable[[], dict[str, Any]]:
            def run() -> dict[str, Any]:
                total = 0
                for index in range(count):
                    total += index * index
                return {
                    "prompt_tokens": 8,
                    "completion_tokens": 4 if total >= 0 else 0,
                }

            return run

        runners[name] = {
            "fn": make_fn(iterations),
            "conditions": {
                "simulated": True,
                "note": (
                    "deterministic local workload; "
                    "no model/browser/OCR/TTS invoked"
                ),
            },
            "close": None,
            "simulated": True,
        }
    return runners


def load_thresholds(path: str | os.PathLike[str]) -> dict[str, float]:
    """Load a JSON threshold file (mapping or ``{"thresholds": {...}}``)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, Mapping) and isinstance(raw.get("thresholds"), Mapping):
        raw = raw["thresholds"]
    if not isinstance(raw, Mapping):
        raise ValueError("thresholds file must contain an object of scenario budgets")
    thresholds: dict[str, float] = {}
    for name in SCENARIOS:
        if name not in raw:
            continue
        value = raw[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"threshold for {name!r} must be a number")
        if value <= 0:
            raise ValueError(f"threshold for {name!r} must be positive")
        thresholds[name] = float(value)
    return thresholds


def run_benchmark(
    *,
    mode: str = "simulated",
    scenarios: Sequence[str] | None = None,
    samples: int = 5,
    warmup: int = 1,
    api_base: str = "http://127.0.0.1:8000",
    ollama_base: str = "http://127.0.0.1:11434",
    model: str = _DEFAULT_MODEL,
    thresholds: Mapping[str, float] | None = None,
    runner_specs: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run the selected scenarios and return a JSON-serializable report."""
    if mode not in ("live", "simulated"):
        raise ValueError("mode must be 'live' or 'simulated'")
    requested = list(scenarios) if scenarios else list(SCENARIOS)
    unknown = [name for name in requested if name not in SCENARIOS]
    if unknown:
        raise ValueError(f"unknown scenarios: {', '.join(unknown)}")
    if samples < 1 or samples > _MAX_SAMPLES:
        raise ValueError(f"samples must be between 1 and {_MAX_SAMPLES}")
    if warmup < 0:
        raise ValueError("warmup must be non-negative")

    budgets = dict(DEFAULT_THRESHOLDS_MS)
    if thresholds:
        budgets.update({name: float(value) for name, value in thresholds.items()})

    if runner_specs is not None:
        runner_map = dict(runner_specs)
    elif mode == "live":
        runner_map = _live_runners(api_base, ollama_base, model)
    else:
        runner_map = _simulated_runners()
    ps_before = probe_ollama_ps(ollama_base)
    conditions: dict[str, Any] = {
        "mode": mode,
        "model": model,
        "api_base": api_base,
        "ollama_base": ollama_base,
        "samples": samples,
        "warmup": warmup,
        "host": platform.node(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "ram": _ram_snapshot(),
        "config": _config_fingerprint(),
        "git": _git_info(),
        "ollama_ps_before": ps_before,
    }

    results: dict[str, dict[str, Any]] = {}
    for name in requested:
        spec = runner_map[name]
        try:
            measured = measure_callable(spec["fn"], samples=samples, warmup=warmup)
        finally:
            closer = spec.get("close")
            if callable(closer):
                closer()
        results[name] = _scenario_result(
            name,
            measured,
            budget_ms=budgets[name],
            conditions=spec.get("conditions") or {},
            simulated=bool(spec.get("simulated", mode == "simulated")),
        )

    ps_after = probe_ollama_ps(ollama_base)
    conditions["ollama_ps_after"] = ps_after
    gate = evaluate_gate(results, budgets, scenarios=requested)
    if gate["status"] == "PASS" and ps_after.get("models"):
        if ps_after.get("all_cpu_only") is False:
            gate["failures"].append(
                {
                    "scenario": "system",
                    "reason": "vram_offload_detected",
                    "size_vram": ps_after.get("size_vram"),
                    "models": ps_after.get("models", []),
                }
            )
            gate["status"] = "FAIL"

    return {
        "schema_version": SCHEMA_VERSION,
        "mission": MISSION_ID,
        "generated_at": _now_utc(),
        "mode": mode,
        "samples": samples,
        "warmup": warmup,
        "scenarios_order": requested,
        "conditions": conditions,
        "scenarios": results,
        "gate": gate,
    }


def render_markdown(result: Mapping[str, Any]) -> str:
    conditions = result.get("conditions") or {}
    config = conditions.get("config") or {}
    ps_after = conditions.get("ollama_ps_after") or {}
    lines = [
        "# OJ-P12-M01 — Performance Baseline & P95 Regression Gate",
        "",
        f"- Generated: `{result.get('generated_at')}`",
        f"- Mode: `{result.get('mode')}`",
        f"- Model: `{conditions.get('model')}`",
        f"- Samples: {result.get('samples')} (+{result.get('warmup')} warmup)",
        f"- Gate: **{(result.get('gate') or {}).get('status')}**",
        f"- Config SHA-256: `{config.get('sha256')}`",
        f"- Config mtime (UTC): `{config.get('mtime_utc')}`",
        f"- Git: `{((conditions.get('git') or {}).get('branch'))}` @ "
        f"`{((conditions.get('git') or {}).get('head'))}`",
        f"- RAM used/total (MB): `{(conditions.get('ram') or {}).get('used_mb')}` / "
        f"`{(conditions.get('ram') or {}).get('total_mb')}`",
        "",
        "| Scenario | Samples | Errors | P50 (ms) | P95 (ms) | Budget (ms) "
        "| M6 baseline (ms) | Status |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]

    def _cell(value: Any) -> str:
        if value is None:
            return "—"
        if isinstance(value, float):
            return f"{value:.1f}"
        return str(value)

    ordered = result.get("scenarios_order") or list(
        (result.get("scenarios") or {}).keys()
    )
    for name in ordered:
        item = (result.get("scenarios") or {}).get(name) or {}
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{name}`",
                    _cell(item.get("samples")),
                    _cell(item.get("errors")),
                    _cell(item.get("p50_ms")),
                    _cell(item.get("p95_ms")),
                    _cell(item.get("budget_ms")),
                    _cell(item.get("baseline_m6_ms")),
                    _cell(item.get("status")),
                ]
            )
            + " |"
        )

    lines.extend(["", "## Ollama `/api/ps` (after run)", ""])
    if ps_after.get("reachable"):
        models = ps_after.get("models") or []
        if models:
            for item in models:
                lines.append(
                    f"- `{item.get('name')}` — `size_vram={item.get('size_vram')}`"
                )
            lines.append(
                f"- all_cpu_only: `{ps_after.get('all_cpu_only')}`; "
                f"total size_vram: `{ps_after.get('size_vram')}`"
            )
        else:
            lines.append("- Ollama reachable; no model currently loaded.")
    else:
        lines.append(
            f"- Ollama unreachable: `{ps_after.get('error')}` (honest unknown)."
        )

    lines.extend(["", "## Scenario conditions", ""])
    for name, item in (result.get("scenarios") or {}).items():
        conditions_json = json.dumps(
            item.get("conditions") or {}, ensure_ascii=False
        )
        lines.append(f"- `{name}`: `{conditions_json}`")

    gate_info = result.get("gate") or {}
    failures = gate_info.get("failures") or []
    lines.extend(["", "## Gate result", ""])
    if gate_info.get("partial"):
        names = ", ".join(gate_info.get("evaluated_scenarios") or [])
        lines.append(f"Partial gate: {names} (not all six scenarios).")
    if not failures:
        lines.append(
            "PASS — all scenarios have samples, zero errors and P95 within budget."
        )
    else:
        for failure in failures:
            detail = {
                k: v
                for k, v in failure.items()
                if k not in ("scenario", "reason")
            }
            detail_json = json.dumps(detail, ensure_ascii=False)
            lines.append(
                f"- FAIL `{failure.get('scenario')}`: "
                f"`{failure.get('reason')}` `{detail_json}`"
            )
    lines.append("")
    return "\n".join(lines)


def write_artifacts(
    result: Mapping[str, Any],
    *,
    json_path: str | os.PathLike[str] | None = None,
    markdown_path: str | os.PathLike[str] | None = None,
) -> dict[str, str]:
    written: dict[str, str] = {}
    if json_path:
        path = Path(json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        written["json"] = str(path)
    if markdown_path:
        path = Path(markdown_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_markdown(result), encoding="utf-8")
        written["markdown"] = str(path)
    return written


__all__ = [
    "DEFAULT_THRESHOLDS_MS",
    "M6_BASELINE_MS",
    "MISSION_ID",
    "SCENARIO_NAMES",
    "SCHEMA_VERSION",
    "evaluate_gate",
    "load_thresholds",
    "measure_callable",
    "probe_ollama_ps",
    "render_markdown",
    "run_benchmark",
    "write_artifacts",
]

SCENARIO_NAMES = SCENARIOS
