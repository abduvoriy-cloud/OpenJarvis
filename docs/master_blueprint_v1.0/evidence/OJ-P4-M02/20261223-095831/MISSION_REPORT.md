# Mission Report - OJ-P4-M02

**Mission ID:** `OJ-P4-M02`
**Title:** Desktop UIA grounding, stale-ID recovery & retry policy
**Phase:** Phase 4
**Status:** **DONE**
**Priority:** High
**Date/time:** 2026-12-23 (evidence dir `20261223-095831`)
**Result:** **PASS**

## 1. Objective

Interaktiv desktop plan'larda stale UIA element ID va fokus o'zgarishlariga chidamli re-observe/retry mexanizmini joriy etish: stale element ID ni ajratish, observation cache invalidation, bounded retry siyosati, identity-safe tiklash, fokus precheck, retry sababini trace/receipt'ga yozish va muvaffaqiyatsiz grounding'da `BLOCKED`/`not_verified` qaytarish.

## 2. Pre-flight

- Repository: branch `main`, HEAD `debe66644223943788c843e1c5341b3e421c9f10`; porcelain 707 (339 modified, 368 untracked, 0 staged).
- Dependency gate: `OJ-P4-M01` (Computer engine planner/safety/approval verification) DONE.
- Live config: `C:/Users/i7/.openjarvis/config.toml` mavjud (1352 bytes), SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`, o'qildi, o'zgartirilmadi (redacted).
- Test fayllari: 927 ta `test_*.py`; yangi testlar `tests/computer/test_observer.py` va `tests/computer/test_engine.py` ga qo'shildi (ikkala fayl git baseline'da untracked, `git diff` bo'sh; test diff pre/post content orqali rekonstruksiya qilindi).
- Backend: barcha test/probe `FixtureDesktopBackend` (simulated in-memory interface); real foydalanuvchi desktop oynalariga tegilmadi.
- Evidence: `preflight.json`.

## 3. Findings va implementation

### 3.1 Observer: stale-ID contract, cache va bounded retry (`src/openjarvis/computer/observer.py`)

- `_raw_observation_cache_key(raw)` grounding natijalarini to'liq observation content hash + arguments bo'yicha cache qiladi.
- `invalidate_observation_cache()` cache'ni tozalaydi va `cache_epoch` ni oshiradi; `observe_raw()` har bir yangi backend observation oldidan uni chaqiradi (bounded).
- `ground_element()`:
  - `element_id` berilganda element topilmasa yoki topilgan elementning identity'si (`name`/`automation_id`, case-insensitive) berilgan `target` ga mos kelmasa -> `code="stale_element_id"`, `stale_element_id=true` (target-only miss avvalgidek `code="not_found"`).
  - Toraytirilgan `window_id`/`role` ichida yagona exact target mavjud bo'lsa xavfsiz tiklaydi: `matched_by="exact_target_recovered_from_stale_id"`, `recovered_from_element_id`, `stale_element_id=true`. Bir nechta yoki' yo'q bo'lsa taxmin qilmaydi (`stale_element_id`/`ambiguous_target`); fuzzy match va blind click yo'q.
  - Muvaffaqiyatli grounding `matched_by`, `stale_element_id`, `recovered_from_element_id` maydonlarini qaytaradi.
- `ground_element_with_retry()`: `stale_element_id` bo'lsagina, `grounding_retry_enabled` (default `true`) va `grounding_max_attempts` (default `3`, clamp `1..5`, `MAX_GROUNDING_MAX_ATTEMPTS=5`) doirasida cache'ni invalidatsiya qilib `refresh` orqali qayta observation oladi. Exhaustion `stale_element_id` bilan qaytadi; metadata: `attempts`, `retries`, `max_attempts`, `retry_enabled`, `retry_policy="bounded_reobserve"`, `retry_reasons`, `reobserved`, `cache_epoch`. Flag off yoki `max_attempts=1` -> 1 attempt, `refresh` chaqirilmaydi.
- Sozlamalar desktop config'dan `tools.desktop.grounding_retry_enabled` / `tools.desktop.grounding_max_attempts` orqali ham o'qiladi; production config o'zgartirilmadi.

### 3.2 Tool identity guard (`src/openjarvis/tools/desktop.py`)

- `_find_element_matches`: `element_id` va `target` ikkalasi berilganda, id topilgan elementning `name`/`automation_id` i `target` ga mos kelmasa `[]` qaytaradi. Tool bunday holatda `failure_category="not_found"` va `"No action was taken."` bilan to'xtaydi — qayta indekslangan id boshqa control'ni bosishga olib kelmaydi. Target-only xulq o'zgarmadi.

### 3.3 Engine: action-level bounded retry, metadata va focus precheck (`src/openjarvis/computer/engine.py`)

- Bitta action uchun yagona bounded retry counter: observe -> ground -> tool invocation. `stale_element_id` grounding va xavfsiz pre-action tool `not_found` + `"No action was taken."` + `element_id` refusal holatlarigina retry qilinadi; retry oldidan cache invalidatsiya va yangi observation olinadi.
- Grounded `target` (name yoki automation_id) `element_id` bilan birga tool'ga uzatiladi (identity guard uchun).
- Exhausted stale grounding / stale tool refusal -> `ActionStatus.BLOCKED`, `result.executed=false`, postconditions `not_verified`; target missing/ambiguous avvalgidek `FAILED`. Retry metadata action grounding'ga yoziladi: `attempts`, `retries`, `max_attempts`, `retry_enabled`, `retry_policy`, `retry_reasons` (`{attempt, code, stage, reason, action, cache_epoch, observation_sha256}`, stage `grounding`/`tool_action`/`focus_precheck`), `reobserved`, `cache_epoch`; `_safe_grounding` whitelist kengaytirildi.
- Focused (targetsiz) `type_text` oldidan fokus precheck: fokus yo'q -> `focus_lost` (bounded retry, keyin `BLOCKED`); password field -> `password_field` `BLOCKED`; typeable bo'lmagan role -> `not_typeable` `BLOCKED`; hech qanday matn yuborilmaydi.
- Plan hash/approval o'zgarmaydi; typed text receipt'da chiqmaydi.

### 3.4 Tests

- `tests/computer/test_observer.py`: `test_ground_element_stale_id_is_distinct_from_missing_target`, `test_ground_element_never_acts_on_reindexed_wrong_identity`, `test_ground_element_with_retry_recovers_and_is_bounded`.
- `tests/computer/test_engine.py`: `_StaleOnceBackend`, `_AlwaysStaleBackend`, `_ReorderedFirstBackend`, `_FocusLostOnceBackend`, `_NoFocusedBackend`; `test_stale_element_id_reobserves_and_recovers_without_changing_plan_hash`, `test_reindexed_identity_is_never_clicked_and_retry_recovers`, `test_exhausted_stale_grounding_is_blocked_not_verified_and_bounded`, `test_focused_type_precheck_retries_transient_focus_loss`, `test_focus_precheck_exhaustion_is_blocked_without_typing`.

### 3.5 Isolated probe va retry policy

- `probe_fail_recover.py` (simulated fixture only): birinchi observation stale -> `stale_element_id`; re-observe'dan keyin `attempts=2, retries=1`, `point={x:240,y:115}`; doimiy stale backend'da bounded exhaustion `attempts=3, retries=2`, reason codes 2 marta `stale_element_id`; chiqish `PROBE_OK`. `isolated_probe.log`.
- `retry_policy.md`: flag defaults/bounds, stale/identity/recovery contract, engine `BLOCKED`/`not_verified` semantikasi, focus precheck, metadata maydonlari va test mapping.

## 4. Verification

| Check | Command / artifact | Result |
|---|---|---|
| Fail-before | `pytest tests/computer/test_observer.py tests/computer/test_engine.py -q -k "stale or reindexed or focus_precheck or focused_type_precheck or never_acts"` | **7 failed, 46 deselected** (1.30 s) -> `pytest_before.txt` |
| Targeted after | same subset | **13 passed, 40 deselected** (1.08 s) |
| Observer+engine files | `pytest tests/computer/test_observer.py tests/computer/test_engine.py -q` | **53 passed** (3.90 s) |
| Computer regression | `pytest tests/computer -q` | **277 passed, 2 skipped** (19.23 s) -> `pytest_computer.txt` |
| Desktop tools | `pytest tests/tools/test_desktop_intelligence.py tests/tools/test_desktop_live.py tests/tools/test_desktop_backend_scripts.py -q` | **236 passed** (20.02 s) -> `pytest_desktop_tools.txt` |
| Tools regression | `pytest tests/tools -q` | **1932 passed, 30 skipped** (163.74 s) -> `pytest_tools_regression.txt` |
| Isolated probe | `python probe_fail_recover.py` | `PROBE_OK` (simulated fixture) -> `isolated_probe.log` |
| Lint | `ruff check --ignore E501 <5 touched files>` | `All checks passed!` (E501 repo-wide pre-existing) |
| Compile | `py_compile <5 touched files>` | rc 0 |
| Config | SHA-256 before/after | `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (unchanged, 1352 bytes) |
| Git | `git status --porcelain` | 707 (339 modified, 368 untracked, 0 staged); destructive commands yo'q |

## 5. Changed files

- `src/openjarvis/computer/observer.py` (untracked in baseline)
- `src/openjarvis/computer/engine.py` (untracked in baseline)
- `src/openjarvis/tools/desktop.py` (untracked in baseline)
- `tests/computer/test_observer.py` (untracked in baseline)
- `tests/computer/test_engine.py` (untracked in baseline)
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/`
- Docs: `OPENJARVIS_MISSION_TRACKER.md`, `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`, `OPENJARVIS_MASTER_CHANGELOG.md`, `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` / `.pdf`

## 6. Risks / limitations

- Barcha testlar mocked-interface fixture'da; real desktop UIA oynalarida live probe bajarilmadi (mission scope'ida real foydalanuvchi oynalarida test taqiqlangan). Bu cheklov acceptance'da halol qayd etilgan.
- `test_diff.patch` git diff emas, pre/post fayl mazmuni o'rtasidagi rekonstruksiya qilingan unified diff, chunki test fayllari baseline'da untracked.
- Repo-wide `ruff` E501 (embedded PowerShell qatorlari) oldindan mavjud; touched fayllarda `--ignore E501` toza.

## 7. Tracker update va keyingi mission

- `OJ-P4-M02`: `NEXT (0)` -> `DONE (100)`: P4 50% -> 100% (weighted 4.00 -> 8.00), jami 79.00%.
- Keyingi dependency-ready mission: `OJ-P6-M02` (`READY (50)` -> `NEXT (0)`): P6 75% -> 50% (weighted 5.25 -> 3.50), jami **77.25%**; DONE=21, NEXT=1, READY=2, PLANNED=5.
- Keyingi mission: `OJ-P6-M02` — File/workspace/app automation safety hardening.
