"""Conflict detection between remembered statements.

Memory is not a set of independent strings: newer information routinely
*replaces* older information ("the staging database is db-a" ... "it is db-b"),
and sometimes two sources simply disagree. Those are different situations and
must not be treated the same way:

* a later statement from the **same channel** supersedes the older one, but the
  older record is kept as history instead of being overwritten;
* statements from **different channels** (a user saying one thing, an indexed
  document saying another) are a genuine conflict: both are kept, neither is
  recalled as fact, and the user is asked. Picking one would be inventing.

Everything here is deliberately conservative. A statement with no recognisable
"subject <copula> value" shape is never compared, because a false conflict
would remove a perfectly good memory from recall.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List, Optional

from openjarvis.memory.store import KIND_FACT

#: Word copulas, longest first so "is not" wins over "is" at the same position.
_COPULA_RE = re.compile(
    r"\b(?:is not|are not|was not|were not|isn't|aren't|equals|equal to|"
    r"set to|changed to|moved to|should be|will be|must be|is|are|was|were)\b",
    re.IGNORECASE,
)

#: Symbol separators. Tried only when no word copula exists, because a colon is
#: far more often part of a label ("note: ...") than a value assignment.
_SEPARATOR_RE = re.compile(r"\s*(?:=|:)\s*")

#: Words that carry no identity. Two subjects are the same subject when their
#: *content* words agree, so "the staging database" and "staging database" match.
_FILLER = frozenset(
    """
    a an the this that these those it its our your my their his her
    of for to in on at by with from and or
    """.split()
)

#: Leading filler dropped from a value before comparison, so "db-b." and
#: "the db-b" agree.
_VALUE_FILLER = frozenset({"the", "a", "an", "now", "currently", "actually"})

#: Words that name which *field* of an entity is being described rather than
#: which entity it is: "the staging database **name**" is the staging database.
#: A model routinely paraphrases "the staging database is db-b" into
#: "staging database name is db-b", and the extra word used to push the pair
#: below the similarity threshold, so two contradictory values both stayed
#: recallable. These words are stripped from the *end* of a subject only, and a
#: match that depends on stripping them is reported as a **variant**, which the
#: caller turns into a conflict - never a supersede. Rewording must not be able
#: to silently replace a value the user can see.
_FIELD_WORDS = frozenset(
    {"name", "value", "setting", "settings", "config", "configuration", "option"}
)

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._\-/]*")


def _tokens(text: str) -> List[str]:
    return [match.group(0) for match in _TOKEN_RE.finditer((text or "").lower())]


def content_tokens(text: str) -> frozenset[str]:
    """Return the identifying words of *text* (lowercased, filler removed)."""
    return frozenset(token for token in _tokens(text) if token not in _FILLER)


def _normalize_value(text: str) -> str:
    tokens = [
        token
        for token in _tokens(text)
        if token not in _FILLER and token not in _VALUE_FILLER
    ]
    return " ".join(tokens)


@dataclass(frozen=True, slots=True)
class Assertion:
    """A statement split into the thing it is about and the value it assigns."""

    subject: str
    value: str

    @property
    def subject_tokens(self) -> frozenset[str]:
        return content_tokens(self.subject)

    @property
    def subject_core(self) -> frozenset[str]:
        """Subject words with a trailing field word removed.

        ``"staging database name"`` and ``"the staging database"`` share a core.
        Only trailing field words are dropped, so ``"staging database backup"``
        keeps ``backup`` and stays a different subject.
        """
        tokens = _tokens(self.subject)
        while tokens and tokens[-1] in _FIELD_WORDS:
            tokens.pop()
        return frozenset(token for token in tokens if token not in _FILLER)


def parse_assertion(text: str) -> Optional[Assertion]:
    """Split *text* at its first copula, or return ``None``.

    ``"the staging database is db-b"`` -> ``("the staging database", "db-b")``.
    A statement without a copula ("prefers concise answers") is not comparable
    and yields ``None``: guessing a subject from word order would be inventing.

    A word copula is preferred over ``=``/``:`` even when the symbol comes
    first, so a labelled sentence ("note: the db is db-b") is compared on its
    real subject rather than on the label.
    """
    stripped = (text or "").strip().rstrip(".!")
    if not stripped:
        return None

    match = _COPULA_RE.search(stripped)
    if match is None:
        match = _SEPARATOR_RE.search(stripped)
    if match is None:
        return None

    subject = stripped[: match.start()].strip()
    value = stripped[match.end() :].strip()
    if not subject or not value:
        return None
    if not content_tokens(subject):
        return None
    return Assertion(subject=subject, value=value)


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def same_subject(left: Assertion, right: Assertion) -> bool:
    """Whether two assertions talk about the same thing, word for word.

    Exact match on content words, or high overlap ("staging database" vs
    "staging db database"). Deliberately strict: a wrong match turns a new fact
    into a conflict and hides a real one from recall.

    A paraphrase that only adds a field word is *not* ``same_subject``; it is a
    :func:`subject_match` of ``"variant"``, which may surface a conflict but may
    never supersede.
    """
    if left.subject_tokens == right.subject_tokens:
        return True
    return _jaccard(left.subject_tokens, right.subject_tokens) >= 0.75


#: ``same`` - interchangeable subjects; ``variant`` - same entity, reworded;
#: ``different`` - unrelated statements.
SUBJECT_SAME = "same"
SUBJECT_VARIANT = "variant"
SUBJECT_DIFFERENT = "different"


def subject_match(left: Assertion, right: Assertion) -> str:
    """Classify how two assertions' subjects relate.

    ``variant`` exists because a model paraphrases: "the staging database is X"
    becomes "staging database name is X". Both describe the same entity, but the
    rewording means we cannot be sure it is a deliberate correction, so the
    caller must ask instead of overwriting.
    """
    if same_subject(left, right):
        return SUBJECT_SAME
    if left.subject_core and left.subject_core == right.subject_core:
        return SUBJECT_VARIANT
    return SUBJECT_DIFFERENT


def values_differ(left: Assertion, right: Assertion) -> bool:
    """Whether two assertions assign genuinely different values."""
    return _normalize_value(left.value) != _normalize_value(right.value)


#: Source channels. A statement's channel decides whether a later statement may
#: supersede it or has to be surfaced as a conflict.
CHANNEL_USER = "user"
CHANNEL_AUTO = "auto"
CHANNEL_DOCUMENT = "document"
CHANNEL_OTHER = "other"


def source_channel(source: str) -> str:
    """Classify a record's ``source`` into a trust channel.

    ``user`` covers anything the person typed (``ask``, the CLI, a chat turn);
    ``auto`` is background extraction from those turns; ``document`` is anything
    indexed from a file. An unrecognised source is its own channel - a
    third-party writer must not silently inherit the user's authority.
    """
    text = (source or "").strip().lower()
    if not text:
        return CHANNEL_OTHER
    if text.startswith(("user", "cli", "manual", "chat")):
        return CHANNEL_USER
    if text.startswith("auto"):
        return CHANNEL_AUTO
    if text.startswith(("doc", "file:", "index")):
        return CHANNEL_DOCUMENT
    return CHANNEL_OTHER


#: Which channel may silently replace which. Same channel: the later statement
#: is a correction by the same author. A user statement outranks background
#: extraction of that same user. Nothing else is allowed to overwrite: a
#: document contradicting the user, or two documents disagreeing, is a conflict
#: the user has to settle.
_SUPERSEDES = {
    (CHANNEL_USER, CHANNEL_USER),
    (CHANNEL_USER, CHANNEL_AUTO),
    (CHANNEL_AUTO, CHANNEL_AUTO),
    (CHANNEL_DOCUMENT, CHANNEL_DOCUMENT),
}


def precedence(new_source: str, old_source: str) -> str:
    """Return ``"supersede"`` or ``"conflict"`` for a new value over an old one."""
    pair = (source_channel(new_source), source_channel(old_source))
    return "supersede" if pair in _SUPERSEDES else "conflict"


def find_conflicts(
    text: str,
    candidates: Iterable[object],
    *,
    project: str = "",
    user_id: str = "",
) -> List[object]:
    """Return the active records that *text* contradicts.

    Only records in the same project scope (or global ones) are considered; a
    fact in another project is a different subject by construction, which is the
    whole point of project scoping. User/tenant scope works the same way: a
    user's write never compares against (or supersedes) another user's record.
    """
    new = parse_assertion(text)
    if new is None:
        return []
    found: List[object] = []
    for record in candidates:
        if getattr(record, "status", "") not in ("", "active"):
            continue
        if str(getattr(record, "kind", "") or KIND_FACT) != KIND_FACT:
            # An event is a point in time, not a current value: "deployed 2.4.0
            # on Friday" cannot be contradicted by "the release day is Friday".
            # Episodes are excluded from conflict detection by definition.
            continue
        record_project = str(getattr(record, "project", "") or "")
        if project and record_project and record_project != project:
            continue
        if not project and record_project:
            # A global write must not silently contradict a project's fact; the
            # caller has to name the project to compare against it.
            continue
        record_user = str(getattr(record, "user_id", "") or "").strip()
        scope_user = (user_id or "").strip()
        if record_user and record_user != scope_user:
            # Same rule for tenants: never compare against or supersede another
            # user's record, and a global write does not touch scoped records.
            continue
        old = parse_assertion(str(getattr(record, "text", "")))
        if old is None:
            continue
        if subject_match(new, old) == SUBJECT_DIFFERENT:
            continue
        if not values_differ(new, old):
            continue
        found.append(record)
    return found


def has_assertion(text: str) -> bool:
    return parse_assertion(text) is not None


__all__ = [
    "Assertion",
    "CHANNEL_AUTO",
    "CHANNEL_DOCUMENT",
    "CHANNEL_OTHER",
    "CHANNEL_USER",
    "content_tokens",
    "find_conflicts",
    "has_assertion",
    "parse_assertion",
    "precedence",
    "same_subject",
    "source_channel",
    "subject_match",
    "SUBJECT_DIFFERENT",
    "SUBJECT_SAME",
    "SUBJECT_VARIANT",
    "values_differ",
]
