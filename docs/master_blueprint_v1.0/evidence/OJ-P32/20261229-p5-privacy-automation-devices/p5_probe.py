"""OJ-P32-M05 isolated probe: privacy routing, reminders, A2A pairing/PWA handoff.

Runs entirely in-process with temporary storage and a fake system; no live
services, no network sockets, no live config/credential edits.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from fastapi.testclient import TestClient

from openjarvis.a2a.devices import DeviceRegistry
from openjarvis.a2a.http import create_a2a_app
from openjarvis.a2a.protocol import AgentCard
from openjarvis.a2a.server import A2AServer
from openjarvis.intelligence import pipeline as pipeline_module
from openjarvis.intelligence.model_health import ModelHealthRegistry
from openjarvis.intelligence.pipeline import IntelligencePipeline
from openjarvis.intelligence.understanding import understand
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.scheduler.scheduler import ScheduledTask, TaskScheduler
from openjarvis.scheduler.store import SchedulerStore

LIVE_CONFIG = Path.home() / ".openjarvis" / "config.toml"


def config_fingerprint() -> dict:
    if not LIVE_CONFIG.exists():
        return {"exists": False}
    data = LIVE_CONFIG.read_bytes()
    return {
        "exists": True,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


class _FakeSystem:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def ask(self, prompt: str, **kwargs) -> str:
        self.prompts.append(prompt)
        return f"answered:{prompt}"


def _privacy_candidates() -> list[ModelCapabilities]:
    return [
        ModelCapabilities(
            model_id="qwen3.5:2b",
            engine_key="ollama",
            local=True,
            context_length=8192,
            parameter_count_b=2.0,
            supports_tools=True,
            source="probe",
        ),
        ModelCapabilities(
            model_id="cloud-big",
            engine_key="cloud",
            local=False,
            context_length=128000,
            parameter_count_b=100.0,
            supports_tools=True,
            source="probe",
        ),
    ]


def probe_privacy() -> dict:
    secrets = {
        "sk-proj-ABCDEFGHIJKLMNOP123456": "api_key",
        "ghp_ABCDEFGHIJKLMNOPQRSTUVWX1234567890": "github_token",
        "AKIAABCDEFGHIJKLMNOP": "aws_access_key",
        "password=hunter2": "secret_assignment",
        "-----BEGIN RSA PRIVATE KEY-----": "private_key_block",
        "Bearer abcdefghijklmnopqrstuvwxyz123456": "bearer_token",
        "xoxb-1234567890-abcdef": "slack_token",
        "AIza" + "A" * 35: "google_api_key",
    }
    secret_cases = []
    for secret, label in secrets.items():
        reading = understand("Use the cloud to check this: " + secret)
        constraint = reading.constraint("sensitive_data")
        serialized = json.dumps(reading.to_dict(), ensure_ascii=False)
        secret_cases.append(
            {
                "label": label,
                "allow_cloud": reading.requirements.allow_cloud,
                "constraint_found": constraint is not None,
                "evidence": constraint.evidence if constraint else "",
                "secret_redacted": secret not in serialized,
            }
        )

    plain = understand("Summarise this, use the cloud")
    local_only = understand("Use the cloud but local only")
    no_network = understand("Use openai with no network access")

    original = pipeline_module.available_models
    pipeline_module.available_models = lambda engine, key="": _privacy_candidates()
    try:
        health = ModelHealthRegistry()
        pipeline = IntelligencePipeline(
            engine=object(),
            model="qwen3.5:2b",
            engine_key="ollama",
            health=health,
        )
        secret_prepared = pipeline.prepare(
            "Use the cloud to summarise this: sk-proj-ABCDEFGHIJKLMNOP123456"
        )
        plain_prepared = pipeline.prepare("Use the cloud to summarise this text")
        local_prepared = pipeline.prepare("Use the cloud, local only please")
    finally:
        pipeline_module.available_models = original

    def rejected(decision: dict) -> list:
        return [(item["model"], item["reason"]) for item in decision["rejected"]]

    secret_decision = secret_prepared.routing["decision"]
    plain_decision = plain_prepared.routing["decision"]
    local_decision = local_prepared.routing["decision"]

    return {
        "secret_cases": secret_cases,
        "plain_explicit_cloud_allowed": plain.requirements.allow_cloud is True,
        "local_only_blocks_cloud": (
            local_only.requirements.allow_cloud is False
            and local_only.constraint("sensitive_data") is None
        ),
        "no_network_blocks_cloud": no_network.requirements.allow_cloud is False,
        "pipeline_secret_allow_cloud": secret_prepared.understanding.requirements.allow_cloud,
        "pipeline_secret_model": secret_decision["model"],
        "pipeline_secret_cloud_rejected": (
            "cloud-big",
            "cloud model while local-only",
        )
        in rejected(secret_decision),
        "pipeline_plain_allow_cloud": plain_prepared.understanding.requirements.allow_cloud,
        "pipeline_plain_cloud_considered": "cloud-big"
        not in [m for m, _ in rejected(plain_decision)],
        "pipeline_local_only_model": local_decision["model"],
        "pipeline_local_only_cloud_rejected": (
            "cloud-big",
            "cloud model while local-only",
        )
        in rejected(local_decision),
    }


def probe_scheduler(tmp: Path) -> dict:
    db = tmp / "scheduler.db"
    now = time.time()
    due = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - 5))
    callback: list[tuple[str, str]] = []
    system = _FakeSystem()
    store = SchedulerStore(str(db))
    try:
        store.save_task(
            {
                "id": "rem-p5",
                "prompt": "take the bins out",
                "schedule_type": "once",
                "schedule_value": due,
                "status": "active",
                "next_run": due,
                "metadata": {"kind": "reminder"},
            }
        )
        store.save_task(
            {
                "id": "task-p5",
                "prompt": "summarise the news",
                "schedule_type": "once",
                "schedule_value": due,
                "status": "active",
                "next_run": due,
                "metadata": {},
            }
        )
        sched = TaskScheduler(
            store,
            system=system,
            on_reminder=lambda tid, text: callback.append((tid, text)),
        )
        sched._execute_task(ScheduledTask.from_dict(store.get_task("rem-p5")))
        sched._execute_task(ScheduledTask.from_dict(store.get_task("task-p5")))
        rem_logs = store.get_run_logs("rem-p5")
        task_logs = store.get_run_logs("task-p5")
        rem_status = store.get_task("rem-p5")["status"]
        task_status = store.get_task("task-p5")["status"]
    finally:
        store.close()

    reopened = SchedulerStore(str(db))
    try:
        persisted_rem_logs = reopened.get_run_logs("rem-p5")
        persisted_status = reopened.get_task("rem-p5")["status"]
    finally:
        reopened.close()

    return {
        "reminder_callback": callback,
        "reminder_log_success": rem_logs[0]["success"] if rem_logs else 0,
        "reminder_status": rem_status,
        "reminder_persisted_after_reopen": bool(persisted_rem_logs)
        and persisted_status == "completed",
        "ordinary_prompt": system.prompts,
        "ordinary_log_success": task_logs[0]["success"] if task_logs else 0,
        "ordinary_status": task_status,
        "ordinary_did_not_trigger_reminder": len(callback) == 1,
    }


def probe_a2a(tmp: Path) -> dict:
    db = tmp / "devices.db"
    registry = DeviceRegistry(str(db))
    try:
        device, token = registry.pair("iPhone PWA")
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        wal = Path(str(db) + "-wal")
        raw = db.read_bytes() + (wal.read_bytes() if wal.exists() else b"")
        auth_ok = registry.authenticate(token)
        auth_wrong = registry.authenticate("wrong-token")
        stored_plaintext = token.encode("utf-8") in raw
        con = sqlite3.connect(str(db))
        try:
            rows = con.execute("SELECT token_hash FROM a2a_devices").fetchall()
        finally:
            con.close()
        stored_hash_present = any(row[0] == token_hash for row in rows)
        devices_before = [d.to_dict() for d in registry.list()]
        revoked = registry.revoke(device.device_id)
        auth_after_revoke = registry.authenticate(token)
        devices_after = [d.to_dict() for d in registry.list()]
    finally:
        registry.close()

    node_token = token
    server = A2AServer(
        AgentCard(
            name="P5 Probe Node",
            description="isolated pairing/handoff probe",
            url="http://node.local",
        ),
        handler=lambda text: f"echo:{text}",
        auth_token=node_token,
    )
    client = TestClient(create_a2a_app(server))
    root = client.get("/")
    manifest = client.get("/manifest.webmanifest")
    sw = client.get("/sw.js")
    icon = client.get("/icons/icon-192.png")
    card = client.get("/.well-known/agent.json")
    denied = client.post(
        "/a2a/tasks",
        json={
            "jsonrpc": "2.0",
            "id": "p5-denied",
            "method": "tasks/send",
            "params": {"input": "hi"},
        },
    )
    allowed = client.post(
        "/a2a/tasks",
        headers={"Authorization": f"Bearer {node_token}"},
        json={
            "jsonrpc": "2.0",
            "id": "p5-handoff",
            "method": "tasks/send",
            "params": {
                "input": "salom",
                "message": {"role": "user", "parts": [{"text": "salom"}]},
            },
        },
    )
    allowed_body = allowed.json()
    result = allowed_body.get("result", {})
    manifest_body = manifest.json() if manifest.status_code == 200 else {}
    sw_text = sw.text
    root_text = root.text

    return {
        "paired_device_name": device.name,
        "token_length": len(token),
        "auth_ok": auth_ok,
        "auth_wrong_rejected": auth_wrong is False,
        "stored_plaintext_token": stored_plaintext,
        "stored_hash_present": stored_hash_present,
        "devices_before_count": len(devices_before),
        "revoked": revoked,
        "auth_after_revoke_rejected": auth_after_revoke is False,
        "devices_after_revoked": devices_after[0]["revoked"] if devices_after else None,
        "pwa_root_status": root.status_code,
        "pwa_root_viewport": 'name="viewport"' in root_text,
        "pwa_root_manifest_link": 'href="/manifest.webmanifest"' in root_text,
        "pwa_root_leaks_token": node_token in root_text,
        "pwa_manifest_status": manifest.status_code,
        "pwa_manifest_name": manifest_body.get("name"),
        "pwa_manifest_display": manifest_body.get("display"),
        "pwa_manifest_start_url": manifest_body.get("start_url"),
        "pwa_manifest_icons": sorted(
            {item.get("sizes", "") for item in manifest_body.get("icons", [])}
        ),
        "pwa_sw_status": sw.status_code,
        "pwa_sw_caches_shell": '"/"' in sw_text,
        "pwa_sw_skips_a2a": 'url.pathname.startsWith("/a2a/")' in sw_text,
        "pwa_sw_leaks_authorization": "Authorization" in sw_text,
        "pwa_sw_leaks_token": node_token in sw_text,
        "pwa_icon_status": icon.status_code,
        "pwa_icon_png_magic": icon.content.startswith(b"\x89PNG\r\n\x1a\n"),
        "pwa_icon_width": int.from_bytes(icon.content[16:20], "big")
        if icon.status_code == 200 and len(icon.content) >= 24
        else 0,
        "pwa_icon_height": int.from_bytes(icon.content[20:24], "big")
        if icon.status_code == 200 and len(icon.content) >= 24
        else 0,
        "agent_card_status": card.status_code,
        "agent_card_name": card.json().get("name") if card.status_code == 200 else "",
        "tasks_without_token_status": denied.status_code,
        "tasks_with_token_status": allowed.status_code,
        "handoff_state": result.get("state"),
        "handoff_output": result.get("output"),
    }


def _all_true_keys(section: dict, keys: list[str]) -> dict:
    return {key: bool(section.get(key)) for key in keys}


def main() -> int:
    out_path = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).with_name("p5_probe.json")
    )
    before = config_fingerprint()
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    errors: list[str] = []
    privacy: dict = {}
    scheduler: dict = {}
    a2a: dict = {}
    with tempfile.TemporaryDirectory(prefix="ojp32-p5-") as td:
        tmp = Path(td)
        try:
            privacy = probe_privacy()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"privacy: {exc!r}")
        try:
            scheduler = probe_scheduler(tmp)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"scheduler: {exc!r}")
        try:
            a2a = probe_a2a(tmp)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"a2a: {exc!r}")

    secret_cases_ok = bool(privacy.get("secret_cases")) and all(
        case["allow_cloud"] is False
        and case["constraint_found"]
        and case["evidence"] == case["label"]
        and case["secret_redacted"]
        for case in privacy.get("secret_cases", [])
    )
    checks = {
        "privacy_secret_cases_ok": secret_cases_ok,
        "privacy_plain_explicit_cloud_allowed": privacy.get(
            "plain_explicit_cloud_allowed"
        )
        is True,
        "privacy_local_only_blocks_cloud": privacy.get(
            "local_only_blocks_cloud"
        )
        is True,
        "privacy_no_network_blocks_cloud": privacy.get(
            "no_network_blocks_cloud"
        )
        is True,
        "privacy_pipeline_secret_allow_cloud": privacy.get(
            "pipeline_secret_allow_cloud"
        )
        is False,
        "privacy_pipeline_secret_model_local": privacy.get("pipeline_secret_model")
        == "qwen3.5:2b",
        "privacy_pipeline_secret_cloud_rejected": privacy.get(
            "pipeline_secret_cloud_rejected"
        )
        is True,
        "privacy_pipeline_plain_allow_cloud": privacy.get(
            "pipeline_plain_allow_cloud"
        )
        is True,
        "privacy_pipeline_plain_cloud_considered": privacy.get(
            "pipeline_plain_cloud_considered"
        )
        is True,
        "privacy_pipeline_local_only_model_local": privacy.get(
            "pipeline_local_only_model"
        )
        == "qwen3.5:2b",
        "privacy_pipeline_local_only_cloud_rejected": privacy.get(
            "pipeline_local_only_cloud_rejected"
        )
        is True,
        "scheduler_reminder_callback_delivered": scheduler.get("reminder_callback")
        == [("rem-p5", "take the bins out")],
        "scheduler_reminder_logged_completed": scheduler.get("reminder_log_success") == 1
        and scheduler.get("reminder_status") == "completed",
        "scheduler_reminder_persisted": scheduler.get(
            "reminder_persisted_after_reopen"
        )
        is True,
        "scheduler_ordinary_task_ran_via_system": scheduler.get("ordinary_prompt")
        == ["summarise the news"]
        and scheduler.get("ordinary_log_success") == 1
        and scheduler.get("ordinary_status") == "completed",
        "scheduler_ordinary_no_reminder_callback": scheduler.get(
            "ordinary_did_not_trigger_reminder"
        )
        is True,
        **{
            "a2a_" + key: value
            for key, value in _all_true_keys(
                a2a,
                [
                    "auth_ok",
                    "auth_wrong_rejected",
                    "stored_hash_present",
                    "revoked",
                    "auth_after_revoke_rejected",
                    "pwa_root_viewport",
                    "pwa_root_manifest_link",
                    "pwa_sw_caches_shell",
                    "pwa_sw_skips_a2a",
                    "pwa_icon_png_magic",
                ],
            ).items()
        },
        "a2a_token_not_stored_plaintext": a2a.get("stored_plaintext_token") is False,
        "a2a_token_not_leaked_in_pwa": a2a.get("pwa_root_leaks_token") is False
        and a2a.get("pwa_sw_leaks_token") is False
        and a2a.get("pwa_sw_leaks_authorization") is False,
        "a2a_pwa_assets_served": a2a.get("pwa_root_status") == 200
        and a2a.get("pwa_manifest_status") == 200
        and a2a.get("pwa_sw_status") == 200
        and a2a.get("pwa_icon_status") == 200
        and a2a.get("pwa_icon_width") == 192
        and a2a.get("pwa_icon_height") == 192,
        "a2a_manifest_installable": a2a.get("pwa_manifest_display") == "standalone"
        and a2a.get("pwa_manifest_start_url") == "/"
        and {"192x192", "512x512"} <= set(a2a.get("pwa_manifest_icons") or []),
        "a2a_agent_card_ok": a2a.get("agent_card_status") == 200
        and a2a.get("agent_card_name") == "P5 Probe Node",
        "a2a_tasks_require_token": a2a.get("tasks_without_token_status") == 401,
        "a2a_handoff_round_trip": a2a.get("tasks_with_token_status") == 200
        and a2a.get("handoff_state") == "completed"
        and a2a.get("handoff_output") == "echo:salom",
        "a2a_device_revoked_and_listed": a2a.get("devices_before_count") == 1
        and a2a.get("devices_after_revoked") in (1, True),
        "no_probe_errors": not errors,
    }
    after = config_fingerprint()
    result = {
        "mission": "OJ-P32-M05",
        "started_at": started,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "live_config_before": before,
        "live_config_after": after,
        "live_config_unchanged": before == after,
        "privacy": privacy,
        "scheduler": scheduler,
        "a2a": a2a,
        "errors": errors,
        "checks": checks,
        "verdict": "PASS"
        if all(checks.values()) and before == after
        else "FAIL",
    }
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": result["verdict"], "error": errors[0] if errors else None, "checks": checks}, ensure_ascii=False))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
