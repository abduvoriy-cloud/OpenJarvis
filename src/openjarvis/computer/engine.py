"""Mission 15 Project Sight execution engine.

The engine wraps the existing Mission 8.7 desktop backend, tools and verifiers
instead of creating a parallel desktop subsystem.  It adds:

* explicit plan creation/persistence and plan-level approvals bound to the
  immutable plan hash;
* fresh, exact grounding before every action (never fuzzy matching);
* one action record per primitive with pre/post-conditions and verification;
* stop-on-abnormal-outcome with honest terminal statuses;
* redacted, persistent receipts (no typed text, OCR text or screenshots);
* cancellation, duplicate-run refusal and interrupted-run recovery.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any, Mapping, Optional

from openjarvis.computer.files import SafeFileError, SafeFileService
from openjarvis.computer.models import (
    PLAN_TERMINAL_STATUSES,
    ActionRecord,
    ActionStatus,
    Approval,
    ComputerError,
    ComputerPlan,
    ComputerStateError,
    PlanStatus,
    PlanStep,
    Receipt,
    SafetyLevel,
    digest,
    new_id,
    now_ts,
    redact_text_occurrences,
    typed_text_values,
)
from openjarvis.computer.observer import (
    _TYPEABLE_ROLES,
    GROUNDING_RETRY_POLICY,
    MAX_GROUNDING_MAX_ATTEMPTS,
    RETRYABLE_GROUNDING_CODES,
    DesktopObserver,
    receipt_summary,
)
from openjarvis.computer.planner import ComputerPlanner
from openjarvis.computer.safety import (
    classify_step,
    normalize_open_app,
    normalize_shortcut,
)
from openjarvis.computer.store import ComputerStore, summarize_receipt
from openjarvis.computer.terminal import TerminalError, TerminalService
from openjarvis.computer.vision_locator import VisionLocator, VisionLocatorError
from openjarvis.core.types import VerificationStatus
from openjarvis.tools.desktop import (
    DesktopActivateTool,
    DesktopBackendError,
    DesktopClickTool,
    DesktopScrollTool,
    DesktopTypeTool,
    _observation_digest,
)
from openjarvis.tools.desktop_safety import validate_point

#: Metadata keys safe to persist in an action result / receipt.
_SAFE_RESULT_KEYS = frozenset(
    {
        "success",
        "x",
        "y",
        "button",
        "count",
        "changed",
        "window_id",
        "element_id",
        "role",
        "direction",
        "notches",
        "text_length",
        "window_count",
        "element_count",
        "foreground_app",
        "foreground_title",
        "foreground_window_id",
        "ocr_available",
        "ocr_line_count",
        "observed_at",
        "duration_ms",
        "attempts",
        "waited_ms",
        "baseline_sha256",
        "observation_sha256",
        "state_sha256_before",
        "state_sha256_after",
        "launched",
        "app_id",
        "executable",
        "pid",
        "shortcut",
        "sent",
        "failure_category",
        "blocked",
        "refusal",
        "post_observe_ok",
        "ocr_requested",
        "control_count",
        "field_count",
        "window_title",
        "application",
        "title",
        "partial",
        "menu_items",
        "window_action",
        "bounds",
        "minimized",
        "maximized",
        "path",
        "mode",
        "size_bytes",
        "entry_count",
        "match_count",
        "returncode",
        "timed_out",
        "command_length",
        "found",
        "content_sha256",
        "url",
        "final_url",
        "title_sha256",
        "text_length",
        "text_sha256",
        "clicked",
        "typed_length",
        "target_sha256",
        "coordinate_source",
        "label_sha256",
        "corroborated",
        "model",
        "observation_id",
    }
)

_DESKTOP_PRIMITIVES = frozenset(
    {
        "observe",
        "windows",
        "inspect",
        "focus_app",
        "click",
        "double_click",
        "scroll",
        "type_text",
        "keyboard_shortcut",
        "navigate_menu",
        "open_app",
        "wait_for_change",
        "manage_window",
        "open_file",
        "reveal_path",
        "vision_locate",
    }
)

_SAFE_EVIDENCE_KEYS = frozenset(
    {
        "contract_id",
        "backend",
        "captured_at",
        "action",
        "target",
        "window_id",
        "role",
        "app",
        "x",
        "y",
        "button",
        "count",
        "state_sha256_before",
        "state_sha256_after",
        "changed",
        "post_observe_ok",
        "text_length",
        "ocr_requested",
        "window_count",
        "element_count",
        "observation_sha256",
        "foreground_app",
        "foreground_title",
        "foreground_window_id",
        "direction",
        "notches",
        "capture_max_width",
        "capture_max_height",
    }
)


def _redact_deep(value: Any, secrets: list[str]) -> Any:
    """Recursively remove typed input text from human-readable receipt fields."""
    if not secrets:
        return value
    if isinstance(value, str):
        return redact_text_occurrences(value, secrets)
    if isinstance(value, Mapping):
        return {str(k): _redact_deep(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_deep(item, secrets) for item in value]
    if isinstance(value, tuple):
        return [_redact_deep(item, secrets) for item in value]
    return value


def _final_status(statuses: list[str]) -> str:
    """Preference: FAILED > BLOCKED > UNVERIFIED > CANCELLED > VERIFIED."""
    if not statuses:
        return PlanStatus.FAILED.value
    if any(status == ActionStatus.FAILED.value for status in statuses):
        return PlanStatus.FAILED.value
    if any(status == ActionStatus.BLOCKED.value for status in statuses):
        return PlanStatus.BLOCKED.value
    if any(status == ActionStatus.UNVERIFIED.value for status in statuses):
        return PlanStatus.UNVERIFIED.value
    if any(status == ActionStatus.CANCELLED.value for status in statuses):
        return PlanStatus.CANCELLED.value
    if all(status == ActionStatus.VERIFIED.value for status in statuses):
        return PlanStatus.VERIFIED.value
    return PlanStatus.UNVERIFIED.value


def _plan_secrets(plan: ComputerPlan) -> list[str]:
    secrets: list[str] = []
    for step in plan.steps:
        secrets.extend(typed_text_values(step.params))
    return secrets


class ComputerEngine:
    """Grounded desktop observation, planning, approval and execution."""

    def __init__(
        self,
        *,
        backend: Any = None,
        config: Any = None,
        store: Optional[ComputerStore] = None,
        context: Any = None,
        vision_provider: Any = None,
        browser_tools: Any = None,
    ) -> None:
        self._injected_backend = backend
        self.config = config
        self.observer = DesktopObserver(backend=backend, config=config)
        self.store = store or ComputerStore()
        self.context = context
        self.planner = ComputerPlanner()
        self._files = SafeFileService(config)
        self._terminal = TerminalService(config)
        self._vision = VisionLocator(config, provider=vision_provider)
        self._browser_tools = browser_tools
        self._browser_tool_cache: dict[str, Any] = {}
        tool_kwargs = {
            "backend": backend,
            "max_width": self.observer.max_width,
            "max_height": self.observer.max_height,
            "timeout_seconds": self.observer.timeout_seconds,
            "allow_ocr": self.observer.allow_ocr,
        }
        self._click_tool = DesktopClickTool(**tool_kwargs)
        self._type_tool = DesktopTypeTool(**tool_kwargs)
        self._scroll_tool = DesktopScrollTool(**tool_kwargs)
        self._activate_tool = DesktopActivateTool(**tool_kwargs)

    # -- access / capability -------------------------------------------------

    def _require_desktop(self) -> None:
        self.observer.require_enabled()

    def _require_backend_available(self) -> dict[str, Any]:
        self._require_desktop()
        capability = self.observer.capability()
        if capability.get("available") is False:
            reason = str(capability.get("reason") or "backend unavailable")
            raise ComputerError(f"Desktop backend is unavailable: {reason[:200]}")
        return capability

    def backend_capability(self) -> dict[str, Any]:
        return self.observer.capability()

    # -- read-only observation ----------------------------------------------

    def observe(
        self,
        *,
        include_ocr: Optional[bool] = None,
        include_inference: bool = True,
    ) -> dict[str, Any]:
        self._require_backend_available()
        return self.observer.observe(
            include_ocr=include_ocr,
            include_inference=include_inference,
        )

    def windows(self, *, include_ocr: bool = False) -> dict[str, Any]:
        self._require_backend_available()
        return self.observer.windows(include_ocr=include_ocr)

    def inspect(
        self,
        target: str = "",
        *,
        window_id: str = "",
        include_ocr: bool = False,
    ) -> dict[str, Any]:
        self._require_backend_available()
        return self.observer.inspect(
            window_id=window_id,
            target=target,
            include_ocr=include_ocr,
        )

    # -- plans ---------------------------------------------------------------

    def plan(
        self,
        goal: str = "",
        *,
        plan_data: Any = None,
        project: str = "",
        context: Any = None,
        plan_id: Optional[str] = None,
        source: Optional[str] = None,
        notes: Optional[list[str]] = None,
        persist: bool = True,
    ) -> ComputerPlan:
        effective_context = context if context is not None else self.context
        plan = self.planner.plan(
            goal,
            plan_data=plan_data,
            project=project,
            context=effective_context,
            plan_id=plan_id,
            source=source,
            notes=notes,
        )
        if persist:
            self.store.save_plan(plan)
        return plan

    def get_plan(self, plan_id: str) -> Optional[ComputerPlan]:
        return self.store.get_plan(plan_id)

    def list_plans(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_plans(limit=limit)

    def list_receipts(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_receipts(limit=limit)

    def get_receipt(self, receipt_id: str) -> Optional[Receipt]:
        return self.store.get_receipt(receipt_id)

    def find_receipt(self, reference: str) -> Optional[Receipt]:
        return self.store.find_receipt(reference)

    def history(self, *, limit: int = 20) -> dict[str, Any]:
        return {
            "plans": self.store.list_plans(limit=limit),
            "receipts": self.store.list_receipts(limit=limit),
        }

    def _require_plan(self, plan_id: str) -> ComputerPlan:
        plan = self.store.get_plan(plan_id)
        if plan is None:
            raise ComputerStateError(f"plan not found: {plan_id}")
        return plan

    @staticmethod
    def _integrity_error(plan: ComputerPlan) -> str:
        expected_hash = plan.compute_hash()
        if not plan.plan_hash or plan.plan_hash != expected_hash:
            return "plan hash does not match its stored goal/steps; refusing to trust the plan"
        for step in plan.steps:
            expected_binding = digest(step.binding_payload())[:32]
            if not step.binding or step.binding != expected_binding:
                return (
                    f"action {step.action_id} failed its immutable binding check; "
                    "refusing to trust the plan"
                )
        return ""

    def _recheck_safety(self, plan: ComputerPlan) -> str:
        """Re-classify every step at execution time. Returns blocked reason."""
        for step in plan.steps:
            decision = classify_step(step.type, step.target, step.params)
            step.safety_level = int(decision.level)
            step.requires_approval = bool(decision.requires_approval)
            step.blocked_reason = str(decision.refusal if decision.blocked else "")
            step.safety_reason = str(decision.reason)
            if int(decision.level) >= int(SafetyLevel.BLOCKED):
                return f"{step.action_id}: {step.blocked_reason or step.safety_reason}"
        return ""

    def _mark_blocked(self, plan: ComputerPlan, reason: str) -> ComputerPlan:
        plan.status = PlanStatus.BLOCKED.value
        plan.failure_reason = str(reason)[:500]
        self.store.save_plan(plan)
        return plan

    def approve(
        self,
        plan_id: str,
        *,
        approver: str = "local_user",
        reason: str = "",
    ) -> ComputerPlan:
        """Record explicit plan-level approval bound to the exact plan hash."""
        plan = self._require_plan(plan_id)
        integrity = self._integrity_error(plan)
        if integrity:
            self._mark_blocked(plan, integrity)
            raise ComputerStateError(integrity)
        if (
            plan.status in PLAN_TERMINAL_STATUSES
            or plan.status == PlanStatus.EXECUTING.value
        ):
            raise ComputerStateError(
                f"plan {plan_id} is already {plan.status}; approval cannot be changed"
            )
        blocked = self._recheck_safety(plan)
        if blocked:
            self._mark_blocked(plan, f"blocked step: {blocked}")
            raise ComputerStateError(
                f"plan {plan_id} contains a blocked step: {blocked}"
            )
        approval = Approval(
            approval_id=new_id("apr"),
            scope="computer_plan",
            approver=str(approver or "local_user")[:120],
            reason=str(reason or "")[:500],
            approved_at=now_ts(),
            binding=plan.plan_hash,
            plan_hash=plan.plan_hash,
        )
        plan.approval = approval.to_dict()
        plan.status = PlanStatus.APPROVED.value
        plan.failure_reason = ""
        self.store.save_plan(plan)
        return plan

    def reject(
        self,
        plan_id: str,
        *,
        approver: str = "local_user",
        reason: str = "",
    ) -> ComputerPlan:
        """Explicitly reject a plan; rejected plans never execute."""
        plan = self._require_plan(plan_id)
        if plan.status == PlanStatus.EXECUTING.value:
            raise ComputerStateError(
                f"plan {plan_id} is executing; request cancellation instead"
            )
        if plan.status in PLAN_TERMINAL_STATUSES:
            return plan
        text = str(reason or "Rejected by operator").strip()
        plan.status = PlanStatus.CANCELLED.value
        plan.failure_reason = f"rejected by {approver or 'local_user'}: {text}"[:500]
        plan.approval = None
        plan.notes = [
            *plan.notes,
            f"Plan rejected by {approver or 'local_user'}: {text}"[:300],
        ]
        self.store.save_plan(plan)
        return plan

    def cancel(
        self, plan_id: str, *, reason: str = "Cancelled by user"
    ) -> ComputerPlan:
        plan = self._require_plan(plan_id)
        if plan.status in PLAN_TERMINAL_STATUSES:
            return plan
        text = str(reason or "Cancelled by user")[:300]
        if plan.status == PlanStatus.EXECUTING.value:
            # The running engine polls this cancellation marker; it remains
            # responsible for writing the final honest status and receipt.
            self.store.request_cancel(plan_id, reason=text)
            return plan
        self.store.request_cancel(plan_id, reason=text)
        plan.status = PlanStatus.CANCELLED.value
        plan.failure_reason = text
        self.store.save_plan(plan)
        return plan

    # -- execution -----------------------------------------------------------

    def _approval_valid(self, plan: ComputerPlan) -> bool:
        approval = plan.approval
        if not isinstance(approval, Mapping):
            return False
        if str(approval.get("plan_hash") or "") != plan.plan_hash:
            return False
        if str(approval.get("binding") or "") != plan.plan_hash:
            return False
        return bool(str(approval.get("approval_id") or "").strip())

    @staticmethod
    def _plan_requires_desktop(plan: ComputerPlan) -> bool:
        return any(step.type in _DESKTOP_PRIMITIVES for step in plan.steps)

    def run(self, plan_id: str) -> Receipt:
        """Execute one explicitly approved/planned stored plan exactly once."""
        plan = self._require_plan(plan_id)
        if self._plan_requires_desktop(plan):
            self._require_backend_available()

        integrity = self._integrity_error(plan)
        if integrity:
            self._mark_blocked(plan, integrity)
            raise ComputerStateError(integrity)

        if plan.status == PlanStatus.EXECUTING.value:
            plan.status = PlanStatus.UNVERIFIED.value
            plan.failure_reason = (
                "previous execution was interrupted before completion; "
                "the outcome is unverified and the plan was not auto-resumed"
            )
            self.store.save_plan(plan)
            raise ComputerStateError(
                f"plan {plan_id} was left EXECUTING by an interrupted run; "
                "marked UNVERIFIED and not auto-resumed"
            )
        if plan.status in PLAN_TERMINAL_STATUSES:
            raise ComputerStateError(
                f"plan {plan_id} is already {plan.status}; refusing a duplicate run"
            )
        if plan.status not in {PlanStatus.PLANNED.value, PlanStatus.APPROVED.value}:
            raise ComputerStateError(
                f"plan {plan_id} is {plan.status}; explicit approval is required before running"
            )

        blocked = self._recheck_safety(plan)
        if blocked:
            self._mark_blocked(plan, f"blocked step: {blocked}")
            raise ComputerStateError(
                f"plan {plan_id} contains a blocked step: {blocked}"
            )

        requires_approval = plan.requires_approval
        approval_ok = self._approval_valid(plan)
        if plan.approval and not approval_ok:
            plan.status = PlanStatus.AWAITING_APPROVAL.value
            plan.approval = None
            self.store.save_plan(plan)
            raise ComputerStateError(
                f"plan {plan_id} approval is not bound to the current plan hash; "
                "a fresh explicit approval is required"
            )
        if requires_approval and not approval_ok:
            plan.status = PlanStatus.AWAITING_APPROVAL.value
            self.store.save_plan(plan)
            raise ComputerStateError(
                f"plan {plan_id} requires explicit approval before running"
            )

        secrets = _plan_secrets(plan)
        capability = self.observer.capability()
        simulated = bool(capability.get("simulated"))
        run_id = new_id("run")
        receipt_id = new_id("rcpt")
        started_at = now_ts()
        started_perf = time.perf_counter()
        timings: dict[str, float] = {
            "observe": 0.0,
            "grounding": 0.0,
            "action": 0.0,
            "verification": 0.0,
            "wait": 0.0,
        }

        plan.status = PlanStatus.EXECUTING.value
        plan.updated_at = now_ts()
        plan.last_run_id = run_id
        plan.last_receipt_id = ""
        plan.failure_reason = ""
        self.store.save_plan(plan)

        actions: list[ActionRecord] = []
        stopped_reason = ""
        cancel_marker: dict[str, Any] | None = None
        for step in plan.steps:
            if stopped_reason:
                actions.append(
                    self._skipped_record(
                        step,
                        ActionStatus.CANCELLED.value,
                        "not executed because an earlier action did not verify",
                        plan,
                        secrets,
                        simulated,
                    )
                )
                continue
            cancel_marker = self.store.cancel_request(plan_id)
            if cancel_marker:
                actions.append(
                    self._skipped_record(
                        step,
                        ActionStatus.CANCELLED.value,
                        "cancelled before execution",
                        plan,
                        secrets,
                        simulated,
                    )
                )
                stopped_reason = "cancelled"
                continue
            record = self._execute_step(step, timings, plan, secrets, simulated)
            actions.append(record)
            if record.status == ActionStatus.CANCELLED.value:
                cancel_marker = cancel_marker or self.store.cancel_request(plan_id)
                stopped_reason = "cancelled"
            elif record.status != ActionStatus.VERIFIED.value:
                stopped_reason = (
                    f"action {record.action_id} ended {record.status}: "
                    f"{record.failure_reason or 'verification did not pass'}"
                )[:500]

        final_status = _final_status([action.status for action in actions])
        if final_status == PlanStatus.CANCELLED.value and not cancel_marker:
            cancel_marker = self.store.cancel_request(plan_id)
        failure_reason = ""
        if final_status != PlanStatus.VERIFIED.value:
            failure_reason = stopped_reason
            if not failure_reason:
                failure_reason = next(
                    (
                        action.failure_reason
                        for action in actions
                        if action.status != ActionStatus.VERIFIED.value
                    ),
                    f"plan ended {final_status}",
                )
            from openjarvis.observability.redaction import redact_text

            failure_reason = redact_text(
                redact_text_occurrences(failure_reason, secrets), max_length=500
            )[:500]

        # Audit-safe final observation; no OCR text, typed text or images.
        # Non-desktop plans must work even when the desktop gate is disabled.
        final_observation: dict[str, Any] = {}
        if self._plan_requires_desktop(plan):
            try:
                raw, elapsed = self.observer.observe_raw(include_ocr=False)
                timings["observe"] += float(elapsed or 0.0)
                final_observation = receipt_summary(
                    raw, digest_value=_observation_digest(raw)
                )
                final_observation = _redact_deep(final_observation, secrets)
            except Exception as exc:  # noqa: BLE001 - status already determined
                final_observation = {
                    "error": f"final observation failed: {type(exc).__name__}"
                }
        else:
            final_observation = {
                "skipped": "plan does not use desktop observation",
                "simulated": bool(capability.get("simulated")),
            }

        completed_at = now_ts()
        timings["total"] = round((time.perf_counter() - started_perf) * 1000.0, 2)
        timings = {key: round(float(value), 2) for key, value in timings.items()}
        status_counts: dict[str, int] = {}
        for action in actions:
            status_counts[action.status] = status_counts.get(action.status, 0) + 1
        receipt = Receipt(
            receipt_id=receipt_id,
            run_id=run_id,
            plan_id=plan.plan_id,
            goal=redact_text_occurrences(plan.goal, secrets),
            status=final_status,
            actions=actions,
            started_at=started_at,
            completed_at=completed_at,
            plan_hash=plan.plan_hash,
            project=plan.project,
            task_id=plan.task_id,
            backend=_redact_deep(capability, secrets),
            timings_ms=timings,
            final_observation=final_observation,
            summary={
                "total_actions": len(actions),
                "verified_actions": len(
                    [a for a in actions if a.status == ActionStatus.VERIFIED.value]
                ),
                "unverified_actions": len(
                    [a for a in actions if a.status == ActionStatus.UNVERIFIED.value]
                ),
                "failed_actions": len(
                    [a for a in actions if a.status == ActionStatus.FAILED.value]
                ),
                "blocked_actions": len(
                    [a for a in actions if a.status == ActionStatus.BLOCKED.value]
                ),
                "cancelled_actions": len(
                    [a for a in actions if a.status == ActionStatus.CANCELLED.value]
                ),
                "status_counts": status_counts,
            },
            failure_reason=failure_reason,
            limitations=[
                "Verification relies on UI Automation state and observed desktop digests; "
                "screenshots alone are never treated as proof.",
                "OCR text and typed input text are deliberately excluded from receipts.",
            ],
            cancellation=(
                _redact_deep(dict(cancel_marker), secrets)
                if isinstance(cancel_marker, Mapping)
                else None
            ),
        )

        plan.status = final_status
        plan.updated_at = completed_at
        plan.last_run_id = run_id
        plan.last_receipt_id = receipt_id
        plan.failure_reason = failure_reason
        self.store.save_receipt(receipt)
        self.store.save_plan(plan)
        return receipt

    # -- action record helpers ----------------------------------------------

    def _preconditions(
        self, step: PlanStep, *, satisfied: bool, detail: str = ""
    ) -> list[dict[str, Any]]:
        return [
            {"condition": text, "satisfied": bool(satisfied), "detail": detail[:200]}
            for text in step.preconditions
        ]

    def _postconditions(self, step: PlanStep, status: str) -> list[dict[str, Any]]:
        return [
            {
                "condition": text,
                "status": "verified"
                if status == ActionStatus.VERIFIED.value
                else "not_verified",
            }
            for text in step.postconditions
        ]

    def _skipped_record(
        self,
        step: PlanStep,
        status: str,
        reason: str,
        plan: ComputerPlan,
        secrets: list[str],
        simulated: bool,
    ) -> ActionRecord:
        now = now_ts()
        return ActionRecord(
            action_id=step.action_id,
            index=step.index,
            type=step.type,
            target=_redact_deep(step.target, secrets),
            description=redact_text_occurrences(step.description, secrets),
            status=status,
            grounding={"status": "not_attempted"},
            preconditions=self._preconditions(
                step, satisfied=False, detail="not evaluated"
            ),
            result={"executed": False},
            postconditions=self._postconditions(step, status),
            verification={"status": status, "reason": "action not executed"},
            timestamps={"started_at": now, "completed_at": now, "duration_ms": 0.0},
            failure_reason=str(reason)[:300],
            safety_level=int(step.safety_level),
            requires_approval=bool(step.requires_approval),
            approval=(
                dict(plan.approval)
                if step.requires_approval and isinstance(plan.approval, Mapping)
                else None
            ),
            simulated=simulated,
        )

    def _execute_step(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
        simulated: bool,
    ) -> ActionRecord:
        started_wall = now_ts()
        started_perf = time.perf_counter()
        handler = {
            "observe": self._do_observe,
            "windows": self._do_windows,
            "inspect": self._do_inspect,
            "focus_app": self._do_focus,
            "click": self._do_click,
            "double_click": self._do_click,
            "scroll": self._do_scroll,
            "type_text": self._do_type,
            "keyboard_shortcut": self._do_shortcut,
            "open_app": self._do_open_app,
            "navigate_menu": self._do_menu,
            "wait_for_change": self._do_wait,
            "manage_window": self._do_manage_window,
            "file_write": self._do_file_write,
            "file_read": self._do_file_read,
            "file_list": self._do_file_list,
            "file_search": self._do_file_search,
            "open_file": self._do_open_file,
            "reveal_path": self._do_reveal_path,
            "terminal_run": self._do_terminal_run,
            "vision_locate": self._do_vision_locate,
            "browser_open": self._do_browser,
            "browser_read": self._do_browser,
            "browser_click": self._do_browser,
            "browser_type": self._do_browser,
        }.get(step.type)
        try:
            if handler is None:
                outcome: dict[str, Any] = {
                    "status": ActionStatus.BLOCKED.value,
                    "grounding": {"status": "unsupported"},
                    "result": {"executed": False},
                    "verification": {"status": ActionStatus.BLOCKED.value},
                    "failure_reason": f"primitive {step.type!r} is not supported",
                }
            else:
                outcome = handler(step, timings, plan, secrets)
        except Exception as exc:  # noqa: BLE001 - one bad action must not crash the run
            from openjarvis.observability.redaction import redact_text

            message = redact_text(
                redact_text_occurrences(f"{type(exc).__name__}: {exc}", secrets),
                max_length=400,
            )[:400]
            outcome = {
                "status": ActionStatus.FAILED.value,
                "grounding": {"status": "error"},
                "result": {"executed": False, "message": message},
                "verification": {
                    "status": ActionStatus.FAILED.value,
                    "reason": "action raised an exception",
                },
                "failure_reason": message,
            }
        completed_wall = now_ts()
        duration_ms = round((time.perf_counter() - started_perf) * 1000.0, 2)
        from openjarvis.observability.redaction import redact_text

        status = str(outcome.get("status") or ActionStatus.FAILED.value)
        grounding = _redact_deep(outcome.get("grounding") or {}, secrets)
        raw_result = dict(outcome.get("result") or {})
        for key in ("message", "error", "reason"):
            if isinstance(raw_result.get(key), str):
                raw_result[key] = redact_text(
                    redact_text_occurrences(raw_result[key], secrets), max_length=500
                )
        result = _redact_deep(raw_result, secrets)
        raw_verification = dict(outcome.get("verification") or {})
        if isinstance(raw_verification.get("reason"), str):
            raw_verification["reason"] = redact_text(
                redact_text_occurrences(raw_verification["reason"], secrets),
                max_length=240,
            )
        verification = _redact_deep(raw_verification, secrets)
        failure_reason = redact_text(
            redact_text_occurrences(
                str(outcome.get("failure_reason") or ""), secrets
            ),
            max_length=500,
        )[:500]
        pre_satisfied = bool(outcome.get("preconditions_satisfied", True))
        pre_detail = redact_text_occurrences(
            str(outcome.get("precondition_detail") or ""), secrets
        )
        return ActionRecord(
            action_id=step.action_id,
            index=step.index,
            type=step.type,
            target=_redact_deep(step.target, secrets),
            description=redact_text_occurrences(step.description, secrets),
            status=status,
            grounding=grounding,
            preconditions=self._preconditions(
                step, satisfied=pre_satisfied, detail=pre_detail
            ),
            result=result,
            postconditions=self._postconditions(step, status),
            verification=verification,
            timestamps={
                "started_at": started_wall,
                "completed_at": completed_wall,
                "duration_ms": duration_ms,
            },
            failure_reason=failure_reason,
            safety_level=int(step.safety_level),
            requires_approval=bool(step.requires_approval),
            approval=(
                dict(plan.approval)
                if step.requires_approval and isinstance(plan.approval, Mapping)
                else None
            ),
            simulated=simulated,
        )

    # -- shared grounding / invocation helpers ------------------------------

    def _observe_raw_timed(
        self,
        timings: dict[str, float],
        *,
        include_ocr: bool = False,
    ) -> tuple[dict[str, Any], str]:
        raw, elapsed = self.observer.observe_raw(include_ocr=include_ocr)
        timings["observe"] += float(elapsed or 0.0)
        return raw, _observation_digest(raw)

    def _grounding_retry_config(self) -> tuple[bool, int]:
        enabled = bool(getattr(self.observer, "grounding_retry_enabled", True))
        raw_limit = getattr(
            self.observer, "grounding_max_attempts", 1
        )
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            limit = 1
        return enabled, max(1, min(limit, MAX_GROUNDING_MAX_ATTEMPTS))

    @staticmethod
    def _retry_reason(
        attempt: int,
        code: str,
        reason: Any,
        stage: str,
        observation_digest: str,
        observer: Any,
    ) -> dict[str, Any]:
        return {
            "attempt": int(attempt),
            "code": str(code or ""),
            "stage": str(stage or ""),
            "reason": str(reason or "")[:240],
            "action": "invalidate_observation_cache_then_reobserve",
            "cache_epoch": int(getattr(observer, "cache_epoch", 0)),
            "observation_sha256": str(observation_digest or ""),
        }

    def _attach_retry_metadata(
        self,
        target: dict[str, Any],
        *,
        attempts: int,
        max_attempts: int,
        enabled: bool,
        reasons: list[dict[str, Any]],
        reobserved: bool,
    ) -> None:
        target.update(
            {
                "attempts": int(attempts),
                "retries": max(0, int(attempts) - 1),
                "max_attempts": int(max_attempts),
                "retry_enabled": bool(enabled),
                "retry_policy": GROUNDING_RETRY_POLICY,
                "retry_reasons": [dict(reason) for reason in reasons],
                "reobserved": bool(reobserved),
                "cache_epoch": int(getattr(self.observer, "cache_epoch", 0)),
            }
        )

    def _ground_for_step(
        self,
        step: PlanStep,
        raw: dict[str, Any],
        timings: dict[str, float],
        *,
        window_id: str = "",
        typeable_only: bool = False,
        allow_ocr_fallback: bool = False,
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        element_id = str(params.get("element_id") or "").strip()
        narrow_window = str(params.get("window_id") or window_id or "").strip()
        target = step.target if isinstance(step.target, str) else ""
        target = target.strip()
        if target.casefold() in {"focused", "none", "null"}:
            target = ""
        role = str(params.get("role") or "").strip()
        if element_id or target:
            started = time.perf_counter()
            grounded = self.observer.ground_element(
                raw,
                element_id=element_id,
                target=target,
                window_id=narrow_window,
                role=role,
                typeable_only=typeable_only,
                allow_ocr_fallback=allow_ocr_fallback,
            )
            timings["grounding"] += (time.perf_counter() - started) * 1000.0
            return dict(grounded)
        if params.get("x") is not None and params.get("y") is not None:
            started = time.perf_counter()
            point, reason = validate_point(
                params.get("x"), params.get("y"), raw.get("displays")
            )
            timings["grounding"] += (time.perf_counter() - started) * 1000.0
            if point is None:
                return {
                    "ok": False,
                    "code": "outside_display",
                    "match_count": 0,
                    "reason": f"coordinates are invalid: {reason}",
                    "source": "coordinates",
                }
            return {
                "ok": True,
                "source": "coordinates",
                "confidence": 1.0,
                "observed": False,
                "point": {"x": point[0], "y": point[1]},
                "match_count": 0,
            }
        return {
            "ok": False,
            "code": "not_found",
            "match_count": 0,
            "reason": "no element reference or coordinates were supplied",
            "source": "uia",
        }

    @staticmethod
    def _safe_grounding(
        grounded: Mapping[str, Any], secrets: list[str]
    ) -> dict[str, Any]:
        safe: dict[str, Any] = {}
        for key in (
            "ok",
            "code",
            "reason",
            "match_count",
            "source",
            "confidence",
            "observed",
            "window_id",
            "window_title",
            "app",
            "element_id",
            "target",
            "matched_by",
            "stale_element_id",
            "recovered_from_element_id",
            "role",
            "automation_id",
            "bounds",
            "point",
            "is_password",
            "status",
            "attempts",
            "retries",
            "max_attempts",
            "retry_enabled",
            "retry_policy",
            "retry_reasons",
            "reobserved",
            "cache_epoch",
        ):
            if key in grounded:
                value = grounded[key]
                if key in {"window_title", "reason"} and isinstance(value, str):
                    value = value[:240]
                safe[key] = value
        # Element names are labels for UIA, but OCR text must never be stored.
        if str(grounded.get("source") or "") == "ocr":
            name = str(grounded.get("name") or "")
            safe["label_length"] = len(name)
            safe["label_sha256"] = digest(name)
        elif grounded.get("name"):
            safe["name"] = str(grounded.get("name"))[:160]
        return _redact_deep(safe, secrets)

    @staticmethod
    def _tool_failure_status(result: Any) -> str:
        metadata = getattr(result, "metadata", None)
        metadata = metadata if isinstance(metadata, Mapping) else {}
        if metadata.get("blocked") or metadata.get("failure_category") in {
            "permission_denied",
            "blocked",
        }:
            return ActionStatus.BLOCKED.value
        return ActionStatus.FAILED.value

    @staticmethod
    def _safe_tool_result(result: Any, secrets: list[str]) -> dict[str, Any]:
        metadata = getattr(result, "metadata", None)
        metadata = metadata if isinstance(metadata, Mapping) else {}
        safe: dict[str, Any] = {"success": bool(getattr(result, "success", False))}
        for key in _SAFE_RESULT_KEYS:
            if key in metadata:
                safe[key] = metadata[key]
        evidence = metadata.get("desktop_evidence")
        if isinstance(evidence, Mapping):
            safe["evidence"] = {
                key: evidence[key] for key in _SAFE_EVIDENCE_KEYS if key in evidence
            }
        content = str(getattr(result, "content", "") or "")
        if content:
            safe["message"] = content[:400]
        return _redact_deep(safe, secrets)

    def _run_tool(
        self,
        tool: Any,
        tool_params: dict[str, Any],
        timings: dict[str, float],
        secrets: list[str],
        *,
        expected_verifier: str = "",
    ) -> dict[str, Any]:
        started = time.perf_counter()
        result = tool.execute(**tool_params)
        timings["action"] += (time.perf_counter() - started) * 1000.0
        safe_result = self._safe_tool_result(result, secrets)
        if getattr(result, "success", None) is not True:
            status = self._tool_failure_status(result)
            reason = str(safe_result.get("message") or "").strip() or "action failed"
            verification = {
                "status": status,
                "verifier": expected_verifier,
                "evidence": {},
                "reason": "action did not complete; no verification was possible",
            }
            return {
                "status": status,
                "result": safe_result,
                "verification": verification,
                "failure_reason": reason[:500],
                "preconditions_satisfied": False,
                "precondition_detail": reason,
            }
        verify_started = time.perf_counter()
        try:
            verification_result = tool._verify_with_context(tool_params, result, None)
        except Exception as exc:  # noqa: BLE001 - verifier must not crash the engine
            verification_result = None
            verify_error = f"{type(exc).__name__}: {exc}"
        else:
            verify_error = ""
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        if verification_result is None:
            status = ActionStatus.UNVERIFIED.value
            verification = {
                "status": status,
                "verifier": expected_verifier,
                "evidence": {},
                "reason": verify_error[:200],
            }
            failure_reason = f"verification raised: {verify_error[:200]}"
        else:
            vr_status = verification_result.status
            if vr_status == VerificationStatus.VERIFIED:
                status = ActionStatus.VERIFIED.value
            elif vr_status == VerificationStatus.VERIFICATION_FAILED:
                status = ActionStatus.UNVERIFIED.value
            else:
                status = ActionStatus.UNVERIFIED.value
            verification = {
                "status": status,
                "verifier": str(
                    getattr(verification_result, "verifier", "") or expected_verifier
                ),
                "evidence": dict(getattr(verification_result, "evidence", {}) or {}),
                "reason": (
                    ""
                    if status == ActionStatus.VERIFIED.value
                    else "post-action verification did not confirm the requested effect"
                ),
            }
            failure_reason = (
                ""
                if status == ActionStatus.VERIFIED.value
                else "post-action verification did not confirm the requested effect"
            )
        verification = _redact_deep(verification, secrets)
        return {
            "status": status,
            "result": safe_result,
            "verification": verification,
            "failure_reason": failure_reason,
            "preconditions_satisfied": True,
            "precondition_detail": "",
        }

    # -- primitive handlers --------------------------------------------------

    def _do_observe(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        include_ocr = bool(step.params.get("include_ocr", False))
        public = self.observer.observe(include_ocr=include_ocr)
        timings["observe"] += float(public.get("duration_ms") or 0.0)
        observed = (
            public.get("observed")
            if isinstance(public.get("observed"), Mapping)
            else {}
        )
        ocr = observed.get("ocr") if isinstance(observed.get("ocr"), Mapping) else {}
        windows = observed.get("windows") or []
        inferred = (
            public.get("inferred")
            if isinstance(public.get("inferred"), Mapping)
            else {}
        )
        element_count = sum(
            len(window.get("elements") or [])
            for window in windows
            if isinstance(window, Mapping)
        )
        digest_value = str(public.get("observation_sha256") or "")
        safe_result = {
            "success": True,
            "duration_ms": public.get("duration_ms"),
            "window_count": len(windows),
            "element_count": element_count,
            "ocr_available": bool(ocr.get("available")),
            "ocr_line_count": len(ocr.get("lines") or []),
            "observation_sha256": digest_value,
            "inferred_dialog_count": len(inferred.get("dialogs") or []),
            "inferred_error_line_count": len(inferred.get("error_lines") or []),
        }
        verify_started = time.perf_counter()
        _, fresh_digest = self._observe_raw_timed(timings, include_ocr=include_ocr)
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        matched = bool(digest_value) and fresh_digest == digest_value
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "status": "fresh_observation",
                "source": "uia",
                "observed": True,
                "observation_sha256": digest_value,
            },
            "result": safe_result,
            "verification": {
                "status": status,
                "verifier": "mission15.observation_digest",
                "method": "fresh observation re-read matched the reported digest",
                "evidence": {"state_read_back_matched": matched},
                "baseline_sha256": digest_value,
                "observation_sha256": fresh_digest,
            },
            "failure_reason": ""
            if matched
            else "fresh observation digest did not match the reported observation",
        }

    def _do_windows(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        include_ocr = bool(step.params.get("include_ocr", False))
        public = self.observer.windows(include_ocr=include_ocr)
        timings["observe"] += float(public.get("duration_ms") or 0.0)
        observed = (
            public.get("observed")
            if isinstance(public.get("observed"), Mapping)
            else {}
        )
        digest_value = str(public.get("observation_sha256") or "")
        safe_result = {
            "success": True,
            "duration_ms": public.get("duration_ms"),
            "window_count": int(observed.get("count") or 0),
            "windows_truncated": bool(observed.get("windows_truncated")),
            "observation_sha256": digest_value,
        }
        verify_started = time.perf_counter()
        _, fresh_digest = self._observe_raw_timed(timings, include_ocr=include_ocr)
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        matched = bool(digest_value) and fresh_digest == digest_value
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "status": "fresh_observation",
                "source": "uia",
                "observed": True,
                "observation_sha256": digest_value,
            },
            "result": safe_result,
            "verification": {
                "status": status,
                "verifier": "mission15.windows_digest",
                "method": "fresh observation re-read matched the reported window inventory digest",
                "evidence": {"state_read_back_matched": matched},
                "baseline_sha256": digest_value,
                "observation_sha256": fresh_digest,
            },
            "failure_reason": ""
            if matched
            else "fresh window inventory digest did not match",
        }

    def _do_inspect(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        target = step.target if isinstance(step.target, str) else ""
        window_id = str(params.get("window_id") or "").strip()
        include_ocr = bool(params.get("include_ocr", False))
        try:
            public = self.observer.inspect(
                window_id=window_id,
                target=target,
                include_ocr=include_ocr,
            )
        except Exception as exc:  # noqa: BLE001 - grounding/window not found
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": {
                    "ok": False,
                    "source": "uia",
                    "window_id": window_id,
                    "reason": str(exc)[:240],
                },
                "result": {"executed": False, "message": str(exc)[:400]},
                "verification": {
                    "status": ActionStatus.FAILED.value,
                    "reason": "target window could not be resolved",
                },
                "failure_reason": str(exc)[:500],
                "preconditions_satisfied": False,
                "precondition_detail": str(exc)[:200],
            }
        timings["observe"] += float(public.get("duration_ms") or 0.0)
        observed = (
            public.get("observed")
            if isinstance(public.get("observed"), Mapping)
            else {}
        )
        window = (
            observed.get("window")
            if isinstance(observed.get("window"), Mapping)
            else {}
        )
        controls = observed.get("controls") or []
        fields = observed.get("fields") or []
        digest_value = str(public.get("observation_sha256") or "")
        safe_result = {
            "success": True,
            "duration_ms": public.get("duration_ms"),
            "window_id": window.get("window_id", ""),
            "window_title": window.get("title", ""),
            "application": window.get("app", ""),
            "control_count": len(controls),
            "field_count": len(fields),
            "observation_sha256": digest_value,
        }
        verify_started = time.perf_counter()
        _, fresh_digest = self._observe_raw_timed(timings, include_ocr=include_ocr)
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        matched = bool(digest_value) and fresh_digest == digest_value
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "uia",
                "observed": True,
                "window_id": window.get("window_id", ""),
                "window_title": window.get("title", ""),
                "app": window.get("app", ""),
                "confidence": 1.0,
                "match_count": 1,
            },
            "result": safe_result,
            "verification": {
                "status": status,
                "verifier": "mission15.inspect_digest",
                "method": "fresh observation re-read matched the inspected window observation digest",
                "evidence": {"state_read_back_matched": matched},
                "baseline_sha256": digest_value,
                "observation_sha256": fresh_digest,
            },
            "failure_reason": ""
            if matched
            else "fresh observation digest did not match the inspected window",
        }

    def _do_focus(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        raw, _ = self._observe_raw_timed(timings, include_ocr=False)
        window_id = str(params.get("window_id") or "").strip()
        target = step.target if isinstance(step.target, str) else ""
        started = time.perf_counter()
        try:
            from openjarvis.computer.observer import resolve_window

            window, reason, match_count = resolve_window(
                raw, window_id=window_id, target=target
            )
        except Exception as exc:  # noqa: BLE001
            window, reason, match_count = None, str(exc), 0
        timings["grounding"] += (time.perf_counter() - started) * 1000.0
        if window is None:
            grounding = {
                "ok": False,
                "code": "ambiguous_target" if match_count > 1 else "not_found",
                "source": "uia",
                "reason": reason[:240],
                "match_count": match_count,
            }
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": grounding,
                "result": {"executed": False, "message": reason[:400]},
                "verification": {
                    "status": ActionStatus.FAILED.value,
                    "reason": "target window could not be uniquely grounded",
                },
                "failure_reason": reason[:500],
                "preconditions_satisfied": False,
                "precondition_detail": reason[:200],
            }
        grounded = {
            "ok": True,
            "source": "uia",
            "observed": True,
            "confidence": 1.0,
            "match_count": 1,
            "window_id": window.get("window_id", ""),
            "window_title": window.get("title", ""),
            "app": window.get("app", ""),
        }
        tool_params: dict[str, Any] = {"window_id": grounded["window_id"]}
        if params.get("timeout_seconds") is not None:
            tool_params["timeout_seconds"] = params["timeout_seconds"]
        outcome = self._run_tool(
            self._activate_tool,
            tool_params,
            timings,
            secrets,
            expected_verifier="desktop_activate",
        )
        outcome["grounding"] = self._safe_grounding(grounded, secrets)
        return outcome

    def _do_click(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        retry_enabled, max_attempts = self._grounding_retry_config()
        attempts = 0
        reasons: list[dict[str, Any]] = []
        reobserved = False
        raw, raw_digest = self._observe_raw_timed(timings, include_ocr=False)
        while True:
            attempts += 1
            if attempts > 1:
                self.observer.invalidate_observation_cache()
                raw, raw_digest = self._observe_raw_timed(
                    timings, include_ocr=False
                )
                reobserved = True
            grounded = self._ground_for_step(
                step,
                raw,
                timings,
                allow_ocr_fallback=bool(params.get("allow_ocr_fallback", False)),
            )
            safe_ground = self._safe_grounding(grounded, secrets)
            if not grounded.get("ok"):
                code = str(grounded.get("code") or "")
                stale = code in RETRYABLE_GROUNDING_CODES
                if stale and retry_enabled and attempts < max_attempts:
                    reasons.append(
                        self._retry_reason(
                            attempts,
                            code,
                            grounded.get("reason"),
                            "grounding",
                            raw_digest,
                            self.observer,
                        )
                    )
                    continue
                status = (
                    ActionStatus.BLOCKED.value
                    if stale
                    else ActionStatus.FAILED.value
                )
                reason = str(
                    grounded.get("reason") or "target element could not be grounded"
                )
                self._attach_retry_metadata(
                    safe_ground,
                    attempts=attempts,
                    max_attempts=max_attempts,
                    enabled=retry_enabled,
                    reasons=reasons,
                    reobserved=reobserved,
                )
                return {
                    "status": status,
                    "grounding": safe_ground,
                    "result": {"executed": False, "message": reason[:400]},
                    "verification": {
                        "status": status,
                        "reason": (
                            "stale element reference could not be refreshed;"
                            " no input was sent"
                            if stale
                            else "target was not uniquely grounded;"
                            " no input was sent"
                        ),
                    },
                    "failure_reason": reason[:500],
                    "preconditions_satisfied": False,
                    "precondition_detail": reason[:200],
                }
            # If an OCR element or coordinate point was grounded, use validated
            # coordinates; a UIA element uses the exact element id plus its
            # grounded identity so a reindexed id can never hit another control.
            point = (
                grounded.get("point")
                if isinstance(grounded.get("point"), Mapping)
                else {}
            )
            tool_params: dict[str, Any] = {
                "count": 2
                if step.type == "double_click"
                else int(params.get("count") or 1),
                "button": str(params.get("button") or "left"),
            }
            if params.get("timeout_seconds") is not None:
                tool_params["timeout_seconds"] = params["timeout_seconds"]
            if grounded.get("source") == "uia" and grounded.get("element_id"):
                tool_params["element_id"] = grounded["element_id"]
                tool_params["window_id"] = str(grounded.get("window_id") or "")
                expected_identity = str(
                    grounded.get("name") or grounded.get("automation_id") or ""
                ).strip()
                if expected_identity:
                    tool_params["target"] = expected_identity
            else:
                tool_params["x"] = int(point.get("x"))
                tool_params["y"] = int(point.get("y"))
            outcome = self._run_tool(
                self._click_tool,
                tool_params,
                timings,
                secrets,
                expected_verifier="desktop_click",
            )
            if outcome["status"] != ActionStatus.VERIFIED.value:
                result_map = (
                    outcome.get("result")
                    if isinstance(outcome.get("result"), Mapping)
                    else {}
                )
                category = str(result_map.get("failure_category") or "")
                message = str(outcome.get("failure_reason") or "")
                pre_action_stale = (
                    "element_id" in tool_params
                    and category == "not_found"
                    and "No action was taken" in message
                )
                if pre_action_stale and retry_enabled and attempts < max_attempts:
                    reasons.append(
                        self._retry_reason(
                            attempts,
                            "stale_element_id",
                            message,
                            "tool_action",
                            raw_digest,
                            self.observer,
                        )
                    )
                    continue
                if pre_action_stale:
                    outcome["status"] = ActionStatus.BLOCKED.value
                    verification = outcome.get("verification")
                    if isinstance(verification, dict):
                        verification["status"] = ActionStatus.BLOCKED.value
                        verification["reason"] = (
                            "stale element reference was rejected before any input"
                        )
            self._attach_retry_metadata(
                safe_ground,
                attempts=attempts,
                max_attempts=max_attempts,
                enabled=retry_enabled,
                reasons=reasons,
                reobserved=reobserved,
            )
            outcome["grounding"] = safe_ground
            return outcome

    def _do_menu(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        labels = (
            step.target if isinstance(step.target, list) else params.get("items") or []
        )
        labels = [str(item).strip() for item in labels if str(item).strip()]
        if not labels:
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": {
                    "ok": False,
                    "source": "uia",
                    "reason": "no menu labels supplied",
                },
                "result": {"executed": False},
                "verification": {"status": ActionStatus.FAILED.value},
                "failure_reason": "navigate_menu requires at least one menu label",
                "preconditions_satisfied": False,
            }
        window_id = str(params.get("window_id") or "").strip()
        menu_trace: list[dict[str, Any]] = []
        last_grounding: dict[str, Any] = {}
        status = ActionStatus.VERIFIED.value
        failure_reason = ""
        partial = False
        for index, label in enumerate(labels):
            raw, _ = self._observe_raw_timed(timings, include_ocr=False)
            started = time.perf_counter()
            grounded = self.observer.ground_element(
                raw,
                target=label,
                window_id=window_id,
            )
            timings["grounding"] += (time.perf_counter() - started) * 1000.0
            grounded = dict(grounded)
            last_grounding = self._safe_grounding(grounded, secrets)
            if not grounded.get("ok"):
                status = ActionStatus.FAILED.value
                failure_reason = (
                    f"menu item {label!r} could not be grounded: "
                    f"{grounded.get('reason') or grounded.get('code')}"
                )
                menu_trace.append(
                    {
                        "label": label,
                        "status": status,
                        "reason": failure_reason[:240],
                    }
                )
                break
            point = (
                grounded.get("point")
                if isinstance(grounded.get("point"), Mapping)
                else {}
            )
            tool_params: dict[str, Any] = {"count": 1, "button": "left"}
            if grounded.get("source") == "uia" and grounded.get("element_id"):
                tool_params["element_id"] = grounded["element_id"]
                tool_params["window_id"] = str(grounded.get("window_id") or "")
            else:
                tool_params["x"] = int(point.get("x"))
                tool_params["y"] = int(point.get("y"))
            outcome = self._run_tool(
                self._click_tool,
                tool_params,
                timings,
                secrets,
                expected_verifier="desktop_click",
            )
            if outcome["status"] != ActionStatus.VERIFIED.value:
                partial = index > 0
            menu_trace.append(
                {
                    "label": label,
                    "status": outcome["status"],
                    "grounding": last_grounding,
                    "verification": outcome.get("verification") or {},
                    "failure_reason": outcome.get("failure_reason") or "",
                }
            )
            if outcome["status"] != ActionStatus.VERIFIED.value:
                status = outcome["status"]
                failure_reason = str(outcome.get("failure_reason") or "")
                break
        verification = {
            "status": status,
            "verifier": "desktop_click",
            "method": "each menu label was freshly grounded, clicked and independently verified",
            "evidence": {
                "state_read_back_matched": status == ActionStatus.VERIFIED.value
            },
            "menu_items": menu_trace,
        }
        return {
            "status": status,
            "grounding": last_grounding,
            "result": {
                "success": status == ActionStatus.VERIFIED.value,
                "partial": partial,
                "menu_items": menu_trace,
                "menu_labels": labels,
            },
            "verification": verification,
            "failure_reason": failure_reason[:500],
            "preconditions_satisfied": bool(last_grounding.get("ok")),
        }

    def _do_scroll(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        direction = str(params.get("direction") or "").strip().lower()
        notches = int(params.get("notches", params.get("amount", 3)) or 3)
        tool_params: dict[str, Any] = {"direction": direction, "notches": notches}
        grounding: dict[str, Any] = {
            "ok": True,
            "source": "current_pointer" if params.get("x") is None else "coordinates",
            "observed": False,
            "confidence": 1.0,
        }
        if params.get("x") is not None or params.get("y") is not None:
            # Validate coordinates against a fresh observation before acting.
            raw, _ = self._observe_raw_timed(timings, include_ocr=False)
            started = time.perf_counter()
            point, reason = validate_point(
                params.get("x"), params.get("y"), raw.get("displays")
            )
            timings["grounding"] += (time.perf_counter() - started) * 1000.0
            if point is None:
                return {
                    "status": ActionStatus.FAILED.value,
                    "grounding": {
                        "ok": False,
                        "source": "coordinates",
                        "reason": f"invalid scroll coordinates: {reason}",
                    },
                    "result": {"executed": False},
                    "verification": {"status": ActionStatus.FAILED.value},
                    "failure_reason": f"invalid scroll coordinates: {reason}",
                    "preconditions_satisfied": False,
                }
            tool_params["x"] = point[0]
            tool_params["y"] = point[1]
            grounding["point"] = {"x": point[0], "y": point[1]}
        if params.get("timeout_seconds") is not None:
            tool_params["timeout_seconds"] = params["timeout_seconds"]
        outcome = self._run_tool(
            self._scroll_tool,
            tool_params,
            timings,
            secrets,
            expected_verifier="desktop_scroll",
        )
        outcome["grounding"] = self._safe_grounding(grounding, secrets)
        return outcome

    def _do_type(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        text = params.get("text", params.get("value", ""))
        if not isinstance(text, str) or not text:
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": {
                    "ok": False,
                    "source": "uia",
                    "reason": "no text supplied",
                },
                "result": {"executed": False},
                "verification": {"status": ActionStatus.FAILED.value},
                "failure_reason": "type_text requires non-empty text",
                "preconditions_satisfied": False,
            }
        target = step.target if isinstance(step.target, str) else ""
        element_id = str(params.get("element_id") or "").strip()
        window_id = str(params.get("window_id") or "").strip()
        focused_requested = not (
            element_id
            or (target and target.casefold() not in {"", "focused", "none", "null"})
        )
        retry_enabled, max_attempts = self._grounding_retry_config()
        attempts = 0
        reasons: list[dict[str, Any]] = []
        reobserved = False
        raw, raw_digest = self._observe_raw_timed(timings, include_ocr=False)
        while True:
            attempts += 1
            if attempts > 1:
                self.observer.invalidate_observation_cache()
                raw, raw_digest = self._observe_raw_timed(
                    timings, include_ocr=False
                )
                reobserved = True
            tool_params: dict[str, Any] = {"text": text}
            if params.get("timeout_seconds") is not None:
                tool_params["timeout_seconds"] = params["timeout_seconds"]
            if not focused_requested:
                grounded = self._ground_for_step(
                    step,
                    raw,
                    timings,
                    window_id=window_id,
                    typeable_only=True,
                )
                safe_ground = self._safe_grounding(grounded, secrets)
                if not grounded.get("ok"):
                    code = str(grounded.get("code") or "")
                    stale = code in RETRYABLE_GROUNDING_CODES
                    if stale and retry_enabled and attempts < max_attempts:
                        reasons.append(
                            self._retry_reason(
                                attempts,
                                code,
                                grounded.get("reason"),
                                "grounding",
                                raw_digest,
                                self.observer,
                            )
                        )
                        continue
                    status = (
                        ActionStatus.BLOCKED.value
                        if stale
                        else ActionStatus.FAILED.value
                    )
                    reason = str(
                        grounded.get("reason")
                        or "input field could not be grounded"
                    )
                    self._attach_retry_metadata(
                        safe_ground,
                        attempts=attempts,
                        max_attempts=max_attempts,
                        enabled=retry_enabled,
                        reasons=reasons,
                        reobserved=reobserved,
                    )
                    return {
                        "status": status,
                        "grounding": safe_ground,
                        "result": {
                            "executed": False,
                            "text_length": len(text),
                            "message": reason[:400],
                        },
                        "verification": {
                            "status": status,
                            "reason": (
                                "stale field reference could not be refreshed;"
                                " no text was entered"
                                if stale
                                else "field was not uniquely grounded;"
                                " no text was entered"
                            ),
                        },
                        "failure_reason": reason[:500],
                        "preconditions_satisfied": False,
                        "precondition_detail": reason[:200],
                    }
                tool_params["element_id"] = grounded["element_id"]
                tool_params["window_id"] = str(grounded.get("window_id") or "")
                expected_identity = str(
                    grounded.get("name") or grounded.get("automation_id") or ""
                ).strip()
                if expected_identity:
                    tool_params["target"] = expected_identity
            else:
                focused = (
                    raw.get("focused")
                    if isinstance(raw.get("focused"), Mapping)
                    else None
                )
                focus_code = ""
                focus_reason = ""
                if not focused:
                    focus_code = "focus_lost"
                    focus_reason = (
                        "no text input element is focused and no target was supplied"
                    )
                else:
                    focused_role = str(focused.get("role") or "")
                    if bool(focused.get("is_password")):
                        focus_code = "password_field"
                        focus_reason = (
                            "the focused element is a password field; ordinary"
                            " text entry is refused"
                        )
                    elif focused_role not in _TYPEABLE_ROLES:
                        focus_code = "not_typeable"
                        focus_reason = (
                            f"the focused element is a {focused_role or 'unknown'}"
                            " control, not a text input field"
                        )
                if focus_code:
                    if (
                        focus_code == "focus_lost"
                        and retry_enabled
                        and attempts < max_attempts
                    ):
                        reasons.append(
                            self._retry_reason(
                                attempts,
                                focus_code,
                                focus_reason,
                                "focus_precheck",
                                raw_digest,
                                self.observer,
                            )
                        )
                        continue
                    safe_ground = self._safe_grounding(
                        {
                            "ok": False,
                            "code": focus_code,
                            "source": "uia",
                            "observed": True,
                            "reason": focus_reason,
                        },
                        secrets,
                    )
                    self._attach_retry_metadata(
                        safe_ground,
                        attempts=attempts,
                        max_attempts=max_attempts,
                        enabled=retry_enabled,
                        reasons=reasons,
                        reobserved=reobserved,
                    )
                    return {
                        "status": ActionStatus.BLOCKED.value,
                        "grounding": safe_ground,
                        "result": {"executed": False, "text_length": len(text)},
                        "verification": {
                            "status": ActionStatus.BLOCKED.value,
                            "reason": (
                                "focused field precheck failed; no text was entered"
                            ),
                        },
                        "failure_reason": focus_reason[:500],
                        "preconditions_satisfied": False,
                        "precondition_detail": focus_reason[:200],
                    }
                safe_ground = self._safe_grounding(
                    {
                        "ok": True,
                        "source": "uia",
                        "observed": True,
                        "confidence": 1.0,
                        "match_count": 1,
                        "matched_by": "focused_element",
                        "role": focused.get("role", ""),
                        "name": focused.get("name", ""),
                        "automation_id": focused.get("automation_id", ""),
                        "window_id": focused.get("window_id", ""),
                        "is_password": bool(focused.get("is_password")),
                    },
                    secrets,
                )
            outcome = self._run_tool(
                self._type_tool,
                tool_params,
                timings,
                secrets,
                expected_verifier="desktop_type",
            )
            if outcome["status"] != ActionStatus.VERIFIED.value:
                result_map = (
                    outcome.get("result")
                    if isinstance(outcome.get("result"), Mapping)
                    else {}
                )
                category = str(result_map.get("failure_category") or "")
                message = str(outcome.get("failure_reason") or "")
                pre_action_stale = (
                    "element_id" in tool_params
                    and category == "not_found"
                    and "No action was taken" in message
                )
                if pre_action_stale and retry_enabled and attempts < max_attempts:
                    reasons.append(
                        self._retry_reason(
                            attempts,
                            "stale_element_id",
                            message,
                            "tool_action",
                            raw_digest,
                            self.observer,
                        )
                    )
                    continue
                if pre_action_stale:
                    outcome["status"] = ActionStatus.BLOCKED.value
                    verification = outcome.get("verification")
                    if isinstance(verification, dict):
                        verification["status"] = ActionStatus.BLOCKED.value
                        verification["reason"] = (
                            "stale field reference was rejected before any"
                            " text was entered"
                        )
            self._attach_retry_metadata(
                safe_ground,
                attempts=attempts,
                max_attempts=max_attempts,
                enabled=retry_enabled,
                reasons=reasons,
                reobserved=reobserved,
            )
            outcome["grounding"] = safe_ground
            return outcome

    def _do_shortcut(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        raw_shortcut = params.get("shortcut", step.target or "")
        parsed = normalize_shortcut(raw_shortcut)
        if not parsed.get("ok"):
            reason = str(parsed.get("reason") or "unsupported shortcut")
            return {
                "status": ActionStatus.BLOCKED.value,
                "grounding": {
                    "ok": False,
                    "source": "allowlist",
                    "shortcut": str(raw_shortcut or "")[:80],
                    "reason": reason,
                },
                "result": {"executed": False},
                "verification": {
                    "status": ActionStatus.BLOCKED.value,
                    "reason": "shortcut is not on the allowlist",
                },
                "failure_reason": reason[:500],
                "preconditions_satisfied": False,
            }
        canonical = str(parsed["shortcut"])
        timeout = float(params.get("timeout_seconds") or self.observer.timeout_seconds)
        wait_seconds = params.get("wait_seconds")
        try:
            wait_seconds = (
                0.75
                if wait_seconds is None
                else max(0.1, min(float(wait_seconds), 10.0))
            )
        except (TypeError, ValueError):
            wait_seconds = 0.75
        raw, baseline = self._observe_raw_timed(timings, include_ocr=False)
        action_started = time.perf_counter()
        try:
            backend = self.observer.backend()
            sent = backend.keyboard_shortcut(canonical, timeout=timeout)
        except DesktopBackendError as exc:
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            status = (
                ActionStatus.BLOCKED.value
                if str(exc.code) == "permission_denied"
                else ActionStatus.FAILED.value
            )
            return {
                "status": status,
                "grounding": {
                    "ok": True,
                    "source": "allowlist",
                    "shortcut": canonical,
                    "observed": False,
                },
                "result": {"executed": False, "shortcut": canonical},
                "verification": {"status": status, "reason": str(exc)[:240]},
                "failure_reason": str(exc)[:500],
                "preconditions_satisfied": False,
            }
        except Exception as exc:  # noqa: BLE001
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": {
                    "ok": True,
                    "source": "allowlist",
                    "shortcut": canonical,
                    "observed": False,
                },
                "result": {"executed": False, "shortcut": canonical},
                "verification": {"status": ActionStatus.FAILED.value},
                "failure_reason": f"{type(exc).__name__}: {exc}"[:500],
                "preconditions_satisfied": False,
            }
        timings["action"] += (time.perf_counter() - action_started) * 1000.0
        wait_started = time.perf_counter()
        waited = self.observer.wait_for_change(
            baseline,
            timeout_seconds=wait_seconds,
            include_ocr=False,
            cancel_check=lambda: self.store.is_cancel_requested(plan.plan_id),
        )
        timings["wait"] += (time.perf_counter() - wait_started) * 1000.0
        if waited.get("cancelled"):
            return {
                "status": ActionStatus.CANCELLED.value,
                "grounding": {
                    "ok": True,
                    "source": "allowlist",
                    "shortcut": canonical,
                    "observed": False,
                },
                "result": {
                    "executed": True,
                    "shortcut": canonical,
                    "sent": int((sent or {}).get("sent") or 0)
                    if isinstance(sent, Mapping)
                    else 0,
                    "changed": False,
                    "attempts": waited.get("attempts"),
                    "waited_ms": waited.get("waited_ms"),
                },
                "verification": {
                    "status": ActionStatus.CANCELLED.value,
                    "reason": "cancelled",
                },
                "failure_reason": "cancelled while waiting for an observable UI change",
            }
        changed = bool(waited.get("changed"))
        matched = False
        verify_started = time.perf_counter()
        if changed:
            _, fresh_digest = self._observe_raw_timed(timings, include_ocr=False)
            matched = fresh_digest == str(waited.get("observation_sha256") or "")
            if not matched:
                # Dynamic UI (for example a dialog animating or loading its
                # file list right after opening) can still be changing when
                # the first change is detected. Re-read briefly and accept the
                # post-action state once two consecutive observations agree
                # and differ from the pre-action baseline.
                previous = fresh_digest
                for _ in range(4):
                    if not previous:
                        break
                    time.sleep(0.2)
                    _, fresh_digest = self._observe_raw_timed(
                        timings, include_ocr=False
                    )
                    if fresh_digest and fresh_digest == previous:
                        matched = fresh_digest != baseline
                        if matched:
                            waited["observation_sha256"] = fresh_digest
                        break
                    previous = fresh_digest
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "allowlist",
                "shortcut": canonical,
                "observed": False,
            },
            "result": {
                "success": matched,
                "shortcut": canonical,
                "sent": int((sent or {}).get("sent") or 0)
                if isinstance(sent, Mapping)
                else 0,
                "changed": changed,
                "attempts": waited.get("attempts"),
                "waited_ms": waited.get("waited_ms"),
                "state_sha256_before": baseline,
                "state_sha256_after": waited.get("observation_sha256"),
                "post_observe_ok": bool(waited.get("observation_sha256")),
            },
            "verification": {
                "status": status,
                "verifier": "mission15.shortcut_state_change",
                "method": "post-action observation digest changed and was re-read consistently",
                "evidence": {"state_read_back_matched": matched},
                "baseline_sha256": baseline,
                "observation_sha256": waited.get("observation_sha256"),
            },
            "failure_reason": (
                ""
                if matched
                else "no observable desktop state change was verified for the shortcut"
            ),
        }

    def _do_manage_window(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        action = str(params.get("action") or "").strip().lower()
        if action not in {"move", "resize", "minimize", "maximize", "restore"}:
            return {
                "status": ActionStatus.BLOCKED.value,
                "grounding": {
                    "ok": False,
                    "source": "allowlist",
                    "reason": "unsupported window action",
                },
                "result": {"executed": False},
                "verification": {
                    "status": ActionStatus.BLOCKED.value,
                    "reason": "unsupported window action",
                },
                "failure_reason": f"unsupported window action {action!r}",
                "preconditions_satisfied": False,
            }
        raw, _ = self._observe_raw_timed(timings, include_ocr=False)
        window_id = str(params.get("window_id") or "").strip()
        target = step.target if isinstance(step.target, str) else ""
        started = time.perf_counter()
        try:
            from openjarvis.computer.observer import resolve_window

            window, reason, match_count = resolve_window(
                raw, window_id=window_id, target=target
            )
        except Exception as exc:  # noqa: BLE001
            window, reason, match_count = None, str(exc), 0
        timings["grounding"] += (time.perf_counter() - started) * 1000.0
        if window is None:
            grounding = {
                "ok": False,
                "code": "ambiguous_target" if match_count > 1 else "not_found",
                "source": "uia",
                "reason": reason[:240],
                "match_count": match_count,
            }
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": grounding,
                "result": {"executed": False, "message": reason[:400]},
                "verification": {
                    "status": ActionStatus.FAILED.value,
                    "reason": "target window could not be uniquely grounded",
                },
                "failure_reason": reason[:500],
                "preconditions_satisfied": False,
                "precondition_detail": reason[:200],
            }
        grounded = {
            "ok": True,
            "source": "uia",
            "observed": True,
            "confidence": 1.0,
            "match_count": 1,
            "window_id": window.get("window_id", ""),
            "window_title": window.get("title", ""),
            "app": window.get("app", ""),
        }
        timeout = float(params.get("timeout_seconds") or self.observer.timeout_seconds)
        kwargs: dict[str, Any] = {}
        if action == "move":
            kwargs = {"x": int(params.get("x")), "y": int(params.get("y"))}
        elif action == "resize":
            kwargs = {
                "width": int(params.get("width")),
                "height": int(params.get("height")),
            }
        action_started = time.perf_counter()
        try:
            changed = self.observer.backend().manage_window(
                str(window.get("window_id") or ""),
                action,
                timeout=timeout,
                **kwargs,
            )
        except DesktopBackendError as exc:
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            status = (
                ActionStatus.BLOCKED.value
                if str(exc.code) == "permission_denied"
                else ActionStatus.FAILED.value
            )
            return {
                "status": status,
                "grounding": self._safe_grounding(grounded, secrets),
                "result": {"executed": False, "window_action": action},
                "verification": {"status": status, "reason": str(exc)[:240]},
                "failure_reason": str(exc)[:500],
                "preconditions_satisfied": False,
            }
        except Exception as exc:  # noqa: BLE001
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": self._safe_grounding(grounded, secrets),
                "result": {"executed": False, "window_action": action},
                "verification": {"status": ActionStatus.FAILED.value},
                "failure_reason": f"{type(exc).__name__}: {exc}"[:500],
                "preconditions_satisfied": False,
            }
        timings["action"] += (time.perf_counter() - action_started) * 1000.0
        changed_map = changed if isinstance(changed, Mapping) else {}
        expected_bounds = (
            changed_map.get("bounds")
            if isinstance(changed_map.get("bounds"), Mapping)
            else {}
        )
        verify_started = time.perf_counter()
        fresh_raw, _ = self._observe_raw_timed(timings, include_ocr=False)
        fresh_window: dict[str, Any] = {}
        for candidate in fresh_raw.get("windows") or []:
            if isinstance(candidate, Mapping) and candidate.get(
                "window_id"
            ) == window.get("window_id"):
                fresh_window = dict(candidate)
                break
        fresh_bounds = (
            fresh_window.get("bounds")
            if isinstance(fresh_window.get("bounds"), Mapping)
            else {}
        )
        fresh_minimized = bool(fresh_window.get("minimized")) if fresh_window else True

        def _near(a: Any, b: Any, tolerance: int) -> bool:
            try:
                return abs(int(a) - int(b)) <= tolerance
            except (TypeError, ValueError):
                return False

        if not fresh_window:
            matched = False
        elif action == "minimize":
            matched = fresh_minimized
        elif action in {"maximize", "restore"}:
            matched = (
                not fresh_minimized
                and _near(fresh_bounds.get("x"), expected_bounds.get("x"), 48)
                and _near(fresh_bounds.get("y"), expected_bounds.get("y"), 48)
                and _near(fresh_bounds.get("width"), expected_bounds.get("width"), 64)
                and _near(fresh_bounds.get("height"), expected_bounds.get("height"), 64)
            )
        elif action == "move":
            matched = (
                not fresh_minimized
                and _near(fresh_bounds.get("x"), kwargs["x"], 48)
                and _near(fresh_bounds.get("y"), kwargs["y"], 48)
            )
        else:  # resize
            matched = (
                not fresh_minimized
                and _near(fresh_bounds.get("width"), kwargs["width"], 64)
                and _near(fresh_bounds.get("height"), kwargs["height"], 64)
            )
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        safe_result = {
            "success": matched,
            "executed": True,
            "window_id": window.get("window_id", ""),
            "window_title": window.get("title", ""),
            "application": window.get("app", ""),
            "window_action": action,
            "bounds": dict(fresh_bounds),
            "reported_bounds": dict(expected_bounds),
            "minimized": fresh_minimized,
            "maximized": bool(changed_map.get("maximized")),
            "x": kwargs.get("x"),
            "y": kwargs.get("y"),
            "width": kwargs.get("width"),
            "height": kwargs.get("height"),
        }
        return {
            "status": status,
            "grounding": self._safe_grounding(grounded, secrets),
            "result": safe_result,
            "verification": {
                "status": status,
                "verifier": "mission15.manage_window_fresh_observation",
                "method": (
                    "fresh UI Automation observation confirmed the requested window state "
                    "or bounds within frame tolerances"
                ),
                "evidence": {
                    "state_read_back_matched": matched,
                    "window_action": action,
                    "observed_bounds": dict(fresh_bounds),
                    "reported_bounds": dict(expected_bounds),
                },
            },
            "failure_reason": (
                ""
                if matched
                else "fresh observation did not confirm the requested window state or bounds"
            ),
        }

    @staticmethod
    def _file_failure(exc: SafeFileError, secrets: list[str]) -> dict[str, Any]:
        status = (
            ActionStatus.BLOCKED.value
            if str(exc.code) == "permission_denied"
            else ActionStatus.FAILED.value
        )
        reason = redact_text_occurrences(str(exc), secrets)[:400]
        return {
            "status": status,
            "grounding": {
                "ok": False,
                "source": "workspace",
                "reason": reason[:240],
            },
            "result": {"executed": False, "message": reason},
            "verification": {"status": status, "reason": reason[:240]},
            "failure_reason": reason[:500],
            "preconditions_satisfied": False,
            "precondition_detail": reason[:200],
        }

    def _do_file_write(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        raw_path = params.get(
            "path", step.target if isinstance(step.target, str) else ""
        )
        content = params.get("content")
        mode = str(params.get("mode") or "write")
        try:
            wrote = self._files.write(
                path=raw_path,
                content=content,
                mode=mode,
                workspace_id=params.get("workspace_id"),
            )
        except SafeFileError as exc:
            return self._file_failure(exc, secrets)
        safe_result = {
            key: wrote[key]
            for key in (
                "success",
                "executed",
                "path",
                "mode",
                "size_bytes",
                "text_length",
                "content_sha256",
                "created",
            )
            if key in wrote
        }
        verify_started = time.perf_counter()
        matched = (
            self._files.verify_write(
                wrote, content=content, mode=str(wrote.get("mode") or "write")
            )
            if isinstance(content, str)
            else False
        )
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "workspace",
                "observed": False,
                "path": wrote.get("path", ""),
            },
            "result": {**safe_result, "success": matched},
            "verification": {
                "status": status,
                "verifier": "mission15.file_write_read_back",
                "method": "written file was reopened through a validated handle and read back",
                "evidence": {"content_read_back_matched": matched},
            },
            "failure_reason": (
                "" if matched else "written file content did not match the read-back"
            ),
            "preconditions_satisfied": True,
        }

    def _do_file_read(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        raw_path = params.get(
            "path", step.target if isinstance(step.target, str) else ""
        )
        max_bytes = params.get("max_bytes", 262_144)
        workspace_id = params.get("workspace_id")
        try:
            read = self._files.read(
                path=raw_path, max_bytes=max_bytes, workspace_id=workspace_id
            )
        except SafeFileError as exc:
            return self._file_failure(exc, secrets)
        safe_result = {
            key: read[key]
            for key in (
                "success",
                "executed",
                "path",
                "size_bytes",
                "bytes_read",
                "truncated",
                "binary",
                "replacement_chars",
                "text_length",
                "line_count",
                "content_sha256",
            )
            if key in read
        }
        verify_started = time.perf_counter()
        try:
            fresh = self._files.read(
                path=raw_path, max_bytes=max_bytes, workspace_id=workspace_id
            )
            matched = (
                fresh.get("content_sha256") == read.get("content_sha256")
                and fresh.get("bytes_read") == read.get("bytes_read")
                and fresh.get("truncated") == read.get("truncated")
            )
        except SafeFileError:
            matched = False
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "workspace",
                "observed": False,
                "path": read.get("path", ""),
            },
            "result": safe_result,
            "verification": {
                "status": status,
                "verifier": "mission15.file_read_reread",
                "method": "fresh validated-handle read reproduced the reported digest and bounds",
                "evidence": {"state_read_back_matched": matched},
            },
            "failure_reason": (
                "" if matched else "fresh read did not match the reported file digest"
            ),
        }

    def _do_file_list(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        raw_path = params.get(
            "path", step.target if isinstance(step.target, str) else "."
        )
        kwargs = {
            "path": raw_path if raw_path not in (None, "") else ".",
            "recursive": bool(params.get("recursive", False)),
            "max_depth": params.get("max_depth", 3),
            "max_entries": params.get("max_entries", 200),
            "workspace_id": params.get("workspace_id"),
        }
        try:
            listing = self._files.list(**kwargs)
        except SafeFileError as exc:
            return self._file_failure(exc, secrets)
        verify_started = time.perf_counter()
        try:
            fresh = self._files.list(**kwargs)
            matched = fresh.get("listing_sha256") == listing.get("listing_sha256")
        except SafeFileError:
            matched = False
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "workspace",
                "observed": False,
                "path": listing.get("path", ""),
            },
            "result": {**listing, "success": matched},
            "verification": {
                "status": status,
                "verifier": "mission15.file_list_reread",
                "method": "fresh bounded directory listing reproduced the reported digest",
                "evidence": {"state_read_back_matched": matched},
            },
            "failure_reason": (
                ""
                if matched
                else "fresh listing did not match the reported directory digest"
            ),
        }

    def _do_file_search(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        raw_path = params.get(
            "path", step.target if isinstance(step.target, str) else "."
        )
        kwargs = {
            "query": params.get("query", ""),
            "path": raw_path if raw_path not in (None, "") else ".",
            "recursive": bool(params.get("recursive", True)),
            "max_results": params.get("max_results", 100),
            "max_files": params.get("max_files", 5000),
            "workspace_id": params.get("workspace_id"),
        }
        try:
            found = self._files.search(**kwargs)
        except SafeFileError as exc:
            return self._file_failure(exc, secrets)
        verify_started = time.perf_counter()
        try:
            fresh = self._files.search(**kwargs)
            matched = (
                fresh.get("match_count") == found.get("match_count")
                and fresh.get("files_scanned") == found.get("files_scanned")
                and digest(fresh.get("matches")) == digest(found.get("matches"))
            )
        except SafeFileError:
            matched = False
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "workspace",
                "observed": False,
                "path": found.get("path", ""),
            },
            "result": {**found, "success": matched},
            "verification": {
                "status": status,
                "verifier": "mission15.file_search_rerun",
                "method": "fresh bounded search reproduced the same path/line matches without content",
                "evidence": {"state_read_back_matched": matched},
            },
            "failure_reason": (
                "" if matched else "fresh search did not reproduce the reported matches"
            ),
        }

    @staticmethod
    def _terminal_failure(exc: TerminalError, secrets: list[str]) -> dict[str, Any]:
        status = (
            ActionStatus.BLOCKED.value
            if str(exc.code) == "permission_denied"
            else ActionStatus.FAILED.value
        )
        reason = redact_text_occurrences(str(exc), secrets)[:400]
        return {
            "status": status,
            "grounding": {
                "ok": False,
                "source": "workspace",
                "reason": reason[:240],
            },
            "result": {"executed": False, "message": reason},
            "verification": {"status": status, "reason": reason[:240]},
            "failure_reason": reason[:500],
            "preconditions_satisfied": False,
            "precondition_detail": reason[:200],
        }

    def _do_terminal_run(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        command = params.get("command")
        verify_path = params.get("verify_path")
        verify_sha256 = params.get("verify_sha256")
        try:
            ran = self._terminal.run(
                command=command,
                cwd=params.get("cwd"),
                timeout_seconds=params.get("timeout_seconds"),
                workspace_id=params.get("workspace_id"),
            )
        except TerminalError as exc:
            return self._terminal_failure(exc, secrets)

        command_text = str(command or "")
        safe_result = {
            key: ran.get(key)
            for key in (
                "executed",
                "returncode",
                "timed_out",
                "stdout_bytes",
                "stdout_truncated",
                "stdout_sha256",
                "stderr_bytes",
                "stderr_truncated",
                "stderr_sha256",
                "cwd",
                "timeout_seconds",
            )
        }
        safe_result["command_length"] = len(command_text)
        safe_result["command_sha256"] = hashlib.sha256(
            command_text.encode("utf-8")
        ).hexdigest()
        grounding = {
            "ok": True,
            "source": "workspace",
            "observed": False,
            "cwd": ran.get("cwd", ""),
        }
        # Timeouts and non-zero exits are failed actions, never verified.
        if ran.get("timed_out"):
            safe_result["success"] = False
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": grounding,
                "result": safe_result,
                "verification": {
                    "status": ActionStatus.FAILED.value,
                    "reason": "command timed out and was terminated",
                },
                "failure_reason": (
                    f"command timed out after {ran.get('timeout_seconds')}s and was terminated"
                ),
                "preconditions_satisfied": True,
            }
        if int(ran.get("returncode") or 0) != 0:
            safe_result["success"] = False
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": grounding,
                "result": safe_result,
                "verification": {
                    "status": ActionStatus.FAILED.value,
                    "reason": f"command exited with code {ran.get('returncode')}",
                },
                "failure_reason": f"command exited with code {ran.get('returncode')}",
                "preconditions_satisfied": True,
            }

        verify_started = time.perf_counter()
        matched = False
        verifier = "mission15.terminal_unverified"
        method = "command execution has no independent verification source"
        evidence: dict[str, Any] = {}
        if verify_path not in (None, ""):
            verifier = "mission15.terminal_file_read_back"
            method = (
                "the explicitly named verification file was re-opened through a "
                "validated handle after the command and read back"
            )
            try:
                checked = self._terminal.verify_path(
                    verify_path,
                    expected_sha256=verify_sha256,
                    workspace_id=params.get("workspace_id"),
                )
            except TerminalError as exc:
                matched = False
                evidence = {"verification_error": str(exc)[:200]}
            else:
                matched = bool(checked.get("matched"))
                evidence = {
                    "path": checked.get("path", ""),
                    "size_bytes": checked.get("size_bytes", 0),
                    "content_sha256": checked.get("content_sha256", ""),
                    "expected_sha256_matched": checked.get(
                        "expected_sha256_matched", False
                    ),
                    "state_read_back_matched": matched,
                }
        elif self._terminal.is_read_only(command_text):
            verifier = "mission15.terminal_readonly_rerun"
            method = "a read-only command was re-run and reproduced exit code and output digests"
            try:
                again = self._terminal.run(
                    command=command,
                    cwd=params.get("cwd"),
                    timeout_seconds=params.get("timeout_seconds"),
                    workspace_id=params.get("workspace_id"),
                )
            except TerminalError:
                matched = False
            else:
                matched = (
                    not again.get("timed_out")
                    and int(again.get("returncode") or 0)
                    == int(ran.get("returncode") or 0)
                    and again.get("_stdout_sha256_full")
                    == ran.get("_stdout_sha256_full")
                    and again.get("_stderr_sha256_full")
                    == ran.get("_stderr_sha256_full")
                )
            evidence = {"state_read_back_matched": matched}
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        safe_result["success"] = matched
        return {
            "status": status,
            "grounding": grounding,
            "result": safe_result,
            "verification": {
                "status": status,
                "verifier": verifier,
                "method": method,
                "evidence": evidence,
            },
            "failure_reason": ("" if matched else method),
            "preconditions_satisfied": True,
        }

    def _do_vision_locate(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        label = str(params.get("label") or step.target or "").strip()
        # Optional UIA corroboration from a fresh observation; failure to read
        # UIA only removes corroboration, it never fabricates a coordinate.
        uia_boxes: list[dict[str, Any]] = []
        try:
            raw, _ = self._observe_raw_timed(timings, include_ocr=False)
            for window in raw.get("windows") or []:
                if not isinstance(window, Mapping):
                    continue
                for element in window.get("elements") or []:
                    if not isinstance(element, Mapping):
                        continue
                    bounds = element.get("bounds")
                    if isinstance(bounds, Mapping):
                        uia_boxes.append(
                            {
                                "name": str(
                                    element.get("name")
                                    or element.get("automation_id")
                                    or ""
                                ),
                                "bounds": dict(bounds),
                            }
                        )
                    if len(uia_boxes) >= 500:
                        break
                if len(uia_boxes) >= 500:
                    break
        except Exception:  # noqa: BLE001 - corroboration is optional
            uia_boxes = []

        backend = self.observer.backend()

        def _capture(**kwargs: Any) -> Mapping[str, Any]:
            return backend.capture(
                max_width=int(kwargs.get("max_width") or self.observer.max_width),
                max_height=int(kwargs.get("max_height") or self.observer.max_height),
                include_ocr=bool(kwargs.get("include_ocr", True)),
                timeout=float(kwargs.get("timeout") or self.observer.timeout_seconds),
            )

        capture_timeout = max(12.0, min(float(self.observer.timeout_seconds), 30.0))
        started = time.perf_counter()
        try:
            located = self._vision.locate(
                label,
                capture_fn=_capture,
                max_width=self.observer.max_width,
                max_height=self.observer.max_height,
                timeout=capture_timeout,
                uia_boxes=uia_boxes,
            )
        except VisionLocatorError as exc:
            timings["grounding"] += (time.perf_counter() - started) * 1000.0
            status = (
                ActionStatus.BLOCKED.value
                if str(exc.code) == "permission_denied"
                else ActionStatus.FAILED.value
            )
            reason = redact_text_occurrences(str(exc), secrets)[:400]
            return {
                "status": status,
                "grounding": {
                    "ok": False,
                    "code": str(exc.code or "failed"),
                    "source": "vision",
                    "observed": True,
                    "reason": reason[:240],
                },
                "result": {"executed": False, "found": False, "message": reason},
                "verification": {"status": status, "reason": reason[:240]},
                "failure_reason": reason[:500],
                "preconditions_satisfied": False,
                "precondition_detail": reason[:200],
            }
        timings["grounding"] += (time.perf_counter() - started) * 1000.0
        safe_result = {
            "success": True,
            "executed": True,
            "found": True,
            "x": located.get("x"),
            "y": located.get("y"),
            "confidence": located.get("confidence"),
            "coordinate_source": located.get("coordinate_source", "vision_model"),
            "corroborated": bool(located.get("corroborated")),
            "corroboration_source": located.get("corroboration_source", "none"),
            "label_sha256": located.get("label_sha256", ""),
            "image_sha256": located.get("image_sha256", ""),
            "model": located.get("model", ""),
            "observation_id": located.get("observation_id", ""),
            "ocr_available": bool(located.get("ocr_available")),
            "ocr_line_count": int(located.get("ocr_line_count") or 0),
        }
        confidence = float(located.get("confidence") or 0.0)
        return {
            "status": ActionStatus.VERIFIED.value,
            "grounding": self._safe_grounding(
                {
                    "ok": True,
                    "source": "vision",
                    "observed": True,
                    "confidence": confidence,
                    "match_count": 1,
                    "point": {
                        "x": int(located.get("x") or 0),
                        "y": int(located.get("y") or 0),
                    },
                },
                secrets,
            ),
            "result": safe_result,
            "verification": {
                "status": ActionStatus.VERIFIED.value,
                "verifier": "mission15.vision_grounded_coordinate",
                "method": (
                    "the Vision model returned a JSON coordinate that was validated against "
                    "the captured image dimensions and the observed display bounds"
                ),
                "evidence": {
                    "coordinate_source": located.get(
                        "coordinate_source", "vision_model"
                    ),
                    "corroborated": bool(located.get("corroborated")),
                    "corroboration_source": located.get("corroboration_source", "none"),
                    "label_sha256": located.get("label_sha256", ""),
                    "image_sha256": located.get("image_sha256", ""),
                    "within_display_bounds": True,
                },
            },
            "failure_reason": "",
            "preconditions_satisfied": True,
        }

    # -- browser primitives (opt-in, audit-safe receipts) --------------------

    _BROWSER_RESULT_KEYS = (
        "status",
        "truncated",
        "changed",
        "failure_category",
        "blocked",
        "refusal",
        "by_text",
        "strategy",
        "text_length",
        "headings_count",
        "links_count",
        "interactive_count",
        "form_fields_count",
        "forms_count",
        "structure_count",
        "structure_available",
    )
    _BROWSER_EVIDENCE_KEYS = (
        "contract_id",
        "backend",
        "captured_at",
        "action",
        "status",
        "title_length",
        "title_sha256",
        "text_length",
        "text_sha256",
        "truncated",
        "strategy",
        "state_sha256_before",
        "state_sha256_after",
        "changed",
        "headings_count",
        "links_count",
        "interactive_count",
        "form_fields_count",
        "forms_count",
        "structure_count",
    )
    _BROWSER_VERIFICATION_KEYS = (
        "content_read_back_matched",
        "state_read_back_matched",
        "page_changed",
        "browser_started",
        "page_moved",
        "expected_length",
        "actual_length",
        "reread_failed",
        "readback_failed",
    )

    def _browser_tool(self, name: str) -> Any:
        if self._browser_tools is not None:
            if isinstance(self._browser_tools, Mapping):
                injected = self._browser_tools.get(name)
            else:
                injected = getattr(self._browser_tools, name, None)
            if injected is not None:
                return injected
        cached = self._browser_tool_cache.get(name)
        if cached is not None:
            return cached
        from openjarvis.tools.browser import BrowserClickTool, BrowserTypeTool
        from openjarvis.tools.browser_intelligence import (
            BrowserOpenTool,
            BrowserReadTool,
        )

        factories = {
            "browser_open": BrowserOpenTool,
            "browser_read": BrowserReadTool,
            "browser_click": BrowserClickTool,
            "browser_type": BrowserTypeTool,
        }
        tool = factories[name]()
        self._browser_tool_cache[name] = tool
        return tool

    @staticmethod
    def _browser_failure(
        reason: str,
        secrets: list[str],
        *,
        status: str,
        category: str,
    ) -> dict[str, Any]:
        message = redact_text_occurrences(str(reason), secrets)[:400]
        return {
            "status": status,
            "grounding": {
                "ok": False,
                "source": "browser",
                "observed": False,
                "code": category,
                "reason": message[:240],
            },
            "result": {
                "success": False,
                "blocked": status == ActionStatus.BLOCKED.value,
                "failure_category": category,
                "message": message,
            },
            "verification": {
                "status": status,
                "reason": message[:240],
                "evidence": {},
            },
            "failure_reason": message[:500],
            "preconditions_satisfied": False,
            "precondition_detail": message[:200],
        }

    @classmethod
    def _safe_browser_result(cls, result: Any, secrets: list[str]) -> dict[str, Any]:
        from openjarvis.tools.browser_safety import (
            sanitize_target_for_audit,
            sanitize_url_for_audit,
        )

        metadata = getattr(result, "metadata", None)
        metadata = metadata if isinstance(metadata, Mapping) else {}
        safe: dict[str, Any] = {"success": bool(getattr(result, "success", False))}
        for key in ("url", "final_url", "requested_url", "page_url"):
            if key in metadata:
                safe[key] = sanitize_url_for_audit(metadata.get(key))
        for key in cls._BROWSER_RESULT_KEYS:
            if key in metadata:
                value = metadata[key]
                if isinstance(value, (bool, int, float)) or value is None:
                    safe[key] = value
                elif isinstance(value, str):
                    safe[key] = value[:120]
        if "selector" in metadata:
            safe["selector"] = sanitize_target_for_audit(metadata.get("selector"))
        evidence = metadata.get("browser_evidence")
        if isinstance(evidence, Mapping):
            safe_evidence: dict[str, Any] = {}
            for key in cls._BROWSER_EVIDENCE_KEYS:
                if key not in evidence:
                    continue
                value = evidence[key]
                if isinstance(value, (bool, int, float)) or value is None:
                    safe_evidence[key] = value
                elif isinstance(value, str):
                    safe_evidence[key] = value[:160]
            for key in ("url", "final_url"):
                if key in evidence:
                    safe_evidence[key] = sanitize_url_for_audit(evidence.get(key))
            if "selector" in evidence:
                safe_evidence["selector"] = sanitize_target_for_audit(
                    evidence.get("selector")
                )
            safe["evidence"] = safe_evidence
        if not safe.get("success"):
            category = str(safe.get("failure_category") or "tool_error")[:80]
            refusal = str(safe.get("refusal") or "")[:160]
            safe["message"] = (
                f"browser action refused: {refusal}"
                if refusal
                else f"browser action failed: {category}"
            )
        return _redact_deep(safe, secrets)

    @classmethod
    def _safe_browser_verification_evidence(
        cls, evidence: Any, secrets: list[str]
    ) -> dict[str, Any]:
        from openjarvis.tools.browser_safety import sanitize_url_for_audit

        if not isinstance(evidence, Mapping):
            return {}
        safe: dict[str, Any] = {}
        for key in cls._BROWSER_VERIFICATION_KEYS:
            if key in evidence:
                value = evidence[key]
                if isinstance(value, (bool, int, float)) or value is None:
                    safe[key] = value
                elif isinstance(value, str):
                    safe[key] = value[:80]
        for key in ("expected_url", "current_url", "url", "final_url"):
            if key in evidence:
                safe[key] = sanitize_url_for_audit(evidence.get(key))
        return _redact_deep(safe, secrets)

    def _do_browser(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        from openjarvis.tools.browser_safety import browser_tools_enabled

        params = step.params if isinstance(step.params, Mapping) else {}
        kind = step.type
        if not browser_tools_enabled(self.config):
            return self._browser_failure(
                "browser tools are disabled: [tools.browser].enabled is not true",
                secrets,
                status=ActionStatus.BLOCKED.value,
                category="permission_denied",
            )

        tool_params: dict[str, Any] = {}
        if kind == "browser_open":
            url = str(params.get("url") or step.target or "").strip()
            if not url:
                return self._browser_failure(
                    "browser_open requires a URL",
                    secrets,
                    status=ActionStatus.BLOCKED.value,
                    category="invalid_argument",
                )
            tool_params["url"] = url
            if "wait_for" in params:
                tool_params["wait_for"] = params["wait_for"]
            if "timeout_ms" in params:
                tool_params["timeout_ms"] = params["timeout_ms"]
        elif kind == "browser_read":
            if "max_text_chars" in params:
                tool_params["max_text_chars"] = params["max_text_chars"]
        elif kind == "browser_click":
            selector = str(
                params.get("selector")
                or params.get("target")
                or params.get("text")
                or params.get("element")
                or params.get("query")
                or step.target
                or ""
            ).strip()
            if not selector:
                return self._browser_failure(
                    "browser_click requires a target, selector or ref",
                    secrets,
                    status=ActionStatus.BLOCKED.value,
                    category="invalid_argument",
                )
            tool_params["selector"] = selector
            if "by_text" in params:
                tool_params["by_text"] = bool(params["by_text"])
            else:
                # Natural-language click-by-text forms omit an explicit CSS
                # selector; let the tool's text matching resolve the label.
                tool_params["by_text"] = bool(params.get("text")) and not params.get(
                    "selector"
                )
        elif kind == "browser_type":
            selector = str(
                params.get("selector") or params.get("ref") or step.target or ""
            ).strip()
            text_value = params.get("text", params.get("value"))
            if not selector or not isinstance(text_value, str) or not text_value:
                return self._browser_failure(
                    "browser_type requires non-empty text and a selector",
                    secrets,
                    status=ActionStatus.BLOCKED.value,
                    category="invalid_argument",
                )
            tool_params["selector"] = selector
            tool_params["text"] = text_value
            if "clear" in params:
                tool_params["clear"] = bool(params["clear"])

        try:
            tool = self._browser_tool(kind)
        except Exception as exc:  # noqa: BLE001
            return self._browser_failure(
                f"browser tool {kind} is unavailable: {type(exc).__name__}",
                secrets,
                status=ActionStatus.FAILED.value,
                category="tool_unavailable",
            )

        started = time.perf_counter()
        try:
            result = tool.execute(**tool_params)
        except Exception as exc:  # noqa: BLE001 - tool must not crash the engine
            timings["action"] += (time.perf_counter() - started) * 1000.0
            return self._browser_failure(
                f"browser action raised {type(exc).__name__}: {str(exc)[:200]}",
                secrets,
                status=ActionStatus.FAILED.value,
                category="tool_error",
            )
        timings["action"] += (time.perf_counter() - started) * 1000.0
        safe_result = self._safe_browser_result(result, secrets)

        if getattr(result, "success", None) is not True:
            status = self._tool_failure_status(result)
            category = str(
                safe_result.get("failure_category")
                or (
                    "permission_denied"
                    if status == ActionStatus.BLOCKED.value
                    else "tool_error"
                )
            )
            reason = str(safe_result.get("message") or "").strip() or (
                f"browser action failed: {category}"
            )
            return {
                "status": status,
                "grounding": {
                    "ok": False,
                    "source": "browser",
                    "observed": False,
                    "code": category,
                    "reason": reason[:240],
                },
                "result": safe_result,
                "verification": {
                    "status": status,
                    "verifier": f"mission15.{kind}",
                    "evidence": {},
                    "reason": "action did not complete; no verification was possible",
                },
                "failure_reason": reason[:500],
                "preconditions_satisfied": False,
                "precondition_detail": reason[:200],
            }

        verify_started = time.perf_counter()
        verifier = getattr(tool, "_verify_with_context", None)
        if not callable(verifier):
            verification_result = None
            verify_error = "tool provides no verification context"
        else:
            try:
                verification_result = verifier(tool_params, result, None)
            except Exception as exc:  # noqa: BLE001 - verifier must not crash the engine
                verification_result = None
                verify_error = f"{type(exc).__name__}: {exc}"
            else:
                verify_error = ""
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0

        if verification_result is None:
            status = ActionStatus.UNVERIFIED.value
            verification = {
                "status": status,
                "verifier": f"mission15.{kind}",
                "evidence": {},
                "reason": redact_text_occurrences(verify_error, secrets)[:200],
            }
            failure_reason = f"verification raised: {verify_error[:200]}"
        else:
            vr_status = verification_result.status
            if vr_status == VerificationStatus.VERIFIED:
                status = ActionStatus.VERIFIED.value
            else:
                # VERIFICATION_FAILED and NOT_VERIFIED are honest UNVERIFIED.
                status = ActionStatus.UNVERIFIED.value
            verification = {
                "status": status,
                "verifier": str(
                    getattr(verification_result, "verifier", "") or f"mission15.{kind}"
                ),
                "evidence": self._safe_browser_verification_evidence(
                    getattr(verification_result, "evidence", None), secrets
                ),
                "reason": (
                    ""
                    if status == ActionStatus.VERIFIED.value
                    else "post-action verification did not confirm the requested effect"
                ),
            }
            failure_reason = (
                ""
                if status == ActionStatus.VERIFIED.value
                else "post-action verification did not confirm the requested effect"
            )

        safe_url = ""
        for key in ("final_url", "url", "page_url", "requested_url"):
            candidate = safe_result.get(key)
            if isinstance(candidate, str) and candidate:
                safe_url = candidate
                break
        grounding: dict[str, Any] = {
            "ok": True,
            "source": "browser",
            "observed": True,
        }
        if safe_url:
            grounding["url"] = safe_url
        return {
            "status": status,
            "grounding": _redact_deep(grounding, secrets),
            "result": safe_result,
            "verification": verification,
            "failure_reason": failure_reason,
            "preconditions_satisfied": True,
            "precondition_detail": "",
        }

    def _do_open_file(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        return self._do_open_path(step, timings, plan, secrets, reveal=False)

    def _do_reveal_path(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        return self._do_open_path(step, timings, plan, secrets, reveal=True)

    def _do_open_path(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
        *,
        reveal: bool,
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        raw_path = params.get(
            "path", step.target if isinstance(step.target, str) else ""
        )
        try:
            actual = (
                self._files.validate_reveal(
                    raw_path, workspace_id=params.get("workspace_id")
                )
                if reveal
                else self._files.validate_open_file(
                    raw_path, workspace_id=params.get("workspace_id")
                )
            )
        except SafeFileError as exc:
            return self._file_failure(exc, secrets)
        label = self._files.label(actual)
        raw, baseline = self._observe_raw_timed(timings, include_ocr=False)
        wait_seconds = params.get("wait_seconds", params.get("seconds"))
        try:
            wait_seconds = (
                5.0
                if wait_seconds is None
                else max(0.1, min(float(wait_seconds), 30.0))
            )
        except (TypeError, ValueError):
            wait_seconds = 5.0
        timeout = float(params.get("timeout_seconds") or self.observer.timeout_seconds)
        action_started = time.perf_counter()
        try:
            backend = self.observer.backend()
            if reveal:
                changed = backend.reveal_path(str(actual), timeout=timeout)
            else:
                changed = backend.open_path(str(actual), timeout=timeout)
        except DesktopBackendError as exc:
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            status = (
                ActionStatus.BLOCKED.value
                if str(exc.code) == "permission_denied"
                else ActionStatus.FAILED.value
            )
            return {
                "status": status,
                "grounding": {
                    "ok": True,
                    "source": "workspace",
                    "path": label,
                    "observed": False,
                },
                "result": {"executed": False, "path": label},
                "verification": {"status": status, "reason": str(exc)[:240]},
                "failure_reason": str(exc)[:500],
                "preconditions_satisfied": False,
            }
        except Exception as exc:  # noqa: BLE001
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": {
                    "ok": True,
                    "source": "workspace",
                    "path": label,
                    "observed": False,
                },
                "result": {"executed": False, "path": label},
                "verification": {"status": ActionStatus.FAILED.value},
                "failure_reason": f"{type(exc).__name__}: {exc}"[:500],
                "preconditions_satisfied": False,
            }
        timings["action"] += (time.perf_counter() - action_started) * 1000.0
        wait_started = time.perf_counter()
        waited = self.observer.wait_for_change(
            baseline,
            timeout_seconds=wait_seconds,
            include_ocr=False,
            cancel_check=lambda: self.store.is_cancel_requested(plan.plan_id),
        )
        timings["wait"] += (time.perf_counter() - wait_started) * 1000.0
        outcome_map = changed if isinstance(changed, Mapping) else {}
        base_result: dict[str, Any] = {
            "executed": True,
            "path": label,
            "kind": str(outcome_map.get("kind") or ""),
            "opened": bool(outcome_map.get("opened")) if not reveal else False,
            "revealed": bool(outcome_map.get("revealed")) if reveal else False,
        }
        if waited.get("cancelled"):
            return {
                "status": ActionStatus.CANCELLED.value,
                "grounding": {
                    "ok": True,
                    "source": "workspace",
                    "path": label,
                    "observed": False,
                },
                "result": {
                    **base_result,
                    "changed": False,
                    "waited_ms": waited.get("waited_ms"),
                },
                "verification": {
                    "status": ActionStatus.CANCELLED.value,
                    "reason": "cancelled",
                },
                "failure_reason": "cancelled while waiting for the opened window",
            }
        did_change = bool(waited.get("changed"))
        matched = False
        verify_started = time.perf_counter()
        if did_change:
            _, fresh_digest = self._observe_raw_timed(timings, include_ocr=False)
            matched = fresh_digest == str(waited.get("observation_sha256") or "")
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "workspace",
                "path": label,
                "observed": False,
            },
            "result": {
                **base_result,
                "success": matched,
                "changed": did_change,
                "attempts": waited.get("attempts"),
                "waited_ms": waited.get("waited_ms"),
                "state_sha256_before": baseline,
                "state_sha256_after": waited.get("observation_sha256"),
                "post_observe_ok": bool(waited.get("observation_sha256")),
            },
            "verification": {
                "status": status,
                "verifier": "mission15.open_path_state_change",
                "method": (
                    "a fresh desktop state was observed after opening/revealing the contained path "
                    "and re-read consistently"
                ),
                "evidence": {"state_read_back_matched": matched},
                "baseline_sha256": baseline,
                "observation_sha256": waited.get("observation_sha256"),
            },
            "failure_reason": (
                ""
                if matched
                else "no observable window change was verified after opening the path"
            ),
        }

    def _do_open_app(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        app_param = params.get("app")
        normalized = None
        if isinstance(app_param, Mapping):
            app_id = str(app_param.get("app_id") or "").strip().lower()
            if app_id:
                normalized = normalize_open_app(app_id)
        else:
            normalized = normalize_open_app(app_param)
        if normalized is None:
            normalized = normalize_open_app(step.target)
        if normalized is None:
            reason = f"application {app_param or step.target!r} is not on the harmless allowlist"
            return {
                "status": ActionStatus.BLOCKED.value,
                "grounding": {
                    "ok": False,
                    "source": "allowlist",
                    "reason": reason,
                },
                "result": {"executed": False},
                "verification": {
                    "status": ActionStatus.BLOCKED.value,
                    "reason": "application launch was blocked by the allowlist",
                },
                "failure_reason": reason[:500],
                "preconditions_satisfied": False,
            }
        app_id = str(normalized["app_id"])
        timeout = float(params.get("timeout_seconds") or self.observer.timeout_seconds)
        wait_seconds = params.get("wait_seconds", params.get("seconds"))
        try:
            wait_seconds = (
                5.0
                if wait_seconds is None
                else max(0.1, min(float(wait_seconds), 30.0))
            )
        except (TypeError, ValueError):
            wait_seconds = 5.0
        raw, baseline = self._observe_raw_timed(timings, include_ocr=False)
        action_started = time.perf_counter()
        try:
            launched = self.observer.backend().open_app(app_id, timeout=timeout)
        except DesktopBackendError as exc:
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            status = (
                ActionStatus.BLOCKED.value
                if str(exc.code) == "permission_denied"
                else ActionStatus.FAILED.value
            )
            return {
                "status": status,
                "grounding": {
                    "ok": True,
                    "source": "allowlist",
                    "app_id": app_id,
                    "executable": normalized.get("executable", ""),
                    "observed": False,
                },
                "result": {"executed": False, "app_id": app_id},
                "verification": {"status": status, "reason": str(exc)[:240]},
                "failure_reason": str(exc)[:500],
                "preconditions_satisfied": False,
            }
        except Exception as exc:  # noqa: BLE001
            timings["action"] += (time.perf_counter() - action_started) * 1000.0
            return {
                "status": ActionStatus.FAILED.value,
                "grounding": {
                    "ok": True,
                    "source": "allowlist",
                    "app_id": app_id,
                    "executable": normalized.get("executable", ""),
                    "observed": False,
                },
                "result": {"executed": False, "app_id": app_id},
                "verification": {"status": ActionStatus.FAILED.value},
                "failure_reason": f"{type(exc).__name__}: {exc}"[:500],
                "preconditions_satisfied": False,
            }
        timings["action"] += (time.perf_counter() - action_started) * 1000.0
        wait_started = time.perf_counter()
        waited = self.observer.wait_for_change(
            baseline,
            timeout_seconds=wait_seconds,
            include_ocr=False,
            cancel_check=lambda: self.store.is_cancel_requested(plan.plan_id),
        )
        timings["wait"] += (time.perf_counter() - wait_started) * 1000.0
        launched_map = launched if isinstance(launched, Mapping) else {}
        base_result: dict[str, Any] = {
            "executed": True,
            "launched": bool(launched_map.get("launched", False)),
            "app_id": str(launched_map.get("app_id") or app_id),
            "executable": str(normalized.get("executable") or ""),
            "pid": launched_map.get("pid"),
        }
        if launched_map.get("window_id"):
            base_result["window_id"] = launched_map.get("window_id")
        if waited.get("cancelled"):
            return {
                "status": ActionStatus.CANCELLED.value,
                "grounding": {
                    "ok": True,
                    "source": "allowlist",
                    "app_id": app_id,
                    "executable": normalized.get("executable", ""),
                    "observed": False,
                },
                "result": {
                    **base_result,
                    "changed": False,
                    "waited_ms": waited.get("waited_ms"),
                },
                "verification": {
                    "status": ActionStatus.CANCELLED.value,
                    "reason": "cancelled",
                },
                "failure_reason": "cancelled while waiting for the application window",
            }
        changed = bool(waited.get("changed"))
        matched = False
        verify_started = time.perf_counter()
        if changed:
            _, fresh_digest = self._observe_raw_timed(timings, include_ocr=False)
            matched = fresh_digest == str(waited.get("observation_sha256") or "")
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        return {
            "status": status,
            "grounding": {
                "ok": True,
                "source": "allowlist",
                "app_id": app_id,
                "executable": normalized.get("executable", ""),
                "observed": False,
            },
            "result": {
                **base_result,
                "success": matched,
                "changed": changed,
                "attempts": waited.get("attempts"),
                "waited_ms": waited.get("waited_ms"),
                "state_sha256_before": baseline,
                "state_sha256_after": waited.get("observation_sha256"),
                "post_observe_ok": bool(waited.get("observation_sha256")),
            },
            "verification": {
                "status": status,
                "verifier": "mission15.open_app_state_change",
                "method": "a new desktop state was observed after launch and re-read consistently",
                "evidence": {"state_read_back_matched": matched},
                "baseline_sha256": baseline,
                "observation_sha256": waited.get("observation_sha256"),
            },
            "failure_reason": (
                ""
                if matched
                else "no new observable desktop state was verified after launch"
            ),
        }

    def _do_wait(
        self,
        step: PlanStep,
        timings: dict[str, float],
        plan: ComputerPlan,
        secrets: list[str],
    ) -> dict[str, Any]:
        params = step.params if isinstance(step.params, Mapping) else {}
        try:
            timeout = max(
                0.1,
                min(
                    float(params.get("timeout_seconds", params.get("seconds", 5.0))),
                    60.0,
                ),
            )
        except (TypeError, ValueError):
            timeout = 5.0
        try:
            poll = max(0.05, min(float(params.get("poll_interval_seconds", 0.15)), 2.0))
        except (TypeError, ValueError):
            poll = 0.15
        raw, baseline = self._observe_raw_timed(timings, include_ocr=False)
        wait_started = time.perf_counter()
        waited = self.observer.wait_for_change(
            baseline,
            timeout_seconds=timeout,
            poll_interval_seconds=poll,
            include_ocr=False,
            cancel_check=lambda: self.store.is_cancel_requested(plan.plan_id),
        )
        timings["wait"] += (time.perf_counter() - wait_started) * 1000.0
        if waited.get("cancelled"):
            return {
                "status": ActionStatus.CANCELLED.value,
                "grounding": {
                    "status": "fresh_observation",
                    "observed": True,
                    "observation_sha256": baseline,
                },
                "result": {
                    "executed": True,
                    "changed": False,
                    "attempts": waited.get("attempts"),
                    "waited_ms": waited.get("waited_ms"),
                    "baseline_sha256": baseline,
                },
                "verification": {
                    "status": ActionStatus.CANCELLED.value,
                    "reason": "cancelled",
                },
                "failure_reason": "cancelled while waiting for a UI change",
            }
        changed = bool(waited.get("changed"))
        matched = False
        verify_started = time.perf_counter()
        if changed:
            _, fresh_digest = self._observe_raw_timed(timings, include_ocr=False)
            matched = fresh_digest == str(waited.get("observation_sha256") or "")
        timings["verification"] += (time.perf_counter() - verify_started) * 1000.0
        status = (
            ActionStatus.VERIFIED.value if matched else ActionStatus.UNVERIFIED.value
        )
        reason = ""
        if not matched:
            reason = (
                "timed out waiting for an observable UI change"
                if waited.get("timed_out")
                else "desktop state changed but did not remain consistent during verification"
            )
        return {
            "status": status,
            "grounding": {
                "status": "fresh_observation",
                "observed": True,
                "observation_sha256": baseline,
            },
            "result": {
                "success": matched,
                "changed": changed,
                "timed_out": bool(waited.get("timed_out")),
                "attempts": waited.get("attempts"),
                "waited_ms": waited.get("waited_ms"),
                "baseline_sha256": baseline,
                "observation_sha256": waited.get("observation_sha256"),
            },
            "verification": {
                "status": status,
                "verifier": "mission15.wait_state_change",
                "method": "desktop observation digest changed within the bounded timeout and re-read consistently",
                "evidence": {"state_read_back_matched": matched},
                "baseline_sha256": baseline,
                "observation_sha256": waited.get("observation_sha256"),
            },
            "failure_reason": reason,
        }


__all__ = ["ComputerEngine", "summarize_receipt"]
