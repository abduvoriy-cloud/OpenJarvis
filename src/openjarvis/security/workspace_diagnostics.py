"""Runtime diagnostics for the workspace security subsystem (Mission 8.4).

Reports precise states (HEALTHY / DEGRADED / BLOCKED / UNAVAILABLE /
UNVERIFIED) from real probes: configured authorizations, registered tools,
durable audit chain state, last observed operations, and verifier registration.
Test coverage is reported separately and is never claimed as executed by
runtime diagnostics.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from openjarvis.security.workspace_audit import (
    EVENT_ANALYZE_COMPLETED,
    EVENT_LIST_COMPLETED,
    EVENT_READ_COMPLETED,
    EVENT_SEARCH_COMPLETED,
    audit_sink_state,
    probe_workspace_audit_store,
    read_workspace_audit,
)
from openjarvis.security.workspace_auth import (
    WORKSPACE_TOOL_NAMES,
    WorkspaceAuthorizationError,
    list_authorizations,
    resolve_config_path,
    workspace_tools_enabled,
)

HEALTHY = "HEALTHY"
DEGRADED = "DEGRADED"
BLOCKED = "BLOCKED"
UNAVAILABLE = "UNAVAILABLE"
UNVERIFIED = "UNVERIFIED"

_COMPLETED_EVENTS = {
    EVENT_LIST_COMPLETED,
    EVENT_SEARCH_COMPLETED,
    EVENT_READ_COMPLETED,
    EVENT_ANALYZE_COMPLETED,
}


def configured_audit_path(
    config: Any = None,
    *,
    config_path: Path | str | None = None,
) -> str:
    """Return the configured audit database path (public read-only helper)."""
    path = (
        Path(config_path).expanduser().resolve()
        if config_path
        else resolve_config_path()
    )
    return _configured_audit_path(config, path)


def _configured_audit_path(config: Any, config_path: Path) -> str:
    if config is not None:
        security = getattr(config, "security", None)
        raw = getattr(security, "audit_log_path", "") if security is not None else ""
        if isinstance(raw, str) and raw.strip():
            return raw
        return ""
    from openjarvis.core.paths import get_config_dir

    default = str(get_config_dir() / "audit.db")
    if not config_path.exists():
        return default
    try:
        import tomlkit

        doc = tomlkit.parse(config_path.read_text(encoding="utf-8"))
        security = doc.get("security")
        if security is not None:
            raw = security.get("audit_log_path", "")
            if isinstance(raw, str) and raw.strip():
                return raw
    except Exception:  # noqa: BLE001 - config parse issues reported by auth probe
        pass
    return default


def _authorization_section(config_path: Path) -> Dict[str, Any]:
    try:
        workspaces = list_authorizations(config_path)
    except WorkspaceAuthorizationError as exc:
        return {
            "status": "UNAVAILABLE",
            "config_path": str(config_path),
            "workspace_count": 0,
            "active_workspace_count": 0,
            "workspaces": [],
            "error": str(exc),
        }
    active = [item for item in workspaces if item.active]
    if not workspaces:
        status = BLOCKED
        detail = "No workspace directories are authorized (deny-by-default)."
    elif len(active) == len(workspaces):
        status = HEALTHY
        detail = f"{len(active)} explicitly authorized workspace(s) active."
    else:
        status = DEGRADED
        detail = (
            f"{len(active)} of {len(workspaces)} configured workspace(s) active; "
            "missing or invalid roots cannot be accessed."
        )
    return {
        "status": status,
        "detail": detail,
        "config_path": str(config_path),
        "workspace_count": len(workspaces),
        "active_workspace_count": len(active),
        "tools_enabled_in_config": workspace_tools_enabled(config_path),
        "workspaces": [item.to_dict() for item in workspaces],
    }


_WORKSPACE_TOOL_CLASSES = {
    "workspace_list": ("openjarvis.tools.workspace_list", "WorkspaceListTool"),
    "workspace_search": (
        "openjarvis.tools.workspace_search",
        "WorkspaceSearchTool",
    ),
    "workspace_read": ("openjarvis.tools.workspace_read", "WorkspaceReadTool"),
    "workspace_analyze": (
        "openjarvis.tools.workspace_analyze",
        "WorkspaceAnalyzeTool",
    ),
}


def _ensure_workspace_tools_registered() -> None:
    """Import built-in tools and restore registrations cleared at runtime.

    Importing a module a second time is a no-op, so a registry that was
    cleared after import would otherwise look empty.  Re-registering the
    already-imported class objects preserves class identity for the trusted
    verifier registry (unlike reloading the module, which would create a new
    class object).
    """
    import importlib

    import openjarvis.tools  # noqa: F401 - register built-in tools
    from openjarvis.core.registry import ToolRegistry

    for name in WORKSPACE_TOOL_NAMES:
        if ToolRegistry.contains(name):
            continue
        module_name, class_name = _WORKSPACE_TOOL_CLASSES[name]
        module = importlib.import_module(module_name)
        tool_cls = getattr(module, class_name, None)
        if tool_cls is not None:
            ToolRegistry.register_value(name, tool_cls)


def _tools_section(config_path: Path) -> Dict[str, Any]:
    try:
        _ensure_workspace_tools_registered()
        from openjarvis.core.registry import ToolRegistry
    except Exception as exc:  # noqa: BLE001
        return {
            "status": UNAVAILABLE,
            "registered": {},
            "enabled_in_config": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    registered = {name: bool(ToolRegistry.contains(name)) for name in WORKSPACE_TOOL_NAMES}
    count = sum(1 for value in registered.values() if value)
    if count == len(WORKSPACE_TOOL_NAMES):
        status = HEALTHY
    elif count == 0:
        status = UNAVAILABLE
    else:
        status = DEGRADED
    return {
        "status": status,
        "registered": registered,
        "registered_count": count,
        "expected_count": len(WORKSPACE_TOOL_NAMES),
        "enabled_in_config": workspace_tools_enabled(config_path),
    }


_VERIFIED_WORKSPACE_TOOL_SPECS = (
    ("workspace_list", "openjarvis.tools.workspace_list", "WorkspaceListTool"),
    ("workspace_search", "openjarvis.tools.workspace_search", "WorkspaceSearchTool"),
    ("workspace_read", "openjarvis.tools.workspace_read", "WorkspaceReadTool"),
    (
        "workspace_analyze",
        "openjarvis.tools.workspace_analyze",
        "WorkspaceAnalyzeTool",
    ),
)


def _verification_section() -> Dict[str, Any]:
    try:
        import importlib

        from openjarvis.core.verification import _TRUSTED_BUILTIN_VERIFIERS

        verifiers: Dict[str, Optional[str]] = {}
        for tool_name, module_name, class_name in _VERIFIED_WORKSPACE_TOOL_SPECS:
            module = importlib.import_module(module_name)
            tool_class = getattr(module, class_name)
            entry = _TRUSTED_BUILTIN_VERIFIERS.get(tool_class)
            verifier_id: Optional[str] = entry[0] if entry is not None else None
            if verifier_id is None:
                # A reloaded module yields a fresh class object; match the
                # registration by its stable (module, verifier prefix) identity.
                for registered_id, implementation in (
                    _TRUSTED_BUILTIN_VERIFIERS.values()
                ):
                    if not isinstance(registered_id, str) or not (
                        registered_id.startswith(tool_name + ".")
                    ):
                        continue
                    if getattr(implementation, "__module__", "") != module_name:
                        continue
                    qualname = getattr(implementation, "__qualname__", "")
                    if qualname.startswith(class_name + "."):
                        verifier_id = registered_id
                        break
            verifiers[tool_name] = verifier_id
    except Exception as exc:  # noqa: BLE001
        return {
            "status": UNAVAILABLE,
            "workspace_read_verifier": None,
            "workspace_verifiers": {
                name: None for name in WORKSPACE_TOOL_NAMES
            },
            "unverified_tools": list(WORKSPACE_TOOL_NAMES),
            "error": f"{type(exc).__name__}: {exc}",
        }
    unverified = [
        name for name in WORKSPACE_TOOL_NAMES if not verifiers.get(name)
    ]
    read_verifier = verifiers.get("workspace_read")
    if read_verifier is None:
        status = UNAVAILABLE
    elif unverified:
        status = DEGRADED
    else:
        status = HEALTHY
    return {
        "status": status,
        "workspace_read_verifier": read_verifier,
        "workspace_verifiers": {
            name: verifiers.get(name) for name in WORKSPACE_TOOL_NAMES
        },
        "unverified_tools": unverified,
    }


def _audit_section(
    config: Any,
    config_path: Path,
    explicit_db_path: Optional[str],
) -> tuple[Dict[str, Any], Optional[str]]:
    db_path = explicit_db_path or _configured_audit_path(config, config_path)
    probe = probe_workspace_audit_store(db_path)
    sink_state = audit_sink_state()
    status = probe.status
    detail = ""
    if status == HEALTHY and sink_state.get("failure_count", 0) > 0:
        status = DEGRADED
        detail = "recent workspace audit persistence failures observed"
    elif status == UNVERIFIED and sink_state.get("failure_count", 0) > 0:
        status = DEGRADED
        detail = "workspace audit persistence has failed in this process"
    elif status == UNAVAILABLE:
        detail = probe.error or "audit store unavailable"
    elif status == UNVERIFIED:
        detail = probe.error or "no durable workspace audit events yet"
    elif status == HEALTHY:
        detail = f"hash chain valid across {probe.event_count} event(s)"
    return (
        {
            "status": status,
            "detail": detail,
            "db_path": db_path,
            "event_count": probe.event_count,
            "chain_valid": probe.chain_valid,
            "chain_broken_at": probe.chain_broken_at,
            "error": probe.error,
            "persistence_failures": sink_state.get("failure_count", 0),
            "unavailable_count": sink_state.get("unavailable_count", 0),
            "last_error": sink_state.get("last_error", ""),
        },
        db_path,
    )


def _last_operations(db_path: Optional[str]) -> Dict[str, Any]:
    if not db_path:
        return {"last_successful": None, "last_denied": None, "inspection_status": "missing"}
    outcome = read_workspace_audit(db_path, limit=200)
    if outcome.status != "ok":
        return {
            "last_successful": None,
            "last_denied": None,
            "inspection_status": outcome.status,
            "error": outcome.error,
        }
    last_successful = None
    last_denied = None
    for record in outcome.records:  # newest first
        if last_successful is None and (
            record.event in _COMPLETED_EVENTS or record.status == "partial"
        ):
            if record.status in {"success", "partial"}:
                last_successful = {
                    "timestamp": record.timestamp,
                    "event": record.event,
                    "tool": record.tool,
                    "workspace_id": record.workspace_id,
                    "requested": record.requested,
                    "status": record.status,
                    "truncated": record.truncated,
                    "receipt_id": record.receipt_id,
                }
        if last_denied is None and (
            record.status == "denied" or bool(record.refusal_category)
        ):
            last_denied = {
                "timestamp": record.timestamp,
                "event": record.event,
                "tool": record.tool,
                "workspace_id": record.workspace_id,
                "requested": record.requested,
                "status": record.status,
                "refusal_category": record.refusal_category,
                "receipt_id": record.receipt_id,
            }
        if last_successful is not None and last_denied is not None:
            break
    return {
        "last_successful": last_successful,
        "last_denied": last_denied,
        "inspection_status": "ok",
    }


def _platform_test_coverage() -> Dict[str, Any]:
    return {
        "status": UNVERIFIED,
        "platform": sys.platform,
        "note": (
            "Runtime diagnostics do not execute tests. Test coverage is verified "
            "separately by running pytest; a skipped platform-gated test is not "
            "evidence of containment on this host."
        ),
        "suites": [
            "tests/tools/test_workspace_intelligence.py",
            "tests/security/test_workspace_audit.py",
            "tests/security/test_workspace_security_cross_platform.py",
            "tests/cli/test_workspace_cmd.py",
            "tests/integration/test_workspace_agent_e2e.py",
        ],
    }


def collect_workspace_diagnostics(
    config: Any = None,
    *,
    config_path: Path | str | None = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Collect real runtime workspace-security diagnostics."""
    path = (
        Path(config_path).expanduser().resolve()
        if config_path
        else resolve_config_path()
    )
    authorization = _authorization_section(path)
    tools = _tools_section(path)
    audit, resolved_db = _audit_section(config, path, db_path)
    last_ops = _last_operations(resolved_db)
    verification = _verification_section()
    audit["last_successful"] = last_ops["last_successful"]
    audit["last_denied"] = last_ops["last_denied"]
    audit["inspection_status"] = last_ops["inspection_status"]

    runtime_statuses = [
        authorization["status"],
        tools["status"],
        audit["status"],
        verification["status"],
    ]
    if UNAVAILABLE in runtime_statuses:
        overall = UNAVAILABLE
    elif authorization["status"] == BLOCKED:
        overall = BLOCKED
    elif DEGRADED in runtime_statuses:
        overall = DEGRADED
    elif UNVERIFIED in runtime_statuses:
        overall = UNVERIFIED
    else:
        overall = HEALTHY

    return {
        "overall_status": overall,
        "generated_at": time.time(),
        "authorization": authorization,
        "tools": tools,
        "audit": audit,
        "verification": verification,
        "platform_security_tests": _platform_test_coverage(),
    }


__all__ = [
    "BLOCKED",
    "DEGRADED",
    "HEALTHY",
    "UNAVAILABLE",
    "UNVERIFIED",
    "collect_workspace_diagnostics",
    "configured_audit_path",
]
