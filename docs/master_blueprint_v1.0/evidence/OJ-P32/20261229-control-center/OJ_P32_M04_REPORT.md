# OJ-P32-M04 - Control Center read-only operations view + CSP data-URI fix

- **Date:** 2026-12-29
- **Verdict:** **PASS** (isolated browser probe; stub engine and seeded state; native Tauri visual click-through NOT VERIFIED)
- **Scope:** uncommitted changes on HEAD `ac90c996`, branch `main`. Live config, EXE, credentials, wake and Ollama untouched.

## 1. What changed

**New page/route:** `frontend/src/pages/ControlCenterPage.tsx`, route `/control-center` in `frontend/src/App.tsx`, sidebar item **Control Center** (`LayoutDashboard` icon) in `frontend/src/components/Sidebar/Sidebar.tsx`.
- Nine read-only sections, each wired only to existing real backend endpoints:
  - **System Monitoring:** `/v1/status?source=gui`, `/v1/live-status`
  - **Voice Control:** `/v1/live-status`, `/v1/hud/mode`, `/v1/hud/voice`, wake component
  - **Computer Control:** `/v1/tools` (desktop/filesystem/shell categories), `/v1/approvals/pending`
  - **Vision Center:** vision runtime component, vision/OCR/screen tools
  - **Browser & Research:** browser component, browser/web tools, filtered `/v1/traces`
  - **Task Manager:** live-status jobs/agents, `/v1/agents/health`, `/v1/agents/errors`
  - **Integrations:** `/v1/connectors`, `/v1/channels/status`, live-status integrations
  - **Security Center:** `/v1/security/scan`, pending approvals, degraded/failed components
  - **Activity History:** `/v1/traces?limit=50`
- Explicit read-only note ("This view is read-only... never fabricates a ready indicator"), manual Refresh button + mount fetch via `Promise.allSettled` (no auto-poll), honest empty/error states. No placeholder/fake status tokens.
- New API types/helpers appended to `frontend/src/lib/api.ts`: `RuntimeComponentStatus`, `RuntimeStatus`, `fetchRuntimeStatus`, `HudModeState`, `fetchHudMode`, `HudVoiceState`, `fetchHudVoice`, `ChannelStatus`, `fetchChannelStatus`, `SecurityFinding`, `SecurityScan`, `fetchSecurityScan`, `AgentsHealth`, `fetchAgentsHealth`, `ActivityTraceStep`, `ActivityTrace`, `fetchActivityTraces`; connectors reuse `listConnectors`.
- Pure `ControlCenterView` export allows static-render tests without a live DOM.

**CSP fix:** the browser probe found real console errors on first load for a bundled `data:font/woff2` and `data:image/svg+xml` noise texture. `src/openjarvis/server/middleware.py` now sets:
`default-src 'self' 'unsafe-inline' 'unsafe-eval'; media-src 'self' blob:; img-src 'self' data: blob:; font-src 'self' data:`
in both the runtime middleware header and `SECURITY_HEADERS`. Scripts remain same-origin. Regression test added in `tests/server/test_middleware.py`.

## 2. Tests

- Frontend: `frontend/src/pages/ControlCenterPage.test.tsx` (12 static-render tests) plus `frontend/src/components/Dashboard/LiveStatusPanel.test.tsx` (5) -> **17 passed, 0 failed** (`p4_vitest.json`).
- `npx tsc --noEmit` -> exit 0.
- `npm run build` -> exit 0 in 3.24 s (`p4_frontend_build.txt`); rebuilt bundle `src/openjarvis/server/static/assets/index-7ltWKB26.js` (1,242,238 B, SHA-256 `00e4cf32...35077b`) contains `Control Center`, `System Monitoring`, `Activity History`; PWA precache 20 entries (2797.48 KiB).
- Backend: `pytest tests/server/test_middleware.py -q` -> **9 passed, 3 warnings in 3.23 s** (`p4_middleware_tests.txt`), including new `TestSpeechHeaders::test_csp_allows_inline_data_images_and_fonts`.

## 3. Isolated probe (`p4_server.py`, `p4_probe.py`, `p4_probe.json`)

Isolated `OPENJARVIS_HOME` = `C:\Users\i7\AppData\Local\Temp\opencode\ojp32-p4-home-20261229`, real `create_app` with stub engine `isolated-probe-model`, real `AgentManager` seeded with `Probe Idle Agent` and `Probe Failing Agent` (error), real `TraceStore` seeded with `probe-browser-trace` and `probe-generate-trace`. Headless Chromium (Playwright), viewport 1440x1000.
- Fresh profile shows the optional analytics "Sharing choices" dialog; probe closes it **without enabling analytics** (`sharing_dialog_seen=true`, `sharing_dialog_dismissed=true`).
- All 11 checks true: `tabs`, `all_sections_ok`, `all_api_ok`, `clean_browser`, `refresh_issued_calls`, `no_placeholder_tokens`, `readonly_note_present`, `live_config_unchanged`, `spa_route_ok`, `sidebar_link_ok`, `sharing_dialog_handled`.
- 9/9 sections passed with `aria-selected=true` and screenshots (`screenshots/*.png`); 9 tab labels match expected order.
- Browser network: 41 API responses, all 12 expected endpoint paths observed 200 (`missing_api_paths=[]`), `/v1/status?source=gui` observed, manual Refresh triggered 14 more API calls.
- Browser hygiene: 0 console errors, 0 page errors, 0 HTTP errors, 0 failed requests. `/control-center` direct load returned 200 and served the SPA index.
- Sidebar: 1 `nav button` named `Control Center` (sidebar items are router buttons, not anchors).
- Pre-browser API snapshot: all 200; runtime overall `UNKNOWN` (READY 4: api/ollama/gui/vision, STANDBY 2: memory/browser, UNKNOWN 1: wake); live status CPU `Intel64 Family 6 Model 154 Stepping 3`, mic resolved, voice ready, stt `auto`, tts `kokoro`, wake `UNKNOWN`, agents 2 managed / 0 running; traces include both seeded IDs; security scan `has_warnings=true, has_failures=false` (4 findings); `Probe Failing Agent` present in agent errors.
- Note: `ollama` READY came from the read-only status probe reaching the already-running local Ollama on port 11434; no Ollama control action was taken.

## 4. Guard checks

- Live `C:\Users\i7\.openjarvis\config.toml`: 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` before and after probe (unchanged).
- No live EXE replacement, no live wake/Ollama/Gmail/iPhone/backup session, no live config/credentials edits; isolated temp home only; probe terminates only its own child server PID.
- No staging/commit/push/reset/clean; dirty/untracked work preserved.

## 5. Remaining / honest limits

- Probe uses a stub engine and seeded agents/traces; real local-LLM chat latency and live service behavior are **NOT VERIFIED** in this milestone.
- Runtime overall stayed `UNKNOWN` because wake state was `UNKNOWN` in the isolated home (no wake session started).
- Native Tauri/WebView visual click-through of the Control Center is **NOT VERIFIED**; verification used headless Chromium against the real FastAPI app serving the rebuilt bundle.
- Control Center is read-only by design; no control actions (start/stop/restart, approvals, wake, backup) are offered yet.
- Prior blockers unchanged: legal/licensing, signing/update channel, Supabase RLS, camera hardware 0 devices, public PKI, config drift `default_model=qwen3.5:2b`, live health overall `unverified`, stale live Tauri EXE, unified resource manager absent.
