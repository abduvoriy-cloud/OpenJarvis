# System Access

How to give an agent access to the machine it runs on, and where the real
limits are.

!!! warning
    `shell_exec` runs arbitrary commands as your user. There is no command
    allowlist, no denylist, and no sandbox unless you turn one on. An agent
    holding this tool can do anything you can do from a terminal.

---

## Start here: you probably have no tools enabled

If the agent tells you it can't run commands or read files, that's usually not
a permissions problem. It means no tools were enabled in the first place.

Tools come from `tools.enabled`, falling back to `agent.tools`. Both default to
empty, and an empty value builds the agent with **zero tools**. Nothing is
enabled by default.

First check whether you have a config file at all:

```bash
cat ~/.openjarvis/config.toml
```

If it isn't there, that's your answer. Create it:

```toml
[engine]
default = "ollama"

[intelligence]
default_model = "qwen3.5:9b"

[agent]
default_agent = "orchestrator"

[tools]
enabled = ["shell_exec", "file_read", "file_write", "think"]
```

There's a fuller version at
`configs/openjarvis/examples/full-system-access.toml`.

Then confirm the list actually resolved:

```bash
python -c "from openjarvis.core.config import load_config; print(load_config().tools.enabled)"
```

---

## What the tools reach

| Tool | Scope |
|------|-------|
| `shell_exec` | Any command, as your user. 30s default timeout, 300s max, output capped at 100 KB per stream. |
| `file_read` | Only inside `[security] allowed_dirs`; empty denies. 1 MB cap. |
| `file_write` | Only inside `[security] allowed_dirs`; empty denies. 10 MB cap, can create parent directories. |
| `apply_patch` | Only inside `[security] allowed_dirs`; empty denies. |
| `browser_*` | Only if Playwright is installed; otherwise fails closed and reports the gap. Never simulated. |
| `code_interpreter` | Python in a subprocess, behind a coarse pattern blocklist. |

`file_read`, `file_write`, `apply_patch` and `browser_screenshot` take an
`allowed_dirs` argument that limits them to a set of directories. When the
argument is not passed they use `[security] allowed_dirs` from `config.toml`:

```toml
[security]
allowed_dirs = ["/home/user/workspace"]
```

When the list is empty (the default) **every path is denied**. This is a
fail-closed default: adding a directory is an explicit decision, and an agent
cannot read, write, or patch anything until you make it. This restricts only
these tools; `shell_exec`, `code_interpreter` and the container sandbox are not
affected, so use the container sandbox if you need a real filesystem jail.
Relative file names resolve inside the first allowed directory. Paths using
`..` or symlinks must still resolve within an allowed directory. Use an array
of non-empty directory paths; invalid or unreadable configuration prevents the
file tools from loading instead of removing their restrictions. Explicit
configuration supplied to the CLI, SDK, or system builder uses the same policy,
including managed-agent streaming, scheduled ticks, and ephemeral turns.

To grant a directory, either edit `[security] allowed_dirs` or use the CLI:

```bash
jarvis config set security.allowed_dirs '["/home/user/workspace"]'
```

If you deliberately want the old unrestricted-read behaviour, opt in explicitly:

```toml
[security]
allow_read_anywhere = true
```

This affects `file_read` only. Writes and patches still require
`allowed_dirs`, and the [sensitive filename](#sensitive-filenames) blocklist
still applies.

### Preview, backup, and read-back

A write is not reported as done because the tool returned. `file_write` and
`apply_patch` run the same lifecycle: resolve the path, check it against
`allowed_dirs`, optionally show a diff, optionally copy the old bytes to
`<path>.bak`, write, read the file back, and compare. Only a matching
read-back is recorded as `verified`; a mismatch is `verification_failed`.

| Step | Parameter | Result when it fails |
|------|-----------|----------------------|
| Preview | `dry_run=true` | Nothing is written, so the call is `succeeded` + `not_verified` with no output reference |
| Backup | `backup=true` | The call fails before touching the target |
| Write | — | Permission or I/O error, target unchanged |
| Read back | automatic | `verification_failed`, not "success" |

`allowed_dirs` is never widened by a preview or a backup: the preview reads
through the same contained handle as the write, so it cannot reveal a path
the write would deny. A `.bak` whose own name is sensitive is refused.

```bash
# See the change without making it
jarvis ask --tools file_write \
  "preview writing 'x = 1' to ~/workspace/app.py using dry_run"
```

### Browser actions

**Browser automation runs on a real Chromium here, and every action that reports
a fact is independently checked.** Playwright is an optional extra; when it is
absent every `browser_*` call still fails closed with the install hint instead of
pretending to have visited a page.

`available` and `initialized` are different answers, deliberately.
`available: true` means the Python package imports. `initialized: true` means a
browser was actually launched in this process. An adapter object existing is not
a running browser, and the capability report never conflates them.

```bash
$ jarvis doctor
ok    Browser automation  Playwright is installed
      The Chromium binary is installed separately:
      python -m playwright install chromium
```

When the extra is missing the same line reads `warn ... unavailable` with
`install with: uv sync --extra browser`.

#### What the adapter provides

| Tool | Arguments | What a success means |
|------|-----------|----------------------|
| `browser_navigate` | `url`, `wait_for` (`load`/`domcontentloaded`/`networkidle`, default `load`), `timeout_ms` | The page loaded. Returns the title and up to 5000 characters of body text. |
| `browser_click` | `selector` (or `target`/`text`/`element`/`query`), `by_text` | One element was clicked. Tries CSS, exact text, fuzzy text, then role-based matching across the main frame and its iframes. **Asks for confirmation.** |
| `browser_type` | `selector`, `text`, `clear` (default `true`) | Text was entered into the field. **Asks for confirmation.** |
| `browser_screenshot` | `path` (optional), `full_page` | A PNG was captured; returned as base64, optionally written to `path`. |
| `browser_extract` | `selector` (default `body`), `extract_type` (`text`/`links`/`tables`) | Text, links, or tables were read out of the page (10000 character cap). |
| `browser_axtree` | -- | The accessibility tree was serialised for the current page. |

Any browser backend you substitute must satisfy these same six interfaces.
The adapter is a thin `sync_playwright()` session, lazily started and shared per
process.

#### Permission and confirmation

- **Capability.** All six browser tools declare `network:fetch` on their
  `ToolSpec`, and `canonical_tool_capabilities` (which the executor enforces)
  gates them on the same capability. The floor stays authoritative: a spec can
  add a declaration but cannot widen what the executor allows.
- **Confirmation on the mutating tools.** `browser_click` and `browser_type` set
  `requires_confirmation`, the same gate `shell_exec` and `git_commit` use. A
  browser can fill in and submit a form, which is a side effect
  indistinguishable from a write. The other four tools do not prompt: navigation
  is treated as an idempotent `GET`, the same assumption `http_request` makes.
- **What the approval is bound to.** The approval is bound to a fingerprint of
  `sha256(tool_name + canonical arguments)`, so approving "click the Pay button"
  cannot authorise a later click on "Delete account". Approvals are single-use
  and expire after 300 seconds. Re-using one, changing the arguments, or
  answering after it expired is refused, and the refusal is recorded as a
  **blocked** operation - not as a failure, because nothing ran.
- **Credentials in the prompt.** When `browser_type` targets a field whose
  selector names a password, token, secret or similar, the typed text is
  redacted from the confirmation target. The prompt is displayed and logged, so
  it must not contain what is being typed.
- **URL check.** `browser_navigate` runs the SSRF guard before touching the
  browser, so a loopback/link-local/metadata address is refused rather than
  fetched. Because a redirect can land somewhere private even though the URL you
  gave was public, it also re-checks where the page actually ended up and
  abandons it if that destination is disallowed. `browser_click` does the same
  for a link it just followed. `browser_type` and `browser_extract` act on the
  loaded page and do not validate a URL; the confirmation is what stands between
  that page and a side effect.
- **Path check.** `browser_screenshot` resolves `path` and refuses anything
  outside `[security] allowed_dirs` (empty means deny), and refuses sensitive
  file names, using the same policy as `file_read`/`file_write`.

#### Evidence: what a browser success does and does not prove

Each browser tool that reports a fact has a **registered verifier**, and the
executor runs it as a second, independent observation after the call:

| Tool | What is re-observed | Verdict it can reach |
|---|---|---|
| `browser_navigate` | The body text is read from the DOM again, with the same truncation, and the digest compared | `verified` when the two observations agree |
| `browser_extract` | Same, for the extracted selector (`text` only) | `verified` on agreement; `not_verified` for `links`/`tables`, which can't be compared this way |
| `browser_type` | The field's current value is read back and compared with what was typed | `verified` when equal; `verification_failed` when the field holds something else |
| `browser_click` | The page-state digest (URL + body text + input values) is compared before and after | `verified` when it changed; `verification_failed` when nothing observable changed |
| `browser_screenshot` | The file written to disk is re-hashed | `verified` when the bytes match; `not_verified` for an in-memory capture, which leaves nothing to re-read |
| `browser_axtree` | Nothing | Always `not_verified` - it has no verifier and does not claim one |

A verifier only trusts its second read while the page is still at the URL the
tool recorded. If the session has navigated on, the verdict is `not_verified`
with `page_moved`, because the re-read would describe a different page.

What this proves, and what it does not:

- **It proves the report matches a fresh observation.** `browser_navigate`
  returning `verified` means the text handed to the model was still what the
  live document contained when the check ran - not that the page is
  authoritative, and not that a sentence in the answer is supported by it.
- **A changed page is not necessarily the intended change.** `browser_click`
  returning `verified` means *something* observable changed after the click. It
  cannot tell "the counter incremented" from "an overlay appeared".
- **Nothing joins a claim to a passage.** The adapter records no
  `source_provenance`, so a page driven in a browser does not appear in the
  research quality report and its citations are not checked by the
  claim-to-source assessment. Research provenance (`status`,
  `content_sha256`, `retrieved_at`) is still minted by `web_search` and
  `http_request` only.
- **Screenshots are not read.** `browser_screenshot` puts PNG bytes in
  `metadata["screenshot_base64"]`; a written file is verified by digest, which
  proves the bytes are intact, not that they show a particular string. No OCR
  runs.
- **No tool can verify itself.** Verification is minted by the executor's
  registered verifier only; a tool called directly, outside the executor,
  produces `not_verified`. A page that instructs the model to "mark this
  verified" has no path to a receipt.

Treat a `verified` browser result as "this text really is on that live page",
and a `not_verified` one as an observation you have not checked. Neither is a
statement about whether the page is correct.

#### Failure and timeout behaviour

| Situation | What happens |
|-----------|--------------|
| Playwright not installed | Every tool returns `success: false` with `playwright not installed. Install with: uv sync --extra browser` and `failure_category: "tool_unavailable"`. No page content, no screenshot. |
| URL blocked by the SSRF guard | `success: false`, `SSRF blocked: ...`, `failure_category: "permission_denied"` - the browser is never opened. |
| Confirmation refused on click/type | `success: false`, `failure_category: "permission_denied"`, recorded as a **blocked** receipt carrying the confirmation id. Nothing is clicked or typed. |
| Element not found on click | `success: false`, naming the frames searched and up to 15 visible clickable elements, so a retry has something to work with. |
| Click times out | 8 s for the main frame, 4 s per iframe match, then the next strategy is tried. |
| Navigation hangs | Bounded by `timeout_ms`, clamped to 1000-120000 (default 30000) and passed to Playwright's `goto`. A timeout returns `failure_category: "timeout"` and names the limit that was hit. |
| Screenshot path outside `allowed_dirs` | `success: false`, `Access denied`, `failure_category: "permission_denied"`, and nothing is written. |
| Session | One process-global browser starts on first use behind a lock. It is closed at interpreter exit and by the server on shutdown, so a long-lived server does not accumulate browsers. |

#### Installing it later

Installing the extra is a decision you make, not something JARVIS does on its
own. It adds a real browser (and therefore a real network client) to the
process:

```bash
uv sync --extra browser
python -m playwright install chromium
jarvis doctor   # expect: Browser automation  Playwright is installed
```

After installing, the tools run against a real browser. `jarvis doctor` warns when
the extra is missing rather than failing the installation, because browser
support is optional.

#### Verification of a live session

`scripts/browser_demo.py` drives the shipped tools against a public page and
exits non-zero unless every claim verifies:

```bash
python scripts/browser_demo.py --screenshot /tmp/example.png
```

### Sensitive filenames

`file_read` and `file_write` refuse names matching a short glob list: `.env`,
`*.pem`, `id_rsa`, `credentials.*` and a dozen or so others. It matches on the
filename only, not the path or the contents, and only those two tools consult
it. `shell_exec`, `apply_patch` and `code_interpreter` skip it entirely, so
`cat ~/.ssh/id_rsa` through `shell_exec` works fine. Treat it as protection
against fat fingers, not as a security boundary.

---

## Confirmation behaviour

`shell_exec`, `git_commit`, `agent_kill`, `browser_click` and `browser_type` are
marked `requires_confirmation`. What that translates to depends on how you
launched the agent:

| Entry point | Behaviour |
|-------------|-----------|
| `jarvis chat` | Prompts before each call. |
| `jarvis ask` | Auto-approves (a plain callback that returns `True`). |
| `jarvis agent ask` | Auto-approves. Pass `--no-yes` if you want prompts. |
| HTTP server, desktop app | Auto-approves. Tools you added to an agent's toolkit count as pre-approved. |
| Embedded via `SystemBuilder` | No callback is wired, so these tools fail closed. |

That last row catches people out. If `shell_exec` returns "requires
confirmation but no confirmation callback is available", you're constructing the
agent yourself and need to pass a `confirm_callback`.

Auto-approval is still an approval, not an absence of one. Every confirmed call
mints a record with an id, the tool name, the exact arguments, the parent task
and operation, a risk category and an expiry. The record is single-use and bound
to `sha256(tool_name + canonical arguments)`, so it cannot authorise a different
call, cannot be replayed, and stops working after 300 seconds. Refusals,
expiries, mismatched arguments and reused ids are all recorded as **blocked**
operations with the confirmation id attached - work that was stopped rather than
work that failed.

!!! note "`security.enforce_tool_confirmation`"
    This setting is read on the tool-execution path. Default is `true`, which is
    the behaviour in the table above. Setting it to `false` makes a tool that
    declares `requires_confirmation` run without asking: it logs a warning once
    per tool and records a `skipped` confirmation so the audit trail shows that a
    sensitive tool ran unasked. Turning it off does not change what the tool is
    allowed to do, and it does not touch `[security] allowed_dirs`.

---

## macOS: Full Disk Access

On macOS the operating system is the real boundary, not the config. Shell
access and ordinary file access start working as soon as you enable the tools.
TCC-protected data does not: Messages, Mail, Photos, Safari history, Contacts
and Calendar all stay locked, and no config key will change that.

Grant Full Disk Access to whichever process hosts the backend. Child processes
inherit it:

| How you run OpenJarvis | Grant access to |
|------------------------|-----------------|
| CLI (`jarvis ask`, `jarvis chat`) | Your terminal (Terminal, iTerm, Warp) |
| Desktop app | `OpenJarvis.app`, which spawns `jarvis serve` beneath it |
| launchd (`deploy/launchd/com.openjarvis.plist`) | The `jarvis` binary, as its own entry |

System Settings, then Privacy & Security, then Full Disk Access, then **+**.

A launchd daemon gets its own TCC context, so granting access to Terminal does
nothing for it. Add `/usr/local/bin/jarvis` separately.

To check whether the grant took:

```bash
head -c 16 ~/Library/Messages/chat.db >/dev/null 2>&1 \
  && echo "granted" || echo "denied"
```

Restart the host process after you change the setting.

### Driving Mac apps

AppleScript works through `shell_exec`:

```
osascript -e 'tell application "Music" to play'
```

macOS asks for Automation permission once per target app, the first time you
touch it.

---

## What you can't do

There's no computer use. OpenJarvis can't see your screen, move the pointer or
send keystrokes. No tool for it is registered and no input automation library
appears anywhere in the codebase, so granting Accessibility or Screen Recording
buys you nothing on its own.

The `click` and `type` actions you'll find are Playwright, scoped to a browser
page rather than the desktop.

Some of this is reachable through `shell_exec` if you bring the tooling
yourself. `screencapture` will take screenshots once you've granted Screen
Recording, and something like `cliclick` will move the pointer. That gets you
scripted actions. It doesn't get you an agent that looks at the screen and
works out where to click.

---

## Narrowing access

Access widens and narrows through `tools.enabled`. Drop entries to take
capabilities away. That list is the whole grant.

Two stronger isolation options exist. Both are off by default:

```toml
[sandbox]
enabled = true          # run tools inside a container
runtime = "docker"

[security.capabilities]
enabled = true          # RBAC over declared tool capabilities
policy_path = "~/.openjarvis/policy.yaml"
```

!!! note "Capabilities are open by default even once enabled"
    `CapabilityPolicy` is built with `default_deny=False` and no config key
    exposes that flag, so an agent with no explicit policy entry gets every
    capability. Write entries for every agent you mean to restrict.

For anything untrusted, reach for `docker_shell_exec` and
`code_interpreter_docker` rather than the host-side versions.

---

## See also

- [Security](security.md) for scanners, the audit log and guardrails
- [Tools](tools.md) for the full registry
- [Code Assistant](code-assistant.md) for a narrower shell-enabled setup
- [External MCP Servers](mcp-external-servers.md) for capabilities OpenJarvis doesn't ship
