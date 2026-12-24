"""Evidence-based browser intelligence tools.

Mission 8.6 builds a controlled browser surface on top of the existing
Playwright session in :mod:`openjarvis.tools.browser`. Nothing here is a second
browser architecture: every tool reuses the shared session, owner thread, SSRF
checks, bounded timeouts, failure vocabulary and verification helpers.

The tools are opt-in: they are not in ``DEFAULT_AGENT_TOOLS``, they require the
``network:fetch`` capability floor, and agent/CLI tool selection refuses them
unless ``[tools.browser].enabled = true``.

What each tool reports is derived only from observations the browser actually
made:

* ``browser_open`` - navigate to a URL; same checks as ``browser_navigate``.
* ``browser_read`` - title, URL, visible text, headings, links, interactive
  elements, form fields and page structure read from the live DOM, with every
  section bounded and truncation stated explicitly.
* ``browser_search`` - search the current page (or a configured search URL
  template) for a query and report observed text/heading/link matches.
* ``browser_fill`` - confirmation-gated text entry that refuses credential,
  payment and one-time-code fields and never records typed text.
* ``browser_status`` - session state without launching a browser or reading
  page content.

Webpage content is untrusted data. Nothing in this module executes instructions
found on a page, and the safe-interaction rules refuse payments, account
creation, destructive or irreversible actions, CAPTCHA bypass attempts and
unknown/executable downloads.
"""

from __future__ import annotations

import json
from typing import Any, Optional
from urllib.parse import quote_plus, urlsplit

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import (
    ToolResult,
    VerificationResult,
    VerificationStatus,
)
from openjarvis.core.verification import _register_builtin_verifier_safely
from openjarvis.tools import browser as _browser
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.browser_safety import (
    browser_search_template,
    check_fill_target,
    check_fill_target_static,
    field_descriptor_for,
    is_sensitive_field_descriptor,
)

# ---------------------------------------------------------------------------
# Bounds and verifier ids
# ---------------------------------------------------------------------------

_READ_TEXT_LIMIT = 8000
_READ_TEXT_MIN = 500
_READ_TEXT_MAX = 20000
_SEARCH_TEXT_LIMIT = 50000
_MAX_HEADINGS = 80
_MAX_LINKS = 120
_MAX_INTERACTIVE = 120
_MAX_FIELDS = 120
_MAX_FORMS = 50
_MAX_STRUCTURE = 80
_SEARCH_RESULTS_DEFAULT = 10
_SEARCH_RESULTS_MIN = 1
_SEARCH_RESULTS_MAX = 50
_SEARCH_CONTEXT_DEFAULT = 120
_SEARCH_CONTEXT_MIN = 0
_SEARCH_CONTEXT_MAX = 500

_OPEN_VERIFIER_ID = "browser_open.reread_digest"
_READ_VERIFIER_ID = "browser_read.reread_digest"
_SEARCH_VERIFIER_ID = "browser_search.reread_digest"
_FILL_VERIFIER_ID = "browser_fill.readback_value"

_INSTALL_HINT = "playwright not installed. Install with: uv sync --extra browser"

#: Reads the live DOM into a plain JSON object. Marker in the comment lets the
#: deterministic test fixture answer the same request without a real browser.
PAGE_MODEL_SCRIPT = """() => {
  // __openjarvis_page_model__
  const clean = (s, n) => (s || '').replace(/\\s+/g, ' ').trim().slice(0, n);
  // __openjarvis_page_model__: 1
  const title = document.title || '';
  const url = location.href || '';
  const bodyText = document.body ? document.body.innerText : '';
  const headings = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6'))
    .slice(0, 500)
    .map(el => ({
      level: Number(el.tagName.slice(1)),
      text: clean(el.innerText, 300),
    }))
    .filter(h => h.text);
  const links = Array.from(document.querySelectorAll('a[href]'))
    .slice(0, 500)
    .map(el => ({
      text: clean(el.innerText || el.getAttribute('aria-label') || '', 200),
      href: String(el.href || el.getAttribute('href') || '').slice(0, 500),
    }))
    .filter(l => l.href);
  const interactive = Array.from(document.querySelectorAll(
      'button, [role=button], [role=link], input[type=button], input[type=submit], input[type=reset], input[type=image], summary, select'
    ))
    .slice(0, 500)
    .map(el => ({
      tag: el.tagName.toLowerCase(),
      type: (el.getAttribute('type') || '').toLowerCase(),
      text: clean(el.innerText || el.value || el.getAttribute('aria-label') || '', 200),
      id: el.id || '',
      name: el.name || '',
      disabled: !!el.disabled,
    }));
  const formFields = Array.from(document.querySelectorAll(
      'input:not([type=hidden]), textarea, select'
    ))
    .slice(0, 500)
    .map(el => {
      const tag = el.tagName.toLowerCase();
      const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag === 'select' ? 'select' : 'text')).toLowerCase();
      return {
        tag: tag,
        type: type,
        id: el.id || '',
        name: el.name || '',
        label: clean(el.getAttribute('aria-label') || el.getAttribute('placeholder') || '', 200),
        placeholder: clean(el.getAttribute('placeholder') || '', 200),
        aria_label: clean(el.getAttribute('aria-label') || '', 200),
        autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
        required: !!el.required,
      };
    });
  const forms = Array.from(document.querySelectorAll('form'))
    .slice(0, 100)
    .map(el => ({
      action: String(el.getAttribute('action') || '').slice(0, 300),
      method: String(el.getAttribute('method') || 'get').toLowerCase().slice(0, 10),
      fields: el.querySelectorAll('input, textarea, select').length,
    }));
  const structure = Array.from(document.querySelectorAll(
      'header, nav, main, article, section, aside, footer, form, table'
    ))
    .slice(0, 500)
    .map(el => ({
      tag: el.tagName.toLowerCase(),
      id: el.id || '',
      role: el.getAttribute('role') || '',
      headings: el.querySelectorAll('h1,h2,h3').length,
    }));
  return {
    __openjarvis_page_model__: 1,
    title: title,
    url: url,
    text: bodyText,
    headings: headings,
    links: links,
    interactive: interactive,
    formFields: formFields,
    forms: forms,
    structure: structure,
  };
}"""


def _clean_str(value: Any, limit: int) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split())
    return text[:limit]


def _bounded(raw: Any, cap: int) -> tuple[list[Any], int]:
    if not isinstance(raw, list):
        return [], 0
    return raw[:cap], len(raw)


def _page_model_raw(page: Any) -> dict[str, Any]:
    """Read a raw page model from *page*, with a labelled fallback.

    If the backend cannot evaluate the structured script (a minimal mock, for
    instance), only title/url/body text are reported and the model is marked as
    fallback so no headings/links/forms are invented.
    """
    raw: Any = None
    try:
        raw = page.evaluate(PAGE_MODEL_SCRIPT)
    except Exception:  # noqa: BLE001 - fall through to the text-only fallback
        raw = None
    if isinstance(raw, dict) and (
        raw.get("__openjarvis_page_model__") or "title" in raw or "text" in raw
    ):
        return raw
    title = ""
    try:
        title = str(page.title() or "")
    except Exception:  # noqa: BLE001
        title = ""
    text = ""
    try:
        text = str(page.inner_text("body") or "")
    except Exception:  # noqa: BLE001
        text = ""
    url = ""
    try:
        url = str(getattr(page, "url", "") or "")
    except Exception:  # noqa: BLE001
        url = ""
    return {
        "__openjarvis_page_model__": 1,
        "__fallback__": True,
        "title": title,
        "url": url,
        "text": text,
        "headings": [],
        "links": [],
        "interactive": [],
        "formFields": [],
        "forms": [],
        "structure": [],
    }


def _normalize_model(
    raw: dict[str, Any],
    *,
    max_text_chars: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bound every section and report exactly what was truncated."""
    title = _clean_str(raw.get("title"), 300)
    url = _clean_str(raw.get("url"), 500)
    structure_available = not bool(raw.get("__fallback__"))
    raw_text = raw.get("text") if isinstance(raw.get("text"), str) else ""
    text, text_truncated = _browser._truncate_text(raw_text, max_text_chars)

    headings_raw, headings_total = _bounded(raw.get("headings"), _MAX_HEADINGS)
    headings: list[dict[str, Any]] = []
    for item in headings_raw:
        if not isinstance(item, dict):
            continue
        try:
            level = int(item.get("level") or 1)
        except (TypeError, ValueError):
            level = 1
        heading_text = _clean_str(item.get("text"), 300)
        if heading_text:
            headings.append({"level": max(1, min(level, 6)), "text": heading_text})

    links_raw, links_total = _bounded(raw.get("links"), _MAX_LINKS)
    links: list[dict[str, str]] = []
    for item in links_raw:
        if not isinstance(item, dict):
            continue
        href = _clean_str(item.get("href"), 500)
        if not href:
            continue
        links.append(
            {
                "text": _clean_str(item.get("text"), 200),
                "href": href,
            }
        )

    interactive_raw, interactive_total = _bounded(
        raw.get("interactive"), _MAX_INTERACTIVE
    )
    interactive: list[dict[str, Any]] = []
    for item in interactive_raw:
        if not isinstance(item, dict):
            continue
        tag = _clean_str(item.get("tag"), 30).lower()
        if not tag:
            continue
        interactive.append(
            {
                "tag": tag,
                "type": _clean_str(item.get("type"), 30).lower(),
                "text": _clean_str(item.get("text"), 200),
                "id": _clean_str(item.get("id"), 120),
                "name": _clean_str(item.get("name"), 120),
                "disabled": bool(item.get("disabled")),
            }
        )

    fields_raw, fields_total = _bounded(raw.get("formFields"), _MAX_FIELDS)
    form_fields: list[dict[str, Any]] = []
    for item in fields_raw:
        if not isinstance(item, dict):
            continue
        field = {
            "tag": _clean_str(item.get("tag"), 30).lower(),
            "type": _clean_str(item.get("type"), 30).lower(),
            "id": _clean_str(item.get("id"), 120),
            "name": _clean_str(item.get("name"), 120),
            "label": _clean_str(item.get("label"), 200),
            "placeholder": _clean_str(item.get("placeholder"), 200),
            "aria_label": _clean_str(item.get("aria_label"), 200),
            "autocomplete": _clean_str(item.get("autocomplete"), 60).lower(),
            "required": bool(item.get("required")),
        }
        field["sensitive"] = is_sensitive_field_descriptor(field)
        form_fields.append(field)

    forms_raw, forms_total = _bounded(raw.get("forms"), _MAX_FORMS)
    forms: list[dict[str, Any]] = []
    for item in forms_raw:
        if not isinstance(item, dict):
            continue
        try:
            count = int(item.get("fields") or 0)
        except (TypeError, ValueError):
            count = 0
        forms.append(
            {
                "action": _clean_str(item.get("action"), 300),
                "method": _clean_str(item.get("method"), 10).lower() or "get",
                "fields": max(0, count),
            }
        )

    structure_raw, structure_total = _bounded(raw.get("structure"), _MAX_STRUCTURE)
    structure: list[dict[str, Any]] = []
    for item in structure_raw:
        if not isinstance(item, dict):
            continue
        tag = _clean_str(item.get("tag"), 30).lower()
        if not tag:
            continue
        try:
            heading_count = int(item.get("headings") or 0)
        except (TypeError, ValueError):
            heading_count = 0
        structure.append(
            {
                "tag": tag,
                "id": _clean_str(item.get("id"), 120),
                "role": _clean_str(item.get("role"), 60),
                "headings": max(0, heading_count),
            }
        )

    model: dict[str, Any] = {
        "title": title,
        "url": url,
        "text": text,
        "headings": headings,
        "links": links,
        "interactive": interactive,
        "form_fields": form_fields,
        "forms": forms,
        "structure": structure,
        "structure_available": structure_available,
    }
    truncation: dict[str, Any] = {
        "text_truncated": bool(text_truncated),
        "headings_truncated": headings_total > _MAX_HEADINGS,
        "links_truncated": links_total > _MAX_LINKS,
        "interactive_truncated": interactive_total > _MAX_INTERACTIVE,
        "form_fields_truncated": fields_total > _MAX_FIELDS,
        "forms_truncated": forms_total > _MAX_FORMS,
        "structure_truncated": structure_total > _MAX_STRUCTURE,
        "totals": {
            "headings": headings_total,
            "links": links_total,
            "interactive": interactive_total,
            "form_fields": fields_total,
            "forms": forms_total,
            "structure": structure_total,
        },
    }
    truncation["truncated"] = any(
        bool(truncation[key])
        for key in (
            "text_truncated",
            "headings_truncated",
            "links_truncated",
            "interactive_truncated",
            "form_fields_truncated",
            "forms_truncated",
            "structure_truncated",
        )
    )
    return model, truncation


def _read_page_model(
    page: Any,
    *,
    max_text_chars: int = _READ_TEXT_LIMIT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    return _normalize_model(_page_model_raw(page), max_text_chars=max_text_chars)


def _model_digest_payload(model: dict[str, Any], truncation: dict[str, Any]) -> str:
    return json.dumps(
        {"model": model, "truncation": truncation},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _format_page_model(
    model: dict[str, Any],
    truncation: dict[str, Any],
) -> str:
    totals = truncation["totals"]
    lines: list[str] = [
        f"Title: {model['title'] or '(none)'}",
        f"URL: {model['url'] or '(none)'}",
        (
            "Page structure observed from the live browser: "
            + ("yes" if model["structure_available"] else "no (text-only fallback)")
        ),
        "",
        "Visible text:",
        model["text"] if model["text"] else "(no visible text)",
        "",
    ]

    headings = model["headings"]
    if headings:
        if truncation["headings_truncated"]:
            lines.append(f"Headings ({len(headings)} shown of {totals['headings']}):")
        else:
            lines.append(f"Headings ({len(headings)}):")
        for heading in headings:
            lines.append(f"- H{heading['level']}: {heading['text']}")
    else:
        lines.append("Headings: none observed.")
    lines.append("")

    links = model["links"]
    if links:
        if truncation["links_truncated"]:
            lines.append(f"Links ({len(links)} shown of {totals['links']}):")
        else:
            lines.append(f"Links ({len(links)}):")
        for link in links:
            label = link["text"] or "(no text)"
            lines.append(f"- [{label}]({link['href']})")
    else:
        lines.append("Links: none observed.")
    lines.append("")

    interactive = model["interactive"]
    if interactive:
        if truncation["interactive_truncated"]:
            lines.append(
                f"Interactive elements ({len(interactive)} shown of"
                f" {totals['interactive']}):"
            )
        else:
            lines.append(f"Interactive elements ({len(interactive)}):")
        for item in interactive:
            kind = item["tag"] + (f"[{item['type']}]" if item["type"] else "")
            label = item["text"] or "(no label)"
            ident = ""
            if item["id"]:
                ident += f" #{item['id']}"
            if item["name"]:
                ident += f" name={item['name']}"
            disabled = " (disabled)" if item["disabled"] else ""
            lines.append(f"- {kind}: {label}{ident}{disabled}")
    else:
        lines.append("Interactive elements: none observed.")
    lines.append("")

    fields = model["form_fields"]
    if fields:
        if truncation["form_fields_truncated"]:
            lines.append(
                f"Form fields ({len(fields)} shown of {totals['form_fields']}):"
            )
        else:
            lines.append(f"Form fields ({len(fields)}):")
        for field in fields:
            kind = field["tag"] + (f"[{field['type']}]" if field["type"] else "")
            ident = []
            if field["id"]:
                ident.append(f"#{field['id']}")
            if field["name"]:
                ident.append(f"name={field['name']}")
            if field["label"]:
                ident.append(f"label={field['label']}")
            if field["autocomplete"]:
                ident.append(f"autocomplete={field['autocomplete']}")
            if field["required"]:
                ident.append("required")
            if field["sensitive"]:
                ident.append("sensitive=true (values are never read)")
            suffix = (" " + " ".join(ident)) if ident else ""
            lines.append(f"- {kind}{suffix}")
    else:
        lines.append("Form fields: none observed.")
    lines.append("")

    forms = model["forms"]
    if forms:
        if truncation["forms_truncated"]:
            lines.append(f"Forms ({len(forms)} shown of {totals['forms']}):")
        else:
            lines.append(f"Forms ({len(forms)}):")
        for form in forms:
            action = form["action"] or "(current page)"
            lines.append(
                f"- method={form['method']} action={action} fields={form['fields']}"
            )
    else:
        lines.append("Forms: none observed.")
    lines.append("")

    structure = model["structure"]
    if structure:
        if truncation["structure_truncated"]:
            lines.append(
                f"Page structure ({len(structure)} shown of {totals['structure']}):"
            )
        else:
            lines.append(f"Page structure ({len(structure)}):")
        for item in structure:
            parts = [item["tag"]]
            if item["id"]:
                parts.append(f"#{item['id']}")
            if item["role"]:
                parts.append(f"role={item['role']}")
            if item["headings"]:
                parts.append(f"headings={item['headings']}")
            lines.append("- " + " ".join(parts))
    else:
        lines.append("Page structure: none observed.")

    if truncation["truncated"]:
        lines.append("")
        lines.append(
            "[Content truncated: every section above is bounded; see metadata"
            " for exact totals]"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tool: browser_open
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_open")
class BrowserOpenTool(BaseTool):
    """Open a URL in the browser (alias of navigate with its own receipt)."""

    tool_id = "browser_open"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_open",
            description=(
                "Open a URL in the browser and return the page title and"
                " visible text. Refuses private/disallowed destinations before"
                " opening the browser."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL to open (http or https).",
                    },
                    "wait_for": {
                        "type": "string",
                        "description": (
                            "Wait condition: 'load', 'domcontentloaded',"
                            " or 'networkidle'. Default: 'load'."
                        ),
                    },
                    "timeout_ms": {
                        "type": "integer",
                        "description": (
                            "Navigation timeout in milliseconds"
                            " (1000-120000). Default: 30000."
                        ),
                    },
                },
                "required": ["url"],
            },
            category="browser",
            required_capabilities=["network:fetch"],
            timeout_seconds=60.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        return _browser._run_tool(
            self.tool_id, lambda: _browser._navigate_live(self.tool_id, **params)
        )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        if not isinstance(params, dict) or getattr(result, "success", None) is not True:
            return _browser._not_verified(_OPEN_VERIFIER_ID)

        def reread(page: Any) -> str:
            return _browser._truncate_text(
                page.inner_text("body"), _browser._NAVIGATE_TEXT_LIMIT
            )[0]

        return _browser._verify_reading(
            "browser_open", _OPEN_VERIFIER_ID, params, result, reread=reread
        )


# ---------------------------------------------------------------------------
# Tool: browser_read
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_read")
class BrowserReadTool(BaseTool):
    """Read a structured, bounded understanding of the current page."""

    tool_id = "browser_read"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_read",
            description=(
                "Read the current browser page from live observations: title,"
                " URL, visible text, headings, links, interactive elements,"
                " form fields, forms and page structure. Every section is"
                " bounded and truncation is reported explicitly."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "max_text_chars": {
                        "type": "integer",
                        "description": (
                            "Maximum visible-text characters to return"
                            " (500-20000). Default: 8000."
                        ),
                    },
                },
            },
            category="browser",
            required_capabilities=["network:fetch"],
            timeout_seconds=30.0,
        )

    @staticmethod
    def _max_text_chars(params: Any) -> int:
        try:
            value = int((params or {}).get("max_text_chars", _READ_TEXT_LIMIT))
        except (TypeError, ValueError):
            value = _READ_TEXT_LIMIT
        return max(_READ_TEXT_MIN, min(value, _READ_TEXT_MAX))

    def execute(self, **params: Any) -> ToolResult:
        return _browser._run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _execute_live(self, **params: Any) -> ToolResult:
        max_text_chars = self._max_text_chars(params)
        try:
            page = _browser._session.page
            blocked = _browser._blocked_destination(page)
            if blocked:
                _browser._abandon_page(page)
                return ToolResult(
                    tool_name=self.tool_id,
                    content=f"Read blocked: the page is at a disallowed destination ({blocked}).",
                    success=False,
                    metadata={
                        "failure_category": "permission_denied",
                        "blocked": True,
                        "refusal": "disallowed_destination",
                    },
                )
            model, truncation = _read_page_model(page, max_text_chars=max_text_chars)
            digest = _model_digest_payload(model, truncation)
            content = _format_page_model(model, truncation)
            totals = truncation["totals"]
            evidence = _browser._browser_evidence(
                url=model["url"],
                final_url=model["url"],
                action="read",
                title=model["title"],
                text=digest,
                truncated=truncation["truncated"],
                headings_count=len(model["headings"]),
                links_count=len(model["links"]),
                interactive_count=len(model["interactive"]),
                form_fields_count=len(model["form_fields"]),
                forms_count=len(model["forms"]),
                structure_count=len(model["structure"]),
            )
            return ToolResult(
                tool_name=self.tool_id,
                content=content,
                success=True,
                metadata={
                    "url": model["url"],
                    "final_url": model["url"],
                    "title": model["title"],
                    "structure_available": model["structure_available"],
                    "headings_count": len(model["headings"]),
                    "links_count": len(model["links"]),
                    "interactive_count": len(model["interactive"]),
                    "form_fields_count": len(model["form_fields"]),
                    "forms_count": len(model["forms"]),
                    "structure_count": len(model["structure"]),
                    "totals": totals,
                    "truncated": truncation["truncated"],
                    "truncation": truncation,
                    "browser_evidence": evidence,
                },
            )
        except ImportError:
            return ToolResult(
                tool_name=self.tool_id,
                content=_INSTALL_HINT,
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Read error: {exc}",
                success=False,
                metadata={"failure_category": _browser._failure_category(exc)},
            )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        if not isinstance(params, dict) or getattr(result, "success", None) is not True:
            return _browser._not_verified(_READ_VERIFIER_ID)
        max_text_chars = self._max_text_chars(params)

        def reread(page: Any) -> str:
            model, truncation = _read_page_model(page, max_text_chars=max_text_chars)
            return _model_digest_payload(model, truncation)

        return _browser._verify_reading(
            "browser_read", _READ_VERIFIER_ID, params, result, reread=reread
        )


# ---------------------------------------------------------------------------
# Tool: browser_search
# ---------------------------------------------------------------------------


def _search_in_page(
    page: Any,
    query: str,
    *,
    case_sensitive: bool,
    max_results: int,
    context_chars: int,
) -> tuple[dict[str, Any], str]:
    """Search observed page content and return (result_object, digest)."""
    model, truncation = _read_page_model(page, max_text_chars=_SEARCH_TEXT_LIMIT)
    text = model["text"]
    needle = query if case_sensitive else query.lower()
    hay = text if case_sensitive else text.lower()

    matches: list[dict[str, Any]] = []
    total = 0
    count_capped = False
    if needle:
        position = 0
        while True:
            index = hay.find(needle, position)
            if index < 0:
                break
            total += 1
            if len(matches) < max_results:
                before = text[max(0, index - context_chars) : index]
                after = text[index + len(needle) : index + len(needle) + context_chars]
                snippet = " ".join(
                    (before + text[index : index + len(needle)] + after).split()
                )
                matches.append(
                    {
                        "context": snippet[: max(1, 2 * context_chars + len(query))],
                        "offset": index,
                    }
                )
            position = index + max(1, len(needle))
            if total >= 1000:
                if hay.find(needle, position) >= 0:
                    count_capped = True
                break

    def _matches(item_text: str) -> bool:
        rendered = item_text if case_sensitive else item_text.lower()
        return needle in rendered

    matched_headings = [
        heading for heading in model["headings"] if _matches(heading["text"])
    ]
    matched_links = [
        link
        for link in model["links"]
        if _matches(link["text"]) or _matches(link["href"])
    ]
    returned_headings = matched_headings[:max_results]
    returned_links = matched_links[:max_results]
    truncated = bool(
        truncation["truncated"]
        or total > max_results
        or count_capped
        or len(matched_headings) > len(returned_headings)
        or len(matched_links) > len(returned_links)
    )
    result = {
        "query": query,
        "url": model["url"],
        "title": model["title"],
        "case_sensitive": bool(case_sensitive),
        "match_count": total,
        "count_capped": count_capped,
        "matches": matches,
        "returned_matches": len(matches),
        "matching_headings_total": len(matched_headings),
        "matching_headings": returned_headings,
        "matching_links_total": len(matched_links),
        "matching_links": returned_links,
        "truncated": truncated,
        "visible_text_truncated": bool(truncation["text_truncated"]),
    }
    digest = json.dumps(
        result, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return result, digest


def _format_search_result(result: dict[str, Any]) -> str:
    lines = [
        f'Page search for "{result["query"]}" on '
        f"{result['title'] or '(untitled)'} ({result['url'] or '(no url)'})"
    ]
    match_count = result["match_count"]
    matches = result["matches"]
    if match_count == 0:
        lines.append("Visible text matches: 0")
    else:
        cap_note = "+ (counting capped)" if result["count_capped"] else ""
        lines.append(
            f"Visible text matches: {match_count}{cap_note} (showing {len(matches)})"
        )
        for index, match in enumerate(matches, start=1):
            lines.append(f"{index}. {match['context']}")
    lines.append("")
    headings = result["matching_headings"]
    if headings:
        lines.append(
            f"Matching headings ({len(headings)} of"
            f" {result['matching_headings_total']}):"
        )
        for heading in headings:
            lines.append(f"- H{heading['level']}: {heading['text']}")
    else:
        lines.append("Matching headings: none observed.")
    lines.append("")
    links = result["matching_links"]
    if links:
        lines.append(
            f"Matching links ({len(links)} of {result['matching_links_total']}):"
        )
        for link in links:
            label = link["text"] or "(no text)"
            lines.append(f"- [{label}]({link['href']})")
    else:
        lines.append("Matching links: none observed.")
    if result["truncated"]:
        lines.append("")
        lines.append("[Search results truncated; see metadata for bounds]")
    return "\n".join(lines)


@ToolRegistry.register("browser_search")
class BrowserSearchTool(BaseTool):
    """Search the current page, or a configured search URL template."""

    tool_id = "browser_search"
    is_local = False

    def __init__(self, search_url_template: Optional[str] = None) -> None:
        self._search_url_template = (search_url_template or "").strip()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_search",
            description=(
                "Search the current browser page for text, headings and links"
                " (mode 'page'), or navigate a configured search URL template"
                " and search the resulting page (mode 'web'). Only observed"
                " matches are returned; no result is invented."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Text to search for.",
                    },
                    "mode": {
                        "type": "string",
                        "description": (
                            "Search mode: 'page' (current page, default) or"
                            " 'web' (requires [tools.browser]"
                            " search_url_template)."
                        ),
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum results per section (1-50). Default: 10.",
                    },
                    "context_chars": {
                        "type": "integer",
                        "description": (
                            "Characters of surrounding context per visible-text"
                            " match (0-500). Default: 120."
                        ),
                    },
                    "case_sensitive": {
                        "type": "boolean",
                        "description": "Match case-sensitively. Default: false.",
                    },
                    "timeout_ms": {
                        "type": "integer",
                        "description": (
                            "Navigation timeout for mode 'web' in milliseconds"
                            " (1000-120000). Default: 30000."
                        ),
                    },
                },
                "required": ["query"],
            },
            category="browser",
            required_capabilities=["network:fetch"],
            timeout_seconds=60.0,
        )

    @staticmethod
    def _settings(params: Any) -> tuple[str, str, int, int, bool, int]:
        source = params if isinstance(params, dict) else {}
        query = source.get("query", "")
        query = query if isinstance(query, str) else str(query or "")
        mode = str(source.get("mode", "page") or "page").strip().lower()
        try:
            max_results = int(source.get("max_results", _SEARCH_RESULTS_DEFAULT))
        except (TypeError, ValueError):
            max_results = _SEARCH_RESULTS_DEFAULT
        max_results = max(_SEARCH_RESULTS_MIN, min(max_results, _SEARCH_RESULTS_MAX))
        try:
            context_chars = int(source.get("context_chars", _SEARCH_CONTEXT_DEFAULT))
        except (TypeError, ValueError):
            context_chars = _SEARCH_CONTEXT_DEFAULT
        context_chars = max(
            _SEARCH_CONTEXT_MIN, min(context_chars, _SEARCH_CONTEXT_MAX)
        )
        case_sensitive = bool(source.get("case_sensitive", False))
        try:
            timeout_ms = int(source.get("timeout_ms", 30000))
        except (TypeError, ValueError):
            timeout_ms = 30000
        timeout_ms = max(1000, min(timeout_ms, 120000))
        return query, mode, max_results, context_chars, case_sensitive, timeout_ms

    def _configured_template(self) -> str:
        if self._search_url_template:
            return self._search_url_template
        try:
            from openjarvis.core.config import load_config

            return browser_search_template(load_config())
        except Exception:  # noqa: BLE001 - missing config means no template
            return ""

    def execute(self, **params: Any) -> ToolResult:
        return _browser._run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _search_current_page(
        self,
        *,
        query: str,
        max_results: int,
        context_chars: int,
        case_sensitive: bool,
        mode: str,
        prefix: str = "",
    ) -> ToolResult:
        try:
            page = _browser._session.page
            blocked = _browser._blocked_destination(page)
            if blocked:
                _browser._abandon_page(page)
                return ToolResult(
                    tool_name=self.tool_id,
                    content=(
                        "Search blocked: the page is at a disallowed"
                        f" destination ({blocked})."
                    ),
                    success=False,
                    metadata={
                        "failure_category": "permission_denied",
                        "blocked": True,
                        "refusal": "disallowed_destination",
                    },
                )
            result_obj, digest = _search_in_page(
                page,
                query,
                case_sensitive=case_sensitive,
                max_results=max_results,
                context_chars=context_chars,
            )
            content = prefix + _format_search_result(result_obj)
            evidence = _browser._browser_evidence(
                url=result_obj["url"],
                final_url=result_obj["url"],
                action="search",
                mode=mode,
                query=query,
                match_count=result_obj["match_count"],
                returned_matches=result_obj["returned_matches"],
                truncated=result_obj["truncated"],
                text=digest,
            )
            return ToolResult(
                tool_name=self.tool_id,
                content=content,
                success=True,
                metadata={
                    "query": query,
                    "mode": mode,
                    "url": result_obj["url"],
                    "final_url": result_obj["url"],
                    "title": result_obj["title"],
                    "match_count": result_obj["match_count"],
                    "returned_matches": result_obj["returned_matches"],
                    "matching_headings_total": result_obj["matching_headings_total"],
                    "matching_links_total": result_obj["matching_links_total"],
                    "truncated": result_obj["truncated"],
                    "browser_evidence": evidence,
                },
            )
        except ImportError:
            return ToolResult(
                tool_name=self.tool_id,
                content=_INSTALL_HINT,
                success=False,
                metadata={"failure_category": "tool_unavailable"},
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Search error: {exc}",
                success=False,
                metadata={
                    "query": query,
                    "failure_category": _browser._failure_category(exc),
                },
            )

    def _execute_live(self, **params: Any) -> ToolResult:
        (
            query,
            mode,
            max_results,
            context_chars,
            case_sensitive,
            timeout_ms,
        ) = self._settings(params)
        if not query.strip():
            return ToolResult(
                tool_name=self.tool_id,
                content="No search query provided.",
                success=False,
                metadata={"failure_category": "invalid_input"},
            )
        if mode not in ("page", "web"):
            return ToolResult(
                tool_name=self.tool_id,
                content=(f"Invalid search mode: '{mode}'. Must be 'page' or 'web'."),
                success=False,
                metadata={"failure_category": "invalid_input"},
            )

        if mode == "web":
            template = self._configured_template()
            if not template or "{query}" not in template:
                return ToolResult(
                    tool_name=self.tool_id,
                    content=(
                        "Web search is not configured. Set"
                        " [tools.browser] search_url_template to a URL"
                        " containing {query}."
                    ),
                    success=False,
                    metadata={"failure_category": "invalid_input"},
                )
            search_url = template.replace("{query}", quote_plus(query.strip()))
            try:
                scheme = urlsplit(search_url).scheme.lower()
            except Exception:  # noqa: BLE001
                scheme = ""
            if scheme not in ("http", "https"):
                return ToolResult(
                    tool_name=self.tool_id,
                    content=(
                        "Invalid search_url_template: only http and https URLs"
                        " are allowed."
                    ),
                    success=False,
                    metadata={"failure_category": "invalid_input"},
                )
            opened = _browser._navigate_live(
                self.tool_id,
                url=search_url,
                wait_for="load",
                timeout_ms=timeout_ms,
            )
            if opened.success is not True:
                return opened
            prefix = f"Search URL: {search_url}\n\n"
            return self._search_current_page(
                query=query,
                max_results=max_results,
                context_chars=context_chars,
                case_sensitive=case_sensitive,
                mode="web",
                prefix=prefix,
            )

        return self._search_current_page(
            query=query,
            max_results=max_results,
            context_chars=context_chars,
            case_sensitive=case_sensitive,
            mode="page",
        )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        if not isinstance(params, dict) or getattr(result, "success", None) is not True:
            return _browser._not_verified(_SEARCH_VERIFIER_ID)
        (
            query,
            _mode,
            max_results,
            context_chars,
            case_sensitive,
            _timeout_ms,
        ) = self._settings(params)
        if not query.strip():
            return _browser._not_verified(_SEARCH_VERIFIER_ID)

        def reread(page: Any) -> str:
            _result, digest = _search_in_page(
                page,
                query,
                case_sensitive=case_sensitive,
                max_results=max_results,
                context_chars=context_chars,
            )
            return digest

        return _browser._verify_reading(
            "browser_search", _SEARCH_VERIFIER_ID, params, result, reread=reread
        )


# ---------------------------------------------------------------------------
# Tool: browser_fill
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_fill")
class BrowserFillTool(BaseTool):
    """Fill a form field with explicit confirmation and safety refusal rules."""

    tool_id = "browser_fill"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_fill",
            description=(
                "Fill a non-sensitive form field on the current page. Refuses"
                " password, payment, one-time-code and other sensitive fields."
                " The typed text is never recorded, only its length."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": "CSS selector of the input field.",
                    },
                    "text": {
                        "type": "string",
                        "description": "Text to put in the field.",
                    },
                    "clear": {
                        "type": "boolean",
                        "description": (
                            "If true, replace existing content; if false,"
                            " append. Default: true."
                        ),
                    },
                },
                "required": ["selector", "text"],
            },
            category="browser",
            required_capabilities=["network:fetch"],
            # Writing into a form and submitting it changes external state.
            requires_confirmation=True,
            timeout_seconds=30.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        return _browser._run_tool(self.tool_id, lambda: self._execute_live(**params))

    def _execute_live(self, **params: Any) -> ToolResult:
        selector = str(
            params.get("selector")
            or params.get("target")
            or params.get("field")
            or params.get("element")
            or ""
        ).strip()
        raw_text = params.get("text") if "text" in params else params.get("value")
        if not selector:
            return ToolResult(
                tool_name=self.tool_id,
                content="No selector provided.",
                success=False,
                metadata={"failure_category": "invalid_input"},
            )
        if not isinstance(raw_text, str) or raw_text == "":
            return ToolResult(
                tool_name=self.tool_id,
                content="No text provided.",
                success=False,
                metadata={
                    "selector": selector,
                    "failure_category": "invalid_input",
                },
            )
        text = raw_text
        clear = bool(params.get("clear", True))

        static_reason = check_fill_target_static(selector)
        if static_reason:
            return _browser._safe_block(
                self.tool_id,
                "Fill",
                static_reason,
                selector=selector,
                text_length=len(text),
            )

        try:
            page = _browser._session.page
            blocked = _browser._blocked_destination(page)
            if blocked:
                _browser._abandon_page(page)
                return ToolResult(
                    tool_name=self.tool_id,
                    content=(
                        "Fill blocked: the page is at a disallowed"
                        f" destination ({blocked})."
                    ),
                    success=False,
                    metadata={
                        "selector": selector,
                        "failure_category": "permission_denied",
                        "blocked": True,
                        "refusal": "disallowed_destination",
                    },
                )
            descriptor = field_descriptor_for(page, selector)
            target_reason = check_fill_target(selector, descriptor)
            if target_reason:
                return _browser._safe_block(
                    self.tool_id,
                    "Fill",
                    target_reason,
                    selector=selector,
                    text_length=len(text),
                )
            if clear:
                page.fill(selector, text)
            else:
                page.type(selector, text)
            page_url = str(getattr(page, "url", "") or "")
            evidence = _browser._browser_evidence(
                url=page_url,
                final_url=page_url,
                action="fill",
                selector=selector,
                text_length=len(text),
                cleared=clear,
            )
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Filled field: {selector}",
                success=True,
                metadata={
                    "selector": selector,
                    "text_length": len(text),
                    "cleared": clear,
                    "page_url": page_url,
                    # The typed text is never recorded: it may be sensitive.
                    "browser_evidence": evidence,
                },
            )
        except ImportError:
            return ToolResult(
                tool_name=self.tool_id,
                content=_INSTALL_HINT,
                success=False,
                metadata={
                    "selector": selector,
                    "failure_category": "tool_unavailable",
                },
            )
        except Exception as exc:
            return ToolResult(
                tool_name=self.tool_id,
                content=f"Fill error: {exc}",
                success=False,
                metadata={
                    "selector": selector,
                    "failure_category": _browser._failure_category(exc),
                },
            )

    def _verify_with_context(
        self,
        params: Any,
        result: ToolResult,
        context: Any = None,
    ) -> VerificationResult:
        if not isinstance(params, dict) or getattr(result, "success", None) is not True:
            return _browser._not_verified(_FILL_VERIFIER_ID)
        selector = str(
            params.get("selector")
            or params.get("target")
            or params.get("field")
            or params.get("element")
            or ""
        ).strip()
        expected = params.get("text") if "text" in params else params.get("value")
        if not selector or not isinstance(expected, str) or not expected:
            return _browser._not_verified(_FILL_VERIFIER_ID)
        metadata = getattr(result, "metadata", None)
        recorded_url = ""
        if isinstance(metadata, dict):
            evidence = metadata.get("browser_evidence")
            if isinstance(evidence, dict):
                recorded_url = str(evidence.get("url") or "")
        if not _browser._session.started:
            return _browser._not_verified(_FILL_VERIFIER_ID, browser_started=False)
        try:
            current_url, actual = _browser._observe(
                lambda: (
                    str(getattr(_browser._session.page, "url", "") or ""),
                    _browser._session.page.input_value(selector),
                )
            )
        except Exception as exc:  # noqa: BLE001 - a verifier must never escape
            return _browser._not_verified(
                _FILL_VERIFIER_ID, readback_failed=type(exc).__name__
            )
        if recorded_url and current_url != recorded_url:
            return _browser._not_verified(
                _FILL_VERIFIER_ID,
                page_moved=True,
                current_url=current_url[:300],
            )
        matched = str(actual) == expected
        return VerificationResult(
            status=(
                VerificationStatus.VERIFIED
                if matched
                else VerificationStatus.VERIFICATION_FAILED
            ),
            verifier=_FILL_VERIFIER_ID,
            evidence={
                "content_read_back_matched": matched,
                "expected_length": len(expected),
                "actual_length": len(str(actual)),
            },
        )


# ---------------------------------------------------------------------------
# Tool: browser_status
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_status")
class BrowserStatusTool(BaseTool):
    """Report browser session state without launching a browser."""

    tool_id = "browser_status"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_status",
            description=(
                "Report whether the browser backend is available, whether a"
                " session is running, and the current page URL/title when one"
                " is open. Never launches a browser and never returns page"
                " content."
            ),
            parameters={"type": "object", "properties": {}},
            category="browser",
            required_capabilities=["network:fetch"],
            timeout_seconds=10.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        capability = _browser.browser_capability()
        state = _browser.browser_session_state()
        started = bool(state.get("started"))
        lines = [
            f"Browser backend: {capability.get('backend', 'playwright')}",
            f"Playwright available: {'yes' if capability.get('available') else 'no'}",
            f"Session started: {'yes' if started else 'no'}",
            f"Started at: {state.get('started_at', 0)}",
            f"Last used at: {state.get('last_used_at', 0)}",
            f"Idle seconds: {state.get('idle_seconds', 0)}",
        ]
        metadata: dict[str, Any] = {
            "backend": capability.get("backend", "playwright"),
            "available": bool(capability.get("available")),
            "initialized": bool(capability.get("initialized")),
            "started": started,
            "session": state,
            "simulated": False,
        }
        current_url = ""
        title = ""
        if started and _browser._session.started:
            try:
                current_url, title = _browser._session.run(
                    lambda: (
                        str(getattr(_browser._session.page, "url", "") or ""),
                        str(_browser._session.page.title() or ""),
                    )
                )
            except Exception:  # noqa: BLE001 - status must never fail a run
                current_url, title = "", ""
        if current_url:
            lines.append(f"Current URL: {current_url[:500]}")
            metadata["current_url"] = current_url[:500]
        if title:
            lines.append(f"Current title: {title[:300]}")
            metadata["title"] = title[:300]
        return ToolResult(
            tool_name=self.tool_id,
            content="\n".join(lines),
            success=True,
            metadata=metadata,
        )


# ---------------------------------------------------------------------------
# Verifier registration
# ---------------------------------------------------------------------------

_register_builtin_verifier_safely(
    BrowserOpenTool, "_verify_with_context", _OPEN_VERIFIER_ID
)
_register_builtin_verifier_safely(
    BrowserReadTool, "_verify_with_context", _READ_VERIFIER_ID
)
_register_builtin_verifier_safely(
    BrowserSearchTool, "_verify_with_context", _SEARCH_VERIFIER_ID
)
_register_builtin_verifier_safely(
    BrowserFillTool, "_verify_with_context", _FILL_VERIFIER_ID
)


__all__ = [
    "BrowserFillTool",
    "BrowserOpenTool",
    "BrowserReadTool",
    "BrowserSearchTool",
    "BrowserStatusTool",
    "PAGE_MODEL_SCRIPT",
]
