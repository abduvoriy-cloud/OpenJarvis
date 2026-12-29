"""Isolated OJ-P32-M03 probe for Agent Center team presets."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
TMP = Path(r"C:\Users\i7\AppData\Local\Temp\opencode")
HOME = TMP / "ojp32-p3-home"
HOME.mkdir(parents=True, exist_ok=True)
(HOME / "config.toml").write_text(
    '[agent_manager]\nenabled = true\n\n[engine]\ndefault = "ollama"\n',
    encoding="utf-8",
)
os.environ["OPENJARVIS_HOME"] = str(HOME)

from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.agents import team_presets as tp
from openjarvis.agents.manager import AgentManager
from openjarvis.server.agent_manager_routes import create_agent_manager_router
from openjarvis.templates.agent_templates import discover_templates


catalog = tp.get_team_catalog()
discovered = sorted(tpl.name for tpl in discover_templates())
role_ids = [r["id"] for r in catalog["roles"]]
preset_ids = [p["id"] for p in catalog["presets"]]
mapped = set()
for role in catalog["roles"]:
    mapped.add(role["primary_template"])
    mapped.update(role["supporting_templates"])

# Parallel receipt with a barrier so the measurement proves concurrency.
roles = ("main", "planning", "browser")
barrier = threading.Barrier(len(roles), timeout=5)
thread_names: list[str] = []
lock = threading.Lock()


def parallel_executor(role_task):
    with lock:
        thread_names.append(threading.current_thread().name)
    barrier.wait()
    time.sleep(0.08)
    return {"output": f"team contribution from {role_task.role.id}", "sources": ["probe"]}


parallel_receipt = tp.run_team(
    "personal-assistant",
    "Probe parallel team execution",
    parallel_executor,
    role_ids=roles,
    max_parallel=3,
    team_id="team-probe-parallel",
)

# Independent verifier receipt (JSON verdict).
def verified_executor(role_task):
    return {"output": f"observed claim from {role_task.role.id}"}


verifier_calls: list[dict] = []


def fake_verifier(vt):
    verifier_calls.append(
        {
            "team_id": vt.team_id,
            "has_task": "Probe verifier" in vt.prompt,
            "roles": [o["role_id"] for o in vt.role_outputs],
            "prompt_chars": len(vt.prompt),
        }
    )
    return json.dumps(
        {"status": "passed", "summary": "two role outputs align", "issues": []}
    )


verifier_receipt = tp.run_team(
    "personal-assistant",
    "Probe verifier",
    verified_executor,
    verifier=fake_verifier,
    role_ids=["main", "knowledge"],
    max_parallel=2,
    team_id="team-probe-verifier",
)

# API + manager + fake engine path.
db_path = HOME / "agents.db"
if db_path.exists():
    db_path.unlink()
mgr = AgentManager(db_path=str(db_path))
app = FastAPI()
for router in create_agent_manager_router(mgr):
    app.include_router(router)
client = TestClient(app)


class FakeEngine:
    def __init__(self):
        self.calls = 0
        self.lock = threading.Lock()

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kwargs):
        with self.lock:
            self.calls += 1
        system = messages[0].content or ""
        user = messages[1].content or ""
        if "independent cross-check verifier" in system:
            return {"content": '{"status":"passed","summary":"API roles agree","issues":[]}'}
        match = re.search(r"\(([a-z]+)\)", user)
        role_id = match.group(1) if match else "unknown"
        time.sleep(0.04)
        return {"content": f"API contribution from {role_id}"}

    def list_models(self):
        return ["probe-fake-model"]


engine = FakeEngine()
app.state.engine = engine
app.state.model = "probe-fake-model"

cat_resp = client.get("/v1/agents/team/catalog")
inst_resp = client.post(
    "/v1/agents/team/presets/engineering-squad/instantiate",
    json={
        "name_prefix": "Probe",
        "task": "Probe instantiate",
        "role_ids": ["main", "coding", "security"],
    },
)
run_resp = client.post(
    "/v1/agents/team/presets/research-squad/run",
    json={"task": "Probe API run", "role_ids": ["main", "research", "knowledge"], "max_parallel": 2},
)
plan_resp = client.post(
    "/v1/agents/team/presets/personal-assistant/plan",
    json={"task": "Probe plan", "role_ids": ["main", "browser"], "max_parallel": 2},
)
managed_resp = client.get("/v1/managed-agents")

# Frontend bundle contains the Agent Teams panel. Vite writes the desktop
# bundle into the server package's static directory (not frontend/dist).
dist_dir = ROOT / "src" / "openjarvis" / "server" / "static"
dist_assets = sorted(dist_dir.glob("assets/index-*.js")) if dist_dir.is_dir() else []
bundle_text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in dist_assets)
bundle_has_agent_teams = "Agent Teams" in bundle_text
bundle_has_run_check = "Run check" in bundle_text and "Create agents" in bundle_text
bundle_has_team_api = "/v1/agents/team/catalog" in bundle_text

live_cfg = Path(r"C:\Users\i7\.openjarvis\config.toml")
live_bytes = live_cfg.read_bytes()
live_sha = hashlib.sha256(live_bytes).hexdigest()

summary = {
    "mission": "OJ-P32-M03 Agent Center 10-role team presets + parallel cross-check",
    "probe_isolated_home": str(HOME),
    "live_config_bytes": len(live_bytes),
    "live_config_sha256": live_sha,
    "live_config_unchanged_expected": len(live_bytes) == 3358
    and live_sha == "7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee",
    "roles_count": len(catalog["roles"]),
    "role_ids": role_ids,
    "preset_ids": preset_ids,
    "discovered_templates": discovered,
    "all_builtin_templates_mapped": sorted(mapped) == discovered,
    "unmapped_templates": sorted(set(discovered) - mapped),
    "parallel_receipt": {
        "status": parallel_receipt["status"],
        "wall_ms": parallel_receipt["wall_ms"],
        "sum_role_ms": parallel_receipt["sum_role_ms"],
        "max_parallel": parallel_receipt["max_parallel"],
        "overlap_observed": parallel_receipt["overlap_observed"],
        "parallel_groups": parallel_receipt["parallel_groups"],
        "worker_threads": len(set(thread_names)),
        "role_durations_ms": [
            {"role_id": r["role_id"], "duration_ms": r["duration_ms"], "status": r["status"]}
            for r in parallel_receipt["roles"]
        ],
        "verification": {
            "status": parallel_receipt["verification"]["status"],
            "kind": parallel_receipt["verification"]["kind"],
            "independent": parallel_receipt["verification"]["independent"],
        },
    },
    "independent_verifier_receipt": {
        "status": verifier_receipt["status"],
        "verifier_calls": verifier_calls,
        "verification": verifier_receipt["verification"],
    },
    "api": {
        "catalog_status": cat_resp.status_code,
        "catalog_roles": len(cat_resp.json().get("roles", [])),
        "plan_status": plan_resp.status_code,
        "plan_role_count": plan_resp.json().get("role_count") if plan_resp.status_code == 200 else None,
        "instantiate_status": inst_resp.status_code,
        "instantiate_agents": len(inst_resp.json().get("agents", [])) if inst_resp.status_code == 200 else None,
        "managed_agents_total": len(managed_resp.json().get("agents", [])) if managed_resp.status_code == 200 else None,
        "run_status": run_resp.status_code,
        "run_receipt_status": run_resp.json().get("status") if run_resp.status_code == 200 else None,
        "run_verification": run_resp.json().get("verification") if run_resp.status_code == 200 else None,
        "run_roles": [r["role_id"] for r in run_resp.json().get("roles", [])] if run_resp.status_code == 200 else None,
        "fake_engine_calls": engine.calls,
    },
    "frontend_build": {
        "dist_dir_exists": dist_dir.is_dir(),
        "js_assets": len(dist_assets),
        "bundle_has_agent_teams": bundle_has_agent_teams,
        "bundle_has_run_check": bundle_has_run_check,
        "bundle_has_team_api": bundle_has_team_api,
        "bundle_files": [p.name for p in dist_assets],
    },
    "receipts": {
        "parallel": parallel_receipt,
        "verifier": verifier_receipt,
        "api_run": run_resp.json() if run_resp.status_code == 200 else run_resp.text[:500],
    },
}

OUT = TMP / "ojp32_p3_probe.json"
OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: v for k, v in summary.items() if k != "receipts"}, ensure_ascii=False, indent=2))
mgr.close()