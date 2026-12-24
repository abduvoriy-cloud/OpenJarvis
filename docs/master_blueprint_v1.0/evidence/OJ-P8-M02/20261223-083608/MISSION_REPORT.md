# OJ-P8-M02 - Mission Report (Real-microphone acceptance, wake tuning & barge-in)

**Mission ID:** OJ-P8-M02 **Phase:** Phase 8 **Status:** DONE **Sana:** 2026-12-23

**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/`

## 1. Pre-flight va dependency

- Dependency gate: `OJ-P8-M01` DONE, `OJ-P9-M01` DONE (tracker).
- Oldingi mission: `OJ-P5-M02` DONE (91.00% weighted).
- Git HEAD `debe66644223943788c843e1c5341b3e421c9f10`, branch `main`; ishchi tree dirty (destructive git ishlatilmagan).
- Config `C:\Users\i7\.openjarvis\config.toml` bytes 1352, SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (o‘zgarmadi).
- Live wake listener (`wake-session.json`: session `efe493...`, pid 4900, state listening, runtime_state STANDBY, `keep_awake=false`, failures 0) **read-only kuzatildi; to‘xtatilmadi, mikrofon egallanmadi**.
- Real-mic acceptance gate: yangi fizik urinishlar faqat egasi ishtiroki bilan; agent ishtiroki taqiqlangan (`MISSION_18_PHYSICAL_ACCEPTANCE_PROTOCOL.md` ruhi).

## 2. Bajarilgan ishlar

1. **`speech/_wake_runtime.py`**: `ALLOWED_FIELDS` + `degraded`; initial `degraded=False`; `runtime_state_for_event("degraded") -> "DEGRADED"`; `_event_state_fields("degraded", ...)` → `state="degraded"`, `degraded=True`, mic closed, `last_error=_status_reason(message)`; `ready`/`listening_ready` flag’ni tozalaydi; `stopped`/`finish()` flag’ni saqlaydi (post-exit DEGRADED). Dead `existing_session` lint tuzatildi.
2. **`speech/_assistant_loop.py`**: ikkala `ListenerUnavailable` yo‘li (`prepare()` va `listen_until_detection()`) `failed`dan keyin `degraded` emit qiladi; `stats.failures` o‘zgarmaydi; disarming saqlanadi.
3. **`observability/status_registry.py::probe_wake`**: persisted `degraded` / `runtime_state=DEGRADED` / `state=degraded` → pid liveness’dan oldin `DEGRADED`, sabab `last_error`dan sanitizatsiya (printable, ≤120); `details.degraded` / `degraded_reason`; FAILED/READY/STANDBY mantiq o‘zgarmagan.
4. **`cli/wake_cmd.py`**: `wake status` `degraded` / `degraded_reason` (live yoki oxirgi stored record; sanitized); matnda `Degraded:` qatori.
5. **`speech/_wake_acceptance.py` (yangi)**: stdlib-only privacy-safe agregator — `DEFAULT_WAKE_THRESHOLD=0.5`, `CANDIDATE_THRESHOLDS`, `FALSE_WAKE_DEFINITION`, `load_wake_diagnostics`, `threshold_sensitivity`, `summarize_wake_diagnostics`; faqat numeric/enumerated maydonlar, session_id faqat count, matn qaytarmaydi.
6. **`tests/speech/test_wake_live.py` (yangi)**: 21 test — DEGRADED event/persist/probe/readiness/CLI, silent capture, stop-over-reply (session end + telemetry + interrupted-without-stop), keep-awake disabled, privacy-safe aggregate/load/empty, `_status_reason`.
7. **`docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md` (yangi)**: invariantlar, owner-run 10+ trial jadvali, false-wake proxy formulasi, threshold/confirm siyosati, barge-in/mic-busy/silent qadamlari, privacy, rollback, tarixiy vs yangi urinishlar farqi.
8. **Evidence**: `preflight.json`, `historical_diagnostics_summary.json`, `acceptance_trials_table.json`, `acceptance_table.md` (tarixiy 22 session, privacy-safe), `probe_wake_acceptance.py`, `probe_result.json`, `probe.log`, `pytest_targeted.txt`, `pytest_wake_regression.txt`, `ruff.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `manifest.json`.
9. **Docs**: blueprint, tracker, current state, agent operating protocol, changelog P8-M02 DONE / 95.00% / keyingi `OJ-P13-M01` NEXT; PDF render + validation + manifest fixed-point.

## 3. Acceptance natijasi

- Tarixiy real-mic: 22 session, 36 wake trial (score 0.522–0.996, 0 < 0.5), 104 turn; false-wake proxy 3 (**8.33%** wake trials, **2.88%** turns); `stop_classification` none 90 / stop 6 / exit 8; `wake_confirm` n=30 (median 3258 ms); `session_end` 15 (2 failures>0, jami 5).
- Threshold sezgirligi (tarixiy, default o‘zgarmadi): 0.55 → 4/36 miss, 0.60 → 6/36, 0.65 → 8/36, 0.70 → 12/36.
- Yangi simulated software acceptance: probe 11/11 `PROBE_OK`; DEGRADED, silent capture, stop-over-reply, keep-awake false, CLI degraded, privacy-safe aggregate PASS.
- **Yangi 2026-12-23 protokoli bo‘yicha 10+ owner-run real-mic trial NOT VERIFIED** (owner-consent gate); protocol tayyor.

## 4. Test va probe natijalari

| Tekshiruv | Buyruq | Natija |
|---|---|---|
| Targeted | `pytest tests/speech/test_wake_live.py -q` | **21 passed** (8.76 s) |
| Regression | `pytest tests/speech tests/observability tests/cli/test_wake_cmd.py -q` | **1425 passed, 1 skipped** (86.66 s) |
| Ruff | `ruff check --ignore E501 <6 touched files>` | **All checks passed!** |
| py_compile | 6 touched Python files | rc 0 |
| Probe | `python evidence/.../probe_wake_acceptance.py` | **PROBE_OK 11/11** (simulated hardware; real mic ochilmadi) |

## 5. Docs yangilanishi

- Blueprint: header progress/keyingi mission, §1.3, §1.4, §4.2 (P8 100%, 95.00%, DONE=27, NEXT=1), §12/§17.2-17.3/§18/§20.3-20.4/§22.8/FA-11, §13.20 P8-M02 DONE spec (implementation natijalari), 4.2/14.3-14.5/keyingi mission.
- `OPENJARVIS_MISSION_TRACKER.md`, `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`, `OPENJARVIS_MASTER_CHANGELOG.md`.
- PDF qayta render, validator `VALIDATION_OK`, manifest fixed-point.

## 6. Progress harakati

- `OJ-P8-M02` `NEXT` → `DONE`; P8 50% → 100% (weighted 4.00 → 8.00); jami **91.00% → 95.00%**.
- Status taqsimoti: DONE=27, NEXT=1 (`OJ-P13-M01`), PLANNED=1 (`OJ-P13-M02`), READY=0, BLOCKED=0.
- Keyingi dependency-ready mission: `OJ-P13-M01` (Final integration scenarios A-G).

## 7. Halol cheklovlar

- **Yangi owner-run 10+ real-mic urinishlari NOT VERIFIED:** agent mikrofonni ochmaydi/to‘xtatmaydi; tarixiy 22 session/36 wake/104 turn real-mikrofon dalili ishlatildi, yangi protokol jadvali egasi uchun tayyor.
- **False-wake proxy:** jim qolgan foydalanuvchi va haqiqiy false trigger farqlanmaydi; shuning uchun proxy.
- **Mic busy/barge-in real qurilmada emas:** simulated fake edges bilan tekshirildi; real akustik tasdiq egasi tomonidan protokol §4 bo‘yicha.
- **Tarixiy failures>0:** 2/15 session_end (jami 5) tarixiy; yangi DEGRADED yo‘li failures oshirmaydi.
- **No fail-before:** yangi testlar implementation bilan birga yozildi.
- **Live listener:** ishlab turgan sessiya to‘xtatilmadi; uning `keep_awake=false` snapshot’i dalil sifatida olindi.

## 8. Rollback

- Threshold/confirm va config o‘zgarmagan; rollback talab qilinmaydi.
- Kod rollback: `_wake_runtime.py` degraded maydonlari, `_assistant_loop.py` degraded emit, `status_registry.probe_wake` DEGRADED shoxi, `wake_cmd.py` degraded maydonlari va `_wake_acceptance.py` + testlarni olib tashlash; mavjud `failed`/`ERROR` va threshold `0.5` xulqi saqlanadi.
- Evidence papkasi untracked; kerak bo‘lsa o‘chiriladi; runtime config/home tegilmagan.
