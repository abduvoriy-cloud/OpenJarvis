"""Opt-in live isolated Windows desktop end-to-end tests for Mission 15.

These tests are **not** part of the default suite.  Enable them explicitly:

    $env:OPENJARVIS_RUN_LIVE_COMPUTER_E2E = "1"

and run on an unlocked interactive Windows desktop.  They use the production
``WindowsDesktopBackend`` against the real screen, but every PIECE OF STATE is
isolated: temporary ``OPENJARVIS_HOME``, temporary ``ComputerStore``, and no
existing application content is ever modified.

Safety rules honoured by the interactive test:

* it only uses the harmless ``notepad`` allowlist entry and only ever types
  into a NEW blank tab it creates itself; existing Notepad tabs are never
  focused, typed into, closed or saved;
* if a Notepad window already exists it is reused and only an added tab is
  created and removed; the existing window is left open with its original
  tabs untouched;
* if the interactive input desktop is unavailable (for example a locked or
  non-interactive session where ``SetForegroundWindow`` cannot focus a
  window), the interactive test skips with the concrete reason instead of
  pretending input was delivered;
* the read-only live test performs observation/windows/inspect plans only and
  still runs when input is unavailable.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from openjarvis.computer.engine import ComputerEngine
from openjarvis.computer.models import PlanStatus
from openjarvis.computer.store import ComputerStore
from openjarvis.core.config import JarvisConfig
from openjarvis.tools.desktop import WindowsDesktopBackend

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="the live desktop backend is Windows-only",
)


def _live_enabled() -> bool:
    return os.environ.get("OPENJARVIS_RUN_LIVE_COMPUTER_E2E", "").strip() == "1"


requires_live = pytest.mark.skipif(
    not _live_enabled(),
    reason="set OPENJARVIS_RUN_LIVE_COMPUTER_E2E=1 to run live desktop E2E tests",
)


def _live_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    config = JarvisConfig()
    config.tools.desktop.enabled = True
    config.tools.desktop.timeout_seconds = 10.0
    backend = WindowsDesktopBackend()
    capability = backend.capability()
    if not capability.get("available"):
        pytest.skip(
            "no interactive Windows desktop session available: "
            f"{capability.get('reason') or 'unavailable'}"
        )
    store = ComputerStore(tmp_path / "computer")
    engine = ComputerEngine(config=config, backend=backend, store=store)
    return engine, backend, store, config


def _notepad_window(engine: ComputerEngine) -> dict[str, Any] | None:
    windows = engine.windows()["observed"]["windows"]
    for window in windows:
        title = str(window.get("title") or "")
        app = str(window.get("app") or "")
        if "notepad" in title.lower() or "notepad" in app.lower():
            return window
    return None


def _tab_names(engine: ComputerEngine, window_id: str) -> list[str]:
    inspected = engine.inspect(window_id=window_id)
    return [
        str(control.get("name") or "")
        for control in inspected["observed"]["controls"]
        if str(control.get("role") or "") == "TabItem"
    ]


def _dialog_buttons(
    engine: ComputerEngine, *, exclude_window_id: str = ""
) -> list[dict[str, Any]]:
    """Return clickable buttons from windows (other than the main one) that look like dialogs."""
    windows = engine.windows()["observed"]["windows"]
    buttons: list[dict[str, Any]] = []
    for window in windows:
        title = str(window.get("title") or "")
        if exclude_window_id and window.get("window_id") == exclude_window_id:
            continue
        try:
            inspected = engine.inspect(window_id=window["window_id"])
        except Exception:  # noqa: BLE001 - a vanishing window is not a dialog
            continue
        controls = inspected["observed"]["controls"]
        if not controls:
            continue
        labels = {
            str(c.get("name") or "").strip().casefold()
            for c in controls
            if str(c.get("role") or "") in {"Button", "MenuItem"}
        }
        if any("save" in label or label in {"no", "yes", "cancel"} for label in labels):
            for control in controls:
                if str(control.get("role") or "") in {"Button", "MenuItem"}:
                    buttons.append(
                        {
                            "window_id": window["window_id"],
                            "window_title": title,
                            "name": str(control.get("name") or ""),
                            "element_id": control.get("element_id", ""),
                        }
                    )
    return buttons


@requires_live
def test_live_observation_windows_inspect_plans_verify_with_audit_safe_receipt(
    tmp_path, monkeypatch
):
    engine, backend, store, _config = _live_environment(tmp_path, monkeypatch)
    observed = engine.observe(include_ocr=False)
    assert observed["simulated"] is False
    assert observed["backend"]["backend"] == "windows-powershell"
    assert observed["observed"]["windows"], (
        "a live desktop must show at least one window"
    )
    assert "observed" in observed and "inferred" in observed

    target_window = next(
        (
            w
            for w in observed["observed"]["windows"]
            if str(w.get("title") or "").strip()
        ),
        observed["observed"]["windows"][0],
    )

    plan = engine.plan(
        "live read-only observation",
        plan_id="live_readonly",
        plan_data={
            "goal": "Observe, list windows and inspect one live window without any input",
            "steps": [
                {"type": "observe", "include_ocr": True},
                {"type": "windows"},
                {"type": "inspect", "window_id": target_window["window_id"]},
            ],
        },
    )
    assert plan.status == PlanStatus.PLANNED.value
    assert plan.max_safety_level == 0

    receipt = engine.run("live_readonly")
    assert receipt.status == PlanStatus.VERIFIED.value, [
        (a.type, a.status, a.failure_reason) for a in receipt.actions
    ]
    assert all(a.simulated is False for a in receipt.actions)
    assert [a.type for a in receipt.actions] == ["observe", "windows", "inspect"]
    assert all(a.status == "VERIFIED" for a in receipt.actions)
    assert receipt.actions[0].result["window_count"] >= 1
    assert receipt.actions[1].result["window_count"] >= 1
    assert receipt.actions[2].result["window_id"] == target_window["window_id"]
    assert receipt.final_observation["window_count"] >= 1
    assert set(receipt.timings_ms) >= {
        "observe",
        "grounding",
        "action",
        "verification",
        "wait",
        "total",
    }

    # Persisted receipt is re-loadable and contains no OCR text or elements.
    stored = engine.get_receipt(receipt.receipt_id)
    assert stored is not None
    assert stored.to_dict() == receipt.to_dict()
    receipt_path = store.receipts_dir / f"{receipt.receipt_id}.json"
    raw_receipt = receipt_path.read_text(encoding="utf-8")
    assert '"ocr_lines":' not in raw_receipt
    assert '"elements":' not in raw_receipt
    assert "png" not in raw_receipt.lower()
    assert engine.find_receipt(receipt.run_id).receipt_id == receipt.receipt_id

    # Optional live OCR path through observer (read-only).
    if backend.capability().get("ocr_available"):
        with_ocr = engine.plan(
            "live ocr observation",
            plan_id="live_ocr",
            plan_data={
                "goal": "Observe the live desktop with local OCR",
                "steps": [{"type": "observe", "include_ocr": True}],
            },
        )
        assert with_ocr.status == PlanStatus.PLANNED.value
        ocr_receipt = engine.run("live_ocr")
        assert ocr_receipt.status in {"VERIFIED", "UNVERIFIED"}
        if ocr_receipt.status == "VERIFIED":
            raw_ocr_receipt = json.dumps(ocr_receipt.to_dict(), ensure_ascii=False)
            assert '"text":' not in raw_ocr_receipt


@requires_live
def test_live_isolated_notepad_tab_e2e(tmp_path, monkeypatch):
    """Full opt-in live E2E: observe, focus, new tab, type, verify, menu, cancel, receipt.

    Requires an unlocked interactive desktop.  Skips with the concrete reason
    when window activation cannot take the foreground.
    """
    engine, backend, store, _config = _live_environment(tmp_path, monkeypatch)

    harmless_text = "Mission 15 live E2E harmless text"

    # 1. Observe the real desktop and identify a window.
    initial = engine.observe(include_ocr=False)
    assert initial["simulated"] is False
    assert initial["observed"]["windows"]

    # 2. Find or open a harmless Notepad window.  If one already exists, never
    #    modify its existing tabs: only a new tab we add ourselves is used.
    existing = _notepad_window(engine)
    launched_by_test = False
    launched_pid = 0
    if existing is None:
        open_plan = engine.plan(
            "live e2e open notepad",
            plan_id="live_open_notepad",
            plan_data={
                "goal": "Open the harmless allowlisted Notepad application",
                "steps": [{"type": "open_app", "target": "notepad"}],
            },
        )
        assert open_plan.status == PlanStatus.PLANNED.value
        open_receipt = engine.run("live_open_notepad")
        assert open_receipt.status == PlanStatus.VERIFIED.value, open_receipt.actions[
            0
        ].failure_reason
        launched_by_test = True
        launched_pid = int(open_receipt.actions[0].result.get("pid") or 0)
        existing = _notepad_window(engine)
        assert existing is not None, "Notepad window did not appear after launch"

    notepad_id = existing["window_id"]
    original_tabs = _tab_names(engine, notepad_id)
    original_title = existing["title"]

    # 3. Focus the window.  If activation cannot succeed, the interactive
    #    input desktop is unavailable (locked/non-interactive session).
    try:
        activation = backend.activate_window(notepad_id, timeout=10.0)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"live window activation unavailable: {type(exc).__name__}: {exc}")
    if not activation.get("activated"):
        pytest.skip(
            "live interactive input desktop is unavailable: window activation "
            f"did not take the foreground (foreground={activation.get('foreground')}); "
            "this happens in locked or non-interactive Windows sessions"
        )

    created_tab_cleanup_needed = False
    try:
        # 4. Open a NEW blank tab in that Notepad window (focus + grounded click).
        add_plan = engine.plan(
            "live e2e add blank tab",
            plan_id="live_add_tab",
            plan_data={
                "goal": "Focus Notepad and open a new blank tab",
                "steps": [
                    {"type": "focus_app", "target": notepad_id},
                    {"type": "click", "target": "Add New Tab", "window_id": notepad_id},
                ],
            },
        )
        assert add_plan.status == PlanStatus.PLANNED.value
        add_receipt = engine.run("live_add_tab")
        assert add_receipt.status == PlanStatus.VERIFIED.value, [
            (a.type, a.status, a.failure_reason) for a in add_receipt.actions
        ]
        created_tab_cleanup_needed = True
        time.sleep(0.4)

        after_add = engine.inspect(window_id=notepad_id)
        after_tabs = [
            str(c.get("name") or "")
            for c in after_add["observed"]["controls"]
            if str(c.get("role") or "") == "TabItem"
        ]
        new_tabs = [tab for tab in after_tabs if tab not in original_tabs]
        assert new_tabs, (
            "Add New Tab did not create a new tab; refusing to type into an "
            f"existing tab (before={original_tabs!r}, after={after_tabs!r})"
        )
        assert after_add["observed"]["window"]["title"] != original_title or len(
            after_tabs
        ) > len(original_tabs)

        # 5. Enter harmless text into the verified editor field of the new tab
        #    and verify the entry; receipts must not contain the typed text.
        type_plan = engine.plan(
            "live e2e type harmless text",
            plan_id="live_type_text",
            plan_data={
                "goal": "Type harmless text into the verified new Notepad tab",
                "steps": [
                    {
                        "type": "type_text",
                        "target": "Text editor",
                        "window_id": notepad_id,
                        "text": harmless_text,
                    }
                ],
            },
        )
        assert type_plan.status == PlanStatus.PLANNED.value
        type_receipt = engine.run("live_type_text")
        assert type_receipt.status == PlanStatus.VERIFIED.value, [
            (a.type, a.status, a.failure_reason, a.verification)
            for a in type_receipt.actions
        ]
        assert harmless_text not in json.dumps(
            type_receipt.to_dict(), ensure_ascii=False
        )
        assert harmless_text not in json.dumps(type_plan.to_dict(), ensure_ascii=False)

        # Independent readback where the control exposes a value pattern.
        readback = backend.read_value(
            window_id=notepad_id,
            descriptor={"role": "Document", "name": "Text editor"},
            timeout=10.0,
        )
        if readback.get("available"):
            assert readback.get("value") == harmless_text

        # 6. Navigate the File menu of the same window and verify the state
        #    change, then close the menu with Escape and verify again.
        menu_plan = engine.plan(
            "live e2e menu",
            plan_id="live_menu",
            plan_data={
                "goal": "Navigate the Notepad File menu and close it without choosing an item",
                "steps": [
                    {
                        "type": "navigate_menu",
                        "target": ["File"],
                        "window_id": notepad_id,
                    },
                    {"type": "keyboard_shortcut", "target": "escape"},
                    {"type": "observe"},
                ],
            },
        )
        assert menu_plan.status == PlanStatus.PLANNED.value
        menu_receipt = engine.run("live_menu")
        assert menu_receipt.status == PlanStatus.VERIFIED.value, [
            (a.type, a.status, a.failure_reason) for a in menu_receipt.actions
        ]

        # 7. Cancellation semantics: a pending plan can be cancelled and is
        #    never executed; the cancellation is recorded.
        cancel_plan = engine.plan(
            "live e2e cancelled plan",
            plan_id="live_cancel_me",
            plan_data={
                "goal": "Open Calculator (cancelled before execution)",
                "steps": [{"type": "open_app", "target": "calc"}],
            },
        )
        assert cancel_plan.status == PlanStatus.PLANNED.value
        cancelled = engine.cancel(
            "live_cancel_me", reason="live E2E cancellation check"
        )
        assert cancelled.status == PlanStatus.CANCELLED.value
        assert store.get_plan("live_cancel_me").status == PlanStatus.CANCELLED.value
        with pytest.raises(Exception):
            engine.run("live_cancel_me")

        # 8. Persisted receipts cover every verified run and stay audit-safe.
        history = engine.history()
        assert len(history["plans"]) >= 6
        assert len(history["receipts"]) >= 5
        for row in history["receipts"]:
            assert harmless_text not in json.dumps(row, ensure_ascii=False)
        for plan_id in ("live_add_tab", "live_type_text", "live_menu"):
            loaded = engine.get_receipt(store.find_receipt(plan_id).receipt_id)
            assert loaded is not None
            assert all(a.simulated is False for a in loaded.actions)
            assert harmless_text not in loaded.goal
    finally:
        # 9. Cleanup: close ONLY the tab this test created.  If a save prompt
        #    appears, click "Don't save" for our harmless tab only.  Existing
        #    user tabs/window are never closed.
        if created_tab_cleanup_needed:
            try:
                close_plan = engine.plan(
                    "live e2e cleanup tab",
                    plan_id="live_cleanup_tab",
                    plan_data={
                        "goal": "Close the new test tab without saving",
                        "steps": [
                            {"type": "keyboard_shortcut", "target": "ctrl+w"},
                            {"type": "observe"},
                        ],
                    },
                )
                assert close_plan.status == PlanStatus.AWAITING_APPROVAL.value
                engine.approve(
                    "live_cleanup_tab",
                    approver="live_e2e_cleanup",
                    reason="close only the disposable test tab without saving",
                )
                engine.run("live_cleanup_tab")
                time.sleep(0.5)
                for _ in range(3):
                    buttons = _dialog_buttons(engine, exclude_window_id=notepad_id)
                    discard = next(
                        (
                            b
                            for b in buttons
                            if "save" in b["name"].casefold()
                            and (
                                "don't" in b["name"].casefold()
                                or "dont" in b["name"].casefold()
                                or "no" == b["name"].strip().casefold()
                            )
                        ),
                        None,
                    )
                    if discard is None:
                        break
                    discard_plan = engine.plan(
                        f"discard test tab {discard['name']}",
                        plan_id="",
                        plan_data={
                            "goal": "Discard only the unsaved disposable test tab",
                            "steps": [
                                {
                                    "type": "click",
                                    "target": discard["name"],
                                    "window_id": discard["window_id"],
                                }
                            ],
                        },
                    )
                    if discard_plan.status == PlanStatus.AWAITING_APPROVAL.value:
                        engine.approve(discard_plan.plan_id)
                    elif discard_plan.status == PlanStatus.BLOCKED.value:
                        break
                    engine.run(discard_plan.plan_id)
                    time.sleep(0.5)
                final = _notepad_window(engine)
                if final is not None and final["window_id"] == notepad_id:
                    final_tabs = _tab_names(engine, notepad_id)
                    for tab in original_tabs:
                        assert tab in final_tabs
            except Exception:  # noqa: BLE001 - cleanup must never mask the test result
                pass
    _ = launched_by_test, launched_pid
