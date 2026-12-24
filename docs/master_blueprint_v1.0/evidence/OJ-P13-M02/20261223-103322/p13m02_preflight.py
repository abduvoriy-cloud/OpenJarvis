from __future__ import annotations

import hashlib
import json
import socket
import subprocess
import sys
import tomllib
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
EV = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_porcelain() -> dict:
    out = subprocess.check_output(
        ["git", "status", "--porcelain"],
        cwd=str(ROOT),
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return {
        "total": len(lines),
        "modified": sum(1 for ln in lines if not ln.startswith("??")),
        "untracked": sum(1 for ln in lines if ln.startswith("??")),
        "staged": sum(1 for ln in lines if ln and ln[0] in "MADRC"),
    }


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ollama_ps() -> dict:
    try:
        with urllib.request.urlopen("http://localhost:11434/api/ps", timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__ + ": " + str(exc)}


def wake_processes() -> list[dict]:
    try:
        import psutil  # type: ignore
    except Exception:  # noqa: BLE001
        return []
    found = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
            if "wake assist" in cmd:
                found.append({
                    "pid": proc.info.get("pid"),
                    "name": proc.info.get("name"),
                    "has_no_keep_awake": "--no-keep-awake" in cmd,
                })
        except Exception:  # noqa: BLE001
            continue
    return sorted(found, key=lambda x: x["pid"] or 0)


config_path = Path(r"C:\Users\i7\.openjarvis\config.toml")
raw = config_path.read_bytes()
config_data = tomllib.loads(raw.decode("utf-8"))

from openjarvis.core.config import RoutingLearningConfig  # noqa: E402
from openjarvis.engine.offload import MEASURED_OFFLOAD, resolve_num_gpu  # noqa: E402
from openjarvis.learning.routing.selection import (  # noqa: E402
    fast_lane_enabled,
    filter_fast_lane_candidates,
)


class _Model:
    def __init__(self, model_id: str) -> None:
        self.model_id = model_id


models = [_Model("qwen3.5:2b"), _Model("qwen3.5:4b"), _Model("qwen3.5:9b")]
disabled_kept = [
    m.model_id
    for m in filter_fast_lane_candidates(
        models, configured_model="qwen3.5:4b", enabled=False, allow_deep=False
    )
]
allow_2b_kept = [
    m.model_id
    for m in filter_fast_lane_candidates(
        models, configured_model="qwen3.5:4b", enabled=True, allow_deep=False
    )
]
deep_explicit_kept = [
    m.model_id
    for m in filter_fast_lane_candidates(
        [_Model("qwen3.5:4b"), _Model("qwen3.5:9b")],
        configured_model="qwen3.5:4b",
        enabled=False,
        allow_deep=True,
    )
]
default_routing = RoutingLearningConfig()
config_learning = config_data.get("learning", {})
config_routing = config_learning.get("routing", {}) if isinstance(config_learning, dict) else {}

intelligence = config_data.get("intelligence", {})
speech = config_data.get("speech", {})
memory = config_data.get("memory", {})
security = config_data.get("security", {})
tools = config_data.get("tools", {})

preflight = {
    "mission": "OJ-P13-M02",
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "evidence_dir": str(EV.relative_to(ROOT)),
    "dependency_gate": {
        "required": "OJ-P13-M01",
        "status_in_tracker": "DONE",
        "evidence": "docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/",
        "runner_overall": "PASS",
    },
    "git": {
        "branch": subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(ROOT), text=True
        ).strip(),
        "head": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), text=True
        ).strip(),
        "porcelain": parse_porcelain(),
    },
    "config_protected": {
        "path": str(config_path),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "whitelist": {
            "intelligence.default_model": intelligence.get("default_model"),
            "speech.voice_id": speech.get("voice_id"),
            "speech.backend": speech.get("backend"),
            "speech.model": speech.get("model"),
            "memory.enabled": memory.get("enabled"),
            "memory.backend": memory.get("backend"),
            "security.profile": security.get("profile"),
            "learning.routing.policy": config_routing.get("policy"),
            "learning.routing.enable_fast_lane_present": "enable_fast_lane"
            in config_routing,
            "tools.enabled_count": len(tools.get("enabled", [])),
            "tools.desktop.enabled": tools.get("desktop", {}).get("enabled"),
            "tools.browser.enabled": tools.get("browser", {}).get("enabled"),
        },
    },
    "routing_invariants": {
        "config_default_model_qwen3_5_4b": intelligence.get("default_model")
        == "qwen3.5:4b",
        "config_fast_lane_not_enabled": not bool(
            config_routing.get("enable_fast_lane", False)
        ),
        "default_enable_fast_lane_false": default_routing.enable_fast_lane is False,
        "fast_lane_enabled_runtime_false": fast_lane_enabled(
            type("C", (), {"learning": type("L", (), {"routing": default_routing})()})()
        )
        is False,
        "measured_offload_exact": dict(MEASURED_OFFLOAD)
        == {"qwen3.5:2b": 25, "qwen3.5:4b": 0, "qwen3.5:9b": 20},
        "resolve_num_gpu_4b_is_0": resolve_num_gpu("qwen3.5:4b") == 0,
        "resolve_num_gpu_4b_digest_is_0": resolve_num_gpu(
            "qwen3.5:4b@sha256:abc"
        )
        == 0,
        "filter_disabled_keeps_configured_4b_only": disabled_kept == ["qwen3.5:4b"],
        "filter_enabled_keeps_4b_and_2b_no_9b": allow_2b_kept
        == ["qwen3.5:2b", "qwen3.5:4b"],
        "filter_deep_requires_explicit_allow": deep_explicit_kept
        == ["qwen3.5:4b", "qwen3.5:9b"],
    },
    "runtime": {
        "python": sys.version.split()[0],
        "ports": {
            "api_8000_open": port_open(8000),
            "gui_5173_open": port_open(5173),
            "ollama_11434_open": port_open(11434),
        },
        "ollama_ps": ollama_ps(),
        "wake_processes": wake_processes(),
    },
    "test_inventory": {
        "test_files": len(list((ROOT / "tests").rglob("test_*.py"))),
        "pyproject_addopts": "-m 'not live and not cloud and not hub'",
    },
}

routing_ok = all(preflight["routing_invariants"].values())
assert routing_ok, preflight["routing_invariants"]
preflight["routing_invariants_all_true"] = routing_ok

(EV / "preflight.json").write_text(
    json.dumps(preflight, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps({
    "routing_ok": routing_ok,
    "config_sha256": preflight["config_protected"]["sha256"],
    "config_bytes": preflight["config_protected"]["bytes"],
    "porcelain": preflight["git"]["porcelain"],
    "ports": preflight["runtime"]["ports"],
    "ollama_ps_models": len(preflight["runtime"]["ollama_ps"].get("models", [])),
    "wake_processes": preflight["runtime"]["wake_processes"],
}, ensure_ascii=False, indent=2))
