"""Browser accessibility tree extraction tool.

Extracts a structured, text representation of the current page so a model can
see roles, names, values and states instead of raw HTML. Used by agents on
WebArena-family benchmarks.

Two backends, because the Playwright API for this changed underneath the tool:
``Page.accessibility`` was removed in newer Playwright releases, which made this
tool fail on every call with ``'Page' object has no attribute 'accessibility'``.
The tool therefore asks the legacy API first and falls back to
``Locator.aria_snapshot()``, which is the supported replacement.

The output is not independently verified, and this tool does not claim it is:
re-rendering an accessibility tree and comparing it with itself would prove
nothing about the page. Tools whose claims *can* be re-observed live in
``openjarvis.tools.browser``.
"""

from __future__ import annotations

from typing import Any, Tuple

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

# Re-use the shared browser session from the browser module.
# This is imported at module level so tests can patch
# ``openjarvis.tools.browser_axtree._session``.
try:
    from openjarvis.tools.browser import _browser_evidence, _failure_category, _session
except Exception:  # pragma: no cover — optional dependency
    _session = None  # type: ignore[assignment]
    _browser_evidence = None  # type: ignore[assignment]

    def _failure_category(exc: BaseException) -> str:  # type: ignore[misc]
        return "tool_error"


@ToolRegistry.register("browser_axtree")
class BrowserAXTreeTool(BaseTool):
    """Extract the accessibility tree from the current browser page."""

    tool_id = "browser_axtree"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_axtree",
            description=(
                "Extract the accessibility tree from the current browser page. "
                "Returns a structured text representation with element roles, "
                "names, values, and states. More structured than raw HTML."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "max_depth": {
                        "type": "integer",
                        "description": "Maximum tree depth to traverse. Default: 10.",
                    },
                },
            },
            category="browser",
            required_capabilities=["network:fetch"],
            timeout_seconds=30.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        max_depth = params.get("max_depth", 10)
        try:
            max_depth = max(1, int(max_depth))
        except (TypeError, ValueError):
            max_depth = 10

        if _session is None:
            return ToolResult(
                tool_name="browser_axtree",
                content="Browser session not available.",
                success=False,
            )

        try:
            # The session owns one thread and this is a Playwright call, so it
            # goes through ``run`` like every other browser action.
            text, node_count, backend = _session.run(
                lambda: self._extract(max_depth)
            )
        except ImportError as exc:
            return ToolResult(
                tool_name="browser_axtree",
                content=f"Playwright not installed: {exc}",
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except AttributeError:
            return ToolResult(
                tool_name="browser_axtree",
                content="Browser session not available.",
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except Exception as exc:  # noqa: BLE001 - report, never raise
            return ToolResult(
                tool_name="browser_axtree",
                content=f"AX tree extraction error: {exc}",
                success=False,
                metadata={"failure_category": _failure_category(exc)},
            )

        if not text:
            return ToolResult(
                tool_name="browser_axtree",
                content="No accessibility tree available.",
                success=False,
            )

        metadata: dict[str, Any] = {"node_count": node_count, "backend": backend}
        if _browser_evidence is not None:
            current_url = ""
            try:
                current_url = _session.current_url() if _session is not None else ""
            except Exception:  # noqa: BLE001 - evidence must never fail the call
                current_url = ""
            metadata["browser_evidence"] = _browser_evidence(
                url=current_url,
                action="axtree",
                text=text,
                node_count=node_count,
            )
        return ToolResult(
            tool_name="browser_axtree",
            content=text,
            success=True,
            metadata=metadata,
        )

    @staticmethod
    def _extract(max_depth: int) -> Tuple[str, int, str]:
        """Return ``(text, node_count, backend)`` for the live page.

        Runs on the session's owning thread. Raises ``ImportError`` when there
        is no backend at all, which the caller turns into a tool-unavailable
        result.
        """
        page = _session.page  # type: ignore[union-attr]

        # Legacy API. Still present on older Playwright and on the mock doubles
        # the unit tests use, so it is tried first rather than deleted.
        accessibility = getattr(page, "accessibility", None)
        if accessibility is not None:
            snapshot = accessibility.snapshot()
            if not snapshot:
                return "", 0, "legacy-accessibility"
            return (
                _format_axtree(snapshot, max_depth=max_depth),
                _count_nodes(snapshot),
                "legacy-accessibility",
            )

        # Current API: an ARIA snapshot of the body, as indented YAML.
        locator = page.locator("body")
        aria_snapshot = getattr(locator, "aria_snapshot", None)
        if not callable(aria_snapshot):
            raise AttributeError(
                "neither Page.accessibility nor Locator.aria_snapshot is available"
            )
        raw = str(aria_snapshot() or "")
        text = _trim_aria_depth(raw, max_depth)
        if not text:
            return "", 0, "aria_snapshot"
        return text, _count_aria_nodes(text), "aria_snapshot"


def _format_axtree(
    node: dict,
    depth: int = 0,
    max_depth: int = 10,
) -> str:
    """Format an accessibility tree node as indented text."""
    if depth >= max_depth:
        return ""

    indent = "  " * depth
    role = node.get("role", "unknown")
    name = node.get("name", "")
    value = node.get("value", "")

    parts = [f"{indent}[{role}]"]
    if name:
        parts.append(f' "{name}"')
    if value:
        parts.append(f" value={value}")

    line = "".join(parts)
    lines = [line]

    for child in node.get("children", []):
        child_text = _format_axtree(child, depth + 1, max_depth)
        if child_text:
            lines.append(child_text)

    return "\n".join(lines)


def _count_nodes(node: dict) -> int:
    """Count total nodes in the accessibility tree."""
    count = 1
    for child in node.get("children", []):
        count += _count_nodes(child)
    return count


def _trim_aria_depth(text: str, max_depth: int) -> str:
    """Keep ARIA snapshot lines up to *max_depth*.

    ``aria_snapshot`` indents two spaces per level, so the same depth cap the
    dict formatter applies can be reproduced on the text form.
    """
    limit = max(0, (max_depth - 1) * 2)
    kept: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent <= limit:
            kept.append(line)
    return "\n".join(kept)


def _count_aria_nodes(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


__all__ = ["BrowserAXTreeTool"]
