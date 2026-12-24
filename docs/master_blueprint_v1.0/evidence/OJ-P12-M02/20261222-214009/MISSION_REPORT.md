# Mission Report - OJ-P12-M02

**Mission ID:** `OJ-P12-M02`
**Title:** Reliability, flake recovery & full regression gate
**Phase:** Phase 12
**Status:** **DONE**
**Priority:** High
**Date/time:** 2026-12-22 21:40:09 local (evidence dir); final full rerun 2026-12-23 03:03-03:16 UTC
**Result:** **PASS**

## 1. Objective

To'liq pytest regression'ni barqaror yakunlash, xdist flaky'larni standalone va sabab bilan ajratish, test isolation va skip'larni tasniflash, service restart/recovery smoke'ni tekshirish, natijalarni log/JSON evidence sifatida saqlash va jami vaqtni qayd etish.

## 2. Pre-flight

- Repository: branch `main`, HEAD `debe666`; porcelain 705 (339 modified, 366 untracked, 0 staged; 1 ta untracked `docs/master_blueprint_v1.0/` papkasi).
- Dependencies: `OJ-P12-M01` (performance baseline/P95 gate) DONE, `OJ-P10-M02` (session store parity) DONE.
- Oldingi evidence: `OJ-P12-M01/20261222-211031/`, `OJ-P10-M02/20261222-201908/`.
- Tooling: Python 3.12.10 (`.venv`), pytest 9.2.0, xdist 3.8.0, 12 logical CPU, Node v26.13.1/npm 11.20.0, Playwright Chromium mavjud.
- Test fayllari: 926 `test_*.py`; `pyproject.toml` `addopts = "-m 'not live and not cloud and not hub'"`; `tests/conftest.py` import vaqtida temp `OPENJARVIS_HOME` yaratadi (`openjarvis-test-home-*`) va per-test qayta tiklaydi.
- Live before: API 8000 yopiq, GUI 5173 yopiq, Ollama 11434 ochiq (`/api/ps` `qwen3.5:4b`, `size_vram=0`, `context_length=16384`), wake PID 28932 `wake assist --no-keep-awake` ishlayapti; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bytes).
- RAM preflight ~93.8% used (12 worker `-n auto` uchun xavf qayd etildi, lekin run muvaffaqiyatli yakunlandi).

## 3. Findings va implementation

### 3.1 Deterministik regressiya: `--tools` fast-path'da yo'qolardi

Initial full run'da 2 ta barqaror yiqilish:

- `tests/integration/test_browser_intelligence_workflow.py::test_a_purchase_click_is_blocked_without_acting_or_verifying`
- `tests/integration/test_desktop_workflow.py::test_tell_me_whether_the_action_succeeded`

Ikkalasi `_receipts_by_tool(orch)` ichida `KeyError: 'receipts'` berdi. Debug plugin bilan tekshirilganda `orch` block `task_id` va tool step'lariga ega edi, lekin `tool_results: []`, ledger bo'sh va plan `source=heuristic` edi: `notes="direct chat fast-path: planner bypassed for a simple conversational request"`. Ya'ni `jarvis ask --tools browser_open,...,browser_click` yoki `--tools desktop_context,...,desktop_click` bilan aniq tool tanlangan bo'lsa ham, `_direct_chat_eligible()` goal matniga qarab (`"Buy now and tell me what happens."`, `"Tell me whether the action succeeded."`) fast-path'ni yoqib, plannerni va foydalanuvchi tanlagan tool ro'yxatini chetlab o'tgan. Natijada browser/desktop workflow umuman bajarilmagan.

Tuzatish (kichik, scope ichida):

- `src/openjarvis/cli/ask.py`: `_run_agent(..., explicit_tools=False)`; `explicit_tools=bool(tool_names)` faqat CLI `--tools` berilganda `True`; agent `__init__` `explicit_tools`ni qabul qilsa uzatiladi. Default CLI tool'lari (`calculator`, `think`, `file_read`, `web_search`) `--tools` berilmaganda fast-path'ni bloklamaydi.
- `src/openjarvis/agents/jarvis.py`: `JarvisAgent.__init__(..., explicit_tools=False)`; qiymat `IntelligencePipeline(..., explicit_tools=...)` ga uzatiladi.
- `src/openjarvis/intelligence/pipeline.py`: `IntelligencePipeline(..., explicit_tools=False)`; `_direct_chat_eligible(prepared, history, *, explicit_tools=False)` darhol `False` qaytaradi, agar caller tool'larni aniq tanlagan bo'lsa.
- `tests/orchestration/test_direct_chat_fast_path.py`: `test_explicit_tools_keep_the_model_planner` regressiya testi qo'shildi (explicit tools bilan model planner ishlaydi; oddiy chat fast-path testlari o'zgarishsiz).

### 3.2 Xdist flaky: desktop cursor readback

- `tests/tools/test_desktop_live.py::TestLivePointerReadback::test_cursor_position_and_same_point_move_verify` initial full run'da `state_read_back_matched: False` bilan FAIL, standalone'da PASS.
- Standalone 3 marta ketma-ket: 1 passed (4.23 s, 5.23 s, 4.48 s). Flake sababi: test real OS pointer joyini sample qilib, o'sha nuqtaga move qilib, keyin yana readback qiladi; xdist parallel yuk ostida boshqa jarayon yoki desktop sessiyasi pointer'ni orasida surishi mumkin. Verifier bunday holatda to'g'ri `NOT_VERIFIED` qaytaradi — bu source nuqson emas.
- Tuzatish: test sample+move+verify siklini ko'pi bilan 3 marta qaytaradi; barcha urinishlar `NOT_VERIFIED` bo'lsa FAIL. Coverage pasaymagan, `live` deb belgilanmagan; `tests/tools/test_desktop_live.py` 10/10 PASS (16.01 s).

## 4. Verification

### 4.1 Full regression

| Run | Buyruq | Natija |
|---|---|---|
| Collection | `pytest tests --collect-only -q` | rc 0; **15,613 collected, 40 deselected**, 0 collection error, 50.04 s |
| Initial full | `pytest tests -n auto -q --tb=short --junitxml=junit.xml` | rc 1; **15,396 passed, 3 failed, 218 skipped**, 1,014 warnings; 1035.00 s (driver 1041.81 s); junit tests_total 15,617, failures 3, errors 0 |
| Standalone initial failures | 3 test standalone | rc 1; 2 failed (`KeyError: 'receipts'`), 1 passed (desktop cursor) |
| Targeted regression after fix | `tests/orchestration/test_direct_chat_fast_path.py`, `tests/integration/test_browser_intelligence_workflow.py`, `tests/integration/test_desktop_workflow.py` | rc 0; **23 passed**, 22.22 s |
| Desktop live after fix | `tests/tools/test_desktop_live.py` | rc 0; **10 passed**, 16.01 s |
| Wake recovery | `tests/speech/test_recovery_mission7.py` | rc 0; **16 passed**, 1.73 s |
| Final full rerun | `pytest tests -n auto -q --tb=short --junitxml=junit-rerun.xml` | rc 0; **15,400 passed, 218 skipped, 0 failed, 0 error**, 1,014 warnings; 791.37 s = **13:11** (driver 801.15 s); junit tests_total 15,618, failures 0, errors 0 |

Eslatma: final rerun paytida server restarti tufayli oldingi urinish 37% da uzilgan; u qayta ishga tushirildi va yuqoridagi to'liq natija olindi. Qo'shilgan 1 ta regressiya testi sababli passed soni 15,396 + 2 tuzatilgan + 1 flaky tuzatilgan + 1 yangi test = 15,400.

### 4.2 Skip tasnifi (218)

To'liq reason ro'yxati `full-run-rerun.json` `skipped_reason_counts` da; guruhlangan tasnif `skip-classification.json` da:

- Windows/POSIX platform, symlink va fayl tizimi cheklovlari (**139**): `filesystem does not permit creating symlinks` 52, `POSIX quickstart` 27, `POSIX shell script` 9, `fake sysfs uses ':'...` 7, POSIX bash/sidecar/release 11, Windows installer 6, Windows chmod/DACL 5, Unix permission bits 3, host symlink 3+2, qolgan POSIX/macOS/Linux/procfs/resource-limit/bashing sabablari.
- Optional dependency o'rnatilmagan (**48**): `anthropic` 24, `cryptography` 7+1, `faiss` 3, `colbert` 3, `polars` 2, `textual` 1, `apple_fm_sdk` 1, `torch` mavjudligi tufayli missing-torch yo'li 1, `pearl_mining` 1, `wasmtime` 1, `zeus-apple-silicon` 1, Rust BM25 PyO3 bindings 2.
- Credential yoki lokal config yo'qligi (**22**): Ollama `nomic-embed-text` kerak 9, `ATLASCLOUD_API_KEY` 4, `HERMES_AGENT_PATH/OPENCLAW_PATH` 3, `MINIMAX_API_KEY` 3, Gmail credentials 1, `knowledge.db` yo'q 2.
- Collector skipped (**4**).
- Kutilgan muhit/holat shartlari (**5**): live desktop E2E env flag 2, WebChat in-memory 1, kokoro installed health 1, `--basetemp` absence 1.

### 4.3 Recovery smoke

`p12m02_recovery.py` natijalari (`recovery-smoke.json`):

- API (`python -m openjarvis.cli serve`, `OPENJARVIS_HOME=C:\Users\i7\.openjarvis`):
  - cycle 1: ready 23.87 s, `/health` 200, `/v1/info` 200, `/v1/status` 200; stop -> 8000 yopildi.
  - cycle 2: ready 16.75 s, probe'lar 200; stop -> 8000 yopildi.
- GUI (`node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort`, proxy `http://127.0.0.1:8000`):
  - cycle 1: ready 2.13 s, `/` 200, `/health` proxy 200; Playwright title `OpenJarvis`, 0 console/page/failed request; stop -> 5173 yopildi.
  - cycle 2: ready 1.09 s, xuddi shu natija; stop -> 5173 yopildi.
- `/v1/status` (API-only): 200, overall `UNKNOWN` — `api`/`ollama`/`memory`/`vision` READY, `browser`/`wake` STANDBY, `gui` UNKNOWN (heartbeat yo'q); bu kutilgan honest holat.
- Wake: recovery smoke paytida live listener yo'q edi (`runtime_state=DISABLED`, `session_pid=null`, `wake_processes=[]`); `wake-session.json` oxirgi yangilanishi 21:45:24 lokal, `stop_commands=1` — listener oldin ovozli stop bilan tabiiy tugagan; mission wake jarayonini o'ldirmadi. Simulyatsiyalangan wake recovery testlari 16/16 PASS. Yakuniy full rerun paytida (08:11:11 lokal / 03:11:11 UTC) 2 ta `pythonw -m openjarvis.cli wake assist --no-keep-awake` jarayoni paydo bo'lgan (PID 26976 va child 4900); post-state ularni qayd etadi. Live read-only `wake status`: `enabled=true`, `armed=true`, `runtime_state=MODEL_READY`, `microphone_owned=true`, `keep_awake=false`. Live wake restart smoke mission tomonidan qilinmadi (real mikrofon ochish scope'idan tashqari; jarayonlar `--no-keep-awake` bilan ishlayapti).
- Ollama: recovery smoke paytida 11434 port ochiq, model ro'yxati bo'sh edi; final full rerun'dan keyin post-state: `qwen3.5:4b`, `size_vram=0`, `context_length=16384`, runner llamacpp — CPU-only invariant saqlangan.
- Config: SHA-256 preflight = recovery after = post-state = `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`; 1352 bytes.

### 4.4 Lint va compile

- `ruff check src/openjarvis/cli/ask.py src/openjarvis/agents/jarvis.py src/openjarvis/intelligence/pipeline.py tests/orchestration/test_direct_chat_fast_path.py tests/tools/test_desktop_live.py`: 12 finding (11 E501 + 1 I001), barchasi oldindan mavjud qatorlarda (ask.py 72/176/186/190/203/206/229/245/1442, jarvis.py 222, test_direct_chat_fast_path.py 105, test_desktop_live.py 247); yangi qo'shilgan qatorlarda xato yo'q.
- `py_compile` 5 ta o'zgargan Python fayl: rc 0.

## 5. Files changed by this mission

Source/tests:
- `src/openjarvis/cli/ask.py` — `explicit_tools` parametri va `--tools` flag uzatilishi.
- `src/openjarvis/agents/jarvis.py` — `explicit_tools` qabul qilinishi va pipeline'ga uzatilishi.
- `src/openjarvis/intelligence/pipeline.py` — `explicit_tools` gate va `_direct_chat_eligible(..., explicit_tools)`.
- `tests/orchestration/test_direct_chat_fast_path.py` — `test_explicit_tools_keep_the_model_planner` regressiya testi.
- `tests/tools/test_desktop_live.py` — desktop cursor testida bounded 3-marta retry.

Evidence:
- `docs/master_blueprint_v1.0/evidence/OJ-P12-M02/20261222-214009/`: `preflight.json`, `collect-only.txt`, `full-run.json`, `junit.xml`, `test-output-full.txt`, `test-output-standalone-rerun.txt`, `test-output-regression-fix.txt`, `test-output-desktop-cursor-run1..3.txt`, `test-output-desktop-live-after-fix.txt`, `test-output-wake-recovery.txt`, `recovery-smoke.json`, `api_cycle1/2_stdout/stderr.log`, `gui_cycle1/2_stdout/stderr.log`, `gui_cycle1.png`, `gui_cycle2.png`, `post-state.json`, `ruff.txt`, `full-run-rerun.json`, `junit-rerun.xml`, `test-output-full-rerun.txt`, `skip-classification.json`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `final_validation.json`, `bp_render_checks.json`.

Docs:
- `OPENJARVIS_MISSION_TRACKER.md`, `OPENJARVIS_CURRENT_STATE.md`, `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`, `OPENJARVIS_MASTER_CHANGELOG.md`, `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md`, `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.pdf`.

## 6. Runtime va rollback

- API/GUI recovery cycle'lardan keyin to'xtatildi (8000/5173 yopiq). Ollama post-state `qwen3.5:4b size_vram=0 context_length=16384` (CPU-only). Wake live listener recovery smoke paytida yo'q edi; final full rerun paytida 08:11:11 lokalda 2 ta `pythonw ... wake assist --no-keep-awake` jarayoni paydo bo'ldi va post-state'da qayd etildi (keep_awake=false). Config o'zgarmagan.
- Git: staged 0; porcelain 705 (339 modified, 366 untracked) o'zgarmagan; destructive Git buyruqlari ishlatilmadi.
- Rollback:
  - `ask.py` dagi `explicit_tools` uzatilishi, `jarvis.py` dagi kwarg va `pipeline.py` dagi gate'ni olib tashlash (fast-path avvalgi holatga qaytadi; lekin `--tools` regressioni qaytadi).
  - `test_direct_chat_fast_path.py` dagi yangi testni olib tashlash; `test_desktop_live.py` dagi retry loop'ni original bir urinishli testga qaytarish (flake qaytadi).
  - Evidence/doc o'zgarishlari uchun oldingi hujjat nusxalarini saqlash shart emas — hujjatlar git'da untracked docs papkasida; rollback uchun P12-M02 evidence papkasini o'chirish va tracker/progress yozuvlarini P12-M01 holatiga qaytarish yetarli.
