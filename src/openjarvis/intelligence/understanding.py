"""What did the user actually ask for?

The orchestrator is good at executing a goal, and blind to the difference between
"summarise this paper" and "delete the old backups". Before any plan, JARVIS
reads the request once and records the things a later stage must not re-guess:

* **intent** - what kind of work this is (research, browser, coding, memory,
  workflow, chat), plus secondary intents a multi-part request carries;
* **required capabilities** - the :class:`TaskRequirements` the model layer needs
  to satisfy, derived from explicit cues in the words, never from optimism;
* **constraints** - "offline", "don't write anything", "just answer quickly";
* **references** - "it", "that file", "again", resolved against conversation and
  project scope where the evidence exists;
* **ambiguity** - only the kind that makes correct execution impossible, so
  JARVIS asks one question instead of a form.

Everything here is deterministic and offline. A 2B model is not asked to
introspect, because its answer would be a guess dressed as understanding. The
record says so: ``source="heuristic"``. When a later stage uses a model
decision, that stage labels its own provenance.

Design rule: **no unnecessary clarification.** A request is only blocked when
the ambiguity is material - a consequential action whose target is unknown, a
pronoun with no antecedent, or a placeholder the user forgot to fill. An
open-ended question is not ambiguous, and a topic JARVIS can research is not a
question for the user.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from openjarvis.orchestration.router import TaskRequirements

INTENT_CHAT = "chat"
INTENT_RESEARCH = "research"
INTENT_BROWSER = "browser"
INTENT_CODING = "coding"
INTENT_MEMORY = "memory"
INTENT_WORKFLOW = "workflow"
INTENTS = (
    INTENT_CHAT,
    INTENT_RESEARCH,
    INTENT_BROWSER,
    INTENT_CODING,
    INTENT_MEMORY,
    INTENT_WORKFLOW,
)

#: File-ish tokens that count as an explicit target. Deliberately narrow: a
#: bare word with a dot is not a path, and guessing one is how an agent writes
#: to the wrong file.
_FILE_RE = re.compile(
    r"(?:[A-Za-z]:)?(?:[\w.\-]+[\\/])*[\w.\-]+\.(?:py|ts|tsx|js|jsx|md|json|toml|ya?ml|txt|rs|go|java|c|cpp|h|cs|rb|php|sh|ps1|html|css|sql|ipynb)\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s)>\]]+", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(
    r"<(?:your|insert|name|value|path|file|date|time|project|topic|query|url)\b[^<>\n]{0,70}>"
    r"|\bTBD\b|\bTODO\b|\?\?\?|\[insert[^\]]*\]",
    re.IGNORECASE,
)

#: Intent cues. Each entry is (regex, weight). Word boundaries keep "code"
#: from matching "decode" and "search" from matching "research" (the latter is
#: its own intent, listed first with the higher weight).
_CUE_PATTERNS: Dict[str, Sequence[Tuple[str, float]]] = {
    INTENT_BROWSER: (
        (r"\b(screenshot|screen shot)\b", 3.0),
        (r"\b(click|clicking|tap)\b", 2.5),
        (r"\b(fill (in|out)|type into|log ?in to|sign ?in to)\b", 2.5),
        (
            r"\b(open|navigate to|go to)\b.{0,40}"
            r"\b(page|site|website|url|browser)\b",
            2.5,
        ),
        (r"\b(in|with) the browser\b", 3.0),
        (r"\bbrowser\b", 2.0),
        (r"\bdownload\b.{0,30}\b(file|page|image)\b", 1.5),
    ),
    INTENT_RESEARCH: (
        (r"\b(research|investigate|literature)\b", 3.0),
        (r"\b(find|look up|search for|google)\b", 2.0),
        (r"\b(sources?|citations?|evidence|references?)\b", 2.0),
        (r"\b(latest|recent|current|news|today)\b", 1.5),
        (r"\b(compare|summari[sz]e|explain)\b", 1.0),
        (r"\b(arxiv|paper|study|study says|benchmark)\b", 1.5),
        (r"\bmarket|stock|price|weather|score\b", 1.0),
    ),
    INTENT_CODING: (
        (r"\b(code|coding|program|script|function|method|class)\b", 2.0),
        (r"\b(bug|fix|debug|traceback|stack ?trace|exception|error)\b", 2.0),
        (r"\b(refactor|rename|optimi[sz]e|implement|unit tests?|test suite)\b", 2.0),
        (r"\b(repo|repository|git|commit|diff|branch|pull request|PR)\b", 2.0),
        (r"\b(python|typescript|javascript|rust|golang|java|c\+\+|sql)\b", 1.5),
        (r"\b(file|module|package|import|dependency|dependencies)\b", 1.0),
    ),
    INTENT_MEMORY: (
        (r"\b(remember|memori[sz]e|note that|keep in mind)\b", 3.0),
        (r"\b(recall|what did (we|i|you) (decide|say|agree)|remind me)\b", 3.0),
        (r"\b(preference|prefer|i (always|never) want)\b", 2.0),
        (r"\b(forget|stop remembering|delete that memory)\b", 2.5),
        (r"\b(last time|previously|earlier you)\b", 1.5),
    ),
    INTENT_WORKFLOW: (
        (r"\b(step by step|workflow|pipeline|end to end)\b", 2.0),
        (r"\bfirst\b.{0,120}\bthen\b", 2.5),
        (r"\bthen\b", 1.0),
        (r"\b(after that|afterwards|next|finally)\b", 1.5),
        (r"\bfor each\b", 1.0),
        (r"\b(and then|once (that|done))\b", 2.0),
    ),
}

#: Action verbs that mean the answer must come from a tool, not from prose.
#: Smart-home commands ("turn on the kitchen light", "chiroqni yoq") are
#: device actions even though they read like short chat: without these cues
#: the direct-chat fast path answered them without ever offering a tool.
_TOOL_VERBS = re.compile(
    r"\b(search|browse|fetch|download|open|click|calculate|compute|run|execute|"
    r"read|write|create|edit|delete|rename|move|copy|install|send|save|check|"
    r"verify|test|query|scrape|upload|screenshot|navigate|"
    r"turn (on|off)|switch|toggle|dim|brighten|lock|unlock|play|pause|resume|"
    r"set (the )?(temperature|thermostat|volume|brightness)|"
    r"lights?|lamps?|thermostat|temperature|chiroq|lampochka|konditsioner|"
    r"harorat|ovoz|musiqa|yondir|yoq|yoqib|tekshir|qidir|och|"
    r"o[‘’'`ʻ]?chir|o[‘’'`ʻ]?chirib)\b",
    re.IGNORECASE,
)

#: A request that explicitly asks for a tool ("use the calculator") is a tool
#: need even when it names no action verb. Measured live: "What is 37 * 48?
#: Use the calculator and answer with the number." read as chat with
#: ``needs_tools: false``, so routing could have picked a model without tools.
_EXPLICIT_TOOL_REQUEST = re.compile(
    r"\b(?:use|using|call|calling|invoke|invoking)\s+(?:the\s+)?"
    r"(?:calculator|tool|tools|calculator_tool|http_request|file_read|"
    r"file_write|web_search|code_interpreter)\b",
    re.IGNORECASE,
)

_CONSTRAINT_PATTERNS: Sequence[Tuple[str, str, str, bool]] = (
    # (kind, pattern, human reason, enforceable by the permission stage)
    (
        "local_only",
        r"\b(offline|no internet|without internet|local(ly)? only|"
        r"don't use the (cloud|internet)|do not use the (cloud|internet)|"
        r"on this machine)\b",
        "the user asked for local-only execution",
        False,
    ),
    (
        "no_writes",
        r"\b(don'?t (change|modify|edit|write|touch)|"
        r"do not (change|modify|edit|write|touch)|read[- ]only|"
        r"no (changes|writes|edits)|without (changing|modifying|editing))\b",
        "the user asked for a read-only run",
        True,
    ),
    (
        "no_network",
        r"\b(don'?t (call|use|hit) the network|no network (calls?|access)|"
        r"avoid the network)\b",
        "the user asked to avoid network calls",
        False,
    ),
    (
        "no_installs",
        r"\b(don'?t install|no installs?|without installing|"
        r"do not install)\b",
        "the user asked not to install anything",
        False,
    ),
    (
        "no_deletes",
        r"\b(don'?t delete|do not delete|no deletions?|never delete)\b",
        "the user asked not to delete anything",
        True,
    ),
    (
        "quick",
        r"\b(quick(ly)?|asap|brief(ly)?|short answer|one line|just answer)\b",
        "the user asked for a fast, short answer",
        False,
    ),
    (
        "thorough",
        r"\b(thorough(ly)?|in depth|detailed|cite (your )?sources|"
        r"double[- ]check)\b",
        "the user asked for a thorough answer",
        False,
    ),
)

#: Secret-like material must never be routed to a cloud provider, even when
#: the user explicitly asks for one. Only the label is recorded, never the
#: matched value, so the audit trail cannot leak the secret itself.
_SENSITIVE_PATTERNS: Sequence[Tuple[str, str]] = (
    ("private_key_block", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    (
        "api_key",
        r"\b(?:sk|rk)-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b",
    ),
    (
        "github_token",
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
    ),
    ("aws_access_key", r"\bAKIA[0-9A-Z]{16}\b"),
    ("slack_token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ("google_api_key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("bearer_token", r"\bBearer\s+[A-Za-z0-9._-]{20,}\b"),
    (
        "secret_assignment",
        r"\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|"
        r"refresh[_-]?token|auth[_-]?token|private[_-]?key)\s*[:=]\s*"
        r"[\"']?[^\s\"']{4,}",
    ),
)


def _sensitive_labels(text: str) -> List[str]:
    labels: List[str] = []
    for label, pattern in _SENSITIVE_PATTERNS:
        if label not in labels and re.search(pattern, text, re.IGNORECASE):
            labels.append(label)
    return labels


_REFERENCE_PATTERNS: Sequence[Tuple[str, str, str]] = (
    # (surface pattern, kind, explanation)
    (r"\b(it|that|this|them|those)\b", "antecedent", "a pronoun"),
    (
        r"\b(again|once more|the same (thing|one)?|repeat (that|it))\b",
        "repeat",
        "a repeat of an earlier request",
    ),
    (
        r"\b(the|that|this|same) "
        r"(file|script|module|project|repo|repository)\b",
        "artifact",
        "a named earlier artifact",
    ),
    (
        r"\b(the )?(previous|last|earlier) "
        r"(one|turn|request|answer|result|message)\b",
        "previous",
        "an earlier turn",
    ),
    (r"\b(the|that) (project|workspace)\b", "project", "a project scope"),
)

#: Steps the read-only / no-delete constraints can refuse. Matches the planner's
#: ``write`` kind; the refuse hook is a safety net, not a replacement for the
#: planner's own permission check.
SIDE_EFFECT_KINDS = frozenset({"write"})

MAX_AMBIGUITIES = 3


@dataclass(frozen=True, slots=True)
class Constraint:
    """One explicit restriction the user stated."""

    kind: str
    reason: str
    evidence: str
    enforceable: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "reason": self.reason,
            "evidence": self.evidence,
            "enforceable": self.enforceable,
        }


@dataclass(frozen=True, slots=True)
class Reference:
    """A referring expression and what (if anything) resolved it."""

    surface: str
    kind: str
    value: str = ""
    source: str = ""
    confidence: float = 0.0

    @property
    def resolved(self) -> bool:
        return bool(self.value)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "surface": self.surface,
            "kind": self.kind,
            "value": self.value,
            "source": self.source,
            "confidence": round(self.confidence, 3),
            "resolved": self.resolved,
        }


@dataclass(frozen=True, slots=True)
class Ambiguity:
    """A question JARVIS cannot answer from the request itself."""

    kind: str
    question: str
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "question": self.question, "detail": self.detail}


@dataclass
class Understanding:
    """The structured reading of one request."""

    goal: str
    intent: str = INTENT_CHAT
    secondary_intents: List[str] = field(default_factory=list)
    requirements: TaskRequirements = field(default_factory=TaskRequirements)
    constraints: List[Constraint] = field(default_factory=list)
    references: List[Reference] = field(default_factory=list)
    ambiguities: List[Ambiguity] = field(default_factory=list)
    #: Words that made each decision, so a reader can audit the reading.
    signals: Dict[str, List[str]] = field(default_factory=dict)
    source: str = "heuristic"

    # -- derived -----------------------------------------------------------

    @property
    def requires_clarification(self) -> bool:
        """True only when executing would mean guessing about something real."""
        return bool(self.ambiguities)

    @property
    def clarification_question(self) -> str:
        if not self.ambiguities:
            return ""
        first = self.ambiguities[0]
        if len(self.ambiguities) == 1:
            return first.question
        extra = len(self.ambiguities) - 1
        plural = "s" if extra > 1 else ""
        return f"{first.question} (I also need {extra} more detail{plural}.)"

    @property
    def read_only(self) -> bool:
        return any(c.kind == "no_writes" for c in self.constraints)

    @property
    def no_deletes(self) -> bool:
        return any(c.kind == "no_deletes" for c in self.constraints)

    def constraint(self, kind: str) -> Optional[Constraint]:
        for item in self.constraints:
            if item.kind == kind:
                return item
        return None

    def blocked_reason(self, step: Any) -> Optional[str]:
        """Refuse a plan step that would violate a stated constraint.

        Only *enforceable* constraints are applied here. A recorded but
        unenforceable constraint (``no_network``) is surfaced in the evidence
        rather than pretending a tool-level network gate exists.
        """
        kind = str(getattr(step, "kind", "") or "")
        goal = str(getattr(step, "goal", "") or "").lower()
        if self.read_only and kind in SIDE_EFFECT_KINDS:
            return "the user asked for a read-only run"
        if self.no_deletes and re.search(r"\b(delete|remove|rm |erase|wipe)\b", goal):
            return "the user asked not to delete anything"
        return None

    def planning_hint(self) -> str:
        """A short, trusted block for the planner's disambiguation slot.

        References only. Intent, capabilities and constraints are already part
        of the goal text; restating them invites the planner to treat them as
        extra instructions.
        """
        lines: List[str] = []
        for ref in self.references:
            if ref.resolved:
                note = f'The user\'s reference "{ref.surface}" refers to: {ref.value}'
                lines.append(note)
        return "\n".join(lines)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "intent": self.intent,
            "secondary_intents": list(self.secondary_intents),
            "requirements": {
                "needs_tools": self.requirements.needs_tools,
                "needs_vision": self.requirements.needs_vision,
                "min_context": self.requirements.min_context,
                "min_parameters_b": self.requirements.min_parameters_b,
                "allow_cloud": self.requirements.allow_cloud,
                "prefer": self.requirements.prefer,
            },
            "constraints": [c.to_dict() for c in self.constraints],
            "references": [r.to_dict() for r in self.references],
            "ambiguities": [a.to_dict() for a in self.ambiguities],
            "requires_clarification": self.requires_clarification,
            "signals": {k: list(v) for k, v in self.signals.items()},
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _text_of(message: Any) -> str:
    if isinstance(message, str):
        return message
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(message, dict):
        value = message.get("content")
        return value if isinstance(value, str) else ""
    return ""


def _role_of(message: Any) -> str:
    role = getattr(message, "role", None)
    if role is None and isinstance(message, dict):
        role = message.get("role")
    return str(getattr(role, "value", role) or "").lower()


def _matches(pattern: str, text: str) -> List[str]:
    return [m.group(0).strip() for m in re.finditer(pattern, text, re.IGNORECASE)]


def _score_intents(text: str) -> Tuple[str, List[str], Dict[str, List[str]]]:
    scores: Dict[str, float] = {}
    signals: Dict[str, List[str]] = {}
    for intent, cues in _CUE_PATTERNS.items():
        total = 0.0
        hits: List[str] = []
        for pattern, weight in cues:
            found = _matches(pattern, text)
            if found:
                total += weight
                hits.extend(found[:3])
        if total > 0:
            scores[intent] = total
            signals[intent] = hits
    # A concrete path is coding evidence in its own right. "read src/app.py
    # read-only" names a source file even though it uses none of the words in
    # the cue table, and guessing "chat" there would mislabel a code review.
    path_match = _FILE_RE.search(text)
    if path_match:
        scores[INTENT_CODING] = scores.get(INTENT_CODING, 0.0) + 2.0
        signals.setdefault(INTENT_CODING, []).append(path_match.group(0))

    if not scores:
        return INTENT_CHAT, [], {}

    # A bare "then" is a weak workflow cue; do not let it outrank a concrete
    # research or coding signal.
    ranked = sorted(scores.items(), key=lambda item: (-item[1], INTENTS.index(item[0])))
    primary = ranked[0][0]
    secondary = [name for name, score in ranked[1:] if score >= 2.0][:2]
    return primary, secondary, signals


def _requirements_for(
    text: str,
    intent: str,
    constraints: Sequence[Constraint],
) -> TaskRequirements:
    lowered = text.lower()
    quick = any(c.kind == "quick" for c in constraints)
    needs_vision = bool(
        re.search(
            r"\b(this|the|attached) (image|screenshot|photo|picture|diagram|chart)\b"
            r"|\b(look at|describe|read) (this|the) (image|screenshot|photo)\b",
            lowered,
        )
    )
    min_context: Optional[int] = None
    if re.search(
        r"\b(whole|entire|full) (file|document|book|paper|codebase|repo|transcript)\b"
        r"|\ball (\d+|of the) (files|pages|documents)\b",
        lowered,
    ):
        min_context = 8192
    needs_tools = intent in {
        INTENT_BROWSER,
        INTENT_RESEARCH,
        INTENT_CODING,
        INTENT_WORKFLOW,
    }
    if not needs_tools and (
        _TOOL_VERBS.search(lowered) or _EXPLICIT_TOOL_REQUEST.search(lowered)
    ):
        needs_tools = True
    simple_chat = (
        intent == INTENT_CHAT
        and not needs_tools
        and not needs_vision
        and min_context is None
        and len(lowered.split()) <= 24
    )
    explicit_cloud = bool(
        re.search(
            r"\b(use|via|with) (the )?"
            r"(cloud|openai|anthropic|gpt-?\d|claude)\b",
            lowered,
        )
    )
    # Privacy wins over an explicit cloud request: local-only wording, a
    # no-network constraint, or secret-like material keeps the request local.
    local_only = any(c.kind == "local_only" for c in constraints)
    no_network = any(c.kind == "no_network" for c in constraints)
    sensitive = any(c.kind == "sensitive_data" for c in constraints)
    allow_cloud = explicit_cloud and not local_only and not no_network and not sensitive
    return TaskRequirements(
        needs_tools=needs_tools,
        needs_vision=needs_vision,
        min_context=min_context,
        min_parameters_b=None,
        allow_cloud=allow_cloud,
        prefer="speed" if quick or simple_chat else "quality",
    )


def _constraints_for(text: str) -> List[Constraint]:
    found: List[Constraint] = []
    for kind, pattern, reason, enforceable in _CONSTRAINT_PATTERNS:
        matches = _matches(pattern, text)
        if matches:
            found.append(
                Constraint(
                    kind=kind,
                    reason=reason,
                    evidence=matches[0],
                    enforceable=enforceable,
                )
            )
    sensitive_labels = _sensitive_labels(text)
    if sensitive_labels:
        found.append(
            Constraint(
                kind="sensitive_data",
                reason=(
                    "the request contains secret-like material, so cloud "
                    "routing was disabled"
                ),
                # Record labels only: never echo the suspected secret.
                evidence=", ".join(sensitive_labels),
                enforceable=False,
            )
        )
    return found


def _last_user_message(history: Sequence[Any]) -> str:
    for message in reversed(list(history)):
        if _role_of(message) in {"user", ""}:
            text = _text_of(message).strip()
            if text:
                return text
    return ""


def _last_file(history: Sequence[Any]) -> str:
    for message in reversed(list(history)):
        text = _text_of(message)
        match = _FILE_RE.search(text)
        if match:
            return match.group(0)
    return ""


def _references_for(
    text: str,
    history: Sequence[Any],
    project: str,
) -> Tuple[List[Reference], List[Ambiguity]]:
    refs: List[Reference] = []
    ambiguities: List[Ambiguity] = []

    explicit_files = _FILE_RE.findall(text)
    explicit_urls = _URL_RE.findall(text)
    for path in explicit_files[:2]:
        refs.append(
            Reference(
                surface=path,
                kind="explicit_file",
                value=path,
                source="request",
                confidence=1.0,
            )
        )
    for url in explicit_urls[:2]:
        refs.append(
            Reference(
                surface=url,
                kind="explicit_url",
                value=url,
                source="request",
                confidence=1.0,
            )
        )

    lowered = text.lower()
    # "the same project" / "that project" resolves from scope, not from guess.
    if re.search(r"\b(the|that|this|same) (project|workspace)\b", lowered):
        refs.append(
            Reference(
                surface="the project",
                kind="project",
                value=project.strip(),
                source="request_scope" if project.strip() else "",
                confidence=0.9 if project.strip() else 0.0,
            )
        )

    # A bare pronoun with no other anchor is the case that needs a question.
    bare = re.fullmatch(
        r"\s*(please\s+)?(do\s+(it|that|this|the\s+same)(\s+again)?|again|"
        r"repeat(\s+(that|it))?|try\s+(that|it)\s+again|continue|go\s+on|"
        r"(the\s+)?same(\s+again)?)\s*[.!]?\s*",
        lowered,
    )
    if bare:
        previous = _last_user_message(history)
        if previous:
            refs.append(
                Reference(
                    surface=bare.group(0).strip(),
                    kind="repeat",
                    value=previous[:200],
                    source="history",
                    confidence=0.7,
                )
            )
        else:
            ambiguities.append(
                Ambiguity(
                    kind="dangling_reference",
                    question=(
                        "Which earlier request should I repeat? There is no "
                        "previous turn in this conversation."
                    ),
                    detail=(
                        "the request is only a reference and the conversation "
                        "has no antecedent"
                    ),
                )
            )

    elif re.search(r"\b(it|that|this|them)\b", lowered) and not (
        explicit_files or explicit_urls
    ):
        previous = _last_user_message(history)
        if previous and previous.lower() != lowered:
            pronoun = re.search(r"\b(it|that|this|them)\b", lowered)
            refs.append(
                Reference(
                    surface=pronoun.group(0) if pronoun else "",
                    kind="antecedent",
                    value=previous[:200],
                    source="history",
                    confidence=0.5,
                )
            )
        # No history is not automatically ambiguous: "what is it?" about a
        # freshly named thing is answered by the plan, not by the user.

    if (
        re.search(r"\b(the|that|this|same) (file|script|module)\b", lowered)
        and not explicit_files
    ):
        previous_file = _last_file(history)
        if previous_file:
            refs.append(
                Reference(
                    surface="that file",
                    kind="artifact",
                    value=previous_file,
                    source="history",
                    confidence=0.8,
                )
            )
        else:
            ambiguities.append(
                Ambiguity(
                    kind="missing_artifact",
                    question=(
                        "Which file should I work on? I don't have a file "
                        "from this conversation yet."
                    ),
                    detail=("a file reference with no path in the request or history"),
                )
            )

    placeholders = [m.group(0) for m in _PLACEHOLDER_RE.finditer(text)]
    if placeholders:
        ambiguities.append(
            Ambiguity(
                kind="unfilled_placeholder",
                question=f'What should replace "{placeholders[0]}" in your request?',
                detail="the request contains an unfilled placeholder",
            )
        )
    return refs, ambiguities


def understand(
    goal: str,
    *,
    history: Sequence[Any] = (),
    project: str = "",
    available_tools: Iterable[str] = (),
) -> Understanding:
    """Read *goal* once and return the structured understanding.

    ``history`` is every earlier message in the conversation (the current goal
    is not part of it). ``project`` is the already-resolved project scope.
    ``available_tools`` is accepted so a caller can see which requested
    capabilities are actually satisfiable, but it never invents requirements.
    """
    text = (goal or "").strip()
    if not text:
        return Understanding(
            goal="",
            ambiguities=[
                Ambiguity(
                    kind="empty_request",
                    question="What would you like me to do?",
                    detail="the request was empty",
                )
            ],
        )

    intent, secondary, signals = _score_intents(text)
    constraints = _constraints_for(text)
    requirements = _requirements_for(text, intent, constraints)
    sensitive = next((c for c in constraints if c.kind == "sensitive_data"), None)
    if sensitive is not None:
        signals["sensitive_data"] = [sensitive.evidence]
    references, ambiguities = _references_for(text, history, project)

    # A read-only request that names no target and no history is a question for
    # the user, not a licence to pick a directory.
    if (
        any(c.kind == "no_writes" for c in constraints)
        and intent == INTENT_CODING
        and not references
        and not _last_file(history)
    ):
        ambiguities.append(
            Ambiguity(
                kind="missing_target",
                question=(
                    "Which file or project should I read? A read-only run "
                    "still needs a target."
                ),
                detail=("read-only constraint with no file, path or prior artifact"),
            )
        )

    # De-duplicate and cap: a wall of questions is worse than one good one.
    seen: set[str] = set()
    unique: List[Ambiguity] = []
    for item in ambiguities:
        if item.kind in seen:
            continue
        seen.add(item.kind)
        unique.append(item)
    unique = unique[:MAX_AMBIGUITIES]

    return Understanding(
        goal=text,
        intent=intent,
        secondary_intents=secondary,
        requirements=requirements,
        constraints=constraints,
        references=references,
        ambiguities=unique,
        signals=signals,
        source="heuristic",
    )


__all__ = [
    "INTENT_BROWSER",
    "INTENT_CHAT",
    "INTENT_CODING",
    "INTENT_MEMORY",
    "INTENT_RESEARCH",
    "INTENT_WORKFLOW",
    "INTENTS",
    "Ambiguity",
    "Constraint",
    "Reference",
    "Understanding",
    "understand",
]
