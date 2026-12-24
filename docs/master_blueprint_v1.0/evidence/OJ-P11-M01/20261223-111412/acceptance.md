# OJ-P11-M01 — Acceptance (Channels/connectors/MCP/skills inventory verification)

**Sana:** 2026-12-23 · **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/`

**Scope:** read-only inventarizatsiya. Credential ko‘rilmadi/chiqarilmadi; tashqi xizmatga yozilmadi; OAuth real bajarilmadi; yangi connector yozilmadi; production config/runtime policy o‘zgartirilmadi; source kodi o‘zgartirilmadi. Probe `DEFAULT_CONFIG_DIR` ni temp home’ga izolyatsiya qildi; real user DB’lari va `C:\Users\i7\.openjarvis\connectors` ochilmadi.

| # | Acceptance criterion | Natija | Dalil |
|---:|---|---|---|
| 1 | Integratsiyalar to‘liq ro‘yxati | PASS | `INVENTORY.md` §1–§5: channels 30 (`ChannelRegistry`), connectors 27 (`ConnectorRegistry`), MCP 6 modul, skills 20 bundled (`skills/data/*.toml`); `channels_inventory.json`, `connectors_inventory.json`, `mcp_inventory.json`, `skills_inventory.json`, `probe_summary.json` |
| 2 | Har biri uchun status va credential/dependency talabi | PASS | `INVENTORY.md` §2–§5: 30 kanal (27 credential env var talab qiladi, 3 tasi env’siz; barchasi `disconnected`), 27 connector auth turi bilan (local 8, filesystem 2, oauth 14, token 3), MCP env var yo‘q, 20 skill tool ro‘yxati bilan; faqat env var nomlari / fayl nomlari / boolean — secret qiymatlari yo‘q |
| 3 | Endpointlar ishlashi | PASS (in-process) | `endpoints.json`: `GET /v1/channels/status` 200 `{"status":"not_configured","adapters":[]}`; `/v1/channels` 200; `/v1/connectors` 200 (27); `/v1/connectors/{id}` 200 (27/27); `/v1/skills` 200 `{"skills":[]}`; `/v1/templates` va `/v1/tools` 200. `endpoints_agent_manager.json`: `agent_manager` bilan `/v1/templates` 4, `/v1/tools` 89, `/v1/skills` 200. **Live API `127.0.0.1:8000` (connection refused) — NOT VERIFIED**; real `create_app` factory + in-process `TestClient` bilan tekshirildi |
| 4 | Real credential talab qiladiganlar `NOT VERIFIED` deb aniq belgilangan | PASS | `INVENTORY.md` §2–§5, §9.6: 27 kanal, oauth/token connector’lar (19), 3 OAuth provider (`google`, `strava`, `spotify`, `has_credentials=false`), MCP server ulanishi, skills live execution — **NOT VERIFIED** (read-only scope; credential yo‘q, OAuth ishga tushirilmadi, sync bajarilmadi) |
| 5 | Test mavjudligi va mavjud channels/connectors testlari | PASS | `tests_inventory.json`: channels 35, connectors 47, mcp 11, skills 22 + 5 server-related fayl (115 test fayli). `pytest_packages.txt`: `.venv\Scripts\python.exe -X utf8 -m pytest tests/channels tests/connectors tests/mcp tests/skills -q -p no:cacheprovider` → RC 0; **1948 passed, 6 skipped, 10 deselected, 2 warnings in 163.23s**. Skipped/deselected (live/credential) — **NOT VERIFIED** |
| 6 | Xulosa jadvali docs’ga qo‘shilishi | PASS | `INVENTORY.md` (10 bo‘lim, jadval + gap findings); blueprint 4.2 qatori, TD-14, P11-M01/M02, progress va tracker/state/protocol/changelog yangilandi |
| 7 | Read-only constraint: source o‘zgarmagan, config o‘zgarmagan | PASS | `post-state.json`: git porcelain 708 (339 modified, 369 untracked, 0 staged) — preflight bilan bir xil; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bayt) o‘zgarmagan |
| 8 | Secret scan: evidence’da credential qiymati yo‘q | PASS | `INVENTORY.md` faqat env var nomlari / config fayl nomlari / `has_credentials` boolean’larini saqlaydi; `final_validation.json` secret scan PASS |

**Halol cheklovlar:**

- Live `127.0.0.1:8000` javob bermadi (connection refused) — endpointlar ilovaning real FastAPI factory’si orqali in-process tekshirildi; jonli `jarvis serve` nusxasi ushbu mission’da tekshirilmadi.
- `GET /v1/connectors`: 27 connector’dan 26 tasi `connected=false`; `hackernews` (local, credential talab qilmaydi) `connected=true`; hammasi `chunks=0`.
- Real credential bilan har qanday integratsiya ulanishi, OAuth oqimi, connector sync, MCP server ulanishi va skills live execution **NOT VERIFIED** (read-only scope).
- macOS-only `local` connector’lar (`apple_*`, `imessage`) Windows muhitida ishlamaydi.
- Channels fayl soni spec’dagi 37 dan 42 ga farq qiladi: 37 Python fayl + 5 Node bridge fayli (`whatsapp_baileys_bridge/`, `node_modules/` hisobga olinmagan).
- Gap findings `INVENTORY.md` §9 da halol qayd etildi: `/v1/skills` 20 bundled skill’ni ko‘rsatmaydi; `/v1/templates`+`/v1/tools` `agent_manager` bo‘lmasa SPA HTML 200 qaytaradi; hech bir integratsiya sozlanmagan.
