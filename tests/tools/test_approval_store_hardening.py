"""TD-13 approval hardening: atomic transitions, replay, TTL, audit retention."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.tools.approval_store import (
    STATUS_APPROVED,
    STATUS_EXECUTED,
    STATUS_EXECUTING,
    STATUS_EXPIRED,
    TIER_HIGH,
    TIER_LOW,
    TIER_MEDIUM,
    ApprovalStore,
)


def _queue(store: ApprovalStore, **kwargs) -> str:
    defaults = dict(
        action_type="file_write",
        description="Write a report",
        payload={"path": "report.txt"},
        permission_key="file_write:report",
        tier=TIER_LOW,
    )
    defaults.update(kwargs)
    return store.queue_action(**defaults).id


def _force_expiry(store: ApprovalStore, action_id: str) -> None:
    store._conn.execute(
        "UPDATE pending_actions SET expires_at = ? WHERE id = ?",
        ("2000-01-01T00:00:00+00:00", action_id),
    )
    store._conn.commit()


def test_decide_is_atomic_and_rejects_replay(tmp_path: Path) -> None:
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store)

    decided = store.decide(action_id, True, actor="test")
    assert decided is not None and decided.status == STATUS_APPROVED

    replay = store.decide(action_id, False, actor="test-replay")
    assert replay is None
    assert store.get_action(action_id).status == STATUS_APPROVED

    events = [row["event"] for row in store.list_audit(action_id)]
    assert events[:2] == ["approved", "queued"]
    assert events.count("approved") == 1
    store.close()


def test_expired_action_cannot_be_approved_and_becomes_expired(tmp_path: Path) -> None:
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store)
    _force_expiry(store, action_id)

    assert store.decide(action_id, True) is None
    assert store.get_action(action_id).status == STATUS_EXPIRED

    assert store.decide(action_id, False) is None
    assert store.get_action(action_id).status == STATUS_EXPIRED
    assert any(row["event"] == "expired" for row in store.list_audit(action_id))
    store.close()


def test_claim_execute_is_at_most_once(tmp_path: Path) -> None:
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store)
    assert store.decide(action_id, True) is not None

    claimed = store.claim_for_execution(action_id)
    assert claimed is not None and claimed.status == STATUS_EXECUTING
    assert store.claim_for_execution(action_id) is None

    assert store.mark_executed(action_id) is True
    assert store.get_action(action_id).status == STATUS_EXECUTED
    assert store.mark_executed(action_id) is False
    assert store.claim_for_execution(action_id) is None
    store.close()


def test_release_execution_returns_to_approved_for_retry(tmp_path: Path) -> None:
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store)
    store.decide(action_id, True)
    assert store.claim_for_execution(action_id) is not None

    assert store.release_execution(action_id, reason="boom") is True
    assert store.get_action(action_id).status == STATUS_APPROVED
    assert store.claim_for_execution(action_id) is not None
    store.close()


def test_concurrent_claims_have_single_winner(tmp_path: Path) -> None:
    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store)
    store.decide(action_id, True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: store.claim_for_execution(action_id), range(4))
        )
    assert sum(result is not None for result in results) == 1
    store.close()


def test_expired_approved_action_is_not_executed(tmp_path: Path) -> None:
    from openjarvis.tools.proactive_tools import ExecutePendingActionsTool

    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store)
    store.decide(action_id, True)
    _force_expiry(store, action_id)
    called = []

    tool = ExecutePendingActionsTool(
        store=store, executor_fn=lambda action: called.append(action.id) or (True, "ok")
    )
    result = tool.execute()

    assert result.success is True
    assert called == []
    assert result.metadata["attempted"] == 0
    assert store.get_action(action_id).status == STATUS_EXPIRED
    store.close()


@pytest.fixture
def approval_api(tmp_path: Path):
    import openjarvis.server.approval_routes as routes

    store = ApprovalStore(str(tmp_path / "approvals.db"))
    original = routes._store
    routes._store = store
    app = FastAPI()
    app.include_router(routes.router)
    try:
        yield store, TestClient(app)
    finally:
        routes._store = original
        store.close()


def test_route_approve_is_single_use_and_deny_replay_conflicts(approval_api):
    store, client = approval_api
    action_id = _queue(store)

    first = client.post(f"/v1/approvals/{action_id}/approve")
    assert first.status_code == 200
    assert first.json() == {"status": "approved", "id": action_id}

    replay = client.post(f"/v1/approvals/{action_id}/approve")
    assert replay.status_code == 409
    conflict = client.post(f"/v1/approvals/{action_id}/deny")
    assert conflict.status_code == 409
    assert store.get_action(action_id).status == STATUS_APPROVED


def test_route_rejects_expired_action_with_conflict(approval_api):
    store, client = approval_api
    action_id = _queue(store)
    _force_expiry(store, action_id)

    resp = client.post(f"/v1/approvals/{action_id}/approve")
    assert resp.status_code == 409
    assert "expired" in resp.json()["detail"].lower()
    assert store.get_action(action_id).status == STATUS_EXPIRED


def test_record_decision_replay_fails_and_high_tier_is_not_remembered(
    tmp_path: Path,
) -> None:
    from openjarvis.tools.proactive_tools import RecordDecisionTool

    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(
        store,
        action_type="email_delete",
        tier=TIER_HIGH,
        permission_key="email_delete:domain:example.com",
    )
    tool = RecordDecisionTool(store=store)

    first = tool.execute(action_id=action_id, approved=True, remember=True)
    assert first.success is True
    assert first.metadata["remembered"] is False
    assert store.get_permission("email_delete:domain:example.com") is None
    assert store.get_action(action_id).status == STATUS_APPROVED

    replay = tool.execute(action_id=action_id, approved=False, remember=True)
    assert replay.success is False
    assert "cannot be decided" in replay.content
    assert store.get_action(action_id).status == STATUS_APPROVED


def test_record_decision_remembers_low_risk_tier(tmp_path: Path) -> None:
    from openjarvis.tools.proactive_tools import RecordDecisionTool

    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store, tier=TIER_MEDIUM, permission_key="email_archive:all")
    result = RecordDecisionTool(store=store).execute(
        action_id=action_id, approved=True, remember=True
    )
    assert result.success is True
    assert result.metadata["remembered"] is True
    rule = store.get_permission("email_archive:all")
    assert rule is not None and rule.decision == "always_approve"
    store.close()


def test_parse_approval_response_does_not_replay(tmp_path: Path) -> None:
    from openjarvis.tools.proactive_tools import parse_approval_response

    store = ApprovalStore(str(tmp_path / "approvals.db"))
    action_id = _queue(store)
    first = parse_approval_response(f"{action_id} yes", store)
    assert [item["id"] for item in first] == [action_id]
    assert store.get_action(action_id).status == STATUS_APPROVED

    second = parse_approval_response(f"{action_id} yes", store)
    assert second == []
    assert store.get_action(action_id).status == STATUS_APPROVED
    store.close()


def test_audit_retention_prunes_old_rows_on_explicit_and_reopen(tmp_path: Path) -> None:
    db = str(tmp_path / "audit.db")
    store = ApprovalStore(db, audit_retention_days=30)
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=60)).isoformat()
    fresh = now.isoformat()

    # record_audit prunes over-age rows, including a row inserted with old time.
    store.record_audit("old_event", action_id="a1", created_at=old)
    assert store.list_audit("a1") == []
    store.record_audit("fresh_event", action_id="a1", created_at=fresh)
    assert [row["event"] for row in store.list_audit("a1")] == ["fresh_event"]

    store._conn.execute(
        "INSERT INTO approval_audit "
        "(action_id, event, status, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        ("a1", "old_inserted", "", "", old),
    )
    store._conn.commit()
    assert store.prune_audit() == 1
    assert [row["event"] for row in store.list_audit("a1")] == ["fresh_event"]

    # Reopening auto-prunes stale audit rows.
    store._conn.execute(
        "INSERT INTO approval_audit "
        "(action_id, event, status, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        ("a1", "old_on_reopen", "", "", old),
    )
    store._conn.commit()
    store.close()
    reopened = ApprovalStore(db, audit_retention_days=30)
    events = [row["event"] for row in reopened.list_audit("a1")]
    assert "fresh_event" in events
    assert "old_on_reopen" not in events
    reopened.close()
