"""A deterministic stand-in for Playwright, driven by real local HTML files.

Phase 5 E requires browser tests that exercise the *adapter* without a network,
without an account and without a real browser. This module provides that: real
fixture pages on disk, parsed by a small reader (not a browser, and not a claim
to be one), so navigation, extraction, timeouts, clicks and failures can be
asserted deterministically.

Two honesty rules apply:

* These tests are **mocked-interface** tests. ``FixturePage`` is not Playwright
  and nothing here proves a real page was ever driven. ``playwright`` is not
  installed in this environment, so real-runtime coverage remains absent and is
  reported as such.
* ``install()`` also neutralises the SSRF check *only* because
  ``fixtures.openjarvis.test`` is a reserved, non-resolvable name served from
  disk. The SSRF guard itself is exercised in ``test_browser.py`` and in
  ``test_browser_fixtures.py::test_a_private_target_is_refused_before_any_page``
  with the real implementation left in place.
"""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urljoin, urlparse

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "browser"
FIXTURE_HOST = "https://fixtures.openjarvis.test"

_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
_NEVER_TEXT = {"script", "style", "template"}


def fixture_url(name: str) -> str:
    """Stable URL for a fixture page. Nothing is fetched over the network."""
    return f"{FIXTURE_HOST}/{name}"


class _Node:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag: str, attrs: Optional[Dict[str, str]] = None) -> None:
        self.tag = tag.lower()
        self.attrs = {key.lower(): value for key, value in (attrs or {}).items()}
        self.children: List[Any] = []


class _Builder(HTMLParser):
    """Builds a forgiving tree: mismatched tags are popped, strays ignored."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#document")
        self._stack: List[_Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: Sequence[Any]) -> None:
        node = _Node(tag, dict(attrs))
        self._stack[-1].children.append(node)
        if node.tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: Sequence[Any]) -> None:
        self._stack[-1].children.append(_Node(tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return
        # A stray closing tag is ignored rather than corrupting the tree.

    def handle_data(self, data: str) -> None:
        if any(node.tag in _NEVER_TEXT for node in self._stack):
            return
        self._stack[-1].children.append(data)


def _parse(html: str) -> _Node:
    builder = _Builder()
    builder.feed(html)
    builder.close()
    return builder.root


def _find_all(node: _Node, tag: str) -> List[_Node]:
    found: List[_Node] = []
    for child in node.children:
        if not isinstance(child, _Node):
            continue
        if child.tag == tag:
            found.append(child)
        found.extend(_find_all(child, tag))
    return found


def _find_by_id(node: _Node, element_id: str) -> Optional[_Node]:
    for child in node.children:
        if not isinstance(child, _Node):
            continue
        if child.attrs.get("id") == element_id:
            return child
        nested = _find_by_id(child, element_id)
        if nested is not None:
            return nested
    return None


def _text(node: _Node) -> str:
    """Reading-order text with one line per run of non-empty text."""
    parts: List[str] = []

    def walk(current: _Node) -> None:
        for child in current.children:
            if isinstance(child, _Node):
                if child.tag in _NEVER_TEXT:
                    continue
                walk(child)
            else:
                collapsed = " ".join(str(child).split())
                if collapsed:
                    parts.append(collapsed)

    walk(node)
    return "\n".join(parts)


def _all_nodes(node: _Node) -> List[_Node]:
    found: List[_Node] = []
    for child in node.children:
        if not isinstance(child, _Node):
            continue
        found.append(child)
        found.extend(_all_nodes(child))
    return found


def _text_matches(text: str, needle: Any, exact: bool) -> bool:
    """Match like Playwright: a compiled regex searches, a string compares."""
    if hasattr(needle, "search"):
        return bool(needle.search(text))
    wanted = str(needle or "").strip()
    return text.strip() == wanted if exact else wanted.lower() in text.strip().lower()


class _Response:
    def __init__(self, status: int = 200, url: str = "") -> None:
        self.status = status
        self.url = url


_SELECTOR = re.compile(
    r"^\s*(?P<base>\S+)\s+(?P<tag>[A-Za-z][A-Za-z0-9]*)(?:\[(?P<attr>[A-Za-z-]+)\])?\s*$"
)
_LOCATOR = re.compile(
    r"^\s*(?:(?P<tag>[A-Za-z][A-Za-z0-9]*))?(?:#(?P<id>[-\w]+))?\s*$"
)


class _Match:
    """One element a locator resolved to, with Playwright's click surface."""

    def __init__(self, page: "FixturePage", node: _Node) -> None:
        self._page = page
        self._node = node

    def is_visible(self) -> bool:
        return True

    def is_enabled(self) -> bool:
        return "disabled" not in self._node.attrs

    def click(self, timeout: int | None = None) -> None:
        self._page.activate(self._node)


class _Locator:
    def __init__(self, page: "FixturePage", nodes: List[_Node]) -> None:
        self._page = page
        self._nodes = nodes

    def count(self) -> int:
        return len(self._nodes)

    def nth(self, index: int) -> _Match:
        return _Match(self._page, self._nodes[index])


class _Frame:
    """The main frame. The fixture has no iframes, and says so by being alone."""

    def __init__(self, page: "FixturePage") -> None:
        self._page = page

    @property
    def url(self) -> str:
        return self._page.url

    def locator(self, selector: str) -> _Locator:
        return _Locator(self._page, self._page.find(selector))

    def get_by_text(self, needle: Any, exact: bool = False) -> _Locator:
        return _Locator(
            self._page, self._page.find_by_text(needle, exact=exact)
        )

    def get_by_role(self, role: str, name: Any = None) -> _Locator:
        return _Locator(self._page, self._page.find_by_role(role, name=name))


class FixturePage:
    """A page object with the subset of Playwright's surface these tools use."""

    def __init__(
        self,
        name: str = "simple.html",
        *,
        html: Optional[str] = None,
        failures: Sequence[BaseException] = (),
    ) -> None:
        self._name = name
        self._fixed_html = html
        self._root = _parse(html if html is not None else self._read(name))
        self.url = fixture_url(name)
        self.default_timeout: Optional[int] = None
        self.goto_timeout: Optional[int] = None
        self.actions: List[tuple[str, str, str]] = []
        #: Last text written into each selector, so ``input_value`` can read it
        #: back the way the real page does. Without this the type verifier has
        #: nothing to observe and would report "not verified" for the fixture.
        self.values: Dict[str, str] = {}
        self.failures: List[BaseException] = list(failures)

    # -- fixture loading ---------------------------------------------------

    @staticmethod
    def _read(name: str) -> str:
        return (FIXTURE_DIR / name).read_text(encoding="utf-8-sig")

    def load(self, name: str) -> None:
        self._name = name
        self._fixed_html = None
        self._root = _parse(self._read(name))
        self.url = fixture_url(name)

    # -- Playwright-shaped API --------------------------------------------

    def set_default_timeout(self, milliseconds: int) -> None:
        self.default_timeout = int(milliseconds)

    def goto(self, url: str, wait_until: str = "load", timeout: Optional[int] = None):
        if self.failures:
            raise self.failures.pop(0)
        self.goto_timeout = timeout
        name = Path(urlparse(url).path).name or self._name
        if self._fixed_html is None:
            path = FIXTURE_DIR / name
            if not path.is_file():
                raise FileNotFoundError(f"fixture page not found: {name}")
            self._root = _parse(path.read_text(encoding="utf-8-sig"))
            self._name = name
        self.url = url
        return _Response(200, url)

    def title(self) -> str:
        titles = _find_all(self._root, "title")
        return " ".join(_text(titles[0]).split()) if titles else ""

    def inner_text(self, selector: str = "body") -> str:
        return _text(self._select(selector))

    def eval_on_selector_all(self, selector: str, script: str):
        base, tag, _attr = self._split(selector)
        node = self._select(base)
        if "href" in script:
            links = []
            for anchor in _find_all(node, tag or "a"):
                href = anchor.attrs.get("href")
                if not href:
                    continue
                links.append(
                    {
                        "href": urljoin(self.url, href),
                        "text": " ".join(_text(anchor).split()),
                    }
                )
            return links
        if "innerText" in script:
            return [_text(table) for table in _find_all(node, tag or "table")]
        raise ValueError(f"fixture page cannot evaluate script: {script[:40]}")

    def click(self, selector: str) -> None:
        self.activate(self._select(selector), label=selector)

    def fill(self, selector: str, text: str) -> None:
        self._select(selector)
        self.actions.append(("fill", selector, text))
        self.values[selector] = text

    def type(self, selector: str, text: str) -> None:
        self._select(selector)
        self.actions.append(("type", selector, text))
        self.values[selector] = text

    def input_value(self, selector: str) -> str:
        """Current value of a field, as Playwright's ``input_value`` returns it."""
        self._select(selector)
        return self.values.get(selector, "")

    @property
    def frames(self) -> List[_Frame]:
        """One main frame. The fixtures have no iframes, which is deliberate:
        an iframe failure mode needs a real browser to be meaningful."""
        return [_Frame(self)]

    def evaluate(self, script: str, arg: Any = None) -> Any:
        """Answer the marked browser-intelligence scripts, else click hints.

        The real tools send JavaScript to Playwright. This fixture recognises
        the marker comment each script carries and builds the same JSON shape
        from its parsed HTML tree, so deterministic tests exercise the Python
        tool logic without pretending a browser ran.
        """
        from openjarvis.tools.browser_safety import (
            ELEMENT_DESCRIPTOR_MARKER,
            FIELD_DESCRIPTOR_MARKER,
            PAGE_MODEL_MARKER,
        )

        if ELEMENT_DESCRIPTOR_MARKER in script:
            return self._element_descriptor(str(arg or ""))
        if FIELD_DESCRIPTOR_MARKER in script:
            return self._field_descriptor(str(arg or ""))
        if PAGE_MODEL_MARKER in script:
            return self._page_model()

        # Return visible clickable labels - enough for the resolver's hint.
        names: List[str] = []
        for node in _find_all(self._root, "a") + _find_all(self._root, "button"):
            label = " ".join(_text(node).split())
            if label and len(label) < 80 and label not in names:
                names.append(label)
        return names[: int(arg or 15)]

    # -- marked descriptor helpers ----------------------------------------

    def _lookup_element(self, selector: str) -> Optional[_Node]:
        found = self.find(selector)
        if found:
            return found[0]
        by_text = self.find_by_text(selector, exact=True) or self.find_by_text(
            selector, exact=False
        )
        return by_text[0] if by_text else None

    def _element_descriptor(self, selector: str) -> Optional[Dict[str, Any]]:
        node = self._lookup_element(selector)
        if node is None:
            return None
        href = node.attrs.get("href", "")
        form = self._containing_form(node)
        value = ""
        node_id = node.attrs.get("id", "")
        if node_id:
            value = self.values.get(f"#{node_id}", "")
        return {
            "tag": node.tag,
            "id": node_id,
            "name": node.attrs.get("name", ""),
            "type": node.attrs.get("type", "").lower(),
            "role": node.attrs.get("role", ""),
            "text": " ".join(_text(node).split())[:300],
            "href": urljoin(self.url, href) if href else "",
            "download": (
                node.attrs.get("download", "download")
                if "download" in node.attrs
                else ""
            ),
            "target": node.attrs.get("target", ""),
            "aria": node.attrs.get("aria-label", ""),
            "title": node.attrs.get("title", ""),
            "value": value,
            "form_action": form.attrs.get("action", "") if form is not None else "",
            "form_method": form.attrs.get("method", "") if form is not None else "",
        }

    def _field_descriptor(self, selector: str) -> Optional[Dict[str, Any]]:
        node = self._lookup_element(selector)
        if node is None:
            return None
        tag = node.tag
        if tag == "input":
            field_type = node.attrs.get("type", "text").lower() or "text"
        elif tag == "textarea":
            field_type = "textarea"
        elif tag == "select":
            field_type = "select"
        else:
            field_type = node.attrs.get("type", "").lower()
        return {
            "tag": tag,
            "type": field_type,
            "id": node.attrs.get("id", ""),
            "name": node.attrs.get("name", ""),
            "label": (
                node.attrs.get("aria-label") or node.attrs.get("placeholder") or ""
            )[:200],
            "placeholder": node.attrs.get("placeholder", "")[:200],
            "aria_label": node.attrs.get("aria-label", "")[:200],
            "autocomplete": node.attrs.get("autocomplete", "").lower(),
            "required": "required" in node.attrs,
        }

    def _containing_form(self, target: _Node) -> Optional[_Node]:
        def walk(node: _Node) -> Optional[_Node]:
            for child in node.children:
                if not isinstance(child, _Node):
                    continue
                if child is target:
                    return node if node.tag == "form" else None
                nested = walk(child)
                if nested is not None:
                    return nested
            return None

        # Track whether the target itself is a form child by searching parents.
        forms = _find_all(self._root, "form")
        for form in forms:
            if target in _all_nodes(form):
                return form
        return None

    def _page_model(self) -> Dict[str, Any]:
        bodies = _find_all(self._root, "body")
        body = bodies[0] if bodies else self._root
        all_nodes = _all_nodes(self._root)

        headings = []
        for node in all_nodes:
            if node.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                heading_text = " ".join(_text(node).split())
                if heading_text:
                    headings.append(
                        {
                            "level": int(node.tag[1]),
                            "text": heading_text[:300],
                        }
                    )

        links = []
        for node in _find_all(self._root, "a"):
            href = node.attrs.get("href", "")
            if not href:
                continue
            links.append(
                {
                    "text": " ".join(_text(node).split())[:200],
                    "href": urljoin(self.url, href)[:500],
                }
            )

        interactive = []
        for node in all_nodes:
            field_type = node.attrs.get("type", "").lower()
            role = node.attrs.get("role", "").lower()
            acts_as_control = (
                node.tag in ("button", "summary", "select")
                or (
                    node.tag == "input"
                    and field_type
                    in ("button", "submit", "reset", "image")
                )
                or role in ("button", "link")
            )
            if not acts_as_control:
                continue
            label = (
                " ".join(_text(node).split())
                or node.attrs.get("value", "")
                or node.attrs.get("aria-label", "")
            )
            interactive.append(
                {
                    "tag": node.tag,
                    "type": field_type,
                    "text": label[:200],
                    "id": node.attrs.get("id", ""),
                    "name": node.attrs.get("name", ""),
                    "disabled": "disabled" in node.attrs,
                }
            )

        form_fields = []
        for node in all_nodes:
            if node.tag not in ("input", "textarea", "select"):
                continue
            if node.tag == "input":
                field_type = node.attrs.get("type", "text").lower() or "text"
            elif node.tag == "textarea":
                field_type = "textarea"
            else:
                field_type = "select"
            if node.tag == "input" and field_type == "hidden":
                continue
            label = node.attrs.get("aria-label") or node.attrs.get("placeholder") or ""
            form_fields.append(
                {
                    "tag": node.tag,
                    "type": field_type,
                    "id": node.attrs.get("id", ""),
                    "name": node.attrs.get("name", ""),
                    "label": label[:200],
                    "placeholder": node.attrs.get("placeholder", "")[:200],
                    "aria_label": node.attrs.get("aria-label", "")[:200],
                    "autocomplete": node.attrs.get("autocomplete", "").lower(),
                    "required": "required" in node.attrs,
                }
            )

        forms = []
        for node in _find_all(self._root, "form"):
            count = sum(
                1
                for child in _all_nodes(node)
                if child.tag in ("input", "textarea", "select")
            )
            forms.append(
                {
                    "action": node.attrs.get("action", "")[:300],
                    "method": (node.attrs.get("method", "get") or "get").lower()[:10],
                    "fields": count,
                }
            )

        structure = []
        for node in all_nodes:
            if node.tag not in (
                "header",
                "nav",
                "main",
                "article",
                "section",
                "aside",
                "footer",
                "form",
                "table",
            ):
                continue
            heading_count = sum(
                1
                for child in _all_nodes(node)
                if child.tag in ("h1", "h2", "h3")
            )
            structure.append(
                {
                    "tag": node.tag,
                    "id": node.attrs.get("id", ""),
                    "role": node.attrs.get("role", ""),
                    "headings": heading_count,
                }
            )

        return {
            "__openjarvis_page_model__": 1,
            "title": self.title(),
            "url": self.url,
            "text": _text(body),
            "headings": headings,
            "links": links,
            "interactive": interactive,
            "formFields": form_fields,
            "forms": forms,
            "structure": structure,
        }

    def find(self, selector: str) -> List[_Node]:
        """Resolve the CSS subset the click resolver can try: #id, tag, tag#id."""
        match = _LOCATOR.match((selector or "").strip())
        if match is None:
            return []
        tag = (match.group("tag") or "").lower()
        element_id = match.group("id")
        if element_id:
            node = _find_by_id(self._root, element_id)
            if node is None or (tag and node.tag != tag):
                return []
            return [node]
        return _find_all(self._root, tag) if tag else []

    def find_by_text(self, needle: Any, *, exact: bool = False) -> List[_Node]:
        candidates = _find_all(self._root, "a") + _find_all(self._root, "button")
        candidates += [
            node
            for node in _all_nodes(self._root)
            if node.attrs.get("role") in ("button", "link")
        ]
        found: List[_Node] = []
        for node in candidates:
            if node in found:
                continue
            if _text_matches(" ".join(_text(node).split()), needle, exact):
                found.append(node)
        return found

    def find_by_role(self, role: str, name: Any = None) -> List[_Node]:
        wanted = "link" if role == "link" else role
        found: List[_Node] = []
        for node in _all_nodes(self._root):
            acts_as_role = (
                node.attrs.get("role") == wanted
                or (wanted == "link" and node.tag == "a")
                or (wanted == "button" and node.tag == "button")
            )
            if not acts_as_role:
                continue
            if name is None or _text_matches(
                " ".join(_text(node).split()), name, False
            ):
                found.append(node)
        return found

    def activate(self, node: _Node, *, label: str = "") -> None:
        """Record a click and follow an internal link, like a browser would."""
        href = node.attrs.get("href", "")
        name = label or node.attrs.get("id") or node.tag
        self.actions.append(("click", name, href))
        if href and not href.startswith(("http://", "https://")):
            self.goto(urljoin(self.url, href))

    def screenshot(self, full_page: bool = False) -> bytes:
        self.actions.append(("screenshot", str(bool(full_page)), ""))
        digest = hashlib.sha256(_text(self._root).encode("utf-8")).digest()
        return b"\x89PNG\r\n\x1a\n" + digest

    # -- internals ---------------------------------------------------------

    @staticmethod
    def _split(selector: str) -> tuple[str, str, str]:
        match = _SELECTOR.match(selector or "")
        if match is None:
            return (selector or "body"), "", ""
        return match.group("base"), match.group("tag"), match.group("attr") or ""

    def _select(self, selector: str) -> _Node:
        wanted = (selector or "body").strip()
        if wanted in ("body", "html"):
            bodies = _find_all(self._root, "body")
            return bodies[0] if bodies else self._root
        found = self.find(wanted)
        if not found and " " in wanted:
            base, tag, _attr = self._split(wanted)
            found = _find_all(self._select(base), tag)
        if not found:
            raise RuntimeError(f"Element not found: {selector}")
        return found[0]


class _FixedSession:
    """The session object the tools expect, pinned to one fixture page."""

    def __init__(self, page: FixturePage) -> None:
        self._fixture_page = page
        self.closed = False

    @property
    def started(self) -> bool:
        """Whether a page is available.

        The real session reports ``started`` once a browser is launched; this
        fixture is constructed around an already-open page, so it is started
        until it is closed. Verifiers check this before touching the page, and
        a missing attribute here would surface as a verification error rather
        than a fixture that simply has no browser.
        """
        return not self.closed

    @property
    def page(self) -> FixturePage:
        if self.closed:
            raise RuntimeError("browser session is closed")
        return self._fixture_page

    def run(self, fn, *, timeout: float = 300.0):
        """Run *fn* against the fixture page, mirroring the real session.

        The real session serializes Playwright onto one owning thread; the
        fixture has no driver, so the call runs inline. ``page`` is checked
        first so a closed session fails here exactly as it would in production.
        """
        if self.closed:
            raise RuntimeError("browser session is closed")
        return fn()

    def current_url(self) -> str:
        return "" if self.closed else str(self._fixture_page.url or "")

    def state(self) -> Dict[str, Any]:
        return {
            "backend": "playwright",
            "started": not self.closed,
            "started_at": 0.0,
            "last_used_at": 0.0,
            "idle_seconds": 0.0,
        }

    def close(self) -> bool:
        opened = not self.closed
        self.closed = True
        return opened


def install(monkeypatch, page: Optional[FixturePage] = None) -> FixturePage:
    """Point the browser tools at *page* for one test.

    Returns the page so a test can queued failures, inspect recorded actions or
    follow a click. The real ``_BrowserSession`` is restored afterwards by
    pytest, which is what keeps a leaked fake out of other tests.
    """
    import openjarvis.tools.browser as browser_module

    fixture_page = page if page is not None else FixturePage()
    monkeypatch.setattr(browser_module, "_session", _FixedSession(fixture_page))
    # Reserved, non-resolving fixture host served from disk. The SSRF guard is
    # deliberately left intact everywhere else.
    monkeypatch.setattr(
        "openjarvis.security.ssrf.check_ssrf", lambda url: None, raising=False
    )
    return fixture_page


__all__ = [
    "FIXTURE_DIR",
    "FIXTURE_HOST",
    "FixturePage",
    "fixture_url",
    "install",
]
