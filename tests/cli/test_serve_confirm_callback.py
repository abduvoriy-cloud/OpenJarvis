"""Tests for the GUI approval-queue confirmation callback used by ``jarvis serve``."""

from __future__ import annotations

import threading
import time


def test_confirm_callback_waits_for_gui_approval():
    from openjarvis.cli.serve import _make_approval_confirm_callback
    from openjarvis.tools.approval_store import STATUS_APPROVED, ApprovalStore

    seen: list[dict] = []

    def approve_when_pending() -> None:
        store = ApprovalStore()
        try:
            deadline = time.time() + 3.0
            while time.time() < deadline:
                pending = store.list_pending()
                if pending:
                    item = pending[0]
                    seen.append(
                        {
                            "action_type": item.action_type,
                            "permission_key": item.permission_key,
                            "description": item.description,
                        }
                    )
                    store.update_status(item.id, STATUS_APPROVED)
                    return
                time.sleep(0.02)
        finally:
            store.close()

    worker = threading.Thread(target=approve_when_pending, daemon=True)
    worker.start()
    callback = _make_approval_confirm_callback(
        timeout_seconds=5.0, poll_interval=0.05
    )
    approved = callback(
        "Allow execution of tool 'desktop_click' with args {'x': 10, 'y': 20}?"
    )
    worker.join(timeout=4)

    assert approved is True
    assert seen and seen[0]["action_type"] == "tool_confirmation"
    assert seen[0]["permission_key"] == "tool_confirmation:desktop_click"
    assert "desktop_click" in seen[0]["description"]


def test_confirm_callback_denies_on_timeout():
    from openjarvis.cli.serve import _make_approval_confirm_callback

    callback = _make_approval_confirm_callback(
        timeout_seconds=0.25, poll_interval=0.05
    )
    started = time.monotonic()
    assert callback("Allow execution of tool 'desktop_type' with args {}?") is False
    assert time.monotonic() - started < 3.0
