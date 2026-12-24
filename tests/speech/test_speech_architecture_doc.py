"""Guards for `docs/architecture/speech.md` (P3-2).

`src/openjarvis/speech/` had no architecture page at all, while it contains the
one subsystem that can (a) open a microphone and (b) route audio off the
machine. A page describing it is only useful if its claims stay true, so these
tests pin the parts that can rot silently: the registry contents, the config
keys, the state machine's legal edges, and the CLI surface.

Prose is deliberately not asserted.
"""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "architecture" / "speech.md"
SPEECH = REPO / "src" / "openjarvis" / "speech"


@pytest.fixture(scope="module")
def text() -> str:
    return DOC.read_text(encoding="utf-8")


def _registered_in_source(registry_name: str) -> dict[str, str]:
    """Map backend key -> module file that declares it.

    Read from source rather than a live registry: optional adapters vanish on a
    host without their dependency, and the autouse registry-clear fixture empties
    everything between tests. The decorator is the thing the doc is describing.
    """
    pattern = re.compile(
        rf'@(?:{registry_name})\.register\(\s*"([^"]+)"\s*\)'
    )
    found: dict[str, str] = {}
    for path in sorted(SPEECH.glob("*.py")):
        for match in pattern.finditer(path.read_text(encoding="utf-8")):
            found[match.group(1)] = path.name
    return found


class TestBackendInventory:
    def test_every_documented_stt_backend_exists(self, text: str) -> None:
        real = _registered_in_source("SpeechRegistry")
        assert real, "no @SpeechRegistry.register found in speech/"
        documented = set(re.findall(r"`(faster-whisper|openai|deepgram)`", text))
        # `openai` and `deepgram` also appear as prose elsewhere; the assertion
        # is one-directional on purpose: a documented backend MUST exist.
        unknown = documented - set(real)
        assert not unknown, (
            f"documented STT backends that are not registered: {unknown}"
        )

    def test_every_documented_tts_backend_exists(self, text: str) -> None:
        real = _registered_in_source("TTSRegistry")
        assert real, "no @TTSRegistry.register found in speech/"
        documented = set(
            re.findall(r"`(kokoro|openai_tts|cartesia|elevenlabs)`", text)
        )
        unknown = documented - set(real)
        assert not unknown, (
            f"documented TTS backends that are not registered: {unknown}"
        )

    def test_the_documented_discovery_order_matches_the_code(self, text: str) -> None:
        from openjarvis.speech._discovery import DISCOVERY_ORDER

        assert "DISCOVERY_ORDER" in text
        # The page shows the literal list; assert the literal, in order.
        block = re.search(r"DISCOVERY_ORDER = \[(.*?)\]", text, re.S)
        assert block, "the DISCOVERY_ORDER list is not shown in the page"
        documented = re.findall(r'"([^"]+)"', block.group(1))
        assert documented == list(DISCOVERY_ORDER)

    def test_the_documented_tts_order_matches_the_code(self, text: str) -> None:
        from openjarvis.speech._tts_discovery import TTS_BACKEND_ORDER

        documented = re.search(r"TTS_BACKEND_ORDER\b.*?\n", text)
        assert documented, "TTS_BACKEND_ORDER is not mentioned"
        paren = re.search(r"TTS_BACKEND_ORDER = \((.*?)\)", text, re.S)
        assert paren, "the TTS order tuple is not shown"
        shown = re.findall(r"'([^']+)'", paren.group(1))
        assert shown == list(TTS_BACKEND_ORDER)

    def test_default_voices_match(self, text: str) -> None:
        from openjarvis.speech._tts_discovery import BACKEND_DEFAULT_VOICE

        assert BACKEND_DEFAULT_VOICE["kokoro"] == "bm_george"
        assert BACKEND_DEFAULT_VOICE["openai_tts"] == "onyx"
        assert "bm_george" in text
        assert "onyx" in text


class TestFailClosedLocality:
    def test_the_documented_default_matches_the_class(self, text: str) -> None:
        from openjarvis.speech._stubs import SpeechBackend

        assert SpeechBackend.is_local is False
        assert "is_local: bool = False" in text
        assert "fail-closed" in text.lower() or "fails closed" in text.lower()

    def test_the_local_only_resolver_refuses_a_configured_cloud_backend(self) -> None:
        """The page says a configured cloud backend is not a candidate. Prove it."""
        from types import SimpleNamespace

        from openjarvis.core.registry import SpeechRegistry
        from openjarvis.speech import _discovery

        class Cloud:
            backend_id = "openai"
            is_local = False

            def __init__(self, **_kwargs: object) -> None:
                pass

            def health(self) -> bool:
                return True

        class Local:
            backend_id = "faster-whisper"
            is_local = True

            def __init__(self, **_kwargs: object) -> None:
                pass

            def health(self) -> bool:
                return True

        # "openai" is both the configured backend and a member of
        # DISCOVERY_ORDER; it must still be skipped in favour of a local one.
        SpeechRegistry.register_value("openai", Cloud)
        SpeechRegistry.register_value("faster-whisper", Local)
        cfg = SimpleNamespace(
            speech=SimpleNamespace(
                backend="openai",
                model="base",
                device="cpu",
                compute_type="float16",
                beam_size=1,
            )
        )

        chosen = _discovery.get_local_speech_backend(cfg)
        assert isinstance(chosen, Local), (
            "a cloud backend was returned by a local-only ask"
        )

    def test_the_local_only_resolver_returns_none_with_no_local_backend(self) -> None:
        from types import SimpleNamespace

        from openjarvis.core.registry import SpeechRegistry
        from openjarvis.speech import _discovery

        class Cloud:
            backend_id = "openai"
            is_local = False

            def __init__(self, **_kwargs: object) -> None:
                pass

            def health(self) -> bool:
                return True

        SpeechRegistry.register_value("openai", Cloud)
        cfg = SimpleNamespace(speech=SimpleNamespace(backend="openai", model="base"))

        assert _discovery.get_local_speech_backend(cfg) is None


class TestFrameSpec:
    def test_the_documented_frame_format_matches(self, text: str) -> None:
        from openjarvis.speech._wake_word import FrameSpec

        spec = FrameSpec()
        assert (spec.sample_rate, spec.channels, spec.dtype) == (16000, 1, "int16")
        assert "16000" in text and "int16" in text

    def test_the_documented_openwakeword_frame_matches(self, text: str) -> None:
        from openjarvis.speech._openwakeword import (
            OPENWAKEWORD_FRAME_BYTES,
            OPENWAKEWORD_FRAME_SAMPLES,
        )

        assert OPENWAKEWORD_FRAME_SAMPLES == 1280
        assert OPENWAKEWORD_FRAME_BYTES == 2560
        assert "1280" in text and "2560" in text


class TestStateMachine:
    """The mermaid diagram must be exactly `ALLOWED_TRANSITIONS`."""

    @staticmethod
    def _diagram_edges(text: str) -> set[tuple[str, str]]:
        block = re.search(
            r"stateDiagram-v2\n(.*?)```", text, re.S
        )
        assert block, "no stateDiagram-v2 block in the page"
        edges = set()
        for line in block.group(1).splitlines():
            match = re.match(r"\s*([a-z]+) --> ([a-z]+)\s*$", line)
            if match:
                edges.add((match.group(1), match.group(2)))
        return edges

    def test_the_diagram_equals_the_transition_table(self, text: str) -> None:
        from openjarvis.speech._voice_session import ALLOWED_TRANSITIONS

        documented = self._diagram_edges(text)
        real = {
            (state.value, target.value)
            for state, targets in ALLOWED_TRANSITIONS.items()
            for target in targets
        }
        assert documented, "the diagram has no edges"
        assert documented == real, (
            "documented edges differ from ALLOWED_TRANSITIONS; "
            f"only in doc: {sorted(documented - real)}, "
            f"only in code: {sorted(real - documented)}"
        )

    def test_every_state_is_named(self, text: str) -> None:
        from openjarvis.speech._voice_session import WakeState

        named = set(re.findall(r"`([a-z]+)`", text))
        missing = [s.value for s in WakeState if s.value not in named]
        assert not missing, f"states never named in the page: {missing}"

    def test_the_single_capture_entry_point_claim(self) -> None:
        """The page says only `armed` may enter `capturing`."""
        from openjarvis.speech._voice_session import ALLOWED_TRANSITIONS, WakeState

        entrants = [
            state.value
            for state, targets in ALLOWED_TRANSITIONS.items()
            if WakeState.CAPTURING in targets
        ]
        assert entrants == ["armed"]

    def test_the_empty_transcript_shortcut_exists(self) -> None:
        from openjarvis.speech._voice_session import ALLOWED_TRANSITIONS, WakeState

        assert WakeState.COOLDOWN in ALLOWED_TRANSITIONS[WakeState.PROCESSING]


class TestConfig:
    TOML_BLOCK_RE = re.compile(r"```toml\n(.*?)```", re.DOTALL)

    def _speech_block(self, text: str) -> str:
        for block in self.TOML_BLOCK_RE.findall(text):
            if block.lstrip().startswith("[speech]"):
                return block
        raise AssertionError("no [speech] toml block in the page")

    def test_every_documented_key_is_a_real_field(self, text: str) -> None:
        from openjarvis.core.config import SpeechConfig

        known = {f.name for f in fields(SpeechConfig)}
        block = self._speech_block(text)
        keys = {
            line.split("=", 1)[0].strip()
            for line in block.splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        }
        assert keys
        unknown = sorted(keys - known)
        assert not unknown, (
            f"{unknown} are documented under [speech] but are not SpeechConfig "
            "fields, so the example cannot be copied into config.toml"
        )

    def test_the_silence_threshold_default_matches(self, text: str) -> None:
        from openjarvis.core.config import SpeechConfig

        assert SpeechConfig().silence_threshold == 500
        assert re.search(r"silence_threshold = 500", text)

    def test_the_documented_loop_defaults_match(self, text: str) -> None:
        from openjarvis.speech._assistant_loop import (
            DEFAULT_CONFIRMATION,
            DEFAULT_SPOKEN_BUDGET,
        )

        assert DEFAULT_CONFIRMATION == "Yes?"
        assert DEFAULT_SPOKEN_BUDGET == 480
        assert f'DEFAULT_CONFIRMATION = "{DEFAULT_CONFIRMATION}"' in text
        assert f"DEFAULT_SPOKEN_BUDGET = {DEFAULT_SPOKEN_BUDGET}" in text

    def test_the_documented_local_engine_set_matches(self, text: str) -> None:
        from openjarvis.speech._assistant_loop import LocalResponder

        expected = frozenset({"ollama", "llamacpp", "llama.cpp", "mlx", "vllm"})
        assert LocalResponder.LOCAL_ENGINES == expected
        for name in sorted(expected):
            assert f'"{name}"' in text, f"{name} missing from the documented set"

    def test_the_supervisor_defaults_match(self, text: str) -> None:
        from openjarvis.speech._wake_supervisor import SupervisorConfig

        cfg = SupervisorConfig()
        assert cfg.max_attempts_per_turn == 2
        assert cfg.max_consecutive_failures == 3
        assert cfg.base_backoff_seconds == 0.25
        for value in ("max_attempts_per_turn=2", "max_consecutive_failures=3"):
            assert value in text.replace(" ", "")

    def test_the_half_duplex_tail_default_matches(self, text: str) -> None:
        from openjarvis.speech._voice_pipeline import HalfDuplexController

        assert HalfDuplexController().tail_seconds == 0.35
        assert "0.35" in text

    def test_the_silence_gate_is_not_described_as_a_model_vad(self, text: str) -> None:
        assert "not** a model VAD" in text or "not a model VAD" in text

    def test_the_page_does_not_claim_echo_cancellation(self, text: str) -> None:
        """It must explicitly deny AEC, not merely omit the word."""
        assert "not echo cancellation" in text.lower()
        assert "None of this is AEC" in text or "does not subtract" in text


class TestCliSurface:
    def test_every_documented_wake_command_exists(self, text: str) -> None:
        from click.testing import CliRunner

        from openjarvis.cli.wake_cmd import wake

        names = set(wake.commands)
        documented = set(re.findall(r"jarvis wake ([a-z]+)", text))
        assert documented
        unknown = sorted(documented - names)
        assert not unknown, f"documented but not registered: {unknown}"
        for name in sorted(names):
            result = CliRunner().invoke(wake, [name, "--help"])
            assert result.exit_code == 0, (name, result.output)

    def test_chat_voice_flag_is_documented_and_real(self, text: str) -> None:
        from openjarvis.cli.chat_cmd import chat

        assert "jarvis chat --voice" in text
        assert any("--voice" in opt.opts for opt in chat.params)

    def test_the_page_states_nothing_listens_by_default(self, text: str) -> None:
        assert "nothing listens unless" in text.lower()


class TestMkdocs:
    def test_both_new_pages_are_in_the_nav(self) -> None:
        nav = (REPO / "mkdocs.yml").read_text(encoding="utf-8")
        assert "architecture/speech.md" in nav
        assert "architecture/connectors.md" in nav
