"""Tests for the short-utterance TTS cache.

The wake confirmation is synthesised on every wake and never changes. On this
host that measured ~0.53 s per wake, all of it before the microphone opens.
Caching it is only safe because the key includes the *text*, so a cache hit can
never return audio for different words.
"""

from __future__ import annotations

import pytest

from openjarvis.speech._voice_pipeline import (
    VoicePipelineTts,
    _ShortUtteranceCache,
)


class CountingBackend:
    backend_id = "fake"

    def __init__(self, fail=False):
        self.texts: list[str] = []
        self.fail = fail

    def synthesize(self, text, **kwargs):
        self.texts.append(text)
        if self.fail:
            raise RuntimeError("backend down")

        class _R:
            audio = b"RIFF" + text.encode()

        return _R()


def _shim(backend=None, **kwargs):
    backend = backend or CountingBackend()
    played: list[bytes] = []
    shim = VoicePipelineTts(
        backend, player=played.append, voice_id="voice-a", speed=1.0, **kwargs
    )
    return shim, backend, played


# ---------------------------------------------------------------------------
# What is cacheable
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("phrase", ["Yes?", "Done.", "Sorry?", "Okay.", "Yes"])
def test_short_fixed_phrases_are_cacheable(phrase):
    assert _ShortUtteranceCache().is_cacheable(
        phrase, voice_id="v", speed=1.0
    )


@pytest.mark.parametrize(
    "text",
    [
        "The capital of France is Paris and it is famous for its museums.",
        "Paris is the capital of France.",
        "There are three main reasons this approach works well in practice.",
        "",
        "   ",
    ],
)
def test_long_or_empty_text_is_refused(text):
    """The length guard stops a misuse from pinning a genuine answer."""
    assert not _ShortUtteranceCache().is_cacheable(
        text, voice_id="v", speed=1.0
    )


def test_speak_never_caches_even_a_short_reply():
    """The plain path must stay uncached: a reply depends on the question.

    Regression guard for a real trap: "What time is it?" is short enough to slip
    past a length heuristic, and caching its *answer* would repeat a stale clock
    reading forever.
    """
    shim, backend, _ = _shim()

    shim.speak("It is four.")
    shim.speak("It is four.")

    assert backend.texts == ["It is four.", "It is four."]
    assert shim._cache.get("It is four.", voice_id="voice-a", speed=1.0) is None


def test_speak_fixed_is_what_opt_in_to_caching():
    shim, backend, played = _shim()

    shim.speak_fixed("Yes?")
    shim.speak_fixed("Yes?")

    assert backend.texts == ["Yes?"]
    assert len(played) == 2


# ---------------------------------------------------------------------------
# Cache behaviour
# ---------------------------------------------------------------------------


def test_a_cached_phrase_is_synthesized_only_once():
    shim, backend, played = _shim()

    shim.speak_fixed("Yes?")
    shim.speak_fixed("Yes?")
    shim.speak_fixed("Yes?")

    assert backend.texts == ["Yes?"], backend.texts
    assert len(played) == 3, "cached audio must still be played every time"


def test_a_cache_hit_plays_the_same_audio():
    shim, backend, played = _shim()

    shim.speak_fixed("Yes?")
    shim.speak_fixed("Yes?")

    assert played[0] == played[1]
    assert played[0].startswith(b"RIFF")


def test_a_different_voice_does_not_reuse_the_audio():
    """The voice changes the audio, so it is part of the cache key."""
    backend = CountingBackend()
    a = VoicePipelineTts(backend, player=lambda x: None, voice_id="voice-a")
    b = VoicePipelineTts(backend, player=lambda x: None, voice_id="voice-b")

    a.speak_fixed("Yes?")
    b.speak_fixed("Yes?")

    assert backend.texts == ["Yes?", "Yes?"]
    assert b._cache.get("Yes?", voice_id="voice-a", speed=None) is None


def test_a_different_speed_does_not_reuse_the_audio():
    backend = CountingBackend()
    a = VoicePipelineTts(backend, player=lambda x: None, voice_id="v", speed=1.0)
    b = VoicePipelineTts(backend, player=lambda x: None, voice_id="v", speed=1.5)

    a.speak_fixed("Yes?")
    b.speak_fixed("Yes?")

    assert len(backend.texts) == 2


def test_the_cache_is_bounded():
    cache = _ShortUtteranceCache()
    for i in range(_ShortUtteranceCache.MAX_ENTRIES + 10):
        cache.put(
            f"p{i}", type("E", (), {"audio": b"", "backend_id": "x",
                                    "used_fallback": False})(),
            voice_id="v", speed=1.0,
        )

    assert len(cache._entries) == _ShortUtteranceCache.MAX_ENTRIES


def test_the_cache_can_be_disabled():
    shim, backend, _ = _shim(cache_short_utterances=False)

    shim.speak_fixed("Yes?")
    shim.speak_fixed("Yes?")

    assert shim._cache is None
    assert backend.texts == ["Yes?", "Yes?"]


def test_a_backend_failure_is_not_cached():
    """A failed synthesis has no audio; caching it would permanently silence it."""
    failing = CountingBackend(fail=True)
    shim, _, played = _shim(failing)

    with pytest.raises(RuntimeError):
        shim.speak_fixed("Yes?")

    assert shim._cache.get("Yes?", voice_id="voice-a", speed=1.0) is None
    assert played == []


def test_last_backend_id_survives_a_cache_hit():
    shim, backend, _ = _shim()
    shim.speak_fixed("Yes?")
    first = shim.last_backend_id
    shim.last_backend_id = None

    shim.speak_fixed("Yes?")

    assert shim.last_backend_id == first == "fake"


def test_used_fallback_survives_a_cache_hit():
    failing = CountingBackend(fail=True)
    working = CountingBackend()
    shim, _, _ = _shim(failing, fallback_backends=[working])

    shim.speak_fixed("Yes?")
    assert shim.used_fallback is True

    shim.used_fallback = False
    shim.speak_fixed("Yes?")

    assert shim.used_fallback is True, "a cached fallback must report as fallback"


def test_whitespace_variants_share_a_cache_entry():
    """The phrase is the same even if the caller padded it."""
    shim, backend, _ = _shim()

    shim.speak_fixed("Yes?")
    shim.speak_fixed("  Yes?  ")

    assert backend.texts == ["Yes?"]


def test_a_long_reply_is_never_served_from_cache():
    shim, backend, _ = _shim()
    first = "The capital of France is Paris, which is famous for its museums."
    second = "The capital of France is Paris, which is famous for its food."

    shim.speak(first)
    shim.speak(second)

    assert backend.texts == [first, second]
