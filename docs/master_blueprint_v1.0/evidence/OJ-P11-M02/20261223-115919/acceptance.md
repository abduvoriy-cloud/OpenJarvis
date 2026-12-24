# OJ-P11-M02 - Acceptance (Extensibility/plugin contract & MCP pilot)

**Sana:** 2026-12-23 · **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/`

**Scope:** plugin/MCP manifest contract, untrusted default adapter, schema validation, permission/approval va allowlist, timeout/crash isolation, loader/builder integratsiyasi va lokal stdio MCP pilote (simulated fixture). Production config/runtime policy, model routing, voice/wake invariantlari o'zgartirilmadi; credential o'qilmadi/chiqarilmadi; pilot tashqi tarmoqsiz va isolated temp `OPENJARVIS_HOME`'da ishladi.

| # | Acceptance criterion | Natija | Dalil |
|---:|---|---|---|
| 1 | Pilot MCP tool registry'da ko'rinadi (faqat manifest-declared) | PASS | `pilot_registry.json`: 4 tool (`pilot_crash`, `pilot_echo`, `pilot_note`, `pilot_slow`); server e'lon qilgan `pilot_undeclared` manifest tomonidan rad etildi (warning log); probe check `registry_declared_tools_only` PASS |
| 2 | Schema validation ishlaydi | PASS | `pilot_result.json`: noto'g'ri argument (`pilot_echo` bo'sh `text`) server chaqiruvidan oldin bloklandi -> `schema_validation_failed=True`, `failure_category=invalid_input`, `minLength` xatosi; `tests/mcp/test_plugin_contract.py` schema subset unit testlari (type/required/additionalProperties/enum/min-max/items/pattern, `$ref` rad) |
| 3 | Riskli chaqiruv approval talab qiladi | PASS | `pilot_result.json` + `approval_receipt_log.jsonl`: consequential `pilot_note` approval kanalisiz bloklandi (`blocked=True`, `refusal=confirmation_unavailable`), server-side marker fayl yozilmadi; interactive approve bilan bajarildi va receipt `status=used` + `confirmation_id` qaytdi; deny bilan bloklandi va marker yozilmadi; allowlisted read `pilot_echo` prompt'siz ishladi |
| 4 | Server crash/timeout agentni to'xtatmaydi | PASS | `pilot_result.json`: `pilot_crash` -> `success=False`, `mcp_error=True`, content `MCP tool error...`; `pilot_slow` (manifest timeout 1.0 s) -> `failure_category=timeout`; ikkalasidan keyin `pilot_echo` muvaffaqiyatli ishladi (same client) |
| 5 | Capability gate manifest permission bilan | PASS | `pilot_result.json`: `CapabilityPolicy(default_deny=True)` + `tool:invoke` grant bilan `pilot_note` (`file:write`) rad etildi; `file:write` grant qo'shilgach bajarildi; marker fayl 2 yozuv |
| 6 | Testlar 0 failed | PASS | Fail-before `pytest tests/mcp/test_plugin_contract.py` RC 2 (`ModuleNotFoundError: openjarvis.mcp.manifest`) -> targeted **45 passed**; regression **338 passed**; broad **2604 passed, 33 skipped, 5 deselected, 0 failed** (176.48 s, rc 0); ruff All checks passed; py_compile rc 0 |
| 7 | Manifest contract hujjatlangan | PASS | `docs/master_blueprint_v1.0/OPENJARVIS_PLUGIN_MCP_CONTRACT.md` (manifest maydonlari, risk/approval model, schema subset, loader/builder integratsiyasi, timeout/crash, pilot va halol cheklovlar); `src/openjarvis/mcp/manifest.py` |
| 8 | Config/runtime invariantlari saqlangan | PASS | `post-state.json`: config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bayt) preflight = post-state; pilot isolated temp `OPENJARVIS_HOME`; 4B CPU-only / 2B default-off / 9B explicit-only, `bm_george`, `--no-keep-awake` o'zgartirilmadi |
| 9 | Docs/tracker/progress va PDF yangilangan | PASS | Blueprint header/§1.3/§1.4/§4.2/§12/§13.1/§13.14/§13.26/§14.3–14.5/§17.2–17.3/§20.3/§22.8; P11 100% weighted 6.00, jami **87.50%**, DONE=25, NEXT=1 (`OJ-P5-M02`), PLANNED=3; tracker/state/protocol/changelog; PDF qayta render (73 sahifa) va validation PASS |

**Halol cheklovlar:**

- Pilot server — lokal stdio **simulyatsiya qilingan fixture** (`pilot_server.py`); `pilot_crash` va `pilot_slow` crash/timeout simulyatsiyasi. Real uchinchi-tomon MCP serverlari, tarmoq orqali Streamable HTTP serverlari va credential talab qiladigan serverlar **NOT VERIFIED**.
- Schema validation ataylab cheklangan JSON-schema subset: `anyOf`/`oneOf`/`allOf` manifestda saqlanadi va chuqurligi tekshiriladi, lekin argument validation'da qo'llanmaydi; `patternProperties`, `dependentRequired` va h.k. qamralmagan.
- `pilot_config.json` portativ placeholder (`"command": "python"`, `args` nisbiy) saqlaydi; probe ishga tushishda `sys.executable` va absolyut `pilot_server.py` yo'liga resolve qiladi.
- Manifest berilmagan eski MCP config'lar legacy loader xatti-harakatini saqlaydi, ammo adapter baribir untrusted (`is_local=False`, `requires_confirmation=True`) va timeout chegaralangan.
- Plugin marketplace, imzolangan third-party registry, bulutli MCP va approval chegaralarini bo'shashtirish scope'dan tashqarida (kiritilmagan).
