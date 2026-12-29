# OJ-P31 — Critical Gap Closure & Real Acceptance Preparation

- **Mission:** OJ-P31 (follow-on to OJ-P28/P29/P30 under Master Development Blueprint v1.0): close remaining critical gaps — backup key recovery/escrow/rotation, voice performance root-cause analysis and STT/barge-in safety, isolated Tauri rebuild + full GUI control acceptance, Gmail/iPhone evidence re-check, and a ≥60-minute isolated stability soak.
- **Date (UTC):** 2026-12-28
- **Repository baseline:** HEAD `ac90c996` on `main`; all work uncommitted and unpushed; no staging/commit/push/reset/clean/checkout; pre-existing dirty `frontend/tsconfig.tsbuildinfo`, untracked `uploads/`, and prior OJ-P27..P30 work preserved.
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P31/20261228-145005/`
- **Verdict:** **OpenJarvis is not claimed Personal Production-Ready.** Backup key recovery/escrow/rotation is PASS in isolated tests; voice, GUI/Tauri, and integrations remain PARTIAL because real-microphone, native Tauri, and live external-account acceptance are not verified; the isolated stability soak is **PARTIAL** (see section 5). No completion percentage is invented.

## Guardrails observed

- Live config `C:\Users\i7\.openjarvis\config.toml` unchanged throughout: **3,358 bytes**, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (rechecked at end).
- Routing / 2B-4B-9B model settings, live wake listener/microphone/startup, live API server state and live Ollama process left untouched (wake PIDs 21012/45752, Ollama PIDs 14244/45180 still running).
- No existing backups, keys, credentials, or credential store entries were read, modified, deleted, or migrated. No paid APIs or external accounts/services were contacted.
- All probes/tests used isolated temp homes under `C:\Users\i7\AppData\Local\Temp\opencode`; live home read-only only. No secrets, passphrases, keys, tokens, or raw voice transcripts copied into evidence.
- Test-only fixes were avoided: the STT lock is a real concurrency fix, backup key tooling is a real CLI/API feature, and GUI probes exercised real controls against an isolated backend.
- Stale live Tauri exe was **not** replaced; isolated rebuild went to a temp target directory.

## Changed files (uncommitted, no staging)

- `src/openjarvis/core/backup.py` — recovery kit export, key recovery, key status, rotation + archived-key fallback resolution.
- `src/openjarvis/cli/backup_cmd.py` — `jarvis backup key status|export|recover|rotate` commands.
- `tests/core/test_backup_key_recovery.py` — 7 new tests (recovery kit, refusals, rotation, archived-key verify/restore).
- `src/openjarvis/speech/faster_whisper.py` — per-instance `RLock` serializing shared `WhisperModel` across command STT and barge-in.
- `tests/speech/test_faster_whisper.py` — concurrent shared-model serialization test.
- `docs/user-guide/security.md` — "Key recovery, escrow and rotation" subsection.
- `docs/user-guide/cli.md` — documented `jarvis backup key` commands/options.
- `docs/master_blueprint_v1.0/POST_V1_0_STATUS.md` — OJ-P31 status row (uncommitted doc).
- Evidence files under `docs/master_blueprint_v1.0/evidence/OJ-P31/20261228-145005/`.

## 1. Backup key recovery, escrow and rotation — PASS

- **Goal:** remove the "lost `backup.key` = backups permanently unreadable" risk with real recovery/escrow/rotation, tested isolated only, never touching existing keys/backups.
- **Implementation:**
  - Recovery kit format `openjarvis-backup-key-kit` version 1 with keys `ciphertext, created_at, format, kdf, kdf_params, key_id, salt, version`; passphrase-protected scrypt + Fernet encryption; minimum 12-character passphrase; kit written owner-only and never overwritten.
  - `backup_key_status()` reports key path/existence/validity/`key_id` and archived rotated key count without printing key material; CLI `jarvis backup key status`.
  - `export_key_recovery_kit()` / `jarvis backup key export KIT`: passphrase from hidden prompt (with confirmation) or `--passphrase-file`; never from argv.
  - `recover_backup_key_from_kit()` / `jarvis backup key recover KIT`: refuses wrong passphrase, malformed kit, out-of-range KDF parameters, and an existing different key unless `--overwrite`/`overwrite=True`; same-key recovery is a no-op.
  - `rotate_backup_key()` / `jarvis backup key rotate [--yes]`: archives the old key to `<config_dir>/backup.keys/<old_key_id>.key` (owner-only), writes a new active key, never touches existing backups or archived keys.
  - `_resolve_backup_key()` resolves archived keys by the manifest's non-secret `key_id`, so pre-rotation backups still verify/restore after rotation or key loss.
- **Tests:** `pytest tests/core/test_backup.py tests/core/test_backup_key_recovery.py tests/docs/test_backup_docs.py -q` → **30 passed, 2 warnings in 11.88 s** (7 new key-recovery tests + existing backup and docs guards). Log: `backup_tests.txt`.
- **Isolated CLI probe** (temp home `ojp31-backup-cli\home`, synthetic `history.db`; `backup_cli_probe.json`, `backup_cli_transcript.txt`):
  - before create: status `MISSING`, archived 0; after create: active key 44 chars, key_id `539312a9f0f49296`, kit written with the expected format/version/keys and ciphertext present.
  - wrong passphrase refused (rc 1); correct recovery rc 0 and recovered key matches archived old key and kit `key_id`; recovering over the existing different active key without overwrite refused (rc 1).
  - rotation archived `539312a9f0f49296.key`, new active key_id `d5524ec45cd6d9a6`, status reports 1 archived key.
  - old backup verified after rotation via default archived-key resolution (rc 0) **and** explicitly with `--key-file ...\backup.keys\539312a9f0f49296.key` (rc 0): "Backup verified: all files match the manifest."
  - Transcript contains two early failed invocations that pointed at the backup directory / `manifest.json` instead of the real `backup.manifest.json` (CLI usage error / unreadable-manifest refusal); these were corrected in the probe and are not product failures.
- **Remaining issue:** live home still has no encrypted backup or recovery kit; owner must create the first live backup and store the kit/passphrase separately from the backups. No third-party escrow integration was added (not requested).
- **Live safety:** no live-home backup/key command was run; existing live keys/backups were not read or altered.

## 2. Voice performance root-cause + STT/barge-in safety — PARTIAL

- **Goal:** explain live TTS init ~104 s and first response ~34.5 s, separate wake/STT/TTS/inference costs, remove unnecessary duplicate loads, verify real barge-in; keep routing/hardware invariants.
- **Measured (isolated fresh processes, `voice_stages.jsonl`, `voice_probe.json`):**
  - wake: import **17,781.7 ms** + load **5,110.6 ms**.
  - STT: import **21,796.4 ms** + health/model load **8,455.7 ms** + 1 s sine transcribe **84,853.5 ms** (VAD-empty retry performs two decodes; chars 0).
  - LLM: one-token `qwen3.5:2b` generate **612.4 ms** (Ollama already loaded by live service).
  - TTS: import **17,142.5 ms** + warm **24,574.0 ms** + synth **2,386.0 ms** (109,244 audio bytes).
  - Earlier fresh-process TTS timing: first-ever `import kokoro` **55.73 s**, torch **11.50 s**, KModel **4.04 s**, KPipeline **7.61 s**; combined earlier run: STT model load **39,703.9 ms**, transcribe **37,517.6 ms**, TTS cold import+warm **28,600.9 ms**, synth **1,649.2 ms** (wake prepare probe failed with a probe-side AttributeError, not product code).
- **Root cause:** the 104 s live TTS init and 34.5 s first response are **cumulative cold-stage costs**, not a single hot loop: heavy Python imports (Kokoro/PyTorch/transformers/spaCy, faster-whisper, openWakeWord), model warm-up, and VAD-empty redundant STT decodes dominate on this Windows machine, with CPU contention while STT/TTS/wake warm up concurrently. No duplicate Kokoro model load was found in the product path on measured runs. Product code deliberately does not strip these quality/behavior dependencies; cold import/warm cost remains.
- **Code fix:** `FasterWhisperBackend` now guards its shared `WhisperModel` with a per-instance `RLock` around `_ensure_model`/`health`/`transcribe`, preventing concurrent command-STT and barge-in calls from decoding through the same model instance at the same time; new concurrency serialization test added.
- **Tests:** `pytest tests/speech -q` → **1381 passed, 1 skipped, 2 warnings in 398.24 s** (log `voice_tests.txt`).
- **Preserved invariants:** live wake listener/mic/startup route/config untouched; no voice settings changed; routing/2B-4B-9B untouched; no live restart/replacement performed.
- **NOT VERIFIED / remaining risk:** real-microphone barge-in hardware acceptance was not run (live wake listener owns the microphone; separate owner session/permission needed); the 84.9 s empty-VAD STT decode anomaly remains; live TTS cold init was measured historically and isolated stage costs were measured, but live TTS after this mission was not re-measured because the live listener/config was intentionally left untouched. TTS cold init is still slow (~17 s import + ~25 s warm in this isolated fresh process).

## 3. Tauri isolated rebuild + GUI control acceptance — PARTIAL

- **Goal:** rebuild Tauri in isolation and exercise GUI pages/controls; do not replace the stale live EXE without permission.
- **Frontend build:** `npm run build:tauri` exit 0 (large-chunk warning only).
- **Isolated native rebuild:** copied target dir `ojp31-tauri-target`, `cargo clean -p openjarvis-desktop --release --target-dir <isolated>` then `cargo build --release --target-dir <isolated>` exit 0 in **3m 47s** (`tauri_build_excerpt.txt`, `tauri_probe.json`).
  - Isolated rebuilt exe: 22,927,872 bytes, mtime 2026-12-28 12:34:33 local, SHA-256 `24440b517c94c827ed8b2beffd3c9afaec8a8a0c622d4ee7cee0d9ba21168ea0`.
  - Live pre-existing exe: 22,400,736 bytes, mtime 2026-12-25 11:30:08 local, SHA-256 `ae72116d6b5c4bab962f6e931ffaaf865894c30f8862c8b80686e74ba0d01e9c` — **not replaced**.
- **Native launch — NOT VERIFIED:** Tauri `run()` unconditionally calls `secure_store_set(PENDING_INFERENCE_API_KEY, "")` against Windows Credential Manager even when HOME/OPENJARVIS_HOME point at an isolated directory; launching the native exe would touch the live credential store without permission. Therefore the rebuilt isolated exe was not launched and native invoke/WebView controls remain unexercised.
- **Web UI acceptance (browser fallback path, NOT native Tauri):** Vite dev server on `http://localhost:5174` proxying to isolated backend `http://127.0.0.1:8000` (`OPENJARVIS_HOME` temp dir with only `[analytics] enabled=false, choice_recorded=true`), Playwright Chromium headless, live Ollama 2B/4B/9B; both isolated servers stopped after capture.
  - All 7 routes render: `/`, `/dashboard`, `/settings`, `/get-started`, `/data-sources`, `/agents`, `/logs`; 7/7 sidebar nav clicks reach the expected path/heading. 0 console errors, 0 page errors, 0 HTTP ≥400; 43 `net::ERR_ABORTED` fetch entries occur only when navigations unmount in-flight requests (`gui_routes.json`).
  - Controls verified: Settings sections Models/Memory/Speech/API Keys/Data/About present; theme toggle Dark→`dark`, Light→`light`, restored System; memory "Use memory context" toggle round-trip `null→false→true`; Agents "New Agent" template modal opens with templates; System panel Hide/Show buttons and Ctrl+I toggle work; component states api/ollama/gui READY, wake UNKNOWN (no wake record in isolated home), memory STANDBY (disabled in isolated config), browser STANDBY, vision READY.
  - Speech settings: Speech-to-Text, Text-to-Speech, Voice `kokoro / bm_george`, Backend status Available. Models settings present. Data Sources tabs: default list shows Hacker News Connected (1) and available connectors incl. Gmail; Messaging Channels shows iMessage/SendBlue and Slack; Memory shows Backend sqlite · 0 chunks with Search/Index/Store controls. Dashboard shows System Overview and trace debugger entries.
  - Chat: sharing modal dismissed via "Close sharing choices"; Command palette model picker showed "Installed Models (3)"; filtered and picked `qwen3.5:2b`, preload took **11.99 s** ("Loading model..." with textarea disabled), then sent `Reply with only: ok`; saw "Generating", finished, reply `ok`, UI metadata `ollama - qwen3.5:2b - trivial - 1 step - 14.1s`, total elapsed **14.44 s**, model stayed `qwen3.5:2b`, alerts none; 0 errors (`gui_chat.json`).
  - 27 screenshots captured under `screenshots/` (routes, settings, speech/models/memory, data sources tabs, agents modal, system panel, chat/model picker/reply, etc.).
- **Remaining issue:** native Tauri window/invoke path unverified; stale live exe untouched; destructive/mutating controls (Sync Now/Disconnect/Connect OAuth/Save settings/API keys/Export/Import/Clear/Updates Check) were not clicked and are not claimed working.
- **Evidence:** `gui_routes.json`, `gui_controls_a.json`, `gui_controls_b.json`, `gui_chat_modal_probe.json`, `gui_chat_preload_probe.json`, `gui_chat.json`, `tauri_probe.json`, `tauri_build_excerpt.txt`, `screenshots/`.

## 4. Gmail / iPhone integration evidence — PARTIAL

- **Checked (read-only, no credentials read/printed, no live fetch/handoff):**
  - Gmail connector marker exists with only `storage: "os-keyring"`; live `history.db` has only table `operation_receipts` with **14** rows `requested_action='digest_collect'`, `operation_type='tool_call'`, `execution_status='succeeded'`, `verification_status='not_verified'`; no live Gmail fetch attempted in P31.
  - iPhone prior evidence `docs/master_blueprint_v1.0/evidence/OJ-P23-M01/20261224-212428/`: **10 files** hashed; `lan_acceptance.json` records decision `IPHONE_LAN_TLS_A2A_ACCEPTED`, task `1292d4d67f6542eb`, output `echo:salom iphone`, generated 2026-12-25; no live re-verification attempted.
- **Remaining issue:** live Gmail fetch/digest and live iPhone handoff/auth require separate owner permission and were not requested; prior evidence is verified only as prior evidence.
- **Evidence:** `integrations_probe.json`.

## 5. Isolated stability soak

- **Goal:** ≥60-minute isolated stability soak with 10 s resource/health sampling, periodic real chat turns, and no Windows Modern Standby interruption; compare against OJ-P30's 8-minute baseline and keep earlier aborted attempts documented honestly.
- **Result — PARTIAL:** v3 ran **2026-12-28T11:54:05Z → 2026-12-28T12:55:06Z UTC** (wall **3660.2 s = 61 min**), **363 samples**, last sample t=3650 s, max sample gap 20 s (gaps >25 s: none), health **355/363 OK**, errors_n=8 (health failures: t=850s status=None ms=4020.1; t=2070s status=None ms=4031.6; t=2080s status=None ms=5009.7; t=2460s status=None ms=3503; t=2480s status=None ms=4059.3; t=2580s status=None ms=4031.4; t=2680s status=None ms=4053.7; t=3040.1s status=None ms=4183.1), server-log errors=0, Kernel-Power 506/507 Modern Standby events in interval: **none**.
- **Resources:** CPU mean **39.95%** (min 18.9%, max 92.7%, p95 56.3%); RAM used mean **13,294.77 MB** (max 14,949.8 MB), available min **1137.8 MB** of 16,087.7 MB; GPU memory mean 3122.76 MB (max 3161 MB of 4,096 MB), GPU util min/max/mean 0/8/0.02%; wake listener RSS 45.8–1867 MB (mean 222.59) CPU 35.01% (max 205%), wake launcher RSS 10.7–11.2 MB (mean 11.04); isolated backend server RSS 89.8–94.2 MB (mean 92.66) CPU 2.22% (max 22.2%), launcher PIDs RSS 6.6–7.1 MB / 6.4–6.7 MB; Ollama service RSS 33.1–42.9 MB (mean 39.51).
- **Health/chat:** health latency min/mean/max/p95 87.3/1952.3/5009.7/2850.2 ms; chat **41/41 HTTP 200**, response OK **41/41**, errors=0; latency min/mean/max/p95 3.34/7.31/16.25/14.49 s; first cold turn **14.489 s**, then warm 3.343–16.254 s.
- **Power control:** v3 held `PowerCreateRequest`/`PowerSetRequest` SystemRequired+DisplayRequired refreshed each loop plus `SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED|ES_DISPLAY_REQUIRED)`; sleep/standby events in the v3 interval: none.
- **Comparison with OJ-P30 8-minute baseline:** OJ-P30 (same model `qwen3.5:2b`) had CPU mean 31.63% (max 43.2%), RAM used mean 12,949.44 MB (max 13,572.4 MB), available min 2,515.3 MB, GPU memory 3,002/4,096 MB at 1–17% util, wake listener RSS 51.9–53.5 MB with CPU mean 21.57%, backend RSS 105.1→150.7 MB, chat 9.407 s cold then 0.391–0.561 s warm. v3 over ~61 min saw CPU mean 39.95% (max 92.7%), RAM used mean 13,294.8 MB (max 14,949.8 MB), available min 1137.8 MB, GPU max 3161 MB, wake listener RSS 45.8–1867 MB with CPU mean 35.01%, backend server RSS 89.8–94.2 MB, chat mean 7.31 s (max 16.25 s).
- **Earlier aborted attempts (kept under `aborted_runs/`):** v1 2026-12-28T07:53:56Z→09:25:12Z, 5,475.2 s / 143 samples, 136 health OK with 7 health errors (503/timeouts) and 20/20 chat OK; v2 2026-12-28T10:02:12Z→11:52:43Z, 6,630.9 s / 307 samples, 306 health OK with 1 timeout at t≈6,629.6 s and 34/34 chat OK; both were affected by Windows Modern Standby (Kernel-Power 506/507), so they are not used as the ≥60-minute PASS run; v3 added Power Request keep-awake.
- **Caveat:** this is an isolated temp-home backend + live local Ollama on the real Windows machine, not a native Tauri WebView soak or multi-hour thermal test; live wake listener and live config were left untouched.

## Summary table

| # | Task | Status | Key evidence |
|---|------|--------|--------------|
| 1 | Backup key recovery / escrow / rotation | **PASS** | `backup_cli_probe.json`, `backup_tests.txt`, `tests/core/test_backup_key_recovery.py` |
| 2 | Voice root cause + STT/barge-in safety | **PARTIAL** (real-mic/barge-in NOT VERIFIED; cold TTS remains) | `voice_probe.json`, `voice_stages.jsonl`, `voice_tests.txt` |
| 3 | Tauri isolated rebuild + GUI controls | **PARTIAL** (web controls PASS; native launch NOT VERIFIED) | `tauri_probe.json`, `gui_*.json`, `screenshots/` |
| 4 | Gmail / iPhone evidence | **PARTIAL** (live fetch/handoff NOT VERIFIED) | `integrations_probe.json` |
| 5 | Isolated stability soak | **PARTIAL** (v3 61 min, 363 samples, health 355/363, errors 8, standby events 0, chat 41/41) | `soak_summary.json`, `soak_*.jsonl`, `aborted_runs/` |

## Remaining blockers for Personal Production-Ready

- Native Tauri exe launch/invoke path not verified (Credential Manager side effect on startup); rebuilt isolated exe not exercised natively; stale live exe still in place (replacement needs separate permission).
- Real-microphone wake/barge-in acceptance not performed; TTS cold init remains slow; 84.9 s VAD-empty STT decode anomaly remains a risk.
- Live Gmail fetch and live iPhone handoff not re-verified; live auth requires separate permission.
- Live home still has no encrypted backup or recovery kit; owner must create first live backup and store key/recovery kit separately.
- Voice live latency after lock fix not re-measured because live listener was intentionally left untouched.
- Prior blockers remain: legal/licensing, signing/update channel, Supabase RLS, camera hardware (0 devices), public PKI, live config drift `default_model=qwen3.5:2b`, and live health overall `unverified`.
