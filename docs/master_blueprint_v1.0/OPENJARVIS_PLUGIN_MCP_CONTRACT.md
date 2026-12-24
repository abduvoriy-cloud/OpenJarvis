# OPENJARVIS — PLUGIN / MCP CONTRACT (OJ-P11-M02)

**Sana:** 2026-12-23 · **Mission:** `OJ-P11-M02` — Extensibility/plugin contract & MCP pilot
**Kod:** `src/openjarvis/mcp/manifest.py`, `src/openjarvis/tools/mcp_adapter.py`, `src/openjarvis/mcp/loader.py`, `src/openjarvis/system/builder.py`
**Hujjat:** `docs/master_blueprint_v1.0/OPENJARVIS_PLUGIN_MCP_CONTRACT.md`
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/`

## 1. Maqsad va chegaralar

Bu contract OpenJarvis’ni tashqi MCP server/plugin tool’lari bilan **xavfsiz** kengaytirish qoidasini belgilaydi: manifest, tool schema, permission/approval, allowlist/timeout va failure isolation.

**Out of scope (ataylab yo‘q):** plugin marketplace, imzolangan third-party registry, bulutli MCP, approval chegaralarini bo‘shashtirish.

**Asosiy tamoyil:** MCP server va uning tool’lari **untrusted by default**.
- `MCPToolAdapter.is_local = False` — remote output prompt-injection scan’dan o‘tadi, outbound arguments boundary guard’dan o‘tadi.
- Manifest yo‘q bo‘lsa: `requires_confirmation=True`, timeout `[0.1, 600]` oralig‘ida chegaralanadi.
- Manifest bilan: faqat manifestda deklaratsiya qilingan tool’lar ro‘yxatga chiqadi; server e’lon qilgan undeclared tool log bilan rad etiladi.

## 2. Manifest contract (`manifest.json`)

Manifest — JSON object, maksimal **64 KB**, faqat quyidagi maydonlar (noma’lum maydon → `ManifestError`):

| Maydon | Tur | Majburiy | Qoida |
|---|---|---|---|
| `name` | string | ha | `^[a-z0-9][a-z0-9._-]{0,63}$` |
| `version` | string | ha | `MAJOR.MINOR.PATCH` (masalan `1.2.3`) |
| `description` | string | yo‘q | maksimal 500 belgi |
| `permissions` | list[string] | yo‘q | faqat ma’lum `Capability` nomlari (`tool:invoke`, `file:write`, ...) |
| `timeout_seconds` | number | yo‘q | `0.1 ≤ t ≤ 600`, default `30.0`; bool/str rad etiladi |
| `allow_read_only` | list[string] | yo‘q | faqat deklaratsiya qilingan `risk: "read"` tool nomlari |
| `tools` | list[object] | ha | bo‘sh emas, ≤ 256 ta, nomlar unikal |

Har bir tool deklaratsiyasi (`tools[i]`, noma’lum maydon → `ManifestError`):

| Maydon | Tur | Majburiy | Qoida |
|---|---|---|---|
| `name` | string | ha | yuqoridagi kabi nom qoidasi |
| `description` | string | yo‘q | maksimal 500 belgi |
| `risk` | `"read"` \| `"consequential"` | yo‘q | default **`consequential`** |
| `input_schema` | object (JSON schema subset) | yo‘q | default `{"type":"object","properties":{}}` |
| `required_capabilities` | list[string] | yo‘q | faqat ma’lum `Capability` nomlari |

Schema cheklovlari: `$ref` **rad etiladi**; chuqurlik `MAX_SCHEMA_DEPTH=8` dan oshsa rad etiladi; manifest fayli 64 KB dan katta bo‘lsa rad etiladi; `load_manifest(..., base_dir=...)` nisbiy yo‘lda `base_dir` tashqarisiga chiqishni rad etadi.

## 3. Approval / risk model

`PluginManifest.policy_for(name)` qaytaradi: `declared`, `risk`, `requires_confirmation`, `required_capabilities`, `timeout_seconds`, `input_schema`.

- Deklaratsiya qilinmagan tool: `declared=False`, `risk="consequential"`, `requires_confirmation=True` (provider uni baribir ro‘yxatga chiqarmaydi).
- `risk="consequential"` → har doim approval talab qiladi.
- `risk="read"` → approval’siz faqat `allow_read_only` ro‘yxatida bo‘lsagina ishlaydi; aks holda approval talab qiladi.
- Approval `ToolExecutor` confirmation broker’i orqali o‘tadi: non-interactive muhitda `blocked=True`, `refusal="confirmation_unavailable"`; rad etilsa `refusal="denied"`; tasdiqlansa `confirmation.status` `approved`/`used` va `confirmation_id` qaytadi.
- `required_capabilities = permissions ∪ tool.required_capabilities`; `canonical_tool_capabilities(MCPToolAdapter)` doim `tool:invoke` qo‘shadi. `CapabilityPolicy(default_deny=True)` bilan manifestdagi qo‘shimcha capability’lar (masalan `file:write`) alohida grant talab qiladi.

## 4. Argument schema validation

`validate_tool_arguments(schema, arguments)` server chaqirilishidan **oldin** ishlaydi. Qo‘llanadigan JSON schema subset:
`type` (`object/array/string/integer/number/boolean/null`, yoki ro‘yxat), `properties`, `required`, `additionalProperties`, `items`, `enum`, `minLength`/`maxLength`, `pattern`, `minimum`/`maximum`, `minItems`/`maxItems`.

- `additionalProperties: false` bo‘lsa (yoki ko‘rsatilmagan bo‘lsa) deklaratsiya qilinmagan property rad etiladi; `true` bo‘lsagina ruxsat.
- Xato bo‘lsa server umuman chaqirilmaydi: `ToolResult.success=False`, `metadata.schema_validation_failed=True`, `failure_category="invalid_input"`.

## 5. Loader / builder integratsiyasi

MCP server config’da `"manifest"` maydoni (inline object yoki `config_dir` ga nisbatan JSON fayl yo‘li) berilishi mumkin:

```json
{
  "servers": [
    {
      "name": "pilot-local",
      "transport": "stdio",
      "command": "python",
      "args": ["-X", "utf8", "pilot_server.py"],
      "manifest": "pilot_manifest.json"
    }
  ]
}
```

- `load_mcp_tools_from_config` va `SystemBuilder._discover_external_mcp` ikkalasi ham manifestni o‘qiydi.
- Manifest noto‘g‘ri bo‘lsa: warning log (`... invalid manifest ... skipping`), transport/client yaratilmaydi, server skip qilinadi, qolgan serverlar ishlashda davom etadi.
- Manifest bo‘lsa: `StdioTransport(response_timeout=timeout_seconds)` yoki `StreamableHTTPTransport(request_timeout=timeout_seconds)`; `MCPToolProvider(client, manifest=manifest, server_name=name)`.
- Manifest bo‘lmasa: legacy transport kwargs va `MCPToolProvider(client)` saqlanadi, lekin adapter default’lari baribir untrusted (`requires_confirmation=True`, `is_local=False`).

## 6. Timeout va crash izolyatsiyasi

Adapter `client.call_tool` xatolarini yutadi va failure `ToolResult` qaytaradi:
- Server tool’i xato tashlasa yoki transport uzilsa: `success=False`, content `MCP tool error: ...`, `metadata.mcp_error=True`, `failure_category="mcp_error"`.
- Timeout (`TimeoutError` yoki xabar/klass nomida timeout): `metadata.mcp_error=True`, `failure_category="timeout"`.
- Agent to‘xtamaydi; keyingi tool chaqiruvi (shu jumladan shu MCP client orqali) ishlashda davom etadi. In-flight transport so‘rovi tugagach client lock bo‘shaydi.

## 7. Lokal pilot (simulyatsiya qilingan fixture)

`evidence/OJ-P11-M02/20261223-115919/`:
- `pilot_manifest.json` — pilot manifest (`pilot-local` 1.0.0; `pilot_echo` read allowlisted; `pilot_note` consequential `file:write`; `pilot_slow` read non-allowlisted; `pilot_crash` consequential).
- `pilot_config.json` — secret’siz stdio config (`manifest: "pilot_manifest.json"`).
- `pilot_server.py` — lokal stdio MCP server fixture (`pilot_undeclared` ham e’lon qiladi — manifest uni rad etishi uchun).
- `probe_mcp_pilot.py` — izolyatsiya qilingan temp `OPENJARVIS_HOME` ichida real stdio subprocess’ni `load_mcp_tools_from_config` orqali ishga tushiradi.

Pilot **simulyatsiya qilingan plugin**: tarmoq yo‘q, credential yo‘q, production config o‘zgarmaydi. `pilot_crash`/`pilot_slow` crash/timeout simulyatsiyasi.

Probe natijasi: `PROBE_OK`, 10/10 check PASS (registry allowlist, untrusted metadata, schema validation, approval blok/tasdiq/rad, receipt `status=used`, crash isolation, timeout isolation, capability gate). Dalillar: `pilot_registry.json`, `approval_receipt_log.jsonl`, `pilot_result.json`, `probe_mcp_pilot.log`.

## 8. Tekshirish

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/mcp/test_plugin_contract.py -q
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/mcp tests/tools/test_mcp_adapter.py tests/security/test_capabilities.py -q
.\.venv\Scripts\python.exe -X utf8 docs\master_blueprint_v1.0\evidence\OJ-P11-M02\20261223-115919\probe_mcp_pilot.py
```

Natijalar (2026-12-23): targeted **45 passed**; regression **338 passed**; broad (`tests/mcp tests/tools tests/skills tests/server/test_mcp_tools_cache.py tests/sdk/test_builder_mcp_cleanup.py tests/security/test_capabilities.py`) **2604 passed, 33 skipped, 5 deselected, 0 failed** (176.48 s); probe **PROBE_OK**, 10/10 check.

## 9. Halol cheklovlar

- Bu contract marketplace, imzolangan registry yoki bulutli MCP’ni qamramaydi.
- Real uchinchi-tomon MCP serverlari, tarmoq orqali Streamable HTTP serverlari va credential talab qiladigan serverlar **NOT VERIFIED** (pilot lokal stdio fixture bilan tekshirildi).
- Schema validation — ataylab cheklangan JSON schema subset; `anyOf`/`oneOf`/`allOf` mazmuni manifestda saqlanadi va chuqurligi tekshiriladi, lekin argument validation’da qo‘llanmaydi.
- `schema` `properties`/`required` qo‘llab-quvvatlanadi; murakkab JSON schema semantikasi (patternProperties, dependentRequired va h.k.) qamralmagan.
