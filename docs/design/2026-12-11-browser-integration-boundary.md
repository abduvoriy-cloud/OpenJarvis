# Browser integration boundary and future implementation contract

| | |
|---|---|
| **Date** | 2026-12-11, revised 2026-12-12 for Phase 5 and Phase 6 |
| **Status** | Boundary, adapter and browser verifiers shipped; **automation executes against a real Chromium and is verified** (Playwright 1.65.1, Chromium 158.0.8127.18 on this host) |
| **Scope** | `openjarvis.tools.browser`, `openjarvis.tools.browser_axtree`, `openjarvis.cli.doctor_cmd`, `openjarvis.security.capabilities`, `openjarvis.security.confirmation`, `openjarvis.core.verification` |
| **Tests pinning it** | `tests/tools/test_browser_boundary.py`, `tests/tools/test_browser.py`, `tests/tools/test_browser_live.py`, `tests/tools/test_browser_axtree.py`, `tests/tools/test_browser_fixtures.py`, `tests/integration/test_phase6_browser_workflow.py`, `tests/core/test_execution_hardening.py`, `tests/security/test_confirmation_lifecycle.py` |

## Why this document exists

Phase 4 F asked for a browser *readiness boundary*, not a browser. The risk this
addresses is specific: an agent that reports "I visited the page and it says X"
when no page was opened, or when a page was opened but nothing checked what it
contained. Both are the same failure mode Phase 3 spent its effort removing from
the tool-execution path, and the fix is the same shape - fail closed, and never
grade an unchecked action as verified.

This document states what is actually shipped, what a future implementation
must satisfy before it may claim more, and where the current gaps are.

## 1. What is shipped today

| Piece | State |
|---|---|
| `browser_capability()` | Returns `{backend: "playwright", available, initialized, session, simulated: False, reason}`. `available` means the package imports; `initialized` means a browser was actually launched in this process. `simulated` is a constant `False` - there is no simulation mode to enable. |
| `browser_session_state()` | Reports `open`, `started_at`, `last_used_at`, `actions` and `closed` for the process session, read under the session lock. |
| `jarvis doctor` | Reports browser support as a `warn` when unavailable, with the install hint. Optional dependency, so it does not fail the installation check. |
| Five interaction tools | `browser_navigate`, `browser_click`, `browser_type`, `browser_screenshot`, `browser_extract`. |
| `browser_axtree` | Accessibility-tree serialisation for the current page. |
| Fail-closed path | Each tool catches `ImportError` from the lazy session and returns `success: false` with `playwright not installed. Install with: uv sync --extra browser` and `failure_category: "tool_unavailable"`. No content, no screenshot, no metadata beyond the requested target. |
| SSRF guard | `browser_navigate` calls `check_ssrf(url)` before opening the browser. |
| Path guard | `browser_screenshot` resolves `path` and requires it inside `[security] allowed_dirs` (empty = deny) and outside the sensitive-name list. |
| Capability gate | All six tools declare `network:fetch` on their spec and are gated on it by `canonical_tool_capabilities`, the non-bypassable floor the executor enforces. |
| Confirmation | `browser_click` and `browser_type` set `requires_confirmation=True`; each confirmation is bound to the exact call and is single-use (section 4). |
| Navigation timeout | `browser_navigate` accepts `timeout_ms`, clamped to 1000-120000 (default 30000), and passes it to `page.set_default_timeout` and `page.goto`. The spec's own `timeout_seconds` is 60.0. |
| Session lifecycle | One process-global session behind an `RLock`, closed at `atexit` and by `close_browser_session()` from the server shutdown hook. `browser_session_scope()` gives tests and scripts a deterministic close. |
| Evidence contract | Every successful action carries `metadata["browser_evidence"]` with `contract_id: "openjarvis.browser.evidence.v1"`, `captured_at`, `text_length` and `text_sha256`. |

Measured on this machine: `importlib.util.find_spec("playwright")` resolves,
`playwright 1.65.1` drives `Chromium 158.0.8127.18`, and
`browser_capability()` reports `available: True`. A direct run against
`https://example.com` (navigate, extract, screenshot) produced three `VERIFIED`
verdicts in 4.8 s and closed the session cleanly
(`scripts/browser_demo.py`, `failed checks 0`). The end-to-end workflow
(`tests/integration/test_phase6_browser_workflow.py`) drives the same tools
through the CLI and through the HTTP API with a scripted model, producing five
verified browser receipts per run.

## 2. Required interfaces

A replacement backend must cover these, with the same argument and result shape,
because the model's prompts, the capability map, and the audit list all key off
the names:

| Interface | Inputs | Output a success must carry |
|---|---|---|
| `navigate` | `url`, `wait_for` in `{load, domcontentloaded, networkidle}` | Final URL, page title, body text (bounded), HTTP status when available |
| `click` | a CSS selector *or* visible text *or* a short description, `by_text` | Which resolution strategy matched |
| `type` | `selector`, `text`, `clear` | The selector written to |
| `screenshot` | optional `path`, `full_page` | PNG bytes; base64 in `metadata` |
| `extract` | `selector`, `extract_type` in `{text, links, tables}` | The extracted structure, bounded |
| `axtree` | -- | Serialised tree with node ids, roles, names, states |

Two invariants make these usable rather than decorative:

1. **Validation precedes the browser.** A blocked URL or an invalid
   `extract_type` must be refused without starting a browser. Pinned by
   `test_navigation_checks_the_url_before_the_browser_is_used` and
   `test_an_unknown_extract_type_is_refused_before_the_page_is_read`.
2. **A missing runtime is never a soft success.** No tool may return content it
   did not obtain. Pinned by
   `test_a_missing_playwright_fails_closed_with_the_install_hint`.

## 3. Capability discovery

`browser_capability()` is the single answer to "can a browser action run here?".
It must:

- report the backend it would use, not the one it wishes it had;
- report `available` from an actual `find_spec` probe, so a report is never
  optimistic about an uninstalled package;
- report `initialized` from the live session, so "the adapter exists" and "a
  browser is running" stay separate answers;
- keep `simulated: False` unconditionally, so no configuration can make the
  product claim a page was driven without a browser;
- return a `reason` a user can act on, naming the install command.

`jarvis doctor` reads the same function, so the two cannot disagree. A future
backend already present in the process (a CDP client, a vendor SDK) would report
its own `backend` name and inherit the same `simulated: False` rule.

## 4. Permission and confirmation boundary

| Boundary | Current behaviour | Note |
|---|---|---|
| Capability gate | `network:fetch` declared on all six specs and enforced from `canonical_tool_capabilities` | The floor is authoritative; a spec cannot widen it |
| Confirmation prompt | `browser_click` and `browser_type` | Bound to `sha256(tool_name + canonical args)`, single-use, 300 s TTL; a refused call becomes a blocked receipt, not a failure |
| SSRF | `browser_navigate` before the request, then `browser_navigate` and `browser_click` after arrival | The URL is validated before the browser is touched. Because a 30x redirect or a followed link can land on a private address, both tools re-run the check on the page's actual URL and abandon it (`about:blank`) with `permission_denied` if it moved somewhere disallowed. `browser_type` and `browser_extract` act on the page already loaded and do not validate a URL; the confirmation gate is what stands between a loaded page and a side effect |
| Filesystem | `browser_screenshot` only, via `allowed_dirs` + sensitive names | `browser_extract` returns page text into the transcript with no path involved |
| Process | One lazily-started, process-global browser session behind an `RLock` | Closed at `atexit` and at server shutdown; `browser_session_scope()` for explicit close |

A browser can type into a form and submit it, which is a side effect
indistinguishable from a write. `browser_click` and `browser_type` therefore run
through the same confirmation gate as `shell_exec` and `git_commit`: the prompt
names the exact target, the approval is bound to the exact arguments, and it
cannot be replayed for a second call. The typed text is redacted from the
confirmation target when the selector names a credential field, because the
prompt is shown and logged.

`browser_navigate` is not confirmed. It is treated as an idempotent `GET`, the
same assumption `http_request` makes. A URL with a destructive effect behind a
GET is not distinguishable from a read, and that residual risk is stated rather
than hidden.

## 5. Evidence requirements

A browser tool reports a fact, so each such tool has a **registered verifier**
in `core/verification.py`, and the executor runs it after the call as a second,
independent observation. The rule is unchanged from Phase 3: a verifier never
replays a side effect and never trusts the call's own return value.

| Tool | Verifier id | Second observation | Outcome key |
|---|---|---|---|
| `browser_navigate` | `browser_navigate.reread_digest` | `inner_text("body")` re-read with the identical truncation, digest compared | `content_read_back_matched` |
| `browser_extract` | `browser_extract.reread_digest` | The extracted selector re-read, same truncation, digest compared | `content_read_back_matched` |
| `browser_type` | `browser_type.readback_value` | `input_value(selector)` compared with the text the call was given | `content_read_back_matched` |
| `browser_click` | `browser_click.state_digest` | Page-state digest (URL + `innerText` + input values) before vs. after | `state_read_back_matched` |
| `browser_screenshot` | `browser_screenshot.file_digest` | SHA-256 of the file on disk compared with the bytes reported | `content_read_back_matched` |

Four rules make these honest rather than decorative:

1. **Only a registered, trusted verifier mints a verdict.** The executor checks
   `_trusted_builtin_verifier_identity` against a class/method pair, so a
   subclass that overrides `verify` cannot claim a built-in's id. A tool called
   directly, outside the executor, reports `not_verified`.
2. **The evidence key is from the shared vocabulary.** `core/types.py` declares
   a fixed `_SAFE_VERIFICATION_EVIDENCE_KEYS` set and `AFFIRMATIVE_OUTCOME_KEYS`
   subset; `normalize_verification_result` drops anything else. A
   browser-specific key such as `file_digest_matched` would be silently
   discarded and turn a real match into `not_verified` - so the verifiers use
   the declared keys, not invented ones.
3. **A moved page is not compared.** Each verifier records the URL at capture
   time and re-checks it; if the session has navigated since, the verdict is
   `not_verified` with `page_moved`, because a re-read would describe a
   different document.
4. **Unobservable outcomes stay `not_verified`.** `browser_screenshot` with no
   `path` leaves nothing to re-hash; `browser_extract` with `links` or `tables`
   cannot be compared with a text digest; `browser_axtree` has no verifier at
   all. Those are reported as `not_verified`, never as `verified`.

What a `verified` browser receipt means, precisely: the text (or field value, or
file bytes) the tool reported is what a fresh observation found, at the same URL.
It does **not** mean the page is authoritative, that a click achieved its
intended effect (only that observable state changed), or that a sentence in the
final answer is supported by that passage. The claim-to-source join is still the
research path's job, and the browser adapter records no `source_provenance`, so
a browser-read page does not appear in the research quality report.

`test_the_verifiers_are_registered_and_their_verdicts_are_graded` pins the
verifier ids and the deliberate absence of one for `browser_axtree`; the
user-guide section is written from the same table so the two cannot drift apart.

### Screenshot and page-content verification

| Artifact | What it is | What it proves |
|---|---|---|
| `metadata["screenshot_base64"]` | PNG bytes of the viewport or full page | That a capture happened |
| `metadata["browser_evidence"]` | `captured_at`, `text_length`, `text_sha256` over the bounded body text | That this call reported this text - comparable, not independent |
| Returned body text | `inner_text`, truncated at 5000 chars, hashed in the evidence | That the DOM had text |
| `browser_extract` output | Selector text/links/tables, truncated at 10000 chars | Same |

The digest covers the *bounded* text the tool reported (including the
`[Content truncated]` marker), not the whole page. Comparing it with an
independent `http_request` capture therefore only agrees if the same truncation
rule is applied; a mismatch is not automatically a changed page.

Nothing compares a screenshot to a prior capture, and no OCR runs, so a
screenshot cannot verify that a page changed or that a specific string is
visible. A hashed digest per fetch now exists in `browser_evidence`, which is
the cheap half of "the page shows X"; nothing yet compares two digests in the
verification path, and no OCR step exists.

## 6. Failure and timeout behaviour

| Condition | Behaviour | Bounded? |
|---|---|---|
| Playwright missing | `success: false` + install hint, `failure_category: "tool_unavailable"`; no content, no metadata | n/a |
| URL rejected by SSRF guard | `success: false`, `failure_category: "permission_denied"`, browser never opened | n/a |
| No element matched (click) | `success: false` naming frames searched and up to 15 visible clickable elements | Strategy ladder is finite |
| Element exists but is not clickable | Next strategy attempted; real actionability check on click | 8 s main frame, 4 s per iframe |
| Navigation stalls | `page.goto(..., timeout=timeout_ms)`; `timeout_ms` clamped to 1000-120000 (default 30000) | Yes, by the requested timeout |
| Screenshot path denied | `success: false`, `failure_category: "permission_denied"`, nothing written | n/a |
| Confirmation refused (click/type) | `success: false`, `failure_category: "permission_denied"`, recorded as a **blocked** receipt with the confirmation id | n/a |
| Any other exception | `success: false` with the exception text and a normalized `failure_category` (`tool_error`, `timeout`, `permission_denied`, `tool_unavailable`) | n/a |

Two former defects are fixed here rather than documented: navigation now has a
caller-settable timeout that is passed to Playwright, and the session is closed
at `atexit` and at server shutdown instead of accumulating one browser per
long-lived process.

## 7. Install path

The extra is installed on this host:

```bash
uv sync --extra browser
python -m playwright install chromium
jarvis doctor
```

Acceptance for this document's status, all of it measured rather than assumed:

1. `browser_capability()` returns `available: True` and `initialized: True` once
   a browser has been launched - shown by `scripts/browser_demo.py` and by
   `test_capability_separates_installed_from_launched`.
2. A live end-to-end run opens a page, extracts a known string, and the
   orchestration summary reports each browser action as `verified` **because a
   registered verifier re-observed it** - shown by
   `tests/integration/test_phase6_browser_workflow.py` (CLI and HTTP API, five
   verified receipts each) and by `scripts/browser_demo.py` against
   `https://example.com`.
3. `tests/tools/test_browser_boundary.py` is updated where it asserted the old
   boundary. The "no verifier" assertion is replaced by one that pins the five
   verifier ids, the absence of one for `browser_axtree`, and the evidence-key
   vocabulary; the capability, spec/floor and confirmation assertions are kept.
4. The user guide's browser section describes the measured behaviour: the
   verifier table, its limits (a moved page, an in-memory screenshot, link and
   table extraction, a no-op click), the timeout range, and the confirmation
   decision.

Anything this host cannot show is stated rather than smoothed over: there is no
claim-to-source join for a browser-read page, no OCR over screenshots, and no
verifier for the accessibility tree.

## 8. CDP attach and browser extension boundary (2026-12-24)

The browser session now supports two transports behind the same five tools and
verifiers:

| Mode | How it is selected | Behaviour |
|---|---|---|
| Managed headless/headed launch | Default, or `OPENJARVIS_BROWSER_HEADLESS=0` | Launches Playwright Chromium, owns the tab, closes everything on session close. |
| CDP attach | `OPENJARVIS_BROWSER_CDP_URL=http://127.0.0.1:9222` (or a `ws://` browser endpoint) | Calls `chromium.connect_over_cdp`, reuses the most recent existing tab when present, otherwise opens one. Closing the OpenJarvis session stops the Playwright driver only and never closes the user's existing browser or tab; a tab created by OpenJarvis is closed. |

`browser_capability()` / `jarvis doctor` report the selected transport and
`cdp_configured`, while `browser_session_state()` reports `transport` and
`cdp_attached`. All navigation/redirect SSRF checks, confirmation gates,
evidence hashes and verifiers are unchanged in CDP mode. To expose a browser for
attach, start it yourself, for example:

```text
chrome.exe --remote-debugging-port=9222 --user-data-dir=%TEMP%\jarvis-cdp-profile
```

The CDP endpoint is a privileged control surface: bind it to loopback and never
expose it on a network. A packaged Chrome/Edge extension that uses
`chrome.debugger` to export CDP or a local native-messaging bridge is **not**
shipped in this repository; the supported integration path is direct CDP attach
to a browser started with a remote-debugging port. This limitation is stated
explicitly rather than implying an extension exists.

**Closure decision (OJ-P17-M01, 2026-12-24):** the extension/native-messaging
bridge stays intentionally unshipped; direct CDP attach remains the supported
path and no additional extension code is in scope. The CDP path was re-verified
live against an installed Chromium browser (Edge 159) launched on a loopback
remote-debugging port: capability reported `transport=cdp`, an existing tab was
reused, `browser_navigate` succeeded, and closing the OpenJarvis session left
the user's browser process and tab open (evidence in the OJ-P17-M01 evidence
folder, `cdp_live_probe.json`).
