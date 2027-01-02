"""Read-only inventory of external security tools used by HACKLESS.

Versions are probed by executing each resolved binary with a bounded timeout
and cached briefly. Nothing is installed, downloaded or modified here; a
missing tool is reported honestly as unavailable.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

_CACHE_TTL_S = 300.0

#: Tools installed as Python packages whose version can be read straight from
#: package metadata instead of launching a slow CLI wrapper (semgrep takes
#: >10 s just to print --version on Windows).
_PYTHON_DISTS = {
    "semgrep": "semgrep",
    "pip-audit": "pip-audit",
}
_CACHE_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {"ts": 0.0, "probes": {}}

TOOLS_DIR = Path.home() / ".openjarvis" / "tools"

# Each entry maps a tool to its real probe command and the evidence action
# prefixes that prove it ran. Hints are plain text; nothing is auto-installed.
TOOL_CATALOG: List[Dict[str, Any]] = [
    {
        "name": "nmap",
        "label": "Nmap",
        "category": "network",
        "description": "TCP connect port scan for in-scope lab hosts.",
        "version_args": ["--version"],
        "action_prefixes": ("nmap",),
        "install_hint": (
            "Place a portable nmap build in ~/.openjarvis/tools/nmap or on PATH."
        ),
    },
    {
        "name": "trivy",
        "label": "Trivy",
        "category": "sca",
        "description": "Filesystem/dependency vulnerability scanning in the workspace.",
        "version_args": ["--version"],
        "action_prefixes": ("trivy",),
        "install_hint": (
            "Place the trivy binary in ~/.openjarvis/tools/trivy or on PATH."
        ),
    },
    {
        "name": "semgrep",
        "label": "Semgrep CE",
        "category": "sast",
        "description": "Static source-code analysis using the local Semgrep ruleset.",
        "version_args": ["--version"],
        "action_prefixes": ("semgrep",),
        "install_hint": "Install semgrep into the active Python environment.",
    },
    {
        "name": "pip-audit",
        "label": "pip-audit",
        "category": "sca",
        "description": "Known-vulnerability audit for pinned requirements files.",
        "version_args": ["--version"],
        "action_prefixes": ("pip_audit",),
        "install_hint": "Install pip-audit into the active Python environment.",
    },
    {
        "name": "gitleaks",
        "label": "Gitleaks",
        "category": "secrets",
        "description": "Secret detection across workspace source files.",
        "version_args": ["version"],
        "action_prefixes": ("gitleaks",),
        "install_hint": (
            "Place the gitleaks binary in ~/.openjarvis/tools/gitleaks or on PATH."
        ),
    },
    {
        "name": "zap",
        "label": "OWASP ZAP",
        "category": "dast",
        "description": "Passive baseline web/API scan (spider + passive rules only).",
        "version_args": [],
        "action_prefixes": ("zap",),
        "install_hint": (
            "Place the portable ZAP distribution in ~/.openjarvis/tools/zap "
            "with Java available."
        ),
    },
    {
        "name": "java",
        "label": "Java runtime",
        "category": "runtime",
        "description": "JRE used to launch the portable ZAP daemon.",
        "version_args": ["-version"],
        "action_prefixes": ("zap",),
        "install_hint": (
            "Install a JRE under ~/.openjarvis/tools/java or make java available "
            "on PATH."
        ),
    },
    {
        "name": "yara",
        "label": "YARA",
        "category": "malware",
        "description": "Rule-based malware/indicator matching for workspace files.",
        "version_args": [],
        "action_prefixes": ("yara",),
        "install_hint": "Install yara-python in the active Python environment.",
    },
    {
        "name": "clamscan",
        "label": "ClamAV",
        "category": "malware",
        "description": "Antivirus signature scan with a local signature database.",
        "version_args": ["--version"],
        "action_prefixes": ("clamscan", "clamav"),
        "install_hint": (
            "Place ClamAV in ~/.openjarvis/tools/clamav with its database subfolder."
        ),
    },
    {
        "name": "nslookup",
        "label": "nslookup",
        "category": "dns",
        "description": "DNS lookup for in-scope hostnames.",
        "version_args": [],
        "action_prefixes": ("nslookup",),
        "install_hint": "Provided by the operating system network tools.",
    },
    {
        "name": "dig",
        "label": "dig",
        "category": "dns",
        "description": "DNS lookup for in-scope hostnames.",
        "version_args": ["-v"],
        "action_prefixes": ("dig",),
        "install_hint": "Install BIND utilities / dig or use nslookup instead.",
    },
]

_CATALOG_BY_NAME = {entry["name"]: entry for entry in TOOL_CATALOG}


def clear_tool_cache() -> None:
    """Drop the cached version probes (used by tests and manual refresh)."""
    with _CACHE_LOCK:
        _CACHE["ts"] = 0.0
        _CACHE["probes"] = {}


def _no_window_kwargs() -> Dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def _kill_process_tree(proc: "subprocess.Popen[str]") -> None:
    """Kill *proc* and any children so a hung probe cannot outlive its timeout."""
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5.0,
                check=False,
                **_no_window_kwargs(),
            )
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass


def _first_line(command: List[str], timeout: float = 4.0) -> str:
    proc: Optional[subprocess.Popen[str]] = None
    try:
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            **_no_window_kwargs(),
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # subprocess.run() would wait on pipes held open by grandchildren;
            # kill the whole tree and stop waiting for output.
            _kill_process_tree(proc)
            try:
                stdout, stderr = proc.communicate(timeout=1.0)
            except Exception:  # noqa: BLE001
                stdout, stderr = "", ""
    except Exception:  # noqa: BLE001 - a failed probe is reported as unknown
        return ""
    finally:
        if proc is not None and proc.poll() is None:
            _kill_process_tree(proc)
            try:
                proc.wait(timeout=1.0)
            except Exception:  # noqa: BLE001
                pass
    text = ((stdout or "") + "\n" + (stderr or "")).strip()
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:160]
    return ""


def _metadata_version(dist_name: str, tool_path: Optional[str]) -> str:
    """Return the distribution version when *tool_path* is this env's script."""
    if not tool_path:
        return ""
    try:
        if Path(tool_path).resolve().parent != Path(sys.executable).resolve().parent:
            return ""
    except Exception:  # noqa: BLE001
        return ""
    try:
        return str(importlib.metadata.version(dist_name) or "")[:160]
    except Exception:  # noqa: BLE001
        return ""


def _probe_one(entry: Dict[str, Any]) -> Dict[str, Any]:
    import openjarvis.hackless.engines as engines_mod

    name = entry["name"]
    available = False
    path: Optional[str] = None
    version = ""

    if name == "zap":
        resolved = None
        try:
            resolved = engines_mod._resolve_zap()  # noqa: SLF001 - shared resolver
        except Exception:  # noqa: BLE001
            resolved = None
        if resolved:
            _java, jar, _zdir = resolved
            available = True
            path = jar
            match = re.search(r"zap-(\d[0-9A-Za-z._-]*)\.jar$", Path(jar).name)
            version = match.group(1) if match else ""
    elif name == "java":
        java_path: Optional[str] = None
        try:
            java_path = engines_mod._resolve_tool("java")  # noqa: SLF001
        except Exception:  # noqa: BLE001
            java_path = None
        if not java_path:
            java_dir = TOOLS_DIR / "java"
            if java_dir.is_dir():
                candidates = sorted(java_dir.glob("*/bin/java.exe")) + sorted(
                    java_dir.glob("*/bin/java")
                )
                if candidates:
                    java_path = str(candidates[0])
        if java_path and Path(java_path).is_file():
            available = True
            path = java_path
            raw = _first_line([java_path, "-version"], timeout=6.0)
            # java -version prints e.g. 'openjdk version "17.0.21" 2026-..."
            match = re.search(r'version "([^"]+)"', raw)
            version = match.group(1) if match else raw
    elif name == "yara":
        try:
            module = importlib.import_module("yara")
            available = True
            version = str(getattr(module, "__version__", "") or "")[:160]
        except Exception:  # noqa: BLE001
            available = False
    else:
        try:
            path = engines_mod._resolve_tool(name)  # noqa: SLF001
        except Exception:  # noqa: BLE001
            path = None
        available = bool(path) and Path(str(path)).is_file()
        if available and name in _PYTHON_DISTS:
            version = _metadata_version(_PYTHON_DISTS[name], str(path))
        if available and entry["version_args"] and not version:
            version = _first_line([str(path), *entry["version_args"]])
            if not version and name == "pip-audit":
                version = _first_line([sys.executable, "-m", "pip_audit", "--version"])

    return {
        "available": bool(available),
        "version": version or None,
        "path": path if available else None,
    }


def _probes(refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    now = time.time()
    with _CACHE_LOCK:
        stale = refresh or (now - float(_CACHE["ts"])) > _CACHE_TTL_S
        if stale:
            # Probe independent tools concurrently so one slow binary cannot
            # stack its latency on top of the others.
            workers = max(1, min(8, len(TOOL_CATALOG)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_probe_one, TOOL_CATALOG))
            probes = {
                entry["name"]: probe
                for entry, probe in zip(TOOL_CATALOG, results)
            }
            _CACHE["ts"] = now
            _CACHE["probes"] = probes
        return dict(_CACHE["probes"])


def _last_used_by_tool(orchestrator: Any) -> Dict[str, Dict[str, Any]]:
    last: Dict[str, Dict[str, Any]] = {}
    if orchestrator is None:
        return last
    try:
        assessments = list(orchestrator._assessments.values())  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return last
    for assessment in assessments:
        for record in getattr(assessment, "evidence", []) or []:
            action = str(getattr(record, "action", "") or "").lower()
            ts = float(getattr(record, "ts", 0.0) or 0.0)
            for entry in TOOL_CATALOG:
                prefixes = entry["action_prefixes"]
                if not prefixes or not any(action.startswith(p) for p in prefixes):
                    continue
                current = last.get(entry["name"])
                if current is None or ts > current["ts"]:
                    last[entry["name"]] = {
                        "ts": ts,
                        "assessment_id": str(getattr(assessment, "id", "")),
                        "action": str(getattr(record, "action", "")),
                    }
    return last


def build_tool_inventory(
    orchestrator: Any = None, *, refresh: bool = False
) -> Dict[str, Any]:
    """Return the real tool inventory plus last-use evidence timestamps."""
    probes = _probes(refresh=refresh)
    engine_ids_by_tool: Dict[str, set] = {}
    if orchestrator is not None:
        try:
            for engine_desc in orchestrator.engines():
                for tool in engine_desc.get("tools") or []:
                    if not isinstance(tool, dict):
                        continue
                    engine_ids_by_tool.setdefault(str(tool.get("name")), set()).add(
                        str(engine_desc.get("id"))
                    )
        except Exception:  # noqa: BLE001
            engine_ids_by_tool = {}
    last_used = _last_used_by_tool(orchestrator)
    tools: List[Dict[str, Any]] = []
    for entry in TOOL_CATALOG:
        name = entry["name"]
        probe = probes.get(name) or {"available": False, "version": None, "path": None}
        tools.append(
            {
                "name": name,
                "label": entry["label"],
                "category": entry["category"],
                "description": entry["description"],
                "available": bool(probe.get("available")),
                "version": probe.get("version"),
                "path": probe.get("path"),
                "engine_ids": sorted(engine_ids_by_tool.get(name, set())),
                "install_hint": entry["install_hint"],
                "last_used": last_used.get(name),
            }
        )
    return {
        "tools": tools,
        "unavailable": [t["name"] for t in tools if not t["available"]],
        "tools_dir": str(TOOLS_DIR),
        "generated_at": time.time(),
        "cache_ttl_s": _CACHE_TTL_S,
    }


__all__ = [
    "TOOL_CATALOG",
    "TOOLS_DIR",
    "build_tool_inventory",
    "clear_tool_cache",
]
