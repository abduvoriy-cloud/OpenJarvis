# OJ-P32-M05 - Privacy routing hardening + reminder delivery + A2A pairing/PWA handoff (isolated)

- **Date:** 2026-12-29
- **Verdict:** **PASS** (isolated in-process probe; fake system and TestClient; live device/cloud integration NOT VERIFIED)
- **Scope:** uncommitted changes on HEAD `ac90c996`, branch `main`. Temp SQLite databases, in-process FastAPI TestClient, no network listeners, no live config/credentials/services touched.

## 1. What changed

**Privacy routing hardening:** `src/openjarvis/intelligence/understanding.py`
- `TaskRequirements.allow_cloud` is now `explicit_cloud and not local_only and not no_network and not sensitive_data`. Before this change a prompt that explicitly asked for the cloud still allowed cloud routing even when it also said "local only" or contained secret-like material.
- Secret-like detection covers: private key PEM blocks, `sk-`/`rk-` API keys, GitHub tokens (`ghp_`, `github_pat_`), AWS access keys (`AKIA...`), Slack tokens (`xox...`), Google API keys (`AIza...`), Bearer tokens, and `password=...` / `api_key=...` style assignments.
- A `sensitive_data` constraint is recorded with **only the label** as evidence (for example `api_key`, `secret_assignment`) and a redacted audit signal; the suspected secret is never echoed into `to_dict()` or constraints.
- `local_only` and `no_network` constraints now actively block cloud candidates in routing requirements even if the user also says "use the cloud".

**No changes** were needed for scheduler/reminder or A2A pairing/PWA: this milestone verifies and records their isolated behavior.

## 2. Tests

Added tests:
- `tests/intelligence/test_understanding.py` (+12): explicit cloud allowed for plain request; local-only and no-network override an explicit cloud request; 8 secret-label cases disable cloud and are redacted from evidence/to_dict; sensitive material recorded when cloud was not requested.
- `tests/intelligence/test_pipeline.py` (+3): secret request rejects the `cloud-big` candidate and selects local `qwen3.5:2b`; plain explicit cloud request considers cloud; local-only request falls back to local and rejects cloud.

Runs:
- Focused (`p5_tests.txt`): `pytest tests/intelligence/test_understanding.py tests/intelligence/test_pipeline.py tests/intelligence/test_router.py tests/intelligence/test_routing_models.py tests/orchestration/test_capabilities_router.py tests/scheduler tests/a2a -q` -> **232 passed, 3 warnings in 54.07 s**.
- Regression (`p5_regression_tests.txt`): `pytest tests/intelligence tests/orchestration -q` -> **656 passed, 2 warnings in 131.82 s (0:02:11)**.

## 3. Isolated probe (`p5_probe.py`, `p5_probe.json`)

**Privacy routing:** all 8 secret labels detected, `allow_cloud=false`, evidence equals the label only, secret absent from serialized understanding. Plain "use the cloud" allowed; "local only" and "no network access" blocked; pipeline routed secret and local-only prompts to `qwen3.5:2b` with `("cloud-big", "cloud model while local-only")` in rejected candidates; plain cloud request did not reject `cloud-big`.

**Reminders (temp SQLite):** due reminder executed; callback received `("rem-p5", "take the bins out")`; run log `success=1`; task status `completed`; logs/status persisted after closing and reopening the store. Ordinary scheduled task ran through the fake system (`summarise the news` -> `answered:...`), `success=1`, and did not trigger the reminder callback.

**A2A pairing / PWA / handoff:**
- `DeviceRegistry.pair("iPhone PWA")` returned a 43-character token once; authenticate succeeded; wrong token rejected; DB/WAL contains the SHA-256 hash and **not** the plaintext token; revoke invalidated the token immediately and the listed device shows revoked.
- PWA routes: `/` 200 with viewport + manifest link and no token leak; `/manifest.webmanifest` 200 (name `P5 Probe Node`, `display=standalone`, `start_url=/`, icons 192x192/512x512/any); `/sw.js` 200 caches shell, skips `/a2a/`, contains no `Authorization` header and no token; `/icons/icon-192.png` 200 with PNG magic and 192x192 dimensions; `/.well-known/agent.json` 200.
- Task handoff route: `POST /a2a/tasks` without token -> 401; with paired bearer token -> 200, `state=completed`, `output=echo:salom`.
- Probe: 35/35 checks true, no errors; live config unchanged 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` before and after.

## 4. Guard checks

- Live config unchanged; no live EXE/wake/Ollama/Gmail/iPhone/backup session; no live credentials/keys read or edited; no live network listener bound.
- No staging/commit/push/reset/clean; dirty/untracked work preserved.

## 5. Remaining / honest limits

- Secret detection is heuristic regex matching: conservative, may over-block cloud routing, and cannot prove an arbitrary prompt is free of sensitive data.
- Reminder probe uses a fake system and direct `_execute_task` execution; OS-level notification delivery and a live scheduler tick/daemon loop are **NOT VERIFIED**.
- A2A pairing/PWA/handoff probe uses an in-process TestClient and echo handler; real iPhone/Android/tablet LAN pairing, TLS, and shared memory/task handoff are **NOT VERIFIED** and need owner permission.
- Cloud provider fallback/quality/latency with real API keys is **NOT VERIFIED**; no external provider was called.
- Live Gmail/calendar, live encrypted backup/recovery kit, signing/update channel, live health unknown-outcome reduction, and unified resource manager remain not implemented/not verified.
