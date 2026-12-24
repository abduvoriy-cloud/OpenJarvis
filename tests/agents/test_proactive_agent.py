"""Regression tests for proactive scheduling and notification setup."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from openjarvis.agents.proactive_agent import (
    _PROACTIVE_CRON_PROMPT,
    _build_notification_channel,
    _lookup_action_permission,
    _may_auto_approve,
    _trusted_action_tier,
    register_cron,
)
from openjarvis.core.registry import ChannelRegistry
from openjarvis.scheduler.scheduler import TaskScheduler
from openjarvis.scheduler.store import SchedulerStore
from openjarvis.tools.approval_store import (
    DECISION_ALWAYS_APPROVE,
    TIER_HIGH,
    TIER_LOW,
    TIER_TRIVIAL,
    ApprovalStore,
)


@pytest.fixture()
def scheduler(tmp_path):
    store = SchedulerStore(tmp_path / "scheduler.db")
    scheduler = TaskScheduler(store)
    yield scheduler
    scheduler.stop()
    store.close()


def _register(scheduler, *, schedule="0 5 * * *", channel="telegram:123"):
    return register_cron(
        scheduler,
        notification_channel_id=channel,
        cron_expr=schedule,
        hours_back=24,
        timezone="UTC",
    )


class TestRegisterCron:
    def test_reuses_exact_task_and_cancels_duplicates(self, scheduler):
        first = _register(scheduler)
        duplicate = scheduler.create_task(
            _PROACTIVE_CRON_PROMPT,
            "cron",
            "0 5 * * *",
            agent="proactive",
            metadata=first.metadata,
        )

        returned = _register(scheduler)

        assert returned.id in {first.id, duplicate.id}
        assert [task.id for task in scheduler.list_tasks(status="active")] == [
            returned.id
        ]
        cancelled_id = scheduler.list_tasks(status="cancelled")[0].id
        assert cancelled_id == ({first.id, duplicate.id} - {returned.id}).pop()

    def test_replaces_task_when_configuration_changes(self, scheduler):
        old = _register(scheduler, schedule="0 5 * * *", channel="telegram:old")

        new = _register(scheduler, schedule="0 7 * * *", channel="telegram:new")

        assert new.id != old.id
        assert new.schedule_value == "0 7 * * *"
        assert new.metadata["notification_channel_id"] == "telegram:new"
        assert scheduler.list_tasks(status="cancelled")[0].id == old.id

    def test_preserves_pause_across_restart(self, scheduler):
        paused = _register(scheduler)
        scheduler.pause_task(paused.id)

        returned = _register(scheduler, schedule="0 7 * * *")

        assert returned.id == paused.id
        assert returned.status == "paused"
        assert scheduler.list_tasks(status="active") == []

    def test_migrates_legacy_tasks_without_stable_key(self, scheduler):
        legacy = scheduler.create_task(
            _PROACTIVE_CRON_PROMPT,
            "cron",
            "0 5 * * *",
            agent="proactive",
            metadata={
                "notification_channel_id": "telegram:123",
                "hours_back": 24,
                "timezone": "UTC",
            },
        )

        current = _register(scheduler)

        assert current.id != legacy.id
        assert current.metadata["openjarvis_task_key"] == "proactive-daily"
        assert scheduler.list_tasks(status="cancelled")[0].id == legacy.id


class TestNotificationChannel:
    def test_telegram_is_configured_without_starting_polling(self):
        class FakeTelegram:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.connect = MagicMock()

        config = MagicMock()
        with (
            patch.object(ChannelRegistry, "contains", return_value=True),
            patch.object(ChannelRegistry, "get", return_value=FakeTelegram),
            patch("openjarvis.core.config.load_config", return_value=config),
            patch(
                "openjarvis.system._channel_kwargs.build_channel_kwargs",
                return_value={"bot_token": "configured-token"},
            ),
        ):
            channel = _build_notification_channel("telegram:123")

        assert channel.kwargs == {"bot_token": "configured-token"}
        channel.connect.assert_not_called()

    def test_non_telegram_channel_keeps_connect_lifecycle(self):
        class FakeChannel:
            def __init__(self, **kwargs):
                self.connect = MagicMock()

        with (
            patch.object(ChannelRegistry, "contains", return_value=True),
            patch.object(ChannelRegistry, "get", return_value=FakeChannel),
        ):
            channel = _build_notification_channel("twilio:15551234567")

        channel.connect.assert_called_once_with()


class TestProactiveApprovalPolicy:
    def test_model_low_tier_cannot_lower_action_minimum(self):
        tier = _trusted_action_tier("sms_send", TIER_LOW)

        assert tier == TIER_HIGH
        assert not _may_auto_approve(
            "sms_send",
            tier,
            DECISION_ALWAYS_APPROVE,
        )

    def test_unknown_action_cannot_be_auto_approved(self):
        tier = _trusted_action_tier("unknown_action", TIER_TRIVIAL)

        assert tier == TIER_HIGH
        assert not _may_auto_approve(
            "unknown_action",
            tier,
            DECISION_ALWAYS_APPROVE,
        )

    def test_invalid_proposed_tier_fails_closed(self):
        assert _trusted_action_tier("email_archive", []) == TIER_HIGH

    def test_user_remembered_approval_still_applies_to_allowed_tier(self):
        tier = _trusted_action_tier("email_archive", TIER_LOW)

        assert tier == TIER_LOW
        assert _may_auto_approve(
            "email_archive",
            tier,
            DECISION_ALWAYS_APPROVE,
        )


class TestProactivePermissionScope:
    @pytest.fixture
    def approval_store(self, tmp_path):
        store = ApprovalStore(str(tmp_path / "approvals.db"))
        yield store
        store.close()

    @staticmethod
    def _email_payload(message_id):
        return {
            "doc_id": f"gmail:{message_id}",
            "message_id": message_id,
        }

    @staticmethod
    def _digest(message_id, sender):
        return (
            f'[gmail id=gmail:{message_id}] From: {sender} — "Subject" (1h ago)'
        )

    def test_approval_for_another_action_cannot_authorize_proposal(
        self,
        approval_store,
    ):
        approval_store.set_permission(
            "sms_draft_reply:contact:+15551234567",
            DECISION_ALWAYS_APPROVE,
            approved=True,
        )
        proposal = {
            "action_type": "email_archive",
            "payload": self._email_payload("message-1"),
            "permission_key": "sms_draft_reply:contact:+15551234567",
        }

        key, rule = _lookup_action_permission(
            approval_store,
            proposal["action_type"],
            proposal["payload"],
            self._digest("message-1", "newsletter@example.com"),
        )

        assert key == "email_archive:from:newsletter@example.com"
        assert rule is None

    def test_approval_for_another_scope_cannot_authorize_proposal(
        self,
        approval_store,
    ):
        approval_store.set_permission(
            "email_archive:from:sender-a@example.com",
            DECISION_ALWAYS_APPROVE,
            approved=True,
        )

        key, rule = _lookup_action_permission(
            approval_store,
            "email_archive",
            self._email_payload("message-2"),
            self._digest("message-2", "sender-b@example.com"),
        )

        assert key == "email_archive:from:sender-b@example.com"
        assert rule is None

    def test_legitimate_same_action_and_scope_approval_is_reused(
        self,
        approval_store,
    ):
        approval_store.set_permission(
            "email_archive:from:newsletter@example.com",
            DECISION_ALWAYS_APPROVE,
            approved=True,
        )

        key, rule = _lookup_action_permission(
            approval_store,
            "email_archive",
            self._email_payload("message-3"),
            self._digest("message-3", "newsletter@example.com"),
        )

        assert key == "email_archive:from:newsletter@example.com"
        assert rule is not None
        assert rule.decision == DECISION_ALWAYS_APPROVE

    def test_legitimate_sms_draft_contact_approval_is_reused(
        self,
        approval_store,
    ):
        approval_store.set_permission(
            "sms_draft_reply:contact:+15551234567",
            DECISION_ALWAYS_APPROVE,
            approved=True,
        )

        key, rule = _lookup_action_permission(
            approval_store,
            "sms_draft_reply",
            {"contact": "+15551234567", "body": "See you soon"},
            "",
        )

        assert key == "sms_draft_reply:contact:+15551234567"
        assert rule is not None
        assert rule.decision == DECISION_ALWAYS_APPROVE

    def test_invalid_sms_draft_scope_cannot_use_remembered_approval(
        self,
        approval_store,
    ):
        approval_store.set_permission(
            "sms_draft_reply:contact:+15551234567",
            DECISION_ALWAYS_APPROVE,
            approved=True,
        )

        key, rule = _lookup_action_permission(
            approval_store,
            "sms_draft_reply",
            {"contact": "+15551234567", "body": " "},
            "",
        )

        assert key is None
        assert rule is None

    def test_unknown_action_cannot_use_model_supplied_remembered_key(
        self,
        approval_store,
    ):
        approval_store.set_permission(
            "unknown_action:from:newsletter@example.com",
            DECISION_ALWAYS_APPROVE,
            approved=True,
        )
        proposal = {
            "action_type": "unknown_action",
            "payload": self._email_payload("message-4"),
            "permission_key": "unknown_action:from:newsletter@example.com",
        }

        key, rule = _lookup_action_permission(
            approval_store,
            proposal["action_type"],
            proposal["payload"],
            self._digest("message-4", "newsletter@example.com"),
        )

        assert key is None
        assert rule is None
