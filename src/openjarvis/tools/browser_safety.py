"""Safe-interaction rules and explicit browser access policy.

Browser tools are opt-in and deny-by-default (``tools.browser.enabled``). On top
of that gate, every interaction is checked against the page the browser is
actually looking at:

* clicks on payment/purchase, account creation, irreversible/destructive,
  CAPTCHA-bypass or executable-download targets are refused before the click;
* typing/filling into credential, payment or one-time-code fields is refused
  before any keystroke reaches the page;
* audit metadata is derived from URLs/targets only - never page text, typed
  values, cookies or passwords.

The helpers here are intentionally dependency-free so both the existing browser
tools and the browser-intelligence tools can share one rule set.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

#: Every built-in browser tool. Kept in one place so access gating and audit
#: classification cannot drift apart.
BROWSER_TOOL_NAMES = frozenset(
    {
        "browser",
        "browser_axtree",
        "browser_click",
        "browser_extract",
        "browser_fill",
        "browser_navigate",
        "browser_open",
        "browser_read",
        "browser_screenshot",
        "browser_search",
        "browser_status",
        "browser_type",
        "web_browser",
    }
)


def is_browser_tool_name(name: Any) -> bool:
    text = str(name or "").strip().lower()
    if text in BROWSER_TOOL_NAMES:
        return True
    return text.startswith("browser_")


def browser_tools_enabled(config: Any) -> bool:
    """Return True only when browser access was explicitly enabled.

    Missing config, a missing section or any non-``True`` value is a deny.
    Calling a browser tool object directly in unit tests does not consult this
    switch; agent/CLI/MCP tool selection does.
    """
    if config is None:
        return False
    tools = getattr(config, "tools", None)
    browser = getattr(tools, "browser", None)
    return getattr(browser, "enabled", False) is True


def browser_search_template(config: Any) -> str:
    """Return the configured ``browser_search`` URL template (may be empty)."""
    if config is None:
        return ""
    tools = getattr(config, "tools", None)
    browser = getattr(tools, "browser", None)
    value = getattr(browser, "search_url_template", "")
    return value.strip() if isinstance(value, str) else ""


# ---------------------------------------------------------------------------
# Audit-safe metadata
# ---------------------------------------------------------------------------


def sanitize_url_for_audit(url: Any, *, limit: int = 200) -> str:
    """Strip credentials, query and fragment; keep scheme/host/path only.

    Query strings routinely carry tokens and search terms, and userinfo is a
    literal credential. Neither belongs in an audit row.
    """
    if not isinstance(url, str) or not url.strip():
        return ""
    try:
        parts = urlsplit(url.strip())
    except Exception:  # pragma: no cover - urlsplit rarely raises
        return "[unparseable-url]"
    if not parts.scheme or not parts.netloc:
        return ""
    host = parts.hostname or ""
    if not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port else host
    path = parts.path or ""
    sanitized = f"{parts.scheme}://{netloc}{path}"
    return sanitized[:limit]


_SENSITIVE_TARGET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"pass(?:word|wd|phrase|code)", re.I),
    re.compile(r"\bsecret\b|[_\s-]secret\b|secret[_-]", re.I),
    re.compile(r"\btoken\b|[_\s-]token\b|token[_-]|api[_\s-]?key|apikey", re.I),
    re.compile(
        r"\bcvv\b|\bcvc\b|card[_\s-]?number|credit[_\s-]?card|"
        r"debit[_\s-]?card|cardnumber",
        re.I,
    ),
    re.compile(
        r"\botp\b|[_\s-]otp\b|otp[_-]|one[_\s-]?time[_\s-]?(?:code|password)|"
        r"\b2fa\b|\bmfa\b|"
        r"verification[_\s-]?code",
        re.I,
    ),
    re.compile(r"(?:^|[^a-z0-9])pin(?:[^a-z0-9]|$)|[_-]pin\b|\bpin[_-]", re.I),
    re.compile(
        r"\bssn\b|social[_\s-]?security|\biban\b|routing[_\s-]?number|"
        r"account[_\s-]?number",
        re.I,
    ),
    re.compile(r"expir(?:y|ation)(?:[_\s-]?(?:date|month|year))?", re.I),
)

_SENSITIVE_AUTOCOMPLETE = frozenset(
    {
        "current-password",
        "new-password",
        "one-time-code",
        "cc-number",
        "cc-csc",
        "cc-exp",
        "cc-exp-month",
        "cc-exp-year",
        "cc-name",
    }
)


def _looks_sensitive(value: Any) -> bool:
    text = str(value or "")
    if not text:
        return False
    return any(pattern.search(text) for pattern in _SENSITIVE_TARGET_PATTERNS)


def sanitize_target_for_audit(value: Any, *, limit: int = 120) -> str:
    text = str(value or "")
    if not text:
        return ""
    if _looks_sensitive(text):
        return "[redacted-field]"
    return text[:limit]


def browser_audit_preview(
    tool_name: str,
    agent: str,
    params: Any,
    metadata: Any = None,
    *,
    blocked: bool = False,
    refusal: str = "",
    failure_category: str = "",
) -> str:
    """Deterministic metadata-only audit description for a browser call.

    Contains tool/agent/action/target/outcome. Never page text, typed values,
    passwords, cookies or headers.
    """
    fields: list[str] = [f"tool={tool_name}", f"agent={agent}"]
    param_map = params if isinstance(params, dict) else {}
    meta_map = metadata if isinstance(metadata, dict) else {}
    evidence = meta_map.get("browser_evidence")
    evidence = evidence if isinstance(evidence, dict) else {}

    url = (
        param_map.get("url")
        or meta_map.get("final_url")
        or evidence.get("final_url")
        or evidence.get("url")
        or ""
    )
    if not url:
        url = (
            meta_map.get("page_url")
            or meta_map.get("requested_url")
            or evidence.get("url")
            or ""
        )
    safe_url = sanitize_url_for_audit(url)
    if safe_url:
        fields.append(f"url={safe_url}")

    action = evidence.get("action") or param_map.get("action") or ""
    if isinstance(action, str) and action:
        fields.append(f"browser_action={action[:40]}")

    target = (
        param_map.get("selector")
        or param_map.get("target")
        or param_map.get("element")
        or param_map.get("query")
        or meta_map.get("selector")
        or meta_map.get("target")
        or meta_map.get("element")
        or meta_map.get("query")
        or ""
    )
    safe_target = sanitize_target_for_audit(target)
    if safe_target:
        fields.append(f"target={safe_target}")

    if isinstance(param_map.get("text"), str):
        fields.append(f"text_length={len(param_map.get('text') or '')}")
    elif isinstance(meta_map.get("text_length"), int):
        fields.append(f"text_length={max(0, int(meta_map['text_length']))}")

    if blocked:
        fields.append("blocked=true")
    if refusal:
        fields.append(f"refusal={str(refusal)[:60]}")
    category = failure_category or meta_map.get("failure_category") or ""
    if isinstance(category, str) and category:
        fields.append(f"failure_category={category[:60]}")
    return " ".join(fields)


# ---------------------------------------------------------------------------
# Safe interaction rules
# ---------------------------------------------------------------------------

_FORBIDDEN_CLICK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "payment or purchase action",
        re.compile(
            r"\b(?:buy(?:\s+now)?|purchase|checkout|check[\s-]*out|pay\s+now|"
            r"make\s+(?:a\s+)?payment|complete\s+(?:purchase|payment|order)|"
            r"place\s+(?:an?\s+|your\s+)?order|confirm\s+(?:payment|purchase|order)|"
            r"transfer\s+(?:money|funds)|send\s+money|wire\s+transfer|donate)\b",
            re.I,
        ),
    ),
    (
        "irreversible or destructive action",
        re.compile(
            r"\b(?:delete|erase|destroy|wipe|uninstall|deactivate|terminate|"
            r"revoke|close\s+account|remove\s+account|delete\s+account)\b",
            re.I,
        ),
    ),
    (
        "account creation or registration",
        re.compile(
            r"\b(?:sign\s*up|create\s+(?:an?\s+)?account|open\s+(?:an?\s+)?account|"
            r"register(?:\s+now|\s+an?\s+account)?|join\s+now|new\s+account)\b",
            re.I,
        ),
    ),
    (
        "CAPTCHA or access-control bypass",
        re.compile(
            r"\b(?:captcha|recaptcha|hcaptcha|turnstile|i'?m\s+not\s+a\s+robot|"
            r"verify\s+you\s+are\s+human|are\s+you\s+a\s+robot|human\s+verification|"
            r"access[\s-]*control\s+bypass|bypass\s+(?:login|paywall|auth\w*))\b",
            re.I,
        ),
    ),
    (
        "subscription or membership change",
        re.compile(
            r"\b(?:subscribe|unsubscribe|cancel\s+(?:subscription|membership|order|"
            r"booking)|upgrade\s+plan)\b",
            re.I,
        ),
    ),
    (
        "external or irreversible submission",
        re.compile(
            r"\b(?:send\s+(?:message|email|mail|invite|request)|"
            r"submit\s+(?:order|payment|application|claim)|"
            r"post\s+(?:comment|reply)|publish\s+(?:post|page|article))\b",
            re.I,
        ),
    ),
)

#: Extensions that execute or install something, plus archives whose contents
#: are unknown until downloaded. A browser click must not start one.
_DOWNLOAD_EXTENSIONS = frozenset(
    {
        ".exe",
        ".msi",
        ".bat",
        ".cmd",
        ".ps1",
        ".scr",
        ".vbs",
        ".jar",
        ".com",
        ".pif",
        ".hta",
        ".apk",
        ".dmg",
        ".deb",
        ".rpm",
        ".sh",
        ".lnk",
        ".iso",
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".docm",
        ".xlsm",
    }
)

_BLOCKED_HREF_SCHEMES = ("javascript:", "data:", "file:", "vbscript:")

_SENSITIVE_FIELD_MESSAGE = (
    "this field collects credentials, payment details, or other sensitive"
    " information. Jarvis does not collect passwords, payment details, or"
    " one-time codes."
)
_SAFE_FIELD_MESSAGE = (
    "this field collects credentials, payment details, or other sensitive"
    " information. Jarvis does not collect passwords, payment details, or"
    " one-time codes."
)


def is_sensitive_field_descriptor(descriptor: Any, selector: Any = "") -> bool:
    """True when a field describes a credential/payment/secret input."""
    parts: list[str] = []
    if selector:
        parts.append(str(selector))
    if isinstance(descriptor, dict):
        for key in (
            "selector",
            "id",
            "name",
            "label",
            "placeholder",
            "aria_label",
            "aria-label",
            "autocomplete",
            "type",
            "value",
        ):
            value = descriptor.get(key)
            if value:
                parts.append(str(value))
        field_type = str(descriptor.get("type") or "").lower()
        if field_type == "password":
            return True
        autocomplete = str(descriptor.get("autocomplete") or "").lower()
        if autocomplete in _SENSITIVE_AUTOCOMPLETE:
            return True
    return any(_looks_sensitive(part) for part in parts)


def check_fill_target_static(selector: Any) -> Optional[str]:
    """Refuse filling a target whose own name says it is sensitive."""
    if _looks_sensitive(selector):
        return _SENSITIVE_FIELD_MESSAGE
    return None


def check_fill_target(
    selector: Any,
    descriptor: Any = None,
) -> Optional[str]:
    reason = check_fill_target_static(selector)
    if reason:
        return reason
    if is_sensitive_field_descriptor(descriptor, selector):
        return _SENSITIVE_FIELD_MESSAGE
    return None


def check_click_target_static(selector: Any) -> Optional[str]:
    """Refuse a click target string that names a forbidden action."""
    text = str(selector or "")
    if not text:
        return None
    for reason, pattern in _FORBIDDEN_CLICK_PATTERNS:
        if pattern.search(text):
            return reason
    return None


def _href_download_reason(href: str) -> Optional[str]:
    lowered = href.strip().lower()
    if not lowered:
        return None
    if lowered.startswith(_BLOCKED_HREF_SCHEMES):
        return (
            "the link uses a non-http(s) scheme that can execute or read local content"
        )
    try:
        path = urlsplit(href).path.lower()
    except Exception:
        path = lowered
    for ext in _DOWNLOAD_EXTENSIONS:
        if path.endswith(ext):
            return "the link downloads an executable or unknown file"
    return None


def check_click_target(
    selector: Any,
    descriptor: Any = None,
) -> Optional[str]:
    """Return a refusal reason for a click target, or ``None`` if allowed."""
    reason = check_click_target_static(selector)
    if reason:
        return reason
    if not isinstance(descriptor, dict):
        return None
    fields: list[str] = []
    for key in (
        "text",
        "aria",
        "title",
        "id",
        "name",
        "value",
        "role",
        "form_action",
    ):
        value = descriptor.get(key)
        if value:
            fields.append(str(value))
    for value in fields:
        for action_reason, pattern in _FORBIDDEN_CLICK_PATTERNS:
            if pattern.search(value):
                return action_reason
    if descriptor.get("download"):
        return "the link downloads a file or executable"
    href = str(descriptor.get("href") or "")
    if href:
        href_reason = _href_download_reason(href)
        if href_reason:
            return href_reason
        for action_reason, pattern in _FORBIDDEN_CLICK_PATTERNS:
            if pattern.search(href):
                return action_reason
    return None


# ---------------------------------------------------------------------------
# Browser-side descriptors (used before a click/fill actually happens)
# ---------------------------------------------------------------------------

#: Marker strings let the deterministic test fixture recognise which script a
#: test is asking for without trying to interpret JavaScript.
PAGE_MODEL_MARKER = "__openjarvis_page_model__"
ELEMENT_DESCRIPTOR_MARKER = "__openjarvis_element_descriptor__"
FIELD_DESCRIPTOR_MARKER = "__openjarvis_field_descriptor__"

ELEMENT_DESCRIPTOR_SCRIPT = """(selector) => {
  // __openjarvis_element_descriptor__
  const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  let el = null;
  try { el = document.querySelector(selector); } catch (e) { el = null; }
  if (!el) {
    const needle = clean(selector).toLowerCase();
    if (needle) {
      const candidates = Array.from(document.querySelectorAll(
        'a, button, [role=button], [role=link], input[type=submit], input[type=button], input[type=image]'
      ));
      el = candidates.find(e => clean(e.innerText || e.value || e.getAttribute('aria-label')).toLowerCase() === needle)
        || candidates.find(e => clean(e.innerText || e.value || e.getAttribute('aria-label')).toLowerCase().includes(needle));
    }
  }
  if (!el) return null;
  return {
    tag: el.tagName.toLowerCase(),
    id: el.id || '',
    name: el.name || '',
    type: (el.getAttribute('type') || '').toLowerCase(),
    role: el.getAttribute('role') || '',
    text: clean(el.innerText || el.value || el.getAttribute('aria-label') || '').slice(0, 300),
    href: el.href || el.getAttribute('href') || '',
    download: el.hasAttribute('download') ? (el.getAttribute('download') || 'download') : '',
    target: el.getAttribute('target') || '',
    aria: el.getAttribute('aria-label') || '',
    title: el.getAttribute('title') || '',
    value: el.value || '',
    form_action: el.form ? (el.form.getAttribute('action') || '') : '',
    form_method: el.form ? (el.form.getAttribute('method') || '') : '',
  };
}"""

FIELD_DESCRIPTOR_SCRIPT = """(selector) => {
  // __openjarvis_field_descriptor__
  const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  let el = null;
  try { el = document.querySelector(selector); } catch (e) { el = null; }
  if (!el) return null;
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag === 'select' ? 'select' : 'text')).toLowerCase();
  return {
    tag: tag,
    type: type,
    id: el.id || '',
    name: el.name || '',
    label: clean(el.getAttribute('aria-label') || el.getAttribute('placeholder') || '').slice(0, 200),
    placeholder: clean(el.getAttribute('placeholder') || '').slice(0, 200),
    aria_label: clean(el.getAttribute('aria-label') || '').slice(0, 200),
    autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
    required: !!el.required,
  };
}"""


def element_descriptor_for(
    page: Any,
    selector: Any,
    *,
    by_text: bool = False,
) -> Optional[dict[str, Any]]:
    """Ask the live page what *selector* points at, without clicking it.

    Returns ``None`` when the backend cannot describe the element; callers
    still apply the static selector rules. The argument is the selector either
    way - the text strategy is already encoded in the caller's selector.
    """
    del by_text  # the page-side matcher covers both CSS and visible text
    try:
        raw = page.evaluate(ELEMENT_DESCRIPTOR_SCRIPT, str(selector or ""))
    except Exception:  # noqa: BLE001 - a descriptor is best effort
        return None
    return raw if isinstance(raw, dict) else None


def field_descriptor_for(
    page: Any,
    selector: Any,
) -> Optional[dict[str, Any]]:
    """Ask the live page what kind of form field *selector* points at."""
    try:
        raw = page.evaluate(FIELD_DESCRIPTOR_SCRIPT, str(selector or ""))
    except Exception:  # noqa: BLE001 - a descriptor is best effort
        return None
    return raw if isinstance(raw, dict) else None


__all__ = [
    "BROWSER_TOOL_NAMES",
    "ELEMENT_DESCRIPTOR_MARKER",
    "ELEMENT_DESCRIPTOR_SCRIPT",
    "FIELD_DESCRIPTOR_MARKER",
    "FIELD_DESCRIPTOR_SCRIPT",
    "PAGE_MODEL_MARKER",
    "browser_audit_preview",
    "browser_search_template",
    "browser_tools_enabled",
    "check_click_target",
    "check_click_target_static",
    "check_fill_target",
    "check_fill_target_static",
    "element_descriptor_for",
    "field_descriptor_for",
    "is_browser_tool_name",
    "is_sensitive_field_descriptor",
    "sanitize_target_for_audit",
    "sanitize_url_for_audit",
]
