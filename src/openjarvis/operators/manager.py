"""Operator manager — lifecycle management for autonomous operators."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.operators.loader import load_operator
from openjarvis.operators.types import OperatorManifest

logger = logging.getLogger(__name__)

# Default tick prompt sent to the operative agent
_TICK_PROMPT = "[OPERATOR TICK] Execute your operational protocol."


class OperatorCapabilityError(PermissionError):
    """Raised when an operator is not authorized for its declared reach."""

    def __init__(self, operator_id: str, reasons: List[str]) -> None:
        self.operator_id = operator_id
        self.reasons = list(reasons)
        detail = "; ".join(self.reasons) or "capability policy denied"
        super().__init__(f"Operator {operator_id} capability denied: {detail}")


class OperatorRateLimited(RuntimeError):
    """Raised when an operator tick is throttled by its rate limiter."""

    def __init__(self, operator_id: str, retry_after: float) -> None:
        self.operator_id = operator_id
        self.retry_after = float(retry_after)
        super().__init__(
            f"Operator {operator_id} rate limited; retry after {self.retry_after:.2f}s"
        )


def _numeric(value: Any, default: Any) -> Any:
    """Accept only real numbers (MagicMock attributes never coerce)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    return default


def _bool_value(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def operator_agent_id(operator_id: str) -> str:
    """Capability-policy identity used for an operator."""
    return f"operator:{operator_id}"


def resolve_tool_capabilities(tool_name: str) -> List[str]:
    """Return the capability floor for a tool name (unknown fails closed)."""
    from openjarvis.security.capabilities import (
        DEFAULT_TOOL_CAPABILITIES,
        Capability,
    )

    if tool_name in DEFAULT_TOOL_CAPABILITIES:
        return list(DEFAULT_TOOL_CAPABILITIES[tool_name])
    return [Capability.SYSTEM_ADMIN.value]


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class OperatorManager:
    """Manages operator manifests and their lifecycle via the TaskScheduler.

    Parameters
    ----------
    system:
        A ``JarvisSystem`` instance (used to access scheduler, session_store,
        memory_backend, capability policy, and to run operators via
        ``system.ask()``).
    """

    def __init__(self, system: Any) -> None:
        self._system = system
        self._manifests: Dict[str, OperatorManifest] = {}
        self._rate_limiters: Dict[str, Tuple[Tuple[Any, ...], Any]] = {}
        self._runtime: Dict[str, Dict[str, Any]] = {}

    # -- Registration --------------------------------------------------------

    def register(self, manifest: OperatorManifest) -> None:
        """Register an operator manifest."""
        self._manifests[manifest.id] = manifest
        if manifest.id not in self._runtime:
            persisted = self._load_persisted_runtime(manifest.id)
            self._runtime[manifest.id] = (
                persisted if persisted is not None else self._empty_runtime()
            )
        logger.info("Registered operator: %s", manifest.id)

    def discover(self, directory: str | Path) -> List[OperatorManifest]:
        """Discover and register operator manifests from a directory.

        Scans for ``*.toml`` files in *directory* and loads each as an
        operator manifest.
        """
        directory = Path(directory).expanduser()
        found: List[OperatorManifest] = []
        if not directory.is_dir():
            return found
        for toml_path in sorted(directory.glob("*.toml")):
            try:
                manifest = load_operator(toml_path)
                self.register(manifest)
                found.append(manifest)
            except Exception:
                logger.warning("Failed to load operator from %s", toml_path)
        return found

    # -- Capability policy ---------------------------------------------------

    def evaluate_capabilities(
        self,
        operator_id: str,
        tools: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Evaluate an operator's declared reach against the RBAC policy.

        Rules (fail closed):
        - Every capability in ``manifest.required_capabilities`` must be
          granted by the system's ``CapabilityPolicy`` for identity
          ``operator:<id>`` (when a policy object is attached).
        - Every declared tool's canonical capability floor must be a subset
          of ``manifest.required_capabilities`` when the manifest declares
          any; an under-declared manifest is rejected.
        - Every tool capability must also pass the capability policy.

        Returns a dict with ``ok``, ``allowed_tools``, ``denied_tools`` and
        ``reasons``.
        """
        manifest = self._manifests.get(operator_id)
        if manifest is None:
            raise KeyError(f"Operator not registered: {operator_id}")

        tool_list = list(manifest.tools if tools is None else tools)
        declared = set(manifest.required_capabilities or [])
        policy = getattr(self._system, "capability_policy", None)
        agent_id = operator_agent_id(operator_id)
        reasons: List[str] = []
        denied_tools: Dict[str, List[str]] = {}

        if policy is not None:
            for capability in sorted(declared):
                if not policy.check(agent_id, capability, ""):
                    reasons.append(f"required capability '{capability}' denied")

        allowed_tools: List[str] = []
        for tool in tool_list:
            caps = resolve_tool_capabilities(tool)
            missing_declared = (
                sorted(set(caps) - declared) if declared else []
            )
            if missing_declared:
                denied_tools[tool] = missing_declared
                reasons.append(
                    f"tool '{tool}' needs undeclared capability "
                    f"{', '.join(missing_declared)}"
                )
                continue
            denied_caps = []
            if policy is not None:
                for capability in caps:
                    if not policy.check(agent_id, capability, tool):
                        denied_caps.append(capability)
            if denied_caps:
                denied_tools[tool] = denied_caps
                reasons.append(
                    f"tool '{tool}' capability denied: {', '.join(denied_caps)}"
                )
                continue
            allowed_tools.append(tool)

        return {
            "ok": not reasons,
            "allowed_tools": allowed_tools,
            "denied_tools": denied_tools,
            "reasons": reasons,
        }

    def authorize(self, operator_id: str, tools: Optional[List[str]] = None) -> None:
        """Raise :class:`OperatorCapabilityError` if the operator is denied."""
        result = self.evaluate_capabilities(operator_id, tools)
        if not result["ok"]:
            raise OperatorCapabilityError(operator_id, result["reasons"])

    def authorize_tick(self, operator_id: str, tools: List[str]) -> List[str]:
        """Authorize a scheduled tick; returns the tool list unchanged."""
        manifest = self._manifests.get(operator_id)
        if manifest is None:
            # A scheduler task for an operator this process does not know
            # about cannot be authorized; fail closed.
            raise OperatorCapabilityError(
                operator_id,
                ["operator manifest not registered; capability check refused"],
            )
        # Validate the manifest's declared tool set and the task's tool list.
        self.authorize(operator_id, tools)
        return list(tools)

    # -- Rate limiting -------------------------------------------------------

    def _rate_limit_settings(self, manifest: OperatorManifest) -> Tuple[bool, int, int]:
        cfg = getattr(self._system, "config", None)
        op_cfg = getattr(cfg, "operators", None)
        enabled = _bool_value(
            getattr(op_cfg, "rate_limit_enabled", None), True
        )
        rpm = int(_numeric(getattr(op_cfg, "rate_limit_rpm", None), 30))
        burst = int(_numeric(getattr(op_cfg, "rate_limit_burst", None), 3))
        settings = manifest.settings or {}
        enabled = _bool_value(settings.get("rate_limit_enabled"), enabled)
        rpm = int(_numeric(settings.get("rate_limit_rpm"), rpm))
        burst = int(_numeric(settings.get("rate_limit_burst"), burst))
        return enabled, max(1, rpm), max(1, burst)

    def _rate_limiter(self, manifest: OperatorManifest):
        from openjarvis.security.rate_limiter import RateLimitConfig, RateLimiter

        enabled, rpm, burst = self._rate_limit_settings(manifest)
        signature = (enabled, rpm, burst)
        cached = self._rate_limiters.get(manifest.id)
        if cached is not None and cached[0] == signature:
            return cached[1]
        limiter = RateLimiter(
            RateLimitConfig(
                requests_per_minute=rpm,
                burst_size=burst,
                enabled=enabled,
            )
        )
        self._rate_limiters[manifest.id] = (signature, limiter)
        return limiter

    def check_rate_limit(self, operator_id: str) -> None:
        """Consume one tick token or raise :class:`OperatorRateLimited`."""
        manifest = self._manifests.get(operator_id)
        if manifest is None:
            raise KeyError(f"Operator not registered: {operator_id}")
        allowed, wait = self._rate_limiter(manifest).check(
            operator_agent_id(operator_id)
        )
        if not allowed:
            raise OperatorRateLimited(operator_id, wait)

    # -- Health / heartbeat --------------------------------------------------

    @staticmethod
    def _empty_runtime() -> Dict[str, Any]:
        return {
            "last_tick_at": None,
            "last_success_at": None,
            "last_error": "",
            "last_duration_ms": None,
            "consecutive_failures": 0,
            "total_ticks": 0,
            "total_failures": 0,
        }

    def _runtime_store(self) -> Any:
        """Return the scheduler's persistent store when one is attached."""
        scheduler = getattr(self._system, "scheduler", None)
        return getattr(scheduler, "_store", None)

    def _normalize_runtime(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        state = self._empty_runtime()
        if not isinstance(raw, dict):
            return state
        for key in ("last_tick_at", "last_success_at", "last_error"):
            value = raw.get(key)
            if value is not None:
                state[key] = str(value)
        for key in ("consecutive_failures", "total_ticks", "total_failures"):
            value = _numeric(raw.get(key), state[key])
            state[key] = max(0, int(value))
        duration = _numeric(raw.get("last_duration_ms"), None)
        state["last_duration_ms"] = (
            round(max(0.0, float(duration)), 2) if duration is not None else None
        )
        return state

    def _load_persisted_runtime(
        self, operator_id: str
    ) -> Optional[Dict[str, Any]]:
        store = self._runtime_store()
        loader = getattr(store, "get_operator_runtime", None)
        if not callable(loader):
            return None
        try:
            loaded = loader(operator_id)
        except Exception as exc:
            logger.debug(
                "Could not load persisted runtime for %s: %s", operator_id, exc
            )
            return None
        if not isinstance(loaded, dict):
            return None
        return self._normalize_runtime(loaded)

    def _persist_runtime(self, operator_id: str, state: Dict[str, Any]) -> None:
        store = self._runtime_store()
        saver = getattr(store, "save_operator_runtime", None)
        if not callable(saver):
            return
        try:
            saver(operator_id, dict(state))
        except Exception as exc:
            # A persistence failure must never fail the tick itself.
            logger.warning(
                "Could not persist runtime for operator %s: %s",
                operator_id,
                exc,
            )

    def record_tick(
        self,
        operator_id: str,
        success: bool,
        *,
        error: str = "",
        duration_seconds: Optional[float] = None,
    ) -> None:
        """Record a completed tick for heartbeat and health tracking."""
        state = self._runtime.setdefault(operator_id, self._empty_runtime())
        now = datetime.now(timezone.utc).isoformat()
        state["last_tick_at"] = now
        state["total_ticks"] += 1
        if duration_seconds is not None:
            state["last_duration_ms"] = round(max(0.0, duration_seconds) * 1000, 2)
        if success:
            state["last_success_at"] = now
            state["last_error"] = ""
            state["consecutive_failures"] = 0
        else:
            state["total_failures"] += 1
            state["consecutive_failures"] += 1
            state["last_error"] = str(error or "tick failed")[:500]
        self._persist_runtime(operator_id, state)

    def runtime_state(self, operator_id: str) -> Dict[str, Any]:
        state = self._runtime.get(operator_id)
        if state is None:
            persisted = self._load_persisted_runtime(operator_id)
            state = persisted if persisted is not None else self._empty_runtime()
            self._runtime[operator_id] = state
        return dict(state)

    def _heartbeat_timeout(self, manifest: OperatorManifest) -> float:
        settings = manifest.settings or {}
        configured = _numeric(settings.get("heartbeat_timeout_seconds"), None)
        if configured is not None and configured > 0:
            return float(configured)
        if manifest.schedule_type == "interval":
            interval = _numeric(manifest.schedule_value, None)
            if interval is not None and interval > 0:
                return float(max(2 * interval, 60))
        cfg = getattr(self._system, "config", None)
        op_cfg = getattr(cfg, "operators", None)
        return float(
            max(
                1,
                _numeric(
                    getattr(op_cfg, "heartbeat_timeout_seconds", None), 3600
                ),
            )
        )

    def _unhealthy_threshold(self, manifest: OperatorManifest) -> int:
        settings = manifest.settings or {}
        configured = _numeric(settings.get("unhealthy_after_failures"), None)
        if configured is not None and configured > 0:
            return int(configured)
        cfg = getattr(self._system, "config", None)
        op_cfg = getattr(cfg, "operators", None)
        return int(
            max(
                1,
                _numeric(
                    getattr(op_cfg, "unhealthy_after_failures", None), 3
                ),
            )
        )

    def _recent_run(self, scheduler: Any, task_id: str) -> Optional[Dict[str, Any]]:
        store = getattr(scheduler, "_store", None)
        if store is None:
            return None
        try:
            if hasattr(store, "get_run_logs"):
                runs = store.get_run_logs(task_id, limit=1)
            elif hasattr(store, "get_runs"):
                runs = store.get_runs(task_id, limit=1)
            else:
                return None
        except Exception:
            return None
        if runs and isinstance(runs[0], dict):
            return runs[0]
        return None

    def _compute_health(
        self,
        manifest: OperatorManifest,
        task_status: str,
        last_run: Optional[str],
        recent_run: Optional[Dict[str, Any]],
    ) -> Tuple[str, Dict[str, Any]]:
        runtime = self.runtime_state(manifest.id)
        consecutive = int(runtime.get("consecutive_failures", 0))
        last_error = str(runtime.get("last_error", "") or "")
        if recent_run is not None:
            if not recent_run.get("success") and not last_error:
                last_error = str(recent_run.get("error", "") or "tick failed")[:500]

        if task_status == "registered":
            return "registered", runtime
        if task_status in ("paused", "cancelled", "completed"):
            return task_status, runtime

        # Active task: pending until the first tick, then heartbeat-based.
        last_tick = runtime.get("last_tick_at") or last_run
        if not last_tick:
            return "pending", runtime

        last_dt = _parse_iso(last_tick)
        timeout = self._heartbeat_timeout(manifest)
        if last_dt is not None:
            age = (datetime.now(timezone.utc) - last_dt).total_seconds()
            if age > timeout:
                return "stalled", runtime

        if consecutive >= self._unhealthy_threshold(manifest):
            return "degraded", runtime
        return "healthy", runtime

    # -- Lifecycle -----------------------------------------------------------

    def activate(self, operator_id: str) -> str:
        """Activate an operator by creating a scheduler task.

        Returns the scheduler task ID (deterministic: ``operator:{id}``).
        Raises ``KeyError`` if the operator is not registered,
        ``OperatorCapabilityError`` if its declared reach is not authorized,
        or ``RuntimeError`` if the scheduler is not available.
        """
        manifest = self._manifests.get(operator_id)
        if manifest is None:
            raise KeyError(f"Operator not registered: {operator_id}")

        scheduler = self._system.scheduler
        if scheduler is None:
            raise RuntimeError(
                "TaskScheduler not available. Enable [scheduler] in config."
            )

        self.authorize(operator_id)

        task_id = f"operator:{operator_id}"

        # Check if already active
        try:
            existing = scheduler.list_tasks()
            for t in existing:
                if t.id == task_id and t.status == "active":
                    logger.info("Operator %s already active", operator_id)
                    return task_id
        except Exception:
            pass

        tools_str = ",".join(manifest.tools) if manifest.tools else ""
        metadata: Dict[str, Any] = {
            "operator_id": operator_id,
            "system_prompt": manifest.system_prompt,
            "temperature": manifest.temperature,
            "max_turns": manifest.max_turns,
            "metrics": manifest.metrics,
            "required_capabilities": list(manifest.required_capabilities),
        }

        # Use the scheduler's create_task but with a deterministic ID
        task = scheduler.create_task(
            prompt=_TICK_PROMPT,
            schedule_type=manifest.schedule_type,
            schedule_value=manifest.schedule_value,
            agent="operative",
            tools=tools_str,
            metadata=metadata,
        )

        # Override the random ID with our deterministic one
        task_dict = task.to_dict()
        task_dict["id"] = task_id
        scheduler._store.save_task(task_dict)
        logger.info("Activated operator %s (task_id=%s)", operator_id, task_id)
        return task_id

    def deactivate(self, operator_id: str) -> None:
        """Deactivate an operator by cancelling its scheduler task."""
        scheduler = self._system.scheduler
        if scheduler is None:
            raise RuntimeError("TaskScheduler not available.")
        task_id = f"operator:{operator_id}"
        try:
            scheduler.cancel_task(task_id)
            logger.info("Deactivated operator %s", operator_id)
        except KeyError:
            logger.warning("No active task for operator %s", operator_id)

    def pause(self, operator_id: str) -> None:
        """Pause an active operator."""
        scheduler = self._system.scheduler
        if scheduler is None:
            raise RuntimeError("TaskScheduler not available.")
        scheduler.pause_task(f"operator:{operator_id}")
        logger.info("Paused operator %s", operator_id)

    def resume(self, operator_id: str) -> None:
        """Resume a paused operator."""
        scheduler = self._system.scheduler
        if scheduler is None:
            raise RuntimeError("TaskScheduler not available.")
        scheduler.resume_task(f"operator:{operator_id}")
        logger.info("Resumed operator %s", operator_id)

    def status(self) -> List[Dict[str, Any]]:
        """Return status of all registered operators.

        Merges manifest info with scheduler task state, runtime heartbeat
        and an overall ``health`` classification.
        """
        results: List[Dict[str, Any]] = []
        scheduler = self._system.scheduler
        for op_id, manifest in self._manifests.items():
            runtime = self.runtime_state(op_id)
            info: Dict[str, Any] = {
                "id": op_id,
                "name": manifest.name,
                "description": manifest.description,
                "schedule_type": manifest.schedule_type,
                "schedule_value": manifest.schedule_value,
                "tools": manifest.tools,
                "required_capabilities": list(manifest.required_capabilities),
                "metrics": manifest.metrics,
                "status": "registered",
                "next_run": None,
                "last_run": None,
                "health": "registered",
                "consecutive_failures": runtime.get("consecutive_failures", 0),
                "total_ticks": runtime.get("total_ticks", 0),
                "total_failures": runtime.get("total_failures", 0),
                "last_success_at": runtime.get("last_success_at"),
                "last_error": runtime.get("last_error", ""),
            }
            task_status = "registered"
            recent_run = None
            if scheduler is not None:
                task_id = f"operator:{op_id}"
                try:
                    tasks = scheduler.list_tasks()
                    for t in tasks:
                        if t.id == task_id:
                            task_status = t.status
                            info["status"] = t.status
                            info["next_run"] = t.next_run
                            info["last_run"] = t.last_run
                            break
                    if task_status != "registered":
                        recent_run = self._recent_run(scheduler, task_id)
                except Exception:
                    pass
            health, _ = self._compute_health(
                manifest, task_status, info["last_run"], recent_run
            )
            info["health"] = health
            if recent_run is not None and not info["last_error"]:
                info["last_error"] = str(recent_run.get("error", "") or "")[:500]
            results.append(info)
        return results

    def health(self) -> List[Dict[str, Any]]:
        """Return enriched status entries including liveness classification."""
        return self.status()

    def run_once(self, operator_id: str) -> str:
        """Execute a single tick of an operator immediately.

        Useful for development and testing. Returns the agent's response.
        Raises ``OperatorCapabilityError`` when policy denies the operator,
        ``OperatorRateLimited`` when the tick is throttled, and
        ``KeyError`` when the operator is not registered.
        """
        manifest = self._manifests.get(operator_id)
        if manifest is None:
            raise KeyError(f"Operator not registered: {operator_id}")

        self.authorize(operator_id)
        self.check_rate_limit(operator_id)

        tools_list = manifest.tools if manifest.tools else None
        started = time.monotonic()
        try:
            result = self._system.ask(
                _TICK_PROMPT,
                agent="operative",
                tools=tools_list,
                system_prompt=manifest.system_prompt,
                operator_id=operator_id,
                temperature=manifest.temperature,
            )
        except Exception as exc:
            self.record_tick(
                operator_id,
                False,
                error=str(exc),
                duration_seconds=time.monotonic() - started,
            )
            raise
        self.record_tick(
            operator_id,
            True,
            duration_seconds=time.monotonic() - started,
        )
        if isinstance(result, dict):
            return result.get("content", str(result))
        return str(result)

    # -- Metrics -------------------------------------------------------------

    def _telemetry_aggregator(self):
        aggregator = getattr(self._system, "telemetry", None)
        if aggregator is not None and hasattr(aggregator, "summary"):
            return aggregator
        # A real JarvisSystem exposes telemetry_store/config, not an
        # aggregator; construct the read-only query layer when possible.
        config = getattr(self._system, "config", None)
        telemetry_cfg = getattr(config, "telemetry", None)
        db_path = getattr(telemetry_cfg, "db_path", None)
        if not isinstance(db_path, (str, Path)) or not str(db_path):
            store = getattr(self._system, "telemetry_store", None)
            db_path = getattr(store, "_db_path", None)
        if not isinstance(db_path, (str, Path)) or not str(db_path):
            return None
        try:
            from openjarvis.telemetry.aggregator import TelemetryAggregator

            return TelemetryAggregator(db_path)
        except Exception as exc:
            logger.warning("Could not open telemetry aggregator: %s", exc)
            return None

    def collect_metrics(
        self,
        operator_id: str,
        *,
        since: Optional[float] = None,
        until: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Collect telemetry metrics declared in the operator's manifest.

        Reads the ``metrics`` list from :class:`OperatorManifest` and queries
        the system's telemetry aggregator (when available) for matching
        statistics.  Only fields explicitly listed in ``manifest.metrics`` are
        returned, giving operators fine-grained control over what data they
        expose.

        Parameters
        ----------
        operator_id:
            ID of the registered operator.
        since:
            Optional Unix timestamp; restrict stats to records after this time.
        until:
            Optional Unix timestamp; restrict stats to records before this time.

        Returns
        -------
        Dict[str, Any]
            Mapping of ``{metric_name: value}`` for every metric declared in
            the manifest that could be resolved.  Unknown metric names are
            silently skipped and logged at DEBUG level.

        Raises
        ------
        KeyError
            If *operator_id* is not registered.
        """
        manifest = self._manifests.get(operator_id)
        if manifest is None:
            raise KeyError(f"Operator not registered: {operator_id}")

        if not manifest.metrics:
            logger.debug(
                "Operator %s declares no metrics; returning empty dict.",
                operator_id,
            )
            return {}

        aggregator = self._telemetry_aggregator()
        if aggregator is None:
            logger.warning(
                "TelemetryAggregator not available on system; "
                "cannot collect metrics for operator %s.",
                operator_id,
            )
            return {}

        try:
            summary = aggregator.summary(since=since, until=until)
        except Exception as exc:
            logger.error(
                "Failed to query telemetry for operator %s: %s",
                operator_id,
                exc,
            )
            return {}

        # Build a flat lookup of all available summary-level stats
        available: Dict[str, Any] = {
            "total_calls": summary.total_calls,
            "total_tokens": summary.total_tokens,
            "total_cost": summary.total_cost,
            "total_latency": summary.total_latency,
            "total_energy_joules": summary.total_energy_joules,
            "avg_throughput_tok_per_sec": (summary.avg_throughput_tok_per_sec),
            "avg_gpu_utilization_pct": summary.avg_gpu_utilization_pct,
            "avg_energy_per_output_token_joules": (
                summary.avg_energy_per_output_token_joules
            ),
            "avg_throughput_per_watt": summary.avg_throughput_per_watt,
            "total_prefill_energy_joules": (summary.total_prefill_energy_joules),
            "total_decode_energy_joules": (summary.total_decode_energy_joules),
            "avg_mean_itl_ms": summary.avg_mean_itl_ms,
            "avg_median_itl_ms": summary.avg_median_itl_ms,
            "avg_p95_itl_ms": summary.avg_p95_itl_ms,
        }

        collected: Dict[str, Any] = {}
        for metric in manifest.metrics:
            if metric in available:
                collected[metric] = available[metric]
            else:
                logger.debug(
                    "Operator %s requested unknown metric '%s'; skipping.",
                    operator_id,
                    metric,
                )

        logger.info(
            "Collected %d/%d metrics for operator %s.",
            len(collected),
            len(manifest.metrics),
            operator_id,
        )
        return collected

    def get_manifest(self, operator_id: str) -> Optional[OperatorManifest]:
        """Return the manifest for an operator, or None."""
        return self._manifests.get(operator_id)

    @property
    def manifests(self) -> Dict[str, OperatorManifest]:
        """All registered manifests."""
        return dict(self._manifests)


__all__ = [
    "OperatorCapabilityError",
    "OperatorManager",
    "OperatorRateLimited",
    "operator_agent_id",
    "resolve_tool_capabilities",
]
