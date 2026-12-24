"""Isolated MCP pilot probe for OJ-P11-M02.

Runs a real stdio MCP server subprocess (pilot_server.py) through
``load_mcp_tools_from_config`` inside a temporary OPENJARVIS_HOME, then drives
ToolExecutor gates: registry/allowlist, schema validation, approval prompt,
receipt log, capability policy, crash and timeout isolation.

The pilot server is a local fixture (simulated plugin): no network, no
credentials, and the production config is never touched.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

EVIDENCE_DIR = Path(__file__).resolve().parent
LOG_LINES: List[str] = []
APPROVAL_LOG: List[Dict[str, Any]] = []
CHECKS: List[Dict[str, Any]] = []


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def log(message: str) -> None:
    line = f"[{_now()}] {message}"
    LOG_LINES.append(line)
    print(line)


def check(name: str, passed: bool, detail: Any = None) -> None:
    CHECKS.append({"name": name, "passed": bool(passed), "detail": detail})
    log(f"CHECK {name}: {'PASS' if passed else 'FAIL'} ({detail})")


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except TypeError:
        return repr(value)


def _summary(result: Any) -> Dict[str, Any]:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    keep = {
        key: _jsonable(metadata.get(key))
        for key in (
            "blocked",
            "refusal",
            "failure_category",
            "mcp_error",
            "schema_validation_failed",
            "confirmation",
            "confirmation_id",
        )
        if key in metadata
    }
    receipt = getattr(result, "verification_receipt", None)
    receipt_id = None
    if receipt is not None:
        if isinstance(receipt, dict):
            receipt_id = receipt.get("receipt_id") or receipt.get("id")
        else:
            receipt_id = getattr(receipt, "receipt_id", None) or getattr(
                receipt, "id", None
            )
    return {
        "success": bool(result.success),
        "content": str(result.content)[:240],
        "metadata": keep,
        "receipt_id": _jsonable(receipt_id),
    }


def main() -> int:
    temp_root = Path(tempfile.mkdtemp(prefix="openjarvis-p11m02-"))
    isolated_home = temp_root / "home"
    state_dir = temp_root / "state"
    os.environ["OPENJARVIS_HOME"] = str(isolated_home)
    os.environ["PILOT_STATE_DIR"] = str(state_dir)

    from openjarvis.core.config import MCPConfig
    from openjarvis.core.paths import get_config_dir
    from openjarvis.core.types import ToolCall
    from openjarvis.mcp.loader import load_mcp_tools_from_config
    from openjarvis.security.capabilities import CapabilityPolicy
    from openjarvis.tools._stubs import ToolExecutor

    config_dir = get_config_dir()
    config_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        EVIDENCE_DIR / "pilot_manifest.json",
        config_dir / "pilot_manifest.json",
    )

    raw_config = json.loads(
        (EVIDENCE_DIR / "pilot_config.json").read_text(encoding="utf-8")
    )
    servers = []
    for server in raw_config["servers"]:
        resolved = dict(server)
        # The evidence config uses portable placeholders; resolve them to the
        # current interpreter and fixture path at probe time.
        resolved["command"] = sys.executable
        resolved["args"] = [
            "-X",
            "utf8",
            str(EVIDENCE_DIR / "pilot_server.py"),
        ]
        servers.append(resolved)

    log(
        f"isolated OPENJARVIS_HOME={isolated_home} config_dir={config_dir} "
        f"command={sys.executable}"
    )
    mcp_cfg = MCPConfig(enabled=True, servers=json.dumps(servers))
    tools, clients = load_mcp_tools_from_config(mcp_cfg, config_dir=config_dir)
    log(f"discovered {len(tools)} tools, {len(clients)} client(s)")

    registry = {
        "tools": [
            {
                "name": tool.spec.name,
                "description": tool.spec.description,
                "risk": tool.spec.metadata.get("risk"),
                "requires_confirmation": tool.spec.requires_confirmation,
                "timeout_seconds": tool.spec.timeout_seconds,
                "required_capabilities": list(tool.spec.required_capabilities),
                "is_local": bool(tool.is_local),
                "metadata": {
                    key: _jsonable(value)
                    for key, value in tool.spec.metadata.items()
                },
            }
            for tool in tools
        ]
    }
    (EVIDENCE_DIR / "pilot_registry.json").write_text(
        json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    names = sorted(tool.spec.name for tool in tools)
    check(
        "registry_declared_tools_only",
        names == ["pilot_crash", "pilot_echo", "pilot_note", "pilot_slow"],
        names,
    )
    by_name = {tool.spec.name: tool for tool in tools}
    echo_spec = by_name["pilot_echo"].spec if "pilot_echo" in by_name else None
    check(
        "adapter_untrusted_metadata",
        echo_spec is not None
        and echo_spec.metadata.get("untrusted") is True
        and echo_spec.metadata.get("plugin") == "pilot-local"
        and echo_spec.metadata.get("plugin_version") == "1.0.0"
        and by_name["pilot_echo"].is_local is False,
        echo_spec.metadata if echo_spec is not None else None,
    )

    def call(name: str, arguments: Dict[str, Any]) -> ToolCall:
        return ToolCall(
            id=f"probe-{name}-{len(APPROVAL_LOG) + len(CHECKS)}",
            name=name,
            arguments=json.dumps(arguments),
        )

    notes_path = state_dir / "pilot_notes.jsonl"

    def note_lines() -> List[str]:
        if not notes_path.exists():
            return []
        return [
            line
            for line in notes_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    # 1. Schema validation blocks before the server call.
    plain = ToolExecutor(tools)
    bad_schema = plain.execute(call("pilot_echo", {"text": ""}))
    check(
        "schema_validation_blocks_before_server",
        bad_schema.success is False
        and bad_schema.metadata.get("schema_validation_failed") is True
        and "minLength" in str(bad_schema.content),
        _summary(bad_schema),
    )

    # 2. Consequential tool is blocked without an approval channel.
    blocked = plain.execute(call("pilot_note", {"text": "should-not-run"}))
    check(
        "consequential_blocked_without_approval",
        blocked.success is False
        and blocked.metadata.get("blocked") is True
        and note_lines() == [],
        _summary(blocked),
    )

    # 3. Allowlisted read tool runs without a prompt.
    read_result = plain.execute(call("pilot_echo", {"text": "salom"}))
    check(
        "allowlisted_read_runs_without_prompt",
        read_result.success is True
        and "pilot_echo:salom" in str(read_result.content),
        _summary(read_result),
    )

    # 4. Interactive approval: callback True -> executes, confirmation recorded.
    prompts: List[str] = []

    def approve(prompt: str) -> bool:
        prompts.append(prompt)
        return True

    interactive = ToolExecutor(tools, interactive=True, confirm_callback=approve)
    approved = interactive.execute(call("pilot_note", {"text": "approved-1"}))
    confirmation = approved.metadata.get("confirmation", {})
    approval_record = {
        "ts": _now(),
        "event": "approval",
        "tool": "pilot_note",
        "decision": "approved",
        "prompt": prompts[-1] if prompts else "",
        "confirmation": _jsonable(confirmation),
        "confirmation_id": _jsonable(approved.metadata.get("confirmation_id")),
        "result": _summary(approved),
    }
    APPROVAL_LOG.append(approval_record)
    check(
        "interactive_approval_executes_and_records_receipt",
        approved.success is True
        and "pilot_note:recorded:approved-1" in str(approved.content)
        and confirmation.get("status") in {"approved", "used"}
        and bool(approved.metadata.get("confirmation_id"))
        and len(note_lines()) == 1,
        approval_record,
    )

    # 5. Denied approval blocks the call and does not execute server-side.
    denied_exec = ToolExecutor(
        tools, interactive=True, confirm_callback=lambda prompt: False
    )
    denied = denied_exec.execute(call("pilot_note", {"text": "denied"}))
    APPROVAL_LOG.append(
        {
            "ts": _now(),
            "event": "approval",
            "tool": "pilot_note",
            "decision": "denied",
            "result": _summary(denied),
        }
    )
    check(
        "denied_approval_blocks_execution",
        denied.success is False
        and denied.metadata.get("blocked") is True
        and len(note_lines()) == 1,
        _summary(denied),
    )

    # 6. Server-side tool crash is isolated; the next call still works.
    crash = interactive.execute(call("pilot_crash", {}))
    after_crash = interactive.execute(call("pilot_echo", {"text": "after-crash"}))
    check(
        "crash_isolated_next_call_works",
        crash.success is False
        and crash.metadata.get("mcp_error") is True
        and "MCP tool error" in str(crash.content)
        and after_crash.success is True,
        {"crash": _summary(crash), "after": _summary(after_crash)},
    )

    # 7. Timeout is isolated; the same client recovers after the slow call.
    slow = interactive.execute(call("pilot_slow", {}))
    time.sleep(0.8)
    after_timeout = interactive.execute(call("pilot_echo", {"text": "after-timeout"}))
    check(
        "timeout_isolated_next_call_works",
        slow.success is False
        and slow.metadata.get("failure_category") == "timeout"
        and after_timeout.success is True,
        {"slow": _summary(slow), "after": _summary(after_timeout)},
    )

    # 8. Manifest permissions map onto the capability policy.
    policy = CapabilityPolicy(default_deny=True)
    policy.grant("pilot", "tool:invoke")
    policy_exec = ToolExecutor(
        tools,
        capability_policy=policy,
        agent_id="pilot",
        interactive=True,
        confirm_callback=approve,
    )
    cap_denied = policy_exec.execute(call("pilot_note", {"text": "cap-denied"}))
    policy.grant("pilot", "file:write")
    cap_allowed = policy_exec.execute(call("pilot_note", {"text": "approved-2"}))
    check(
        "manifest_capabilities_gate_execution",
        cap_denied.success is False
        and "file:write" in str(cap_denied.content)
        and cap_allowed.success is True
        and len(note_lines()) == 2,
        {"denied": _summary(cap_denied), "allowed": _summary(cap_allowed)},
    )

    for client in clients:
        try:
            client.close()
        except Exception as exc:  # pragma: no cover - cleanup diagnostics
            log(f"client close warning: {exc}")

    result = {
        "mission": "OJ-P11-M02",
        "simulated": True,
        "note": (
            "Local stdio pilot server is a simulated plugin fixture; crash and "
            "timeout are simulated in-process (pilot_crash / pilot_slow)."
        ),
        "captured_at_utc": _now(),
        "isolated_home": str(isolated_home),
        "tools": names,
        "clients": len(clients),
        "checks": CHECKS,
        "all_passed": all(item["passed"] for item in CHECKS),
        "evidence_notes": "pilot_registry.json / approval_receipt_log.jsonl",
    }
    (EVIDENCE_DIR / "pilot_result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    with (EVIDENCE_DIR / "approval_receipt_log.jsonl").open(
        "w", encoding="utf-8"
    ) as fh:
        for record in APPROVAL_LOG:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    (EVIDENCE_DIR / "probe_mcp_pilot.log").write_text(
        "\n".join(LOG_LINES) + "\n", encoding="utf-8"
    )
    log(f"ALL_PASSED={result['all_passed']}")
    print("PROBE_OK" if result["all_passed"] else "PROBE_FAILED")
    return 0 if result["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
