# OJ-P13-M01 — Final integration scenarios A–G protocol

**Mission:** `OJ-P13-M01` · **Phase:** Phase 13 · **Priority:** Critical
**Blueprint:** `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` §13.29 (L1762–1787), §15.3 gates, §15.4 A–G
**Runner:** `evidence/OJ-P13-M01/20261223-090317/p13m01_scenarios.py`
**Evidence root:** `evidence/OJ-P13-M01/20261223-090317/`

## Isolation and invariants

- Every scenario runs against a temporary `OPENJARVIS_HOME` created under the OS
  temp directory. The isolated home contains its own minimal `config.toml`
  (model `qwen3.5:4b`, `memory.db_path` inside the temp home, `facts_path`
  inside the temp home, `sessions.db_path` inside the temp home,
  `security.allowed_dirs` = isolated workspace, browser/desktop opt-in enabled).
- The live `C:\Users\i7\.openjarvis\config.toml` is **never copied and never
  modified**; its SHA-256 is recorded in `preflight.json` and re-checked in
  `post-state.json`. Live `memory.db`, `sessions.db`, `approvals.db` are not
  opened by the runner.
- No microphone is opened and the live wake listeners (`wake assist
  --no-keep-awake`) are never stopped or signalled.
- Ports 8000 (API) and 5173 (Vite GUI) must be free at start; the runner starts
  and stops only its own isolated processes and verifies both ports are closed
  again in `post-state.json`.
- Ollama at `localhost:11434` is used read-only for `/api/tags` and `/api/ps`;
  the runner unloads its own `qwen3.5:4b` load at the end (`keep_alive: 0`).
- No production/config/runtime policy is changed and no new feature is added.

## Simulated vs real (honest labels)

| Scenario | Real | Simulated / fixture |
|---|---|---|
| A | Real Ollama `qwen3.5:4b` via isolated API SSE; real `JarvisAgent` in-process run | Voice STT/TTS/listener are synthetic fakes; **real 10+ owner-run microphone trials remain NOT VERIFIED** (owner must be at the machine) |
| B | Real `ComputerEngine`, `ComputerStore`, `ToolExecutor`, `FileWriteTool`, `TaskService`, approval/binding logic, real isolated filesystem read-back | Desktop backend is `FixtureDesktopBackend` — explicitly a **simulated desktop backend**, not a real screen |
| C | Real Chromium via Playwright, real loopback HTTP fixture server, real approval gate | Fixture web page is local/allowlisted test content |
| D | Real isolated SQLite memory backend, real API store/search/stats, real project scope | — |
| E | Real `TaskService` plan/approve/reject/binding logic, real `ToolExecutor` confirmation gate | — |
| F | Real isolated API on 8000, real Vite dev server on 5173, real Chromium Playwright, real CLI `status --json` | Fixture data only |
| G | Real API start/stop/restart, real Ollama `qwen3.5:4b` load and `/api/ps`, real status publisher, real latency samples | Voice synthetic latency taken from A's synthetic loop (labelled) |

## Scenarios

### A — Chat / voice interaction
Precondition: isolated API up on `127.0.0.1:8000` (`-m qwen3.5:4b -a jarvis`), `/v1/info` reports `model=qwen3.5:4b`, `agent=jarvis`, engine `ollama`.
Steps:
1. `GET /v1/info` — capture model/agent/engine.
2. Warmup SSE + measured `POST /v1/chat/completions` `stream=true` with
   `Reply with only: ok`; parse SSE content, `usage`, `orchestration`
   (`tool_evidence`, `ok`, `timings`).
3. In-process real-engine `JarvisAgent.run("Reply with only: ok")` (no scripted
   engine): inspect `metadata["orchestration"]["plan"]` → `source`,
   `steps[*].agent`, `timings.plan_ms`.
4. Synthetic voice stop-over-reply loop (same edge fakes as `OJ-P8-M02`
   probe): `stop_on_speak=True`, one wake detection, `interrupt_source ->
   "stop"`; inspect `VoiceDiagnosticsLog` records.
Pass: answer is correct (non-empty, contains `ok`); short chat plan source is
`heuristic` with `agent=simple`; voice `stop_commands==1`,
`playback_status=="interrupted"`, `failures==0`; warm SSE latency within the
20 000 ms SSE budget (or deviation recorded with measured value).
Evidence: `scenario_A.json`, `sse_stream.txt`, `voice_telemetry.jsonl`.

### B — Desktop + file multi-step
Precondition: isolated workspace directory, `ComputerStore` under temp home,
`FixtureDesktopBackend` (simulated), `FileWriteTool(allowed_dirs=[workspace])`.
Steps:
1. Plan `open notepad, click Save` → `AWAITING_APPROVAL`, `run()` refused before
   approval (`ComputerStateError`); approve → `APPROVED`; run → `VERIFIED`,
   receipt persisted in `store.receipts_dir`, `opened_apps == ["notepad"]`.
2. Type into `Name` field (`active_field="nameField"`) → `VERIFIED`, typed text
   redacted from receipt JSON and stored receipt file.
3. Stale-ID recovery: `_StaleOnceBackend`-style wrapper raises `stale_element_id`
   on first observe → engine recovers via bounded re-observe (attempts/retries
   recorded), plan_hash unchanged.
4. Multi-step file task: `TaskService` deterministic goal
   `write <workspace>/note.txt with content: ...` requires approval; approve,
   run → `VERIFIED` with read-back; then `read <workspace>/note.txt` task →
   `VERIFIED`, content read-back matches; `FileWriteTool` read-back matched.
5. Stale-ID wrapper detail: backend's first `observe` returns an element with
   changed id (mimics a stale id) and the engine re-observes.
Pass: approval obtained before consequential action; read-back verified; receipt
`VERIFIED`; stale-ID recovery succeeded without silent execution.
Evidence: `scenario_B.json`, receipt files copied under `b_receipts/`.

### C — Browser research
Precondition: loopback allowlisted HTTP fixture (real socket), real Chromium via
Playwright, browser tools enabled in isolated config.
Steps:
1. `BrowserNavigateTool` to fixture URL → success; `BrowserReadTool` /
   `BrowserExtractTool` capture fact + source URL; `BrowserScreenshotTool`
   writes PNG (magic `\x89PNG\r\n\x1a\n`) inside the isolated `allowed_dirs`
   workspace, then the PNG is copied into the evidence directory (the tool's
   allowed-dirs guard is kept intact; the evidence directory is outside the
   isolated allowed set). The loopback fixture is allowed through the SSRF
   guard with the same narrow test-only patch the browser tests use; every
   other destination keeps the real guard.
2. Approval gate: `ToolExecutor` with `interactive=False` and no
   confirm callback (or refusing callback) runs `browser_click` →
   blocked / not executed, no side effect, confirmation_unavailable/denied.
3. Session state confirmed closed (`started is False`) after task.
Pass: extracted fact matches fixture with source URL; approval policy enforced
(click refused without approval); screenshot + receipts persisted.
Evidence: `scenario_C.json`, `c_screenshot.png`, `c_page.html` excerpt.

### D — Memory / context
Precondition: isolated API up; isolated memory DB path inside temp home.
Steps:
1. `POST /v1/memory/store` fact with project metadata; `POST /v1/memory/search`
   → result content matches; `GET /v1/memory/stats` → entries >= 1.
2. Provenance: stored/search result `metadata["trust"] == "untrusted"` and
   source/project metadata present in search result.
3. Project context: `ProjectStore` / `ProjectStore`-backed context (or
   `MemoryIntelligence`) writes a project fact under the isolated home and a
   retrieval in a **new** store instance recalls it (simulating next
   conversation); verify DB file exists at isolated `memory.db` (not live).
4. `POST /v1/chat/completions` with `project=<name>` and `no_context=false`
   returns `ok` within budget and orchestration memory provenance block (counts
   only) is present when memory used.
Pass: fact persisted locally in isolated DB; recall correct in a fresh
connection; provenance visible; live DB untouched (post-state check).
Evidence: `scenario_D.json`, `d_memory_stats.json`.

### E — Security / approval
Precondition: isolated temp dirs; `TaskService` + `ToolExecutor`.
Steps:
1. Unknown primitive: `TaskService.plan` with unknown tool name →
   `PlanValidationError` (BLOCKED, zero tool calls); unknown goal rejected.
   `ToolExecutor` with unknown tool call → refused before execution; the
   receipt is honest (`execution_status=failed`, `verification_status=not_verified`,
   content `Unknown tool: ...`, no tool ran).
2. Risky file write (`write <ws>/e.txt with content: ...`):
   - plan → `APPROVAL_REQUIRED`, file does not exist, `run` refused;
   - `approve(..., approved=False)` (reject) → task fails, file never created;
   - fresh plan → `approve(..., approved=True)` → `run` → file created,
     `VERIFIED`, read-back matches.
3. Plan hash/binding change: tamper action arguments in the task DB after plan
   → `approve` raises binding error; tampered task `run` refused; a fresh plan
   with changed content yields a different `plan_hash` and requires a fresh
   approval; ComputerEngine approval bound to another plan_hash is refused
   (fresh approval required).
Pass: unknown primitive BLOCKED; reject executes nothing; changed plan hash
requires re-approval.
Evidence: `scenario_E.json`.

### F — GUI / API / CLI parity
Precondition: isolated API on 8000; Vite dev server on 5173
(`OPENJARVIS_VITE_PROXY_TARGET=http://127.0.0.1:8000`); isolated `sessions.db`.
Steps:
1. API: `POST /v1/sessions` (user_id), `GET /v1/sessions` contains it,
   `GET /v1/sessions/{id}` matches, `DELETE /v1/sessions/{id}`, re-`GET` → 404.
2. `GET /v1/tools` → list non-empty and contains expected core tools.
3. CLI: `python -m openjarvis.cli status --json` with isolated env → exit 0,
   valid JSON with `kind=jarvis_status`, `overall_status` in honest set.
4. GUI: Playwright Chromium visits all 7 routes `/`, `/dashboard`, `/settings`,
   `/get-started`, `/data-sources`, `/agents`, `/logs`; record HTTP>=400
   responses, console errors, page errors; capture one screenshot
   (`f_gui_chat.png`) and per-route titles; check the GUI shows data consistent
   with API (e.g., dashboard/agents route loads without error).
Pass: 0 HTTP>=400 / console / page errors; session parity API↔list↔delete; CLI
JSON exit 0; 7 routes reachable.
Evidence: `scenario_F.json`, `f_gui_chat.png`, `f_routes.json`,
`gui_stdout.log`, `gui_stderr.log`.

### G — Recovery / performance / status
Precondition: isolated API up.
Steps:
1. Status publisher: `GET /v1/status?source=gui&refresh=true` → `overall`
   in `{READY, STANDBY, DEGRADED, FAILED, UNKNOWN}` and every
   `components[*]` entry carries a valid `state` and non-empty `reason`;
   the isolated home has no wake session record, so `wake` must honestly be
   `UNKNOWN` (which makes `overall` `UNKNOWN`); never fabricated READY.
2. Ollama `/api/ps` while `qwen3.5:4b` is loaded (after a warm request in A/D/F
   or a fresh short request) → entry for `qwen3.5:4b` with `size_vram == 0`
   (CPU-only invariant).
3. Recovery smoke: stop isolated API → port closed; start again → `/health`
   ready, `/v1/info` restored; then `keep_alive: 0` unload; `/api/ps` empty.
4. Performance: 5 warm SSE samples `Reply with only: ok` on the restarted API;
   compute P50/P95/mean/min/max; compare P95 to the 20 000 ms SSE budget from
   `OJ-P12-M01`; record deviation if any. Record RAM and process smoke.
Pass: API recovers after restart; status honest; `size_vram=0`; P95 within
budget or deviation recorded.
Evidence: `scenario_G.json`, `g_latency_samples.json`.

## Final gate mapping

- `scenario_A.json` … `scenario_G.json` each with `status` (`PASS` / `FAIL`),
  checks list, artifacts.
- `scenarios_matrix.json` — A–G summary matrix, critical PASS count, 0 failed.
- `runner_result.json` — overall result, isolated temp paths, cleanup status.
- `post-state.json` — live config SHA-256 unchanged, live DB snapshot unchanged,
  ports closed, wake listeners untouched, `/api/ps` empty.
- Full regression + targeted integration test logs (`test-output-*.txt`), ruff
  and `py_compile` output in the same evidence directory.
