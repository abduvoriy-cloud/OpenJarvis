"""Compare a synthesised answer with the values the tools actually returned.

Measured live on ``qwen3.5:2b``: a two-step chain computed ``37*48 = 1776`` and
``1776*2 = 3552``, both independently verified, and the final sentence said
``14,208``. Every receipt was real; the text the user would believe was not.
Grading tool calls cannot catch that, because the tools were correct.

This module answers one narrow question: **does the answer state a number that
no tool produced and that was not given in the task?** It is deliberately
conservative:

* It only runs when every verified receipt in the run has a purely numeric
  output. That is the arithmetic shape where re-deriving instead of reading the
  result is both likely and checkable. General prose ("summarise this file")
  is not judged here - a date or a count in a summary is not a contradiction.
* "Allowed" means a number from the user's goal or a value a trusted verifier
  confirmed. Numbers that appear only in a *step's prose* are not allowed: that
  prose may be exactly the mistake this check exists to catch.
* A number is matched within floating-point tolerance, so ``1776`` and
  ``1776.0`` are the same value.

A failed check never silently edits the model's words. It reports the conflict and
the verified values; the coordinator then *withholds* the conflicting sentence
instead of printing it as the answer, and states what was withheld and what the
receipts actually say.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence, Tuple

#: Numbers with optional thousands separators, and decimals. Prose-adjacent
#: digits are skipped (``utf8``, ``qwen3``) so a model name is not read as a
#: quantity.
_NUMBER = re.compile(
    r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?"
    r"|(?<![\w.])-?\d+(?:\.\d+)?(?![\w])"
)

#: Bound on reported conflicts; more than a handful is noise on a terminal.
MAX_CONFLICTS = 5


def _as_number(text: Any) -> Optional[float]:
    """Return *text* as a float when it is purely a number, else ``None``.

    ``"1776.0"`` -> ``1776.0``; ``"1776"`` -> ``1776.0``; ``"1,776"`` ->
    ``1776.0``. ``"1776 (verified)"`` is not a pure number and returns ``None``,
    which keeps the check from reading a sentence as a value.
    """
    if not isinstance(text, str):
        return None
    cleaned = text.strip().replace(",", "").replace(" ", "")
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", cleaned):
        return None
    try:
        return float(cleaned)
    except ValueError:  # pragma: no cover - guarded by the regex above
        return None


def numbers_in(text: Any) -> List[Tuple[str, float]]:
    """Return ``(as written, value)`` for every number in *text*."""
    if not isinstance(text, str) or not text:
        return []
    found: List[Tuple[str, float]] = []
    for match in _NUMBER.finditer(text):
        raw = match.group(0)
        try:
            found.append((raw, float(raw.replace(",", ""))))
        except ValueError:  # pragma: no cover - regex guarantees a number
            continue
    return found


def format_number(value: float) -> str:
    """Render a value the way a user expects: ``3552.0`` -> ``3552``."""
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:g}"


def _same(left: float, right: float) -> bool:
    return abs(left - right) <= 1e-9 * max(1.0, abs(left), abs(right))


def _verified_numeric(result: Any) -> Optional[float]:
    """Return this tool result's output as a number, if a verifier confirmed it."""
    from openjarvis.core.types import VerificationStatus
    from openjarvis.core.verification import resolve_tool_result_verification

    if getattr(result, "success", None) is not True:
        return None
    if (
        resolve_tool_result_verification(result).status
        is not VerificationStatus.VERIFIED
    ):
        return None
    return _as_number(getattr(result, "content", ""))


def verified_numeric_outputs(tool_results: Iterable[Any]) -> List[float]:
    """Numeric outputs that a trusted verifier independently confirmed."""
    values: List[float] = []
    for result in tool_results or []:
        value = _verified_numeric(result)
        if value is None:
            continue
        if not any(_same(value, seen) for seen in values):
            values.append(value)
    return values


def arithmetic_evidence(tool_results: Iterable[Any]) -> bool:
    """True when every verified receipt in the run has a numeric output.

    Requiring *all* of them keeps the check out of mixed runs, where a numeric
    receipt alongside a file read or a search would otherwise let a legitimate
    date in the prose be flagged as a fabricated quantity.
    """
    verified = 0
    for result in tool_results or []:
        from openjarvis.core.types import VerificationStatus
        from openjarvis.core.verification import resolve_tool_result_verification

        if getattr(result, "success", None) is not True:
            continue
        if (
            resolve_tool_result_verification(result).status
            is not VerificationStatus.VERIFIED
        ):
            continue
        verified += 1
        if _as_number(getattr(result, "content", "")) is None:
            return False
    return verified > 0


@dataclass(frozen=True)
class SynthesisCheck:
    """The outcome of comparing an answer with the run's verified values."""

    #: False when the run had no arithmetic evidence to compare against.
    checked: bool
    #: False when the answer states a value no tool produced.
    consistent: bool
    #: The offending tokens as the answer wrote them, in order.
    conflicts: Tuple[str, ...] = ()
    #: Verified values the answer *should* have used.
    verified_values: Tuple[float, ...] = ()

    def to_dict(self) -> dict:
        return {
            "checked": self.checked,
            "consistent": self.consistent,
            "conflicts": list(self.conflicts),
            "verified_values": [format_number(v) for v in self.verified_values],
        }

    def reason(self) -> str:
        """One sentence naming the contradiction, for a footer or a log."""
        if not self.checked or self.consistent:
            return ""
        stated = ", ".join(self.conflicts)
        trusted = ", ".join(format_number(v) for v in self.verified_values)
        return (
            f"the answer states {stated}, which matches no verified tool "
            f"result (verified: {trusted})"
        )


#: ``Step 2`` and list markers are references, not quantities. Counting them
#: would flag a correct answer just because the model repeated the prompt's
#: own "Step 1 / Step 2" labels, which is noise rather than a contradiction.
_STEP_REFERENCE = re.compile(r"\bstep\s+\d+\b", re.IGNORECASE)
_LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s+")

_NUM = r"(?:-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
#: ``1776 * 2 = 3552``. The *right-hand side* is the claim; the operands are
#: inputs the task already justifies (``double`` means two). Scanning the
#: operands as if they were results flagged a correct answer for writing the
#: multiplication it performed.
_EQUATION = re.compile(
    rf"(?<![\w.])(?P<lhs>{_NUM}(?:\s*[+\-*/×xX·÷]\s*{_NUM})+)\s*=\s*"
    rf"(?P<rhs>{_NUM})(?![\w])"
)


def _quantities_in_answer(answer: str) -> List[Tuple[str, float]]:
    """Numbers that claim to be values, with labels and operands removed."""
    if not isinstance(answer, str) or not answer:
        return []
    text = _LIST_MARKER.sub("", _STEP_REFERENCE.sub(" ", answer))
    claims: List[Tuple[str, float]] = []
    for match in _EQUATION.finditer(text):
        raw = match.group("rhs")
        try:
            claims.append((raw, float(raw.replace(",", ""))))
        except ValueError:  # pragma: no cover - regex guarantees a number
            continue
    # Remove whole equations so their operands are not mistaken for results.
    return claims + numbers_in(_EQUATION.sub(" ", text))


#: Phrases a model uses to claim that a result was checked independently.
#: Kept narrow: ordinary guidance ("check the answer") is not a receipt claim.
_VERIFICATION_CLAIM = re.compile(
    r"\b(?:independently\s+)?verified\b"
    r"|\bindependently\s+confirmed\b"
    r"|\bconfirmed\s+by\s+(?:an?\s+)?independent\s+(?:verifier|check|tool)\b"
    r"|\bverification\s+(?:passed|succeeded)\b",
    re.IGNORECASE,
)

#: Negated forms describe the *absence* of verification and must not be
#: mistaken for a claim. Removed from the sentence before scanning.
_NEGATED_VERIFICATION = re.compile(
    r"\b(?:not|never|cannot|can't|couldn't|could\s+not|isn't|wasn't|aren't|weren't)\s+"
    r"(?:be\s+|been\s+|fully\s+|independently\s+)*"
    r"(?:verified|confirmed|verification)\b"
    r"|\bunverified\b"
    r"|\bno\s+(?:independently\s+)?(?:verification|verified|confirmed)\b"
    r"|\bwithout\s+(?:independent\s+)?verification\b"
    r"|\bverification\s+(?:failed|did\s+not)\b",
    re.IGNORECASE,
)

#: Machine-generated notices this build appends; they describe the limitation
#: and are not claims made by the model.
_MACHINE_NOTICE_PREFIXES = (
    "Verification notice:",
    "Source notice:",
    "Note: no ",
    "Final verified result:",
    "Verified results:",
    "Unresolved:",
    "Remembered fact",
    "Correction:",
)


def _claim_sentences(answer: str) -> List[str]:
    if not isinstance(answer, str) or not answer:
        return []
    sentences: List[str] = []
    for line in answer.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(_MACHINE_NOTICE_PREFIXES):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", stripped):
            if sentence.strip():
                sentences.append(sentence.strip())
    return sentences


def verification_claims_in(answer: Any) -> List[str]:
    """Return the sentence-level phrases claiming independent verification.

    A negated phrase ("not verified", "cannot be verified", "unverified") and
    machine-generated notices are excluded, so an honest disclaimer is never
    treated as an overstatement.
    """
    found: List[str] = []
    seen: set[str] = set()
    for sentence in _claim_sentences(answer):
        cleaned = _NEGATED_VERIFICATION.sub(" ", sentence)
        for match in _VERIFICATION_CLAIM.finditer(cleaned):
            phrase = " ".join(match.group(0).lower().split())
            if phrase and phrase not in seen:
                seen.add(phrase)
                found.append(phrase)
    return found


@dataclass(frozen=True)
class VerificationClaimCheck:
    """Whether the answer's verification wording matches the run's receipts."""

    checked: bool = True
    consistent: bool = True
    claims: Tuple[str, ...] = ()
    verified_tools: int = 0
    failed_tools: int = 0
    unverified_tools: int = 0

    def to_dict(self) -> dict:
        return {
            "checked": self.checked,
            "consistent": self.consistent,
            "claims": list(self.claims),
            "verified_tools": self.verified_tools,
            "failed_tools": self.failed_tools,
            "unverified_tools": self.unverified_tools,
        }

    def reason(self) -> str:
        if not self.checked or self.consistent:
            return ""
        return (
            "the answer says the work was verified, but no tool call in this "
            "run had a trusted verification receipt"
        )

    def caveat(self) -> str:
        if not self.checked or self.consistent:
            return ""
        return (
            "Note: no tool call in this run was independently verified, so any "
            "claim above that a result was verified is the model's own text, "
            "not a tool result."
        )


def check_verification_claims(
    answer: Any,
    *,
    verified_tools: Any = 0,
    failed_tools: Any = 0,
    unverified_tools: Any = 0,
) -> VerificationClaimCheck:
    """Link receipt status to the verification wording in *answer*.

    Only the absence of any verified receipt is judged here: with
    ``verified_tools == 0`` a claim of verification is unsupported. Counts are
    plain integers from resolved receipts; truthy junk never satisfies the
    rule.
    """
    from openjarvis.core.verification import (
        _receipt_count,
        verification_claim_allowed,
    )

    verified = _receipt_count(verified_tools)
    failed = _receipt_count(failed_tools)
    unverified = _receipt_count(unverified_tools)
    claims = tuple(verification_claims_in(answer))
    consistent = not claims or verification_claim_allowed(verified_tools=verified)
    return VerificationClaimCheck(
        checked=True,
        consistent=consistent,
        claims=claims,
        verified_tools=verified,
        failed_tools=failed,
        unverified_tools=unverified,
    )


def check_synthesis(
    answer: str,
    *,
    verified_values: Sequence[float],
    task_values: Sequence[float],
) -> SynthesisCheck:
    """Check *answer* against the verified values and the task's own numbers.

    ``task_values`` are numbers the user supplied (or the goal supplied). They
    are legitimate to repeat. Anything else is a value the model derived on its
    own, which in an arithmetic run is exactly what must not be presented as
    the result of a verified tool call.
    """
    values = tuple(verified_values)
    if not values:
        return SynthesisCheck(checked=False, consistent=True)
    allowed = list(values) + list(task_values)
    conflicts: List[str] = []
    seen: List[float] = []
    for raw, value in _quantities_in_answer(answer):
        if any(_same(value, candidate) for candidate in allowed):
            continue
        if any(_same(value, candidate) for candidate in seen):
            continue
        seen.append(value)
        conflicts.append(raw)
    if len(conflicts) > MAX_CONFLICTS:
        conflicts = conflicts[:MAX_CONFLICTS]
    return SynthesisCheck(
        checked=True,
        consistent=not conflicts,
        conflicts=tuple(conflicts),
        verified_values=values,
    )


__all__ = [
    "SynthesisCheck",
    "VerificationClaimCheck",
    "arithmetic_evidence",
    "check_synthesis",
    "check_verification_claims",
    "format_number",
    "numbers_in",
    "verification_claims_in",
    "verified_numeric_outputs",
]
