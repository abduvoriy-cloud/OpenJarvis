# OJ-P32-M07 — Isolated soak, resource audit and unified resource manager

- **Date:** 2026-12-29
- **Verdict:** **PASS** (isolated soak, read-only probes and in-process TestClient; live enforcement/wiring NOT VERIFIED)
- **Scope:** uncommitted changes on HEAD `ac90c996`, branch `main`. Temp `OPENJARVIS_HOME`, real `create_app` with a stub inference engine, read-only psutil/VRAM/host probes, in-process TestClient. No live Ollama/wake/Gmail/backup/EXE session, no live config/credential edits, no external network calls.

## 1. What changed

**Unified resource manager**
- New `src/openjarvis/system/resource_manager.py`: aggregates CPU, RAM headroom, GPU VRAM via the existing read-only `read_vram()` probe, and bounded concurrency state. `ResourcePolicy` defaults: `max_parallel=2` (clamped 1-16), `min_free_ram_mb=1024`, `target_free_ram_mb=2048`, VRAM high/moderate fractions 0.9/0.7; env overrides `OPENJARVIS_RESOURCE_MAX_PARALLEL`, `OPENJARVIS_RESOURCE_MIN_FREE_RAM_MB`, `OPENJARVIS_RESOURCE_TARGET_FREE_RAM_MB`.
- `ResourceManager.snapshot(force=False)` caches probes for 1 s, reports pressure bands (`ok`/`warn`/`low`, `low`/`moderate`/`high`/`unknown`), and degrades any failing probe to `unknown` without raising. `admit(timeout=None)` bounds concurrent slots, rejects with `ResourceExhausted` when measured free RAM is below the hard floor, and raises `ResourceBusy` on slot timeout. Process-wide singleton `get_resource_manager()` / `reset_resource_manager()`.
- New read-only `GET /v1/resources?refresh=false` in `src/openjarvis/server/routes.py`, calling `snapshot` via `asyncio.to_thread`. No existing execution path or live config is mutated.
- Existing resource pieces audited (not duplicated): `security/rate_limiter.py`, `orchestration/residency.py`, `observability/performance.py`, `server/request_guards.py`, bounded concurrency in `orchestration/coordinator.py` and `agents/team_presets.py`. The new manager is an isolated primitive; coordinator/team/HTTP paths are not yet switched to it by default.

**Security scan endpoint hardening (found by the soak)**
- Baseline `/v1/security/scan` ran `PrivacyScanner.run_all()` sequentially and took ~17.7-18.9 s on this host (10 host checks, most spawning subprocesses); the soak client's 15 s timeout exposed this.
- `src/openjarvis/cli/scan_cmd.py`: Windows process checks now use one `psutil.process_iter` snapshot (~15 ms) with the old `tasklist` loop kept as fallback; non-elevated Windows returns an immediate `skip` for the BitLocker check instead of waiting ~6-9 s for a PowerShell `Access denied`; `run_all()` stays sequential after a bounded-parallel subprocess experiment produced a 214 s stall during the isolated soak (not kept).
- Result: `run_all()` measured **1006.4 / 737.4 / 780.9 ms** on three warm runs (was 17,679.0 ms); in the final soak `/v1/security/scan` was **9/9 HTTP 200, max 995.45 ms**.
- `tests/cli/test_scan.py` updated for the psutil path/tasklist fallback/non-admin BitLocker skip (52 tests).

## 2. Isolated soak (`m7_soak.json`)

Command: `m7_soak_probe.py m7_soak.json 300 2.0` — temp `OPENJARVIS_HOME`, real `create_app`, stub engine `isolated-probe-model`, seeded 2 agents (idle + error) and 2 traces, 127.0.0.1 ephemeral port.

| Metric | Result |
|---|---|
| Verdict | **PASS** (all 14 checks true, 0 errors, 0 endpoint failures) |
| Duration | 302.18 s requested 300 s, interval 2.0 s |
| Samples | 151 |
| Health | 151/151 HTTP 200 |
| Stub chat | 16/16 HTTP 200 |
| Rotating endpoints | 151 calls: all 200; `/v1/security/scan` 9/9, max 995.45 ms |
| Main server interpreter RSS | first 134.83 MB, min 125.20, median 169.37, max 170.58, last 125.68, delta -9.15 MB |
| Process-tree RSS | first 145.75 MB, max 181.45, last 136.40 |
| Main server threads | 9 -> max 12 -> last 10 (bounded, tail stable) |
| Process-tree threads | 16 -> max 19 -> last 13 |
| Main open files | 15 -> max 22 -> last 22 |
| Live config | unchanged before/after: 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` |
| Live-related PIDs | ollama `[13928, 36732]`, wake `[15880, 26680, 41132]` unchanged |
| Isolated home DBs | agents, approvals, audit, digest, history, knowledge, scheduler, traces |

Checks: `server_ready`, `health_all_ok`, `chat_all_ok`, `endpoints_all_ok`, `duration_covered`, `duration_not_excessive`, `samples_cover_duration`, `rss_samples_present`, `threads_bounded`, `threads_tail_stable`, `no_errors`, `live_config_unchanged`, `live_related_pids_unchanged`, `server_exited`.

Note: the soak probe samples both the process tree and the largest-RSS process in the tree (the real Python server interpreter behind the Windows venv launcher); thread/RSS leak checks use the main interpreter, while tree totals include transient child processes.

## 3. Unified resource manager probe (`m7_resource_probe.json`)

Command: `m7_resource_probe.py m7_resource_probe.json` — isolated `OPENJARVIS_HOME`, in-process `TestClient`, injected deterministic probes plus real read-only host probes.

- **Verdict PASS, 15/15 checks true.**
- Real snapshot: CPU 35.4% / 12 logical cores; RAM total 16,087.7 MB, available 2,641.2 MB, headroom `ok`; VRAM total 4,096 MB, free 4,096 MB, `used_mb=null` -> pressure `unknown` (source `nvidia-smi`); overall pressure `low`; policy `max_parallel=2`, `min_free_ram_mb=1024`, `target_free_ram_mb=2048`.
- Admission: 4 workers with `max_parallel=2` -> observed max 2, peak 2, active after 0; timeout raises `ResourceBusy`; measured low RAM raises `ResourceExhausted` without consuming a slot; failing probes degrade to `unknown` and still allow admission.
- `GET /v1/resources` -> 200, schema_version 1, sections `cpu/memory/vram/concurrency/policy`; `?refresh=true` -> 200; live config unchanged.

## 4. Regression tests (`m7_tests.txt`)

`pytest tests/cli/test_scan.py tests/system/test_resource_manager.py tests/server/test_resource_routes.py tests/server/test_routes.py tests/observability/test_performance.py tests/orchestration/test_phase11_performance.py tests/server/test_nonblocking_routes.py -q` -> **192 passed, 555 warnings in 24.92 s**.

New tests: `tests/system/test_resource_manager.py` (policy clamp/env, snapshot schema/bands, VRAM pressure, probe failure safety, admission bound/timeout/low-RAM, cache refresh, singleton) and `tests/server/test_resource_routes.py` (endpoint + refresh, disabled GPU probe). `tests/cli/test_scan.py` extended for psutil/tasklist fallback and non-admin BitLocker skip.

## 5. Guard checks

- Live config unchanged (3,358 B, SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee`); live EXE, wake, Ollama, Gmail, iPhone/Android, backup, credentials and Windows Credential Manager untouched.
- No network, no listener bound outside `127.0.0.1` in the isolated probe; temp `OPENJARVIS_HOME` only; isolated server terminated after the soak.
- No staging/commit/push/reset/clean; dirty/untracked work preserved.

## 6. Honest limits

- The soak is a 5-minute isolated stub-engine run, not a 24-hour soak and not live Ollama/real-LLM inference; it establishes a clean baseline for the exercised endpoints.
- The unified resource manager exists and is verified in isolation, but live enforcement (coordinator/team/HTTP admission) and policy tuning are **NOT VERIFIED** and remain owner-controlled.
- VRAM pressure is `unknown` on this host because the read-only probe returned `used_mb=null` despite `nvidia-smi`; probe failure never blocks admission.
- The security-scan speedup on this non-elevated host partly relies on skipping BitLocker immediately; on an elevated Windows host BitLocker still invokes PowerShell and can take several seconds, though the sequential flow avoids the parallel-subprocess stall seen in an earlier attempt.
- Live Tauri visual click-through, real microphone/wake, live Gmail/iPhone/cloud keys, backup/recovery kit, OS notifications/scheduler daemon, legal/licensing, signing/update channel, Supabase RLS, camera hardware, public PKI, config drift and stale live EXE remain **NOT VERIFIED / owner-permission-gated** (see `POST_V1_0_STATUS.md`).

## 7. Evidence files

- `m7_soak.json`, `m7_soak.samples.jsonl`, `m7_soak.server.log` — final soak result, per-sample data, isolated server log.
- `m7_soak_probe.py`, `m7_soak_server.py` — probe and isolated server harness.
- `m7_resource_probe.json`, `m7_resource_probe.py` — resource manager probe.
- `m7_tests.txt` — final regression test output.
- `acceptance_summary.json`, `manifest.json` — machine-readable summary and file hashes.
