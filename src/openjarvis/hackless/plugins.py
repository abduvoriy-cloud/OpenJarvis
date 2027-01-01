"""HACKLESS plugin architecture.

Plugins are owner-authored Python modules placed in
<config_dir>/hackless/plugins/ with a top-level PLUGIN_MANIFEST dict:

    PLUGIN_MANIFEST = {
        "id": "my_engine",
        "name": "My Engine",
        "version": "1.0.0",
        "kind": "intelligence",   # attack|defense|intelligence|ai_security|...
        "description": "...",
        "permissions": ["filesystem.read"],
    }

    def create_engine():
        from openjarvis.hackless.engines import BaseEngine
        class MyEngine(BaseEngine):
            engine_id = "my_engine"
            kind = "intelligence"
            title = "My Engine"
            permissions = ("filesystem.read",)
            def run(self, a):
                ...
                return []
        return MyEngine()

Safety model:
* Discovery reads manifests with ast.literal_eval only; plugin code is
  NOT executed until the owner explicitly enables the plugin via
  POST /v1/hackless/plugins/{id}/enable.
* Plugin ids may not shadow built-in engine ids.
* An engine may not demand permissions its manifest did not declare.
* Plugin engines still run under the same Scope/permission guard and
  evidence chain as built-in engines; declaring a perm is necessary,
  not sufficient (the scope must grant it at run time).
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.hackless.core import KNOWN_PERMISSIONS

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_VALID_KINDS = frozenset(
    {"attack", "defense", "intelligence", "ai_security", "orchestrator"}
)
_RESERVED_IDS = frozenset(
    {
        "attack",
        "defense",
        "vulnerability",
        "ai_security",
        "web_api",
        "network",
        "malware_forensics",
        "osint",
        "threat_intel",
        "research",
        "remediation",
        "orchestrator",
        "base",
    }
)


@dataclass
class PluginManifest:
    id: str
    name: str = ""
    version: str = "0.1.0"
    kind: str = "intelligence"
    description: str = ""
    permissions: List[str] = field(default_factory=list)
    file: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def plugin_dir() -> Path:
    d = Path(DEFAULT_CONFIG_DIR) / "hackless" / "plugins"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _state_path() -> Path:
    return plugin_dir() / "enabled.json"


def _read_manifest_source(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if path.suffix == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    for node in tree.body:
        targets: List[ast.expr] = []
        value: Optional[ast.expr] = None
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        if value is None:
            continue
        if any(isinstance(t, ast.Name) and t.id == "PLUGIN_MANIFEST" for t in targets):
            try:
                data = ast.literal_eval(value)
            except Exception:
                return None
            return data if isinstance(data, dict) else None
    return None


def _validate_manifest(
    raw: Dict[str, Any], file: str
) -> tuple[Optional[PluginManifest], str]:
    pid = str(raw.get("id") or "").strip().lower()
    if not _ID_RE.match(pid):
        return None, "invalid plugin id (lowercase letters/digits/underscore)"
    if pid in _RESERVED_IDS:
        return None, "plugin id shadows a built-in engine id"
    kind = str(raw.get("kind") or "intelligence").strip().lower()
    if kind not in _VALID_KINDS:
        return None, f"invalid kind {kind!r}"
    perms_raw = raw.get("permissions") or []
    if not isinstance(perms_raw, (list, tuple)):
        return None, "permissions must be a list"
    perms = [str(p) for p in perms_raw]
    unknown = [p for p in perms if p not in KNOWN_PERMISSIONS]
    if unknown:
        return None, "unknown permissions: " + ", ".join(unknown)
    return (
        PluginManifest(
            id=pid,
            name=str(raw.get("name") or pid),
            version=str(raw.get("version") or "0.1.0"),
            kind=kind,
            description=str(raw.get("description") or "")[:300],
            permissions=perms,
            file=file,
        ),
        "",
    )


class PluginRegistry:
    """Discovers, enables and disables HACKLESS plugins for an orchestrator."""

    def __init__(
        self, orchestrator: Any = None, directory: Optional[Path] = None
    ) -> None:
        self._orch = orchestrator
        self._dir = Path(directory) if directory is not None else plugin_dir()
        self._lock = threading.Lock()

    def _files(self) -> List[Path]:
        if not self._dir.exists():
            return []
        return sorted(
            [
                p
                for p in self._dir.iterdir()
                if p.suffix in (".py", ".json") and p.is_file()
            ]
        )

    def discover(self) -> List[PluginManifest]:
        found: List[PluginManifest] = []
        seen: set = set()
        for p in self._files():
            if p.name == "enabled.json":
                continue
            raw = _read_manifest_source(p)
            if raw is None:
                continue
            manifest, _err = _validate_manifest(raw, str(p))
            if manifest is None or manifest.id in seen:
                continue
            seen.add(manifest.id)
            found.append(manifest)
        return found

    def _enabled_ids(self) -> List[str]:
        sp = self._dir / "enabled.json"
        try:
            data = json.loads(sp.read_text(encoding="utf-8"))
            return [str(x) for x in data] if isinstance(data, list) else []
        except Exception:
            return []

    def _save_enabled(self, ids: List[str]) -> None:
        try:
            (self._dir / "enabled.json").write_text(
                json.dumps(sorted(set(ids)), indent=2), encoding="utf-8"
            )
        except OSError:
            pass

    def _find(self, pid: str) -> Optional[Path]:
        for m in self.discover():
            if m.id == pid and m.file:
                return Path(m.file)
        return None

    def enable(self, pid: str) -> Dict[str, Any]:
        pid = str(pid).strip().lower()
        if pid in _RESERVED_IDS:
            return {"enabled": False, "error": "built-in engine id"}
        path = self._find(pid)
        if path is None or path.suffix != ".py":
            return {"enabled": False, "error": "plugin not found (needs a .py module)"}
        manifest = next((m for m in self.discover() if m.id == pid), None)
        if manifest is None:
            return {"enabled": False, "error": "invalid manifest"}
        if self._orch is None:
            return {"enabled": False, "error": "no orchestrator attached"}
        try:
            with self._lock:
                spec = importlib.util.spec_from_file_location(
                    "openjarvis_hackless_plugin_" + pid, path
                )
                if spec is None or spec.loader is None:
                    return {"enabled": False, "error": "cannot load module"}
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)  # owner-approved local code
                maker = getattr(module, "create_engine", None)
                if not callable(maker):
                    return {"enabled": False, "error": "plugin needs create_engine()"}
                engine = maker()
                if getattr(engine, "engine_id", "") != pid:
                    return {
                        "enabled": False,
                        "error": "engine_id must match manifest id",
                    }
                if getattr(engine, "kind", "") != manifest.kind:
                    return {
                        "enabled": False,
                        "error": "engine kind must match manifest",
                    }
                engine_perms = tuple(getattr(engine, "permissions", ()) or ())
                undeclared = [p for p in engine_perms if p not in manifest.permissions]
                if undeclared:
                    return {
                        "enabled": False,
                        "error": "engine requires undeclared permissions: "
                        + ", ".join(undeclared),
                    }
                self._orch.register(engine)
        except Exception as exc:  # noqa: BLE001
            return {"enabled": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        ids = self._enabled_ids()
        if pid not in ids:
            ids.append(pid)
        self._save_enabled(ids)
        return {"enabled": True, "id": pid}

    def disable(self, pid: str) -> Dict[str, Any]:
        pid = str(pid).strip().lower()
        with self._lock:
            if self._orch is not None and pid not in _RESERVED_IDS:
                self._orch.unregister(pid)
        ids = [x for x in self._enabled_ids() if x != pid]
        self._save_enabled(ids)
        return {"enabled": False, "id": pid}

    def load_enabled(self) -> List[Dict[str, Any]]:
        """Re-enable previously enabled plugins (explicit prior owner action)."""
        results = []
        for pid in self._enabled_ids():
            if pid in _RESERVED_IDS:
                continue
            results.append(self.enable(pid))
        return results

    @property
    def directory(self) -> str:
        return str(self._dir)

    def diagnostics(self) -> List[Dict[str, str]]:
        """Report plugin files whose manifest was rejected (never loaded)."""
        issues: List[Dict[str, str]] = []
        seen: set = set()
        for p in self._files():
            if p.name == "enabled.json":
                continue
            raw = _read_manifest_source(p)
            if raw is None:
                issues.append(
                    {
                        "file": p.name,
                        "error": "manifest not readable (PLUGIN_MANIFEST required)",
                    }
                )
                continue
            manifest, err = _validate_manifest(raw, str(p))
            if manifest is None:
                issues.append({"file": p.name, "error": err or "invalid manifest"})
                continue
            if manifest.id in seen:
                issues.append(
                    {"file": p.name, "error": "duplicate plugin id " + manifest.id}
                )
            seen.add(manifest.id)
        return issues

    def list_plugins(self) -> List[Dict[str, Any]]:
        enabled = set(self._enabled_ids())
        out = []
        for m in self.discover():
            d = m.to_dict()
            d["enabled"] = m.id in enabled
            d["loaded"] = bool(
                self._orch is not None and self._orch.engine(m.id) is not None
            )
            d["file_name"] = Path(m.file).name if m.file else ""
            d["sha256"] = ""
            if m.file:
                try:
                    d["sha256"] = hashlib.sha256(Path(m.file).read_bytes()).hexdigest()
                except OSError:
                    d["sha256"] = ""
            out.append(d)
        return out


__all__ = ["PluginManifest", "PluginRegistry", "plugin_dir"]
