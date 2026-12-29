# OJ-P30 — Real-World Acceptance & Production Verification

- **Mission:** OJ-P30 (post-v1.0 acceptance verification under Master Development Blueprint v1.0; no product code changed).
- **Date (UTC):** 2026-12-28
- **Repository baseline:** HEAD `ac90c996` on `main`; all work uncommitted and unpushed; no staging/commit/push/reset/clean/checkout.
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P30/20261228-062549/`
- **Verdict:** **OpenJarvis is not claimed Personal Production-Ready.** Backup and credential-storage findings are verified PASS with clarification; voice, GUI/Tauri, integrations, and stability are PARTIAL because hardware/real-exe/live-recheck/long-soak items remain unverified. No completion percentage is invented.

## Guardrails observed

- Live config `C:\Users\i7\.openjarvis\config.toml` unchanged throughout: **3,358 bytes**, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (rechecked at end).
- Routing / 2B-4B-9B settings untouched; no paid APIs; no external accounts/services contacted; no credential migration.
- Voice/microphone/startup untouched: startup `OpenJarvis Wake.vbs` and live wake listener left running (PIDs 21012/45752, microphone owner `wake-listener`).
- Pre-existing dirty `frontend/tsconfig.tsbuildinfo` and untracked `uploads/` plus OJ-P27/P28/P29 uncommitted work preserved.
- All probes ran in isolated temp homes (`C:\Users\i7\AppData\Local\Temp\opencode\ojp30-*`) with `OPENJARVIS_HOME` and `OPENJARVIS_CREDENTIAL_BACKEND=file`; live home read-only only. No raw voice transcripts, tokens, or credential values copied into evidence.
- The isolated probe server on 127.0.0.1:8000 was stopped after evidence capture; live port 8000 was closed at baseline (stale `server.pid` 36236 remains).

## 1. Backup — PASS

- **Checked:** `backup.key` location/permissions, encryption-at-rest, key-loss risk, isolated create/verify/restore/refusal paths, legacy plaintext compatibility, live-home state.
- **How:** isolated probe home + synthetic `history.db`/`memory.db`, `jarvis backup create/verify/restore` in temp root `ojp30-20261228-061048`; `icacls` on generated key.
- **Actual result:**
  - Encrypted backup created (Fernet); `.bak` files start with `gAAAAAB…` ciphertext, not the SQLite header; manifest v2 `encrypted: true`.
  - Key stored at `<temp home>\backup.key`, NOT inside the backup directory; Windows DACL owner-only `DESKTOP-7FD5FBN\i7:(F)` (no SYSTEM/Administrators/Users ACE on the key file). Parent home dir keeps inherited ACLs because it pre-existed.
  - Verify OK; restore into fresh home OK; restore no-overwrite refused (exit 1); wrong key refused (exit 1); tampered file refused (exit 1); missing key refused (exit 1); custom `--key-file` works; legacy plaintext v1 verify OK.
  - **Key-loss risk:** HIGH operational risk — if `backup.key` is lost/deleted, encrypted backups are unrecoverable; key is co-located in the same home by default, with no escrow/rotation/export workflow. Off-site copies must carry the key separately.
  - Live home currently has no `backup.key`, no backup directory, no `credentials.toml`.
- **Evidence:** `backup_probe.json`, `backup_key_acl.txt`.
- **Remaining issue:** no built-in key backup/rotation/recovery UX; live home has no backup taken yet.
- **Next recommendation:** owner creates first live encrypted backup, stores `backup.key` separately (password manager/offline media), and a future mission adds key rotation/escrow guidance.

## 2. Credentials / Windows keyring — PASS (with clarification)

- **Checked:** active keyring backend, why `credential_store_status()` reports `backend="none"`, Credential Manager entries, connector markers, no migration.
- **How:** `keyring` API inspection, `cmdkey /list` target counts, marker hashes compared against Credential Manager targets (no secret values read/printed), read-only.
- **Actual result:**
  - `keyring 25.7.0`; active backend `keyring.backends.Windows.WinVaultKeyring` (priority 5); `credential_backend_preference=auto`; `keyring_available=true`, `crypto_available=true`.
  - `credential_store_status()` returns `backend="none", stored=false` **only** because it inspects `credentials.toml`/tool credential sections, none of which exist in the live home — this is **not** evidence that the OS keyring is broken.
  - `cmdkey /list` shows 9 OpenJarvis generic targets + 8 connector secret targets; 8 connector markers (`gcalendar, gcontacts, gdrive, github, gmail, google, google_tasks, weather`) are 25-byte `{"storage":"os-keyring"}` markers and all 8 hashed usernames match Credential Manager entries. `news_rss.json` is plain feed config.
  - No secrets read/printed; **no credential migration performed**.
- **Evidence:** `credentials_probe.json`.
- **Remaining issue:** status wording “backend none” is misleading to operators; no credential-health check verifies keyring unlock at runtime.
- **Next recommendation:** keep using Windows Credential Manager; clarify status semantics in a future code change (not done now).

## 3. Voice (wake / STT / TTS / microphone owner / barge-in) — PARTIAL

- **Checked:** running wake listener state, startup entry, microphone ownership, live diagnostics counters/outcomes, barge-in stop behavior, automated test coverage. No settings/mic/startup changed.
- **How:** read `run/wake-session.json`, `run/voice-diagnostics.jsonl(.1)`, `jarvis wake status` payload (read-only), process listing, pytest unit suite.
- **Actual result:**
  - Startup `OpenJarvis Wake.vbs` present; listener running as `pythonw -m openjarvis.cli wake assist --no-keep-awake` (PID 45752/21012); no scheduled task/HKCU Run entry.
  - Live status: enabled, armed=true, state=listening, runtime_state=STANDBY, paused=false, microphone_owned=true, owner=wake-listener, microphone=open, device “Набор микрофонов (2- Технология)”, degraded=false, recognition_available=true, tts_active=false, wakes=3, turns_completed=1, response_count=1, failures=0, last_error="", first_response_ms=34,532, tts_init_ms=104,047.
  - Diagnostics: events barge_in 643, turn 111, wake 63, wake_confirm 63, warmup 56, session_end 14, session_stop 14, wake_miss 4. Barge groups: gate/no_speech 522, start/started 48, gate/speech 33, match/no_match 13, match/stop whole with `barge_stop_applied=true` **9**, gate/too_short 8, stt/empty 7, stale/discarded 3 (stale STT ms 1625 / 456172 / 350328). TTS: completed 38, interrupted 9, skipped 60. STT: completed 58, empty 19, skipped 30. 4 error-ish records.
  - Unit/mock tests: `tests/speech/test_barge_in.py tests/cli/test_wake_cmd.py tests/server/test_speech_routes.py -q` → **145 passed in 38.34 s**.
- **Evidence:** `voice_probe.json`, `voice_tests.txt`.
- **Remaining issue:** real-microphone wake/barge-in acceptance not performed by the agent; slow first response (34.5 s) and TTS init (104 s); occasional stale STT defects; API server was not running at baseline (stale `server.pid` 36236).
- **Next recommendation:** owner runs a live wake/barge-in acceptance session on the real mic and addresses TTS init latency; keep listener untouched until then.

## 4. GUI / Tauri — PARTIAL

- **Checked:** Tauri toolchain/prebuilt binary freshness, GUI routes/controls/theme/command palette/chat against isolated temp backend, screenshot capture. Prebuilt Tauri exe intentionally **not launched** (live side effects).
- **How:** Vite dev server `127.0.0.1:5174` (killed after use) + Playwright Chromium against isolated temp backend on `127.0.0.1:8000` with `OPENJARVIS_HOME` temp; browser fallback path, **not** Tauri invoke path.
- **Actual result:**
  - `cargo/rustc 1.100.1` present. Prebuilt `openjarvis-desktop.exe` 22,400,736 bytes, mtime 2026-12-25T06:30:08Z, SHA-256 `ae72116d…01e9c`; static `index.html` mtime 2026-12-27T03:46:16Z → **prebuilt exe is stale** relative to current web assets; identifier `com.openjarvis.desktop`, version 1.0.1, devUrl localhost:5173, frontendDist `../dist`.
  - Why not launched: Rust `lib.rs` resolves `~/.openjarvis` via HOME/USERPROFILE (ignores `OPENJARVIS_HOME`); live `inference.json` exists so startup would auto-start the live backend on port 8000 via `uv run`; startup also calls `secure_store_set(PENDING_INFERENCE_API_KEY, "")` against Windows Credential Manager.
  - Browser verification: routes `/`, `/dashboard`, `/settings`, `/get-started`, `/data-sources`, `/agents`, `/logs` all render with expected headings; 0 page errors / 0 console errors / 0 HTTP ≥400 on stable load; all 7 nav clicks work; Ctrl+K palette opens; Light/Dark/System theme toggle works and restores; chat auto-selected `qwen3.5:4b`, sent “Reply with only: ok”, POST `/v1/chat/completions` 200, reply “ok” displayed, wall **12.53 s** (UI internal 11.8 s). Data Sources listed default Hacker News connected.
  - Untested controls not clicked and not claimed working: Sync Now/Disconnect, Connect OAuth, New Agent/Launch, channel setup, Save settings/API keys, Export/Import/Clear, Updates Check now, Deep Research.
- **Evidence:** `gui_routes.json`, `gui_interactions.json`, `gui_chat.json`, `tauri_probe.json`, `screenshots/` (11 PNGs: agents, chat, chat_reply, command_palette, dashboard, data-sources, get-started, logs, settings, settings_dark, settings_initial).
- **Remaining issue:** real Tauri window not launched/verified; prebuilt exe stale; destructive/settings/OAuth controls untested.
- **Next recommendation:** with separate owner permission and an isolated launch strategy (temp HOME + backed-up Credential Manager awareness), rebuild the desktop exe and verify native window/invoke path; only then click mutating controls in an isolated home.

## 5. Gmail / iPhone handoff — PARTIAL (live re-verification NOT VERIFIED)

- **Checked:** connector marker + Credential Manager presence, historical digest receipts, prior iPhone evidence and current port exposure. Auth/devices not modified.
- **How:** read-only connector marker inspection, read-only `history.db` query, TCP connect checks, prior OJ-P23-M01 evidence read.
- **Actual result:**
  - Gmail connector marker exists and is an OS-keyring marker whose hashed username matches Credential Manager; `tool:digest_collect` history: 14 receipts, all `succeeded` (verification `not_verified`), last timestamp `1798430359.13`. **No live Gmail fetch re-run in P30; credentials untouched.**
  - iPhone: prior evidence `docs/master_blueprint_v1.0/evidence/OJ-P23-M01/20261224-212428/` (`IPHONE_LAN_TLS_A2A_ACCEPTED`, 2026-12-25, temp home, helpers stopped). Ports 8080/8443/8765 closed now; port 8000 was the temporary isolated P30 probe server (stopped after capture). **No live iPhone session re-verified in P30.**
- **Evidence:** `integrations_probe.json`.
- **Remaining issue:** no live external-account or live-device handoff acceptance in this mission.
- **Next recommendation:** owner triggers one live Gmail digest fetch and one live iPhone handoff session to convert NOT VERIFIED items to PASS/PARTIAL evidence.

## 6. Health / 27 unknown outcomes / model-health — PASS (investigation), live health still `unverified`

- **Checked:** meaning of `unknown_outcome_count=27` in `jarvis health --json`, whether model-health observation works, and whether any prior PASS claim was incorrect.
- **How:** read-only `history.db` query of `operation_receipts`; code read `observability/snapshot.py::_history_data` lines 711–716; isolated live direct-ask probe (`ojp30-mh`, `jarvis ask -m qwen3.5:2b --no-stream "Reply with only: ok"`, exit 0, 55.31 s) then isolated `health --json`.
- **Actual result:**
  - Live `jarvis health --json` exit 0; `unknown_outcome_count=27`; DB has 46 receipts: succeeded+not_verified **27**, failed+not_verified 7, succeeded+verified 6, blocked+not_verified 4, succeeded+verification_failed 2.
  - The 27 breakdown: `tool:digest_collect` 14, `tool:text_to_speech` 5, `tool:web_search` 3, `tool:desktop_status` 2, `tool:agent_list` 2, `tool:desktop_open_app` 1.
  - Cause: `_history_data` classifies `execution_status == succeeded` with verification status other than `verified`/`failed` as “unknown”. These are legitimate unverified-success receipts for tools that have no verification step — **not lost/corrupted data** and not a bug.
  - Narrowing this count would require product semantics changes (tool verification steps or a new status category) — not done without permission.
  - Model health: live home has no `model_health` dir, so `model_availability.count=0, status=unknown` is truthful (no direct-ask observation recorded there). Isolated probe wrote `model_health/20704.json` (1 model, pid, version, written_at); isolated `health --json` then reported `status=available`, count 1, `qwen3.5:2b`/ollama 1 success 0 failures, `avg_latency_ms=13232.477`, `unknown_outcome_count=0`, overall still `unverified`.
  - Prior-claim corrections: OJ-P28/P29 wording “keyring backend none” could read as keyring missing/broken — clarified (WinVaultKeyring is active; status only inspects `credentials.toml`). OJ-P28 “model_health count 0” remains true for live home and is not a collector failure. **No prior PASS claim was found to be contradicted**; OJ-P29 owner-only key claim reproduced via Windows DACL.
- **Evidence:** `health_probe.json`, `live_health_summary.json`, `model_health_probe.json`, `model_health_isolated_health.json`.
- **Remaining issue:** live `health --json` overall remains `unverified`; live home has zero model-health observations; 27 unknown outcomes by design.
- **Next recommendation:** run one real `jarvis ask` in the live home (owner consent) to populate model health; decide separately whether tool verification is worth adding.

## 7. Stability / resource soak — PARTIAL

- **Checked:** 8-minute bounded soak (480 s, 06:20:19→06:28:19 UTC) of isolated backend + live Ollama + live wake listener; samples every 10 s; direct Ollama `/api/chat` qwen3.5:2b every 90 s with `num_predict=4`; separate GPU sampler.
- **Actual result:**
  - 47 samples; `/health` OK 47/47; **0 chat HTTP errors, 0 server log errors**.
  - System CPU min/mean/max/p95: 21.3 / 31.63 / 43.2 / 39.2 %. RAM used mean 12,949.44 MB (max 13,572.4); RAM available min 2,515.3 MB (mean 3,138.22, max 4,205.2) of 16,087.7 MB.
  - GPU RTX 2050 (separate sampler, 37 samples): memory 3002/4096 MB constant; util 1–17 %; temp 45.47–53.31 °C.
  - Process RSS: isolated backend server 105.1→150.7 MB (mean 137.1); wake listener `pythonw3.12` 51.9–53.5 MB (mean 53.07, slightly rising); wake wrapper 10.7 MB; `ollama.exe` 58.2–61.4 MB (model runner not sampled by name). Wake listener CPU mean 21.57 % (max 28.1 %). `powershell.exe` PID 24928 was a harness false-match, not a product process.
  - Chat latencies (5 calls): 9.407 s first (cold `load_duration=9.033 s`), then 0.391 / 0.561 / 0.518 / 0.497 s (warm reload 0.021–0.027 s, eval 4 tokens ~0.10 s). `response_ok=false` is only because the 4-token cap cut reasoning output; no error. `ollama ps`: start `100% GPU`, end `35%/65% CPU/GPU` (live Ollama runtime state, no config change).
  - Comparison: blueprint §11 baseline 4B cold 11.547 s / warm 0.215 s, API SSE 5.717 s, voice turn 21.516 s; OJ-P28 simple ask 90.5 s wall, complex 266.5 s concurrent, bad-model probe 131.9 s, server smoke 4.4 s; **no soak previously**. P30 warm 2B 0.4–0.56 s and GUI 4B 12.53 s wall are consistent; live voice first response 34.5 s and TTS init 104 s remain over budget.
- **Evidence:** `soak_summary.json`, `soak_meta.json`, `soak_samples.jsonl`, `soak_chats.jsonl`, `soak_gpu.jsonl`.
- **Remaining issue:** only 8 minutes — not multi-hour/long-term leak or thermal acceptance; no live Tauri webview soak.
- **Next recommendation:** owner-run longer soak (≥1–2 h) with real voice turns and GUI open; watch wake-listener RSS/CPU trend.

## Summary table

| # | Check | Status | Key evidence |
|---|-------|--------|--------------|
| 1 | Backup (encryption, key, restore/refusals) | **PASS** (key-loss risk HIGH) | `backup_probe.json`, `backup_key_acl.txt` |
| 2 | Credentials / Windows keyring | **PASS** (clarified `none`) | `credentials_probe.json` |
| 3 | Voice wake/STT/TTS/mic/barge-in | **PARTIAL** | `voice_probe.json`, `voice_tests.txt` |
| 4 | GUI / Tauri | **PARTIAL** | `gui_*.json`, `tauri_probe.json`, `screenshots/` |
| 5 | Gmail / iPhone handoff | **PARTIAL** (live re-verify NOT VERIFIED) | `integrations_probe.json` |
| 6 | Health 27 unknown / model-health | **PASS** (investigation); live health still `unverified` | `health_probe.json`, `live_health_summary.json`, `model_health_*.json` |
| 7 | Stability / resource soak (8 min) | **PARTIAL** | `soak_*.json(l)` |

## Remaining blockers for Personal Production-Ready

- Real Tauri desktop exe not launched/verified (stale prebuilt; live-home/Credential Manager side effects); native invoke path untested.
- Real-microphone wake/barge-in acceptance and slow TTS init / stale STT anomalies remain owner-side.
- Live Gmail fetch and live iPhone handoff not re-verified; existing auth/devices untouched.
- Live `health --json` overall `unverified` (27 unverified-success tool receipts by design, 0 live model-health observations).
- Live API server down at baseline with stale `server.pid` 36236; startup launcher issue unresolved (not modified).
- Live home has no encrypted backup yet and no key escrow/rotation workflow.
- Long soak not performed.
- Prior blockers remain: legal/licensing, signing/update channel, Supabase RLS, camera hardware (0 devices), public PKI, live config drift `default_model="qwen3.5:2b"` vs blueprint 4b (untouched, owner decision).
