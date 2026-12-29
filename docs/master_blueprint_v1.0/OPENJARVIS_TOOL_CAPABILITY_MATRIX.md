# OpenJarvis Tool Capability & Permission Matrix

Mission: `OJ-P2-M02` — Capability/permission matrix & tool contract tests.

This document is generated from the live tool and channel registries by `scripts/tool_contract_matrix.py`. Do not edit it by hand; regenerate:

```bash
python -X utf8 scripts/tool_contract_matrix.py --markdown --output docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md
```

## Summary

| Metric | Value |
|---|---:|
| Advertised rows (`GET /v1/tools`) | 94 |
| Advertised by source | `channel` = 30, `tool` = 64 |
| Registered tools (incl. browser/desktop sub-tools) | 84 |
| Registered channel adapters | 30 |
| Direct tool rows | 62 |
| Aggregate surface rows (`browser`, `desktop`) | 2 |
| Channel adapter rows | 30 |
| Consequential rows | 64 |
| Read-only rows | 30 |
| Approval-required rows | 7 |
| Valid direct tool schemas | 62 |
| Invalid direct tool schemas | 0 |
| Contract defects | 0 |

## Contract Rules

- **`read`** requires no confirmation and declares only `file:read`, `memory:read`, or `network:fetch` (or no capability for the reviewed-safe `calculator` / `think`).
- **`consequential`** applies when confirmation is required or any declared capability is outside the read-only set. Unknown capabilities fail closed as consequential.
- **`approval_required`** is the tool spec's `requires_confirmation` flag. For the `browser` and `desktop` aggregate rows it is true when any child sub-tool requires confirmation.
- **Channel adapter rows** are picker surfaces (`source=channel`), not direct tool dispatches; they have no ToolSpec schema and carry outbound `channel:send` reach.
- **Browser and desktop aggregates** are picker surfaces for their sub-tools; the sub-tools are listed in the JSON matrix and must all be registered.

### Read-only advertised rows

`audio_transcribe`, `calculator`, `calendar_search`, `calendar_upcoming`, `check_permission`, `digest_collect`, `file_read`, `fx_macro_data`, `get_pending_actions`, `get_weather`, `git_diff`, `git_log`, `git_status`, `http_request`, `kg_neighbors`, `kg_query`, `knowledge_search`, `knowledge_sql`, `llm`, `memory_retrieve`, `memory_search`, `pdf_extract`, `retrieval`, `scan_chunks`, `think`, `web_search`, `workspace_analyze`, `workspace_list`, `workspace_read`, `workspace_search`

### Consequential advertised rows

`alarm_cancel`, `alarm_create`, `alarm_list`, `apply_patch`, `bluebubbles`, `browser`, `channel_list`, `channel_send`, `channel_status`, `code_interpreter`, `code_interpreter_docker`, `db_query`, `desktop`, `discord`, `docker_shell_exec`, `email`, `execute_pending_actions`, `feishu`, `file_write`, `git_commit`, `gmail`, `google_chat`, `image_generate`, `irc`, `kg_add_entity`, `kg_add_relation`, `line`, `mastodon`, `matrix`, `mattermost`, `memory_index`, `memory_manage`, `memory_store`, `messenger`, `nostr`, `queue_action`, `record_decision`, `reddit`, `reminder_cancel`, `reminder_create`, `reminder_due`, `reminder_list`, `repl`, `rocketchat`, `sendblue`, `shell_exec`, `signal`, `skill_manage`, `slack`, `teams`, `telegram`, `text_to_speech`, `twilio`, `twitch`, `twitter`, `user_profile_manage`, `viber`, `vision_screen`, `webchat`, `webhook`, `whatsapp`, `whatsapp_baileys`, `xmpp`, `zulip`

## Matrix

| Tool | Source | Kind | Capabilities | Risk | Approval | Schema contract |
|---|---|---|---|---|---|---|
| `alarm_cancel`<br>Cancel a pending alarm. Get the id from alarm_list; an unknown id is reported as an error. | tool | tool | `schedule:create` | consequential | no | valid (1 props / 1 required) |
| `alarm_create`<br>Set an alarm that JARVIS announces aloud when the scheduler is running ('wake me at 7:30 am'). Use daily=true for a repeating alarm every day at the same clock time. Use label for what the alarm is for; it is spoken as the alarm message. | tool | tool | `schedule:create` | consequential | no | valid (4 props / 1 required) |
| `alarm_list`<br>List pending alarms with their ids, next ring time, and labels. | tool | tool | `schedule:create` | consequential | no | valid (1 props / 0 required) |
| `apply_patch`<br>Apply a unified diff patch to a file. Supports standard unified diff format with context lines, additions, and removals. | tool | tool | `file:write` | consequential | no | valid (4 props / 1 required) |
| `audio_transcribe`<br>Transcribe an audio file to text. Supports mp3, wav, m4a, ogg, flac, and webm formats. | tool | tool | `file:read`, `network:fetch` | read | no | valid (3 props / 1 required) |
| `bluebubbles`<br>Bluebubbles messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `browser`<br>Web browser automation (navigate, click, type, screenshot, extract) | tool | aggregate | `network:fetch` | consequential | yes | aggregate (11 sub-tools; no direct ToolSpec) |
| `calculator`<br>Evaluate a mathematical expression safely. Supports arithmetic, math functions (sqrt, log, sin, cos), and constants. | tool | tool | — | read | no | valid (1 props / 1 required) |
| `calendar_search`<br>Search Apple Calendar events by title keyword. | tool | tool | `file:read` | read | no | valid (2 props / 1 required) |
| `calendar_upcoming`<br>Return upcoming Apple Calendar events. Reads directly from the local macOS Calendar database. | tool | tool | `file:read` | read | no | valid (1 props / 0 required) |
| `channel_list`<br>List available messaging channels. | tool | tool | `system:admin` | consequential | no | valid (0 props / 0 required) |
| `channel_send`<br>Send a message to a channel (Telegram, Discord, Slack, etc.). | tool | tool | `channel:send` | consequential | no | valid (3 props / 2 required) |
| `channel_status`<br>Check the connection status of the messaging channel. | tool | tool | `system:admin` | consequential | no | valid (0 props / 0 required) |
| `check_permission`<br>Check whether the user has a remembered permission decision for an action pattern. Returns 'always_approve', 'always_deny', or 'unknown'. | tool | tool | `memory:read` | read | no | valid (1 props / 1 required) |
| `code_interpreter`<br>Execute Python code and return what it prints (use print() to see results). Code is AST-validated and runs in a hardened, isolated subprocess (no imports of os/sys/subprocess/network, no file IO, no eval/exec). | tool | tool | `code:execute` | consequential | yes | valid (1 props / 1 required) |
| `code_interpreter_docker`<br>Execute Python code in an isolated Docker container. Provides sandboxed execution with resource limits (512MB memory, 1 CPU, no network, PID limit 100). | tool | tool | `code:execute` | consequential | yes | valid (1 props / 1 required) |
| `db_query`<br>Execute a SQL query against a SQLite or PostgreSQL database. Returns results as a formatted table. | tool | tool | `code:execute` | consequential | no | valid (5 props / 1 required) |
| `desktop`<br>Desktop screen observation and controlled interaction (capture, understand, click, type, scroll, activate) | tool | aggregate | `system:admin` | consequential | yes | aggregate (11 sub-tools; no direct ToolSpec) |
| `digest_collect`<br>Fetch recent data from configured connectors (email, calendar, health, tasks, etc.) and return a structured, human-readable summary grouped by section (Health, Messages, Calendar, Music) for digest synthesis. This is also the tool to use when the user asks in chat to check their email/inbox or calendar: pass sources=['gmail'] for email or ['gcalendar'] for calendar. | tool | tool | `memory:read`, `network:fetch` | read | no | valid (4 props / 1 required) |
| `discord`<br>Discord messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `docker_shell_exec`<br>Execute a shell command inside the task's Linux container (the /app working directory is mounted and writable). Use this for ALL filesystem operations, running scripts, and installing packages. Returns stdout/stderr/exit-code. | tool | tool | `code:execute` | consequential | yes | valid (3 props / 1 required) |
| `email`<br>Email messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `execute_pending_actions`<br>Execute all approved actions in the queue. Returns a JSON summary of what succeeded and what failed. | tool | tool | `channel:send`, `network:fetch`, `system:admin` | consequential | no | valid (1 props / 0 required) |
| `feishu`<br>Feishu messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `file_read`<br>Read the contents of a file. Returns the text content. | tool | tool | `file:read` | read | no | valid (2 props / 1 required) |
| `file_write`<br>Write content to a file. Supports write and append modes. | tool | tool | `file:write` | consequential | no | valid (6 props / 2 required) |
| `fx_macro_data`<br>Official central-bank and statistics-office data for 22 currencies: an indicator's release history (CPI, policy rate, payrolls, GDP...), the upcoming release calendar, the list of indicators for a currency, and daily FX rates. USD releases from the last 90 days, the USD calendar and every catalogue work without an API key; other currencies, full history and FX rates need FXMACRODATA_API_KEY. | tool | tool | `network:fetch` | read | no | valid (8 props / 1 required) |
| `get_pending_actions`<br>Return all pending actions awaiting user approval as a JSON list. | tool | tool | `memory:read` | read | no | valid (0 props / 0 required) |
| `get_weather`<br>Get current weather and an optional forecast for a dynamic city, region, or 'city,country-code' location. Pass the location requested by the user; descriptions use the requested language. | tool | tool | `network:fetch` | read | no | valid (5 props / 0 required) |
| `git_commit`<br>Stage files and create a git commit. Optionally stage specific files before committing. | tool | tool | `file:write` | consequential | yes | valid (3 props / 1 required) |
| `git_diff`<br>Show changes in the working tree or staging area. Use staged=true for staged changes. | tool | tool | `file:read` | read | no | valid (3 props / 0 required) |
| `git_log`<br>Show recent commit history of a git repository. Returns the last N commits. | tool | tool | `file:read` | read | no | valid (3 props / 0 required) |
| `git_status`<br>Show the working tree status of a git repository. Returns porcelain-format output. | tool | tool | `file:read` | read | no | valid (1 props / 0 required) |
| `gmail`<br>Gmail messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `google_chat`<br>Google Chat messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `http_request`<br>Make an HTTP request to a URL. Supports GET, POST, PUT, DELETE, PATCH, and HEAD methods. Includes SSRF protection against private IPs and cloud metadata. | tool | tool | `network:fetch` | read | no | valid (5 props / 1 required) |
| `image_generate`<br>Generate an image from a text description. Returns the image URL. | tool | tool | `file:write`, `network:fetch` | consequential | no | valid (4 props / 1 required) |
| `irc`<br>Irc messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `kg_add_entity`<br>Add an entity to the knowledge graph. | tool | tool | `memory:write` | consequential | no | valid (4 props / 3 required) |
| `kg_add_relation`<br>Add a relation between two entities in the knowledge graph. | tool | tool | `memory:write` | consequential | no | valid (4 props / 3 required) |
| `kg_neighbors`<br>Find entities connected to a given entity. | tool | tool | `memory:read` | read | no | valid (4 props / 1 required) |
| `kg_query`<br>Query the knowledge graph by entity or relation type. | tool | tool | `memory:read` | read | no | valid (3 props / 0 required) |
| `knowledge_search`<br>Search ingested personal knowledge (emails, Slack messages, documents) using full-text BM25 retrieval with optional filters for source, type, author, and date range. | tool | tool | `memory:read` | read | no | valid (7 props / 1 required) |
| `knowledge_sql`<br>Run a read-only SQL SELECT query against the knowledge_chunks table. Use for counting, ranking, aggregation, and filtering. Table: knowledge_chunks Columns: id, content, source, doc_type, doc_id, title, author, participants, timestamp, thread_id, url, metadata, chunk_index, created_at, deleted_at (NULL for active rows) | tool | tool | `memory:read` | read | no | valid (1 props / 1 required) |
| `line`<br>Line messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `llm`<br>Send a prompt to a language model. Useful for sub-queries or summarization. | tool | tool | `network:fetch` | read | no | valid (2 props / 1 required) |
| `mastodon`<br>Mastodon messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `matrix`<br>Matrix messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `mattermost`<br>Mattermost messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `memory_index`<br>Index a file or directory into the memory backend. | tool | tool | `memory:write` | consequential | no | valid (3 props / 1 required) |
| `memory_manage`<br>Read, add, update, or remove entries in persistent agent memory. | tool | tool | `memory:read`, `memory:write` | consequential | no | valid (3 props / 1 required) |
| `memory_retrieve`<br>Retrieve relevant content from the memory backend. | tool | tool | `memory:read` | read | no | valid (2 props / 1 required) |
| `memory_search`<br>Search memory for content relevant to a query. Returns results with scores and sources. | tool | tool | `memory:read` | read | no | valid (2 props / 1 required) |
| `memory_store`<br>Store content in the memory backend for later retrieval. | tool | tool | `memory:write` | consequential | no | valid (2 props / 1 required) |
| `messenger`<br>Messenger messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `nostr`<br>Nostr messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `pdf_extract`<br>Extract text from a PDF file. Returns the extracted text content. | tool | tool | `file:read` | read | no | valid (3 props / 1 required) |
| `queue_action`<br>Queue a proposed action. Tier controls whether user approval is required:   'trivial' — execute immediately, no approval needed   'low'     — ask once per pattern, then remember   'medium'  — ask each time unless user said 'always'   'high'    — always ask, never auto-remember Returns the action_id so you can reference it in notifications. | tool | tool | `memory:write` | consequential | no | valid (5 props / 5 required) |
| `record_decision`<br>Record the user's approval or denial for a pending action. Set remember=true to save the decision to permission memory so the same pattern is handled automatically in future. | tool | tool | `memory:write`, `system:admin` | consequential | no | valid (4 props / 2 required) |
| `reddit`<br>Reddit messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `reminder_cancel`<br>Cancel a pending reminder. Get the id from reminder_list; an unknown id is reported as an error rather than silently doing nothing. | tool | tool | `schedule:create` | consequential | no | valid (1 props / 1 required) |
| `reminder_create`<br>Save a reminder for a future time. Use this for anything the user wants to be reminded of ('remind me to call Sara at 6pm'). The reminder is stored locally and survives restarts; it becomes due while JARVIS is running, and stays visible afterwards even if the app was closed. | tool | tool | `schedule:create` | consequential | no | valid (2 props / 2 required) |
| `reminder_due`<br>Report which reminders are due right now: ones that already fired (with when they fired) and ones that came due while JARVIS was closed. Call this when the user asks 'what's due', 'any reminders?', or at the start of a session. | tool | tool | `schedule:create` | consequential | no | valid (2 props / 0 required) |
| `reminder_list`<br>List pending reminders with their ids and due times. Use before cancelling or rescheduling so the id is real. | tool | tool | `schedule:create` | consequential | no | valid (1 props / 0 required) |
| `repl`<br>Execute Python code in a persistent REPL session. Variables, functions, and imports persist across calls within the same session. | tool | tool | `code:execute` | consequential | no | valid (3 props / 1 required) |
| `retrieval`<br>Search the knowledge base for relevant information. Returns context with sources. | tool | tool | `memory:read` | read | no | valid (2 props / 1 required) |
| `rocketchat`<br>Rocketchat messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `scan_chunks`<br>Semantic search — feeds chunks from the knowledge store to an LM that reads the actual text looking for relevant information. Use when keyword search (knowledge_search) misses semantic matches (e.g. searching for 'VCs' when text says 'fundraising round'). Slower but catches what BM25 misses. Filters: source, doc_type, since, until. | tool | tool | `memory:read` | read | no | valid (6 props / 1 required) |
| `sendblue`<br>Sendblue messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `shell_exec`<br>Execute a shell command and return its stdout/stderr. Runs with a minimal environment for security. | tool | tool | `code:execute` | consequential | yes | valid (4 props / 1 required) |
| `signal`<br>Signal messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `skill_manage`<br>Create, list, load, or delete agent-authored skills. | tool | tool | `file:read`, `file:write` | consequential | no | valid (4 props / 1 required) |
| `slack`<br>Slack messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `teams`<br>Teams messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `telegram`<br>Telegram messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `text_to_speech`<br>Convert text to spoken audio. Returns the file path to the generated audio file. | tool | tool | `file:write`, `network:fetch` | consequential | no | valid (4 props / 1 required) |
| `think`<br>A reasoning scratchpad. Think through a problem step by step. Input is echoed. | tool | tool | — | read | no | valid (1 props / 1 required) |
| `twilio`<br>Twilio messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `twitch`<br>Twitch messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `twitter`<br>Twitter messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `user_profile_manage`<br>Read, add, update, or remove entries in user profile. | tool | tool | `file:read`, `file:write` | consequential | no | valid (3 props / 1 required) |
| `viber`<br>Viber messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `vision_screen`<br>Look at the current screen on explicit request and answer a question about what is visible, using local OCR and the local vision model (Ollama). Use this when the user asks what is on their screen, to read the screen, or to explain a visible error or window. Captures one frame in memory only; never records continuously or uses a cloud vision API. | tool | tool | `system:admin` | consequential | no | valid (7 props / 0 required) |
| `web_search`<br>Search the web for current information. Returns relevant search results. | tool | tool | `network:fetch` | read | no | valid (2 props / 1 required) |
| `webchat`<br>Webchat messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `webhook`<br>Webhook messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `whatsapp`<br>Whatsapp messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `whatsapp_baileys`<br>Whatsapp Baileys messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `workspace_analyze`<br>Analyze an authorized workspace directory using actual observed files. Actions: 'discover' (project structure, manifests, entry points, tests, docs), 'code_graph' (bounded Python AST imports, classes, functions, registrations), 'traceability' (evidence-backed test-to-implementation links), 'map' (refreshable component map), 'investigate' (answer a question with cited file paths and line ranges). Read-only; every conclusion is grounded in inspected files. | tool | tool | `file:read` | read | no | valid (7 props / 0 required) |
| `workspace_list`<br>List files and directories inside an authorized workspace directory. Non-recursive by default; results are bounded and sensitive or generated directories are excluded. | tool | tool | `file:read` | read | no | valid (5 props / 0 required) |
| `workspace_read`<br>Read bounded UTF-8 text from a file inside an authorized workspace directory. Rejects sensitive paths, symlinks, binary files, and reads outside allowed directories; reports byte and line truncation explicitly. | tool | tool | `file:read` | read | no | valid (4 props / 1 required) |
| `workspace_search`<br>Search file names and/or text content inside an authorized workspace directory. Skips sensitive files, binary files, symlinks, and generated/VCS directories; reports truncation explicitly. A successful search with zero matches is still a successful result. | tool | tool | `file:read` | read | no | valid (10 props / 0 required) |
| `xmpp`<br>Xmpp messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |
| `zulip`<br>Zulip messaging channel | channel | channel_adapter | `channel:send` | consequential | no | n/a (channel adapter) |

## Contract Checks

PASS — 94 advertised rows reconciled with 84 registered tools and 30 channel adapters; 62 direct schemas valid.
