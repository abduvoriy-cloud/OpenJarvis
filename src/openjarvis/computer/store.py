"""Durable, isolated storage for Project Sight plans and receipts.

Default location: ``<OPENJARVIS_HOME>/computer``.  Read-only callers never
create the directory; only explicit plan/receipt writes create files.  Every
write is atomic (temporary file in the same directory + ``os.replace``).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Mapping

from openjarvis.computer.models import (
    PLAN_TERMINAL_STATUSES,
    ComputerPlan,
    PlanStatus,
    Receipt,
    now_ts,
    redact_text_occurrences,
    typed_text_values,
)
from openjarvis.core.paths import get_config_dir

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,160}$")


def _safe_id(value: Any, label: str = "id") -> str:
    text = str(value or "").strip()
    if not _SAFE_ID.match(text) or text in {".", ".."}:
        raise ValueError(f"invalid {label}: {text[:80]!r}")
    return text


class ComputerStore:
    """File-backed store: immutable receipts and one mutable plan per id."""

    def __init__(self, root: str | Path | None = None) -> None:
        self._explicit_root = Path(root) if root is not None else None

    @property
    def root(self) -> Path:
        if self._explicit_root is not None:
            return self._explicit_root
        return get_config_dir() / "computer"

    @property
    def plans_dir(self) -> Path:
        return self.root / "plans"

    @property
    def receipts_dir(self) -> Path:
        return self.root / "receipts"

    @property
    def cancellations_dir(self) -> Path:
        return self.root / "cancellations"

    # -- low level ---------------------------------------------------------

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any] | None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return raw if isinstance(raw, dict) else None

    @staticmethod
    def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False, sort_keys=True)
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            os.replace(tmp_name, path)
        finally:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass

    # -- plans -------------------------------------------------------------

    def save_plan(self, plan: ComputerPlan) -> None:
        plan_id = _safe_id(plan.plan_id, "plan id")
        plan.updated_at = now_ts()
        plan.ensure_hash()
        self._write_json(self.plans_dir / f"{plan_id}.json", plan.to_storage_dict())

    def get_plan(self, plan_id: str) -> ComputerPlan | None:
        try:
            safe = _safe_id(plan_id, "plan id")
        except ValueError:
            return None
        raw = self._read_json(self.plans_dir / f"{safe}.json")
        if raw is None:
            return None
        try:
            return ComputerPlan.from_dict(raw)
        except Exception:
            return None

    def get_plan_raw(self, plan_id: str) -> dict[str, Any] | None:
        try:
            safe = _safe_id(plan_id, "plan id")
        except ValueError:
            return None
        return self._read_json(self.plans_dir / f"{safe}.json")

    def list_plans(self, *, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        if not self.plans_dir.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for path in self.plans_dir.glob("*.json"):
            raw = self._read_json(path)
            if raw is None or not raw.get("plan_id"):
                continue
            secrets: list[str] = []
            for step in raw.get("steps") or []:
                if isinstance(step, Mapping) and isinstance(
                    step.get("params"), Mapping
                ):
                    secrets.extend(typed_text_values(step["params"]))
            rows.append(
                {
                    "plan_id": raw.get("plan_id", ""),
                    "goal": redact_text_occurrences(raw.get("goal", ""), secrets),
                    "project": raw.get("project", ""),
                    "status": raw.get("status", "BLOCKED"),
                    "created_at": raw.get("created_at", 0.0),
                    "updated_at": raw.get("updated_at", 0.0),
                    "step_count": len(raw.get("steps") or []),
                    "max_safety_level": raw.get("max_safety_level", 0),
                    "requires_approval": bool(raw.get("requires_approval")),
                    "last_receipt_id": raw.get("last_receipt_id", ""),
                }
            )
        rows.sort(
            key=lambda r: (float(r.get("updated_at") or 0.0), r["plan_id"]),
            reverse=True,
        )
        return rows[:limit]

    # -- receipts ----------------------------------------------------------

    def save_receipt(self, receipt: Receipt) -> None:
        receipt_id = _safe_id(receipt.receipt_id, "receipt id")
        self._write_json(self.receipts_dir / f"{receipt_id}.json", receipt.to_dict())

    def get_receipt(self, receipt_id: str) -> Receipt | None:
        try:
            safe = _safe_id(receipt_id, "receipt id")
        except ValueError:
            return None
        raw = self._read_json(self.receipts_dir / f"{safe}.json")
        if raw is None:
            return None
        try:
            return Receipt.from_dict(raw)
        except Exception:
            return None

    def list_receipts(self, *, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        if not self.receipts_dir.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for path in self.receipts_dir.glob("*.json"):
            raw = self._read_json(path)
            if raw is None or not raw.get("receipt_id"):
                continue
            actions = [a for a in raw.get("actions") or [] if isinstance(a, Mapping)]
            rows.append(
                {
                    "receipt_id": raw.get("receipt_id", ""),
                    "run_id": raw.get("run_id", ""),
                    "plan_id": raw.get("plan_id", ""),
                    "goal": raw.get("goal", ""),
                    "status": raw.get("status", "FAILED"),
                    "started_at": raw.get("started_at", 0.0),
                    "completed_at": raw.get("completed_at", 0.0),
                    "action_count": len(actions),
                    "verified_actions": sum(
                        1 for a in actions if a.get("status") == "VERIFIED"
                    ),
                }
            )
        rows.sort(
            key=lambda r: (float(r.get("started_at") or 0.0), r["receipt_id"]),
            reverse=True,
        )
        return rows[:limit]

    def find_receipt(self, reference: str) -> Receipt | None:
        """Resolve a receipt id, plan id (latest receipt) or run id."""
        ref = str(reference or "").strip()
        if not ref:
            return None
        direct = self.get_receipt(ref)
        if direct is not None:
            return direct
        if self.receipts_dir.is_dir():
            for path in sorted(
                self.receipts_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            ):
                raw = self._read_json(path)
                if raw is not None and (
                    raw.get("plan_id") == ref or raw.get("run_id") == ref
                ):
                    try:
                        return Receipt.from_dict(raw)
                    except Exception:
                        return None
        return None

    # -- cancellation ------------------------------------------------------

    def request_cancel(
        self, plan_id: str, *, reason: str = "Cancelled by user"
    ) -> dict[str, Any]:
        safe = _safe_id(plan_id, "plan id")
        payload = {
            "plan_id": safe,
            "reason": str(reason or "")[:200],
            "requested_at": now_ts(),
        }
        self._write_json(self.cancellations_dir / f"{safe}.json", payload)
        plan = self.get_plan(safe)
        if (
            plan is not None
            and plan.status not in {status.value for status in PLAN_TERMINAL_STATUSES}
            and plan.status != PlanStatus.EXECUTING.value
        ):
            plan.status = PlanStatus.CANCELLED.value
            plan.failure_reason = payload["reason"]
            self.save_plan(plan)
        return payload

    def cancel_request(self, plan_id: str) -> dict[str, Any] | None:
        try:
            safe = _safe_id(plan_id, "plan id")
        except ValueError:
            return None
        return self._read_json(self.cancellations_dir / f"{safe}.json")

    def is_cancel_requested(self, plan_id: str) -> bool:
        return self.cancel_request(plan_id) is not None


# -- presentation helpers --------------------------------------------------


def summarize_receipt(receipt: Receipt | Mapping[str, Any]) -> dict[str, Any]:
    raw = receipt.to_dict() if isinstance(receipt, Receipt) else dict(receipt)
    actions = [a for a in raw.get("actions") or [] if isinstance(a, Mapping)]
    return {
        "receipt_id": raw.get("receipt_id", ""),
        "run_id": raw.get("run_id", ""),
        "plan_id": raw.get("plan_id", ""),
        "goal": raw.get("goal", ""),
        "status": raw.get("status", ""),
        "started_at": raw.get("started_at", 0.0),
        "completed_at": raw.get("completed_at", 0.0),
        "plan_hash": raw.get("plan_hash", ""),
        "action_count": len(actions),
        "verified_actions": sum(1 for a in actions if a.get("status") == "VERIFIED"),
        "unverified_actions": sum(
            1 for a in actions if a.get("status") == "UNVERIFIED"
        ),
        "failed_actions": sum(1 for a in actions if a.get("status") == "FAILED"),
        "blocked_actions": sum(1 for a in actions if a.get("status") == "BLOCKED"),
        "cancelled_actions": sum(1 for a in actions if a.get("status") == "CANCELLED"),
        "failure_reason": raw.get("failure_reason", ""),
        "simulated": any(bool(a.get("simulated")) for a in actions),
        "backend": dict(raw.get("backend") or {}),
        "timings_ms": dict(raw.get("timings_ms") or {}),
        "limitations": list(raw.get("limitations") or []),
    }


def format_plan(plan: ComputerPlan | Mapping[str, Any]) -> str:
    raw = plan.to_dict() if isinstance(plan, ComputerPlan) else dict(plan)
    lines = [
        f"Plan {raw.get('plan_id')} [{raw.get('status')}] {raw.get('goal')}",
        f"  source={raw.get('source')} safety_level={raw.get('max_safety_level')}"
        f" requires_approval={raw.get('requires_approval')}",
    ]
    for reason in raw.get("blocked_reasons") or []:
        lines.append(f"  BLOCKED: {reason}")
    if raw.get("approval"):
        approval = raw["approval"]
        lines.append(
            f"  Approved by {approval.get('approver')} at {approval.get('approved_at')}"
            f" ({approval.get('approval_id')})"
        )
    for step in raw.get("steps") or []:
        gate = "approval" if step.get("requires_approval") else "no approval"
        lines.append(
            f"  {step.get('index')}. [{step.get('action_id')}] {step.get('type')}"
            f" target={step.get('target')!s} level={step.get('safety_level')}"
            f" ({gate})"
        )
        if step.get("blocked_reason"):
            lines.append(f"     blocked: {step.get('blocked_reason')}")
    for note in raw.get("context_summary") or []:
        lines.append(f"  {note}")
    return "\n".join(lines)


def format_receipt(receipt: Receipt | Mapping[str, Any]) -> str:
    raw = receipt.to_dict() if isinstance(receipt, Receipt) else dict(receipt)
    summary = summarize_receipt(raw)
    lines = [
        f"Receipt {summary['receipt_id']} [{summary['status']}] {summary['goal']}",
        f"  plan={summary['plan_id']} run={summary['run_id']}"
        f" actions={summary['action_count']} verified={summary['verified_actions']}"
        f" simulated={summary['simulated']}",
    ]
    if summary.get("failure_reason"):
        lines.append(f"  failure: {summary['failure_reason']}")
    for action in raw.get("actions") or []:
        if not isinstance(action, Mapping):
            continue
        line = (
            f"  {action.get('index')}. [{action.get('action_id')}]"
            f" {action.get('type')} -> {action.get('status')}"
        )
        if action.get("failure_reason"):
            line += f" ({action.get('failure_reason')})"
        lines.append(line)
    for limitation in summary.get("limitations") or []:
        lines.append(f"  limitation: {limitation}")
    return "\n".join(lines)


__all__ = [
    "ComputerStore",
    "format_plan",
    "format_receipt",
    "summarize_receipt",
]
