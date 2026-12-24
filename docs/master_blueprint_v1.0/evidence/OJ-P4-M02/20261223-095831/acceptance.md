# Acceptance - OJ-P4-M02

**Mission:** `OJ-P4-M02` - Desktop UIA grounding, stale-ID recovery & retry policy
**Phase:** Phase 4 · **Status:** DONE · **Priority:** High
**Timestamp:** 2026-12-23 (evidence dir `20261223-095831`)
**Result:** **PASS**

| Acceptance criterion | Natija | Dalil |
|---|---|---|
| Stale ID testi oldin fail, keyin pass | PASS - Implementatsiyadan oldin qo'shilgan 7 ta yangi test `pytest_before.txt` da **7 failed, 46 deselected** (1.30 s) bo'ldi (`KeyError: 'attempts'`, noto'g'ri status/grounding). Implementatsiyadan keyin observer/engine stale-ID, reindexed identity, bounded retry, `BLOCKED`/`not_verified`, focus precheck testlari **13 passed, 40 deselected** (1.08 s); to'liq observer/engine fayllari **53 passed** (3.90 s) | `pytest_before.txt`; `pytest_computer.txt`; `tests/computer/test_observer.py`; `tests/computer/test_engine.py` |
| Retry soni bounded | PASS - `grounding_retry_enabled` default `true`, `grounding_max_attempts` default `3` (clamp `1..5`), `RETRYABLE_GROUNDING_CODES={"stale_element_id"}`, `GROUNDING_RETRY_POLICY="bounded_reobserve"`. Observer retry testi: recover `attempts=2, retries=1`, exhaustion `attempts=3, retries=2`, flag off `attempts=1, retries=0, refresh calls=0`. Engine testi: exhausted stale grounding 3 attempt + 1 final audit observation, `backend.actions == []`. Isolated probe: recover 2/1, bounded exhaustion 3/2 | `src/openjarvis/computer/observer.py`; `src/openjarvis/computer/engine.py`; `retry_policy.md`; `isolated_probe.log` |
| Muvaffaqiyatsiz grounding `BLOCKED`/`not_verified` | PASS - Exhausted stale grounding action statusi `BLOCKED`, receipt statusi `BLOCKED`, `result.executed=false`, barcha postconditions `not_verified`; target-only miss `not_found` va ambiguous `ambiguous_target` avvalgidek `FAILED` bo'lib qoladi. Focused type precheck exhaustion `focus_lost` bilan `BLOCKED` va matn yuborilmaydi; password field/not_typeable `BLOCKED`. Plan hash retry davomida o'zgarmaydi | `tests/computer/test_engine.py`: `test_exhausted_stale_grounding_is_blocked_not_verified_and_bounded`, `test_reindexed_identity_is_never_clicked_and_retry_recovers`, `test_focus_precheck_exhaustion_is_blocked_without_typing`; `pytest_computer.txt` |
| Mavjud computer testlari 0 failed | PASS - `pytest tests/computer -q` -> **277 passed, 2 skipped, 2 warnings** (19.23 s); desktop tools (`test_desktop_intelligence.py`, `test_desktop_live.py`, `test_desktop_backend_scripts.py`) -> **236 passed, 2 warnings** (20.02 s); kengroq `pytest tests/tools -q` -> **1932 passed, 30 skipped, 2 warnings** (163.74 s) | `pytest_computer.txt`; `pytest_desktop_tools.txt`; `pytest_tools_regression.txt` |
| Required evidence to'liq | PASS - `test_diff.patch` (untracked baseline sababli pre/post content diff orqali rekonstruksiya qilingan, 26,684 bytes / 653 added lines), pytest loglari, `probe_fail_recover.py` + `isolated_probe.log` (`PROBE_OK`, simulated fixture), `retry_policy.md`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json` | Evidence papkasi `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/` |

## Gate notes

- **Simulated feature labeling:** isolated probe va barcha unit/engine testlari `FixtureDesktopBackend` (in-memory mocked interface, `simulated: true`) dan foydalanadi; real foydalanuvchi desktop oynalarida test qilinmagan va real screen capture/click dalili da'vo qilinmaydi.
- **Config preserved:** `C:/Users/i7/.openjarvis/config.toml` SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bytes) mission davomida o'zgartirilmadi; `qwen3.5:4b` CPU-only, `2b` default-off, `9b` explicit-only, Ollama `localhost:11434`, voice `bm_george`, wake `--no-keep-awake` invariantlari tegmadi.
- **Dependency gate:** `OJ-P4-M01` DONE.
- **Lint/compile:** `ruff check --ignore E501` touched 5 files -> `All checks passed!`; repo-wide E501 (jumladan `desktop.py` ichidagi PowerShell) pre-existing; `py_compile` touched 5 files rc 0.
- **Git:** destructive buyruqlar ishlatilmagan; porcelain 707 (339 modified, 368 untracked, 0 staged) o'zgarmadi.
