# Security

OpenJarvis includes a security layer that scans prompts and model outputs for secrets, personally identifiable information (PII), and sensitive file paths. The system is designed to be composable: scanners run as a pipeline, and the `GuardrailsEngine` wrapper drops in front of any inference backend without changing how the rest of your code works.

## Three layers of security review

OpenJarvis separates host posture, application data boundaries, and runtime prompt guardrails:

| Layer | Command / component | What it checks |
| --- | --- | --- |
| Host scan | `jarvis scan` | Disk encryption, cloud-sync agents, exposed engine ports, remote-access tools |
| Data-boundary scan | `jarvis scan --data-boundaries` | Configured inference, memory, traces, channels, tools, and local stores |
| Runtime guardrails | `GuardrailsEngine` / BoundaryGuard | Secrets, PII, and file-policy violations in live prompts and outputs |

Use the host scan before storing sensitive data on the machine. Use the data-boundary scan to verify whether your `config.toml` is local-only, cloud-capable, or mixed. Use BoundaryGuard during inference when you need live redaction or blocking.

See [Data Boundary Scan](data-boundary-scan.md) for the application config diagnostic and [BoundaryGuard](#guardrailsengine) below for runtime scanning.

---

## Overview

The security module has five independently usable components:

<div class="grid cards" markdown>

- :material-check-decagram: **Tool Confirmation**

    ---

    Consequential tools wait for a human decision bound to the exact call, single-use and expiring. Channels reuse the same gate.

    [:octicons-arrow-right-24: Jump to Tool confirmation](#tool-confirmation)

- :material-shield-search: **GuardrailsEngine**

    ---

    Wraps any `InferenceEngine` with pre- and post-call scanning. Supports WARN, REDACT, and BLOCK modes.

    [:octicons-arrow-right-24: Jump to GuardrailsEngine](#guardrailsengine)

- :material-key-remove: **SecretScanner**

    ---

    Detects API keys, tokens, passwords, and connection strings in text.

    [:octicons-arrow-right-24: Jump to SecretScanner](#secretscanner)

- :material-account-lock: **PIIScanner**

    ---

    Detects email addresses, SSNs, credit card numbers, phone numbers, and public IPs.

    [:octicons-arrow-right-24: Jump to PIIScanner](#piiscanner)

- :material-file-lock: **File Policy**

    ---

    Blocks access to `.env`, `*.pem`, `id_rsa`, and other credential files.

    [:octicons-arrow-right-24: Jump to File Policy](#file-policy)

</div>

---

## Capability policies and runtime identities

Capability checks restrict tool dispatch and direct agent operations. Built-in
requirements cannot be weakened by omitting them from a tool's metadata. Remote
MCP tools require `tool:invoke`, and third-party tools can declare additional
requirements. Capability grants do not bypass a tool's confirmation requirement.

The `shared` and `server` security profiles enable capabilities with
`default_deny = true`. Without a policy file, their baseline grants new agents
`file:read`, `network:fetch`, `memory:read`, and `memory:write`. Code execution,
file writes, channel sends, scheduling, and administrative operations require
additional grants. The personal/default profile keeps capability checks opt-in.

To choose the exact grants, configure a policy file:

```toml
[security]
profile = "shared"

[security.capabilities]
policy_path = "/absolute/path/capabilities.json"
```

Individual fields override the profile: specifying only `policy_path` preserves
its enabled, default-deny behavior. An explicit `enabled = false` disables the
capability check, and an explicit `default_deny = false` allows capabilities not
otherwise denied. When capabilities are enabled, policy initialization failure
stops startup in every profile. Shared/server profiles also stop if rate-limit
initialization fails. Missing or malformed policy files are errors; the native
Rust capability backend remains required.

An explicit policy file receives **no automatic baseline grants**. For example,
this policy permits reads through MCP and denies other capabilities:

```json
{
  "agents": [
    {"agent_id": "mcp", "grants": [{"capability": "file:read"}]}
  ]
}
```

`{"agents": []}` denies all capability-bearing operations when
`default_deny = true`. The reviewed `calculator` and `think` tools require no
capability. A `_default` entry supplies grants for identities without their own
entry; a specific identity's policy takes precedence over `_default`.

| Execution path | Policy identity |
| --- | --- |
| Managed-agent tick or stream | The managed agent's ID |
| CLI, SDK, or selected server agent | The selected runtime agent name/ID |
| Server agent-management API | `server:api` |
| Standalone MCP executor | `mcp`, unless explicitly overridden |
| Learning environment | `learning`, unless explicitly overridden |
| Scheduler without a selected agent | `scheduler` |

Rate-limit keys include both identity and tool name. The audit log records tool
completion, capability denials, and rate-limit denials with that identity.

---

## GuardrailsEngine

`GuardrailsEngine` wraps any `InferenceEngine` and scans both the input messages and the output content. It is not registered in `EngineRegistry` — you create it directly by wrapping an existing engine instance.

### Modes

| Mode | Constant | Behavior |
|------|----------|----------|
| Warn | `RedactionMode.WARN` | Publish a `SECURITY_ALERT` event but pass the text through unchanged. Default. |
| Redact | `RedactionMode.REDACT` | Replace matches with `[REDACTED:pattern_name]` before passing to/from the engine. |
| Block | `RedactionMode.BLOCK` | Raise `SecurityBlockError` immediately when findings are detected. |

### Basic Usage

=== "Warn mode (default)"

    ```python title="warn_mode.py"
    from openjarvis.engine.ollama import OllamaEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.security.types import RedactionMode
    from openjarvis.core.types import Message, Role

    engine = OllamaEngine()
    guarded = GuardrailsEngine(engine)  # (1)!

    messages = [Message(role=Role.USER, content="My API key is sk-abc123xyz")]
    response = guarded.generate(messages, model="qwen3:8b")
    # The key is logged as a warning but the text is passed unchanged
    print(response["content"])
    ```

    1. Defaults to `mode=RedactionMode.WARN`, `scan_input=True`, `scan_output=True`.

=== "Redact mode"

    ```python title="redact_mode.py"
    from openjarvis.engine.ollama import OllamaEngine
    from openjarvis.security.guardrails import GuardrailsEngine
    from openjarvis.security.types import RedactionMode
    from openjarvis.core.types import Message, Role

    engine = OllamaEngine()
    guarded = GuardrailsEngine(engine, mode=RedactionMode.REDACT)  # (1)!

    messages = [Message(role=Role.USER, content="My key is sk-abc123xyz, help me debug")]
    response = guarded.generate(messages, model="qwen3:8b")
    # Input sent to engine: "My key is [REDACTED:openai_key], help me debug"
    ```

    1. Sensitive patterns in input messages are replaced before reaching the model.

=== "Block mode"

    ```python title="block_mode.py"
    from openjarvis.engine.ollama import OllamaEngine
    from openjarvis.security.guardrails import GuardrailsEngine, SecurityBlockError
    from openjarvis.security.types import RedactionMode
    from openjarvis.core.types import Message, Role

    engine = OllamaEngine()
    guarded = GuardrailsEngine(engine, mode=RedactionMode.BLOCK)

    try:
        messages = [Message(role=Role.USER, content="AKIA1234567890ABCDEF")]
        guarded.generate(messages, model="qwen3:8b")
    except SecurityBlockError as exc:
        print(f"Blocked: {exc}")
        # Blocked: Security scan blocked input: 1 finding(s) detected
    ```

### Constructor Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `engine` | `InferenceEngine` | — | The wrapped inference engine |
| `scanners` | `list[BaseScanner]` | `[SecretScanner(), PIIScanner()]` | Scanners to run |
| `mode` | `RedactionMode` | `WARN` | Action on findings |
| `scan_input` | `bool` | `True` | Scan input messages |
| `scan_output` | `bool` | `True` | Scan output content |
| `bus` | `EventBus` | `None` | Event bus for security events |

### Event Bus Integration

When a `bus` is provided, `GuardrailsEngine` publishes events on every scan result:

| Event | When |
|-------|------|
| `SECURITY_ALERT` | Findings detected in WARN or REDACT mode |
| `SECURITY_BLOCK` | Findings detected in BLOCK mode |

You can subscribe to these events with an `AuditLogger` to build a persistent security event log. See [Audit Logger](#audit-logger) below.

### Custom Scanners

You can pass any set of `BaseScanner` subclasses to restrict or extend scanning:

```python title="custom_scanners.py"
from openjarvis.security.guardrails import GuardrailsEngine
from openjarvis.security.scanner import SecretScanner
from openjarvis.security.types import RedactionMode

# Only scan for secrets, skip PII
guarded = GuardrailsEngine(
    engine,
    scanners=[SecretScanner()],
    mode=RedactionMode.REDACT,
)
```

### Streaming

For streaming calls, `GuardrailsEngine.stream()` and `GuardrailsEngine.stream_full()` scan input messages before calling the wrapped engine when `scan_input=True` (the default). WARN publishes an alert and forwards the original content, REDACT forwards sanitized content, and BLOCK raises `SecurityBlockError` before the wrapped engine is called. Input scanning begins when the returned async iterator is first advanced.

Both methods yield output in real time and, when `scan_output=True`, scan the accumulated output after the stream ends to publish alerts. Tokens and structured chunks are delivered unchanged in every mode.

!!! warning "Streaming and BLOCK mode"
    BLOCK and REDACT enforce policy on input during streaming; neither can block or sanitize output that has already been delivered. Use `generate()` with REDACT if you need guardrails to sanitize model output before returning it.

---

## SecretScanner

`SecretScanner` detects API keys, tokens, passwords, and other credentials using regex patterns. Each pattern has an associated `ThreatLevel`.

### Pattern Reference

| Pattern Name | Threat Level | Matches |
|---|---|---|
| `openai_key` | CRITICAL | `sk-` followed by 20+ alphanumeric chars |
| `anthropic_key` | CRITICAL | `sk-ant-` followed by 20+ chars |
| `aws_access_key` | CRITICAL | `AKIA` followed by 16 uppercase alphanumeric chars |
| `github_token` | CRITICAL | `ghp_`, `gho_`, `ghs_`, `ghr_`, `github_pat_` followed by 36+ chars |
| `stripe_key` | CRITICAL | `sk_live_`, `sk_test_`, `pk_live_`, `pk_test_` followed by 20+ chars |
| `private_key` | CRITICAL | PEM private key header `-----BEGIN PRIVATE KEY-----` |
| `password_assignment` | HIGH | `password = "..."`, `passwd: "..."`, etc. |
| `db_connection_string` | HIGH | `postgres://`, `mysql://`, `mongodb://`, `redis://` URLs |
| `slack_token` | HIGH | `xoxb-`, `xoxp-`, `xoxo-`, `xoxr-`, `xoxs-` followed by token |
| `generic_api_key` | HIGH | `api_key = "..."`, `secret_key = "..."`, `auth_token = "..."` |

### Direct Usage

```python title="secret_scanner.py"
from openjarvis.security.scanner import SecretScanner

scanner = SecretScanner()

# Scan text
result = scanner.scan("My key is sk-abc123xyz789 and it is secret")
print(result.clean)           # False
print(result.highest_threat)  # ThreatLevel.CRITICAL
for finding in result.findings:
    print(f"  {finding.pattern_name}: {finding.description} at [{finding.start}:{finding.end}]")

# Redact text
clean = scanner.redact("Token: sk-abc123xyz789")
print(clean)  # Token: [REDACTED:openai_key]
```

---

## PIIScanner

`PIIScanner` detects personally identifiable information using regex patterns calibrated for common US formats.

### Pattern Reference

| Pattern Name | Threat Level | Matches |
|---|---|---|
| `us_ssn` | CRITICAL | `XXX-XX-XXXX` format Social Security Numbers |
| `credit_card_visa` | CRITICAL | Visa card numbers (16 digits starting with 4) |
| `credit_card_mastercard` | CRITICAL | Mastercard numbers (16 digits starting with 51–55) |
| `credit_card_amex` | CRITICAL | Amex numbers (15 digits starting with 34 or 37) |
| `email` | MEDIUM | Standard email addresses |
| `us_phone` | MEDIUM | US phone numbers in common formats |
| `ipv4_address` | LOW | IPv4 addresses (every octet 0–255, not part of a longer dotted number) |

!!! note "Private IP addresses"
    The `ipv4_address` pattern does not exclude private ranges (10.x.x.x, 172.16–31.x.x, 192.168.x.x, 127.x.x.x). Internal addresses are reported and redacted like any other IPv4 address. The same pattern set is used by the native scanner and by the pure-Python fallback that runs when the Rust extension is unavailable.

### Direct Usage

```python title="pii_scanner.py"
from openjarvis.security.scanner import PIIScanner

scanner = PIIScanner()

text = "Contact john@example.com or call 555-867-5309"
result = scanner.scan(text)

for finding in result.findings:
    print(f"{finding.pattern_name}: threat={finding.threat_level.value}")
# email: threat=medium
# us_phone: threat=medium

clean = scanner.redact(text)
print(clean)
# Contact [REDACTED:email] or call [REDACTED:us_phone]
```

---

## File Policy

The file policy module prevents access to credential and key files. It is used internally by `FileReadTool` and the memory ingest path, but you can use it directly.

### Sensitive File Patterns

The `DEFAULT_SENSITIVE_PATTERNS` frozenset contains the following glob patterns:

| Pattern | Description |
|---------|-------------|
| `.env`, `.env.*`, `*.env` | Environment variable files |
| `.secret`, `*.secrets` | Generic secret files |
| `credentials.*` | Credential files |
| `*.pem`, `*.key` | TLS/SSL certificates and private keys |
| `*.p12`, `*.pfx`, `*.jks` | PKCS and Java keystore files |
| `id_rsa`, `id_ed25519` | SSH private key files |
| `.htpasswd` | Apache password files |
| `.pgpass` | PostgreSQL password files |
| `.netrc` | FTP/SSH credential files |

### Usage

```python title="file_policy.py"
from pathlib import Path
from openjarvis.security.file_policy import is_sensitive_file, filter_sensitive_paths

# Check a single file
print(is_sensitive_file(".env"))           # True
print(is_sensitive_file("server.key"))     # True
print(is_sensitive_file("README.md"))      # False

# Filter a list of paths
paths = [
    Path("README.md"),
    Path(".env"),
    Path("src/main.py"),
    Path("server.pem"),
]
safe = filter_sensitive_paths(paths)
print(safe)  # [PosixPath('README.md'), PosixPath('src/main.py')]
```

### Integration with FileReadTool

The built-in `FileReadTool` automatically calls `is_sensitive_file()` before reading any path. Attempts to read sensitive files raise an error rather than returning the file content. This behavior cannot be disabled at the tool level — configure the agent not to have `FileReadTool` if you need unrestricted file access.

---

## Audit Logger

The `AuditLogger` persists security events to an append-only SQLite database. It can subscribe to the event bus to capture events automatically, or you can call `log()` manually.

### Event Bus Integration (Automatic)

```python title="audit_bus.py"
from openjarvis.core.events import EventBus
from openjarvis.security.audit import AuditLogger
from openjarvis.security.guardrails import GuardrailsEngine
from openjarvis.security.types import RedactionMode
from openjarvis.engine.ollama import OllamaEngine

bus = EventBus()

# AuditLogger subscribes to SECURITY_SCAN, SECURITY_ALERT, SECURITY_BLOCK
audit = AuditLogger(db_path="~/.openjarvis/audit.db", bus=bus)

engine = OllamaEngine()
guarded = GuardrailsEngine(
    engine,
    mode=RedactionMode.WARN,
    bus=bus,
)

# Security events are now persisted automatically
```

### Manual Logging

```python title="audit_manual.py"
import time
from openjarvis.security.audit import AuditLogger
from openjarvis.security.types import SecurityEvent, SecurityEventType

audit = AuditLogger(db_path="./audit.db")

event = SecurityEvent(
    event_type=SecurityEventType.SECRET_DETECTED,
    timestamp=time.time(),
    findings=[],
    content_preview="sk-...",
    action_taken="redacted",
)
audit.log(event)
```

### Querying the Audit Log

```python title="audit_query.py"
from openjarvis.security.audit import AuditLogger

audit = AuditLogger(db_path="~/.openjarvis/audit.db")

# Recent events
events = audit.query(limit=20)

# Filter by event type
secret_events = audit.query(event_type="secret_detected")

# Filter by time range
import time
recent = audit.query(since=time.time() - 3600)  # last hour

# Count total events
print(f"Total events: {audit.count()}")

audit.close()
```

---

## Configuration

Security settings live in the `[security]` section of `~/.openjarvis/config.toml`.

```toml title="~/.openjarvis/config.toml"
[security]
enabled = true
scan_input = true
scan_output = true
mode = "warn"               # "warn" | "redact" | "block"
secret_scanner = true
pii_scanner = true
audit_log_path = "~/.openjarvis/audit.db"
enforce_tool_confirmation = true
ssrf_protection = true
```

### Configuration Reference

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | Enable the security subsystem |
| `scan_input` | `bool` | `true` | Scan user input messages |
| `scan_output` | `bool` | `true` | Scan model output content |
| `mode` | `str` | `"warn"` | Action on findings: `warn`, `redact`, or `block` |
| `secret_scanner` | `bool` | `true` | Run `SecretScanner` on all text |
| `pii_scanner` | `bool` | `true` | Run `PIIScanner` on all text |
| `audit_log_path` | `str` | `~/.openjarvis/audit.db` | Path to the SQLite audit log |
| `enforce_tool_confirmation` | `bool` | `true` | Whether a tool that declares `requires_confirmation` must be approved. Turning it off runs the tool and logs one warning per tool; channel turns always force enforcement on. See [System Access](system-access.md#confirmation-behaviour) for when prompts happen |
| `ssrf_protection` | `bool` | `true` | When on, `http_request` refuses private, loopback and cloud-metadata targets and re-checks every redirect hop. Turning it off skips those checks (for a local API endpoint, for example) and logs one warning; the flag is read by the CLI, `SystemBuilder` and orchestrator tool builders |

!!! tip "Start with warn, tighten later"
    `mode = "warn"` is a good starting point. It lets you observe what patterns are being triggered without disrupting normal usage. Switch to `"redact"` once you are satisfied that the scanner isn't producing too many false positives for your workload.

---

## Writing a Custom Scanner

Implement `BaseScanner` and pass an instance to `GuardrailsEngine`:

```python title="custom_scanner.py"
import re
from openjarvis.security._stubs import BaseScanner
from openjarvis.security.types import ScanFinding, ScanResult, ThreatLevel


class InternalUrlScanner(BaseScanner):
    """Detect internal service URLs that should not be shared externally."""

    scanner_id = "internal_urls"

    PATTERN = re.compile(r"https?://internal\.[a-z0-9.-]+\.[a-z]{2,}")

    def scan(self, text: str) -> ScanResult:
        findings = []
        for match in self.PATTERN.finditer(text):
            findings.append(ScanFinding(
                pattern_name="internal_url",
                matched_text=match.group(0),
                threat_level=ThreatLevel.MEDIUM,
                start=match.start(),
                end=match.end(),
                description="Internal service URL",
            ))
        return ScanResult(findings=findings)

    def redact(self, text: str) -> str:
        return self.PATTERN.sub("[REDACTED:internal_url]", text)


# Use with GuardrailsEngine
from openjarvis.security.guardrails import GuardrailsEngine
from openjarvis.security.types import RedactionMode

guarded = GuardrailsEngine(
    engine,
    scanners=[InternalUrlScanner()],
    mode=RedactionMode.REDACT,
)
```

---

## Tool confirmation

A tool that declares `requires_confirmation` (or whose capability policy marks
it consequential) does not run until a human approves **that exact call**. The
gate lives in `ToolExecutor` and is backed by one process-local
`ConfirmationBroker`:

- each blocked call opens one `ConfirmationRecord`, bound to a digest of the
  tool name and its full arguments — so an approval for `browser_click
  {"selector": "#buy"}` cannot be replayed for `#delete`;
- the record is single-use, expires on a TTL, and is redeemed through
  `broker.consume()`;
- a callback that raises, a missing callback, or a deferred answer is **not**
  approval;
- a refused call is recorded as a *blocked* receipt with the refusal reason,
  never as a failure and never as success.

`security.enforce_tool_confirmation` (default on) decides whether the gate asks.
Turning it off records a `skipped` confirmation for the audit trail rather than
running invisibly. A channel turn forces enforcement on for the duration of the
turn: a local-only "don't ask" preference must not travel through external text.

### Channel approvals

Channels use the same gate. A blocked call becomes a one-time `/approve` code
sent to a **paired** sender, and that code is bound to the channel, sender,
conversation, exact tool and arguments, and the operation's task and project:

- the code is single-use and expires (default 120s);
- a wrong or stolen code counts against the guesser and does not cancel the
  legitimate request;
- approval executes the captured call through a fresh `ToolExecutor` with
  `enforce_confirmation=True`, redeeming the record — a second gate check, not a
  bypass;
- the sender receives what actually happened, including the operation receipt id;
- approvals are process-local: after a restart a code is refused (`unknown`),
  and the sender is told to ask again. Pairing identities are the only durable
  part, stored hashed.

See [Channels → Approve a Consequential Operation](channels.md#approve-a-consequential-operation)
for the operator workflow.

---

## Credentials at rest

Tool and channel credentials saved by the app (Settings UI, `jarvis config`, or
the Python API) are encrypted at rest by default. `cryptography` and `keyring`
are core dependencies, installed by `uv sync`; the older
`security-signing` extra still works for compatibility.

### Where secrets live

With the default `auto` backend, credentials are stored in the operating
system keyring when one is available:

- Windows Credential Manager
- macOS Keychain
- Secret Service / KWallet on Linux desktops

If no OS keyring is available, the app falls back to owner-only Fernet-encrypted
files. Tool credentials use `~/.openjarvis/credentials.toml` with the key at
`~/.openjarvis/credentials.toml.key`; both have owner-only permissions (a real
DACL on Windows, `0o600` elsewhere). Connector and OAuth token files under
`~/.openjarvis/connectors/` use the same backend. When an OS keyring is used,
the connector file becomes a non-secret marker (`{"storage": "os-keyring"}`),
so existing paths and connection checks keep working without leaving a token
copy on disk.

Legacy plaintext files are still read for compatibility and move to the
selected secure backend on first use or when you run `jarvis credentials
migrate`. Migration verifies the destination by reading it back before retiring
the old file; a conflict or error leaves the existing file untouched and rolls
back any newly written keyring entries.

Choose the backend explicitly with `OPENJARVIS_CREDENTIAL_BACKEND`:

| Value | Behaviour |
|---|---|
| `auto` (default) | Use the OS keyring when available, otherwise encrypted files. |
| `file` | Always use Fernet-encrypted files; never probe the OS keyring. |
| `keyring` | Prefer the OS keyring, falling back to encrypted files if unavailable. |

Unknown values fall back safely to `file`.

### Commands

```bash
jarvis credentials status    # backend, store path, stored/encrypted flags
jarvis credentials migrate   # move legacy plaintext to OS keyring / encrypted files
jarvis credentials backup ~/backup/openjarvis-credentials.enc
jarvis credentials backup ~/backup/openjarvis-credentials.enc --include-keyring
jarvis credentials restore ~/backup/openjarvis-credentials.enc
jarvis credentials restore ~/backup/openjarvis-credentials.enc --overwrite
```

`migrate`, `backup` and `restore` ask for confirmation unless `--yes` is given,
and never print secret values. Backups are encrypted with a freshly generated
key saved beside the backup as `<output>.key`; existing backup or key files are
never overwritten. OS keyring entries are skipped unless `--include-keyring` is
passed, and the command lists what was skipped. Restore validates the whole
backup before writing anything, refuses to replace existing credentials unless
`--overwrite` is passed, and verifies restored values by reading them back.

### Failure modes are never silent

- **Plaintext fallback.** If encryption is genuinely unavailable, the store
  stays plaintext. `jarvis doctor` reports *Credential storage: Stored in
  plaintext*, and `credential_store_status()` returns `encrypted: False` —
  nothing claims a protection that is not real. Install the core dependencies
  with `uv sync` (or `uv sync --extra security-signing`).
- **A store that cannot be decrypted** (wrong or missing key, or an encrypted
  store with the crypto package unavailable). Loading returns an empty mapping
  and logs the reason, but the file is **not** renamed as "corrupt" and saving
  refuses with an error. Either would destroy the only copy of your credentials.
  `jarvis doctor` reports *Credential storage: Unreadable*. A legacy malformed
  plaintext file is still preserved with a `.corrupt-<timestamp>` suffix before
  recovery, and a keyring marker whose keyring entry is missing is reported
  rather than treated as empty data.

```python
from openjarvis.core.credentials import credential_store_status

status = credential_store_status()
# {"path": ".../credentials.toml", "encrypted": True,
#  "crypto_available": True, "reason": None,
#  "backend": "keyring", "keyring_available": True, "stored": True}
if status["reason"]:
    print("credential store unreadable:", status["reason"])
elif not status["encrypted"]:
    print("credentials are stored in plaintext")
```

Status keys are `path`, `encrypted`, `crypto_available`, `reason`, `backend`,
`keyring_available`, and `stored`. `backend` is one of `keyring`,
`encrypted_file`, `plaintext_file`, or `none`.

!!! note "This is not the vault"
    `jarvis vault` (`vault.enc` / `.vault_key`) is a separate encrypted store for
    ad-hoc secrets. The tool-credential store described here is what the Settings
    UI and `inject_credentials()` read at startup, so it has its own key file.

---

## Database backups

`jarvis backup` protects the built-in SQLite databases (`memory.db`,
`telemetry.db`, `traces.db`, `history.db`, `audit.db`, `sessions.db`,
`optimize.db`, `agents.db`). Credentials are separate — use
`jarvis credentials backup` for those.

Database backups are encrypted with Fernet by default:

```bash
jarvis backup create ~/backup/openjarvis-2026-12-28
jarvis backup verify ~/backup/openjarvis-2026-12-28/backup.manifest.json
jarvis backup restore ~/backup/openjarvis-2026-12-28/backup.manifest.json --overwrite
jarvis backup list ~/backup
```

- The default key lives at `<OPENJARVIS_HOME>/backup.key` with owner-only
  permissions, **not** inside the backup directory. Copy it separately when
  moving a backup off-site; without the key the encrypted `.bak` files cannot
  be restored. Pass `--key-file PATH` to create, verify, or restore with another
  key location.
- `create` uses SQLite's online backup API, checks each snapshot with
  `PRAGMA quick_check`, and refuses to overwrite existing backup files or a
  manifest. Existing keys are never overwritten; an invalid key file is a hard
  error.
- `verify` checks every file's SHA-256 against the manifest, decrypts encrypted
  backups, and re-checks that the plaintext is a healthy SQLite database.
- `restore` performs all checks (hashes, decryption, key id, SQLite sanity)
  before staging anything. A wrong or missing key, tampered ciphertext, or
  failing integrity check refuses to restore and leaves existing databases
  untouched. Files are restored into the active `OPENJARVIS_HOME` (or an
  explicit `config_dir` in the Python API); existing databases are only
  replaced with `--overwrite`.
- `--no-encrypt` writes a legacy plaintext backup (manifest version 1) for
  compatibility. Pre-existing plaintext v1 backups remain verify/restore
  compatible, and new backups default to encrypted version 2.
- The manifest stores the non-secret `key_id` and hashes, never the key.

### Key recovery, escrow and rotation

`backup.key` is the only secret needed to decrypt encrypted backups. Keep a
recovery copy somewhere safe but separate from the backups:

```bash
jarvis backup key status
jarvis backup key export ~/backup/openjarvis-recovery.kit
jarvis backup key recover ~/backup/openjarvis-recovery.kit --yes
jarvis backup key rotate --yes
```

- `key status` reports whether a key exists, its `key_id`, and how many
  archived keys are present. It never prints key material.
- `key export` writes a passphrase-protected recovery kit (format
  `openjarvis-backup-key-kit`, version 1) using scrypt key derivation and
  Fernet ciphertext. The passphrase must be at least 12 characters; it is
  prompted for interactively (hidden) or read from a file with
  `--passphrase-file`, never passed on the command line. The kit is written
  with owner-only permissions and an existing kit is never overwritten.
- `key recover` restores the key from a kit. A wrong passphrase, malformed
  kit, out-of-range KDF parameters, or an existing different key without
  `--overwrite` is refused without writing anything. Recovering the same key
  is a no-op.
- `key rotate` creates a new active key and archives the previous key as
  `<OPENJARVIS_HOME>/backup.keys/<key_id>.key` (owner-only). Old backups stay
  verifiable and restorable because `verify`/`restore` resolve archived keys
  by the manifest's `key_id`. Existing backups and archived keys are never
  deleted or rewritten.

---

## Data boundary scan

See [Data Boundary Scan](data-boundary-scan.md) for the application config diagnostic (`jarvis scan --data-boundaries`).

---

## See Also

- [Data Boundary Scan](data-boundary-scan.md) — application config and local-store diagnostic (`jarvis scan --data-boundaries`)
- [Architecture: Security](../architecture/security.md) — pipeline design, event flow, and file policy integration
- [API Reference: Security](../api-reference/openjarvis/security/index.md) — full class and function signatures
- [Tools](tools.md) — how `FileReadTool` uses file policy
- [Configuration](../getting-started/configuration.md) — full config reference
