"""Morning Digest Agent — synthesizes a daily briefing from multiple sources.

Thin orchestrator that delegates to digest_collect (data fetching),
the LLM (narrative synthesis), and text_to_speech (audio generation).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional

from openjarvis.agents._stubs import AgentContext, AgentResult, ToolUsingAgent
from openjarvis.agents.digest_evaluator import DigestEvaluator, fallback_briefing
from openjarvis.agents.digest_store import DigestArtifact, DigestStore
from openjarvis.core.paths import get_config_dir
from openjarvis.core.registry import AgentRegistry
from openjarvis.core.types import Message, Role, ToolCall

_SECTION_PROMPTS = {
    "agenda": "AGENDA — List today's reminders and alarms with their times.",
    "messages": "MESSAGES — Prioritize provided messages or tasks needing action.",
    "calendar": "CALENDAR — Cover only provided upcoming events.",
    "health": "HEALTH — Describe only supported trends; omit raw measurements.",
    "world": "WORLD — Summarize only provided world items.",
    "music": "MUSIC — Summarize only provided listening information.",
}

_LANGUAGE_NAMES = {
    "uz": "Uzbek (Latin script)",
    "en": "English",
    "ru": "Russian",
    "tr": "Turkish",
    "ar": "Arabic",
    "fa": "Persian",
    "kk": "Kazakh",
    "ky": "Kyrgyz",
    "tg": "Tajik",
}

_AGENDA_KINDS = {"reminder": "Reminder", "alarm": "Alarm"}


def _collect_agenda(timezone_name: str, *, now: Optional[datetime] = None) -> str:
    """Format today's pending reminders and alarms from the scheduler store."""
    try:
        from openjarvis.prompt.time_context import resolve_timezone
        from openjarvis.scheduler.store import SchedulerStore
        from openjarvis.tools.reminder_tools import _scheduler_db_path

        _name, zone = resolve_timezone(timezone_name)
        local_now = now or datetime.now(zone)
        if local_now.tzinfo is None:
            local_now = local_now.replace(tzinfo=zone)
        local_now = local_now.astimezone(zone)
        store = SchedulerStore(_scheduler_db_path())
        try:
            rows = store.list_tasks()
        finally:
            store.close()
    except Exception:  # noqa: BLE001 - agenda must never break the digest
        return "Agenda is unavailable (the scheduler store could not be read)."

    entries = []
    for row in rows:
        meta = row.get("metadata") or {}
        kind = str(meta.get("kind") or "")
        if kind not in _AGENDA_KINDS:
            continue
        if row.get("status") not in ("active", "paused"):
            continue
        raw_when = str(row.get("next_run") or row.get("schedule_value") or "")
        try:
            due = datetime.fromisoformat(raw_when.replace("Z", "+00:00"))
        except ValueError:
            continue
        if due.tzinfo is None:
            due = due.replace(tzinfo=zone)
        due_local = due.astimezone(zone)
        if due_local.date() != local_now.date():
            continue
        label = _AGENDA_KINDS[kind]
        entries.append(
            (
                due_local,
                f"- {due_local.strftime('%H:%M')} {label}: {row.get('prompt', '')}",
            )
        )
    entries.sort(key=lambda item: item[0])
    if not entries:
        return "No reminders or alarms scheduled for today."
    return "\n".join(text for _, text in entries)


def _load_persona(persona_name: str) -> str:
    """Load a persona prompt file by name."""
    search_paths = [
        Path("configs/openjarvis/prompts/personas") / f"{persona_name}.md",
        get_config_dir() / "prompts" / "personas" / f"{persona_name}.md",
    ]
    for p in search_paths:
        if p.exists():
            return p.read_text(encoding="utf-8")
    return ""


@AgentRegistry.register("morning_digest")
class MorningDigestAgent(ToolUsingAgent):
    """Pre-compute a daily digest from configured data sources."""

    agent_id = "morning_digest"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Extract digest-specific kwargs before passing to parent
        self._persona = kwargs.pop("persona", "jarvis")
        self._sections = kwargs.pop(
            "sections", ["messages", "calendar", "health", "world"]
        )
        self._section_sources = kwargs.pop("section_sources", {})
        self._timezone = kwargs.pop("timezone", "America/Los_Angeles")
        self._voice_id = kwargs.pop("voice_id", "")
        self._voice_speed = kwargs.pop("voice_speed", 1.0)
        self._tts_backend = kwargs.pop("tts_backend", "cartesia")
        self._digest_store_path = kwargs.pop("digest_store_path", "")
        self._honorific = kwargs.pop("honorific", "sir")
        self._language = kwargs.pop("language", "")
        super().__init__(*args, **kwargs)
        # Digests must stay close to collected facts; small local models drift
        # into invention at higher sampling temperatures.
        try:
            if float(self._temperature) > 0.3:
                self._temperature = 0.3
        except (TypeError, ValueError):
            pass

    def _build_system_prompt(self) -> str:
        """Assemble the system prompt from persona + briefing structure."""
        persona_text = _load_persona(self._persona)
        now = datetime.now()
        honorific = getattr(self, "_honorific", "sir")
        sections = dict.fromkeys(
            str(section).strip().casefold()
            for section in self._sections
            if str(section).strip()
        )
        section_block = "\n".join(
            f"- {_SECTION_PROMPTS.get(section, section.upper())}"
            for section in sections
        )
        language = str(getattr(self, "_language", "") or "").strip()
        language_block = ""
        if language:
            language_label = _LANGUAGE_NAMES.get(language.casefold(), language)
            language_block = (
                f"Write the ENTIRE briefing in {language_label}, including the "
                "opening and every section, regardless of the language of the "
                "collected data. Use natural, grammatically correct text in "
                "that language.\n\n"
            )

        return (
            f"{persona_text}\n\n"
            f"Today is {now.strftime('%A, %B %d, %Y')}. "
            f"The time is {now.strftime('%I:%M %p')} in {self._timezone}.\n"
            f"The user's preferred honorific is: {honorific}\n\n"
            "You receive structured data from the user's connected services. "
            "The data has ALREADY been collected — it appears in the user "
            "message. You do NOT fetch anything yourself.\n\n"
            f"{language_block}"
            "Produce a concise spoken briefing in decreasing order of importance. "
            "Cover only the configured sections below and only when the collected "
            "data supports them. Silently omit absent data and sources.\n\n"
            f"CONFIGURED SECTIONS:\n{section_block or '- None'}\n\n"
            "Open briefly with the honorific and end after the last supported item. "
            "Do not add conversational offers or personal asides.\n\n"
            "ABSOLUTE RULES (violations are unacceptable):\n"
            "- ONLY facts from the data. Zero hallucination.\n"
            "- NEVER mention disconnected or unavailable sources.\n"
            "- NEVER invent personal context or claim, offer, or suggest actions.\n"
            "- Acknowledge every source that returned data, even briefly.\n"
            "- No markdown, emojis, bullets, or headers.\n"
            "- STRICT LIMIT: 200 words. Be concise."
        )

    def _resolve_sources(self) -> List[str]:
        """Get the list of connector IDs to query."""
        default_source_map = {
            "messages": [
                "gmail",
                "slack",
                "google_tasks",
                "imessage",
                "github_notifications",
            ],
            "calendar": ["gcalendar"],
            "health": ["oura", "apple_health"],
            "world": ["weather", "hackernews", "news_rss"],
            "music": ["spotify", "apple_music"],
        }
        sources = set()
        for section in self._sections:
            section_sources = self._section_sources.get(
                section, default_source_map.get(section, [])
            )
            sources.update(section_sources)
        return list(sources)

    def run(
        self,
        input: str,
        context: Optional[AgentContext] = None,
        **kwargs: Any,
    ) -> AgentResult:
        self._emit_turn_start(input)

        # Step 1: Collect data from connectors
        sources = self._resolve_sources()
        collect_call = ToolCall(
            id="digest-collect-1",
            name="digest_collect",
            arguments=json.dumps({"sources": sources, "hours_back": 24}),
        )
        collect_result = self._executor.execute(collect_call)
        collected_data = collect_result.content

        # Step 2: Synthesize narrative via LLM
        system_prompt = self._build_system_prompt()
        normalized_sections = {
            str(section).strip().casefold()
            for section in self._sections
            if str(section).strip()
        }
        agenda_block = ""
        agenda_text = ""
        if "agenda" in normalized_sections:
            agenda_text = _collect_agenda(self._timezone)
            agenda_block = f"<agenda>\n{agenda_text}\n</agenda>\n\n"
        evidence_text = "\n".join(
            part for part in (collected_data, agenda_text) if part
        )
        # Only connector data is checked for grounding; agenda items come from
        # the scheduler store (already local, often translated by the model).
        has_evidence = bool(collected_data.strip())
        messages = [
            Message(role=Role.SYSTEM, content=system_prompt),
            Message(
                role=Role.USER,
                content=(
                    agenda_block
                    + "The following collected data is the only factual evidence for "
                    f"the briefing:\n\n<collected_data>\n{collected_data}\n"
                    "</collected_data>\n\nUse configured sections only. Omit missing "
                    "data and sources. Do not add personal context or activities. "
                    "Use the honorific no more than three times and keep the "
                    "briefing under 200 words."
                ),
            ),
        ]

        result = self._generate(messages)
        narrative = self._strip_think_tags(result.get("content", ""))

        # Step 2b: Evaluate grounding and optionally regenerate
        evaluator = DigestEvaluator(self._engine, self._model)
        if has_evidence:
            quality_score, evaluator_feedback = evaluator.evaluate(
                evidence_text, narrative
            )

            if quality_score < 7.0 and evaluator_feedback:
                # Regenerate once with the evaluator's feedback
                messages.append(
                    Message(
                        role=Role.USER,
                        content=(
                            f"Your briefing scored {quality_score:.1f}/10. "
                            f"Feedback: {evaluator_feedback}\n"
                            "Please revise the briefing addressing this feedback."
                        ),
                    )
                )
                result = self._generate(messages)
                narrative = self._strip_think_tags(result.get("content", ""))
                quality_score, evaluator_feedback = evaluator.evaluate(
                    evidence_text, narrative
                )
        else:
            # Nothing was collected; the legacy behavior of keeping any
            # content the model produced still applies.
            quality_score, evaluator_feedback = 10.0, ""

        # If the model still cannot stay grounded, deliver facts directly.
        if has_evidence and quality_score < 4.0:
            narrative = fallback_briefing(
                collected_data,
                honorific=self._honorific,
                language=self._language,
                agenda_text=agenda_text,
            )
            evaluator_feedback = evaluator_feedback or (
                "Model output failed the grounding check; used factual fallback."
            )

        # Step 3: Generate audio via TTS
        # Strip any markdown that slipped through (##, *, -, etc.)
        import re

        tts_text = re.sub(r"^#{1,6}\s+", "", narrative, flags=re.MULTILINE)
        tts_text = re.sub(r"^\s*[-*•]\s+", "", tts_text, flags=re.MULTILINE)
        tts_text = re.sub(r"\*{1,2}([^*]+)\*{1,2}", r"\1", tts_text)
        tts_text = tts_text.strip()

        output_dir = str(get_config_dir() / "digests")
        tts_call = ToolCall(
            id="digest-tts-1",
            name="text_to_speech",
            arguments=json.dumps(
                {
                    "text": tts_text,
                    "voice_id": self._voice_id,
                    "backend": self._tts_backend,
                    "speed": self._voice_speed,
                    "output_dir": output_dir,
                }
            ),
        )
        tts_result = self._executor.execute(tts_call)
        audio_path = (
            tts_result.metadata.get("audio_path", "") if tts_result.success else ""
        )

        # Step 4: Store the artifact
        artifact = DigestArtifact(
            text=narrative,
            audio_path=Path(audio_path) if audio_path else Path(""),
            sections={},
            sources_used=sources,
            generated_at=datetime.now(),
            model_used=self._model,
            voice_used=self._voice_id,
            quality_score=quality_score,
            evaluator_feedback=evaluator_feedback,
        )

        store = DigestStore(db_path=self._digest_store_path)
        store.save(artifact)
        store.close()

        self._emit_turn_end(turns=1)
        return AgentResult(
            content=narrative,
            tool_results=[collect_result, tts_result],
            turns=1,
            metadata={
                "audio_path": audio_path,
                "sources_used": sources,
            },
        )
