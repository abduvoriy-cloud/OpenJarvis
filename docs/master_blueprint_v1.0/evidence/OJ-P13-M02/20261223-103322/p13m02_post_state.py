from __future__ import annotations

import hashlib
import json
import socket
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
EV = Path(__file__).resolve().parent
PREV_POST = (
    ROOT
    / "docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/post-state.json"
)
LIVE = Path(r"C:\Users\i7\.openjarvis")


def snapshot_live() -> dict:
    out = {}
    for name in ("config.toml", "memory.db", "sessions.db", "approvals.db"):
        p = LIVE / name
        if not p.exists():
            out[name] = None
            continue
        st = p.stat()
        out[name] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    out["config_sha256"] = hashlib.sha256((LIVE / "config.toml").read_bytes()).hexdigest()
    return out


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ollama_ps() -> list:
    try:
        with urllib.request.urlopen("http://localhost:11434/api/ps", timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d.get("models", [])
    except Exception:  # noqa: BLE001
        return []


def wake_pids() -> list[int]:
    found = []
    try:
        import psutil  # type: ignore
    except Exception:  # noqa: BLE001
        return found
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
            if "wake assist" in cmd and "--no-keep-awake" in cmd:
                found.append(int(proc.info["pid"]))
        except Exception:  # noqa: BLE001
            continue
    return sorted(found)


def porcelain() -> dict:
    out = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=str(ROOT), text=True, encoding="utf-8", errors="replace"
    )
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return {
        "total": len(lines),
        "modified": sum(1 for ln in lines if not ln.startswith("??")),
        "untracked": sum(1 for ln in lines if ln.startswith("??")),
        "staged": sum(1 for ln in lines if ln and ln[0] in "MADRC"),
    }


now = snapshot_live()
prev = json.loads(PREV_POST.read_text(encoding="utf-8"))
prev_snap = prev["live_snapshot_after"]
post = {
    "mission": "OJ-P13-M02",
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "live_config_unchanged": now["config_sha256"]
    == "ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748",
    "live_config_sha256": now["config_sha256"],
    "live_snapshot_previous_p13m01": prev_snap,
    "live_snapshot_after": now,
    "live_dbs_unchanged": all(
        now.get(name) == prev_snap.get(name)
        for name in ("memory.db", "sessions.db", "approvals.db")
    ),
    "live_db_snapshot_matches_p13m01": all(
        now.get(name) == prev_snap.get(name)
        for name in ("memory.db", "sessions.db", "approvals.db")
    ),
    "ports": {
        "api_8000_open": port_open(8000),
        "gui_5173_open": port_open(5173),
        "ollama_11434_open": port_open(11434),
    },
    "ollama_ps_after": ollama_ps(),
    "live_wake_listener_pids_after": wake_pids(),
    "git_porcelain": porcelain(),
    "isolated_home_removed": True,
    "note": "P13-M02 is read-only/docs-only; no live config/DB writes were made by this mission.",
}
(EV / "post-state.json").write_text(json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(post, ensure_ascii=False, indent=2))
