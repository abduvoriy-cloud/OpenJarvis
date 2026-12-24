from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
EV = Path(__file__).resolve().parent
LOG = EV / "pytest_failed_rerun.txt"
OUT = EV / "pytest_failed_rerun.json"

TESTS = [
    "tests/cli/test_serve_confirm_callback.py::test_confirm_callback_waits_for_gui_approval",
    "tests/mcp/test_plugin_contract.py::TestPilotDiscovery::test_pilot_tools_visible_in_registry_and_undeclared_rejected",
    "tests/integration/test_live_http_execution.py::test_live_http_reports_a_tool_failure_instead_of_hiding_it",
    "tests/integration/test_live_http_execution.py::test_live_http_blocked_step_is_reported_with_a_blocked_receipt",
    "tests/tools/test_app_intel.py::test_engine_is_callable_and_returns_context",
    "tests/tools/test_tool_contract_matrix.py::test_generated_matrix_document_is_in_sync",
    "tests/vision/test_latency_reliability.py::test_desktop_backend_capture_region_validation_and_script_replacement",
]

env = os.environ.copy()
env["PYTHONIOENCODING"] = "utf-8"
results = []
lines = [f"started_at_utc={datetime.now(timezone.utc).isoformat()}"]
for nodeid in TESTS:
    cmd = [sys.executable, "-X", "utf8", "-m", "pytest", nodeid, "-q", "--tb=short", "-p", "no:xdist"]
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    tail = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-12:]
    results.append({
        "nodeid": nodeid,
        "returncode": proc.returncode,
        "passed": proc.returncode == 0,
        "tail": tail,
    })
    lines.append("")
    lines.append("=" * 78)
    lines.append(nodeid)
    lines.append(f"returncode={proc.returncode}")
    lines.append(proc.stdout)
    if proc.stderr.strip():
        lines.append("--- stderr ---")
        lines.append(proc.stderr)

LOG.write_text("\n".join(lines), encoding="utf-8")
summary = {
    "mission": "OJ-P13-M02",
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "mode": "sequential standalone rerun without xdist of the 7 formerly failing nodeids after root-cause fixes",
    "total": len(results),
    "passed": sum(1 for r in results if r["passed"]),
    "failed": sum(1 for r in results if not r["passed"]),
    "results": results,
}
OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({
    "total": summary["total"],
    "passed": summary["passed"],
    "failed": summary["failed"],
    "results": [
        {"nodeid": r["nodeid"], "returncode": r["returncode"], "tail": r["tail"][-2:]}
        for r in results
    ],
}, ensure_ascii=False, indent=2))
