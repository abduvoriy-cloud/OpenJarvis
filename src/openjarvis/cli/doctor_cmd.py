"""``jarvis doctor`` — run diagnostic checks on the OpenJarvis installation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

import click
from rich.console import Console
from rich.table import Table

from openjarvis.core._network import endpoint_is_loopback
from openjarvis.core.config import DEFAULT_CONFIG_PATH, load_config


@dataclass
class CheckResult:
    """Result of a single diagnostic check."""

    name: str
    status: str  # "ok", "warn", "fail"
    message: str
    details: Optional[str] = None


@dataclass
class _EngineProbe:
    """One engine instance and the result of its single health probe."""

    engine: Any | None
    healthy: bool
    error: str | None = None
    skipped: bool = False


# -- Individual checks -------------------------------------------------------


def _check_python_version() -> CheckResult:
    """Check the supported Python 3.11–3.13 range."""
    ver = sys.version_info
    version_str = f"{ver.major}.{ver.minor}.{ver.micro}"
    if (3, 11) <= (ver.major, ver.minor) < (3, 14):
        return CheckResult("Python version", "ok", version_str)
    return CheckResult(
        "Python version", "fail", f"{version_str} (requires Python 3.11–3.13)"
    )


def _check_config_exists() -> CheckResult:
    """Check that the config file exists."""
    if DEFAULT_CONFIG_PATH.exists():
        return CheckResult("Config file", "ok", str(DEFAULT_CONFIG_PATH))
    return CheckResult(
        "Config file",
        "warn",
        f"Not found at {DEFAULT_CONFIG_PATH}",
        details="Run `jarvis init` to generate a config file.",
    )


def _check_config_parses() -> CheckResult:
    """Check that the config file parses successfully."""
    if not DEFAULT_CONFIG_PATH.exists():
        return CheckResult("Config parsing", "warn", "Skipped (no config file)")
    try:
        load_config()
        return CheckResult("Config parsing", "ok", "Config loaded successfully")
    except Exception as exc:
        return CheckResult("Config parsing", "fail", f"Parse error: {exc}")


def _ensure_engines_imported() -> None:
    """Import engine modules to trigger registration decorators."""
    try:
        import openjarvis.engine  # noqa: F401
    except Exception:
        pass


def _ensure_tools_imported() -> None:
    """Import built-in tools so their verifiers register.

    Diagnostics must read the same registry the executor consults. Without
    this import the verifier table is empty and doctor would report a
    capability gap that does not exist.
    """
    try:
        import openjarvis.tools  # noqa: F401
    except Exception:
        pass


def _get_config() -> Any:
    """Load config or return a default if parsing fails."""
    try:
        return load_config()
    except Exception:
        from openjarvis.core.config import JarvisConfig

        return JarvisConfig()


def _is_local_endpoint(engine: Any) -> bool:
    """Recognize on-device endpoints without DNS or network requests."""
    try:
        host = getattr(engine, "_host", None) or getattr(engine, "host", None)
        if host is not None:
            return endpoint_is_loopback(host)
        # Hostless in-process engines are local; cloud SDK engines are not.
        return not bool(getattr(engine, "is_cloud", True))
    except Exception:
        return False


def _configured_endpoint_is_local(key: str, config: Any) -> bool:
    """Check factory configuration before constructing a remote client."""
    from openjarvis.core.registry import EngineRegistry
    from openjarvis.engine._discovery import _HOST_MAP

    cls = EngineRegistry.get(key)
    host_attr = _HOST_MAP.get(key)
    host = getattr(config.engine, host_attr, None) if host_attr else None
    if not host:
        prefix = getattr(cls, "engine_id", key).upper().replace("-", "_")
        host = os.environ.get(f"{prefix}_HOST") or getattr(
            cls, "_default_host", getattr(cls, "_DEFAULT_HOST", None)
        )
    if host is not None:
        return endpoint_is_loopback(host)
    return not bool(getattr(cls, "is_cloud", True))


def _probe_engines(
    config: Any | None = None, *, probe_remote: bool = False
) -> Dict[str, _EngineProbe]:
    """Instantiate and health-check every engine once, concurrently.

    Remote endpoints are skipped unless *probe_remote* is set.
    """
    _ensure_engines_imported()

    from openjarvis.core.registry import EngineRegistry
    from openjarvis.engine import _discovery

    resolved_config = config or _get_config()
    keys = sorted(EngineRegistry.keys())

    def probe(key: str) -> tuple[str, _EngineProbe]:
        engine = None
        try:
            if not probe_remote and not _configured_endpoint_is_local(
                key, resolved_config
            ):
                return key, _EngineProbe(engine=None, healthy=False, skipped=True)
            engine = _discovery._make_engine(key, resolved_config)
            if not probe_remote and not _is_local_endpoint(engine):
                return key, _EngineProbe(engine=engine, healthy=False, skipped=True)
            return key, _EngineProbe(engine=engine, healthy=bool(engine.health()))
        except Exception as exc:
            return key, _EngineProbe(
                engine=engine, healthy=False, error=type(exc).__name__
            )

    if not keys:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(keys))) as pool:
        return dict(pool.map(probe, keys))


def _check_engines(
    probes: Optional[Dict[str, _EngineProbe]] = None,
) -> List[CheckResult]:
    """Probe each registered engine for health."""
    results: List[CheckResult] = []

    resolved_probes = probes if probes is not None else _probe_engines()

    for key, probe in resolved_probes.items():
        if probe.skipped:
            results.append(
                CheckResult(
                    f"Engine: {key}",
                    "info",
                    "Remote or unknown endpoint — not probed (use --probe-remote)",
                )
            )
        elif probe.healthy:
            results.append(CheckResult(f"Engine: {key}", "ok", "Reachable"))
        elif probe.error:
            results.append(
                CheckResult(f"Engine: {key}", "warn", f"Unreachable ({probe.error})")
            )
        else:
            results.append(CheckResult(f"Engine: {key}", "warn", "Unreachable"))

    if not results:
        results.append(CheckResult("Engines", "warn", "No engines registered"))

    return results


def _check_models(
    probes: Optional[Dict[str, _EngineProbe]] = None,
) -> List[CheckResult]:
    """List models from healthy engines."""
    results: List[CheckResult] = []

    resolved_probes = probes if probes is not None else _probe_engines()

    for key, probe in resolved_probes.items():
        try:
            if probe.healthy and probe.engine is not None:
                models = probe.engine.list_models()
                if models:
                    model_list = ", ".join(models[:5])
                    suffix = f" (+{len(models) - 5} more)" if len(models) > 5 else ""
                    results.append(
                        CheckResult(
                            f"Models: {key}",
                            "ok",
                            f"{model_list}{suffix}",
                        )
                    )
                else:
                    results.append(
                        CheckResult(
                            f"Models: {key}",
                            "warn",
                            "No models available",
                            details="Pull a model (e.g. `ollama pull qwen3.5:2b`).",
                        )
                    )
        except Exception:
            continue

    return results


def _check_default_model(
    probes: Optional[Dict[str, _EngineProbe]] = None,
) -> CheckResult:
    """Check whether the configured default model is available."""
    try:
        config = load_config()
    except Exception:
        return CheckResult("Default model", "warn", "Skipped (config unavailable)")

    default_model = config.intelligence.default_model
    if not default_model:
        return CheckResult(
            "Default model",
            "ok",
            "Not configured (auto-routing enabled)",
            details="Router will select a model dynamically.",
        )

    from openjarvis.intelligence.model_catalog import resolve_model_id_for_engine

    preferred = config.intelligence.preferred_engine or config.engine.default
    resolved_probes = probes if probes is not None else _probe_engines(config)
    preferred_probe = resolved_probes.get(preferred)
    if preferred_probe is not None and preferred_probe.skipped:
        return CheckResult(
            "Default model",
            "info",
            f"{default_model} not checked (use --probe-remote)",
        )
    check_order = []
    if preferred:
        check_order.append(preferred)
    check_order += [k for k in resolved_probes if k != preferred]

    for key in check_order:
        try:
            probe = resolved_probes.get(key)
            if probe is not None and probe.healthy and probe.engine is not None:
                models = probe.engine.list_models()
                resolved_model = resolve_model_id_for_engine(default_model, key)
                if resolved_model in models:
                    return CheckResult(
                        "Default model",
                        "ok",
                        f"{default_model} (on {key})",
                    )
        except Exception:
            continue

    return CheckResult(
        "Default model",
        "warn",
        f"{default_model} not found on probed engines",
    )


def _check_optional_deps() -> List[CheckResult]:
    """Check availability of optional dependency packages."""
    results: List[CheckResult] = []
    optional_packages = [
        ("fastapi", "openjarvis[server]", "REST API server"),
        ("torch", "pip install torch", "SFT/GRPO training"),
        ("pynvml", "openjarvis[gpu-metrics]", "NVIDIA energy monitoring"),
        ("amdsmi", "openjarvis[energy-amd]", "AMD energy monitoring"),
        ("colbert", "openjarvis[memory-colbert]", "ColBERT memory backend"),
        (
            "zeus_apple_silicon",
            "openjarvis[energy-apple]",
            "Apple Silicon energy monitoring",
        ),
        ("apple_fm_sdk", "openjarvis[afm]", "Apple Foundation Models (AFM 3)"),
    ]
    for pkg, install_hint, description in optional_packages:
        try:
            __import__(pkg)
            results.append(CheckResult(f"Optional: {description}", "ok", "Installed"))
        except Exception:
            results.append(
                CheckResult(
                    f"Optional: {description}",
                    "warn",
                    f"Not installed ({install_hint})",
                )
            )

    # External executables are optional too: each unlocks a feature but is not
    # required for the core assistant. Missing ones are warnings, never errors.
    optional_binaries = [
        (
            "ffmpeg",
            "install FFmpeg and add it to PATH",
            "FFmpeg audio/video conversion",
        ),
        ("docker", "install Docker Desktop", "Docker sandbox / eval environments"),
        (
            "cloudflared",
            "install cloudflared",
            "Cloudflare tunnel (cloudflared)",
        ),
    ]
    for binary, install_hint, description in optional_binaries:
        path = shutil.which(binary)
        if path:
            results.append(CheckResult(f"Optional: {description}", "ok", path))
        else:
            results.append(
                CheckResult(
                    f"Optional: {description}",
                    "warn",
                    f"Not found on PATH ({install_hint})",
                )
            )
    return results


def _check_speech_backend() -> CheckResult:
    """Check whether the configured speech backend can load."""
    try:
        from openjarvis.speech._discovery import get_speech_backend

        config = _get_config()
        backend = get_speech_backend(config)
        if backend is None:
            return CheckResult(
                "Speech backend",
                "warn",
                "Not configured",
                details="Install desktop dependencies with `uv sync --extra desktop`.",
            )

        if backend.health():
            return CheckResult(
                "Speech backend",
                "ok",
                f"{backend.backend_id} ready",
            )

        details = None
        last_error = getattr(backend, "last_error", None)
        if callable(last_error):
            details = last_error()
        return CheckResult(
            "Speech backend",
            "warn",
            f"{backend.backend_id} unavailable",
            details=details
            or "Install desktop dependencies with `uv sync --extra desktop`.",
        )
    except Exception as exc:
        return CheckResult(
            "Speech backend",
            "warn",
            f"Could not check: {exc}",
        )


def _check_voice_capabilities() -> CheckResult:
    """Report which voice stages can run, and how to install the rest.

    Distinct from :func:`_check_speech_backend`, which only asks whether an STT
    backend object loads. A host can pass that check and still be unable to wake
    (no detector), record (no capture) or speak (no TTS), which is exactly the
    silent failure this check exists to end.
    """
    try:
        from openjarvis.speech._voice_diagnostics import (
            check_capabilities,
            install_command,
            model_install_hint,
            pip_bootstrap_hint,
        )

        reports = check_capabilities()
        if all(report.ready for report in reports):
            return CheckResult(
                "Voice capabilities",
                "ok",
                "wake, capture, STT and TTS ready",
            )

        missing = [report for report in reports if not report.ready]
        details = "; ".join(report.line() for report in missing)
        if any(report.missing_packages for report in missing):
            details += f". Install with: {install_command()}"
            bootstrap = pip_bootstrap_hint()
            if bootstrap:
                details += f". {bootstrap}"
        if any(report.missing_models for report in missing):
            details += f". {model_install_hint()}"
        return CheckResult(
            "Voice capabilities",
            "warn",
            f"{len(missing)} of {len(reports)} stages unavailable",
            details=details,
        )
    except Exception as exc:  # noqa: BLE001 - doctor never fails a check
        return CheckResult("Voice capabilities", "warn", f"Could not check: {exc}")


def _check_security_profile() -> CheckResult:
    """Check if a security profile is configured."""
    try:
        from openjarvis.core.config import load_config

        config = load_config()
        if config.security.profile:
            return CheckResult(
                name="Security profile",
                status="ok",
                message=f"Profile '{config.security.profile}' active",
            )
        return CheckResult(
            name="Security profile",
            status="warn",
            message="No security profile set",
            details="Recommended: add security.profile = 'personal' to config.toml",
        )
    except Exception as exc:
        return CheckResult(
            name="Security profile",
            status="fail",
            message=f"Could not check: {exc}",
        )


def _check_credential_storage() -> CheckResult:
    """Report whether saved tool credentials are encrypted at rest.

    Saying nothing would let a plaintext store pass as secure. The status is
    derived from the active backend (OS keyring or file on disk), never from
    an assumption about the environment.
    """
    try:
        from pathlib import Path

        from openjarvis.core.credentials import credential_store_status

        status = credential_store_status()
    except Exception as exc:  # pragma: no cover - defensive
        return CheckResult(
            "Credential storage", "warn", f"Could not check: {exc}"
        )

    if status["reason"]:
        return CheckResult(
            "Credential storage",
            "fail",
            f"Unreadable: {status['reason']}",
            details="The existing credential store was left untouched. Fix the key or restore it before saving.",
        )
    stored = status.get("stored", Path(status["path"]).exists())
    if not stored:
        return CheckResult(
            "Credential storage",
            "ok",
            "No stored credentials yet",
        )
    if status.get("backend") == "keyring":
        return CheckResult(
            "Credential storage",
            "ok",
            "Encrypted at rest (OS keyring)",
            details="Stored in the operating system credential store.",
        )
    if status["encrypted"]:
        return CheckResult(
            "Credential storage",
            "ok",
            "Encrypted at rest",
            details=status["path"],
        )
    if status.get("keyring_available"):
        details = (
            "Stored in plaintext. Run `jarvis credentials migrate` to move "
            "credentials to the OS keyring."
        )
    elif status["crypto_available"]:
        details = (
            "This store predates encryption. Run `jarvis credentials migrate` "
            "or revise a credential to encrypt it."
        )
    else:
        details = (
            "The 'cryptography' package is not installed. Install core "
            "dependencies with `uv sync` (the legacy `security-signing` "
            "extra is a compatibility alias), then run "
            "`jarvis credentials migrate` or save a credential to encrypt "
            "the store."
        )
    return CheckResult(
        "Credential storage",
        "warn",
        "Stored in plaintext",
        details=details,
    )


def _check_verification_capability() -> CheckResult:
    """Report which tools can independently prove their effect.

    ``supported_verifiable_tools()`` is derived from the executor's own trust
    registry, so this cannot advertise a capability the executor would refuse.
    A user should be able to see, before asking for anything, which tools will
    report ``verified`` and which will honestly report ``not_verified``.
    """
    _ensure_tools_imported()
    try:
        from openjarvis.core.verification import (
            supported_verifiable_tools,
            verifier_registration_problems,
        )

        supported = supported_verifiable_tools()
        problems = verifier_registration_problems()
    except Exception as exc:  # pragma: no cover - defensive
        return CheckResult(
            "Tool verification",
            "fail",
            f"Verifier registry unavailable: {exc}",
        )

    if not supported:
        return CheckResult(
            "Tool verification",
            "fail",
            "No trusted verifier is registered",
            details=(
                "Every tool would report not_verified. Run "
                "`python -c \"import openjarvis.tools\"` to see the import error."
            ),
        )

    verifier_ids = ", ".join(
        verifier_id for _module, _name, verifier_id in supported
    )
    if problems:
        return CheckResult(
            "Tool verification",
            "warn",
            (
                f"{len(supported)} tools can prove their effect; "
                f"{len(problems)} verifier registration problem(s)"
            ),
            details=f"{verifier_ids}\n{'; '.join(problems)}"[:2000],
        )
    return CheckResult(
        "Tool verification",
        "ok",
        (
            f"{len(supported)} tools can prove their effect; "
            "the rest report not_verified"
        ),
        details=verifier_ids[:2000],
    )


def _check_browser_capability() -> CheckResult:
    """Report whether browser actions can run, without trying one.

    Browser support is an optional extra, so a missing Playwright is a warning,
    not a broken installation.  The important part is that the user learns the
    limitation *before* asking JARVIS to drive a page: the browser tools fail
    closed, and this check explains why.
    """
    try:
        from openjarvis.tools.browser import browser_capability

        report = browser_capability()
    except Exception as exc:  # pragma: no cover - defensive
        return CheckResult(
            "Browser automation",
            "warn",
            f"Browser adapter unavailable: {exc}",
        )
    if report.get("available"):
        # "The package imports" is not "a browser is ready": the Chromium
        # binary is a separate download. Saying "browser tools can run" here
        # would be a claim this check has not measured - the first real call
        # would then fail with an install hint the user was told they did not
        # need.
        details = (
            "CDP attach configured (OPENJARVIS_BROWSER_CDP_URL): "
            "existing Chromium/Chrome/Edge tabs are reused"
            if report.get("cdp_configured")
            else "The Chromium binary is installed separately: "
            "python -m playwright install chromium"
        )
        return CheckResult(
            "Browser automation",
            "ok",
            "Playwright is installed"
            + (" (CDP attach)" if report.get("cdp_configured") else ""),
            details=details,
        )
    return CheckResult(
        "Browser automation",
        "warn",
        "Browser actions are unavailable (optional dependency)",
        details=str(report.get("reason", ""))[:300],
    )


def _age_text(seconds: float) -> str:
    """Render an age in plain ASCII, rounded to the useful unit."""
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.0f}s ago"
    if seconds < 90 * 60:
        return f"{seconds / 60:.0f}m ago"
    return f"{seconds / 3600:.0f}h ago"


def _verifier_state_status(state: str) -> str:
    """Map a verifier state to a doctor status.

    Only ``HEALTHY`` is ``ok``. ``UNKNOWN`` is a warning, never a pass: no
    evidence is not the same as good evidence.
    """
    if state == "HEALTHY":
        return "ok"
    if state == "UNKNOWN":
        return "warn"
    return "fail"


def _check_verifier_health_rows() -> List[CheckResult]:
    """Return one doctor row per audited verifier.

    Read-only: the report never writes a snapshot, so running doctor cannot
    modify the user's state.
    """
    _ensure_tools_imported()
    try:
        from openjarvis.core.verifier_health import (
            verifier_health_report,
        )

        rows = verifier_health_report()
    except Exception as exc:  # pragma: no cover - defensive
        return [
            CheckResult(
                "Verifier health",
                "fail",
                f"Could not read verifier health: {exc}",
            )
        ]

    checks: List[CheckResult] = []
    for row in rows:
        if row.state == "MISSING":
            timeout_text = "timeout=n/a"
        elif row.timeout is None:
            timeout_text = "timeout=inline"
        else:
            observed = (
                " (observed)" if row.timeout_source == "observed" else " (default)"
            )
            timeout_text = f"timeout={row.timeout:g}s{observed}"

        message = (
            f"{row.state}, {timeout_text}, "
            f"verified={row.verified} failed={row.failed}"
        )
        if row.failed:
            message += (
                f" (mismatch={row.mismatched}, error={row.errored}, "
                f"timeout={row.timed_out})"
            )

        detail_parts = [f"{row.module}.{row.class_name}"]
        if row.last_outcome_at is not None:
            detail_parts.append(
                f"last outcome {_age_text(time.time() - row.last_outcome_at)}"
            )
        detail_parts.append(f"{row.samples} sample(s) in 24h")
        detail_parts.append(row.detail)
        registry_evidence = _runtime_status_evidence()
        if registry_evidence:
            detail_parts.append(f"status registry: {registry_evidence}")

        checks.append(
            CheckResult(
                f"Verifier: {row.verifier_id}",
                _verifier_state_status(row.state),
                message,
                details=" | ".join(detail_parts)[:400],
            )
        )
    return checks


def _runtime_status_evidence() -> str:
    """Compact status-registry evidence for verifier rows. Read-only."""
    try:
        from openjarvis.observability import status_registry as registry

        if not registry.publisher_enabled():
            return ""
        statuses = registry.collect_statuses()
    except Exception:  # noqa: BLE001 - diagnostics must never crash doctor
        return ""
    fresh = [
        f"{status.name}={status.state}"
        for status in statuses
        if status.state != registry.UNKNOWN
    ]
    if not fresh:
        return "no fresh component evidence"
    return ", ".join(fresh)


def _status_state_to_check(state: str) -> str:
    """Map a registry state to a doctor status. Only READY is ``ok``."""
    if state == "READY":
        return "ok"
    if state == "FAILED":
        return "fail"
    return "warn"


def _check_status_registry() -> List[CheckResult]:
    """One read-only doctor row per runtime status component.

    ``UNKNOWN``/``STANDBY``/``DEGRADED`` warn instead of passing, so missing
    or stale evidence is visible. Doctor never writes a status record.
    """
    try:
        from openjarvis.observability import status_registry as registry

        if not registry.publisher_enabled():
            return []
        statuses = registry.collect_statuses()
    except Exception as exc:  # pragma: no cover - defensive
        return [
            CheckResult(
                "Runtime status registry",
                "warn",
                f"Could not read runtime status: {exc}",
            )
        ]

    checks: List[CheckResult] = []
    for status in statuses:
        age = status.age_seconds()
        if status.updated_at is None:
            freshness = "never published"
        elif age is not None:
            freshness = f"updated {_age_text(age)}"
        else:
            freshness = "timestamp unavailable"
        details = f"ttl={status.ttl:g}s | {freshness}"
        if status.details:
            safe_details = ", ".join(
                f"{key}={value}" for key, value in status.details
            )
            details = f"{details} | {safe_details}"
        message = status.reason or status.state
        checks.append(
            CheckResult(
                f"Status: {status.name}",
                _status_state_to_check(status.state),
                f"{status.state} - {message}",
                details=details[:400],
            )
        )
    return checks


def _check_nodejs() -> CheckResult:
    """Check Node.js version for Node-backed integrations."""
    node_path = shutil.which("node")
    if not node_path:
        return CheckResult(
            "Node.js",
            "warn",
            "Not found",
            details=(
                "Node.js 22+ is required for ClaudeCodeAgent and the "
                "WhatsApp Baileys channel bridge."
            ),
        )
    try:
        result = subprocess.run(
            ["node", "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        version_str = result.stdout.strip()
        # Parse "v22.1.0" -> (22, 1, 0)
        parts = version_str.lstrip("v").split(".")
        major = int(parts[0])
        if major >= 22:
            return CheckResult("Node.js", "ok", version_str)
        return CheckResult(
            "Node.js",
            "warn",
            f"{version_str} (requires >= v22)",
            details=(
                "Upgrade Node.js for ClaudeCodeAgent and WhatsApp Baileys support."
            ),
        )
    except Exception as exc:
        return CheckResult("Node.js", "warn", f"Error checking version: {exc}")


# -- Main command -------------------------------------------------------------

_STATUS_ICONS = {
    "ok": "[green]\u2713[/green]",
    "info": "[blue]i[/blue]",
    "warn": "[yellow]![/yellow]",
    "fail": "[red]\u2717[/red]",
}


def _run_all_checks(*, probe_remote: bool = False) -> List[CheckResult]:
    """Run all diagnostic checks and return results."""
    checks: List[CheckResult] = []
    checks.append(_check_python_version())
    checks.append(_check_config_exists())
    checks.append(_check_config_parses())
    engine_probes = _probe_engines(probe_remote=probe_remote)
    try:
        checks.extend(_check_engines(engine_probes))
        checks.extend(_check_models(engine_probes))
        checks.append(_check_default_model(engine_probes))
    finally:
        for probe in engine_probes.values():
            if probe.engine is not None:
                try:
                    probe.engine.close()
                except Exception:
                    pass
    checks.extend(_check_optional_deps())
    checks.append(_check_speech_backend())
    checks.append(_check_voice_capabilities())
    checks.append(_check_nodejs())
    checks.append(_check_security_profile())
    checks.append(_check_credential_storage())
    checks.append(_check_verification_capability())
    checks.append(_check_browser_capability())
    checks.extend(_check_verifier_health_rows())
    checks.extend(_check_status_registry())
    return checks


def _results_to_dicts(checks: List[CheckResult]) -> List[Dict[str, Any]]:
    """Convert CheckResult list to JSON-serializable dicts."""
    return [asdict(c) for c in checks]


@click.command()
@click.option("--json", "as_json", is_flag=True, help="Output results as JSON.")
@click.option(
    "--probe-remote",
    is_flag=True,
    help="Also probe engines outside this device (including LAN endpoints).",
)
def doctor(as_json: bool, probe_remote: bool) -> None:
    """Run diagnostic checks on your OpenJarvis installation."""
    checks = _run_all_checks(probe_remote=probe_remote)

    if as_json:
        click.echo(json.dumps(_results_to_dicts(checks), indent=2))
        return

    console = Console()
    console.print()
    console.print("[bold]OpenJarvis Doctor[/bold]")
    console.print()

    table = Table(show_header=True, header_style="bold")
    table.add_column("Status", width=3, justify="center")
    # Names must stay readable: a truncated verifier id (`Verifier:` with the id
    # dropped) makes two different verifiers render identically, which is the
    # one thing a per-verifier report cannot afford. The result column wraps.
    table.add_column("Check", no_wrap=True)
    table.add_column("Result")

    for check in checks:
        icon = _STATUS_ICONS.get(check.status, "?")
        message = check.message
        if check.details:
            message += f"\n  [dim]{check.details}[/dim]"
        table.add_row(icon, check.name, message)

    console.print(table)

    ok_count = sum(1 for c in checks if c.status == "ok")
    warn_count = sum(1 for c in checks if c.status == "warn")
    fail_count = sum(1 for c in checks if c.status == "fail")
    console.print()
    console.print(f"  {ok_count} passed, {warn_count} warnings, {fail_count} failures")
    console.print()

    # Background tasks section
    from openjarvis.cli._bg_state import get_status
    from openjarvis.core.paths import get_config_dir

    scripts_dir = get_config_dir() / ".scripts"
    console.print("[bold]Background tasks[/bold]")
    bg = get_status()
    bg_failed = False

    if bg.rust_extension == "ready":
        console.print("  [green]✓[/green] Rust extension: ready")
    elif bg.rust_extension == "failed":
        console.print(f"  [red]✗[/red] Rust extension: failed — {bg.rust_error[:80]}")
        console.print(
            f"    retry: {scripts_dir}/install-rust.sh && "
            f"{scripts_dir}/build-extension.sh"
        )
        bg_failed = True
    else:
        console.print(
            "  [yellow]…[/yellow] Rust extension: building (run in background)"
        )

    if not bg.models:
        console.print("  [dim]no model downloads tracked[/dim]")
    for model_id, state in bg.models.items():
        if state == "ready":
            console.print(f"  [green]✓[/green] {model_id}: ready")
        elif state == "failed":
            console.print(f"  [red]✗[/red] {model_id}: failed")
            console.print(f"    retry: {scripts_dir}/pull-model.sh {model_id}")
            bg_failed = True
        else:
            console.print(f"  [yellow]…[/yellow] {model_id}: downloading")

    if bg_failed:
        raise click.exceptions.Exit(code=1)
