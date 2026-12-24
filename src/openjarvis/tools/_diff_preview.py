"""Unified-diff previews for filesystem write tools.

A write tool that can only act has no safe way to answer "what would this
change?".  The same computation that produces the new bytes can also produce a
diff, and that diff is what a preview/confirmation step needs.  Keeping it here
means ``file_write`` and ``apply_patch`` describe changes the same way.
"""

from __future__ import annotations

import difflib

#: Bounded because a preview crosses into logs and receipts.  A truncated diff
#: says so; it never pretends to be complete.
MAX_DIFF_CHARS = 8000


def diff_stat(before: str, after: str) -> tuple[int, int]:
    """Return ``(lines_added, lines_removed)`` between two texts."""
    added = removed = 0
    for line in difflib.unified_diff(
        before.splitlines(), after.splitlines(), lineterm=""
    ):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def unified_diff(
    label: str,
    before: str,
    after: str,
    *,
    context: int = 3,
) -> str:
    """Return a unified diff for display, truncated with an explicit marker."""
    text = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{label}",
            tofile=f"b/{label}",
            n=context,
        )
    )
    if len(text) > MAX_DIFF_CHARS:
        return text[:MAX_DIFF_CHARS] + "\n... [diff truncated]\n"
    return text


def preview_result(
    *,
    label: str,
    before: str,
    after: str,
    would_create: bool,
    max_diff_chars: int = MAX_DIFF_CHARS,
) -> tuple[str, dict[str, object]]:
    """Return ``(summary, metadata)`` describing an unwritten change."""
    added, removed = diff_stat(before, after)
    diff = unified_diff(label, before, after)
    if len(diff) > max_diff_chars:
        diff = diff[:max_diff_chars] + "\n... [diff truncated]\n"
    if would_create:
        summary = (
            f"Preview only: would create {label} "
            f"({added} line(s) added); nothing was written."
        )
    elif not diff:
        summary = f"Preview only: {label} already matches; nothing would change."
    else:
        summary = (
            f"Preview only: would change {label} "
            f"(+{added}/-{removed}); nothing was written."
        )
    metadata: dict[str, object] = {
        "path": label,
        "preview": True,
        "diff": diff,
        "lines_added": added,
        "lines_removed": removed,
        "would_create": would_create,
        "would_change": would_create or bool(diff),
    }
    return summary, metadata


__all__ = ["MAX_DIFF_CHARS", "diff_stat", "preview_result", "unified_diff"]
