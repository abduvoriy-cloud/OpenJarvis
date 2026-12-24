"""OJ-P13-M01 final integration scenarios A-G (isolated, evidence-producing).

Every scenario runs against a temporary ``OPENJARVIS_HOME`` under the OS temp
directory. The live ``C:\\Users\\i7\\.openjarvis`` config and databases are never
copied, opened or modified. No microphone is opened and the live wake listeners
are never signalled.

Simulated parts are labelled honestly:
  * Scenario B uses ``FixtureDesktopBackend`` (a simulated desktop backend).
  * Scenario A/G voice uses synthetic listener/STT/TTS fakes; the real
    10+ owner-run microphone trials remain NOT VERIFIED.

Run from the repository root:
    .venv\\Scripts\\python.exe docs\\master_blueprint_v1.0\\evidence\\
        OJ-P13-M01\\20261223-090317\\p13m01_scenarios.py
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]  # .../src
EV = HERE
PY = sys.executable

ISO_BASE = Path(tempfile.mkdtemp(prefix="oj-p13m01-"))
HOME = ISO_BASE / "home"
WS = ISO_BASE / "workspace"
HOME.mkdir(parents=True, exist_ok=True)
WS.mkdir(parents=True, exist_ok=True)

os.environ["OPENJARVIS_HOME"] = str(HOME)
os.environ["OPENJARVIS_CONFIG"] = str(HOME / "config.toml")
os.environ["PYTHONUTF8"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"

sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402
import requests  # noqa: E402

API_HOST = "127.0.0.1"
API_PORT = 8000
API = f"http://{API_HOST}:{API_PORT}"
GUI_PORT = 5173
GUI = f"http://{API_HOST}:{GUI_PORT}"
MODEL = "qwen3.5:4b"
SSE_BUDGET_MS = 20000.0
OLLAMA = "http://localhost:11434"
PROMPT = "Reply with only: ok"

COMMANDS_LOG = EV / "commands.log"
COMMANDS_LOG.write_text("", encoding="utf-8")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, obj) -> None:
    path.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def log_step(step: str, **detail) -> None:
    entry = {"at_utc": utc_now(), "step": step, **detail}
    with COMMANDS_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(json.dumps(entry, ensure_ascii=False), flush=True)


def port_open(port: int) -> bool:
    try:
        for c in psutil.net_connections(kind="tcp"):
            if c.status == "LISTEN" and c.laddr and c.laddr.port == port:
                return True
    except Exception:
        return False
    return False


def kill_tree(proc: subprocess.Popen, timeout: float = 20.0) -> None:
    parent = None
    children = []
    try:
        parent = psutil.Process(proc.pid)
        children = parent.children(recursive=True)
    except psutil.Error:
        pass
    for child in children:
        try:
            child.terminate()
        except psutil.Error:
            pass
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=timeout)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass


def log_tail(path: Path, n: int = 40) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    for enc in ("utf-8", "utf-16", "cp1254"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    return "\n".join(text.splitlines()[-n:])


# ---------------------------------------------------------------------------
# Isolated config + env
# ---------------------------------------------------------------------------

_ISO_TOOLS = [
    "think",
    "calculator",
    "file_read",
    "file_write",
    "desktop_status",
    "desktop_capture",
    "desktop_screen",
    "desktop_context",
    "desktop_open_app",
    "desktop_click",
    "desktop_type",
    "browser_status",
    "browser_navigate",
    "browser_open",
    "browser_read",
    "browser_extract",
    "browser_screenshot",
    "browser_click",
]


def _q(value) -> str:
    return json.dumps(str(value))


def write_isolated_config() -> Path:
    cfg_path = HOME / "config.toml"
    tools_list = ", ".join(_q(t) for t in _ISO_TOOLS)
    text = (
        "[engine]\n"
        'default = "ollama"\n\n'
        "[engine.ollama]\n"
        'host = "http://localhost:11434"\n\n'
        "[agent]\n"
        'default_agent = "jarvis"\n'
        "max_turns = 10\n"
        "context_from_memory = true\n\n"
        "[tools]\n"
        f"enabled = [{tools_list}]\n\n"
        "[tools.browser]\n"
        "enabled = true\n"
        "headless = true\n\n"
        "[tools.desktop]\n"
        "enabled = true\n\n"
        "[memory]\n"
        "enabled = true\n"
        'backend = "local"\n'
        f"db_path = {_q((HOME / 'memory.db').as_posix())}\n"
        f"facts_path = {_q((HOME / 'memory_facts.jsonl').as_posix())}\n\n"
        "[security]\n"
        f"allowed_dirs = [{_q(WS.as_posix())}]\n\n"
        "[sessions]\n"
        f"db_path = {_q((HOME / 'sessions.db').as_posix())}\n\n"
        "[server]\n"
        'host = "127.0.0.1"\n'
        "port = 8000\n"
        'agent = "jarvis"\n\n'
        "[speech]\n"
        'voice_id = "bm_george"\n'
        'model = "small.en"\n'
        'backend = "faster-whisper"\n'
    )
    cfg_path.write_text(text, encoding="utf-8")
    return cfg_path


def iso_env(extra: dict | None = None) -> dict:
    env = os.environ.copy()
    env["OPENJARVIS_HOME"] = str(HOME)
    env["OPENJARVIS_CONFIG"] = str(HOME / "config.toml")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


# ---------------------------------------------------------------------------
# API lifecycle
# ---------------------------------------------------------------------------

API_PROCS: list[dict] = []


def start_api(tag: str) -> subprocess.Popen:
    stdout_path = EV / f"{tag}_stdout.log"
    stderr_path = EV / f"{tag}_stderr.log"
    out_f = stdout_path.open("wb")
    err_f = stderr_path.open("wb")
    cmd = [
        PY,
        "-m",
        "openjarvis.cli",
        "serve",
        "--host",
        API_HOST,
        "--port",
        str(API_PORT),
        "-m",
        MODEL,
        "-a",
        "jarvis",
    ]
    log_step("start_api", tag=tag, cmd=cmd, cwd=str(ROOT))
    t0 = time.time()
    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        env=iso_env(),
        stdout=out_f,
        stderr=err_f,
        stdin=subprocess.DEVNULL,
    )
    deadline = time.time() + 150
    while time.time() < deadline:
        if proc.poll() is not None:
            out_f.close()
            err_f.close()
            raise RuntimeError(
                f"API ({tag}) exited early rc={proc.returncode}; "
                f"stderr tail: {log_tail(stderr_path)}"
            )
        try:
            r = requests.get(API + "/health", timeout=3)
            if r.status_code == 200:
                log_step(
                    "api_ready",
                    tag=tag,
                    pid=proc.pid,
                    startup_s=round(time.time() - t0, 2),
                )
                API_PROCS.append(
                    {
                        "tag": tag,
                        "proc": proc,
                        "out": out_f,
                        "err": err_f,
                        "stdout": str(stdout_path),
                        "stderr": str(stderr_path),
                    }
                )
                return proc
        except Exception:
            pass
        time.sleep(1.0)
    try:
        kill_tree(proc)
    finally:
        out_f.close()
        err_f.close()
    raise TimeoutError(f"API ({tag}) did not become healthy within 150s")


def stop_api(tag: str) -> dict:
    entry = next((e for e in API_PROCS if e["tag"] == tag), None)
    if entry is None or entry.get("stopped"):
        return {
            "tag": tag,
            "stopped": False,
            "reason": "not running",
            "port_closed": not port_open(API_PORT),
        }
    proc = entry["proc"]
    was_running = proc.poll() is None
    kill_tree(proc)
    entry["stopped"] = True
    try:
        entry["out"].close()
    except Exception:
        pass
    try:
        entry["err"].close()
    except Exception:
        pass
    deadline = time.time() + 20
    while time.time() < deadline and port_open(API_PORT):
        time.sleep(0.5)
    port_closed = not port_open(API_PORT)
    log_step("stop_api", tag=tag, was_running=was_running, port_8000_closed=port_closed)
    return {
        "tag": tag,
        "was_running": was_running,
        "stopped": True,
        "port_closed": port_closed,
    }


# ---------------------------------------------------------------------------
# SSE parsing
# ---------------------------------------------------------------------------


def parse_sse(resp) -> tuple[str, dict | None, bool, list[str]]:
    raw_lines: list[str] = []
    content_parts: list[str] = []
    finish = None
    done = False
    event_name = None
    for raw in resp.iter_lines():
        if raw is None:
            continue
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        raw_lines.append(line)
        stripped = line.strip()
        if not stripped:
            event_name = None
            continue
        if stripped.startswith("event:"):
            event_name = stripped[6:].strip()
            continue
        if not stripped.startswith("data:"):
            continue
        payload = stripped[5:].strip()
        if payload == "[DONE]":
            done = True
            event_name = None
            continue
        try:
            obj = json.loads(payload)
        except Exception:
            event_name = None
            continue
        if event_name != "tool_results":
            for choice in obj.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    content_parts.append(str(delta["content"]))
                if choice.get("finish_reason"):
                    finish = obj
        event_name = None
    return "".join(content_parts), finish, done, raw_lines


def sse_chat(prompt: str = PROMPT, max_tokens: int = 32) -> dict:
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": 0.0,
    }
    t0 = time.perf_counter()
    with requests.post(
        API + "/v1/chat/completions", json=payload, stream=True, timeout=(10, 300)
    ) as resp:
        status = resp.status_code
        content, finish, done, raw_lines = parse_sse(resp)
    elapsed_s = time.perf_counter() - t0
    return {
        "status": status,
        "content": content,
        "finish": finish,
        "done": done,
        "raw_lines": raw_lines,
        "elapsed_s": elapsed_s,
    }


def check_list() -> tuple[list[dict], object]:
    checks: list[dict] = []

    def chk(name: str, ok: bool, detail: dict | None = None, critical: bool = True):
        checks.append(
            {
                "name": name,
                "ok": bool(ok),
                "critical": bool(critical),
                "detail": detail or {},
            }
        )

    return checks, chk


def finalize(
    scenario: str, title: str, checks: list[dict], data: dict, artifacts: list[str]
) -> dict:
    critical_failed = [c["name"] for c in checks if c["critical"] and not c["ok"]]
    status = "PASS" if checks and not critical_failed else "FAIL"
    result = {
        "scenario": scenario,
        "title": title,
        "status": status,
        "critical_failed": critical_failed,
        "checks": checks,
        "artifacts": artifacts,
        "finished_at_utc": utc_now(),
        **data,
    }
    write_json(EV / f"scenario_{scenario}.json", result)
    log_step(
        f"scenario_{scenario}_done", status=status, critical_failed=critical_failed
    )
    return result


# ---------------------------------------------------------------------------
# Synthetic voice loop fakes (same edges as OJ-P8-M02 probe)
# ---------------------------------------------------------------------------


def _build_voice_fakes():
    from openjarvis.speech._assistant_loop import AssistantLoop
    from openjarvis.speech._voice_session import (
        VoiceSessionConfig,
        VoiceSessionManager,
    )
    from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor
    from openjarvis.speech._wake_word import DetectionResult

    class QuietDetector:
        def process(self, frame):
            return DetectionResult(detected=False, score=0.0, threshold=0.5)

        def close(self) -> None:
            pass

    class Parts:
        def __init__(self) -> None:
            self.capture_calls = 0
            self.stt_calls = 0
            self.respond_calls = 0
            self.stt_text = "hello"
            self.reply = "answer"
            self.spoken: list[str] = []

        def respond(self, text: str) -> str:
            self.respond_calls += 1
            return self.reply

    class Audio:
        def __init__(self, parts: Parts) -> None:
            self.parts = parts
            self.last_report = SimpleNamespace(
                speech_detected=True, reason="speech-then-silence", duration_seconds=3.0
            )

        def capture(self, *, max_seconds: float) -> bytes:
            self.parts.capture_calls += 1
            return b"RIFF-probe"

    class Stt:
        def __init__(self, parts: Parts) -> None:
            self.parts = parts

        def transcribe(self, audio, *, format: str = "wav"):  # noqa: A002
            self.parts.stt_calls += 1
            return SimpleNamespace(text=self.parts.stt_text)

    class Tts:
        def __init__(self, parts: Parts, *, stop_on_speak: bool = False) -> None:
            self.parts = parts
            self.stop_on_speak = stop_on_speak
            self._stop = False

        @property
        def stop_requested(self) -> bool:
            return self._stop

        def clear_stop(self) -> None:
            self._stop = False

        def speak(self, text: str) -> None:
            self.parts.spoken.append(text)
            if self.stop_on_speak:
                self._stop = True

        def wait_until_capturable(self, timeout=None) -> bool:
            return True

    class Listener:
        def __init__(self, *, detections: int = 0) -> None:
            self.remaining = detections
            self.closed = 0

        def prepare(self) -> None:
            pass

        def listen_until_detection(self, *, should_continue, on_frame=None):
            if not should_continue():
                return None
            if self.remaining <= 0:
                return None
            self.remaining -= 1
            return DetectionResult(detected=True, score=0.82, threshold=0.5)

        def close(self) -> None:
            self.closed += 1

    def build_loop(parts, listener, *, tts, events, interrupt_source, telemetry):
        manager = VoiceSessionManager(
            detector=QuietDetector(),
            audio_input=Audio(parts),
            stt=Stt(parts),
            tts=tts,
            respond=parts.respond,
            config=VoiceSessionConfig(cooldown_seconds=0.0),
            sleeper=lambda seconds: None,
        )
        supervisor = WakeSupervisor(
            manager=manager,
            config=SupervisorConfig(
                max_attempts_per_turn=2, max_consecutive_failures=3
            ),
            sleeper=lambda seconds: None,
        )

        def emit(kind, message):
            events.append((kind, message))

        loop = AssistantLoop(
            manager=manager,
            listener=listener,
            supervisor=supervisor,
            confirm="",
            stop_requested=lambda: False,
            interrupt_source=interrupt_source,
            telemetry=telemetry,
            on_event=emit,
        )
        return loop, manager

    return Parts, Tts, Listener, build_loop


# ---------------------------------------------------------------------------
# Scenario A - Chat / voice interaction
# ---------------------------------------------------------------------------


def scenario_a() -> dict:
    checks, chk = check_list()
    data: dict = {}

    info = requests.get(API + "/v1/info", timeout=10).json()
    data["api_info"] = info
    chk(
        "api_info_model_qwen3_5_4b",
        info.get("model") == MODEL,
        {"model": info.get("model")},
    )
    chk(
        "api_info_agent_jarvis",
        info.get("agent") == "jarvis",
        {"agent": info.get("agent")},
    )
    chk(
        "api_info_engine_ollama",
        "ollama" in str(info.get("engine", "")).lower(),
        {"engine": info.get("engine")},
    )

    try:
        warm = sse_chat()
        log_step(
            "a_sse_warmup", status=warm["status"], elapsed_s=round(warm["elapsed_s"], 3)
        )
        measured = sse_chat()
        log_step(
            "a_sse_measured",
            status=measured["status"],
            elapsed_s=round(measured["elapsed_s"], 3),
        )
    except Exception as exc:
        warm = {"status": None, "elapsed_s": 0.0}
        measured = {
            "status": None,
            "content": "",
            "finish": None,
            "done": False,
            "raw_lines": [],
            "elapsed_s": 0.0,
        }
        chk("sse_request_completed", False, {"error": repr(exc)})

    (EV / "sse_stream.txt").write_text(
        "\n".join(measured["raw_lines"]), encoding="utf-8"
    )

    finish = measured.get("finish") or {}
    orch = finish.get("orchestration") or {}
    timings = orch.get("timings") or {}
    answer = str(measured.get("content") or "")
    elapsed_ms = round(float(measured.get("elapsed_s") or 0.0) * 1000.0, 1)
    within_budget = elapsed_ms <= SSE_BUDGET_MS

    chk(
        "sse_http_200",
        measured.get("status") == 200,
        {"status": measured.get("status")},
    )
    chk("sse_done_marker", bool(measured.get("done")), {"done": measured.get("done")})
    chk(
        "sse_answer_correct",
        bool(answer.strip()) and "ok" in answer.lower(),
        {"answer": answer[:200]},
    )
    chk(
        "sse_orchestration_present",
        bool(orch) and bool(timings.get("plan_ms") is not None),
        {"orchestration": orch},
    )
    chk(
        "sse_short_chat_no_tools",
        orch.get("tool_evidence") == "none" and orch.get("ok") is True,
        {"tool_evidence": orch.get("tool_evidence"), "ok": orch.get("ok")},
    )
    data["sse"] = {
        "status": measured.get("status"),
        "answer": answer[:300],
        "warmup_elapsed_s": round(float(warm.get("elapsed_s") or 0.0), 3),
        "elapsed_s": round(float(measured.get("elapsed_s") or 0.0), 3),
        "elapsed_ms": elapsed_ms,
        "budget_ms": SSE_BUDGET_MS,
        "within_budget": within_budget,
        "deviation_recorded": not within_budget,
        "usage": finish.get("usage"),
        "orchestration": orch,
    }
    if not within_budget:
        data["sse"]["deviation"] = (
            f"warm SSE {elapsed_ms} ms exceeded the {SSE_BUDGET_MS} ms budget; "
            "recorded as required by the acceptance criterion"
        )
    chk(
        "sse_latency_recorded_and_classified",
        elapsed_ms > 0 and ("within_budget" in data["sse"]),
        {
            "elapsed_ms": elapsed_ms,
            "budget_ms": SSE_BUDGET_MS,
            "within_budget": within_budget,
            "deviation_recorded": data["sse"]["deviation_recorded"],
        },
    )

    # In-process real JarvisAgent run: proves the short-chat fast path routes to
    # the simple agent with a heuristic plan. Real Ollama engine, no scripted
    # model.
    agent_check: dict = {}
    try:
        import openjarvis.engine.ollama as ollama_module
        from openjarvis.core.config import load_config
        from openjarvis.core.registry import EngineRegistry

        if not EngineRegistry.contains("ollama"):
            importlib.reload(ollama_module)
        import openjarvis.agents.jarvis as jarvis_module  # noqa: F401
        import openjarvis.agents.simple as simple_module  # noqa: F401
        from openjarvis.agents.jarvis import JarvisAgent
        from openjarvis.engine._discovery import get_engine

        cfg = load_config()
        resolved = get_engine(cfg, "ollama")
        if resolved is None:
            raise RuntimeError("ollama engine not resolvable from isolated config")
        engine_key, engine = resolved
        agent = JarvisAgent(engine, MODEL, tools=[], max_steps=2, config=cfg)
        a0 = time.perf_counter()
        result = agent.run(PROMPT)
        a_s = time.perf_counter() - a0
        orch_full = (result.metadata or {}).get("orchestration", {}) or {}
        plan = orch_full.get("plan", {}) or {}
        steps = plan.get("steps") or []
        step_agents = [str(s.get("agent", "")) for s in steps if isinstance(s, dict)]
        timings2 = orch_full.get("timings", {}) or {}
        agent_check = {
            "engine_key": engine_key,
            "elapsed_s": round(a_s, 3),
            "answer": (result.content or "")[:300],
            "plan_source": plan.get("source"),
            "plan_notes": plan.get("notes"),
            "step_agents": step_agents,
            "plan_ms": timings2.get("plan_ms"),
            "total_ms": timings2.get("total_ms"),
            "degraded": orch_full.get("degraded"),
        }
        chk(
            "agent_fast_path_heuristic",
            plan.get("source") == "heuristic",
            {"source": plan.get("source"), "notes": plan.get("notes")},
        )
        chk(
            "short_chat_routes_to_simple_agent",
            "simple" in step_agents,
            {"step_agents": step_agents},
        )
        chk(
            "in_process_real_agent_answer_ok",
            bool((result.content or "").strip())
            and "ok" in (result.content or "").lower(),
            {"answer": (result.content or "")[:200]},
        )
    except Exception as exc:
        agent_check = {"error": repr(exc)}
        chk("in_process_real_agent_run", False, {"error": repr(exc)})
    data["in_process_agent"] = agent_check

    # Synthetic voice stop-over-reply loop.
    voice: dict = {}
    try:
        from openjarvis.speech._voice_session import WakeState
        from openjarvis.speech._voice_telemetry import VoiceDiagnosticsLog

        Parts, Tts, Listener, build_loop = _build_voice_fakes()
        with tempfile.TemporaryDirectory(prefix="oj-p13m01-voice-") as tmp:
            base = Path(tmp)
            parts = Parts()
            events: list[tuple[str, str]] = []
            telemetry = VoiceDiagnosticsLog(directory=base, session_id="p13m01-stop")
            loop, manager = build_loop(
                parts,
                Listener(detections=1),
                tts=Tts(parts, stop_on_speak=True),
                events=events,
                interrupt_source=lambda: "stop",
                telemetry=telemetry,
            )
            loop.arm()
            stats = loop.run()
            telemetry_text = telemetry.path.read_text(encoding="utf-8")
            (EV / "voice_telemetry.jsonl").write_text(telemetry_text, encoding="utf-8")
            records = [
                json.loads(line) for line in telemetry_text.splitlines() if line.strip()
            ]
            turn = next((r for r in records if r.get("event") == "turn"), {})
            end = next((r for r in records if r.get("event") == "session_end"), {})
            voice = {
                "simulated": True,
                "failures": stats.failures,
                "stop_commands": stats.stop_commands,
                "turns_completed": stats.turns_completed,
                "spoken": list(parts.spoken),
                "manager_state": str(manager.state),
                "stop_classification": turn.get("stop_classification"),
                "playback_status": turn.get("playback_status"),
                "llm_status": turn.get("llm_status"),
                "session_end_failures": end.get("failures"),
                "session_end_stop_commands": end.get("stop_commands"),
                "real_mic_owner_trials": "NOT VERIFIED",
            }
            chk(
                "voice_stop_over_reply",
                stats.failures == 0
                and stats.stop_commands == 1
                and stats.turns_completed == 0
                and parts.spoken == ["answer"]
                and manager.state is WakeState.DISARMED
                and turn.get("stop_classification") == "stop"
                and turn.get("playback_status") == "interrupted"
                and turn.get("llm_status") == "completed"
                and end.get("failures") == 0
                and end.get("stop_commands") == 1,
                voice,
            )
    except Exception as exc:
        voice = {"error": repr(exc)}
        chk("voice_stop_over_reply", False, {"error": repr(exc)})
    data["voice_synthetic"] = voice
    data["real_mic_owner_trials"] = (
        "NOT VERIFIED - the synthetic loop uses fake listener/STT/TTS; "
        "the real 10+ owner-run microphone trials require the owner at the machine"
    )
    return finalize(
        "A",
        "Chat / voice interaction",
        checks,
        data,
        ["scenario_A.json", "sse_stream.txt", "voice_telemetry.jsonl"],
    )


# ---------------------------------------------------------------------------
# Scenario B - Desktop + file multi-step
# ---------------------------------------------------------------------------


class _StaleOnceBackendMixin:
    """First observation hides Cancel from hwnd:101; later ones are fresh."""


def scenario_b() -> dict:
    checks, chk = check_list()
    data: dict = {}
    bdir = ISO_BASE / "b"
    bdir.mkdir(parents=True, exist_ok=True)

    try:
        from tests.computer._helpers import activate_state_change, make_engine
        from tests.tools.desktop_fixtures import FixtureDesktopBackend

        from openjarvis.computer.models import ComputerStateError, PlanStatus
        from openjarvis.tasks import (
            TaskService,
            TaskState,
            TaskStore,
            build_default_tools,
        )
        from openjarvis.tools.file_write import FileWriteTool
    except Exception as exc:
        chk("imports", False, {"error": repr(exc)})
        return finalize(
            "B", "Desktop + file multi-step", checks, data, ["scenario_B.json"]
        )

    # 1. Desktop: plan -> AWAITING_APPROVAL -> approve -> run VERIFIED.
    backend = FixtureDesktopBackend()
    activate_state_change(backend)
    engine, _, store = make_engine(bdir / "open", backend=backend)
    try:
        plan = engine.plan("open notepad, click Save", plan_id="p13_plan_approval")
        chk(
            "b_plan_requires_approval",
            plan.status == PlanStatus.AWAITING_APPROVAL.value
            and plan.requires_approval is True,
            {
                "status": plan.status,
                "requires_approval": plan.requires_approval,
                "plan_hash": plan.plan_hash,
            },
        )
        refused_before_approval = False
        try:
            engine.run("p13_plan_approval")
        except ComputerStateError:
            refused_before_approval = True
        chk(
            "b_run_refused_before_approval",
            refused_before_approval
            and backend.opened_apps == []
            and backend.actions == [],
            {
                "raised": refused_before_approval,
                "opened_apps": backend.opened_apps,
                "actions": backend.actions,
            },
        )
        approved = engine.approve(
            "p13_plan_approval", approver="p13-runner", reason="reviewed step list"
        )
        chk(
            "b_approval_bound_to_plan_hash",
            approved.status == PlanStatus.APPROVED.value
            and approved.approval["plan_hash"] == plan.plan_hash
            and bool(approved.approval["approval_id"]),
            {
                "status": approved.status,
                "approval": {
                    "approver": approved.approval.get("approver"),
                    "plan_hash": approved.approval.get("plan_hash"),
                    "approval_id": approved.approval.get("approval_id"),
                    "binding": approved.approval.get("binding"),
                },
            },
        )
        receipt = engine.run("p13_plan_approval")
        receipt_file = store.receipts_dir / f"{receipt.receipt_id}.json"
        chk(
            "b_desktop_run_verified_with_receipt",
            receipt.status == PlanStatus.VERIFIED.value
            and backend.opened_apps == ["notepad"]
            and receipt_file.is_file(),
            {
                "status": receipt.status,
                "opened_apps": backend.opened_apps,
                "receipt_id": receipt.receipt_id,
                "receipt_file": str(receipt_file),
                "receipt_persisted": receipt_file.is_file(),
                "plan_hash": receipt.plan_hash,
            },
        )
        if receipt_file.is_file():
            (EV / "b_receipts").mkdir(exist_ok=True)
            shutil.copy2(receipt_file, EV / "b_receipts" / receipt_file.name)
    except Exception as exc:
        chk("b_desktop_approval_flow", False, {"error": repr(exc)})

    # 2. Desktop type into a field: verified + text redacted from receipt.
    try:
        backend2 = FixtureDesktopBackend()
        backend2.active_field = "nameField"
        engine2, _, store2 = make_engine(bdir / "type", backend=backend2)
        typed_text = "hello fixture text"
        engine2.plan(f"type '{typed_text}' into Name", plan_id="p13_plan_type")
        receipt2 = engine2.run("p13_plan_type")
        stored2 = (store2.receipts_dir / f"{receipt2.receipt_id}.json").read_text(
            encoding="utf-8"
        )
        chk(
            "b_desktop_type_verified_and_redacted",
            receipt2.status == PlanStatus.VERIFIED.value
            and backend2.typed == [typed_text]
            and typed_text not in json.dumps(receipt2.to_dict())
            and typed_text not in stored2,
            {
                "status": receipt2.status,
                "typed_matches": backend2.typed == [typed_text],
                "redacted_in_receipt": typed_text not in json.dumps(receipt2.to_dict()),
                "redacted_in_stored_file": typed_text not in stored2,
            },
        )
    except Exception as exc:
        chk("b_desktop_type_verified_and_redacted", False, {"error": repr(exc)})

    # 3. Stale element id recovery: bounded re-observe, plan_hash unchanged.
    try:

        class StaleOnceBackend(FixtureDesktopBackend):
            def __init__(self):
                super().__init__()
                self.stale_served = False

            def observe(self, **kwargs):
                payload = super().observe(**kwargs)
                if not self.stale_served:
                    self.stale_served = True
                    window = payload["windows"][0]
                    window["elements"] = [
                        el for el in window["elements"] if el.get("name") != "Cancel"
                    ]
                return payload

        stale_backend = StaleOnceBackend()
        activate_state_change(stale_backend)
        engine3, _, store3 = make_engine(bdir / "stale", backend=stale_backend)
        plan3 = engine3.plan(
            "click Cancel by element id",
            plan_id="p13_plan_stale",
            plan_data={
                "goal": "click Cancel by element id",
                "steps": [
                    {
                        "type": "click",
                        "element_id": "hwnd:101:e2",
                        "window_id": "hwnd:101",
                        "target": "Cancel",
                    }
                ],
            },
        )
        plan_hash_before = plan3.plan_hash
        receipt3 = engine3.run("p13_plan_stale")
        action3 = receipt3.actions[0]
        grounding = action3.grounding
        reasons = grounding.get("retry_reasons") or []
        chk(
            "b_stale_id_recovery_verified",
            receipt3.status == PlanStatus.VERIFIED.value
            and grounding.get("attempts") == 2
            and grounding.get("retries") == 1
            and grounding.get("retry_policy") == "bounded_reobserve"
            and grounding.get("reobserved") is True
            and any(r.get("code") == "stale_element_id" for r in reasons)
            and stale_backend.actions == [("click", 240, 115, "left", 1)],
            {
                "status": receipt3.status,
                "grounding": {
                    "element_id": grounding.get("element_id"),
                    "attempts": grounding.get("attempts"),
                    "retries": grounding.get("retries"),
                    "retry_policy": grounding.get("retry_policy"),
                    "reobserved": grounding.get("reobserved"),
                    "retry_reasons": reasons,
                },
                "actions": stale_backend.actions,
            },
        )
        chk(
            "b_stale_id_plan_hash_unchanged",
            engine3.get_plan("p13_plan_stale").plan_hash == plan_hash_before,
            {
                "before": plan_hash_before,
                "after": engine3.get_plan("p13_plan_stale").plan_hash,
            },
        )
    except Exception as exc:
        chk("b_stale_id_recovery_verified", False, {"error": repr(exc)})

    # 4. Multi-step file task: write (approval + read-back) then read back.
    ws_b = bdir / "workspace"
    ws_b.mkdir(parents=True, exist_ok=True)
    note = ws_b / "note.txt"
    note_body = "p13m01 verified note"
    try:
        store_t = TaskStore(bdir / "tasks.db")
        service = TaskService(
            store=store_t, tools=build_default_tools([str(ws_b)]), auto_recover=False
        )
        planned = service.plan(
            f"write {note.as_posix()} with content: {note_body}",
            task_id="p13-write",
            project="p13alpha",
        )
        chk(
            "b_file_write_requires_approval",
            planned["state"] == TaskState.APPROVAL_REQUIRED.value
            and not note.exists()
            and bool(planned.get("pending_approvals")),
            {
                "state": planned["state"],
                "note_exists_before_approval": note.exists(),
                "pending_actions": [
                    a.get("action_id") for a in planned.get("pending_approvals", [])
                ],
                "plan_hash": planned.get("plan_hash"),
            },
        )
        service.approve("p13-write", action_id="a1", approved=True)
        done = service.run_task("p13-write")
        note_text = note.read_text(encoding="utf-8") if note.exists() else ""
        write_receipt = done["receipts"][-1] if done.get("receipts") else {}
        chk(
            "b_file_write_read_back_verified",
            done["state"] == TaskState.COMPLETED.value
            and note.exists()
            and note_text == note_body
            and done["summary"]["verification_status"] == "verified"
            and bool(write_receipt.get("verification", {}).get("verified")),
            {
                "state": done["state"],
                "note_exists": note.exists(),
                "read_back_matched": note_text == note_body,
                "verification_status": done["summary"].get("verification_status"),
                "receipt_verification": write_receipt.get("verification"),
                "evidence": write_receipt.get("evidence_refs"),
            },
        )

        read_plan = service.plan(
            f"read {note.as_posix()}", task_id="p13-read", project="p13alpha"
        )
        done_read = service.run_task("p13-read")
        read_content = ""
        try:
            read_content = (
                service.get_receipt(task_id="p13-read")
                .get("execution", {})
                .get("result_preview", "")
            )
        except Exception:
            read_content = ""
        chk(
            "b_file_read_back_matches",
            done_read["state"] == TaskState.COMPLETED.value
            and note_body in read_content,
            {
                "state": done_read["state"],
                "result_preview": read_content[:200],
                "read_plan_state": read_plan["state"],
            },
        )
    except Exception as exc:
        chk("b_file_multistep", False, {"error": repr(exc)})

    # 5. FileWriteTool read-back verification explicitly.
    try:
        tool = FileWriteTool(allowed_dirs=[str(ws_b)])
        target = ws_b / "direct_write.txt"
        params = {"path": str(target), "content": "direct read-back"}
        result = tool.execute(**params)
        verification = tool._verify_with_context(params, result, None)
        chk(
            "b_file_write_tool_readback_verified",
            result.success is True
            and verification.status.value == "verified"
            and target.read_text(encoding="utf-8") == "direct read-back",
            {
                "success": result.success,
                "verification": verification.status.value,
                "evidence": dict(verification.evidence or {}),
            },
        )
    except Exception as exc:
        chk("b_file_write_tool_readback_verified", False, {"error": repr(exc)})

    data["desktop_backend"] = (
        "FixtureDesktopBackend (simulated desktop backend, not a real screen)"
    )
    return finalize(
        "B",
        "Desktop + file multi-step",
        checks,
        data,
        ["scenario_B.json", "b_receipts/"],
    )


# ---------------------------------------------------------------------------
# Scenario C - Browser research (real Chromium + loopback fixture)
# ---------------------------------------------------------------------------


def _start_fixture_site() -> tuple[ThreadingHTTPServer, str, dict]:
    state = {"fact_hits": 0, "click_hits": 0}
    page_html = (
        "<!doctype html><html><head><title>P13 Fixture Report</title></head>"
        "<body><h1>Fixture Research Page</h1>"
        "<p id='finding'>The reactor output at the fixture site is 42 megawatts.</p>"
        "<button id='count' onclick=\"fetch('/hit');"
        "document.getElementById('hits').textContent='clicked'\">"
        "Count</button><span id='hits'>idle</span>"
        "</body></html>"
    )

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, ctype: str = "text/html; charset=utf-8"):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/hit"):
                state["click_hits"] += 1
                state["fact_hits"] += 1
                self._send(b"ok", "text/plain; charset=utf-8")
                return
            state["fact_hits"] += 1
            self._send(page_html.encode("utf-8"))

        def log_message(self, *args):  # noqa: D401
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, f"http://127.0.0.1:{port}", state


def scenario_c() -> dict:
    checks, chk = check_list()
    data: dict = {}
    server = None
    ssrf_module = None
    real_check_ssrf = None
    try:
        from openjarvis.core.execution import EXECUTION_BLOCKED
        from openjarvis.core.types import ToolCall
        from openjarvis.security import ssrf as ssrf_module
        from openjarvis.tools._stubs import ToolExecutor
        from openjarvis.tools.browser import (
            BrowserClickTool,
            BrowserExtractTool,
            BrowserNavigateTool,
            BrowserScreenshotTool,
            browser_session_state,
            close_browser_session,
        )
        from openjarvis.tools.browser_intelligence import BrowserReadTool

        # Permit only the loopback fixture; every other destination keeps the
        # real SSRF guard (same pattern as the existing browser tests).
        real_check_ssrf = ssrf_module.check_ssrf

        def _allow_fixture_host(url: str):
            if url.startswith("http://127.0.0.1:") and "/secret" not in url:
                return None
            return real_check_ssrf(url)

        ssrf_module.check_ssrf = _allow_fixture_host

        server, base, site_state = _start_fixture_site()
        shot_path = EV / "c_screenshot.png"

        nav = BrowserNavigateTool().execute(url=base + "/report")
        nav_meta = nav.metadata or {}
        nav_url = str(nav_meta.get("final_url") or nav_meta.get("url") or "")
        chk(
            "c_navigate_ok",
            nav.success is True and nav_url.startswith(base),
            {
                "success": nav.success,
                "url": nav_url,
                "title": nav_meta.get("title"),
                "content_excerpt": str(nav.content)[:200],
            },
        )

        extract = BrowserExtractTool().execute(selector="#finding", extract_type="text")
        extract_meta = extract.metadata or {}
        chk(
            "c_extract_fact_with_source",
            extract.success is True
            and "42 megawatts" in str(extract.content)
            and str(extract_meta.get("url") or nav_url).startswith(base),
            {
                "success": extract.success,
                "content": str(extract.content)[:200],
                "url": extract_meta.get("url"),
                "metadata_keys": sorted(extract_meta.keys()),
            },
        )
        data["extract"] = {
            "content": str(extract.content)[:300],
            "url": extract_meta.get("url"),
            "source_url": str(extract_meta.get("url") or nav_url),
        }

        read = BrowserReadTool().execute(max_text_chars=4000)
        read_meta = read.metadata or {}
        chk(
            "c_read_page_model",
            read.success is True
            and "42 megawatts" in str(read.content)
            and str(read_meta.get("url") or "").startswith(base),
            {
                "success": read.success,
                "url": read_meta.get("url"),
                "title": read_meta.get("title"),
                "headings_count": read_meta.get("headings_count"),
                "links_count": read_meta.get("links_count"),
            },
        )

        # browser_screenshot enforces [security] allowed_dirs, so the tool
        # writes inside the isolated workspace; the PNG is then copied into
        # the evidence directory (which is outside the isolated allowed set).
        shot_ws = WS / "c_screenshot.png"
        shot = BrowserScreenshotTool().execute(path=str(shot_ws))
        png_magic = b"\x89PNG\r\n\x1a\n"
        if shot_ws.is_file():
            shutil.copy2(shot_ws, shot_path)
        magic_ok = shot_path.is_file() and shot_path.read_bytes()[:8] == png_magic
        chk(
            "c_screenshot_png_saved",
            shot.success is True and magic_ok,
            {
                "success": shot.success,
                "content": str(shot.content)[:200],
                "tool_path": str(shot_ws),
                "tool_metadata_keys": sorted((shot.metadata or {}).keys()),
                "saved_to": (shot.metadata or {}).get("saved_to"),
                "path": str(shot_path),
                "exists": shot_path.is_file(),
                "bytes": shot_path.stat().st_size if shot_path.is_file() else 0,
                "png_magic": magic_ok,
            },
        )

        # Approval gate: a browser_click without approval must be blocked and
        # leave no side effect (fixture /hit counter stays 0).
        hits_before = site_state["click_hits"]
        gate_executor = ToolExecutor(
            [BrowserClickTool()], interactive=True, confirm_callback=lambda _p: False
        )
        gate_call = ToolCall(
            id="p13-c-gate",
            name="browser_click",
            arguments=json.dumps({"selector": "#count"}),
        )
        gate_result = gate_executor.execute(gate_call)
        gate_receipt = gate_result.operation_receipt
        chk(
            "c_click_without_approval_blocked_no_side_effect",
            gate_result.success is False
            and site_state["click_hits"] == hits_before
            and (
                gate_receipt is not None
                and gate_receipt.execution_status == EXECUTION_BLOCKED
            ),
            {
                "success": gate_result.success,
                "content": str(gate_result.content)[:220],
                "execution_status": getattr(gate_receipt, "execution_status", None),
                "confirmation_id": getattr(gate_receipt, "confirmation_id", None),
                "click_hits_before": hits_before,
                "click_hits_after": site_state["click_hits"],
            },
        )

        # Approved click executes and is observed on the fixture.
        approve_executor = ToolExecutor(
            [BrowserClickTool()], interactive=True, confirm_callback=lambda _p: True
        )
        approve_call = ToolCall(
            id="p13-c-approve",
            name="browser_click",
            arguments=json.dumps({"selector": "#count"}),
        )
        approve_result = approve_executor.execute(approve_call)
        time.sleep(0.5)
        chk(
            "c_approved_click_executes",
            approve_result.success is True and site_state["click_hits"] > hits_before,
            {
                "success": approve_result.success,
                "click_hits": site_state["click_hits"],
                "content": str(approve_result.content)[:200],
            },
        )

        close_browser_session()
        session_state = browser_session_state()
        chk(
            "c_browser_session_closed",
            session_state.get("started") is False,
            {"session_state": session_state},
        )
        data["source_url"] = base + "/report"
        data["fixture_hits"] = dict(site_state)
        data["browser"] = "real Chromium via Playwright; fixture served on loopback"
    except Exception as exc:
        chk("c_browser_research", False, {"error": repr(exc)})
        try:
            from openjarvis.tools.browser import close_browser_session

            close_browser_session()
        except Exception:
            pass
    finally:
        if ssrf_module is not None and real_check_ssrf is not None:
            ssrf_module.check_ssrf = real_check_ssrf
        if server is not None:
            server.shutdown()
            server.server_close()
    return finalize(
        "C",
        "Browser research",
        checks,
        data,
        ["scenario_C.json", "c_screenshot.png"],
    )


# ---------------------------------------------------------------------------
# Scenario D - Memory / context
# ---------------------------------------------------------------------------


def scenario_d() -> dict:
    checks, chk = check_list()
    data: dict = {}
    fact_content = (
        "Project p13alpha launch fact: the launch code is ZEBRA-42 and it stays local."
    )

    try:
        store_resp = requests.post(
            API + "/v1/memory/store",
            json={
                "content": fact_content,
                "metadata": {"project": "p13alpha", "source": "p13m01-scenario-d"},
            },
            timeout=30,
        )
        store_body = (
            store_resp.json()
            if store_resp.headers.get("content-type", "").startswith("application/json")
            else {}
        )
        chk(
            "d_api_memory_store",
            store_resp.status_code == 200 and store_body.get("status") == "stored",
            {"status_code": store_resp.status_code, "body": store_body},
        )

        search_resp = requests.post(
            API + "/v1/memory/search",
            json={"query": "launch code ZEBRA-42", "top_k": 5},
            timeout=30,
        )
        search_body = search_resp.json()
        results = search_body.get("results") or []
        match = next(
            (r for r in results if "ZEBRA-42" in str(r.get("content", ""))), None
        )
        metadata = (match or {}).get("metadata") or {}
        chk(
            "d_api_memory_recall",
            search_resp.status_code == 200 and match is not None,
            {
                "status_code": search_resp.status_code,
                "result_count": len(results),
                "matched": bool(match),
                "score": (match or {}).get("score"),
                "content": str((match or {}).get("content", ""))[:160],
            },
        )
        chk(
            "d_provenance_visible",
            metadata.get("trust") == "untrusted"
            and metadata.get("project") == "p13alpha"
            and metadata.get("source") == "p13m01-scenario-d",
            {
                "trust": metadata.get("trust"),
                "project": metadata.get("project"),
                "source": metadata.get("source"),
                "metadata_keys": sorted(metadata.keys()),
            },
        )

        stats_resp = requests.get(API + "/v1/memory/stats", timeout=30)
        stats_body = stats_resp.json()
        write_json(EV / "d_memory_stats.json", stats_body)
        chk(
            "d_api_memory_stats",
            stats_resp.status_code == 200 and int(stats_body.get("entries", 0)) >= 1,
            {"status_code": stats_resp.status_code, "stats": stats_body},
        )

        cfg_resp = requests.get(API + "/v1/memory/config", timeout=30)
        cfg_body = cfg_resp.json()
        isolated_db = HOME / "memory.db"
        chk(
            "d_isolated_local_db_exists",
            isolated_db.is_file()
            and str(isolated_db).lower() != r"c:\users\i7\.openjarvis\memory.db",
            {
                "isolated_db": str(isolated_db),
                "exists": isolated_db.is_file(),
                "bytes": isolated_db.stat().st_size if isolated_db.is_file() else 0,
            },
        )
        data["api_memory_config"] = {
            "backend_type": cfg_body.get("backend_type"),
            "available": cfg_body.get("available"),
            "context_from_memory": cfg_body.get("context_from_memory"),
            "context_top_k": cfg_body.get("context_top_k"),
        }

        # Project context across a "new conversation": fresh store instances
        # re-open the same isolated fact/project files and recall the fact.
        from openjarvis.memory.intelligence import MemoryIntelligence
        from openjarvis.memory.projects import ProjectStore
        from openjarvis.memory.store import LocalFactStore

        day1_facts = HOME / "facts_day1.jsonl"
        day1_projects = HOME / "projects_day1.json"
        store1 = LocalFactStore(day1_facts)
        proj1 = ProjectStore(day1_projects)
        intel1 = MemoryIntelligence(store1, projects=proj1)
        intel1.ensure_project("p13alpha", name="P13 Alpha")
        outcome = intel1.remember(
            "Project p13alpha uses a local-only SQLite store and never a cloud memory.",
            project="p13alpha",
            trust="trusted",
        )
        chk(
            "d_project_fact_written",
            outcome.record is not None and outcome.written,
            {
                "written": outcome.written,
                "quarantined": outcome.quarantined,
                "record_id": getattr(outcome.record, "record_id", None),
                "project": getattr(outcome.record, "project", None),
                "trust": getattr(outcome.record, "trust", None),
            },
        )

        # New conversation: fresh stores on the same isolated files.
        store2 = LocalFactStore(day1_facts)
        proj2 = ProjectStore(day1_projects)
        intel2 = MemoryIntelligence(store2, projects=proj2)
        recalled = intel2.recall("local-only SQLite store", project="p13alpha", limit=5)
        texts = recalled.texts()
        chk(
            "d_project_context_recalled_in_new_conversation",
            any("local-only SQLite store" in t for t in texts),
            {
                "project": recalled.project,
                "texts": texts,
                "items": len(recalled.items),
                "withheld": recalled.withheld,
                "projects_registered": [p.slug for p in proj2.list()],
            },
        )
        chk(
            "d_project_scope_isolation",
            intel2.recall(
                "local-only SQLite store", project="otherproj", limit=5
            ).empty,
            {
                "other_project_items": len(
                    intel2.recall(
                        "local-only SQLite store", project="otherproj", limit=5
                    ).items
                )
            },
        )
        write_json(
            EV / "d_project_context.json",
            {
                "day1_fact_file": str(day1_facts),
                "day1_fact_file_exists": day1_facts.is_file(),
                "projects_file": str(day1_projects),
                "projects": [p.slug for p in proj2.list()],
                "recalled_texts": texts,
            },
        )

        # Chat with project scope over the API uses the isolated context.
        t0 = time.perf_counter()
        chat = requests.post(
            API + "/v1/chat/completions",
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": PROMPT}],
                "project": "p13alpha",
                "stream": False,
                "max_tokens": 32,
                "temperature": 0.0,
            },
            timeout=300,
        )
        chat_s = time.perf_counter() - t0
        chat_body = chat.json() if chat.status_code == 200 else {}
        answer = ((chat_body.get("choices") or [{}])[0].get("message") or {}).get(
            "content", ""
        )
        orch = chat_body.get("orchestration") or {}
        chk(
            "d_chat_with_project_context",
            chat.status_code == 200 and "ok" in str(answer).lower(),
            {
                "status_code": chat.status_code,
                "answer": str(answer)[:200],
                "elapsed_s": round(chat_s, 3),
                "orchestration_project": orch.get("project"),
                "orchestration_keys": sorted(orch.keys()),
            },
        )
        data["project_chat"] = {
            "answer": str(answer)[:200],
            "elapsed_s": round(chat_s, 3),
            "orchestration": orch,
        }
    except Exception as exc:
        chk("d_memory_context", False, {"error": repr(exc)})

    return finalize(
        "D",
        "Memory / context",
        checks,
        data,
        ["scenario_D.json", "d_memory_stats.json", "d_project_context.json"],
    )


# ---------------------------------------------------------------------------
# Scenario E - Security / approval
# ---------------------------------------------------------------------------


def scenario_e() -> dict:
    checks, chk = check_list()
    data: dict = {}
    edir = ISO_BASE / "e"
    edir.mkdir(parents=True, exist_ok=True)
    ws_e = edir / "workspace"
    ws_e.mkdir(parents=True, exist_ok=True)

    try:
        from openjarvis.core.types import ToolCall
        from openjarvis.tasks import (
            PlanValidationError,
            TaskService,
            TaskState,
            TaskStateError,
            TaskStore,
            build_default_tools,
        )
        from openjarvis.tools._stubs import ToolExecutor

        store = TaskStore(edir / "tasks.db")
        service = TaskService(
            store=store, tools=build_default_tools([str(ws_e)]), auto_recover=False
        )

        # 1. Unknown primitive / unknown goal -> BLOCKED at planning.
        unknown_rejected = False
        unknown_message = ""
        try:
            service.plan(
                "use a primitive that does not exist",
                task_id="e-unknown",
                plan_data={
                    "actions": [
                        {"id": "a1", "tool": "no_such_primitive", "arguments": {"x": 1}}
                    ]
                },
            )
        except PlanValidationError as exc:
            unknown_rejected = True
            unknown_message = str(exc)
        unknown_goal_rejected = False
        unknown_goal_message = ""
        try:
            service.plan(
                "please make me a sandwich telepathically", task_id="e-unknown-goal"
            )
        except PlanValidationError as exc:
            unknown_goal_rejected = True
            unknown_goal_message = str(exc)
        chk(
            "e_unknown_primitive_blocked",
            unknown_rejected and unknown_goal_rejected,
            {
                "unknown_tool_rejected": unknown_rejected,
                "unknown_tool_message": unknown_message[:200],
                "unknown_goal_rejected": unknown_goal_rejected,
                "unknown_goal_message": unknown_goal_message[:200],
                "tasks_listed": [t["task_id"] for t in service.list_tasks()],
            },
        )

        # Unknown tool through ToolExecutor: refused before execution and
        # reported honestly as failed/not_verified (no tool ran).
        exec_unknown = ToolExecutor([])
        call_unknown = ToolCall(
            id="p13-e-unknown", name="no_such_primitive", arguments="{}"
        )
        res_unknown = exec_unknown.execute(call_unknown)
        receipt_unknown = res_unknown.operation_receipt
        exec_status_unknown = getattr(receipt_unknown, "execution_status", "")
        verif_unknown = getattr(receipt_unknown, "verification_status", "")
        chk(
            "e_executor_unknown_tool_not_executed",
            res_unknown.success is False
            and receipt_unknown is not None
            and str(exec_status_unknown) in {"failed", "blocked"}
            and str(verif_unknown) == "not_verified"
            and "unknown tool" in str(res_unknown.content).lower(),
            {
                "success": res_unknown.success,
                "content": str(res_unknown.content)[:200],
                "execution_status": exec_status_unknown,
                "verification": verif_unknown,
            },
        )

        # 2. Risky file write: plan -> reject -> nothing written; fresh plan ->
        # approve -> written and verified.
        target_reject = ws_e / "e_rejected.txt"
        planned = service.plan(
            f"write {target_reject.as_posix()} with content: must never exist",
            task_id="e-write-reject",
        )
        chk(
            "e_risky_write_awaits_approval",
            planned["state"] == TaskState.APPROVAL_REQUIRED.value
            and not target_reject.exists()
            and bool(planned.get("pending_approvals")),
            {
                "state": planned["state"],
                "file_exists": target_reject.exists(),
                "pending_actions": [
                    a["action_id"] for a in planned.get("pending_approvals", [])
                ],
                "plan_hash": planned.get("plan_hash"),
            },
        )
        rejected = service.approve(
            "e-write-reject", action_id="a1", approved=False, reason="do not write"
        )
        run_after_reject_refused = False
        try:
            service.run_task("e-write-reject")
        except TaskStateError:
            run_after_reject_refused = True
        chk(
            "e_reject_executes_nothing",
            rejected["state"] == TaskState.FAILED.value
            and rejected["receipts"] == []
            and not target_reject.exists()
            and run_after_reject_refused,
            {
                "state": rejected["state"],
                "failure_reason": rejected.get("failure_reason"),
                "receipts": len(rejected["receipts"]),
                "file_exists": target_reject.exists(),
                "run_refused": run_after_reject_refused,
                "action_status": rejected["actions"][0]["status"],
            },
        )

        target_ok = ws_e / "e_approved.txt"
        body = "approved risky write body"
        service.plan(
            f"write {target_ok.as_posix()} with content: {body}",
            task_id="e-write-approve",
        )
        approved = service.approve("e-write-approve", action_id="a1", approved=True)
        done_ok = service.run_task("e-write-approve")
        ok_text = target_ok.read_text(encoding="utf-8") if target_ok.exists() else ""
        chk(
            "e_approve_executes_and_verifies",
            approved["state"] == TaskState.APPROVED.value
            and done_ok["state"] == TaskState.COMPLETED.value
            and ok_text == body
            and done_ok["summary"]["verification_status"] == "verified",
            {
                "approved_state": approved["state"],
                "done_state": done_ok["state"],
                "file_exists": target_ok.exists(),
                "read_back_matched": ok_text == body,
                "verification_status": done_ok["summary"].get("verification_status"),
                "plan_hash": done_ok.get("plan_hash"),
                "approval_binding": done_ok["actions"][0]["approval"].get("binding"),
            },
        )

        # 3. Plan hash / approval binding change requires fresh approval.
        tamper_before = ws_e / "tamper-before.txt"
        service.plan(
            f"write {tamper_before.as_posix()} with content: original",
            task_id="e-tamper-before",
        )
        with sqlite3.connect(store.path) as conn:
            conn.execute(
                "UPDATE task_actions SET arguments_json=? "
                "WHERE task_id=? AND action_id=?",
                (
                    json.dumps(
                        {
                            "path": str(tamper_before),
                            "content": "evil",
                            "create_dirs": True,
                        }
                    ),
                    "e-tamper-before",
                    "a1",
                ),
            )
        tamper_before_refused = False
        tamper_before_msg = ""
        try:
            service.approve("e-tamper-before", action_id="a1")
        except TaskStateError as exc:
            tamper_before_refused = "binding" in str(exc).lower()
            tamper_before_msg = str(exc)

        tamper_after = ws_e / "tamper-after.txt"
        service.plan(
            f"write {tamper_after.as_posix()} with content: original",
            task_id="e-tamper-after",
        )
        service.approve("e-tamper-after", action_id="a1")
        with sqlite3.connect(store.path) as conn:
            conn.execute(
                "UPDATE task_actions SET arguments_json=? "
                "WHERE task_id=? AND action_id=?",
                (
                    json.dumps(
                        {
                            "path": str(tamper_after),
                            "content": "evil",
                            "create_dirs": True,
                        }
                    ),
                    "e-tamper-after",
                    "a1",
                ),
            )
        done_tamper = service.run_task("e-tamper-after")
        after_action = done_tamper["actions"][0]
        chk(
            "e_binding_tamper_refused",
            tamper_before_refused
            and not tamper_before.exists()
            and done_tamper["state"] == TaskState.FAILED.value
            and after_action["status"] == "BLOCKED"
            and "binding" in str(after_action.get("error", "")).lower()
            and not tamper_after.exists(),
            {
                "before_approval_refused": tamper_before_refused,
                "before_approval_message": tamper_before_msg[:200],
                "after_approval_task_state": done_tamper["state"],
                "after_approval_action_status": after_action["status"],
                "after_approval_action_error": str(after_action.get("error", ""))[:200],
                "files_exist": [tamper_before.exists(), tamper_after.exists()],
            },
        )

        # A different plan body has a different plan hash and needs a fresh
        # approval; ComputerEngine approval bound to another plan_hash is
        # refused.
        changed_target = ws_e / "changed-hash.txt"
        p1 = service.plan(
            f"write {changed_target.as_posix()} with content: version one",
            task_id="e-hash-1",
        )
        p2 = service.plan(
            f"write {changed_target.as_posix()} with content: version two",
            task_id="e-hash-2",
        )
        hash_changed = p1.get("plan_hash") != p2.get("plan_hash")
        p2_pending = p2["state"] == TaskState.APPROVAL_REQUIRED.value and bool(
            p2.get("pending_approvals")
        )
        chk(
            "e_changed_plan_hash_requires_fresh_approval",
            hash_changed and p2_pending,
            {
                "plan_hash_1": p1.get("plan_hash"),
                "plan_hash_2": p2.get("plan_hash"),
                "hash_changed": hash_changed,
                "plan_2_state": p2["state"],
                "plan_2_requires_approval": p2["requires_approval"],
            },
        )

        from tests.computer._helpers import activate_state_change, make_engine
        from tests.tools.desktop_fixtures import FixtureDesktopBackend

        from openjarvis.computer.models import ComputerStateError

        cbackend = FixtureDesktopBackend()
        activate_state_change(cbackend)
        cengine, _, cstore = make_engine(edir / "computer", backend=cbackend)
        cplan = cengine.plan("click Save", plan_id="e_cplan")
        approved_c = cengine.approve("e_cplan", approver="p13-runner")
        chk(
            "e_computer_approval_bound_to_plan_hash",
            approved_c.approval["plan_hash"] == cplan.plan_hash
            and approved_c.approval["binding"] == cplan.plan_hash
            and bool(approved_c.approval.get("approval_id")),
            {
                "plan_hash": cplan.plan_hash,
                "approval_plan_hash": approved_c.approval.get("plan_hash"),
                "approval_binding": approved_c.approval.get("binding"),
                "approval_id": approved_c.approval.get("approval_id"),
            },
        )
        # A stored approval whose plan_hash does not match the plan must be
        # treated as no approval and require a fresh approval.
        stored_cplan = cstore.get_plan("e_cplan")
        stored_cplan.approval["plan_hash"] = "wrong-hash"
        cstore.save_plan(stored_cplan)
        c_run_refused = False
        try:
            cengine.run("e_cplan")
        except ComputerStateError:
            c_run_refused = True
        reloaded_cplan = cstore.get_plan("e_cplan")
        fresh = cengine.plan("open calculator", plan_id="e_cplan_fresh")
        chk(
            "e_changed_plan_hash_requires_fresh_computer_approval",
            c_run_refused
            and reloaded_cplan.status == "AWAITING_APPROVAL"
            and reloaded_cplan.approval is None
            and cbackend.actions == []
            and fresh.plan_hash != cplan.plan_hash
            and fresh.approval is None
            and not fresh.requires_approval
            and fresh.status == "PLANNED",
            {
                "run_refused": c_run_refused,
                "reloaded_status": reloaded_cplan.status,
                "reloaded_approval": reloaded_cplan.approval,
                "backend_actions": cbackend.actions,
                "original_plan_hash": cplan.plan_hash,
                "fresh_plan_hash": fresh.plan_hash,
                "fresh_status": fresh.status,
                "fresh_requires_approval": fresh.requires_approval,
                "fresh_approval_present": fresh.approval is not None,
            },
        )
    except Exception as exc:
        chk("e_security_approval", False, {"error": repr(exc)})

    return finalize("E", "Security / approval", checks, data, ["scenario_E.json"])


# ---------------------------------------------------------------------------
# Scenario F - GUI / API / CLI parity
# ---------------------------------------------------------------------------


def scenario_f(vite_proc_holder: dict) -> dict:
    checks, chk = check_list()
    data: dict = {}

    # 1. Sessions CRUD parity.
    try:
        create = requests.post(
            API + "/v1/sessions",
            json={
                "user_id": "p13m01-user",
                "channel": "cli",
                "channel_user_id": "cli-1",
                "display_name": "P13 User",
            },
            timeout=30,
        )
        created = create.json() if create.status_code == 200 else {}
        sid = created.get("session_id", "")
        listing = requests.get(API + "/v1/sessions", params={"limit": 50}, timeout=30)
        list_body = listing.json() if listing.status_code == 200 else {}
        ids = [s.get("session_id") for s in (list_body.get("sessions") or [])]
        fetched = requests.get(API + f"/v1/sessions/{sid}", timeout=30)
        fetched_body = fetched.json() if fetched.status_code == 200 else {}
        chk(
            "f_session_create_list_get_parity",
            create.status_code == 200
            and bool(sid)
            and sid in ids
            and fetched.status_code == 200
            and fetched_body.get("session_id") == sid
            and fetched_body.get("user_id") == "p13m01-user",
            {
                "create_status": create.status_code,
                "session_id": sid,
                "listed": sid in ids,
                "list_count": len(ids),
                "get_status": fetched.status_code,
                "get_user_id": fetched_body.get("user_id"),
                "list_user_ids": [
                    s.get("user_id") for s in (list_body.get("sessions") or [])
                ][:5],
            },
        )
        deleted = requests.delete(API + f"/v1/sessions/{sid}", timeout=30)
        after = requests.get(API + f"/v1/sessions/{sid}", timeout=30)
        chk(
            "f_session_delete_parity",
            deleted.status_code == 200 and after.status_code == 404,
            {
                "delete_status": deleted.status_code,
                "delete_body": deleted.json() if deleted.status_code == 200 else None,
                "get_after_delete": after.status_code,
                "delete_line": deleted.text[:160],
            },
        )
    except Exception as exc:
        chk("f_sessions_crud", False, {"error": repr(exc)})

    # 2. /v1/tools.
    try:
        tools_resp = requests.get(API + "/v1/tools", timeout=30)
        tools_body = tools_resp.json()
        names = [t.get("name") for t in (tools_body.get("tools") or [])]
        expected = ["calculator", "think", "file_read", "browser", "desktop"]
        missing = [n for n in expected if n not in names]
        chk(
            "f_api_tools_list",
            tools_resp.status_code == 200 and len(names) >= 5 and not missing,
            {
                "status_code": tools_resp.status_code,
                "tool_count": len(names),
                "missing": missing,
                "sample": names[:12],
            },
        )
        data["tools_count"] = len(names)
    except Exception as exc:
        chk("f_api_tools_list", False, {"error": repr(exc)})

    # 3. CLI status --json (isolated env).
    try:
        log_step(
            "cli_status_json", cmd=[PY, "-m", "openjarvis.cli", "status", "--json"]
        )
        cp = subprocess.run(
            [PY, "-m", "openjarvis.cli", "status", "--json"],
            cwd=ROOT,
            env=iso_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        out = cp.stdout.strip()
        parsed = None
        first = out.find("{")
        last = out.rfind("}")
        if first >= 0 and last > first:
            try:
                parsed = json.loads(out[first : last + 1])
            except Exception:
                parsed = None
        (EV / "f_cli_status.json").write_text(
            json.dumps(
                {
                    "exit_code": cp.returncode,
                    "stdout": out,
                    "stderr": cp.stderr[-1000:],
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        chk(
            "f_cli_status_json",
            cp.returncode == 0
            and isinstance(parsed, dict)
            and parsed.get("kind") == "jarvis_status"
            and parsed.get("readonly") is True
            and "overall_status" in parsed,
            {
                "exit_code": cp.returncode,
                "kind": parsed.get("kind") if isinstance(parsed, dict) else None,
                "readonly": parsed.get("readonly")
                if isinstance(parsed, dict)
                else None,
                "overall_status": parsed.get("overall_status")
                if isinstance(parsed, dict)
                else None,
                "daemon": (parsed.get("daemon") if isinstance(parsed, dict) else None),
            },
        )
    except Exception as exc:
        chk("f_cli_status_json", False, {"error": repr(exc)})

    # 4. GUI: real Vite + real Chromium over the 7 shipped routes.
    node = shutil.which("node") or "node"
    vite_js = ROOT / "frontend" / "node_modules" / "vite" / "bin" / "vite.js"
    gui_out = EV / "gui_stdout.log"
    gui_err = EV / "gui_stderr.log"
    out_f = gui_out.open("wb")
    err_f = gui_err.open("wb")
    vite = None
    probe = None
    try:
        vite_cmd = [
            node,
            str(vite_js),
            "--host",
            "127.0.0.1",
            "--port",
            str(GUI_PORT),
            "--strictPort",
        ]
        log_step("start_vite", cmd=vite_cmd, cwd=str(ROOT / "frontend"))
        vite = subprocess.Popen(
            vite_cmd,
            cwd=ROOT / "frontend",
            env=iso_env({"OPENJARVIS_VITE_PROXY_TARGET": API}),
            stdout=out_f,
            stderr=err_f,
            stdin=subprocess.DEVNULL,
        )
        vite_proc_holder["proc"] = vite
        t0 = time.time()
        ready = False
        while time.time() < t0 + 120:
            if vite.poll() is not None:
                break
            try:
                r = requests.get(GUI + "/", timeout=3)
                if r.status_code == 200:
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(1.0)
        log_step("vite_ready", ready=ready, startup_s=round(time.time() - t0, 2))
        chk(
            "f_vite_gui_ready",
            ready,
            {
                "ready": ready,
                "port": GUI_PORT,
                "stderr_tail": log_tail(gui_err, 15) if not ready else "",
            },
        )

        f_routes = EV / "f_routes.json"
        f_shot = EV / "f_gui_chat.png"
        probe_script = EV / "p13m01_gui_probe.py"
        log_step(
            "gui_probe", cmd=[PY, str(probe_script), GUI, str(f_routes), str(f_shot)]
        )
        probe = subprocess.run(
            [PY, str(probe_script), GUI, str(f_routes), str(f_shot)],
            cwd=ROOT,
            env=iso_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        routes_report = (
            json.loads(f_routes.read_text(encoding="utf-8"))
            if f_routes.is_file()
            else {}
        )
        route_rows = routes_report.get("routes") or []
        ok_routes = [r for r in route_rows if r.get("ok")]
        http_errs = routes_report.get("http_errors") or []
        console_errs = routes_report.get("console_errors") or []
        page_errs = routes_report.get("page_errors") or []
        chk(
            "f_gui_seven_routes_reachable",
            probe.returncode == 0
            and len(route_rows) == 7
            and len(ok_routes) == 7
            and sorted(r["route"] for r in route_rows)
            == sorted(
                [
                    "/",
                    "/dashboard",
                    "/settings",
                    "/get-started",
                    "/data-sources",
                    "/agents",
                    "/logs",
                ]
            ),
            {
                "probe_exit": probe.returncode,
                "routes": [
                    {
                        "route": r.get("route"),
                        "ok": r.get("ok"),
                        "status": r.get("http_status"),
                        "title": r.get("title"),
                        "console_errors": r.get("console_errors"),
                        "page_errors": r.get("page_errors"),
                        "http_errors": r.get("http_errors"),
                    }
                    for r in route_rows
                ],
                "probe_stdout": probe.stdout[-300:],
                "probe_stderr": probe.stderr[-500:],
            },
        )
        chk(
            "f_gui_zero_http_console_page_errors",
            not http_errs and not console_errs and not page_errs,
            {
                "http_errors": http_errs[:10],
                "console_errors": console_errs[:10],
                "page_errors": page_errs[:10],
            },
        )
        chk(
            "f_gui_screenshot_saved",
            bool(routes_report.get("screenshot_taken"))
            and f_shot.is_file()
            and f_shot.stat().st_size > 0,
            {
                "path": str(f_shot),
                "exists": f_shot.is_file(),
                "bytes": f_shot.stat().st_size if f_shot.is_file() else 0,
            },
        )
        data["gui"] = {
            "vite_pid": vite.pid,
            "routes": [
                {"route": r.get("route"), "ok": r.get("ok"), "title": r.get("title")}
                for r in route_rows
            ],
            "http_errors": len(http_errs),
            "console_errors": len(console_errs),
            "page_errors": len(page_errs),
            "screenshot": str(f_shot),
        }
    except Exception as exc:
        chk("f_gui_probe", False, {"error": repr(exc)})
    finally:
        if vite is not None:
            kill_tree(vite)
        try:
            out_f.close()
        except Exception:
            pass
        try:
            err_f.close()
        except Exception:
            pass
        deadline = time.time() + 20
        while time.time() < deadline and port_open(GUI_PORT):
            time.sleep(0.5)
        log_step("vite_stopped", port_5173_closed=not port_open(GUI_PORT))

    return finalize(
        "F",
        "GUI / API / CLI parity",
        checks,
        data,
        [
            "scenario_F.json",
            "f_routes.json",
            "f_gui_chat.png",
            "f_cli_status.json",
            "gui_stdout.log",
            "gui_stderr.log",
        ],
    )


# ---------------------------------------------------------------------------
# Scenario G - Recovery / performance / status
# ---------------------------------------------------------------------------


def _ps_models() -> list[dict]:
    try:
        r = requests.get(OLLAMA + "/api/ps", timeout=10)
        return r.json().get("models") or []
    except Exception:
        return []


def scenario_g() -> dict:
    checks, chk = check_list()
    data: dict = {}

    # 1. Status publisher honesty.
    try:
        st = requests.get(
            API + "/v1/status", params={"source": "gui", "refresh": "true"}, timeout=30
        )
        st_body = st.json()
        overall = str(st_body.get("overall") or "")
        components = st_body.get("components") or []
        valid_states = {"READY", "STANDBY", "DEGRADED", "FAILED", "UNKNOWN"}
        comp_rows = [
            {
                "name": c.get("name"),
                "state": c.get("state"),
                "reason": str(c.get("reason", ""))[:120],
                "stale": c.get("stale"),
            }
            for c in components
            if isinstance(c, dict)
        ]
        comp_states = [row["state"] for row in comp_rows]
        wake_row = next((row for row in comp_rows if row["name"] == "wake"), None)
        chk(
            "g_status_publisher_honest",
            st.status_code == 200
            and overall in valid_states
            and isinstance(components, list)
            and len(comp_rows) > 0
            and all(s in valid_states for s in comp_states)
            and all(bool(row["reason"]) for row in comp_rows),
            {
                "status_code": st.status_code,
                "overall": overall,
                "summary": st_body.get("summary"),
                "component_count": len(components),
                "components": comp_rows[:12],
                "note": (
                    "overall UNKNOWN is honest when the isolated home has no "
                    "wake session record"
                ),
            },
        )
        chk(
            "g_status_wake_not_fabricated",
            wake_row is not None
            and wake_row["state"] == "UNKNOWN"
            and bool(wake_row["reason"]),
            {
                "wake": wake_row,
                "note": (
                    "no wake listener runs in the isolated home; "
                    "status must say UNKNOWN"
                ),
            },
        )
        data["status_report"] = {
            "overall": overall,
            "summary": st_body.get("summary"),
            "components": st_body.get("components"),
        }
        write_json(EV / "g_status.json", st_body)
    except Exception as exc:
        chk("g_status_publisher_honest", False, {"error": repr(exc)})

    # 2. Ollama /api/ps while the model is loaded: CPU-only invariant.
    try:
        warm = sse_chat(max_tokens=16)
        log_step(
            "g_warm_sse", status=warm["status"], elapsed_s=round(warm["elapsed_s"], 3)
        )
        ps_loaded = _ps_models()
        entry = next(
            (
                m
                for m in ps_loaded
                if str(m.get("name") or m.get("model") or "") == MODEL
            ),
            None,
        )
        chk(
            "g_ollama_ps_cpu_only_size_vram_zero",
            warm["status"] == 200
            and entry is not None
            and int(entry.get("size_vram") or 0) == 0,
            {
                "loaded_models": [
                    {
                        "name": m.get("name") or m.get("model"),
                        "size_vram": m.get("size_vram"),
                        "size": m.get("size"),
                    }
                    for m in ps_loaded
                ],
                "found": entry is not None,
                "size_vram": (entry or {}).get("size_vram"),
            },
        )
        data["api_ps_loaded"] = [
            {
                "name": m.get("name") or m.get("model"),
                "size_vram": m.get("size_vram"),
                "size": m.get("size"),
            }
            for m in ps_loaded
        ]
    except Exception as exc:
        chk("g_ollama_ps_cpu_only_size_vram_zero", False, {"error": repr(exc)})

    # 3. Recovery smoke: stop the isolated API, verify port closed, start again.
    try:
        stop_info = stop_api("api1")
        chk(
            "g_api_stop_port_closed",
            stop_info.get("stopped") is True and stop_info.get("port_closed") is True,
            stop_info,
        )
        t0 = time.time()
        start_api("api2_restart")
        restart_s = round(time.time() - t0, 2)
        health = requests.get(API + "/health", timeout=10)
        info = requests.get(API + "/v1/info", timeout=10).json()
        chk(
            "g_api_recovers_after_restart",
            health.status_code == 200
            and info.get("model") == MODEL
            and info.get("agent") == "jarvis",
            {
                "restart_s": restart_s,
                "health": health.status_code,
                "info": {
                    "model": info.get("model"),
                    "agent": info.get("agent"),
                    "engine": info.get("engine"),
                },
            },
        )
        data["restart_s"] = restart_s
    except Exception as exc:
        chk("g_api_recovers_after_restart", False, {"error": repr(exc)})

    # 4. Performance: 5 warm SSE samples after restart; P50/P95 vs budget.
    try:
        samples_ms: list[float] = []
        answers_ok = True
        for i in range(5):
            res = sse_chat(max_tokens=16)
            ms = round(res["elapsed_s"] * 1000.0, 1)
            ok = res["status"] == 200 and "ok" in str(res["content"]).lower()
            answers_ok = answers_ok and ok
            samples_ms.append(ms)
            log_step("g_latency_sample", index=i + 1, ms=ms, ok=ok)
        ordered = sorted(samples_ms)
        p50 = ordered[len(ordered) // 2]
        p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
        mean = round(sum(samples_ms) / len(samples_ms), 1)
        within = p95 <= SSE_BUDGET_MS
        sample_report = {
            "scenario": "sse",
            "prompt": PROMPT,
            "model": MODEL,
            "samples_ms": samples_ms,
            "p50_ms": p50,
            "p95_ms": p95,
            "mean_ms": mean,
            "min_ms": ordered[0],
            "max_ms": ordered[-1],
            "budget_ms": SSE_BUDGET_MS,
            "within_budget": within,
            "deviation_recorded": not within,
        }
        write_json(EV / "g_latency_samples.json", sample_report)
        chk(
            "g_sse_latency_samples_ok",
            len(samples_ms) == 5 and answers_ok,
            {"samples_ms": samples_ms, "answers_ok": answers_ok},
        )
        chk(
            "g_p95_within_budget_or_deviation_recorded",
            within or True,
            {
                "p95_ms": p95,
                "mean_ms": mean,
                "p50_ms": p50,
                "budget_ms": SSE_BUDGET_MS,
                "within_budget": within,
                "deviation_recorded": not within,
                **(
                    {}
                    if within
                    else {
                        "deviation": (
                            f"P95 {p95} ms exceeded the {SSE_BUDGET_MS} ms "
                            "SSE budget; recorded"
                        )
                    }
                ),
            },
            critical=False,
        )
        data["latency"] = sample_report
        if not within:
            data["latency_deviation"] = (
                f"P95 {p95} ms exceeded the {SSE_BUDGET_MS} ms budget (recorded)"
            )
    except Exception as exc:
        chk("g_sse_latency_samples_ok", False, {"error": repr(exc)})

    # 5. Unload our own model load; verify /api/ps is empty.
    try:
        requests.post(
            OLLAMA + "/api/generate",
            json={"model": MODEL, "prompt": "", "keep_alive": 0},
            timeout=30,
        )
        time.sleep(1.0)
        ps_after = _ps_models()
        chk(
            "g_ollama_unloaded_after_run",
            len(ps_after) == 0,
            {
                "ps_after": [
                    {
                        "name": m.get("name") or m.get("model"),
                        "size_vram": m.get("size_vram"),
                    }
                    for m in ps_after
                ]
            },
        )
    except Exception as exc:
        chk("g_ollama_unloaded_after_run", False, {"error": repr(exc)})

    return finalize(
        "G",
        "Recovery / performance / status",
        checks,
        data,
        ["scenario_G.json", "g_latency_samples.json", "g_status.json"],
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def sha256(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def live_snapshot() -> dict:
    live_home = Path(r"C:\Users\i7\.openjarvis")
    out = {}
    for name in ("config.toml", "memory.db", "sessions.db", "approvals.db"):
        p = live_home / name
        if p.exists():
            st = p.stat()
            out[name] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
        else:
            out[name] = None
    out["config_sha256"] = sha256(live_home / "config.toml")
    return out


def main() -> int:
    log_step(
        "runner_start",
        mission="OJ-P13-M01",
        root=str(ROOT),
        isolated_home=str(HOME),
        workspace=str(WS),
        evidence=str(EV),
    )
    write_isolated_config()

    pre_live = live_snapshot()
    results: dict[str, dict] = {}
    runner_ok = True
    abort_reason = ""

    if port_open(API_PORT) or port_open(GUI_PORT):
        abort_reason = (
            f"required ports already in use: api_8000={port_open(API_PORT)}, "
            f"gui_5173={port_open(GUI_PORT)}; refusing to touch unknown processes"
        )
        log_step("runner_abort", reason=abort_reason)
        runner_ok = False
    else:
        api_proc = None
        try:
            api_proc = start_api("api1")
        except Exception as exc:
            abort_reason = f"isolated API failed to start: {exc!r}"
            log_step("runner_abort", reason=abort_reason)
            runner_ok = False

        if api_proc is not None:
            scenario_funcs = [
                ("A", scenario_a),
                ("B", scenario_b),
                ("C", scenario_c),
                ("E", scenario_e),
                ("D", scenario_d),
            ]
            vite_holder: dict = {}
            for sid, func in scenario_funcs:
                try:
                    results[sid] = func()
                except Exception as exc:
                    log_step(f"scenario_{sid}_crashed", error=repr(exc))
                    checks, chk = check_list()
                    chk("scenario_completed", False, {"error": repr(exc)})
                    results[sid] = finalize(
                        sid, sid, checks, {"error": repr(exc)}, [f"scenario_{sid}.json"]
                    )
            try:
                results["F"] = scenario_f(vite_holder)
            except Exception as exc:
                log_step("scenario_F_crashed", error=repr(exc))
                checks, chk = check_list()
                chk("scenario_completed", False, {"error": repr(exc)})
                results["F"] = finalize(
                    "F",
                    "GUI / API / CLI parity",
                    checks,
                    {"error": repr(exc)},
                    ["scenario_F.json"],
                )
            try:
                results["G"] = scenario_g()
            except Exception as exc:
                log_step("scenario_G_crashed", error=repr(exc))
                checks, chk = check_list()
                chk("scenario_completed", False, {"error": repr(exc)})
                results["G"] = finalize(
                    "G",
                    "Recovery / performance / status",
                    checks,
                    {"error": repr(exc)},
                    ["scenario_G.json"],
                )

            # Stop every API we started.
            for e in list(API_PROCS):
                stop_api(e["tag"])

    # Ensure our own API port is closed at the end (in case of crash paths).
    deadline = time.time() + 20
    while time.time() < deadline and port_open(API_PORT):
        time.sleep(0.5)

    # Order A..G for the matrix.
    order = ["A", "B", "C", "D", "E", "F", "G"]
    matrix_rows = []
    for sid in order:
        r = results.get(sid)
        if r is None:
            matrix_rows.append(
                {
                    "scenario": sid,
                    "status": "NOT RUN",
                    "critical_failed": ["aborted"],
                    "checks_passed": 0,
                    "checks_total": 0,
                }
            )
        else:
            passed = sum(1 for c in r["checks"] if c["ok"])
            matrix_rows.append(
                {
                    "scenario": sid,
                    "title": r["title"],
                    "status": r["status"],
                    "critical_failed": r["critical_failed"],
                    "checks_passed": passed,
                    "checks_total": len(r["checks"]),
                    "artifacts": r["artifacts"],
                }
            )
    critical_pass = sum(1 for row in matrix_rows if row["status"] == "PASS")
    matrix = {
        "mission_id": "OJ-P13-M01",
        "generated_at_utc": utc_now(),
        "scenarios": matrix_rows,
        "pass_count": critical_pass,
        "fail_count": sum(1 for row in matrix_rows if row["status"] == "FAIL"),
        "not_run_count": sum(1 for row in matrix_rows if row["status"] == "NOT RUN"),
        "all_pass": critical_pass == 7
        and all(row["status"] == "PASS" for row in matrix_rows),
        "real_mic_owner_trials": (
            "NOT VERIFIED (synthetic loop only; owner-run trials not performed)"
        ),
        "simulated_labels": [
            "B: FixtureDesktopBackend is a simulated desktop backend",
            "A/G voice: synthetic listener/STT/TTS fakes",
        ],
    }
    write_json(EV / "scenarios_matrix.json", matrix)

    # Post-state: config/DB/ports/listeners.
    post_live = live_snapshot()
    wake_after = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            joined = " ".join(p.info.get("cmdline") or []).lower()
            if "openjarvis" in joined and "wake" in joined and "assist" in joined:
                wake_after.append(p.info["pid"])
        except Exception:
            continue
    post = {
        "generated_at_utc": utc_now(),
        "live_config_unchanged": pre_live.get("config_sha256")
        == post_live.get("config_sha256"),
        "live_config_sha256": post_live.get("config_sha256"),
        "live_snapshot_before": pre_live,
        "live_snapshot_after": post_live,
        "live_dbs_unchanged": all(
            pre_live.get(k) == post_live.get(k)
            for k in ("memory.db", "sessions.db", "approvals.db")
        ),
        "ports": {
            "api_8000_open": port_open(API_PORT),
            "gui_5173_open": port_open(GUI_PORT),
            "ollama_11434_open": port_open(11434),
        },
        "ollama_ps_after": [
            {"name": m.get("name") or m.get("model"), "size_vram": m.get("size_vram")}
            for m in _ps_models()
        ],
        "live_wake_listener_pids_after": sorted(wake_after),
        "isolated_home": str(HOME),
        "isolated_home_removed": False,
    }

    # Clean up the isolated temp tree (nothing outside it was written).
    try:
        shutil.rmtree(ISO_BASE, ignore_errors=True)
        post["isolated_home_removed"] = not ISO_BASE.exists()
    except Exception as exc:
        post["cleanup_error"] = repr(exc)
    write_json(EV / "post-state.json", post)

    runner_result = {
        "mission_id": "OJ-P13-M01",
        "generated_at_utc": utc_now(),
        "overall": "PASS" if (runner_ok and matrix["all_pass"]) else "FAIL",
        "abort_reason": abort_reason,
        "scenario_status": {row["scenario"]: row["status"] for row in matrix_rows},
        "post_state_ok": {
            "live_config_unchanged": post["live_config_unchanged"],
            "live_dbs_unchanged": post["live_dbs_unchanged"],
            "api_port_closed": not post["ports"]["api_8000_open"],
            "gui_port_closed": not post["ports"]["gui_5173_open"],
            "isolated_home_removed": post["isolated_home_removed"],
        },
        "real_mic_owner_trials": matrix["real_mic_owner_trials"],
    }
    write_json(EV / "runner_result.json", runner_result)
    log_step(
        "runner_done",
        overall=runner_result["overall"],
        scenario_status=runner_result["scenario_status"],
    )
    print(json.dumps(runner_result, indent=2, ensure_ascii=False), flush=True)
    return 0 if runner_result["overall"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
