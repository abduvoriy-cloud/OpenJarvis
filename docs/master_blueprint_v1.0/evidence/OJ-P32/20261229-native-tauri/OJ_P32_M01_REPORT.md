# OJ-P32-M01 — Native Tauri isolation + safe startup + native WebView acceptance

- **Date:** 2026-12-29 (post OJ-P31)
- **Verdict:** **PASS** (isolated scope; live EXE untouched and not replaced)
- **Goal:** remove the P31 blocker where the native Tauri shell ignored `OPENJARVIS_HOME` and cleared the pending inference key in the Windows Credential Manager at startup, then verify the native WebView window end-to-end against an isolated backend.

## Changes (all uncommitted on HEAD `ac90c996`, branch `main`)

- `frontend/src-tauri/src/lib.rs`
  - Added `resolve_openjarvis_home()` / `openjarvis_home()` / `is_isolated_home()`; all desktop data paths now resolve via `OPENJARVIS_HOME` (default `~/.openjarvis`): `inference.json`, `config.toml`, `cloud-keys.env`, `overlay-conversation.json`.
  - Isolated mode (when `OPENJARVIS_HOME` is set) stores cloud/pending keys in `<OPENJARVIS_HOME>/isolated-cloud-keys.json` and never opens the OS keyring. This makes the startup pending-key cleanup safe.
  - `jarvis serve` and `run_jarvis_command` child processes receive `OPENJARVIS_HOME` explicitly.
  - `parse_configured_inference_config` tolerates a UTF-8 BOM (Windows Notepad/PowerShell), so a persisted source choice is not silently lost.
- Tests: 4 new unit tests (home override/default, isolated key store roundtrip, BOM parse). `cargo test --lib` -> **54 passed; 0 failed** (`rust_unit_tests.txt`).

## Native acceptance (isolated temp home)

- Isolated rebuild: `openjarvis-desktop.exe` 22,841,344 B SHA-256 `4ea6713b56f4e14c68e037b8c9e63c769987dc9967c2500ae57126819b544aaf` (temp target; live EXE untouched).
- Isolated home: `C:\Users\i7\AppData\Local\Temp\opencode\ojp32-tauri\home` — `inference.json` (custom confirmed, host `http://127.0.0.1:8000`), `config.toml` default model `qwen3.5:2b`, `OPENJARVIS_HOME` exported before launch.
- Isolated backend: `.venv\Scripts\python.exe -X utf8 -m openjarvis.cli serve --port 8000` with the same isolated home; `/health` 200; `config.toml` afterward contains `engine.ollama.host = http://127.0.0.1:8000`; `isolated-cloud-keys.json` = `{}` (proves keyring was not used).
- Native launch: window title **OpenJarvis**; WebView2 page `http://tauri.localhost/` loaded real frontend; **0 console errors / 0 page errors**; System Panel showed API READY, Ollama READY, GUI READY, Vision READY; chat message "Reply with exactly: ok" returned **ok** (ollama - qwen3.5:2b - trivial - 1 step - 17.5s), Requests 1, Output Tokens 2.
- Screenshots: `screenshots/native_01_start.png` … `native_04_reply.png`; raw UI capture `native_ui.json`.

## Guard checks after cleanup

- Isolated app + backend stopped; port 8000 closed.
- Live `C:\Users\i7\.openjarvis\config.toml`: **3,358 B**, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (unchanged).
- Live EXE not replaced; live wake/Ollama left running (current PIDs wake 15880/26680, Ollama 13928/36732; P31 PIDs had been superseded before this run).
- Git: HEAD `ac90c996`, branch `main`, 0 staged; no commit/push/reset/clean performed.

## Notes / remaining

- Native WebView2 user-data profile is shared per app identifier, so client-side localStorage may show earlier conversation titles even with an isolated backend home. Backend data, config, keys, and MCP/all state are isolated.
- This resolves the P31 “native launch NOT VERIFIED” PARTIAL for the isolated/native path. Replacing the stale live Tauri EXE still requires owner permission.
