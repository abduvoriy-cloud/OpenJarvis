# OJ-P11-M02 - Mission Report (Extensibility/plugin contract & MCP pilot)

**Mission ID:** OJ-P11-M02 · **Phase:** Phase 11 · **Status:** DONE · **Sana:** 2026-12-23

**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/`

## 1. Pre-flight va dependency

- Dependencies: `OJ-P11-M01` DONE (`docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/`), `OJ-P9-M01` DONE.
- Oldingi mission: `OJ-P11-M01` DONE.
- Git preflight: branch `main`, HEAD `debe66644223943788c843e1c5341b3e421c9f10`, 708 porcelain entry (339 modified, 369 untracked, 0 staged); mission yakunida 712 (341 modified, 371 untracked, 0 staged): +2 modified (`mcp/loader.py`, `system/builder.py`, `tools/mcp_adapter.py` dan 2 tasi missionda o'zgardi), +2 untracked (`src/openjarvis/mcp/manifest.py`, `tests/mcp/test_plugin_contract.py`); destructive Git buyruqlari ishlatilmadi.
- Config SHA-256: `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bayt, o'zgarmagan); probe isolated temp `OPENJARVIS_HOME`'da ishladi; credential o'qilmadi/chiqarilmadi.

## 2. Bajarilgan ishlar

1. **Manifest contract:** yangi `src/openjarvis/mcp/manifest.py` — `PluginManifest`, `ToolDeclaration`, `ToolPolicy`, `ManifestError`, `load_manifest`, `parse_manifest`, `validate_tool_arguments`. Manifest JSON object, maksimal 64 KB, noma'lum maydon rad; `name`/`version`/`tools` majburiy; `timeout_seconds` 0.1–600 s (default 30.0); `permissions` faqat ma'lum `Capability`; `allow_read_only` faqat declared `read` tool; schema `$ref` rad, chuqurlik max 8; untrusted default `risk=consequential`, `requires_confirmation=True`; `load_manifest(..., base_dir=...)` nisbiy yo'lda base tashqarisiga chiqishni rad etadi.
2. **Untrusted adapter:** `src/openjarvis/tools/mcp_adapter.py` — `MCPToolAdapter.is_local = False`; spec metadata `untrusted=True`, `mcp_server`, `plugin`, `plugin_version`, `risk`; schema validation server chaqiruvidan oldin → `schema_validation_failed=True`, `failure_category=invalid_input`; `isError`/exception → `mcp_error=True`; timeout-ga o'xshash xatolar (`_is_timeout_error`) → `failure_category=timeout`; `MCPToolProvider(client, manifest=..., server_name=...)` undeclared tool'ni warning bilan rad etadi; legacy `MCPToolProvider(client)` ham untrusted default va bounded timeout bilan ishlaydi.
3. **Loader/builder integratsiyasi:** `src/openjarvis/mcp/loader.py` va `src/openjarvis/system/builder.py` config'dagi `manifest` maydonini (inline object yoki `config_dir` nisbiy JSON path) o'qiydi; invalid manifest warning bilan server skip qiladi (transport/client yaratilmaydi); manifest bo'lsa transport timeout kwargs (`StdioTransport(response_timeout=...)`, `StreamableHTTPTransport(request_timeout=...)`); manifest yo'q bo'lsa legacy xatti-harakat saqlanadi. `builder.py` dagi pre-existing import order ruff xatosi tuzatildi.
4. **Testlar:** yangi `tests/mcp/test_plugin_contract.py` — 45 test (manifest validatsiyasi, schema subset, untrusted metadata, allowlist/approval/deny, capability gate, crash/timeout isolation, loader va builder manifest integratsiyasi).
5. **Lokal pilot (simulated fixture):** `pilot_manifest.json`, `pilot_config.json`, `pilot_server.py` (real stdio JSON-RPC fixture; `pilot_undeclared` ham e'lon qiladi), `probe_mcp_pilot.py` (isolated temp `OPENJARVIS_HOME`, real stdio subprocess, marker fayl orqali server-side bajarilishni tasdiqlash, approval/receipt logi, crash/timeout isolation, capability gate).
6. **Contract hujjati:** `docs/master_blueprint_v1.0/OPENJARVIS_PLUGIN_MCP_CONTRACT.md`.

## 3. Acceptance natijasi

| # | Criterion | Natija |
|---:|---|---|
| 1 | Pilot MCP tool registry'da ko'rinadi (declared only) | PASS (4 tool; undeclared rad) |
| 2 | Schema validation ishlaydi | PASS (server call oldidan blok) |
| 3 | Riskli chaqiruv approval talab qiladi | PASS (block/approve/receipt/deny) |
| 4 | Server crash/timeout agentni to'xtatmaydi | PASS (keyingi call ishlaydi) |
| 5 | Manifest capabilities gate | PASS (`tool:invoke`, `file:write`) |
| 6 | Testlar 0 failed | PASS (45 targeted, 338 regression, 2604 broad, 0 failed) |
| 7 | Config preserved | PASS (SHA-256 o'zgarmagan) |

Batafsil: `acceptance.md`, `pilot_result.json` (`all_passed=true`, 10/10 check), `pilot_registry.json`, `approval_receipt_log.jsonl`.

## 4. Test va probe natijalari

- Fail-before `pytest tests/mcp/test_plugin_contract.py -q` → **RC 2**, `ModuleNotFoundError: No module named 'openjarvis.mcp.manifest'` (`pytest_before.txt`).
- Targeted: **45 passed** (2.23 s, `pytest_targeted.txt`).
- Regression (`tests/mcp`, `tests/sdk/test_builder_mcp_cleanup.py`, `tests/server/test_mcp_tools_cache.py`, `tests/tools/test_mcp_adapter.py`, `tests/security/test_capabilities.py`): **338 passed** (`pytest_regression.txt`).
- Broad (`tests/mcp tests/tools tests/skills tests/server/test_mcp_tools_cache.py tests/sdk/test_builder_mcp_cleanup.py tests/security/test_capabilities.py`): **2604 passed, 33 skipped, 5 deselected, 0 failed** (176.48 s, rc 0, `pytest_broad.txt`).
- Ruff (touched files) `All checks passed!`; py_compile rc 0.
- Real stdio pilot probe: **PROBE_OK**, 10/10 check (`pilot_result.json`, `probe_mcp_pilot.log`, `probe_run.txt`); simulated fixture izohi `pilot_result.json` da `simulated: true`.
- Probe davomida topilgan nuqson: `StdioTransport` timeout xatosi dastlab `mcp_error` deb tasniflangan edi; `_is_timeout_error` qo'shilib `failure_category=timeout` ga o'tkazildi va probe qayta ishga tushirilib tasdiqlandi.

## 5. Docs yangilanishi

- Blueprint: header keyingi mission `OJ-P5-M02`; §1.3 87.50% (85–90%), Phase 11 VERIFIED; §1.4; §4.2 Plugin/extensibility + Channels/connectors qatorlari; §12.1 P11 100% / 6.00, jami 87.50%; §12.2/§12.3; §13.1 P11-M02 DONE, P5-M02 NEXT; §13.14 P5-M02 NEXT; §13.26 P11-M02 DONE + verification/evidence; §14.3–14.5; §17.2 P11 100% / 6.00, jami 87.50%; §17.3 impact `87.50 + (7 × (100 − 50) / 100) = 91.00%`; §20.3; §22.8.
- Tracker: P11-M02 DONE, P5-M02 NEXT; P11 100.00% / 6.00; jami **87.50%**; DONE=25, NEXT=1, READY=0, PLANNED=3; board, Phase 5/11 ledger, §5.1–5.2.
- Current State: weighted 87.50%, keyingi mission `OJ-P5-M02`, oxirgi mission P11-M02, git baseline 712 (341/371/0), B-10 dan P11-M02 chiqarildi, B-12 yopildi, P11-M02 holati bo'limi, §12 qadamlar.
- Protocol: keyingi mission `OJ-P5-M02`, weighted 87.50%, §13 eslatmasi.
- Changelog: `## [1.0.0+OJ-P11-M02]` yozuvi qo'shildi.
- Contract: `OPENJARVIS_PLUGIN_MCP_CONTRACT.md`.
- PDF qayta render (73 sahifa) va validate qilindi (`bp_render_checks.json`, `final_validation.json`).

## 6. Progress harakati

- P11: 50% → 100% (weighted 3.00 → 6.00); jami weighted **84.50% → 87.50%**.
- DONE 24 → 25, NEXT 1 (`OJ-P11-M02` → `OJ-P5-M02`), READY 0, PLANNED 4 → 3.
- Keyingi dependency-ready mission: `OJ-P5-M02` (Vision latency & reliability hardening; `OJ-P5-M01`, `OJ-P12-M01` DONE).

## 7. Halol cheklovlar

- Pilot — lokal stdio **simulyatsiya qilingan fixture**; real third-party/cloud/credential MCP **NOT VERIFIED**.
- Schema validation cheklangan subset; `anyOf`/`oneOf`/`allOf` argument validation'da qo'llanmaydi (faqat manifestda chuqurlik tekshiriladi).
- Probe vaqtinchalik temp `OPENJARVIS_HOME` va temp state papkasini yaratdi; real `~/.openjarvis` va production config o'zgarmadi.

## 8. Rollback

- Pilot fayllarini (`evidence/OJ-P11-M02/.../pilot_*`, `probe_mcp_pilot.py`) o'chirish/o'chirib qo'yish; `src/openjarvis/mcp/manifest.py` va `tests/mcp/test_plugin_contract.py` ni olib tashlash; `tools/mcp_adapter.py`, `mcp/loader.py`, `system/builder.py` manifest o'zgarishlarini qaytarish (manifest bo'lmasa legacy loader yo'li saqlanadi). Asosiy tool ekotizimi va runtime policy o'zgarmaydi.
