# Mission Report - OJ-P2-M02

**Mission ID:** `OJ-P2-M02`
**Title:** Capability/permission matrix & tool contract tests
**Phase:** Phase 2
**Status:** **DONE**
**Priority:** High
**Date/time:** 2026-12-23 (evidence dir `20261223-083212`)
**Result:** **PASS**

## 1. Objective

Har bir advertised tool uchun capability, risk, approval talabi va JSON schema contract'ini yagona matritsada hujjatlashtirish va test bilan mustahkamlash; xavfli va read-only tool'larni aniq ajratish; unknown tool, invalid argument va approval bypass holatlarini tekshirish.

## 2. Pre-flight

- Repository: branch `main`, HEAD `debe666`; preflight porcelain 705 (339 modified, 366 untracked, 0 staged), yakunda 707 (339 modified, 368 untracked, 0 staged) — 2 ta yangi untracked fayl (`scripts/tool_contract_matrix.py`, `tests/tools/test_tool_contract_matrix.py`).
- Dependencies: `OJ-P2-M01` (tool registry parity & inventory reconciliation) DONE — dependency gate ochiq.
- Oldingi inventory: 91 advertised (61 tool = 59 direct + 2 aggregates, 30 channels), 81 registry tools, 30 channels, 90 canonical capability entries; 32 advertised nom canonical capability jadvalida yo'q edi (30 channels + `browser` + `desktop`).
- Config: `C:\Users\i7\.openjarvis\config.toml` mavjud (1352 bytes), SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748`, o'qildi/redacted, o'zgartirilmadi.
- Tooling: Python 3.12.10 (`.venv`), pytest; evidence `preflight.json` va `advertised-tools-before.json`.

## 3. Findings va implementation

### 3.1 Capability/risk modeli

- `src/openjarvis/security/capabilities.py`:
  - `READ_ONLY_CAPABILITIES = frozenset({"file:read", "memory:read", "network:fetch"})`;
  - `capability_values(...)` helper;
  - `tool_risk_level(...)`: tool confirmation talab qilsa yoki capability ro'yxatida read-only/unknown'dan tashqari element bo'lsa `consequential`; aks holda `read`;
  - `ADVERTISED_SURFACE_CAPABILITIES`: `browser` → `network:fetch`, `desktop` → `system:admin`, advertised channel adapterlar → `channel:send`;
  - barcha yangi helperlar `__all__` orqali eksport qilindi.
- `scripts/tool_inventory.py`: `tool_risk_level` dan foydalanadi va JSON/table chiqishida `approval_required` maydonini beradi (eski `confirmation` maydoni saqlangan); 3 ta oldindan mavjud uzun qator lint uchun formatlandi.
- Canonical capability jadvali va advertised surface o'rtasidagi farq endi matritsada aniq ko'rinadi (32 nom: 30 channel + browser + desktop).

### 3.2 Contract matrix generator

- Yangi `scripts/tool_contract_matrix.py`:
  - `build_tools_list()` + live registries (`TritonToolRegistry`/channel adapterlar) asosida 91 row;
  - direct tool'lar `ToolSpec` + canonical capability floor + structural JSON-schema validation (`type`, `properties`, `required`, nested object/array, property nomlari);
  - aggregate `browser`/`desktop` row'lari registered child tool'larni sanaydi, approval child'lardan meros qilinadi, schema `aggregate_no_tool_spec`;
  - 30 channel adapter `channel_adapter` row (`not_applicable_channel_adapter`);
  - `--json`, `--markdown`, `--output`, `--check`; `--check` matrixni birlashtirilgan doc bilan solishtiradi va nomuvofiqlikda rc 1 qaytaradi;
  - natija: `MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas`.
- Generatsiya qilingan hujjat: `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md`; `docs/user-guide/tools.md` ga "Capability, Risk & Contract Matrix" bo'limi qo'shildi.

### 3.3 Executor early-validation receipts

- `src/openjarvis/tools/_stubs.py`:
  - `ToolExecutor.execute` `operation_id` ni early validation'dan oldin yaratadi;
  - `_record_early_failure` orqali failed receipt yoziladi: noma'lum/bo'sh tool nomi (`failure_category="tool_unavailable"`) va invalid JSON yoki non-object arguments, boundary-guard scalar rewrite holati ham (`invalid_input`);
  - mavjud content/success xulqi va `tool_name=""`/`tool_name` semantikasi saqlangan.

### 3.4 Testlar

- Yangi `tests/tools/test_tool_contract_matrix.py`: matrix to'liqligi, partition (61/30, 59/2/30), canonical agreement, schema validity, doc byte-sync, CLI; unknown/blank tool, invalid JSON, non-object arguments, boundary-guard scalar rewrite, missing required arguments receipt'lari; approval bypass (callback yo'q, non-interactive, denied, raising callback, changed-argument preapproval, replay, capability denial confirmation'dan oldin, `enforce_confirmation=False` skipped record).
- `tests/tools/test_tool_inventory.py`: `test_inventory_risk_reflects_capability_reach_and_approval` qo'shildi (declared capability floor va approval/risk reflection).

## 4. Verification

| Check | Buyruq / artefakt | Natija |
|---|---|---|
| Matrix JSON | `python scripts/tool_contract_matrix.py --json` | rc 0; 91 rows; summary advertised 91 / dangerous 61 / read 30 / schema valid 59 / invalid 0 |
| Matrix doc sync | `python scripts/tool_contract_matrix.py --check` | rc 0; `MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas` |
| Inventory | `python scripts/tool_inventory.py --json` / `--check` | rc 0; 81 tools, no structural defects |
| Targeted tests | `pytest tests/tools/test_tool_contract_matrix.py tests/tools/test_tool_inventory.py tests/tools/test_stubs.py tests/security/test_capabilities.py tests/security/test_tool_confirmation.py tests/security/test_enforce_tool_confirmation.py tests/orchestration/test_permissions.py tests/core/test_execution_receipts.py -q` | rc 0; **308 passed, 2 warnings** (9.49 s) |
| Broader regression | `pytest tests/tools tests/security tests/orchestration/test_permissions.py tests/core/test_execution_receipts.py tests/agents/test_absent_tool_action.py -q` | rc 0; **3088 passed, 82 skipped, 15 warnings** (240.16 s; driver 244.30 s) |
| Lint | `ruff check` 6 o'zgargan fayl | `All checks passed!` |
| Compile | `py_compile` 6 o'zgargan fayl | rc 0 |

## 5. Files changed by this mission

- `src/openjarvis/security/capabilities.py` — read-only/risk helpers va advertised surface mapping.
- `src/openjarvis/tools/_stubs.py` — early-validation failed receipt'lar.
- `scripts/tool_inventory.py` — `tool_risk_level` va `approval_required`.
- `scripts/tool_contract_matrix.py` — yangi matrix generator/checker.
- `tests/tools/test_tool_contract_matrix.py` — yangi contract/approval testlari.
- `tests/tools/test_tool_inventory.py` — risk/approval testi.
- `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` — generatsiya qilingan matrix.
- `docs/user-guide/tools.md` — matrix bo'limi.
- `docs/master_blueprint_v1.0/` tracker/state/protocol/changelog/blueprint/PDF — status/progress yangilanishi.

## 6. Risks va cheklovlar

- Aggregate `browser`/`desktop` row'lari alohida ToolSpec egasi emas; approval child tool'lardan meros qilinadi va schema `aggregate_no_tool_spec`. Channel adapterlar `not_applicable_channel_adapter`.
- Matrix registry o'zgarganda eskirishi mumkin; `--check` va sync testi buni CI/local'da ushlaydi.
- Optional dependency/credential sababli ishlamaydigan tool'lar availability'si bu mission doirasida tekshirilmadi (TD-18 ochiq); live credential bilan test qilinmadi.

## 7. Rollback

- Yangi `scripts/tool_contract_matrix.py`, `tests/tools/test_tool_contract_matrix.py`, matrix hujjatini va docs bo'limini olib tashlash.
- `src/openjarvis/security/capabilities.py` dagi yangi helperlar va mappingni, `scripts/tool_inventory.py` dagi `approval_required`/risk o'zgarishini, `src/openjarvis/tools/_stubs.py` dagi early-failure receipt o'zgarishini qaytarish.
- Runtime policy, config va model routing o'zgartirilmagani uchun rollback xavfsiz; production config'ga tegilmagan.

## 8. Status harakati

- `OJ-P2-M02` NEXT → DONE (P2 50% → 100%, weighted 4.00 → 8.00; jami 73.00% → 77.00%).
- `OJ-P4-M02` READY → NEXT (P4 75% → 50%, weighted 6.00 → 4.00; jami **75.00%**).
- Status taqsimoti: DONE=20, NEXT=1, READY=3, PLANNED=5.
- Keyingi mission: `OJ-P4-M02` - Desktop UIA grounding, stale-ID recovery & retry policy (dependency `OJ-P4-M01` DONE).
