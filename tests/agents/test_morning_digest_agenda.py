"""Tests for the morning digest's language and daily agenda sections."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from openjarvis.agents.morning_digest import MorningDigestAgent, _collect_agenda
from openjarvis.core.types import ToolResult
from openjarvis.scheduler.store import SchedulerStore
from openjarvis.tools import reminder_tools


def _isolate_db(tmp_path, monkeypatch):
    path = tmp_path / "scheduler.db"
    monkeypatch.setattr(reminder_tools, "_scheduler_db_path", lambda: str(path))
    return path


def _task(task_id, prompt, next_run, metadata, status="active"):
    return {
        "id": task_id,
        "prompt": prompt,
        "schedule_type": "once",
        "schedule_value": next_run,
        "status": status,
        "next_run": next_run,
        "metadata": metadata,
    }


def test_collect_agenda_lists_todays_reminders_and_alarms(tmp_path, monkeypatch):
    db = _isolate_db(tmp_path, monkeypatch)
    store = SchedulerStore(str(db))
    try:
        store.save_task(
            _task(
                "r1",
                "Call dentist",
                "2026-12-25T07:30:00+00:00",
                {"kind": "reminder"},
            )
        )
        store.save_task(
            _task(
                "a1",
                "Wake up",
                "2026-12-25T08:00:00+00:00",
                {"kind": "alarm", "daily": True},
            )
        )
        store.save_task(
            _task(
                "t1",
                "Tomorrow task",
                "2026-12-26T07:30:00+00:00",
                {"kind": "reminder"},
            )
        )
        store.save_task(
            _task(
                "x1",
                "Ordinary scheduled prompt",
                "2026-12-25T09:00:00+00:00",
                {},
            )
        )
        store.save_task(
            _task(
                "c1",
                "Cancelled alarm",
                "2026-12-25T09:00:00+00:00",
                {"kind": "alarm"},
                status="cancelled",
            )
        )
    finally:
        store.close()

    now = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)
    text = _collect_agenda("UTC", now=now)

    assert "- 07:30 Reminder: Call dentist" in text
    assert "- 08:00 Alarm: Wake up" in text
    assert text.index("Call dentist") < text.index("Wake up")
    assert "Tomorrow task" not in text
    assert "Ordinary scheduled prompt" not in text
    assert "Cancelled alarm" not in text


def test_collect_agenda_with_nothing_today(tmp_path, monkeypatch):
    _isolate_db(tmp_path, monkeypatch)
    now = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)
    assert "No reminders or alarms" in _collect_agenda("UTC", now=now)


def test_collect_agenda_respects_timezone(tmp_path, monkeypatch):
    db = _isolate_db(tmp_path, monkeypatch)
    store = SchedulerStore(str(db))
    try:
        # 20:30 UTC on the 25th is 01:30 on the 26th in Tashkent (UTC+5).
        store.save_task(
            _task(
                "a1",
                "Late alarm",
                "2026-12-25T20:30:00+00:00",
                {"kind": "alarm"},
            )
        )
    finally:
        store.close()

    now = datetime(2026, 12, 26, 0, 0, tzinfo=timezone.utc)  # 05:00 Tashkent
    text = _collect_agenda("Asia/Tashkent", now=now)
    assert "01:30 Alarm: Late alarm" in text


def _agent(tmp_path, engine, **kwargs):
    return MorningDigestAgent(
        engine,
        "test-model",
        tools=[],
        digest_store_path=str(tmp_path / "digest.db"),
        **kwargs,
    )


def test_agenda_section_reaches_the_model(tmp_path, monkeypatch):
    db = _isolate_db(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc).replace(
        hour=12, minute=0, second=0, microsecond=0
    )
    store = SchedulerStore(str(db))
    try:
        store.save_task(
            _task(
                "r1",
                "Call dentist",
                now.isoformat(),
                {"kind": "reminder"},
            )
        )
    finally:
        store.close()

    engine = MagicMock()
    engine.generate.return_value = {"content": "Bugun tish shifokoriga qo'ng'iroq qiling."}
    collect = ToolResult(
        tool_name="digest_collect", content="", success=True, metadata={}
    )
    tts = ToolResult(
        tool_name="text_to_speech",
        content=str(tmp_path / "d.mp3"),
        success=True,
        metadata={"audio_path": str(tmp_path / "d.mp3")},
    )
    agent = _agent(
        tmp_path,
        engine,
        persona="jarvis",
        sections=["agenda"],
        section_sources={"agenda": []},
        timezone="UTC",
        language="uz",
        honorific="janob",
    )
    with patch.object(agent._executor, "execute", side_effect=[collect, tts]):
        result = agent.run("Generate morning digest")

    assert "tish shifokori" in result.content
    messages = engine.generate.call_args.args[0]
    system_prompt = messages[0].text
    user_prompt = messages[1].text
    assert "Uzbek" in system_prompt
    assert "AGENDA" in system_prompt
    assert "<agenda>" in user_prompt
    assert "Call dentist" in user_prompt


def test_language_block_is_omitted_when_unset(tmp_path):
    engine = MagicMock()
    engine.generate.return_value = {"content": "briefing"}
    agent = _agent(
        tmp_path,
        engine,
        persona="jarvis",
        sections=["world"],
        section_sources={"world": []},
        timezone="UTC",
    )
    prompt = agent._build_system_prompt()
    assert "Write the ENTIRE briefing" not in prompt


def test_agenda_block_is_omitted_when_section_not_configured(tmp_path, monkeypatch):
    db = _isolate_db(tmp_path, monkeypatch)
    store = SchedulerStore(str(db))
    try:
        store.save_task(
            _task(
                "r1",
                "Hidden reminder",
                datetime.now(timezone.utc).isoformat(),
                {"kind": "reminder"},
            )
        )
    finally:
        store.close()

    engine = MagicMock()
    engine.generate.return_value = {"content": "briefing"}
    collect = ToolResult(tool_name="digest_collect", content="data", success=True)
    tts = ToolResult(
        tool_name="text_to_speech", content="", success=True, metadata={}
    )
    agent = _agent(
        tmp_path,
        engine,
        persona="jarvis",
        sections=["world"],
        section_sources={"world": []},
        timezone="UTC",
    )
    with patch.object(agent._executor, "execute", side_effect=[collect, tts]):
        agent.run("Generate morning digest")

    user_prompt = engine.generate.call_args.args[0][1].text
    assert "<agenda>" not in user_prompt
    assert "Hidden reminder" not in user_prompt


def _sdk_digest_kwargs(monkeypatch, digest_language, speech_language):
    """Run the digest through the SDK and capture the agent kwargs it got."""
    from openjarvis.agents._stubs import AgentResult
    from openjarvis.core.config import JarvisConfig
    from openjarvis.core.registry import AgentRegistry
    from openjarvis.sdk import Jarvis

    captured = {}

    class _CaptureDigest:
        agent_id = "morning_digest"

        def __init__(self, engine, model, **kwargs):
            captured.update(kwargs)

        def run(self, input, context=None, **kwargs):
            return AgentResult(content="ok", turns=1)

    AgentRegistry.register_value("morning_digest", _CaptureDigest)
    cfg = JarvisConfig()
    cfg.digest.language = digest_language
    cfg.speech.language = speech_language
    cfg.agent.context_from_memory = False
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    engine.generate.return_value = {"content": "ok", "usage": {}}

    with patch("openjarvis.sdk.resolve_engine", return_value=("mock", engine)):
        j = Jarvis(config=cfg, model="test-model")
        try:
            j.ask("Generate my morning digest", agent="morning_digest")
        finally:
            j.close()
    return captured


def test_sdk_digest_passes_configured_language(monkeypatch):
    captured = _sdk_digest_kwargs(monkeypatch, "uz", "en")
    assert captured["language"] == "uz"


def test_sdk_digest_language_falls_back_to_speech_language(monkeypatch):
    captured = _sdk_digest_kwargs(monkeypatch, "", "uz")
    assert captured["language"] == "uz"


def test_sdk_digest_language_is_empty_when_neither_is_set(monkeypatch):
    captured = _sdk_digest_kwargs(monkeypatch, "", "")
    assert captured["language"] == ""
