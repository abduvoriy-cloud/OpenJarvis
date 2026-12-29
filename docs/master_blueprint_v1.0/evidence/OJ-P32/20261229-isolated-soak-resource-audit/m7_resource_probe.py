"""OJ-P32-M07 resource manager + inventory probe (isolated, read-only).

Verifies the unified resource manager module, its bounded concurrency and
RAM-floor admission, the /v1/resources endpoint, and the existing resource
component inventory. Uses a temp OPENJARVIS_HOME and stub engine; only reads
the live config hash and runs read-only system/GPU probes.

Usage: python m7_resource_probe.py <output_json>
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
LIVE_CONFIG = Path(os.path.expanduser("~")) / ".openjarvis" / "config.toml"


def config_fingerprint() -> dict:
    if not LIVE_CONFIG.exists():
        return {"exists": False, "size": 0, "sha256": ""}
    raw = LIVE_CONFIG.read_bytes()
    return {"exists": True, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    home = Path(tempfile.mkdtemp(prefix="ojp32_m7_resource_home_"))
    os.environ["OPENJARVIS_HOME"] = str(home)
    os.environ["OPENJARVIS_API_KEY"] = ""
    os.environ["OPENJARVIS_ANALYTICS_ENABLED"] = "false"
    os.environ.setdefault("PYTHONUTF8", "1")

    before_cfg = config_fingerprint()
    errors: list[str] = []

    import sys as _sys

    if str(ROOT) not in _sys.path:
        _sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)

    from openjarvis.system.resource_manager import (
        ResourceBusy,
        ResourceExhausted,
        ResourceManager,
        ResourcePolicy,
        get_resource_manager,
        reset_resource_manager,
    )

    # 1. Existing resource component inventory (read-only).
    inventory = []
    for rel, symbols in [
        ("src/openjarvis/security/rate_limiter.py", ["RateLimiter", "TokenBucket"]),
        ("src/openjarvis/orchestration/residency.py", ["ResidencyProbe", "read_vram"]),
        ("src/openjarvis/observability/performance.py", ["build_performance_summary"]),
        ("src/openjarvis/server/request_guards.py", ["HttpRateLimitMiddleware", "RequestSizeLimitMiddleware"]),
        ("src/openjarvis/orchestration/coordinator.py", ["max_parallel"]),
        ("src/openjarvis/agents/team_presets.py", ["max_parallel"]),
        ("src/openjarvis/system/resource_manager.py", ["ResourceManager", "ResourcePolicy"]),
    ]:
        p = ROOT / rel
        raw = p.read_bytes()
        text = raw.decode("utf-8")
        inventory.append(
            {
                "path": rel,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "symbols_present": {s: (s in text) for s in symbols},
            }
        )

    # 2. Real read-only snapshot through the process-wide manager.
    reset_resource_manager()
    manager = get_resource_manager()
    snap = manager.snapshot(force=True)
    policy_dict = manager.policy.to_dict()

    # 3. Deterministic admission/policy checks with injected probes.
    def healthy_memory():
        return {"total_mb": 16000.0, "available_mb": 4096.0, "used_mb": 11904.0, "percent": 75.0}

    def low_memory():
        return {"total_mb": 16000.0, "available_mb": 500.0, "used_mb": 15500.0, "percent": 97.0}

    def healthy_vram():
        return {"total_mb": 4096.0, "used_mb": 1024.0, "free_mb": 3072.0, "source": "stub"}

    bound_mgr = ResourceManager(
        ResourcePolicy(max_parallel=2),
        cpu_probe=lambda: {"percent": 5.0, "count": 4},
        memory_probe=healthy_memory,
        vram_probe=healthy_vram,
    )
    lock = threading.Lock()
    active = 0
    observed_max = 0
    barrier = threading.Barrier(4)

    def worker():
        nonlocal active, observed_max
        barrier.wait(timeout=5)
        with bound_mgr.admit(timeout=5):
            with lock:
                active += 1
                observed_max = max(observed_max, active)
            time.sleep(0.12)
            with lock:
                active -= 1

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    concurrency_snap = bound_mgr.snapshot(force=True)["concurrency"]

    timeout_busy = False
    single = ResourceManager(
        ResourcePolicy(max_parallel=1),
        cpu_probe=lambda: {"percent": 1.0, "count": 4},
        memory_probe=healthy_memory,
        vram_probe=healthy_vram,
    )
    with single.admit():
        try:
            with single.admit(timeout=0.05):
                pass
        except ResourceBusy:
            timeout_busy = True

    low_rejected = False
    low_mgr = ResourceManager(
        ResourcePolicy(),
        cpu_probe=lambda: {"percent": 1.0, "count": 4},
        memory_probe=low_memory,
        vram_probe=healthy_vram,
    )
    try:
        with low_mgr.admit():
            pass
    except ResourceExhausted:
        low_rejected = True

    def boom():
        raise RuntimeError("probe failure")

    safe_mgr = ResourceManager(
        ResourcePolicy(), cpu_probe=boom, memory_probe=boom, vram_probe=boom
    )
    safe_snap = safe_mgr.snapshot(force=True)
    safe_admitted = False
    try:
        with safe_mgr.admit():
            safe_admitted = True
    except Exception:
        safe_admitted = False

    # 4. HTTP endpoint check with real create_app + stub engine (in-process).
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from openjarvis.core.config import JarvisConfig
    from openjarvis.server.app import create_app

    engine = MagicMock()
    engine.engine_id = "probe"
    engine.health.return_value = True
    engine.list_models.return_value = ["isolated-probe-model"]
    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    app = create_app(engine, "isolated-probe-model", config=cfg)
    client = TestClient(app)
    api_response = client.get("/v1/resources")
    api_payload = api_response.json() if api_response.status_code == 200 else {}
    api_refresh = client.get("/v1/resources?refresh=true")
    reset_resource_manager()

    after_cfg = config_fingerprint()

    checks = {
        "inventory_components_present": all(
            item["bytes"] > 0 and all(item["symbols_present"].values())
            for item in inventory
        ),
        "snapshot_schema": snap.get("schema_version") == 1,
        "snapshot_pressure_valid": snap.get("pressure") in {"low", "moderate", "high", "unknown"},
        "snapshot_sections": all(k in snap for k in ("cpu", "memory", "vram", "concurrency", "policy")),
        "policy_bounds": (
            1 <= policy_dict["max_parallel"] <= 16
            and policy_dict["min_free_ram_mb"] >= 0
            and policy_dict["target_free_ram_mb"] >= policy_dict["min_free_ram_mb"]
        ),
        "real_memory_probed": snap["memory"]["available_mb"] is not None,
        "concurrency_bounded": observed_max <= 2 and observed_max == 2,
        "concurrency_released": concurrency_snap["active"] == 0 and concurrency_snap["peak"] == 2,
        "timeout_busy": timeout_busy,
        "low_memory_rejected": low_rejected,
        "probe_failure_safe": (
            safe_snap["pressure"] == "unknown"
            and safe_snap["memory"]["headroom"] == "unknown"
            and safe_admitted
        ),
        "api_200": api_response.status_code == 200,
        "api_schema": (
            api_payload.get("schema_version") == 1
            and "concurrency" in api_payload
            and "policy" in api_payload
        ),
        "api_refresh_200": api_refresh.status_code == 200,
        "live_config_unchanged": before_cfg == after_cfg,
    }
    verdict = "PASS" if all(checks.values()) else "FAIL"

    result = {
        "verdict": verdict,
        "scope": "isolated OPENJARVIS_HOME, in-process TestClient, read-only psutil/VRAM probes; live services/config untouched",
        "errors": errors,
        "checks": checks,
        "inventory": inventory,
        "real_snapshot": snap,
        "policy": policy_dict,
        "admission": {
            "observed_max_concurrent": observed_max,
            "peak": concurrency_snap["peak"],
            "active_after": concurrency_snap["active"],
            "timeout_busy": timeout_busy,
            "low_memory_rejected": low_rejected,
            "probe_failure_safe": safe_admitted,
        },
        "api": {"status": api_response.status_code, "payload": api_payload},
        "live_config_before": before_cfg,
        "live_config_after": after_cfg,
        "live_config_unchanged": before_cfg == after_cfg,
    }
    text = json.dumps(result, indent=2)
    if out_path is not None:
        out_path.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({"verdict": verdict, "checks": checks, "real_snapshot": snap, "admission": result["admission"]}, indent=2))
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
