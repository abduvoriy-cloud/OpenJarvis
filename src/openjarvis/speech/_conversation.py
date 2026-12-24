"""Conversation-layer policy: acknowledgement variety, exit phrases, bounded window.

Three small, independent policies live here rather than in
:mod:`openjarvis.speech._assistant_loop`, because each one is a *rule* with an
exact answer that can be tested without a microphone, a model, or a state
machine:

1. **Which acknowledgement to speak** (:class:`AcknowledgementPicker`).
   "Yes?" on every wake is the single most robotic thing the assistant does.
   The picker converges on the same phrase never repeating twice in a row, and
   accepts an injected RNG/chooser so a test gets a fixed sequence.

2. **What ends a conversation** (:func:`is_conversation_exit`).
   "Goodbye" must return to wake standby, not terminate voice mode. "Stop"
   must keep terminating it. Those are different user intentions, so they are
   different predicates: this module owns the first, the loop keeps the second.

3. **How long a conversation may run** (:class:`ConversationWindow`).
   A conversation without limits is an open microphone with no way back to
   standby, so the window is bounded twice over: by answered turns and by
   consecutive silent turns. ``0`` in either limit is a hard stop, never
   "unlimited" -- an unbounded default is exactly the infinite listening loop
   this exists to prevent.

Nothing here imports the loop, the session manager, or any audio/ML library.
That keeps the import cheap and the dependency direction one-way:
``_assistant_loop`` -> ``_conversation``.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

#: Fixed acknowledgements. Deliberately short and spoken-friendly: each one is
#: synthesised (and cached) as a fixed phrase, and a long acknowledgement is
#: time the user waits before they can speak.
ACKNOWLEDGEMENTS: tuple[str, ...] = (
    "Yes, sir.",
    "I'm here.",
    "At your service.",
    "Yes?",
)

#: Fallback when the picker is asked for a phrase from an empty list.
_DEFAULT_ACKNOWLEDGEMENT = "Yes?"


class AcknowledgementPicker:
    """Choose a spoken acknowledgement, never repeating the previous one.

    Parameters
    ----------
    phrases:
        Candidate phrases. Defaults to :data:`ACKNOWLEDGEMENTS`. An empty
        sequence falls back to ``"Yes?"`` rather than raising: being unable to
        greet the user must never be the reason a wake fails.
    rng:
        ``random.Random``-compatible source. Inject a seeded one for a fixed
        sequence in tests.
    chooser:
        Optional ``chooser(candidates) -> str`` that replaces the RNG entirely.
        This is the deterministic seam tests use when they want an exact order
        without depending on the random module's implementation.

    Why "never twice in a row" rather than "shuffle the deck": a shuffle can
    produce ``Yes. Yes. I'm here. Yes.``, which is all a user remembers. The
    only guarantee that actually reads as variety is the no-immediate-repeat
    one, so the previous phrase is removed from the candidate list before the
    draw. With a single phrase there is nothing to remove, and repetition is
    the honest behaviour rather than an error.
    """

    def __init__(
        self,
        phrases: Optional[Sequence[str]] = None,
        *,
        rng: Optional[random.Random] = None,
        chooser: Optional[Callable[[Sequence[str]], str]] = None,
    ) -> None:
        cleaned = tuple(
            phrase.strip()
            for phrase in (phrases if phrases is not None else ACKNOWLEDGEMENTS)
            if phrase and phrase.strip()
        )
        self._phrases: tuple[str, ...] = cleaned or (_DEFAULT_ACKNOWLEDGEMENT,)
        self._rng = rng if rng is not None else random.Random()
        self._chooser = chooser
        self._last: Optional[str] = None
        self.spoken: list[str] = []

    @property
    def phrases(self) -> tuple[str, ...]:
        """The candidate set, in declaration order."""
        return self._phrases

    @property
    def last(self) -> Optional[str]:
        """The phrase returned by the previous call, or ``None``."""
        return self._last

    def next_phrase(self) -> str:
        """Return the next acknowledgement and remember it."""
        candidates = self._phrases
        if len(candidates) > 1 and self._last is not None:
            candidates = tuple(p for p in candidates if p != self._last) or candidates
        if self._chooser is not None:
            chosen = self._chooser(candidates)
        else:
            chosen = self._rng.choice(candidates)
        chosen = (chosen or "").strip() or candidates[0]
        self._last = chosen
        self.spoken.append(chosen)
        return chosen

    def reset(self) -> None:
        """Forget the previous phrase. Called when a session ends."""
        self._last = None


#: Phrases that close the conversation and return to wake standby. They are
#: also stop words for barge-in compatibility (a barge-in "goodbye" must still
#: stop playback), which is why :func:`is_stop_phrase` accepts them too.
_EXIT_PHRASES = (
    r"good[\s-]*bye|goodbye|bye(?:[\s-]*bye)?|see\s+you(?:\s+later)?|"
    r"that'?s\s+(?:all|it)|thats\s+(?:all|it)|"
    r"that\s+is\s+(?:all|it)|go\s+to\s+sleep|stand\s*by|standby"
)

#: Phrases that end **voice mode** itself. "close yourself" and the related
#: shutdown forms are what people actually say when the assistant should stop
#: running, not merely return to wake standby.
_HARD_STOP_PHRASES = (
    r"stop(?:ped|s)?(?:\s+(?:listening|it|now|right\s+now|please|talking|"
    r"speaking|answering))*|"
    # Uzbek "to'xta" (and "to'xtang"/"to'xtating"). STT commonly drops the
    # apostrophe or spells the sound "tokhta"/"tohta", so those are accepted
    # too. Without this the protocol's own “to'xta” example never matched.
    r"to\s?'?xta(?:ng|t(?:i|ing)?)?|tu\s?'?xta(?:ng|t(?:i|ing)?)?|"
    r"to\s?'?hta(?:ng|t(?:i|ing)?)?|to\s?'?khta(?:ng|t(?:i|ing)?)?|"
    r"tukhta(?:ng)?|"
    r"that'?s\s+enough|be\s+quiet|shut\s+up|"
    r"never\s*mind|exit|quit|shut\s+down|shutdown|"
    r"shut\s+yourself\s+down|close\s+yourself|close\s+down|"
    r"turn\s+yourself\s+off|power\s+yourself\s+off"
)

#: Whole-clause patterns. Matching clause-by-clause (and allowing only control
#: phrases in every clause) is what lets "Good bye, close yourself" work without
#: turning ordinary sentences such as "goodbye message please" or
#: "stop the music" into session exits.
_COURTESY_PREFIX = r"(?:(?:ok|okay|alright|now)\s+)?(?:please\s+)?"
_COURTESY_SUFFIX = r"(?:\s+(?:now|please|jarvis))*"

_EXIT_CLAUSE_RE = re.compile(
    rf"^{_COURTESY_PREFIX}(?:{_EXIT_PHRASES}){_COURTESY_SUFFIX}$",
    re.IGNORECASE,
)
_STOP_CLAUSE_RE = re.compile(
    rf"^{_COURTESY_PREFIX}(?:{_EXIT_PHRASES}|{_HARD_STOP_PHRASES})"
    rf"(?:\s+(?:and\s+)?(?:please\s+)?(?:{_EXIT_PHRASES}|{_HARD_STOP_PHRASES}))*"
    rf"{_COURTESY_SUFFIX}$",
    re.IGNORECASE,
)

_TRAILING_PUNCTUATION = " \t\r\n.!?,;:"
_APOSTROPHE_TRANSLATION = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'"})
_CLAUSE_SPLIT_RE = re.compile(r"\s*(?:[,;.!?]+|\band\b|\bthen\b)\s*", re.IGNORECASE)
#: Standalone interjections that add no intent ("okay, stop"). Ignored only
#: when another control clause is present; an utterance of just "okay" stays
#: an ordinary reply, not a command.
_FILLER_CLAUSES = frozenset({"ok", "okay", "alright", "um", "uh", "hmm", "please"})
#: Wake-name words that may appear as their own comma-separated clause
#: ("Stop, Jarvis", "Goodbye, friend"). They carry no command of their own, so
#: they are ignored exactly like filler interjections.
_WAKE_NAME_CLAUSES = frozenset(
    {
        "jarvis",
        "jervis",
        "jarvas",
        "javis",
        "harvis",
        "charis",
        "charvis",
        "friend",
        "service",
    }
)


def _is_wake_name_clause(clause: str) -> bool:
    if clause in _WAKE_NAME_CLAUSES:
        return True
    parts = clause.split()
    if len(parts) == 2 and parts[0] in {"hey", "hi", "ok", "okay"}:
        return parts[1] in _WAKE_NAME_CLAUSES
    return False


def normalize_utterance(text: str) -> str:
    """Lowercase, collapse whitespace, drop edge punctuation.

    Only edges are touched: an apostrophe inside "that's" is meaningful and is
    what the patterns match on. Curly apostrophes are folded to ASCII so STT
    output ("that’s all") matches the same rules as typed text.
    """
    cleaned = (text or "").translate(_APOSTROPHE_TRANSLATION)
    collapsed = " ".join(cleaned.split())
    return collapsed.strip(_TRAILING_PUNCTUATION).lower()


def _control_clauses(text: str) -> list[str]:
    """Return the non-filler clauses of a normalised utterance.

    Splitting on internal punctuation/conjunctions means "Good bye, close
    yourself" is judged as two control clauses while a sentence that merely
    contains a stop word ("stop, the music is too loud") has a non-control
    clause and is left for the model.
    """
    normalized = normalize_utterance(text)
    if not normalized:
        return []
    clauses: list[str] = []
    for raw in _CLAUSE_SPLIT_RE.split(normalized):
        clause = raw.strip(_TRAILING_PUNCTUATION)
        if not clause or clause in _FILLER_CLAUSES or _is_wake_name_clause(clause):
            continue
        clauses.append(clause)
    return clauses


def is_conversation_exit(text: str) -> bool:
    """True when *text* asks to end the **conversation**, not the session.

    "Goodbye" and "that's all" mean "back to standby": the assistant stays
    running and keeps listening for the wake phrase. They are deliberately not
    the same predicate as :func:`~openjarvis.speech._assistant_loop.
    is_stop_command`, which terminates voice mode for "stop"/"quit"/"exit".
    Conflating them is how "that's all" used to kill the whole process. A
    mixed command such as "Good bye, close yourself" contains a hard stop, so
    it is a session stop rather than a conversation exit.
    """
    clauses = _control_clauses(text)
    return bool(clauses) and all(_EXIT_CLAUSE_RE.match(clause) for clause in clauses)


def is_stop_phrase(text: str) -> bool:
    """True when *text* asks to leave voice mode (a session stop).

    Accepts the natural command vocabulary ("close yourself", "shut yourself
    down"), courtesy words, punctuation, and compound control utterances whose
    clauses are all control phrases. Returns ``False`` for ordinary sentences
    that merely mention one of those words.
    """
    clauses = _control_clauses(text)
    return bool(clauses) and all(_STOP_CLAUSE_RE.match(clause) for clause in clauses)


@dataclass(frozen=True, slots=True)
class ConversationLimits:
    """Bounds for one conversation window.

    ``max_turns`` caps how many follow-up utterances may be answered without a
    new wake word. ``max_silent_turns`` caps consecutive captures that produced
    no speech. ``max_empty_transcript_turns`` caps consecutive captures that
    measured speech but returned no transcript -- a click across the gate or a
    recognition miss must not retry forever. All are hard caps: ``0`` closes
    the window immediately rather than meaning "unlimited", because an
    unlimited window is the infinite listening loop this class exists to
    prevent.
    """

    #: Generous enough for a long troubleshooting session while still bounded;
    #: the window never becomes an unlimited open microphone.
    max_turns: int = 20
    max_silent_turns: int = 2
    max_empty_transcript_turns: int = 2

    def __post_init__(self) -> None:
        if self.max_turns < 0:
            raise ValueError("max_turns must be >= 0")
        if self.max_silent_turns < 0:
            raise ValueError("max_silent_turns must be >= 0")
        if self.max_empty_transcript_turns < 0:
            raise ValueError("max_empty_transcript_turns must be >= 0")


class ConversationWindow:
    """Counters for one wake-opened conversation.

    Pure bookkeeping: it opens no device, starts no thread and holds no audio.
    The loop asks :meth:`may_continue` before each follow-up capture and
    :meth:`reason` when the window closes, so "why did it stop listening" is
    answerable instead of guessed.
    """

    def __init__(self, limits: Optional[ConversationLimits] = None) -> None:
        self._limits = limits or ConversationLimits()
        self._turns = 0
        self._silent = 0
        self._empty_transcripts = 0
        self._open = False

    @property
    def limits(self) -> ConversationLimits:
        return self._limits

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def turns(self) -> int:
        """Follow-up utterances that produced a reply in this window."""
        return self._turns

    @property
    def silent_turns(self) -> int:
        """Consecutive follow-up captures that produced no transcript."""
        return self._silent

    @property
    def empty_transcript_turns(self) -> int:
        """Consecutive captures where speech was heard but STT was empty."""
        return self._empty_transcripts

    def start(self) -> None:
        """Open a fresh window. Counters are per-conversation, not cumulative."""
        self._turns = 0
        self._silent = 0
        self._empty_transcripts = 0
        self._open = True

    def close(self) -> None:
        self._open = False

    def record_turn(self) -> None:
        """A follow-up was answered. Any silence/empty streak ends here."""
        self._turns += 1
        self._silent = 0
        self._empty_transcripts = 0

    def record_silence(self) -> None:
        """A follow-up capture produced no speech."""
        self._silent += 1

    def record_empty_transcript(self) -> None:
        """Speech was measured but recognition returned no text."""
        self._empty_transcripts += 1

    def may_continue(self) -> bool:
        """True while another follow-up capture is within every limit."""
        if not self._open:
            return False
        return not self.reason()

    def reason(self) -> str:
        """Why the window must stop, or ``""`` when it may continue."""
        if self._turns >= self._limits.max_turns:
            return "turn limit"
        if self._silent >= self._limits.max_silent_turns:
            return "silence"
        if self._empty_transcripts >= self._limits.max_empty_transcript_turns:
            return "empty transcript"
        return ""


__all__ = [
    "ACKNOWLEDGEMENTS",
    "AcknowledgementPicker",
    "ConversationLimits",
    "ConversationWindow",
    "is_conversation_exit",
    "is_stop_phrase",
    "normalize_utterance",
]
