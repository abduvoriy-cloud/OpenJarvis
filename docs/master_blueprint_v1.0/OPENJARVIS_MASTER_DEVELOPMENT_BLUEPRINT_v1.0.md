# OPENJARVIS — MASTER DEVELOPMENT BLUEPRINT v1.0

**To‘liq mahsulot ishlab chiqish rejasi, texnik specification va mission execution guide**

| Maydon | Qiymat |
|---|---|
| Hujjat | OpenJarvis Master Development Blueprint v1.0 |
| Sana | 2026-12-23 |
| Til | O‘zbekcha (texnik atamalar inglizcha) |
| Faol repository | `C:\Users\i7\AppData\Local\OpenJarvis\src` |
| Git branch / HEAD | `main` / `debe666` |
| Hujjat holati | Audit asosida yaratilgan v1.0 baseline |
| Asosiy qoida | “I don’t just tell you what I can do. I prove what I’ve done.” |
| Keyingi implementation mission | **—** (barcha 29 mission DONE; `OJ-P13-M02` **DONE** — **RELEASE ACCEPTED**, egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS) |

> **Muhim chegora.** Ushbu hujjat audit va rejalashtirish hujjatidir. U source code, config, model routing, voice/wake sozlamalari, dependency yoki Windows settings’ni o‘zgartirmaydi. Har bir “VERIFIED” da’vo yonida kod, test yoki real runtime dalili ko‘rsatilgan; dalil yo‘q joyda status “NOT VERIFIED” yoki “PLANNED” deb belgilangan.

---

## Mundarija

1. Executive Summary
2. Product Vision
3. Product Requirements
4. Current Verified State
5. Hardware Constraints
6. Existing Repository Architecture
7. Target Architecture
8. Component Specifications
9. Interfaces and Data Flow
10. Security Architecture
11. Performance Architecture
12. Mission Roadmap
13. Detailed Mission Specifications
14. Mission Dependency Graph
15. Acceptance and Testing Framework
16. Agent Operating Protocol
17. Progress Calculation
18. Known Technical Debt
19. Risks and Recovery
20. Final Product Acceptance
21. Glossary
22. Appendix: Repository Map

---

# 1. Executive Summary

## 1.1 Maqsad

OpenJarvis — Windows noutbukda **local-first** ishlaydigan, modular va kengaytiriladigan shaxsiy AI ekotizimi. Uning vazifasi faqat chat javobi berish emas: foydalanuvchi topshirig‘ini tushunish, rejalashtirish, xavfsizlik/approval qatlamidan o‘tkazish, desktop yoki browser’da bajarish, natijani tekshirish va **receipt** bilan isbotlashdir.

Ushbu Master Blueprint v1.0 uchta savolga javob beradi:

1. **Bugun nima real ishlaydi?** — faol repository kodi, testlari va 2026-12-22 runtime dalillari asosida.
2. **Yakuniy mahsulot qanday bo‘lishi kerak?** — qatlamlar, interfeyslar, xavfsizlik, performance va acceptance mezonlari.
3. **0% dan 100% gacha qanday boriladi?** — phase’lar, mission’lar, dependency graph, gate’lar, progress formulasi va agent operating protocol.

## 1.2 Audit xulosasi

Faol repository auditida quyidagilar aniqlandi:

- **Kod bazasi mavjud va katta**: `src/openjarvis/` ichida 40 dan ortiq package, `tests/` ichida 932 ta test fayli mavjud (`OJ-P13-M02` preflight; audit paytida 922 edi). Asosiy package’lar: `agents`, `orchestration`, `intelligence`, `engine`, `memory`, `context`, `goals`, `tasks`, `ops`, `computer`, `vision`, `speech`, `security`, `server`, `sessions`, `system`, `workflow`, `traces`, `tools`, `learning`, `observability`, `channels`, `connectors`.
- **Blueprint’dagi asosiy subsystem’lar real kod bilan qoplangan**: Computer Engine (`computer/engine.py`, `safety.py`, `planner.py`), Vision (`vision/capture.py`, `ocr.py`, `service.py`), Voice (`speech/_wake_*.py`, `_voice_pipeline.py`, `faster_whisper.py`, `kokoro_tts.py`), Memory (`memory/store.py`, `recall.py`, `extract.py`), Goals/Tasks/Ops (`goals/`, `tasks/`, `ops/`), API/GUI (`server/routes.py`, `frontend/`).
- **Oldingi hisobotlardagi ziddiyat hal qilindi**: `src.zip` ichida Computer Engine, Vision va wake-word topilmagani eski arxiv bilan bog‘liq; faol repository’da bu modullar mavjud va test/runtime dalillari bilan tasdiqlangan. `src.zip` arxiv emas, faol `src/openjarvis/` manba hisoblanadi.
- **Kuchli tomon**: local Ollama `qwen3.5:4b` asosiy model, 91 ta tool `/v1/tools` orqali e’lon qilinadi, 28 ta tool live config’da yoqilgan, plan/approval/verification/receipt zanjiri mavjud, Playwright browser va real Windows desktop backend’i ishlaydi.
- **Asosiy kamchiliklar**: `/v1/sessions` nuqsoni `OJ-P10-M02` da tuzatildi (canonical `sessions/session.py` store, structured error, testlar); runtime-status publisher `OJ-P9-M02` da joriy etildi (yagona registry, stale TTL → `UNKNOWN`, doctor/GUI exposure); performance P95 baseline va regression gate `OJ-P12-M01` da yaratildi (`jarvis bench perf`, 6 scenario, 2 live run gate PASS; evidence `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/`); reliability, flake recovery va full regression gate `OJ-P12-M02` da yakunlandi (final rerun 15,400 passed / 218 skipped / 0 failed / 0 error; recovery smoke PASS; evidence `docs/master_blueprint_v1.0/evidence/OJ-P12-M02/20261222-214009/`); capability/permission matrix va tool contract tests `OJ-P2-M02` da yakunlandi (91 advertised tool: 61 consequential, 30 read; 59 direct schema valid; targeted 308 passed; broader 3088 passed / 82 skipped; evidence `docs/master_blueprint_v1.0/evidence/OJ-P2-M02/20261223-083212/`); desktop UIA grounding, stale-ID recovery va retry policy `OJ-P4-M02` da yakunlandi (bounded re-observe/retry, stale-ID aniqlash, fokus precheck; targeted 13 passed, computer 277 passed / 2 skipped, probe PROBE_OK; evidence `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/`); file/workspace automation safety hardening `OJ-P6-M02` da yakunlandi (atomic write, traversal/junction/ADS guard, approval plan-hash binding, failed read-back `not_verified`; fail-before 7 failed -> 11 passed / 1 skipped, targeted 191 passed / 53 skipped, computer 277 passed / 2 skipped, tools 1943 passed / 31 skipped, security 1085 passed / 52 skipped, probe `BLOCKED_SUCCESS_PROBE_OK` simulated; evidence `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/`); tool receipt, verification va synthesis consistency hardening `OJ-P7-M02` da yakunlandi (verification-claim qoidasi, coordinator caveat, research unknown citations, relevance `cited_unretrieved`, summary limitations, trace evidence bloki; fail-before 16 failed -> 19 passed, regression 159 passed, broad 618 passed, probe `PROBE_OK` simulated; evidence `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/`); channels/connectors/MCP/skills inventarizatsiyasi `OJ-P11-M01` da yakunlandi (read-only: 30 kanal, 27 connector, 6 MCP modul, 20 bundled skill; in-process endpointlar 200; suite 1948 passed / 6 skipped / 10 deselected; real credential integratsiyalar NOT VERIFIED; evidence `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/`); extensibility/plugin contract va MCP pilot `OJ-P11-M02` da yakunlandi (manifest contract, untrusted default, schema validation, approval/allowlist, crash/timeout isolation; targeted 45 passed, regression 338 passed, broad 2604 passed, 33 skipped, 5 deselected, 0 failed (176.48 s); probe `PROBE_OK` simulated 10/10 check; evidence `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/`); vision latency & reliability hardening `OJ-P5-M02` da yakunlandi (region crop, OCR confidence, OCR-first fallback, bounded timeout/retry, trace timings; targeted 39 passed, vision regression 136 passed, probe `PROBE_OK` 11/11 check - real capture/OCR + simulated model; VLM live QA NOT VERIFIED; evidence `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/`); real-microphone acceptance, wake tuning & barge-in `OJ-P8-M02` da yakunlandi (DEGRADED, silent capture, stop-over-reply, keep-awake false, privacy-safe `_wake_acceptance`; tarixiy owner-run 22 session / 36 wake trial / 104 turn, false-wake proxy 3 = 8.33%; targeted 21 passed, regression 1425 passed / 1 skipped, probe `PROBE_OK` 11/11 simulated; default threshold 0.5/confirm `"Yes?"` o'zgarmagan; 2026-12-23 owner written attestation + post-fix barge diagnostics 3/3 (owner accepted-risk note); evidence `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/`); final integration scenarios A–G `OJ-P13-M01` da yakunlandi (A–G 7/7 PASS, 65/65 check; targeted 141 passed / 1 deselected; warm SSE 5606.6 ms budget 20 000 ms ichida; restart 31.59 s; `/api/ps` `qwen3.5:4b size_vram=0`; post-state toza; **real-mic owner-run trials NOT VERIFIED**; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/`); final product acceptance & release sign-off `OJ-P13-M02` ham **DONE — RELEASE ACCEPTED** (barge-in fix + owner accepted-risk; egasi yozma ruxsati); browser extension bridge mavjud emas (Playwright ishlatiladi); chat/vision latency sezilarli (CPU-only model sharoitida); git working tree avvaldan juda dirty (audit baseline 698 porcelain entry); 2 ta eski EOF whitespace warning mavjud.

- **Release holati (`OJ-P13-M02` DONE — RELEASE ACCEPTED, 2026-12-23):** final product acceptance & release sign-off **DONE — RELEASE ACCEPTED** (egasi yozma release ruxsati; FA-12 owner accepted-risk note bilan PASS; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`): final checklist **20/20 PASS**, gate **6/6 PASS**, 0 open blocker; **FA-12 (Majburiy `Ha`) PASS (owner accepted-risk note)** — barge-in root cause tuzatildi (echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction, “to‘xta” matcher; `speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar), post-fix real-mic diagnostika sessiyasi `e8767a1b`: 3 wake, 3/3 barge `stop`/`whole`, failures=0; egasi yozma tasdig‘i avvalgi 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari bajarilganligini va barge 5/5 ishlaganini qayd etadi (post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi — halol accepted-risk; `real_mic_acceptance.json`); speech suite **1315 passed / 1 skipped** (rc 0); fresh full suite barge fix’dan keyin yashil — **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total; rc 0) — avvalgi 7 failure root-cause qilib tuzatildi (xdist registry reload class identity, browser session singleton, matrix fixture ordering, `approval_store` sqlite init lock; live HTTP test receipt expectations; capability matrix doc sync) va 7/7 former failing nodeid standalone rerun passed; `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props); `BLK-P13M02-01`, `BLK-P13M02-02` va `BLK-P13M02-03` **resolved**; 22-bo‘lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); routing invariantlari 10/10 true; rollback tayyor; tracker status DONE=29, BLOCKED=0, NEXT=0; weighted progress **100.00%**.

## 1.3 Hozirgi progress qisqacha

Weighted progress modeli (17-bo'limda formula berilgan) bo'yicha hozirgi aniq hisob **100.00%**, status taqsimoti DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0. Barcha 29 mission DONE; `OJ-P13-M02` final acceptance **RELEASE ACCEPTED** (egasi yozma ruxsati; final checklist 20/20 PASS, gate 6/6 PASS; FA-12 owner accepted-risk note bilan PASS; fresh full suite 0 failed / 15,650 passed / 219 skipped; speech suite 1315 passed / 1 skipped). Quyidagi jadvaldagi “Holat” ustuni imkoniyat yetukligini bildiradi; mission scoring va weighted foiz 17-bo‘limda alohida hisoblanadi.

| Phase | Nomi | Holat | Asosiy natija |
|---|---|---|---|
| Phase 0 | Source baseline and project control | PARTIAL | Audit va hujjatlar tayyor; git dirty baseline saqlangan |
| Phase 1 | Core architecture and orchestration | VERIFIED | Pipeline, coordinator, planner, direct-chat fast path ishlaydi |
| Phase 2 | Capability registry and tool contracts | VERIFIED | 91 tool e’lon qilinadi; 28 tool config’da yoqilgan; contract matritsasi `OJ-P2-M02` da yakunlandi (61 consequential / 30 read; 59 valid schemas) |
| Phase 3 | Memory and context engine | VERIFIED | Memory, context, goals, tasks, ops CLI probe’lari exit 0 |
| Phase 4 | Computer control engine | VERIFIED | Engine/safety/approval ishlaydi; UIA stale-ID recovery va bounded retry `OJ-P4-M02` da yakunlandi |
| Phase 5 | Vision and screen understanding | VERIFIED | 64 test, real capture/OCR/model dalillari; latency/reliability hardening `OJ-P5-M02` da yakunlandi (region crop, OCR confidence, OCR-first fallback, bounded timeout/retry, trace timings; targeted 39 passed, vision regression 136 passed; probe `PROBE_OK` 11/11 - real capture/OCR + simulated model; VLM live QA NOT VERIFIED; M6 129.75 s CPU-only chetlanish hujjatlashtirilgan) |
| Phase 6 | Browser, file, application automation | VERIFIED | Playwright live test 28 passed; browser suite 330 passed; file/workspace safety hardening `OJ-P6-M02` yakunlandi (atomic write, traversal/junction/ADS guard, approval plan-hash binding, failed read-back `not_verified`) |
| Phase 7 | Planning and multi-step execution | VERIFIED | Orchestration suite 479 passed; verified tool receipt; receipt/verification/synthesis consistency hardening `OJ-P7-M02` yakunlandi (verification-claim qoidasi, coordinator caveat, research unknown citations, summary limitations, trace evidence bloki) |
| Phase 8 | Voice and natural interaction | VERIFIED | To‘liq wake→STT→LLM→TTS→stop sikli live tasdiqlangan; `OJ-P8-M02` software qamrovi (DEGRADED, silent capture, stop-over-reply, keep-awake, privacy-safe aggregate; probe `PROBE_OK` 11/11 simulated) va tarixiy owner-run real-mic diagnostikasi (22 session, 36 wake trial, 104 turn; false-wake proxy 3 = 8.33%) mavjud; 2026-12-23 owner written attestation + post-fix barge diagnostics 3/3 (accepted-risk note: post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi) |
| Phase 9 | Security and trust boundaries | VERIFIED | Approval/plan-hash/auth/redaction va runtime status honesty (`OJ-P9-M02`) live tasdiqlangan; TD-13 hardening ochiq |
| Phase 10 | GUI and unified UX | VERIFIED | 7 route 0 xato; `/v1/sessions` canonical store bilan tuzatildi (`OJ-P10-M02`) |
| Phase 11 | Integrations and extensibility | VERIFIED | Channels/connectors/MCP/skills mavjud (30 kanal, 27 connector, 6 MCP modul, 20 bundled skill; `OJ-P11-M01` read-only inventari); plugin/MCP contract va lokal pilot `OJ-P11-M02` da yakunlandi (manifest, untrusted default, schema validation, approval/allowlist, timeout/crash isolation; targeted 45 passed, regression 338 passed, broad 2604 passed, 33 skipped, 5 deselected, 0 failed (176.48 s); probe `PROBE_OK` simulated, 10/10 check); hech bir integratsiya sozlanmagan; multi-device planned |
| Phase 12 | Performance, reliability and recovery | VERIFIED | `OJ-P12-M01` P95/performance gate (2 live run PASS) va `OJ-P12-M02` full regression + recovery gate (15,400 passed / 0 failed, recovery smoke PASS) yopildi |
| Phase 13 | Final integration and product acceptance | VERIFIED | A–G final integration scenarios `OJ-P13-M01` DONE (A–G 7/7 PASS, 65/65 check; targeted 141 passed / 1 deselected; warm SSE 5606.6 ms, restart 31.59 s, `/api/ps` `size_vram=0`; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/`); final product acceptance & release sign-off `OJ-P13-M02` **DONE — RELEASE ACCEPTED** (egasi yozma ruxsati; final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; FA-12 owner accepted-risk note bilan PASS — barge-in fix, post-fix real-mic diagnostics 3/3 + egasi 5/5 tasdig‘i; speech suite 1315 passed / 1 skipped; fresh full suite 0 failed / 15,650 passed / 219 skipped / 15,869 total; 22-bo‘lim traceability 22/22, BLOCKED 0; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`, `real_mic_acceptance.json`) |

## 1.4 Keyingi qadam

**Hozirda dependency-ready mission yo‘q: barcha 29 mission DONE; `OJ-P13-M02` DONE — RELEASE ACCEPTED (egasi yozma ruxsati; weighted progress 100.00%).**

`OJ-P13-M02` (Final product acceptance & release sign-off) yakunlandi va **DONE — RELEASE ACCEPTED** deb belgilandi (egasi yozma ruxsati): final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; barge-in root cause tuzatildi va post-fix real-mic diagnostics 3/3 `stop`/`whole` (`e8767a1b`), egasi 5/5 yozma tasdig‘i (FA-12 owner accepted-risk note: post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi); speech suite **1315 passed / 1 skipped**; fresh full suite **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0; avvalgi 7 failure root-cause qilib tuzatildi, Kokoro TTS pythonw stdio crash tuzatildi, 7/7 former failing nodeid standalone rerun passed); `BLK-P13M02-01`/`-02`/`-03` resolved; 22-bo‘lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED). `OJ-P13-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` (final checklist, blockers, final acceptance report, release notes, mission status snapshot, real_mic_acceptance.json, speech_pytest_run.json, 22-bo‘lim traceability, docs consistency, fresh full suite, doctor/status, post-state, manifest fixed-point). `OJ-P13-M01` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/` (DONE; A–G 7/7 PASS, 65/65 check — A 13/13 chat/voice synthetic, B 11/11 desktop simulated + file, C 7/7 real Chromium loopback fixture, D 9/9 memory/context, E 9/9 security/approval, F 8/8 GUI/API/CLI, G 8/8 recovery/performance/status; targeted 141 passed / 1 deselected; warm SSE 5606.6 ms budget ichida; restart 31.59 s; `/api/ps` `size_vram=0`; config SHA-256 `ebb76273...847748` o'zgarmagan; **real-mic owner-run trials NOT VERIFIED**); `OJ-P8-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/` (DONE; tarixiy 22 session / 36 wake trial / 104 turn; yangi 10+ owner-run real-mic trials NOT VERIFIED); `OJ-P5-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/`; `OJ-P11-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/`; `OJ-P11-M01` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/`. `OJ-P7-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/`. `OJ-P6-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/`. `OJ-P4-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/`. `OJ-P2-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P2-M02/20261223-083212/`. `OJ-P12-M01` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/`. `OJ-P9-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P9-M02/20261222-204047/`; `/v1/sessions` nuqsoni `OJ-P10-M02` da tuzatildi: evidence `docs/master_blueprint_v1.0/evidence/OJ-P10-M02/20261222-201908/`.

---

# 2. Product Vision

## 2.1 Yakuniy mahsulot ta’rifi

OpenJarvis — local-first, modular, extensible, intelligent personal AI ecosystem. U quyidagi 20 imkoniyatni berishi kerak:

1. Natural-language interaction (chat, voice, CLI, API).
2. Persistent memory (faktlar, epizodlar, projekt konteksti).
3. Context awareness (so‘rov va loyiha kontekstini yig‘ish).
4. Intelligent task planning (structured plan).
5. Multi-step task execution (dependency, parallel group, retry).
6. Windows computer control (UIA, keyboard, mouse, window, app).
7. Desktop and screen understanding (capture, OCR, lokal model).
8. Vision and OCR (rasm, ekran, element grounding).
9. Browser automation (Playwright Chromium, approval gate).
10. File and document management (allowlist, safe write, read-back).
11. Application integration (desktop backend, connectors, channels).
12. Voice interaction and wake-word (openWakeWord, faster-whisper, Kokoro).
13. Model routing and resource management (2B/4B/9B invariants, RAM/VRAM).
14. Goals and task management (goal → milestone → task → evidence).
15. Tool and capability registry (schemas, permissions, execution).
16. Approval and security system (plan hash, allowlist, risk policy).
17. Execution verification and receipts (verified/not_verified/failed).
18. GUI, CLI and API (React/Vite + FastAPI + Typer CLI).
19. Extensible plugin/capability architecture (MCP, skills, connectors).
20. Multi-device expansion architecture (SDK, gateway, remote nodes — planned).

Har bir imkoniyat real kod bilan yoki aniq “PLANNED/NOT IMPLEMENTED” statusi bilan belgilangan. Hujjatdagi hech bir reja “mavjud implementatsiya” deb ko‘rsatilmaydi.

## 2.2 Dizayn tamoyillari

| Tamoyil | Ma’nosi | Amaliy talab |
|---|---|---|
| Local-first | Inference va shaxsiy ish oqimlari foydalanuvchi kompyuterida | Ollama `localhost:11434`; cloud inference majburiy emas |
| Evidence-first | Ish “tayyor” deyishdan oldin natija tekshiriladi | Tool receipt, verification status, trace, acceptance log |
| Human approval | Xavfli yoki tashqi ta’sirli amallar oldidan tasdiq | Plan hash’ga bog‘langan approval; `AWAITING_APPROVAL` |
| Modular | Har bir qatlam mustaqil mas’uliyatga ega | Vision ekranni tushunadi, Computer Engine amalni bajaradi |
| Performance-aware | Model tanlovi VRAM/RAM/CPU chegarasiga mos | 4B CPU-only; 2B default-off; 9B explicit-only |
| Non-destructive | Foydalanuvchi fayllari, config va Git holati asossiz o‘zgarmaydi | Snapshot, backup, isolated test home, rollback |
| No false claims | Bajarilmagan amal bajarildi deb ko‘rsatilmaydi | `not_verified`, `UNKNOWN`, `BLOCKED`, `FAILED` halol ishlatiladi |

## 2.3 Tizim chegarasi

OpenJarvis operatsion tizim o‘rnini bosmaydi. U ruxsat berilgan ilovalar, allowlist, approval va verifikatsiya orqali ishlaydi. Noma’lum yoki noaniq holatda to‘xtash — xato emas, xavfsiz xulq. Quyidagilar hozircha mahsulotning rasmiy chegarasi:

- Multi-user tenant isolation va production-grade security sertifikati — Tier D ishi, hozirgi lokal single-user mahsulot doirasidan tashqarida.
- Browser extension bridge — repository’da mavjud emas; Playwright Chromium yagona tasdiqlangan browser backend.
- Bulut inference — ixtiyoriy interface mavjud, lekin asosiy ish oqimi unga bog‘lanmaydi.
- Real inson mikrofoni orqali wake-word acceptance — sintetik playback bilan live oqim tasdiqlangan, inson ovozi bilan yakuniy acceptance ochiq.

---

# 3. Product Requirements

## 3.1 Functional requirements

| ID | Talab | Acceptance mezoni | Hozirgi holat |
|---|---|---|---|
| FR-01 | Chat/voice/CLI/API orqali natural-language so‘rov | Har bir kanal real modelga ulanadi va javob qaytaradi | VERIFIED (API/CLI/GUI/voice oqimi) |
| FR-02 | Lokal model routing invariantlari | 4B CPU-only (`size_vram=0`), 2B default-off, 9B explicit-only | VERIFIED (config + `/api/ps`) |
| FR-03 | Persistent memory | Fakt saqlash/qidirish/kontekstga qo‘shish ishlaydi | VERIFIED |
| FR-04 | Context engine | So‘rovga tegishli loyiha konteksti yig‘iladi | VERIFIED |
| FR-05 | Goals/milestones/tasks/ops | CLI ro‘yxatlash va holat o‘qish deterministik | VERIFIED (read-only probe’lar) |
| FR-06 | Computer Engine planning/safety | Unknown primitive `BLOCKED`; riskli amal `AWAITING_APPROVAL` | VERIFIED |
| FR-07 | Desktop execution + verification | Amal bajariladi, post-action observation/receipt beriladi | VERIFIED (live Notepad dalili) |
| FR-08 | Vision/OCR | Screen capture, OCR, lokal model tahlili | VERIFIED (64 test + live) |
| FR-09 | Browser automation | Playwright navigate/read/click/type/fill/extract/screenshot/search + approval | VERIFIED (live 28 passed) |
| FR-10 | Multi-step orchestration | Plan, dependency, verification, synthesis, recovery | VERIFIED (479 orchestration tests) |
| FR-11 | Approval/security | Approval plan hash bilan bog‘lanadi; rad etilsa run bo‘lmaydi | VERIFIED |
| FR-12 | GUI/API/CLI | Health/chat/tools/GUI route'lar ishlaydi | VERIFIED; `/v1/sessions` ham P10-M02 da tuzatildi |
| FR-13 | Voice full loop | Wake → capture → STT → LLM → TTS → playback → stop | VERIFIED (sintetik live loop; `OJ-P8-M02` tarixiy real-mic + simulated DEGRADED/stop-over-reply; 2026-12-23 barge-in fix + post-fix real-mic diagnostics 3/3 + owner accepted-risk note) |
| FR-14 | Channels/connectors/MCP/skills | Tool va integratsiya registry orqali kengayadi | PARTIAL |
| FR-15 | Session API | `/v1/sessions` canonical store bilan ishlaydi | VERIFIED (`OJ-P10-M02`, canonical store, 404/structured 500, live probe) |
| FR-16 | Multi-device expansion | SDK/gateway orqali boshqa qurilma ulanishi | PLANNED |

## 3.2 Non-functional requirements

| ID | Talab | O‘lchov / mezon | Hozirgi holat |
|---|---|---|---|
| NFR-01 | Local-first inference | Asosiy chat/voice/vision Ollama orqali | VERIFIED |
| NFR-02 | Cold/warm start o‘lchanadi | Start, TTFT, median, P95, RAM/VRAM qayd etiladi | PARTIAL — boshlang‘ich o‘lchovlar bor, tizimli P95 yo‘q |
| NFR-03 | SQLite/state yaxlitligi | Transactional, backup/rollback mumkin | PARTIAL — testlar bor, keng audit ochiq |
| NFR-04 | Xavfsizlik | Approval, auth boundary, secret redaction, injection scan | VERIFIED asosiy; runtime status nuance PARTIAL |
| NFR-05 | Observability | Har komponent READY/STANDBY/DEGRADED/FAILED/UNKNOWN holatiga ega | VERIFIED — `OJ-P9-M02` yagona 7-komponent registry, heartbeat/stale TTL → `UNKNOWN`, doctor/GUI exposure; `OJ-P13-M02` read-only status `unverified` (status dir yo‘q) |
| NFR-06 | Regression barqarorligi | Full suite 0 failed, 0 collection error | VERIFIED — `OJ-P12-M02` final rerun 15,400 passed / 0 failed; `OJ-P13-M02` fresh full suite (barge fix’dan keyin) **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0; avvalgi 7 failure root-cause qilindi va tuzatildi, 7/7 fix nodeid rerun passed; speech suite 1315 passed / 1 skipped) |
| NFR-07 | Non-destructive | Test/user data/config saqlanadi | VERIFIED (isolated home, backup) |
| NFR-08 | Hujjatlar va kod mosligi | Har bir da’vo dalil bilan | Ushbu hujjat auditga asoslangan |

---

# 4. Current Verified State

## 4.1 Audit metodikasi

Audit 2026-12-22 da faol repository (`C:\Users\i7\AppData\Local\OpenJarvis\src`) va ishlab turgan lokal xizmatlar bo‘yicha bajarildi:

- Kod va fayl tuzilishi: `src/openjarvis/`, `frontend/`, `tests/`, `pyproject.toml`, `config.toml`.
- Git snapshot: branch `main`, HEAD `debe666`, 698 porcelain entry: 336 modified, 362 untracked, 0 staged (1 ta untracked `docs/master_blueprint_v1.0/` papkasi). Ushbu holat hujjat mission'idan oldin ham mavjud edi; hujjat mission'i source/config'ni o'zgartirmadi.
- Live xizmatlar: API `127.0.0.1:8000` (PID 27168), GUI/Vite `127.0.0.1:5173` (PID 22960), Ollama `127.0.0.1:11434` (PID 21076), wake listener (PID 18128, `--no-keep-awake`).
- Test dalillari: joriy auditda `tests/orchestration` 479 passed; fast-path testlari 5 passed; browser live 28 passed; browser suite 330 passed, 1 skipped; M4 targeted suite 1368 passed, 13 skipped; desktop/everyday integration 14 passed; oldingi full canonical suite 15,264 passed, 2 xdist flaky (standalone rerun’da passed), 218 skipped.
- Runtime dalillari: 2026-12-22 sessiyalaridagi API, GUI, Voice, Computer, Vision, browser va CLI probe natijalari.

> **Status semantikasi.** Quyidagi jadvalda “VERIFIED WORKING” — kod, test va real runtime dalili mavjud; “IMPLEMENTED — NOT FULLY VERIFIED” — kod bor, lekin runtime acceptance to‘liq emas; “PARTIALLY IMPLEMENTED” — asosiy oqim bor, chekka holat/recovery ochiq; “NOT IMPLEMENTED” — kod yo‘q; “BLOCKED” — tashqi dependency/owner qarori kerak; “NOT VERIFIED” — da’vo qilinmaydi.

## 4.2 Subsystem statuslari

| Subsystem | Status | Kod dalili (path / class) | Test dalili | Runtime dalili | Cheklovlar |
|---|---|---|---|---|---|
| Local model runtime (`qwen3.5:4b`) | VERIFIED WORKING | `engine/ollama.py`; `engine/offload.py`; `learning/routing/selection.py` | `tests/orchestration` 479 passed; engine testlari suite ichida | `/v1/info` model `qwen3.5:4b`, engine `ollama`; `/api/ps` `size_vram=0`, `context_length=16384` | CPU-only sekin; cold call 11.5 s, warm 0.215 s (M6 o‘lchovi) |
| Model routing invariantlari | VERIFIED WORKING | `core/config.py:646` `enable_fast_lane=False`; `engine/offload.py:52-57` (2B=25, 4B=0, 9B=20); `selection.py` `filter_fast_lane_candidates` | routing testlari (suite) | config default `qwen3.5:4b`; `/api/ps` faqat 4B yuklangan | 9B explicit-only; 2B default-off saqlanishi har release’da regression talab qiladi |
| Intelligence pipeline / understanding | VERIFIED WORKING | `intelligence/pipeline.py` `IntelligencePipeline`, `PreparedRequest`; `intelligence/understanding.py` `understand()` | `tests/orchestration/test_jarvis_pipeline.py` | live chat `understanding.intent=chat`; plan heuristic simple | Understanding evristik; noaniq so‘rovlarda clarification |
| Orchestrator / coordinator / planner | VERIFIED WORKING | `orchestration/coordinator.py` `OrchestrationCoordinator`; `planner.py` `TaskPlanner`, `Plan`, `PlanStep` | orchestration suite 479 passed | live calculator: plan source `model`, agent `native_react`, `verified_tools=1` | Murakkab ishlar 60–100 s (CPU); planner prompt ~1k token |
| Direct-chat fast path | VERIFIED WORKING | `pipeline.py` `_direct_chat_eligible`; `coordinator.py` `_direct_chat_agent`, `run(..., direct_chat=True)`; `planner.py` `Plan.single(... agent, kind, acceptance)`; `tests/orchestration/test_direct_chat_fast_path.py` | 5 passed; orchestration jami 479 passed | `Reply with only: ok`: plan source `heuristic`, agent `simple`, `plan_ms≈20.8 ms`; SSE 5.717 s, non-stream 26.074 s; oldin 19.4–34.7 s | Faqat qisqa chat; tool/vision/work so‘rovlari normal planner’da qoladi |
| Capability/tool registry | VERIFIED WORKING | `tools/` 75 fayl; `tools/_stubs.py` `ToolSpec`, `BaseTool`, `ToolExecutor`; `core/registry.py` | tool testlari suite ichida | `/v1/tools` 91 tool; config’da 28 tool yoqilgan | Ba’zi tool’lar optional dependency/credential talab qiladi |
| Memory | VERIFIED WORKING | `memory/store.py` `FactStore`, `LocalFactStore`; `recall.py`; `extractor.py`; `service.py`; `request_context.py` | memory suite (oldingi hisobotda 269+) | `memory stats` exit 0; config `memory.enabled=true`, backend `local`; live step memory `used=true` | Fact extraction sifati modelga bog‘liq; retention siyosati hujjatlashtirilishi kerak |
| Context / Goals / Tasks / Ops | VERIFIED WORKING | `context/engine.py`; `goals/service.py`; `tasks/service.py`; `ops/service.py` | tegishli suite testlari | `goals --json list`, `task list`, `ops status`, `context status` barchasi exit 0 | Goal/task avtomatik bajarilishi evidence talab qiladi; “PLANNED ≠ COMPLETE” |
| Computer Engine | VERIFIED WORKING | `computer/engine.py` `ComputerEngine`; `planner.py`; `safety.py`; `observer.py`; `store.py` | `tests/computer` 269 passed, 2 skipped (oldingi); M4 targeted 1368 passed, 13 skipped | read-only CLI `computer status/windows` exit 0; unknown primitive → `BLOCKED`; `file_write` → `AWAITING_APPROVAL`; Notepad E2E oldingi dalil | Interaktiv UI grounding ba’zan stale element ID bilan beqaror |
| Desktop UIA grounding/recovery | VERIFIED WORKING | `computer/observer.py` `DesktopObserver`, `resolve_window`, `ElementGroundingError`; `tools/desktop.py` | `OJ-P4-M02`: targeted 13 passed, computer 277 passed / 2 skipped, probe `PROBE_OK` | Notepad open/type/save/reopen/readback VERIFIED; probe2 click/type VERIFIED; stale-ID recovery/bounded retry/identity guard/fokus precheck; evidence `evidence/OJ-P4-M02/20261223-095831/` | Exhausted stale grounding `BLOCKED`/`not_verified`; Real desktop multi-step plan’lar simulyatsiya/isolated fixture bilan tekshiriladi |
| Vision / OCR | VERIFIED WORKING | `vision/capture.py` (`parse_region`, `capture_screen(region=...)`); `ocr.py` (`heuristic_ocr_confidence`, `ocr_confidence`); `service.py` (`VisionTimeoutError`, OCR-first, bounded retry, `timings`); `provider.py`; `tools/vision_tools.py`; `cli/vision_cmd.py` | `OJ-P5-M02`: targeted 39 passed, vision regression 136 passed, probe `PROBE_OK` 11/11 (real capture/OCR + simulated model) | 1920×1080 capture, OCR 72 qator (oldingi); region crop, OCR confidence (real 0.9, 15 qator), OCR-first model chaqiruvsiz, timeout aniq error, `--region/--ocr-first/--timeout`; trace timings | VLM live QA NOT VERIFIED (model yuklanmagan); M6 CPU-only 129.75 s chetlanish hujjatlashtirilgan; OCR sifati ekranga bog‘liq |
| Browser automation | VERIFIED WORKING | `tools/browser.py`; `browser_intelligence.py`; `browser_axtree.py`; `browser_safety.py` | `tests/tools/test_browser_live.py` + integration: 28 passed; browser suite 330 passed, 1 skipped | Real Chromium navigate/read/click/type/fill/extract/screenshot/search; M5 GUI 7 route 0 xato | Browser bridge/extension yo‘q; Playwright-only; browser click/type approval gate |
| File/workspace safety | VERIFIED WORKING | `tools/_safe_file_write.py`, `_workspace.py`, `_paths.py`; `computer/files.py`; `security/file_policy.py` | `OJ-P6-M02`: safety suite 11 passed / 1 skipped; targeted 191 passed / 53 skipped; computer 277 passed / 2 skipped; tools 1943 passed / 31 skipped; security 1085 passed / 52 skipped; approval plan-hash binding; probe `BLOCKED_SUCCESS_PROBE_OK` (simulated) | Atomic write original-preserve; traversal/junction/ADS blocked; `file_write` plan approval talab qiladi; allowlist testlari | Workspace boundary konfiguratsiyasiga bog‘liq |
| Voice: wake/STT/TTS loop | VERIFIED WORKING (synthetic live + historical real-mic + post-fix barge diagnostics) | `speech/_wake_listener.py`; `_wake_runtime.py`; `_voice_pipeline.py`; `_assistant_loop.py`; `faster_whisper.py`; `kokoro_tts.py`; `_wake_acceptance.py` | `OJ-P8-M02`: targeted 21 passed, regression 1425 passed / 1 skipped, probe `PROBE_OK` 11/11 (simulated); oldingi voice suite 1299 passed, 1 skipped | wake score 0.536; `wake_confirm` 7047 ms; STT “What is two plus two?” 5968.99 ms; reply 10828 ms; Kokoro `bm_george` 3563 ms; playback 3031 ms; total 21516 ms; stop command tanildi, `failures=0`, `STANDBY/listening`; tarixiy real-mic 22 session / 36 wake trial / 104 turn, false-wake proxy 3 = 8.33% wake / 2.88% turn; DEGRADED + stop-over-reply; 2026-12-23 barge-in fix + post-fix real-mic diagnostics 3/3 (`e8767a1b`) + egasi 5/5 yozma tasdig‘i (owner accepted-risk note: post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi; `real_mic_acceptance.json`) | Ambient nutqqa sezgirlik |
| Wake startup/service | VERIFIED WORKING | `speech/_wake_startup.py`, `_wake_supervisor.py`; `OpenJarvis Wake.vbs` | wake CLI probe’lari suite’da | startup VBS 2038 B, `wake assist --no-keep-awake`; PID 18128 ishlayapti; `keep_awake=false` | Startup fayl foydalanuvchi muhitida; ushbu mission’da o‘zgartirilmadi |
| Approval / plan integrity | VERIFIED WORKING | `security/confirmation.py`; `tools/approval_store.py`; `server/approval_routes.py`; `orchestration/permissions.py` | approval/security testlari suite’da | `/v1/approvals/pending` `{"actions":[],"count":0}`; isolated plan `AWAITING_APPROVAL`; approve/reject oqimi oldingi live’da VERIFIED | Risk tasnifi policy’ga bog‘liq; yangi tool qo‘shilganda test majburiy |
| Verification / receipts | VERIFIED WORKING | `core/verification.py`; `orchestration/consistency.py`; `orchestration/research.py`; `orchestration/relevance.py`; `traces/store.py`; `traces/collector.py`; `tools/_stubs.py` `ToolExecutor` | `OJ-P7-M02`: receipt/consistency suite 19 passed; regression 159 passed; `tests/orchestration tests/traces` 618 passed; probe `PROBE_OK` (simulated); doctor 40 tools can prove effect | M6 calculator: `tool_evidence=verified`, `verified_tools=1`; oldingi Notepad receipts VERIFIED; verification-claim caveat va trace `evidence` bloki `OJ-P7-M02` da qo‘shildi | Runtime status `OJ-P9-M02` registry bilan yopildi; `OJ-P13-M02` blocker recovery: 2 live HTTP execution testi early-failure receipt contract’ga moslashtirildi (test-only; `BLK-P13M02-02` resolved), fresh full suite 0 failed |
| API server | VERIFIED WORKING (core) | `server/app.py`; `server/routes.py`; `server/api_routes.py`; `server/auth_middleware.py` | `tests/server` + `tests/sessions` + `tests/cli/test_serve_channel_wiring.py`: 710 passed (P10-M02) | `/health` 200; `/v1/info` 200; `/v1/tools` 200 (91); `/v1/approvals/pending` 200; `/v1/sessions` 200 `{"sessions":[]}`; `/v1/sessions/{nonexistent}` 404 | SSE final javobni bitta chunk qilib yuboradi |
| Session API | VERIFIED WORKING | `server/api_routes.py` `list_sessions`/`create_session`/`get_session`/`delete_session`; canonical store `sessions/session.py` `SessionStore` (`get`/`delete`/`to_dict`) | `tests/server/test_api_routes.py`, `tests/sessions/test_session.py`: targeted 60 passed; canonical import static check | `GET /v1/sessions` 200 `{"sessions":[]}`; `GET /v1/sessions/nonexistent` 404 `{"detail":"Session not found"}`; backend xato structured 500; live probe oldin/keyin evidence `evidence/OJ-P10-M02/20261222-201908/` | GUI'da session tarixi hali alohida E2E smoke talab qiladi |
| GUI / Frontend | VERIFIED WORKING | `frontend/package.json` (React 19, Vite 8, TypeScript, Tailwind 4, React Router 8, Tauri); `frontend/src/App.tsx` routes; `Sidebar.tsx` | M5 Playwright route check | 7 route (`/`, `/dashboard`, `/data-sources`, `/agents`, `/logs`, `/settings`, `/get-started`) 0 console/page error, 0 HTTP≥400, 0 failed request; GUI 5173 HTTP 200 | Frontend dev server Vite; desktop Tauri build alohida tekshirilmagan |
| CLI | VERIFIED WORKING | `cli/` 69 fayl; `cli/__init__.py`; `cli/computer_cmd.py`, `vision_cmd.py`, `wake_cmd.py`, `goals_cmd.py`, `task_cmd.py`, `ops_cmd.py`, `memory_cmd.py` | 75/75 probe exit 0 (oldingi); doctor 75 checks | `python -m openjarvis.cli --help` command ro‘yxati ishlaydi; M4 read-only probe’lari exit 0 | Ba’zi command’lar flag qabul qilmaydi (masalan `tool list --json` emas, `--json` yo‘q) |
| Doctor / diagnostics | VERIFIED WORKING (0 FAIL, WARN ochiq) | `cli/doctor_cmd.py`; `observability/`; `server/...` | doctor exit 0; `OJ-P9-M02` fresh 81 check (22 ok / 56 warn / 3 info / 0 fail); `OJ-P13-M02` read-only doctor 81 check (16 ok / 62 warn / 3 info / 0 fail) | Status registry 7 komponent (`OJ-P9-M02`); `OJ-P13-M02` `status.json` `readonly=true`, `overall_status="unverified"` (status dir yo‘q — honest) | 62 WARN optional engine/konfiguratsiya va STANDBY komponentlar; “0 FAIL” “hammasi tayyor” degani emas |
| Channels / connectors / MCP / skills | PARTIALLY IMPLEMENTED | `channels/` 42 fayl (37 Python + 5 Node bridge); `connectors/` 41 fayl; `mcp/` 6 modul; `skills/` 38 fayl (20 bundled); `tools/channel_tools.py` | `OJ-P11-M01` read-only inventari: suite `tests/channels tests/connectors tests/mcp tests/skills` 1948 passed / 6 skipped / 10 deselected (163.23 s); oldingi suite’lar ichida ham qoplangan | In-process endpointlar 200: `/v1/channels/status`, `/v1/channels`, `/v1/connectors` (27), `/v1/connectors/{id}` 27/27, `/v1/skills`, `/v1/templates` (4, `agent_manager` bilan), `/v1/tools` (89, `agent_manager` bilan); 30 kanal, 27 connector, 6 MCP modul, 20 bundled skill | Hech bir credential-based integratsiya sozlanmagan (26 connector `connected=false`; `hackernews` local connector `connected=true`, `chunks=0`; `servers_configured=false`); 27 kanal va oauth/token connector’lar real credential talab qiladi — NOT VERIFIED; live API 8000 yopiq edi; `/v1/skills` 20 bundled skill’ni ko‘rsatmaydi; cloud/optional engine’lar unreachable |
| Plugin/extensibility | VERIFIED WORKING (contract + local pilot) | `core/registry.py`; `mcp/manifest.py` `PluginManifest`, `load_manifest`, `validate_tool_arguments`; `tools/mcp_adapter.py` `MCPToolAdapter(is_local=False)`, `MCPToolProvider(manifest=...)`; `mcp/loader.py`; `system/builder.py`; `skills/`; `recipes/`; `templates/` | `OJ-P11-M02`: contract suite 45 passed; regression 338 passed; broad 2604 passed, 33 skipped, 5 deselected, 0 failed (176.48 s); probe `PROBE_OK` (simulated local stdio fixture, 10/10 check); registry/tool testlari | `/v1/templates`, `/v1/skills`, MCP loader mavjud; manifest-declared tool only, untrusted default, schema validation, consequential approval, crash/timeout isolation; evidence `evidence/OJ-P11-M02/20261223-115919/` | Plugin signing/marketplace yo‘q; real third-party/cloud/credential MCP NOT VERIFIED; multi-device planned |
| Testing | VERIFIED WORKING (release gate yashil) | `tests/` **932** test fayl; `pyproject.toml` pytest config (default marker `not live and not cloud and not hub`) | M2–M6 targeted suites passed; `OJ-P12-M02` final rerun 15,400 passed / 218 skipped / 0 failed; `OJ-P13-M02` fresh full suite (barge fix’dan keyin) **15,869 total: 0 failed, 15,650 passed, 219 skipped, 0 error** (rc 0); speech suite **1315 passed / 1 skipped**; 7 former failing nodeid standalone rerun 7 passed / 0 failed; skip 219 tasniflangan (platform 140, optional dep 48, credential 22, env 5, collector 4) | `OJ-P13-M02` blocker recovery: registry reload class identity + browser singleton, matrix fixture ordering, `approval_store` sqlite init lock, live HTTP test receipt expectations, matrix doc qayta generatsiya — barchasi yopildi; `BLK-P13M02-01`/`-02`/`-03` resolved; release accepted | full suite ~14-15 daqiqa (xdist) |
| Observability / runtime state | VERIFIED WORKING | `telemetry/`; `observability/`; `server/routes.py` `/v1/telemetry/*`; `speech/_voice_telemetry.py`; `observability/status_registry.py` | suite testlari; `OJ-P9-M02` targeted 27 passed, regression 224 passed | `/v1/telemetry/stats`, `/v1/telemetry/energy` 200; voice diagnostics JSONL mavjud; `/v1/status` 7-komponent registry, stale TTL → `UNKNOWN`; `OJ-P13-M02` read-only `status.json` `unverified` (honest) | Status dir yo‘qligida `UNKNOWN`/`unverified`; P95 telemetry `OJ-P12-M01` da qayd etiladi |
| Multi-device / SDK | IMPLEMENTED — NOT FULLY VERIFIED | `sdk.py`; `a2a/`; `gateway` CLI; `channels/` | suite’da SDK testlari | SDK lazy export; remote node acceptance yo‘q | Multi-device expansion arxitekturasi PLANNED; xavfsizlik modeli qayta ko‘rilishi kerak |

## 4.3 Runtime xizmatlar holati (2026-12-22 audit payti)

| Xizmat | PID / port | Holat | Dalil |
|---|---|---|---|
| OpenJarvis API server | python 27524 (parent 26888), `127.0.0.1:8000` | RUNNING | `/health` 200 `{"status":"ok"}`; `/v1/info` 200 `{"model":"qwen3.5:4b","agent":"jarvis","engine":"ollama"}`; `OJ-P10-M02` dan keyin restart qilingan |
| Vite/GUI | node 22960 + gui python, `127.0.0.1:5173` | RUNNING | HTTP 200; M5 7 route tekshiruvi |
| Ollama | ollama 21076, `127.0.0.1:11434` | RUNNING | `/api/ps`: `qwen3.5:4b`, `size_vram=0`, `context_length=16384` |
| Wake listener | python 18128 (parent 28932) | RUNNING / STANDBY | `wake assist --no-keep-awake`; `wake-session.json`: `state=listening`, `runtime_state=STANDBY`, `microphone=open`, `failures=0`, `wakes=1`, `stop_commands=1`, `keep_awake=false` |
| OJ config | `C:\Users\i7\.openjarvis\config.toml` | ACTIVE | `[intelligence] default_model="qwen3.5:4b"`; `[speech] voice_id="bm_george"`, backend `faster-whisper`, model `small.en`; `[memory] enabled=true`; `[security] profile="personal"`; 28 enabled tools |

## 4.4 Hozirgi kuchli tomonlar

1. **Real desktop va browser action zanjiri**: plan → safety → approval → observation → action → verification → receipt.
2. **Evidence-first arxitektura**: verification resolver, receipt, audit log, trace store, doctor, telemetry.
3. **Local-first routing**: 4B CPU-only asosiy model, 2B/9B invariantlari kodda va config’da mustahkamlangan.
4. **Keng tool ekotizimi**: 91 tool e’lon qilinadi; 28 tasi live config’da yoqilgan; browser/desktop/vision tool’lari real backend bilan.
5. **Voice loop**: real wake listener, print/audio capture, STT, LLM, TTS `bm_george`, stop handling.
6. **GUI/API/CLI uch kanal**: 7 GUI route, 98 OpenAPI path, 69 CLI fayl.
7. **Test bazasi**: 932 test fayli; `OJ-P13-M02` fresh full suite 15,869 test (15,650 passed, 219 skipped, 0 failed); speech suite 1315 passed / 1 skipped; 479 orchestration test, 1368 targeted M4 test, 330 browser test.

## 4.5 Hozirgi kamchiliklar (qisqacha)

1. **Release holati (`OJ-P13-M02` DONE — RELEASE ACCEPTED):** final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; FA-12 (Majburiy `Ha`) PASS owner accepted-risk note bilan (barge-in fix + post-fix real-mic diagnostics 3/3 + egasi 5/5 tasdig‘i; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi). Fresh full suite barge fix’dan keyin yashil (0 failed / 15,650 passed / 219 skipped; speech suite 1315 passed / 1 skipped).
2. **Live HTTP execution receipt contract drift (resolved, `BLK-P13M02-02`):** `tests/integration/test_live_http_execution.py` 2 testi early-failure receipt contract’ga (`orchestration/summary.py` + `tools/_stubs.py` P2-M02 xulqi) moslashtirildi (test-only); 7 former failing nodeid standalone rerun 7/7 passed; fresh full suite 0 failed (15,650 passed / 219 skipped / 15,869 total; rc 0).
3. **Capability matrix doc sync (resolved, `BLK-P13M02-03`):** `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` `scripts/tool_contract_matrix.py --markdown` bilan qayta generatsiya qilindi (`vision_screen` 5→7 props); `test_generated_matrix_document_is_in_sync` passed.
4. **Real inson mikrofoni / tashqi integratsiyalar:** post-fix 10+ owner-run wake / silent-capture / mic-busy-DEGRADED trials alohida qayta o‘lchanmadi (owner written attestation + accepted-risk; `real_mic_acceptance.json`); VLM live QA `NOT VERIFIED`; credential-based integratsiyalar `NOT VERIFIED` (hech biri sozlanmagan); browser extension bridge yo‘q (Playwright-only).
5. **Latency:** CPU-only 4B bilan trivial chat non-stream ~26 s (cold), SSE ~5.7 s (warm); calculator/vision ishlari 60–130 s; P95 baseline `OJ-P12-M01` da o‘lchangan (`sse` run1 P95 budget’ning ~80% i), lekin CPU variansiga sezgir.
6. **Multi-device / Tauri:** multi-device expansion `PLANNED`; Tauri packaged desktop smoke alohida tekshirilmagan (`TD-15`).
7. **Git working tree dirty (718 porcelain entry: 343 modified, 375 untracked, 0 staged)** va eski EOF whitespace warning; bu mission’larda o‘zgartirilmadi.
8. **Ochiq medium qarzlar:** TD-05 (browser bridge), TD-07 (SSE single chunk), TD-13 (approval TTL/replay/audit retention), TD-18 (optional tool availability), TD-19 (docs consistency avtomatizatsiyasi P13-M02 da qo‘shildi, tarixiy hujjatlar uchun saqlanadi), TD-20 (`src.zip`).

---

# 5. Hardware Constraints

## 5.1 Tasdiqlangan qurilma konteksti

| Parametr | Audit qiymati | Izoh |
|---|---|---|
| Qurilma | MSI Thin 15 B12UCX | Noutbuk, Windows |
| CPU | 12th Gen Intel Core i5-12450H, 12 logical CPU | Llama.cpp CPU inference uchun asosiy resurs |
| RAM | 15.7 GB | 9B modelni to‘liq yuklash qiyin; 4B CPU aks qiladi |
| GPU | NVIDIA GeForce RTX 2050, 4 GB VRAM (+ Intel UHD) | 4B uchun GPU offload = 0 (o‘lchangan CPU tezroq) |
| Python | 3.12.10 | `.venv\Scripts\python.exe` |
| uv | 0.13.10 | Package workflow |
| Node.js | v26.13.1 | Frontend Vite build/dev |
| Ollama | `localhost:11434` | Lokal inference server |
| Repository | `C:\Users\i7\AppData\Local\OpenJarvis\src` | Faol working tree |
| Config | `C:\Users\i7\.openjarvis\config.toml` | Live sozlamalar |
| Startup | `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenJarvis Wake.vbs` | API check + wake `--no-keep-awake` |

## 5.2 Model routing invariantlari (o‘zgartirilmasligi shart)

| Model | Rol | Ruxsat etilgan ishlatilish | Kod/config dalili |
|---|---|---|---|
| `qwen3.5:4b` | Asosiy kundalik model | Default; CPU-only; `num_gpu=0` | config `intelligence.default_model`; `engine/offload.py` `{"qwen3.5:4b": 0}`; live `/api/ps` `size_vram=0` |
| `qwen3.5:2b` | Fast lane | Faqat `enable_fast_lane=true` yoki explicit force; default OFF | `core/config.py` `enable_fast_lane: bool = False`; `selection.py` `filter_fast_lane_candidates`; `tiered_policy.py` |
| `qwen3.5:9b` | Og‘ir model | Faqat explicit tanlov; avtomatik preload qilinmaydi | `selection.py` `allow_deep` default `False`; `cli/ask.py` deep tier explicit flag; `engine/offload.py` 9B=20 |

**Qo‘shimcha invariantlar**:

- Ollama local HTTP API (`localhost:11434`) ishlatiladi; yangi cloud inference dependency qo‘shilmaydi. Cloud engine interface ixtiyoriy, asosiy oqim unga bog‘lanmaydi.
- 4B modelni GPU’ga majburlamaslik: `engine/offload.py` va `ollama.py` orqali `num_gpu=0`; `/api/ps` `size_vram=0` bilan tasdiqlanadi.
- 9B model avtomatik yuklanmasligi: routing `allow_deep=True` faqat explicit escalation yoki capability-floor/timeout recovery’da; oddiy intelligence/API default yo‘lida bloklanadi.
- 2B fast-lane’ni default yoqmaslik: config `enable_fast_lane` yo‘q/`False`; regression testlar bilan saqlanadi.
- Performance qarori o‘zgarishi faqat o‘lchov va owner tasdig‘i bilan; hujjatdagi raqamlar taxmin emas, audit dalili.

## 5.3 Performance acceptance o‘lchovlari

Har release oldidan quyidagilar o‘lchanishi shart:

- Cold start: API/GUI/wake birinchi tayyor bo‘lish vaqti.
- Warm start: model allaqachon yuklangan holat.
- TTFT (time-to-first-token/content), total latency, median, P95.
- RAM/VRAM (`/api/ps`, Windows process working set).
- CPU/GPU utilization (throttling holati qayd etiladi).
- Concurrent workload: parallel 2 so‘rovda navbat/queue va xotira.

Hozirgi bazaviy o‘lchovlar (CPU-only, model warming sharoitiga bog‘liq):

| Scenario | O‘lchov | Izoh |
|---|---|---|
| Direct Ollama `Reply with only: ok` | cold 11.547 s, warm 0.215 s; prompt 17, eval 2 | M6 natijasi |
| API non-stream trivial (fast path) | 26.074 s; step 23.880 s; `plan_ms=20.656 ms` | Bitta `simple` chaqiruvi |
| API SSE trivial | 5.717 s total / 5.716 s first content | Warm holat; bitta chunk |
| API calculator tool | 99.068 s; prompt 9287 token; `verified_tools=1` | Planner + native_react; CPU prefill og‘ir |
| Voice turn (oldingi M2) | total 21.516 s (wake→STT→LLM→TTS→playback) | `bm_george`; `failures=0` |
| Vision screen model QA (oldingi) | ~129.75 s | CPU-only |
| Doctor | exit 0, 75 check | 19 ok, 53 warn, 3 info |

---

# 6. Existing Repository Architecture

## 6.1 Yuqori darajadagi tuzilma

```text
OpenJarvis/
├─ src/openjarvis/        Python backend: 40+ package
│  ├─ cli/                Typer CLI (69 fayl)
│  ├─ server/             FastAPI app va route'lar (98 OpenAPI path)
│  ├─ agents/             JarvisAgent, SimpleAgent, NativeReact, boshqa specialistlar
│  ├─ intelligence/       Understanding, pipeline, model catalog/health, benchmark
│  ├─ orchestration/      Coordinator, planner, model router, permissions, durable
│  ├─ engine/             Ollama va boshqa engine adapterlari, offload
│  ├─ tools/              91 tool registry, browser/desktop/vision/file/security
│  ├─ computer/           Computer Engine: planner, safety, observer, engine, files
│  ├─ vision/             Capture, OCR, provider, service, observations
│  ├─ speech/             Wake, capture, STT, TTS, pipeline, assistant loop
│  ├─ memory/             Fact store, recall, extractor, projects, request context
│  ├─ context/            Context engine, records, retrieval, projects
│  ├─ goals/ tasks/ ops/  Goal/task/ops lifecycle va evidence
│  ├─ security/           Approval, capabilities, scanner, taint, sandbox, audit
│  ├─ traces/             Trace store/collector/analyzer
│  ├─ telemetry/          Inference telemetry, energy, cost
│  ├─ learning/           Routing, tiered policy, spec search, optimization
│  ├─ workflow/           Workflow graph/engine/state
│  ├─ channels/           Telegram/Discord/Slack/... adapterlari
│  ├─ connectors/         Gmail/Obsidian/... connectorlar
│  ├─ sessions/           Session identity/store/compression
│  └─ system/             SystemBuilder, JarvisSystem, orchestrator
├─ frontend/              React 19 + Vite 8 + Tailwind 4 + Tauri desktop
├─ tests/                 932 test fayl (`OJ-P13-M02` preflight)
├─ docs/                  Arxitektura va design hujjatlari
├─ configs/               Default config/prompt/template
├─ deploy/ desktop/ rust/ Packaging va native qismlar
├─ uploads/               Blueprint PDF/extracted text
├─ JARVIS_*.md            Oldingi audit/mission hujjatlari (o‘zgartirilmadi)
└─ docs/master_blueprint_v1.0/  Ushbu yangi hujjatlar to‘plami
```

## 6.2 Package xaritasi (kod hajmi va vazifasi)

| Package | Fayl / satr (taxminiy) | Asosiy vazifa | Muhim entry point |
|---|---|---|---|
| `agents` | 57 / 22,939 | Agent registry, Jarvis pipeline, ReAct, specialistlar | `agents/jarvis.py` `JarvisAgent`; `agents/simple.py` `SimpleAgent`; `agents/native_react.py` |
| `cli` | 69 / 25,705 | Barcha CLI command’lar | `cli/__init__.py`; `cli/serve.py`; `cli/gui_cmd.py`; `cli/computer_cmd.py` |
| `tools` | 75 / 29,196 | Tool schemas, execution, safety, browser/desktop/vision/file | `tools/_stubs.py` `ToolExecutor`; `tools/browser.py`; `tools/desktop.py` |
| `orchestration` | 15 / 10,974 | Plan, coordinate, route, verify, synthesize, durable checkpoint | `orchestration/coordinator.py`; `planner.py`; `router.py` |
| `intelligence` | 6 / 3,816 | Understanding, pipeline, model health/catalog | `intelligence/pipeline.py`; `understanding.py` |
| `engine` | 19 / 5,588 | Ollama/cloud/local engine adapterlari, offload | `engine/ollama.py`; `offload.py`; `_discovery.py` |
| `computer` | 11 / 9,042 | Windows desktop planning, safety, execution, receipts | `computer/engine.py`; `safety.py`; `observer.py` |
| `vision` | 7 / 2,337 | Capture, OCR, local vision provider, observations | `vision/capture.py`; `ocr.py`; `service.py` |
| `speech` | 36 / 12,689 | Wake, audio, STT, TTS, conversation, diagnostics | `speech/_wake_runtime.py`; `_voice_pipeline.py`; `kokoro_tts.py` |
| `memory` | 9 / 3,493 | Fact store, retrieval, extraction, request memory | `memory/store.py`; `recall.py`; `service.py` |
| `context` | 6 / 3,778 | Structured personal context, retrieval, projects | `context/engine.py`; `retrieval.py` |
| `goals` | 8 / 6,623 | Goal/milestone/progress/review | `goals/service.py` |
| `tasks` | 5 / 2,732 | Task plan/risk/store/service | `tasks/service.py`; `planner.py` |
| `ops` | 5 / 2,928 | Operations center, monitor, briefing, schedule | `ops/service.py`; `monitor.py` |
| `security` | 25 / 7,529 | Capabilities, approval, scanner, taint, sandbox, auth | `security/confirmation.py`; `capabilities.py`; `guardrails.py` |
| `server` | 28 / 11,542 | FastAPI, routes, auth, websocket, streaming | `server/app.py`; `routes.py`; `api_routes.py` |
| `sessions` | 3 / 537 | Session identity/store/compression | `sessions/session.py` `SessionStore` |
| `traces` | 4 / 1,652 | Trace persistence/analysis | `traces/store.py`; `collector.py` |
| `observability` | 9 / 4,622 | Runtime observability, diagnostics | `observability/` |
| `telemetry` | 19 / 3,703 | Inference/energy/cost metrics | `telemetry/aggregator.py` |
| `learning` | 83 / 12,726 | Routing policy, spec search, optimization | `learning/routing/selection.py`; `tiered_policy.py` |
| `channels` | 37 / 7,256 | Messaging channel adapterlari | `channels/`; `server/channel_bridge.py` |
| `connectors` | 41 / 11,640 | Data source connector’lari | `connectors/` |
| `mcp` / `skills` | 6 / 18 | MCP loader va skill registry | `mcp/loader.py`; `skills/` |
| `workflow` | 7 / 2,323 | Workflow graph/engine/state | `workflow/engine.py`; `state.py` |
| `system` | 7 / 1,907 | System builder/runtime orchestration | `system/builder.py`; `core.py` |
| `evals` | 147 / 32,182 | Eval/benchmark framework | `evals/` |
| `cli` boshqa | — | Deploy/doctor/config/status/health etc. | `cli/doctor_cmd.py`; `serve.py` |

## 6.3 Existing service va startup oqimi

1. Windows login’da `OpenJarvis Wake.vbs` ishga tushadi.
2. VBS avval `http://127.0.0.1:8000/health` tekshiradi; javob bo‘lmasa `pythonw -m openjarvis.cli serve` ishga tushiradi.
3. VBS har doim `pythonw -m openjarvis.cli wake assist --no-keep-awake` ishga tushiradi.
4. Wake runtime audio komponentlarni tayyorlaydi, mikrofonni bitta owner sifatida egallaydi, `STANDBY` holatida kutadi.
5. API server FastAPI orqali `/health`, `/v1/*`, SSE chat, approvals, memory, speech endpointlarini beradi; Vite frontend `5173` portda GUI’ni beradi.
6. Ollama alohida local service sifatida `11434` portda ishlaydi; OpenJarvis unga `localhost:11434` orqali murojaat qiladi.

## 6.4 Existing API/GUI/CLI xaritasi

- **API**: 98 OpenAPI path. Asosiy guruhlar: chat/completions, models, info, health, agents, tools, approvals, memory, traces, telemetry, skills, sessions, budget, speech, feedback, optimize, managed-agents, templates, connectors, channels, webhooks, dashboard/comparison.
- **GUI routes**: `/` (Chat), `/dashboard`, `/data-sources`, `/agents`, `/logs`, `/settings`, `/get-started`.
- **CLI commands**: `ask`, `chat`, `serve`, `gui`, `doctor`, `health`, `status`, `start/stop/restart`, `computer`, `vision`, `wake`, `memory`, `goals`, `task`, `ops`, `context`, `model`, `registry`, `tool`, `workflow`, `agents`, `operators`, `channels`, `channel`, `connect`, `scheduler`, `reminder`, `bench`, `eval`, `feedback`, `telemetry`, `scan`, `vault`, `auth`, `config`, `init`, `quickstart`, `digest`, `research`, `deep-research-setup`, `compose`, `gateway`, `host`, `tunnel`, `self-update`, `mine`, `pearl`, `skill`, `progress`, `focus`, `optimize`, `diagnostics`, `reliability-history`, `reliability-status`, `workspace`, `add`.
- **Frontend stack**: `openjarvis-chat` 1.0.1; React 19.3, React Router 8.5, Vite 8.3, TypeScript 7.0, Tailwind CSS 4.3, Tauri 2.12, Vitest 5.1.

## 6.5 Existing test xaritasi

- `tests/` 932 ta `test_*.py` fayl (`OJ-P13-M02` preflight).
- Default pytest marker: `not live and not cloud and not hub` (`pyproject.toml`), ya’ni real engine/cloud/hub testlari opt-in.
- Kuchli qamrov: `tests/orchestration` (planner/coordinator/pipeline/durable/permissions/tool claims), `tests/computer` (planner/safety/CLI/engine/live E2E), `tests/vision`, `tests/speech`, `tests/server`, `tests/tools` (browser live), `tests/integration` (desktop, research, browser workflow), `tests/memory`.
- Test izolyatsiyasi: `tests/conftest.py` vaqtinchalik `OPENJARVIS_HOME` yaratadi, registry’larni tozalaydi; live testlar alohida marker bilan.
- Oldingi acceptance’da `pytest tests/ -n auto` 15,264 passed, 2 failed (xdist’da order/worker isolation flaky; standalone’da passed), 218 skipped; bu hujjat mission’ida qayta full run qilinmadi.

## 6.6 Ziddiyatlarning hal qilinishi

| Oldingi da’vo / ziddiyat | Audit xulosasi |
|---|---|
| “`src.zip` ichida Computer Engine, Vision va wake-word yo‘q” | `src.zip` eski arxiv; faol repo’da `src/openjarvis/computer/` (11 fayl), `vision/` (7 fayl), `speech/_wake_*.py` mavjud va test/runtime dalillari bor. `src.zip` source-of-truth emas. |
| “Voice live wake NOT VERIFIED” (blueprint 2026-12-22 acceptance) | 2026-12-22 keyingi nazoratli sessiyada real wake listener + playback bilan to‘liq sikl tasdiqlandi (score 0.536, STT/LLM/TTS/stop). Inson mikrofoni bilan mustaqil acceptance hali ochiq. |
| “Browser bridge disconnected” | Repo’da extension bridge yo‘q; Playwright Chromium real backend va live testlari mavjud. Bu mahsulot chegarasi, yashirin nuqson emas. |
| “Full regression 15,266 passed, 0 failed” | Oldingi hisobotda 15,264 passed, 2 xdist flaky, 218 skipped; flaky testlar standalone’da passed. Aniq raqam manba hisobotdan olinadi, yaxlitlanmaydi. |
| “Doctor hammasi yashil” | Doctor 75 check: 0 fail, lekin 53 WARN bor; WARN’lar optional engine va runtime publisher yo‘qligi sababli UNKNOWN verifier’lar. “Hammasi yashil” noto‘g‘ri talqin. |
| “`/v1/sessions` ishlaydi” | Yangi auditda aniq nuqson tasdiqlandi: `openjarvis.sessions.store` importi xato; HTTP 200 ichida error yashiringan. |

---

# 7. Target Architecture

## 7.1 Maqsad arxitekturasi

Target arxitektura **local-first, evidence-first va approval-bounded** qatlamlardan iborat. Har bir qatlam alohida shartnoma (contract) orqali ishlaydi; yuqori qatlam quyi qatlam ichki tafsilotiga bog‘lanmaydi.

```text
┌──────────────────────────────────────────────────────────────┐
│  Interaction Surfaces                                        │
│  Chat GUI · CLI (Typer) · REST/SSE API · Voice · Channels   │
└──────────────────────────────┬───────────────────────────────┘
                               │ typed request / response / events
┌──────────────────────────────▼───────────────────────────────┐
│  Intelligence & Orchestration                                │
│  Request Understanding → Planner → Coordinator → Synthesizer │
│  Direct-chat fast path · Model selection · Durable run state │
└───────┬──────────────────────┬───────────────────────┬───────┘
        │                      │                       │
┌───────▼────────┐    ┌────────▼─────────┐    ┌────────▼───────┐
│  Memory/Context│    │  Security/Policy │    │  Verification  │
│  Facts · Recall│    │  Approval · Taint│    │  Receipts      │
│  Projects      │    │  Capabilities    │    │  Traces        │
└───────┬────────┘    └────────┬─────────┘    └────────┬───────┘
        │                      │                       │
┌───────▼──────────────────────▼───────────────────────▼───────┐
│  Capability / Tool Execution Layer                           │
│  Tool Registry (91 advertised) · ToolExecutor · Permissions  │
│  File · Shell · HTTP · Data · Memory · Channels · Research   │
└───────┬──────────────────────┬───────────────────────┬───────┘
        │                      │                       │
┌───────▼────────┐    ┌────────▼─────────┐    ┌────────▼───────┐
│  Computer      │    │  Browser          │    │  Vision / OCR  │
│  UIA · Input   │    │  Playwright       │    │  Capture · LLM │
│  Windows/Apps  │    │  Chromium         │    │  Grounding     │
└───────┬────────┘    └────────┬─────────┘    └────────┬───────┘
        └──────────────────────┼───────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────┐
│  Local Runtime & Persistence                                 │
│  Ollama localhost:11434 (qwen3.5:4b CPU-only by default)     │
│  SQLite memory/sessions/traces · Filesystem allowlists       │
│  Telemetry · Logs · Runtime status registry                  │
└──────────────────────────────────────────────────────────────┘
```

## 7.2 Qatlamlar bo‘yicha mas’uliyat

| Qatlam | Mas’uliyat | Kirmaydigan ish | Asosiy invariant |
|---|---|---|---|
| Interaction Surfaces | Foydalanuvchi so‘rovini qabul qilish, stream/response, session identity | Xavfsizlik qarori, tool bajarish | Barcha kirishlar bir xil typed request’ga aylanadi |
| Intelligence | Intent/understanding, model tanlash, pipeline bosqichlari | Desktop input, file write | Local-first; 4B default, 2B/9B cheklangan |
| Orchestration | Plan, dependency, step dispatch, recovery, synthesis | Tool ichki implementatsiyasi | Plan hash o‘zgarmasa approval amal qiladi |
| Memory/Context | Fakt saqlash, recall, loyiha konteksti | Maxfiy ma’lumotni log’ga chiqarish | Foydalanuvchi ma’lumotlari lokal SQLite’da |
| Security/Policy | Capability, approval, allowlist, taint, redaction | Business logic | Unknown/risky → to‘xtash yoki approval |
| Tool Execution | Schema, validatsiya, bajarish, receipt | Erkin bypass | Har tool schema va permission’ga ega |
| Computer | UIA observation, plan, input, post-check | Vision model o‘rnini bosish | Amal oldidan observation, keyin verification |
| Browser | Playwright navigate/read/click/type/extract | Extension bridge (mavjud emas) | Action approval va domain policy bilan |
| Vision | Screen capture, OCR, lokal model tahlili | Input bajarish | Capture manbasi va timestamp qayd etiladi |
| Runtime/Persistence | Ollama, SQLite, fayllar, telemetry, status | UI qarorlari | `size_vram=0`, secret log yo‘q |

## 7.3 Target arxitektura qoidalari

1. **Bitta reja — bitta approval konteksti.** Plan hash o‘zgarsa, oldingi approval bekor hisoblanadi.
2. **Har bir tashqi ta’sirli amal receipt bilan.** `verified`, `not_verified`, `failed` holatlaridan biri bo‘lishi shart.
3. **Har bir komponent holati aniq.** `READY`, `STANDBY`, `DEGRADED`, `FAILED`, `UNKNOWN` — `UNKNOWN` “tayyor” deb ko‘rsatilmaydi.
4. **Fallback yashirin emas.** Model yoki tool fallback bo‘lsa, trace’da sabab va tanlov qayd etiladi.
5. **Session store yagona manba.** API, CLI, GUI va agent bir xil canonical `SessionStore`’dan foydalanadi.
6. **Local data suvereniteti.** Memory, trace, approval, audit fayllari foydalanuvchi mashinasida qoladi; tashqi sync faqat opt-in.
7. **Model chegaralari kodda.** 2B default-off, 9B explicit-only, 4B CPU-only — config va regression test bilan himoyalanadi.

## 7.4 Target deployment topologiyasi

| Komponent | Hozirgi | Target | Izoh |
|---|---|---|---|
| OpenJarvis API | `127.0.0.1:8000` FastAPI | Bir xil, health/status bilan | Local bind; remote exposure auth talab qiladi |
| GUI | Vite `127.0.0.1:5173` dev; Tauri packaging mavjud | Dev + packaged Tauri | Browser va desktop oynasi bir xil API’dan |
| Ollama | `127.0.0.1:11434` | Bir xil | Local inference; cloud inference majburiy emas |
| Wake listener | Python process, `--no-keep-awake` | Bir xil, supervisor bilan | Bitta microphone owner; crash recovery |
| Persistence | `~/.openjarvis/` SQLite/JSON | Bir xil, backup/restore bilan | `OPENJARVIS_HOME` orqali almashtiriladi |
| Runtime status | Qisman/`UNKNOWN` | Status publisher | Doctor va GUI real holatni ko‘rsatadi |

---

# 8. Component Specifications

## 8.1 Interaction Surfaces

### 8.1.1 API Server

| Maydon | Specification |
|---|---|
| Maqsad | REST/SSE orqali chat, tools, approvals, memory, speech, sessions, telemetry xizmatlari |
| Entry point | `src/openjarvis/server/app.py`, `routes.py`, `api_routes.py`, `approval_routes.py` |
| Kirish | HTTP JSON, SSE, auth token (agar enabled bo‘lsa) |
| Chiqish | JSON response, SSE event stream, OpenAPI schema |
| Hozirgi holat | 98 OpenAPI path; `/health`, `/v1/info`, `/v1/tools`, `/v1/approvals/pending` live 200 |
| Ma’lum nuqson | `/v1/sessions` noto‘g‘ri import; `/v1/sessions/{id}` HTTP 500 |
| Target | Barcha route’lar canonical store va typed error code bilan; error HTTP status bilan yashirilmaydi |
| Failure mode | Backend unavailable → `503` yoki aniq structured error; bo‘sh ro‘yxat bilan niqoblanmaydi |

### 8.1.2 CLI

| Maydon | Specification |
|---|---|
| Maqsad | Diagnosis, automation, read-only probe va admin amallari |
| Entry point | `python -m openjarvis.cli`; `cli/__init__.py`; 69 fayl |
| Kirish | Typer command, `--json` qo‘llagan command’lar, env `OPENJARVIS_HOME` |
| Chiqish | Human-readable yoki JSON; exit code 0/1/2 |
| Hozirgi holat | Help ishlaydi; read-only computer/vision/goals/tasks/ops/context/memory probe’lari exit 0 |
| Target | Har command JSON mode va structured error; secret redaction markazlashgan |
| Failure mode | Noma’lum option → usage error; backend yo‘q → tushunarli xabar va non-zero exit |

### 8.1.3 GUI

| Maydon | Specification |
|---|---|
| Maqsad | Chat, dashboard, data sources, agents, logs, settings, onboarding |
| Entry point | `frontend/src/App.tsx`; React 19, React Router 8, Vite 8, Tailwind 4, Tauri 2 |
| Route’lar | `/`, `/dashboard`, `/data-sources`, `/agents`, `/logs`, `/settings`, `/get-started` |
| Hozirgi holat | 7 route Playwright tekshiruvida 0 console/page error, 0 HTTP≥400, 0 failed request |
| Target | Session list canonical API’dan; error va `UNKNOWN` holatlar ko‘rinadi; packaged Tauri smoke |
| Failure mode | API error → visible error state, silent empty state emas |

### 8.1.4 Voice surface

| Maydon | Specification |
|---|---|
| Maqsad | Wake-word → capture → STT → LLM → TTS → playback → stop |
| Entry point | `speech/_wake_listener.py`, `_wake_runtime.py`, `_voice_pipeline.py`, `_assistant_loop.py` |
| Config | backend `faster-whisper`, model `small.en`, voice `bm_george`, wake `--no-keep-awake` |
| Hozirgi holat | Sintetik live sikl verified; `OJ-P8-M02` DONE: DEGRADED persist/probe/CLI, silent capture empty-capture, stop-over-reply, keep-awake false, privacy-safe aggregate; tarixiy 22 session / 36 wake trial / 104 turn; 2026-12-23 barge-in fix (`speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py`) + post-fix real-mic diagnostics 3/3 + owner accepted-risk note (`real_mic_acceptance.json`) |
| Target | Real mikrofon acceptance (yangi owner-run 10+ trial), false-trigger tuning, barge-in, crash recovery |
| Failure mode | Mic busy/unavailable → `DEGRADED` (`failed`+`degraded`, `failures=0`) va aniq diagnostics; jim capture empty-capture, `FAILED` emas (amalga oshirildi) |

## 8.2 Intelligence and Orchestration

### 8.2.1 Intelligence Pipeline

| Maydon | Specification |
|---|---|
| Maqsad | So‘rovni tushunish, model tanlash, direct-chat yoki orchestration yo‘nalishini aniqlash |
| Entry point | `intelligence/pipeline.py` `IntelligencePipeline`, `PreparedRequest`; `understanding.py` |
| Kirish | User message, session history, memory context, config |
| Chiqish | Prepared request, understanding (`intent`), tanlangan agent/model, direct-chat flag |
| Hozirgi holat | Understanding `chat` intent; direct-chat eligible so‘rovlarda heuristic fast path |
| Target | Intent/confidence trace; noaniq so‘rovda clarification; fast-path mezonlari testlangan |
| Failure mode | Model tanlanmasa → default 4B; cloud fallback faqat explicit config bilan |

### 8.2.2 Orchestration Coordinator va Planner

| Maydon | Specification |
|---|---|
| Maqsad | Structured plan tuzish, step dependency, agent dispatch, verification, synthesis |
| Entry point | `orchestration/coordinator.py` `OrchestrationCoordinator`; `planner.py` `TaskPlanner`, `Plan`, `PlanStep` |
| Kirish | Prepared request, available tools, memory, permissions |
| Chiqish | `OrchestrationResult`: content, steps, receipts, verification, trace |
| Hozirgi holat | 479 orchestration test passed; calculator tool `verified_tools=1`; direct-chat `simple` agent |
| Target | Stale-ID recovery, retry policy, durable run resume, synthesis consistency |
| Failure mode | Plan parse fail → safe single-step yoki clarification; verification fail → `not_verified` |

### 8.2.3 Direct-chat fast path

| Maydon | Specification |
|---|---|
| Maqsad | Qisqa, tool’siz suhbatlarda planner overhead’ni olib tashlash |
| Entry point | `pipeline.py` `_direct_chat_eligible`; `coordinator.py` `_direct_chat_agent`, `direct_chat=True`; `planner.py` `Plan.single(...)` |
| Mezon | Qisqa chat, tool/vision/action talab qilmaydigan so‘rov |
| Hozirgi holat | 5 test passed; `plan_ms=20.8 ms`; SSE 5.717 s (warm), non-stream 26.074 s |
| Target | Benchmark regression gate; noto‘g‘ri fast-path tanlovida normal planner’ga qaytish |
| Failure mode | Eligibility noaniq → normal planner (xavfsizroq) |

## 8.3 Memory, Context, Goals, Tasks, Ops

| Komponent | Mas’uliyat | Entry point / store | Hozirgi dalil | Target |
|---|---|---|---|---|
| Memory | Fakt saqlash, recall, extraction, request context | `memory/store.py` `FactStore`, `LocalFactStore`; SQLite `~/.openjarvis/memory.db` | `memory stats` exit 0; config enabled/local; step memory `used=true` | Retention, provenance, delete/export, quality eval |
| Context | Loyiha va shaxsiy kontekst retrieval | `context/engine.py`, `retrieval.py`, `projects.py` | `context status` exit 0 | Confidence va manba ko‘rsatish |
| Goals | Goal → milestone → progress → review | `goals/service.py` | `goals --json list` exit 0 | Goal acceptance evidence va status honesty |
| Tasks | Task plan, risk, store, service | `tasks/service.py`, `planner.py` | `task list` exit 0 | Task↔mission↔trace bog‘lash |
| Ops | Operatsion markaz, monitor, briefing, schedule | `ops/service.py`, `monitor.py` | `ops status` exit 0 | Real runtime status bilan integratsiya |

## 8.4 Computer, Vision, Browser va Files

### 8.4.1 Computer Engine

| Maydon | Specification |
|---|---|
| Maqsad | Windows desktop amallarini rejalashtirish, xavfsizlikka tekshirish, bajarish va tekshirish |
| Entry point | `computer/engine.py`, `planner.py`, `safety.py`, `observer.py`, `store.py`, `files.py` |
| Primitive’lar | Window focus/open, click, type, key, scroll, file read/write, observed state |
| Hozirgi holat | Unknown primitive → `BLOCKED`; `file_write` → `AWAITING_APPROVAL`; Notepad E2E oldingi verified |
| Target | Stale element ID’ni qayta observe qilish, bounded retry, multi-step recovery |
| Failure mode | Grounding topilmasa → `BLOCKED`/`not_verified`, taxminiy click yo‘q |

### 8.4.2 Vision / OCR

| Maydon | Specification |
|---|---|
| Maqsad | Ekran capture, OCR, lokal model orqali screen understanding |
| Entry point | `vision/capture.py`, `ocr.py`, `service.py`, `provider.py`; tool `vision_screen` |
| Hozirgi holat | 64 test; 1920×1080 capture, OCR 72 qator (oldingi); CLI `vision status` exit 0 |
| Target | Latency budget, OCR confidence, region crop, privacy mode |
| Failure mode | Capture permission yo‘q → `BLOCKED`; OCR bo‘sh → `not_verified` |

### 8.4.3 Browser Automation

| Maydon | Specification |
|---|---|
| Maqsad | Playwright Chromium orqali navigate/read/click/type/fill/extract/screenshot/search |
| Entry point | `tools/browser.py`, `browser_intelligence.py`, `browser_axtree.py`, `browser_safety.py` |
| Hozirgi holat | Live test 28 passed; browser suite 330 passed, 1 skipped; GUI 7 route 0 error |
| Target | Domain allowlist, download handling, timeout/retry, approval policy regressiyasi |
| Failure mode | Browser launch fail → structured error; extension bridge mavjud emas (rejadagi rasm emas) |

### 8.4.4 File/Workspace safety

| Maydon | Specification |
|---|---|
| Maqsad | Read/write/patch amallarini workspace allowlist va approval bilan bajarish |
| Entry point | `tools/_safe_file_write.py`, `_workspace.py`, `_paths.py`; `computer/files.py`; `security/file_policy.py` |
| Hozirgi holat | `file_write` plan approval talab qiladi; allowlist testlari mavjud |
| Target | Symlink/path traversal himoyasi, atomic write, read-back verification |
| Failure mode | Workspace tashqarisi → `BLOCKED`; write fail → original fayl saqlanadi |

## 8.5 Voice and Wake

| Komponent | Mas’uliyat | Entry point | Hozirgi dalil | Target |
|---|---|---|---|---|
| Wake listener | openWakeWord score, standby, capture start | `speech/_wake_listener.py`, `_wake_runtime.py` | `STANDBY/listening`, mic open, `failures=0` | Real mic acceptance, false-trigger metrics |
| STT | Audio → matn | `speech/faster_whisper.py` | `small.en`, CPU int8; syntetik so‘rov transkript | Confidence va timeout |
| Assistant loop | STT → LLM → TTS → playback → stop | `speech/_assistant_loop.py`, `_voice_pipeline.py` | Syntetik sikl total 21.516 s; stop tanildi | Barge-in va cancel semantics |
| TTS | Matn → audio | `speech/kokoro_tts.py` | Kokoro `bm_george` 3563 ms synth, 3031 ms playback | Streaming playback va volume control |
| Startup/supervisor | Login startup, process supervision | `speech/_wake_startup.py`, `_wake_supervisor.py`; VBS | `OpenJarvis Wake.vbs` checks `/health`, launches `--no-keep-awake` | Crash-loop bound va log |

## 8.6 Security, Observability va Runtime

| Komponent | Mas’uliyat | Entry point | Hozirgi holat | Target |
|---|---|---|---|---|
| Security policy | Capabilities, confirmation, guardrails, taint, sandbox | `security/confirmation.py`, `capabilities.py`, `guardrails.py`, `taint.py` | Approval plan-hash bilan; isolated `AWAITING_APPROVAL` | Policy test matritsasi kengaytiriladi |
| ToolExecutor | Schema validation, permission, execution, receipt | `tools/_stubs.py` | 91 advertised tool; `verified_tools` hisobi | Har tool uchun contract test |
| Verification | Tool natijalarini tekshirish, numeric/research consistency | `core/verification.py`, `orchestration/consistency.py`, `research.py`, `relevance.py` | calculator `tool_evidence=verified` | Noto‘g‘ri receipt’ni ushlash |
| Trace/Telemetry | Run trace, token/latency/energy metrics | `traces/store.py`, `telemetry/aggregator.py` | telemetry endpoint 200; voice diagnostics JSONL | P50/P95, per-tool breakdown |
| Runtime status | Komponent holatini yagona manifestga yozish | `observability/` (target) | Hozir publisher yo‘q; doctor `UNKNOWN` | `READY/STANDBY/DEGRADED/FAILED/UNKNOWN` |
| Doctor | 75 ta diagnostic check | `cli/doctor_cmd.py` | 19 ok, 53 warn, 3 info, 0 fail | Warn sababi va remediation |
| Session store | Canonical session persistence | `sessions/session.py` `SessionStore` | Store mavjud, API noto‘g‘ri import qiladi | Bitta canonical import yo‘li |

---

# 9. Interfaces and Data Flow

## 9.1 Asosiy interfeyslar

| Interface | Producer → Consumer | Format | Contract / invariant |
|---|---|---|---|
| Chat request | GUI/CLI/API → server | JSON `{message, session_id?, model?, stream?}` | Auth (agar enabled), validated payload |
| Chat response | server → client | JSON yoki SSE event | Content + run/session identifiers; error aniq |
| Plan | Planner → Coordinator | `Plan` (`PlanStep[]`, source, agent, kind, acceptance) | Plan hash approval uchun kalit |
| Tool call | Coordinator/Agent → ToolExecutor | Tool name + JSON args | Schema validation; permission check |
| Tool result | ToolExecutor → Coordinator | result + verification receipt | `verified`/`not_verified`/`failed` |
| Approval | Coordinator → ApprovalStore → client | pending action + plan hash | Approve/reject plan hash bilan bog‘langan |
| Memory | Pipeline/Coordinator ↔ Memory service | facts, query, context block | Local SQLite; provenance |
| Computer action | ComputerEngine → Windows | UIA/keyboard/mouse/file primitive | Observation oldin; post-check keyin |
| Vision capture | Vision service → caller | image metadata + OCR text/model result | Timestamp, manba; pixel data lokal |
| Voice event | Wake/STT/TTS → assistant loop | audio frames, transcript, state | Bitta mic owner; stop/cancel |
| Runtime status | Komponentlar → StatusRegistry | component, state, reason, timestamp | `UNKNOWN` ≠ `READY` |

## 9.2 Chat oqimi (fast path va normal path)

```text
User → API/GUI/CLI
  → IntelligencePipeline.prepare()
      → understanding.intent
      → _direct_chat_eligible?
          ├─ yes → Plan.single(agent="simple") → SimpleAgent → LLM
          └─ no  → TaskPlanner → OrchestrationCoordinator
                     → step execution → tool/agent → verification
                     → synthesis → receipt
  → Response / SSE → client
```

Fast path faqat tool, vision, desktop yoki murakkab ko‘p qadamli ish talab qilmaydigan qisqa chat’da ishlaydi. Shubha bo‘lsa normal planner tanlanadi.

## 9.3 Tool bajarish va receipt oqimi

```text
PlanStep
  → required capabilities (permissions.py)
  → policy/approval check
      ├─ risky → pending action + plan hash → APPROVAL WAIT
      └─ safe  → ToolExecutor.execute()
                    → schema validation
                    → tool implementation
                    → effect verification (mavjud bo‘lsa)
                    → ToolResult + receipt
  → Coordinator verification/synthesis
  → OrchestrationResult {content, steps, receipts, trace}
```

## 9.4 Approval oqimi

1. Coordinator riskli amalni aniqlaydi va pending action yaratadi.
2. Action plan hash, tool nomi, parametrlar va sabab bilan saqlanadi.
3. Foydalanuvchi approve yoki reject qiladi.
4. Approve faqat bir xil plan hash uchun amal qiladi; parametr o‘zgarsa qayta approval.
5. Reject bo‘lsa amal bajarilmaydi, natija `not_verified`/`blocked` bo‘ladi.
6. Har qaror audit log’ga yoziladi.

## 9.5 Computer va Vision oqimi

```text
User request
  → ComputerEngine.plan()
  → safety classification → approval (agar kerak)
  → DesktopObserver.observe() → grounded element
  → action (UIA/input/file)
  → DesktopObserver.observe() yoki screenshot
  → VisionService.capture()/OCR() (agar kerak)
  → verification receipt
```

Stale element ID aniqlansa, qayta observation qilinadi; qayta topilmasa `BLOCKED` yoki `not_verified`. Taxminiy koordinata bo‘yicha click qilinmaydi.

## 9.6 Voice oqimi

```text
Wake listener (STANDBY)
  → wake score threshold → confirm → capture
  → faster-whisper STT → transcript
  → assistant pipeline (LLM/tools)
  → Kokoro TTS (bm_george) → playback
  → stop command yoki tugash → STANDBY
```

Butun sikl `keep_awake=false` bilan ishlaydi; listener microphone’ni bitta owner sifatida ushlaydi; failures va state `wake-session.json`’da qayd etiladi.

## 9.7 Session oqimi (target)

```text
API /v1/sessions ─┐
CLI session cmd ──┼→ canonical SessionStore (sessions/session.py) → SQLite/JSON store
GUI session view ─┘
```

Canonical store bitta import yo‘li va bitta serializer’ga ega bo‘lishi shart. `openjarvis.sessions.store` kabi mavjud bo‘lmagan modul import qilinmaydi.

## 9.8 Error contract

| Holat | HTTP/CLI | Payload |
|---|---|---|
| Validation xatosi | 400 / exit 2 | `{error, code, details}` |
| Auth xatosi | 401/403 | `{error, code}` |
| Topilmadi | 404 | `{error, code, resource}` |
| Approval kutilmoqda | 202 yoki structured pending | action + plan hash |
| Blocked | 200/409 (contract bo‘yicha) | `status="blocked"`, sabab |
| Backend unavailable | 503 / exit 1 | `{error, code, retryable}` |
| Internal error | 500 / exit 1 | correlation id; stack trace foydalanuvchiga emas, log’ga |

Muhim qoida: muvaffaqiyatsizlikni HTTP 200 va bo‘sh ro‘yxat ichida yashirish taqiqlanadi.

---

# 10. Security Architecture

## 10.1 Trust boundaries

| Boundary | Ishonch | Himoya |
|---|---|---|
| User ↔ API/GUI/CLI | Local user trusted, lekin so‘rov untrusted input | Auth (agar enabled), validation, rate/size limit |
| Model output ↔ ToolExecutor | Model output **untrusted** | Schema validation, permission, approval, allowlist |
| Tool ↔ OS/desktop/files | Tool privileged | Capability, path/domain policy, sandbox, read-back |
| Local state ↔ log/trace | PII bo‘lishi mumkin | Secret redaction, minimal logging |
| Local ↔ cloud | Default untrusted | Opt-in cloud engine, explicit config, no mandatory dependency |
| Channel/connector ↔ agent | External content untrusted | Taint tracking, injection scan, approval |

## 10.2 Threat model va asosiy nazoratlar

| Xavf | Misol | Nazorat | Hozirgi holat |
|---|---|---|---|
| Prompt injection | Web/email matni “file’ni o‘chir” deydi | Untrusted content taint, policy, approval | Taint/guardrails mavjud; testlar kengaytiriladi |
| Ruxsatsiz file write | Workspace tashqarisiga yozish | Allowlist, `file_write` approval, path check | Verified isolated probe |
| Xavfli desktop action | Approve’siz click/type | Capability, risk classification, plan hash | Verified |
| Secret leakage | Token log’ga tushishi | Redaction, env-based secretlar, chiqish filtri | Redaction mavjud; audit doimiy |
| Tool misuse | Model noto‘g‘ri arg berishi | JSON schema validation, bounded retries | Tool contract testlari kengaytiriladi |
| SSRF / tashqi so‘rov | Ichki manzilga HTTP | URL policy, timeout, allowlist | HTTP tool policy bilan |
| Supply chain | Optional package yoki MCP | Pin/allowlist, optional dependency flag | Optional engine’lar `UNKNOWN` |
| Session hijack | API token o‘g‘irlanishi | Local bind, token auth, HTTPS tunnel | Local HTTP; remote auth alohida |
| DoS / resurs | Katta fayl yoki cheksiz loop | Size/time limit, timeout, bounded turns | `max_turns=10`; limitlar test qilinadi |

## 10.3 Approval va plan integrity

- Approval **plan hash**’ga bog‘lanadi; plan o‘zgarsa approval yaroqsiz.
- `max_safety_level=3` kabi policy qiymatlari config/policy faylida; yangi primitive uchun default `BLOCKED`.
- Unknown primitive hech qachon “best effort” bajarilmaydi.
- Approve/reject audit log’ga yoziladi; pending action TTL va bir martalik ishlatish qoidasi bo‘lishi kerak (target hardening).

## 10.4 Secrets qoidalari

1. Secret’ni chat’ga yozish, faylga hardcode qilish, hujjatga nusxalash taqiqlanadi.
2. Config auditida `key|token|secret|password|credential` maydonlari redacted qilinadi.
3. Doctor va debug chiqishlarida secret qiymati emas, faqat mavjudlik/yo‘qligi ko‘rsatiladi.
4. `.env` yoki token fayli o‘zgartirilishi faqat egasining aniq ruxsati bilan; bu blueprint mission’i bunday fayllarga tegmaydi.
5. Misollar `OPENJARVIS_HOME` va env variable orqali ishlaydi, real qiymat hujjatda yo‘q.

## 10.5 Auth va network

- API default `127.0.0.1:8000`’da bind qiladi; remote exposure hozirgi mahsulot doirasidan tashqarida.
- Auth middleware mavjud; token o‘rnatilganda chat/approval/admin route’lar himoyalanishi shart.
- Tunnel/remote host ishlatilsa HTTPS va kuchli token talab qilinadi; bu alohida security mission.
- Ollama `localhost:11434`; OpenJarvis cloud inference’ga majburiy bog‘lanmaydi.

## 10.6 Security acceptance mezonlari

- Barcha tool’lar schema va capability bilan ro‘yxatda.
- Yangi tool qo‘shilganda: permission test, approval test, redaction test.
- `file_write` workspace tashqarisida `BLOCKED`.
- Unknown computer primitive `BLOCKED`.
- Approve qilinmagan riskli amal bajarilmaydi.
- Secret hujjat, log va PDF’da yo‘q.
- `security/scan` va doctor xavfsizlik check’lari regression’siz.

---

# 11. Performance Architecture

## 11.1 Performance tamoyili

Performance — **lokal qurilma resursiga moslashgan** bo‘lishi kerak. Asosiy maqsad: foydalanuvchi kutishi mumkin bo‘lgan chegarada javob berish va xatti-harakatni o‘lchash. CPU-only 4B modelda katta prompt va tool planning sekin; shuning uchun fast path, prompt ixchamlash, streaming va model tanlovi alohida o‘lchanadi.

## 11.2 Measured baseline (2026-12-22 audit)

| Scenario | O‘lchov | Sharoit | Manba |
|---|---|---|---|
| Direct Ollama `Reply with only: ok` | cold 11.547 s; warm 0.215 s | 4B CPU-only | M6 benchmark |
| API non-stream trivial | 26.074 s; `plan_ms=20.656 ms` | Fast path, bitta `simple` step | M6 live |
| API SSE trivial | 5.717 s total; 5.716 s first content | Warm; bitta chunk | M6 live |
| API calculator tool | 99.068 s; prompt 9287; `verified_tools=1` | Planner + native_react | M6 live |
| Voice turn | 21.516 s total | wake 7.047 s; STT 5.969 s; LLM 10.828 s; TTS 3.563 s; playback 3.031 s | M2 synthetic |
| Vision screen QA | ~129.75 s | CPU-only model | Oldingi acceptance |
| Browser live suite | 28 passed / 47.69 s | Real Chromium | M3 |
| Browser suite | 330 passed, 1 skipped / 67.92 s | Suite | M3 |
| Full canonical suite (oldingi) | 15,264 passed, 218 skipped / 288 s | `-n auto`; 2 flaky standalone passed | Oldingi report |
| Orchestration suite | 479 passed / 45.63 s | `pytest tests/orchestration` | M6 |
| Doctor | exit 0 / 75 checks | 19 ok, 53 warn, 3 info | Audit |

## 11.3 Performance budget (target)

| Metrika | Target (CPU-only 4B) | Ogohlantirish |
|---|---|---|
| Direct chat warm TTFT | ≤ 8 s | > 12 s |
| Direct chat warm total (trivial) | ≤ 12 s | > 20 s |
| SSE first content warm | ≤ 8 s | > 12 s |
| Planner-involved simple tool | ≤ 90 s | > 120 s |
| Voice wake→response (synthetic) | ≤ 25 s | > 35 s |
| Voice STT | ≤ 8 s | > 12 s |
| TTS synth | ≤ 5 s | > 8 s |
| Screen OCR | ≤ 5 s | > 10 s |
| Vision model QA | ≤ 120 s (CPU) | > 150 s |
| RAM headroom | ≥ 2 GB bo‘sh | < 1 GB |
| 4B VRAM | `size_vram=0` | > 0 (invariant buzilishi) |
| Error rate (live smoke) | 0 | > 0 |

## 11.4 Instrumentatsiya

- Har run uchun: `trace_id`, `session_id`, model, prompt tokens, completion tokens, `plan_ms`, step latency, verification holati.
- Telemetry aggregator P50/P95/P99 va per-tool breakdown’ni hisoblashi kerak (target).
- `/v1/telemetry/stats` va `/v1/telemetry/energy` endpointlari mavjud; ma’lumotlar real o‘lchovga asoslanadi.
- Benchmark skriptlari: `bench`, `evals`, M6 direct-vs-API o‘lchovlari. Natijalar timestamp va config bilan saqlanadi.
- Performance regression: har release’da kamida direct, SSE, calculator, voice sintetik, browser smoke.

## 11.5 Optimizatsiya yo‘nalishlari

1. **Fast path kengaytirish emas, aniqligini saqlash**: faqat xavfsiz qisqa chat; benchmark regression test.
2. **Prompt hajmini kamaytirish**: planner prompt’ida keraksiz tool ro‘yxati va tarixni qisqartirish.
3. **Streaming**: SSE’da bitta chunk o‘rniga token/content eventlarini bosqichma-bosqich yuborish (target).
4. **Model warm holati**: foydalanuvchi kutayotgan paytda 4B yuklangan bo‘lishi; 9B avtomatik yuklanmaydi.
5. **Vision ROI**: to‘liq ekran o‘rniga kerakli region crop va OCR-first strategiya.
6. **Parallel step**: mustaqil step’larni bounded concurrency bilan bajarish; memory limitini hisobga olish.

## 11.6 Performance acceptance qoidasi

Har bir performance da’vosi uchun: qurilma, model, config, warm/cold holat, prompt hajmi, o‘lchov vaqti va manba fayli ko‘rsatiladi. O‘lchovsiz “tez” yoki “optimal” degan da’vo qabul qilinmaydi.

---

# 12. Mission Roadmap

## 12.1 Phase modeli

Blueprint 14 ta phase (Phase 0–Phase 13) va jami **29 ta mission**dan iborat. Phase og‘irliklari yig‘indisi 100 ga teng; progress formula 17-bo‘limda.

| Phase | Nomi | Weight | Progress | Weighted | Mission’lar |
|---|---|---:|---:|---:|---|
| P0 | Source baseline and project control | 6% | 100% | 6.00 | M01, M02, M03 |
| P1 | Core architecture and orchestration | 8% | 100% | 8.00 | M01, M02 |
| P2 | Capability registry and tool contracts | 8% | 100% | 8.00 | M01, M02 |
| P3 | Memory and context engine | 8% | 100% | 8.00 | M01, M02 |
| P4 | Computer control engine | 8% | 100% | 8.00 | M01, M02 |
| P5 | Vision and screen understanding | 7% | 100% | 7.00 | M01, M02 |
| P6 | Browser, file and app automation | 7% | 100% | 7.00 | M01, M02 |
| P7 | Planning and multi-step execution | 9% | 100% | 9.00 | M01, M02 |
| P8 | Voice and natural interaction | 8% | 100% | 8.00 | M01, M02 |
| P9 | Security and trust boundaries | 7% | 100% | 7.00 | M01, M02 |
| P10 | GUI and unified UX | 7% | 100% | 7.00 | M01, M02 |
| P11 | Integrations and extensibility | 6% | 100% | 6.00 | M01, M02 |
| P12 | Performance, reliability and recovery | 6% | 100% | 6.00 | M01, M02 |
| P13 | Final integration and product acceptance | 5% | 100% | 5.00 | M01, M02 |
| **Jami** | **14 phase** | **100%** | — | **100.00%** | **29 mission** |

## 12.2 Mission ro‘yxati (qisqa)

| ID | Nomi | Status | Asosiy dependency |
|---|---|---|---|
| OJ-P0-M01 | Repository baseline, invariants & non-destructive snapshot | DONE | — |
| OJ-P0-M02 | Master Blueprint v1.0 documentation baseline | DONE | OJ-P0-M01 |
| OJ-P0-M03 | Rollback, backup & evidence retention rehearsal | DONE | OJ-P0-M02 |
| OJ-P1-M01 | Core pipeline & orchestration audit verification | DONE | OJ-P0-M01 |
| OJ-P1-M02 | Direct-chat fast path implementation & benchmark | DONE | OJ-P1-M01 |
| OJ-P2-M01 | Tool registry parity & inventory reconciliation | DONE | OJ-P1-M01 |
| OJ-P2-M02 | Capability/permission matrix & tool contract tests | DONE | OJ-P2-M01 |
| OJ-P3-M01 | Persistent memory, recall & extraction verification | DONE | OJ-P1-M01 |
| OJ-P3-M02 | Context/goals/tasks/ops integration evidence | DONE | OJ-P3-M01 |
| OJ-P4-M01 | Computer engine planner/safety/approval verification | DONE | OJ-P2-M01 |
| OJ-P4-M02 | Desktop UIA grounding, stale-ID recovery & retry policy | DONE | OJ-P4-M01 |
| OJ-P5-M01 | Vision capture/OCR/provider verification | DONE | OJ-P2-M01 |
| OJ-P5-M02 | Vision latency & reliability hardening | DONE | OJ-P5-M01, OJ-P12-M01 |
| OJ-P6-M01 | Playwright browser automation verification | DONE | OJ-P2-M01 |
| OJ-P6-M02 | File/workspace/app automation safety hardening | DONE | OJ-P6-M01, OJ-P4-M01 |
| OJ-P7-M01 | Orchestration planner/coordinator verification | DONE | OJ-P1-M01, OJ-P2-M01 |
| OJ-P7-M02 | Tool receipt, verification & synthesis consistency | DONE | OJ-P7-M01, OJ-P9-M01 |
| OJ-P8-M01 | Wake/STT/LLM/TTS/stop synthetic loop verification | DONE | OJ-P4-M01 |
| OJ-P8-M02 | Real-microphone acceptance, wake tuning & barge-in | DONE | OJ-P8-M01, OJ-P9-M01 |
| OJ-P9-M01 | Approval/plan-hash/permission boundary verification | DONE | OJ-P2-M01, OJ-P7-M01 |
| OJ-P9-M02 | Runtime status publisher & honest UNKNOWN reporting | DONE | OJ-P9-M01 |
| OJ-P10-M01 | GUI 7-route runtime verification | DONE | OJ-P1-M02 |
| OJ-P10-M02 | Session API repair & canonical session-store parity | DONE | OJ-P10-M01, OJ-P0-M03 |
| OJ-P11-M01 | Channels/connectors/MCP/skills inventory verification | DONE | OJ-P2-M01 |
| OJ-P11-M02 | Extensibility/plugin contract & MCP pilot | DONE | OJ-P11-M01, OJ-P9-M01 |
| OJ-P12-M01 | Performance baseline, P95 & regression gate | DONE | OJ-P1-M02, OJ-P7-M01 |
| OJ-P12-M02 | Reliability, flake recovery & full regression gate | DONE | OJ-P12-M01, OJ-P10-M02 |
| OJ-P13-M01 | Final integration scenarios A–G | DONE | OJ-P2-M02, OJ-P4-M02, OJ-P5-M02, OJ-P6-M02, OJ-P7-M02, OJ-P8-M02, OJ-P9-M02, OJ-P10-M02, OJ-P11-M02, OJ-P12-M02 |
| OJ-P13-M02 | Final product acceptance & release sign-off | DONE | OJ-P13-M01 |

## 12.3 Roadmap sequencing

1. **Hozirda keyingi mission yo‘q:** barcha 29 mission DONE; `OJ-P13-M02` — final product acceptance & release sign-off — **DONE — RELEASE ACCEPTED** (egasi yozma ruxsati; final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; FA-12 owner accepted-risk note bilan PASS; fresh full suite 0 failed / 15,650 passed / 219 skipped; speech suite 1315 passed / 1 skipped; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`, `real_mic_acceptance.json`).
2. **Yakunlangan:** `OJ-P13-M01` — final integration scenarios A–G (DONE; A–G 7/7 PASS, 65/65 check — A 13/13 chat/voice synthetic, B 11/11 desktop simulated + file, C 7/7 real Chromium loopback fixture, D 9/9 memory/context, E 9/9 security/approval, F 8/8 GUI/API/CLI, G 8/8 recovery/performance/status; targeted 141 passed / 1 deselected; warm SSE 5606.6 ms budget 20 000 ms ichida; restart 31.59 s; `/api/ps` `size_vram=0`; post-state toza; real-mic owner-run trials NOT VERIFIED; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/`); `OJ-P8-M02` — real-microphone acceptance, wake tuning & barge-in (DONE; DEGRADED, silent capture, stop-over-reply, keep-awake false, privacy-safe aggregate; tarixiy 22 session / 36 wake trial / 104 turn, false-wake proxy 3 = 8.33%; targeted 21 passed, regression 1425 passed / 1 skipped, probe `PROBE_OK` 11/11 simulated; default threshold 0.5/confirm `"Yes?"` o'zgarmagan; yangi 10+ owner-run real-mic trials NOT VERIFIED; evidence `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/`); `OJ-P5-M02` — vision latency & reliability hardening (DONE; region crop, OCR confidence, OCR-first fallback, bounded timeout/retry, trace timings; targeted 39 passed, vision regression 136 passed, probe `PROBE_OK` 11/11 check - real capture/OCR + simulated model; VLM live QA NOT VERIFIED; evidence `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/`); `OJ-P11-M02` — extensibility/plugin contract & MCP pilot (DONE; manifest contract, untrusted default adapter, schema validation, approval/allowlist, crash/timeout isolation; targeted 45 passed, regression 338 passed, broad 2604 passed, 33 skipped, 5 deselected, 0 failed (176.48 s); probe `PROBE_OK` simulated 10/10 check; evidence `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/`); `OJ-P11-M01` — channels/connectors/MCP/skills inventory verification (DONE; read-only inventar: 30 kanal, 27 connector, 6 MCP modul, 20 bundled skill; in-process endpointlar 200; suite 1948 passed / 6 skipped / 10 deselected; real credential integratsiyalar NOT VERIFIED; evidence `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/`); `OJ-P7-M02` — tool receipt, verification va synthesis consistency hardening (DONE; verification-claim qoidasi, coordinator caveat, research unknown citations, relevance `cited_unretrieved`, summary limitations va trace evidence bloki; fail-before 16 failed -> 19 passed, regression 159 passed, broad 618 passed, probe `PROBE_OK` simulated; evidence `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/`); `OJ-P6-M02` — file/workspace/app automation safety hardening (DONE; atomic write, NTFS ADS/NUL rad etish, traversal/junction/symlink guard, approval plan-hash binding va failed read-back `not_verified`; fail-before 7 failed -> 11 passed / 1 skipped, targeted 191 passed / 53 skipped, computer 277 passed / 2 skipped, tools 1943 passed / 31 skipped, security 1085 passed / 52 skipped, probe `BLOCKED_SUCCESS_PROBE_OK` simulated; evidence `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/`); `OJ-P4-M02` — desktop UIA grounding, stale-ID recovery va retry policy (DONE; stale-ID aniqlash, cache invalidation, bounded re-observe/retry, identity guard va fokus precheck; targeted 13 passed, computer 277 passed / 2 skipped, probe PROBE_OK; evidence `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/`); `OJ-P2-M02` — capability/permission matrix va tool contract tests (DONE; 91 advertised tool, 61 consequential / 30 read, 59 valid schemas, targeted 308 passed, broader 3088 passed / 82 skipped; evidence `docs/master_blueprint_v1.0/evidence/OJ-P2-M02/20261223-083212/`); `OJ-P12-M02` — reliability, flake recovery va full regression gate (DONE; final rerun 15,400 passed / 218 skipped / 0 failed, recovery smoke PASS; evidence `docs/master_blueprint_v1.0/evidence/OJ-P12-M02/20261222-214009/`); `OJ-P12-M01` — performance baseline, P50/P95 o‘lchovlari va regression gate (DONE; evidence `docs/master_blueprint_v1.0/evidence/OJ-P12-M01/20261222-211031/`).
3. **Parallel capability hardening:** `OJ-P11-M01` va `OJ-P7-M02` yakunlandi; qolgan hardening mission’lari dependency tartibida.
4. **Real-world acceptance:** `OJ-P8-M02` yakunlandi (tarixiy real-mic + simulated); 2026-12-23 barge-in fix + post-fix real-mic diagnostics 3/3 + egasi yozma tasdig‘i (owner accepted-risk note); session E2E smoke `OJ-P10-M02` gate'i ichida; `OJ-P5-M02` yopildi.
5. **Yakuniy:** `OJ-P13-M01` (DONE) va `OJ-P13-M02` (**DONE — RELEASE ACCEPTED**; FA-12 PASS owner accepted-risk note bilan; fresh full suite 0 failed / 15,650 passed / 219 skipped, speech suite 1315 passed / 1 skipped; 0 open blocker; egasi yozma release ruxsati).

> Phase status “DONE” faqat mission acceptance evidence’si mavjud bo‘lganda qo‘yiladi. `READY` — dependency’lar bajarilgan va mission boshlash mumkin; `PLANNED` — hali dependency yoki resurs kutilmoqda; `NEXT` — birinchi navbatdagi implementation mission; `BLOCKED` — tashqi sabab yoki owner qarori kerak (mission score 0).

---

# 13. Detailed Mission Specifications

Ushbu bo‘lim 29 ta mission’ning har birini **20 ta majburiy maydon** bilan belgilaydi. Maydonlar: `Mission ID`, `Title`, `Phase`, `Priority`, `Status`, `Objective`, `User / product value`, `In scope`, `Out of scope`, `Dependencies`, `Inputs / existing evidence`, `Likely files / modules`, `Technical tasks`, `Interfaces / contracts`, `Security / safety constraints`, `Acceptance criteria`, `Verification / tests`, `Required evidence / artifacts`, `Risks & mitigation`, `Rollback / recovery`.

Status semantikasi: `DONE` — audit yoki runtime evidence bilan tasdiqlangan; `READY` — dependency’lar bajarilgan, boshlash mumkin; `NEXT` — birinchi navbatdagi implementation mission; `PLANNED` — dependency yoki resurs kutilmoqda.

## 13.1 Mission indeksi

| # | Mission ID | Nomi | Phase | Status |
|---:|---|---|---|---|
| 1 | `OJ-P0-M01` | Repository baseline, invariants & non-destructive snapshot | Phase 0 | DONE |
| 2 | `OJ-P0-M02` | Master Blueprint v1.0 documentation baseline | Phase 0 | DONE |
| 3 | `OJ-P0-M03` | Rollback, backup & evidence retention rehearsal | Phase 0 | DONE |
| 4 | `OJ-P1-M01` | Core pipeline & orchestration audit verification | Phase 1 | DONE |
| 5 | `OJ-P1-M02` | Direct-chat fast path implementation & benchmark | Phase 1 | DONE |
| 6 | `OJ-P2-M01` | Tool registry parity & inventory reconciliation | Phase 2 | DONE |
| 7 | `OJ-P2-M02` | Capability/permission matrix & tool contract tests | Phase 2 | DONE |
| 8 | `OJ-P3-M01` | Persistent memory, recall & extraction verification | Phase 3 | DONE |
| 9 | `OJ-P3-M02` | Context/goals/tasks/ops integration evidence | Phase 3 | DONE |
| 10 | `OJ-P4-M01` | Computer engine planner/safety/approval verification | Phase 4 | DONE |
| 11 | `OJ-P4-M02` | Desktop UIA grounding, stale-ID recovery & retry policy | Phase 4 | DONE |
| 12 | `OJ-P5-M01` | Vision capture/OCR/provider verification | Phase 5 | DONE |
| 13 | `OJ-P5-M02` | Vision latency & reliability hardening | Phase 5 | DONE |
| 14 | `OJ-P6-M01` | Playwright browser automation verification | Phase 6 | DONE |
| 15 | `OJ-P6-M02` | File/workspace/app automation safety hardening | Phase 6 | DONE |
| 16 | `OJ-P7-M01` | Orchestration planner/coordinator verification | Phase 7 | DONE |
| 17 | `OJ-P7-M02` | Tool receipt, verification & synthesis consistency hardening | Phase 7 | DONE |
| 18 | `OJ-P8-M01` | Wake/STT/LLM/TTS/stop synthetic loop verification | Phase 8 | DONE |
| 19 | `OJ-P8-M02` | Real-microphone acceptance, wake tuning & barge-in | Phase 8 | DONE |
| 20 | `OJ-P9-M01` | Approval/plan-hash/permission boundary verification | Phase 9 | DONE |
| 21 | `OJ-P9-M02` | Runtime status publisher & honest UNKNOWN reporting | Phase 9 | DONE |
| 22 | `OJ-P10-M01` | GUI 7-route runtime verification | Phase 10 | DONE |
| 23 | `OJ-P10-M02` | Session API repair & canonical session-store parity | Phase 10 | DONE |
| 24 | `OJ-P11-M01` | Channels/connectors/MCP/skills inventory verification | Phase 11 | DONE |
| 25 | `OJ-P11-M02` | Extensibility/plugin contract & MCP pilot | Phase 11 | DONE |
| 26 | `OJ-P12-M01` | Performance baseline, P95 & regression gate | Phase 12 | DONE |
| 27 | `OJ-P12-M02` | Reliability, flake recovery & full regression gate | Phase 12 | DONE |
| 28 | `OJ-P13-M01` | Final integration scenarios A–G | Phase 13 | DONE |
| 29 | `OJ-P13-M02` | Final product acceptance & release sign-off | Phase 13 | DONE |

## 13.2 Mission spetsifikatsiyalari

### 13.2 OJ-P0-M01 — Repository baseline, invariants & non-destructive snapshot

**Phase:** Phase 0 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P0-M01 |
| **Title** | Repository baseline, invariants & non-destructive snapshot |
| **Phase** | Phase 0 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Faol repository, live config, service holati va model routing invariantlarini o‘zgartirishsiz qayd etish. |
| **User / product value** | Keyingi barcha mission’lar uchun ishonchli boshlang‘ich nuqta va regressiya solishtirish bazasi. |
| **In scope** | Git branch/HEAD/porcelain snapshot; package va test inventari; live config’ning secret’siz muhim maydonlari; port/PID xizmatlar; 2B/4B/9B routing invariantlari. |
| **Out of scope** | Source, config, dependency, Windows startup yoki Git tree’ni o‘zgartirish; tuzatishlar kiritish. |
| **Dependencies** | — |
| **Inputs / existing evidence** | Repository `C:/Users/i7/AppData/Local/OpenJarvis/src`; `C:/Users/i7/.openjarvis/config.toml`; live API/Ollama/doctor; oldingi runtime acceptance hisoboti. |
| **Likely files / modules** | `pyproject.toml`; `src/openjarvis/core/config.py`; `src/openjarvis/engine/offload.py`; `configs/`; `docs/master_blueprint_v1.0/`. |
| **Technical tasks** | 1) Git snapshot olish; 2) package/fayl/test sonini sanash; 3) config’ni redacted parse qilish; 4) port va process tree’ni tekshirish; 5) invariantlarni kod/config dalili bilan yozish; 6) natijani audit hujjatiga kiritish. |
| **Interfaces / contracts** | Read-only shell/API probe’lar; audit yozuvlari; config parse natijasi. |
| **Security / safety constraints** | Secret qiymatlari o‘qilmaydi yoki chop etilmaydi; faqat mavjudlik/redacted maydonlar; repo fayllari o‘zgartirilmaydi. |
| **Acceptance criteria** | Branch `main`, HEAD `debe666`, 698 porcelain entry (336 modified, 362 untracked, 0 staged; 1 ta untracked `docs/master_blueprint_v1.0/` papkasi) qayd etilgan; software versiyalari va xizmat PID/port'lari aniq; 4B CPU-only, 2B default-off, 9B explicit-only dalillangan. |
| **Verification / tests** | `git status --porcelain`; `git rev-parse --short HEAD`; config TOML parse; `Invoke-RestMethod` health/info; `Get-CimInstance Win32_Process`. |
| **Required evidence / artifacts** | Audit snapshot yozuvlari; `m8_doctor.json`; `FINAL_RUNTIME_ACCEPTANCE_REPORT.md`; blueprint 4–5-bo‘limlari. |
| **Risks & mitigation** | Dirty tree tufayli noto‘g‘ri diff; xizmat PID o‘zgarishi. Mitigation: timestamp bilan snapshot va read-only tekshiruv. |
| **Rollback / recovery** | O‘zgartirish yo‘q; yangi audit fayllarini o‘chirish yetarli. Git buyruqlari faqat read-only ishlatiladi. |

### 13.3 OJ-P0-M02 — Master Blueprint v1.0 documentation baseline

**Phase:** Phase 0 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P0-M02 |
| **Title** | Master Blueprint v1.0 documentation baseline |
| **Phase** | Phase 0 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Tasdiqlangan audit asosida 1 PDF + 5 Markdown hujjatdan iborat Master Development Blueprint v1.0 to‘plamini yaratish. |
| **User / product value** | Yagona haqiqat manbasi: holat, target arxitektura, 29 mission, acceptance va agent qoidalari. |
| **In scope** | 22 bo‘limli asosiy blueprint; mission tracker; current state; agent operating protocol; master changelog; PDF render va tekshiruv. |
| **Out of scope** | Implementation mission’larni boshlash; source/config/routing/voice/startup’ni o‘zgartirish; eski hujjatlarni almashtirish. |
| **Dependencies** | OJ-P0-M01 |
| **Inputs / existing evidence** | Audit faktlari; `uploads/blueprint_extracted.txt`; oldingi acceptance hisobotlari; repository kod xaritasi. |
| **Likely files / modules** | `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md`; `.pdf`; `OPENJARVIS_MISSION_TRACKER.md`; `OPENJARVIS_CURRENT_STATE.md`; `OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`; `OPENJARVIS_MASTER_CHANGELOG.md`. |
| **Technical tasks** | 1) 22 bo‘limni yozish; 2) 29 mission’ni 20 maydon bilan spetsifikatsiya qilish; 3) dependency graph va progress formulasini kiritish; 4) PDF’ni Playwright Chromium bilan render qilish; 5) `pypdf` va vizual screenshot bilan tekshirish; 6) fayl va git non-destructive holatini tasdiqlash. |
| **Interfaces / contracts** | Markdown hujjatlar; HTML render; A4 PDF; yagona mission ID tizimi. |
| **Security / safety constraints** | Hujjatda secret yo‘q; config faqat xavfsiz maydonlar; PDF ichida ham maxfiy qiymat bo‘lmasligi tekshiriladi. |
| **Acceptance criteria** | 6 ta fayl yangi `docs/master_blueprint_v1.0/` ichida; 22 bo‘lim; 14 phase; 29 mission × 20 maydon; PDF to‘liq render va vizual tekshirilgan; Markdown-PDF mazmuni mos. |
| **Verification / tests** | Fayl mavjudligi; sarlavha/mission ID qidiruvi; 20 maydon validatsiyasi; `pypdf` sahifa/matn tekshiruvi; HTML screenshot; git diff snapshot. |
| **Required evidence / artifacts** | 6 ta deliverable; PDF sahifa soni; validation logi; screenshot’lar; `git status` solishtirmasi. |
| **Risks & mitigation** | PDF’da jadval kesilishi yoki matn tushib qolishi. Mitigation: `word-break`, kichik shrift, screenshot va extracted-text tekshiruvi. |
| **Rollback / recovery** | Yaratilgan yangi docs directory’sini o‘chirish; eski fayllar tegmaganligi sababli rollback xavfsiz. |

### 13.4 OJ-P0-M03 — Rollback, backup & evidence retention rehearsal

**Phase:** Phase 0 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P0-M03 |
| **Title** | Rollback, backup & evidence retention rehearsal |
| **Phase** | Phase 0 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Har bir implementation mission oldidan config, memory DB va evidence uchun backup/restore va rollback tartibini mashq qilish. |
| **User / product value** | Xato o‘zgarishda foydalanuvchi ma’lumotlari va ishlaydigan config’ni yo‘qotmaslik. |
| **In scope** | Backup manifest; `~/.openjarvis` muhim fayllari nusxasi; isolated restore test; evidence retention nomlash qoidasi; rollback checklist. |
| **Out of scope** | Production config’ni almashtirish; real foydalanuvchi DB’sini o‘chirish; Windows System Restore’ni o‘zgartirish. |
| **Dependencies** | OJ-P0-M02 |
| **Inputs / existing evidence** | `C:/Users/i7/.openjarvis/` tuzilmasi; `git status` baseline; mavjud evidence yo‘llari. |
| **Likely files / modules** | `docs/master_blueprint_v1.0/OPENJARVIS_AGENT_OPERATING_PROTOCOL.md`; yangi backup/restore runbook (docs ichida); `OPENJARVIS_MASTER_CHANGELOG.md`. |
| **Technical tasks** | 1) Backup qilinadigan fayllar ro‘yxatini aniqlash; 2) timestampli backup manifest yaratish; 3) vaqtinchalik `OPENJARVIS_HOME`’da restore sinovi; 4) evidence retention va cleanup qoidasini yozish; 5) rollback checklistni tasdiqlash. |
| **Interfaces / contracts** | Backup arxivi; manifest JSON/Markdown; restore CLI yoki fayl nusxalash; evidence directory nomi. |
| **Security / safety constraints** | Backup ichida secret bo‘lishi mumkin — fayl ruxsati cheklanadi, mazmuni chat’ga chiqarilmaydi; restore faqat isolated home’da sinaladi. |
| **Acceptance criteria** | Manifest to‘liq; isolated restore muvaffaqiyatli; real `~/.openjarvis` o‘zgarmagan; rollback qadamlari aniq va bajariladigan. |
| **Verification / tests** | Manifest solishtirish; isolated home restore smoke; asosiy home hash/vaqt tekshiruvi; checklist review. |
| **Required evidence / artifacts** | Backup manifest; restore logi; isolated test natijasi; yangilangan protocol bo‘limi. |
| **Risks & mitigation** | Backup ichida maxfiy ma’lumot bo‘lishi; noto‘g‘ri directory’dan restore. Mitigation: allowlist va isolated test. |
| **Rollback / recovery** | Faqat vaqtinchalik backup/test fayllarini o‘chirish; asosiy home va repo source tegmagan. |

### 13.5 OJ-P1-M01 — Core pipeline & orchestration audit verification

**Phase:** Phase 1 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P1-M01 |
| **Title** | Core pipeline & orchestration audit verification |
| **Phase** | Phase 1 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Intelligence pipeline, planner, coordinator va agent yo‘nalishlarining real ishlashini test va runtime dalili bilan tasdiqlash. |
| **User / product value** | Asosiy chat/task oqimi ishonchli ekanini bilish va keyingi optimizatsiyalar uchun baza. |
| **In scope** | `JarvisAgent`, `IntelligencePipeline`, `TaskPlanner`, `OrchestrationCoordinator`; direct path’gacha bo‘lgan oqim; planner source va step natijalari. |
| **Out of scope** | Yangi orchestration feature; murakkab multi-step recovery implementatsiyasi; model routing siyosatini o‘zgartirish. |
| **Dependencies** | OJ-P0-M01 |
| **Inputs / existing evidence** | `src/openjarvis/agents/jarvis.py`; `intelligence/pipeline.py`; `orchestration/planner.py`; `coordinator.py`; `tests/orchestration/`. |
| **Likely files / modules** | `agents/jarvis.py`; `intelligence/pipeline.py`; `intelligence/understanding.py`; `orchestration/coordinator.py`; `orchestration/planner.py`; `tests/orchestration/`. |
| **Technical tasks** | 1) Pipeline entry nuqtalarini kuzatish; 2) planner va coordinator chaqiruvlarini tekshirish; 3) orchestration testlarini ishga tushirish; 4) live API plan source/agent natijalarini qayd etish; 5) xatolik yo‘llarini hujjatlashtirish. |
| **Interfaces / contracts** | `PreparedRequest`; `Plan`/`PlanStep`; `OrchestrationResult`; agent `run()` kontrakti. |
| **Security / safety constraints** | Live probe’lar read-only yoki isolated test home’da; real foydalanuvchi fayllari o‘zgartirilmaydi; secret log’ga chiqmaydi. |
| **Acceptance criteria** | Orchestration suite 0 failed; live chatda understanding va plan source kuzatiladi; planner→coordinator→result oqimi kod bilan mos. |
| **Verification / tests** | `pytest tests/orchestration` (auditda 479 passed); live `/v1/chat/completions` probe; trace/step maydonlarini tekshirish. |
| **Required evidence / artifacts** | 479 passed natijasi (45.63 s); live plan `source=heuristic/model`, `agent=simple/native_react` yozuvlari; blueprint 4.2 jadvali. |
| **Risks & mitigation** | Live model sovuqligi natijani sekinlashtiradi; test muhiti farqi. Mitigation: warm/cold holatni alohida qayd etish. |
| **Rollback / recovery** | Kod o‘zgartirilmagan verification mission; test fayllari va probe loglari audit evidence sifatida saqlanadi. |

### 13.6 OJ-P1-M02 — Direct-chat fast path implementation & benchmark

**Phase:** Phase 1 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P1-M02 |
| **Title** | Direct-chat fast path implementation & benchmark |
| **Phase** | Phase 1 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Qisqa, tool’siz chat so‘rovlari uchun planner overhead’siz direct fast path joriy etish va o‘lchash. |
| **User / product value** | Oddiy savolga javob berish vaqtini qisqartirish; CPU-only qurilmada foydalanuvchi tajribasini yaxshilash. |
| **In scope** | `_direct_chat_eligible`; `_direct_chat_agent`; `Plan.single`; direct chat testlari; direct Ollama va API benchmark. |
| **Out of scope** | Tool, vision, desktop yoki multi-step so‘rovlarni fast path’ga kiritish; model routing invariantlarini o‘zgartirish; yangi model o‘rnatish. |
| **Dependencies** | OJ-P1-M01 |
| **Inputs / existing evidence** | Oldingi latency o‘lchovlari (19.4–34.7 s); `tests/orchestration/test_jarvis_agent.py`; pipeline/planner/coordinator kodi. |
| **Likely files / modules** | `intelligence/pipeline.py`; `orchestration/coordinator.py`; `orchestration/planner.py`; `agents/simple.py`; `tests/orchestration/test_direct_chat_fast_path.py`; `tests/orchestration/test_jarvis_agent.py`. |
| **Technical tasks** | 1) Eligibility mezonlarini aniqlash; 2) `Plan.single` qo‘shish; 3) coordinator’da direct agent yo‘lini ulash; 4) unit/integration test yozish; 5) cold/warm direct va API o‘lchovini olish; 6) SSE va tool so‘rovlarida regressiyani tekshirish. |
| **Interfaces / contracts** | `Plan.single(goal, steps, agent, kind, acceptance)`; `OrchestrationCoordinator.run(..., direct_chat=True)`; pipeline eligibility funksiyasi. |
| **Security / safety constraints** | Fast path hech qanday yangi tool yoki approval bypass qilmaydi; noaniq holat normal planner’ga qaytadi; model invariantlari saqlanadi. |
| **Acceptance criteria** | Fast-path testlari 0 failed; live qisqa chat `agent=simple`, `plan_ms≈20 ms`; SSE va non-stream javob beradi; calculator kabi tool so‘rov verified receipt beradi. |
| **Verification / tests** | `pytest tests/orchestration/test_direct_chat_fast_path.py` (5 passed); `pytest tests/orchestration` (479 passed); live API SSE/non-stream/calculator; `/api/ps` VRAM tekshiruvi. |
| **Required evidence / artifacts** | 5 passed; 479 passed; direct cold 11.547 s / warm 0.215 s; API non-stream 26.074 s; SSE 5.717 s; calculator 99.068 s, `verified_tools=1`; `/api/ps` `size_vram=0`. |
| **Risks & mitigation** | Eligibility juda keng bo‘lsa tool so‘rovi noto‘g‘ri yo‘nalishi mumkin. Mitigation: testlar va noaniq holatda fallback. |
| **Rollback / recovery** | Fast-path flag/yo‘lni o‘chirib normal planner’ga qaytish; fayl darajasida oldingi commit diff’iga qaytish, ammo repo dirty bo‘lgani uchun avval backup. |

### 13.7 OJ-P2-M01 — Tool registry parity & inventory reconciliation

**Phase:** Phase 2 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P2-M01 |
| **Title** | Tool registry parity & inventory reconciliation |
| **Phase** | Phase 2 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Kodda ro‘yxatdagi tool’lar, `/v1/tools` e’loni va live config’dagi enabled tool’lar o‘rtasidagi farqni aniqlash. |
| **User / product value** | Agent qaysi tool’ga ega ekanini aniq biladi; yo‘q yoki noto‘g‘ri e’lon qilingan capability xatolarini kamaytiradi. |
| **In scope** | Registry tool ro‘yxati; `/v1/tools` javobi; config `[tools].enabled`; schema va tool fayllari. |
| **Out of scope** | Yangi tool yozish; tool xavfsizlik siyosatini o‘zgartirish; credential sozlash. |
| **Dependencies** | OJ-P1-M01 |
| **Inputs / existing evidence** | `src/openjarvis/tools/`; `core/registry.py`; `server/routes.py`; live `GET /v1/tools`; config enabled ro‘yxati. |
| **Likely files / modules** | `src/openjarvis/tools/` (75 fayl); `src/openjarvis/core/registry.py`; `src/openjarvis/server/routes.py`; `tests/tools/`. |
| **Technical tasks** | 1) Tool fayllari va registry’ni inventarizatsiya qilish; 2) `/v1/tools` ro‘yxatini olish; 3) enabled ro‘yxat bilan solishtirish; 4) schema/permission farqlarini qayd etish; 5) natijani 4.2 va 6.2 bo‘limlariga kiritish. |
| **Interfaces / contracts** | `ToolSpec`, `BaseTool`, `ToolExecutor`; `/v1/tools` JSON; config enabled list. |
| **Security / safety constraints** | Tool credential’lari ko‘rilmaydi; faqat tool nomi, schema mavjudligi va enabled holati qayd etiladi. |
| **Acceptance criteria** | 91 advertised tool va 28 enabled tool aniq solishtirilgan; har tool qaysi kategoriyaga tegishli ekani ko‘rsatilgan; discrepancy ro‘yxati ochiq. |
| **Verification / tests** | Live `/v1/tools` (91); config parse (28); tool fayllari ro‘yxati; suite testlari (oldingi 15,264 passed ichida). |
| **Required evidence / artifacts** | `/v1/tools` 91 tool ro‘yxati; config enabled 28; package inventari; blueprint 4.2/6.2 jadvallari. |
| **Risks & mitigation** | Optional dependency sababli tool runtime’da fail bo‘lishi mumkin. Mitigation: advertised ≠ available farqini alohida ko‘rsatish. |
| **Rollback / recovery** | Read-only inventory; o‘zgartirish yo‘q. Noto‘g‘ri xulosa aniqlansa hujjat jadvalini tuzatish. |

### 13.8 OJ-P2-M02 — Capability/permission matrix & tool contract tests

**Phase:** Phase 2 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P2-M02 |
| **Title** | Capability/permission matrix & tool contract tests |
| **Phase** | Phase 2 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Har bir tool uchun capability, risk, approval talabi va schema contract’ini test bilan mustahkamlash. |
| **User / product value** | Model noto‘g‘ri yoki xavfli tool chaqiruvi oldini olish; yangi tool qo‘shish jarayonini standartlashtirish. |
| **In scope** | Tool→capability/risk/approval matritsasi; schema validation testlari; unknown tool va noto‘g‘ri argument holatlari; receipt mavjudligi. |
| **Out of scope** | Tool biznes logikasini qayta yozish; tashqi credential bilan live test; policy qiymatlarini pasaytirish. |
| **Dependencies** | OJ-P2-M01 |
| **Inputs / existing evidence** | 91 tool ro‘yxati; `tools/_stubs.py`; `security/capabilities.py`; `orchestration/permissions.py`; mavjud tool testlari. |
| **Likely files / modules** | `tests/tools/`; `src/openjarvis/tools/_stubs.py`; `src/openjarvis/security/capabilities.py`; yangi test matritsasi hujjati. |
| **Technical tasks** | 1) Har tool uchun capability va risk darajasini jadvalga olish; 2) schema validatsiya testlarini qo‘shish; 3) approval talab qiladigan tool’larni belgilash; 4) unknown/invalid argument testlarini yozish; 5) matritsani docs’ga qo‘shish. |
| **Interfaces / contracts** | Tool schema JSON; capability enum; `PermissionEnforcer`; approval policy. |
| **Security / safety constraints** | Xavfli tool’lar uchun default `AWAITING_APPROVAL`/`BLOCKED`; testlar real fayl yoki tashqi tizimga ta’sir qilmaydi. |
| **Acceptance criteria** | Barcha advertised tool’lar matritsada; schema testlari 0 failed; xavfli va read-only tool’lar aniq ajratilgan; approval bypass testi mavjud. |
| **Verification / tests** | `pytest tests/tools` (target subset); contract matrix completeness skripti; unknown tool probe; approval probe. Natija: targeted 308 passed; broader 3088 passed / 82 skipped; `MATRIX_OK: 91 advertised rows, 61 consequential, 30 read, 59 valid schemas`; ruff All checks passed; py_compile rc 0. |
| **Required evidence / artifacts** | Capability matrix `docs/master_blueprint_v1.0/OPENJARVIS_TOOL_CAPABILITY_MATRIX.md`; yangi test fayllari; pytest natijasi; docs yangilanishi; evidence `docs/master_blueprint_v1.0/evidence/OJ-P2-M02/20261223-083212/`. |
| **Risks & mitigation** | Matritsa hajmi katta va eskirishi mumkin. Mitigation: registry’dan avtomatik generatsiya va CI check (`tool_contract_matrix.py --check`). |
| **Rollback / recovery** | Yangi testlar va hujjat qo‘shimchasini olib tashlash; runtime policy o‘zgartirilmagani uchun xavfsiz. |

### 13.9 OJ-P3-M01 — Persistent memory, recall & extraction verification

**Phase:** Phase 3 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P3-M01 |
| **Title** | Persistent memory, recall & extraction verification |
| **Phase** | Phase 3 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Memory store, recall, extraction va request-context integratsiyasining real ishlashini tekshirish. |
| **User / product value** | OpenJarvis oldingi suhbat va faktlarni eslab qolishi, lekin ma’lumotni lokal saqlashi. |
| **In scope** | `FactStore`/`LocalFactStore`; SQLite DB; recall; extractor; request memory; CLI `memory stats`; config enabled/local. |
| **Out of scope** | Memory sxemasini yangi versiyaga migratsiya qilish; cloud sync; foydalanuvchi faktlarini o‘chirish. |
| **Dependencies** | OJ-P1-M01 |
| **Inputs / existing evidence** | `src/openjarvis/memory/`; `C:/Users/i7/.openjarvis/config.toml`; `C:/Users/i7/.openjarvis/memory.db`; memory testlari. |
| **Likely files / modules** | `memory/store.py`; `memory/recall.py`; `memory/extractor.py`; `memory/service.py`; `memory/request_context.py`; `tests/memory/`. |
| **Technical tasks** | 1) Store backend va DB path’ni tekshirish; 2) CLI stats probe; 3) recall/extraction testlarini kuzatish; 4) live step memory `used` holatini tekshirish; 5) retention/provenance kamchiliklarini qayd etish. |
| **Interfaces / contracts** | Memory store API; recall query; extracted fact; request context block. |
| **Security / safety constraints** | Memory DB mazmuni chat’ga chiqarilmaydi; probe’lar statistik/read-only; secret faktlar log’ga yozilmaydi. |
| **Acceptance criteria** | Config memory enabled/local; `memory stats` exit 0; recall testlari o‘tadi; live step’da memory ishlatilgani ko‘rinadi; DB path aniq. |
| **Verification / tests** | `memory stats`; memory suite (oldingi hisobotda 269+); live request trace; config parse. |
| **Required evidence / artifacts** | `memory stats` exit 0; config `enabled=true`, backend `local`; step memory `used=true`; blueprint 4.2 jadvali. |
| **Risks & mitigation** | Extraction sifati modelga bog‘liq; noto‘g‘ri fakt saqlanishi. Mitigation: provenance va foydalanuvchi review/delete. |
| **Rollback / recovery** | Read-only verification; DB o‘zgartirilmagan. Extraction muammosi aniqlansa keyingi mission’da flag orqali o‘chiriladi. |

### 13.10 OJ-P3-M02 — Context/goals/tasks/ops integration evidence

**Phase:** Phase 3 · **Status:** `DONE` · **Priority:** Medium

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P3-M02 |
| **Title** | Context/goals/tasks/ops integration evidence |
| **Phase** | Phase 3 |
| **Priority** | Medium |
| **Status** | DONE |
| **Objective** | Context, goals, tasks va ops modullarining CLI va service darajasida ishlashini read-only probe bilan tasdiqlash. |
| **User / product value** | Rejalashtirish va kuzatish qatlamlari mavjudligini isbotlash; keyingi ish oqimlari uchun asos. |
| **In scope** | `context status`; `goals --json list`; `task list`; `ops status`; tegishli service va store’lar. |
| **Out of scope** | Yangi goal/task yaratish yoki o‘chirish; avtomatik task bajarish; real foydalanuvchi rejalarini o‘zgartirish. |
| **Dependencies** | OJ-P3-M01 |
| **Inputs / existing evidence** | `src/openjarvis/context/`; `goals/`; `tasks/`; `ops/`; `cli/*_cmd.py`; oldingi read-only probe natijalari. |
| **Likely files / modules** | `context/engine.py`; `goals/service.py`; `tasks/service.py`; `ops/service.py`; `cli/context_cmd.py`; `cli/goals_cmd.py`; `cli/task_cmd.py`; `cli/ops_cmd.py`. |
| **Technical tasks** | 1) Har command’ning read-only probe’ini ishga tushirish; 2) exit code va JSON parse’ni tekshirish; 3) service/store dependency’larini kuzatish; 4) evidence’ni hujjatga kiritish; 5) kamchiliklarni texnik qarzga yozish. |
| **Interfaces / contracts** | CLI JSON chiqishi; goal/task/ops service API; context engine query. |
| **Security / safety constraints** | Faqat read-only listing/status; foydalanuvchi ma’lumotlari o‘zgartirilmaydi; chiqishda secret/PII filtrlanadi. |
| **Acceptance criteria** | To‘rtala probe exit 0; JSON format parse bo‘ladi; service entry point’lar mavjud; cheklovlar hujjatlashtirilgan. |
| **Verification / tests** | `python -m openjarvis.cli context status`; `goals --json list`; `task list`; `ops status`; JSON parse. |
| **Required evidence / artifacts** | Probe exit code loglari; CLI chiqish sample’lari (secret’siz); blueprint 4.2 jadvali. |
| **Risks & mitigation** | Bo‘sh ro‘yxat “ishlamayapti” yoki “hammasi tayyor” deb noto‘g‘ri talqin qilinishi. Mitigation: exit code va service mavjudligini alohida qayd etish. |
| **Rollback / recovery** | Read-only mission; o‘zgartirish yo‘q. Probe loglarini olib tashlash mumkin. |

### 13.11 OJ-P4-M01 — Computer engine planner/safety/approval verification

**Phase:** Phase 4 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P4-M01 |
| **Title** | Computer engine planner/safety/approval verification |
| **Phase** | Phase 4 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Computer Engine planning, safety classification, approval va isolated execution zanjirini isbotlash. |
| **User / product value** | Desktop boshqaruvi oldindan tasodifiy yoki ruxsatsiz amal qilmasligini kafolatlash. |
| **In scope** | `ComputerEngine`; safety; unknown primitive; `file_write` approval; read-only CLI status/windows; oldingi Notepad E2E evidence. |
| **Out of scope** | Yangi desktop primitive; real foydalanuvchi faylini o‘zgartirish; approval’siz interaktiv click/type. |
| **Dependencies** | OJ-P2-M01 |
| **Inputs / existing evidence** | `src/openjarvis/computer/`; `tests/computer/`; `tools/approval_store.py`; oldingi Notepad E2E hisoboti. |
| **Likely files / modules** | `computer/engine.py`; `computer/planner.py`; `computer/safety.py`; `computer/observer.py`; `computer/store.py`; `computer/files.py`; `tests/computer/`. |
| **Technical tasks** | 1) Read-only CLI probe’larni bajarish; 2) unknown primitive safety testini tekshirish; 3) `file_write` approval probe’ini isolated home’da bajarish; 4) Notepad E2E evidence’ni qayta ko‘rish; 5) safety policy chegaralarini yozish. |
| **Interfaces / contracts** | Computer primitive schema; safety classification; pending action/approval; observation/receipt. |
| **Security / safety constraints** | Unknown primitive `BLOCKED`; `file_write` `AWAITING_APPROVAL`; isolated `OPENJARVIS_HOME`; real user fayllariga tegmaydi. |
| **Acceptance criteria** | Unknown primitive blocked (`max_safety_level=3`); `file_write` approval pending; computer testlari 0 failed; read-only CLI exit 0; oldingi E2E evidence mavjud. |
| **Verification / tests** | `python -m openjarvis.cli computer status/windows`; M4 targeted suite (1368 passed, 13 skipped); planner/safety tests; isolated plan probe. |
| **Required evidence / artifacts** | M4 targeted natijasi; `BLOCKED` va `AWAITING_APPROVAL` probe yozuvlari; oldingi Notepad open/type/save/reopen/readback evidence. |
| **Risks & mitigation** | Interaktiv UIA elementlari o‘zgarishi; stale ID. Mitigation: keyingi mission’da re-observe/retry. |
| **Rollback / recovery** | Verification mission; source o‘zgartirilmagan. Isolated test home tozalanadi. |

### 13.12 OJ-P4-M02 — Desktop UIA grounding, stale-ID recovery & retry policy

**Phase:** Phase 4 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P4-M02 |
| **Title** | Desktop UIA grounding, stale-ID recovery & retry policy |
| **Phase** | Phase 4 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Interaktiv desktop plan’larda stale element ID va fokus o‘zgarishlariga chidamli re-observe/retry mexanizmini joriy etish. |
| **User / product value** | Ko‘p qadamli desktop vazifalarni qayta-qayta muvaffaqiyatsiz bo‘lishini kamaytirish. |
| **In scope** | Element grounding error handling; re-observe; bounded retry; action oldidan fokus tekshiruvi; receipt’da retry sababi. |
| **Out of scope** | Yangi UIA kutubxonasi o‘rnatish; ko‘r-klik fallback; approval chegaralarini bo‘shashtirish; real foydalanuvchi oynalarida test. |
| **Dependencies** | OJ-P4-M01 |
| **Inputs / existing evidence** | `computer/observer.py` `ElementGroundingError`; `tools/desktop.py`; oldingi probe click/type bir marta fail → repeat pass kuzatuvi; computer testlari. |
| **Likely files / modules** | `computer/observer.py`; `computer/executor.py` (yoki mavjud action bajaruvchi); `tools/desktop.py`; `tests/computer/test_observer.py`; `tests/computer/test_engine.py`. |
| **Technical tasks** | 1) Stale ID holatlarini takrorlaydigan isolated test yozish; 2) observation cache invalidation qo‘shish; 3) bounded re-observe/retry siyosatini belgilash; 4) retry sababini trace/receipt’ga yozish; 5) not-topilsa `BLOCKED` qaytarish; 6) regressiya testlarini ishga tushirish. |
| **Interfaces / contracts** | `DesktopObserver.observe()`; grounded element; action retry contract; receipt status. |
| **Security / safety constraints** | Retry faqat observation yangilangandan keyin; noto‘g‘ri elementga taxminiy click yo‘q; approval qilingan plan hash o‘zgarmaydi. |
| **Acceptance criteria** | Stale ID testi oldin fail, keyin pass; retry soni bounded; muvaffaqiyatsiz grounding `BLOCKED`/`not_verified`; mavjud computer testlari 0 failed. |
| **Verification / tests** | 7 ta fail-before test (stale-ID, reindexed wrong identity, bounded retry, `BLOCKED`/`not_verified`, focus precheck) → pass; targeted observer/engine 13 passed; `pytest tests/computer` 277 passed / 2 skipped; desktop tools 236 passed; `tests/tools` 1932 passed / 30 skipped; isolated fail→recover probe `PROBE_OK` (simulated fixture). |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P4-M02/20261223-095831/` — `test_diff.patch`, pytest loglari, `isolated_probe.log`, `retry_policy.md`, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`. |
| **Risks & mitigation** | Retry halqa yoki noto‘g‘ri elementga amal. Mitigation: max attempts, observation timestamp, plan hash tekshiruvi. |
| **Rollback / recovery** | Retry yo‘lini flag bilan o‘chirish; eski single-attempt xulqiga qaytish. Kod diff backup’dan tiklanadi. |

### 13.13 OJ-P5-M01 — Vision capture/OCR/provider verification

**Phase:** Phase 5 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P5-M01 |
| **Title** | Vision capture/OCR/provider verification |
| **Phase** | Phase 5 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Screen capture, OCR, lokal vision provider va `vision_screen` tool’ining ishlashini tasdiqlash. |
| **User / product value** | Kompyuter ekranini tushunish va UI elementlarini vizual tekshirish imkoniyati. |
| **In scope** | Capture 1920×1080; OCR qatorlari; provider; CLI `vision status`; 64 vision testi; tool mavjudligi. |
| **Out of scope** | Yangi OCR model o‘rnatish; ekran yozib olish (video); bulutli vision API’ga majburiy bog‘lanish. |
| **Dependencies** | OJ-P2-M01 |
| **Inputs / existing evidence** | `src/openjarvis/vision/`; `tools/vision_tools.py`; `tests/vision/`; oldingi acceptance capture/OCR evidence. |
| **Likely files / modules** | `vision/capture.py`; `vision/ocr.py`; `vision/provider.py`; `vision/service.py`; `tools/vision_tools.py`; `tests/vision/`. |
| **Technical tasks** | 1) Vision testlarini ishga tushirish; 2) capture o‘lchami va OCR qatorlarini qayd etish; 3) CLI status probe; 4) tool ro‘yxatida `vision_screen` mavjudligini tekshirish; 5) sekinlik va OCR sifat cheklovlarini yozish. |
| **Interfaces / contracts** | Capture result (image metadata); OCR text lines; vision provider response; tool result receipt. |
| **Security / safety constraints** | Capture faqat foydalanuvchi so‘roviga binoan; vaqtinchalik rasmlar lokal; maxfiy ekran mazmuni log’ga yozilmaydi. |
| **Acceptance criteria** | 64 vision testi 0 failed; real capture 1920×1080 va OCR 72 qator (oldingi dalil) qayd etilgan; CLI `vision status` exit 0; `vision_screen` advertised. |
| **Verification / tests** | `pytest tests/vision` (oldingi 64 passed); `python -m openjarvis.cli vision status`; live capture probe; `/v1/tools` qidiruvi. |
| **Required evidence / artifacts** | Vision test natijasi; capture/OCR o‘lchov yozuvi; CLI exit 0; `/v1/tools` ro‘yxati. |
| **Risks & mitigation** | OCR sifati fon/yorug‘likka bog‘liq; model QA sekin. Mitigation: keyingi mission’da region crop va confidence. |
| **Rollback / recovery** | Verification mission; source o‘zgartirilmagan. Capture fayllari lokal va auditdan keyin tozalanadi. |

### 13.14 OJ-P5-M02 — Vision latency & reliability hardening

**Phase:** Phase 5 · **Status:** `DONE` · **Priority:** Medium

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P5-M02 |
| **Title** | Vision latency & reliability hardening |
| **Phase** | Phase 5 |
| **Priority** | Medium |
| **Status** | DONE |
| **Objective** | Vision/OCR oqimida sekinlikni kamaytirish va ishonchlilikni oshirish: region crop, OCR-first va timeout. |
| **User / product value** | Screen understanding’ni amaliy foydalanish uchun tezroq va barqarorroq qilish. |
| **In scope** | Latency benchmark; region crop; OCR confidence; timeout/retry; model QA oldidan OCR-first; xotira va CPU o‘lchovi. |
| **Out of scope** | Yangi model yuklab olish; GPU’ga majburiy offload; bulutli vision’ni default qilish. |
| **Dependencies** | OJ-P5-M01, OJ-P12-M01 |
| **Inputs / existing evidence** | Vision testlari; oldingi ~129.75 s QA o‘lchovi; `vision/capture.py`, `ocr.py`, `service.py`; M6 performance baseline. |
| **Likely files / modules** | `vision/capture.py`; `vision/ocr.py`; `vision/service.py`; `vision/provider.py`; `tests/vision/`; benchmark skripti. |
| **Technical tasks** | 1) Hozirgi latency breakdown o‘lchash; 2) region crop API qo‘shish; 3) OCR-first yo‘lni tanlash mezonlarini belgilash; 4) timeout va bounded retry qo‘shish; 5) benchmark before/after olish; 6) regressiya testlarini yangilash. |
| **Interfaces / contracts** | Vision service capture/analyze API; region parametri; confidence va timeout natijasi; trace metrikalari. |
| **Security / safety constraints** | Capture scope minimal region bilan; rasm saqlash muddati qisqa; OCR matni maxfiy log’ga chiqmaydi; 4B CPU-only invariant saqlanadi. |
| **Acceptance criteria** | Vision QA latency P95 maqsad budjetda (≤120 s CPU yoki hujjatlashtirilgan chetlanish); OCR-first yo‘l test bilan tasdiqlangan; timeout’da aniq error; 64+ test 0 failed. |
| **Verification / tests** | Targeted (`tests/vision/test_latency_reliability.py`) **39 passed**; vision regression (`tests/vision`, `tests/test_vision_system.py`, `tests/cli/test_ask_vision.py`, `tests/tools/test_open_app_and_screen_vision.py`, `tests/speech/test_vision_intent.py`, `tests/test_vision.py`) **136 passed**; mavjud vision testlari baseline 97 passed; ruff `All checks passed!` (`--ignore E501`, loyiha konvensiyasi); py_compile rc 0; probe `probe_vision_latency.py` **PROBE_OK 11/11 check** — real `capture_screen` full vs 640x480 region (timing only), real OCR confidence/lines (text saqlanmadi), simulyatsiya qilingan OCR-first/timeout/bounded-retry; VLM live QA **NOT VERIFIED** (Ollama `/api/ps` bo‘sh, model yuklanmagan); CPU-only P95 target ≤120 s — real lokal komponentlar PASS, M6 baseline 129.75 s (+8.1%) hujjatlashtirilgan chetlanish. |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P5-M02/20261223-080609/` — `preflight.json`, `pytest_before_existing.txt`, `pytest_targeted.txt`, `pytest_vision_regression.txt`, `probe_vision_latency.py`, `vision_benchmark.json`, `probe_result.json`, `probe.log`, `ruff.txt`, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`; config SHA-256 o‘zgarmagan. |
| **Risks & mitigation** | Crop noto‘g‘ri mintaqani kesishi; model sifati pasayishi. Mitigation: fallback full-screen, confidence threshold, A/B test. |
| **Rollback / recovery** | Yangi region/OCR-first yo‘lni flag bilan o‘chirib eski capture→QA yo‘lini tiklash. |

### 13.15 OJ-P6-M01 — Playwright browser automation verification

**Phase:** Phase 6 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P6-M01 |
| **Title** | Playwright browser automation verification |
| **Phase** | Phase 6 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Real Chromium orqali navigate/read/click/type/fill/extract/screenshot/search oqimlarini tasdiqlash. |
| **User / product value** | Veb vazifalarni desktop brauzerda ishonchli bajarish va approval/xavfsizlik bilan chegaralash. |
| **In scope** | `tests/tools/test_browser_live.py`; browser integration suite; `browser.py`; safety; real Chromium ishlashi; 28 live test. |
| **Out of scope** | Browser extension bridge yaratish; bulutli browser xizmati; approval’siz xavfli click/type. |
| **Dependencies** | OJ-P2-M01 |
| **Inputs / existing evidence** | `src/openjarvis/tools/browser*.py`; `tests/tools/test_browser_live.py`; `tests/integration/`; oldingi M3 natijalari. |
| **Likely files / modules** | `tools/browser.py`; `tools/browser_intelligence.py`; `tools/browser_axtree.py`; `tools/browser_safety.py`; `tests/tools/test_browser_live.py`; `tests/integration/`. |
| **Technical tasks** | 1) Live Playwright testlarini ishga tushirish; 2) browser suite’ni ishga tushirish; 3) real action turlarini ro‘yxatga olish; 4) 0 failed/skip sabablarini qayd etish; 5) extension bridge yo‘qligini mahsulot chegarasi sifatida hujjatlashtirish. |
| **Interfaces / contracts** | Browser tool schema; Playwright page actions; AX tree/extraction result; approval gate. |
| **Security / safety constraints** | Xavfli click/type approval talab qiladi; browser profile va credential’lar log’ga chiqmaydi; testlar isolated browser context’da. |
| **Acceptance criteria** | Live testlar 28 passed; browser suite 330 passed, 1 skipped; real Chromium ishlaydi; `browser` tool live `/v1/tools` ro‘yxatida. |
| **Verification / tests** | `pytest tests/tools/test_browser_live.py` (28 passed, 47.69 s); browser suite (330 passed, 1 skipped, 67.92 s); M5 GUI 7-route check. |
| **Required evidence / artifacts** | M3 test natijalari; tool ro‘yxati; M5 GUI 0 error loglari; blueprint 4.2 jadvali. |
| **Risks & mitigation** | Tashqi sayt sekin/o‘zgaruvchan; Playwright timeout. Mitigation: local test sahifalar, retry, timeout sozlamalari. |
| **Rollback / recovery** | Verification mission; source o‘zgartirilmagan. Playwright test artefaktlari (screenshot/trace) tozalanadi. |

### 13.16 OJ-P6-M02 — File/workspace/app automation safety hardening

**Phase:** Phase 6 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P6-M02 |
| **Title** | File/workspace/app automation safety hardening |
| **Phase** | Phase 6 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Fayl, workspace va ilova avtomatizatsiyasida symlink/path traversal, atomic write va workspace boundary nazoratini kuchaytirish. |
| **User / product value** | Foydalanuvchi fayllarini tasodifiy yoki ruxsatsiz o‘zgartirishdan himoya qilish. |
| **In scope** | `_safe_file_write.py`; `_workspace.py`; `_paths.py`; `computer/files.py`; `security/file_policy.py`; path traversal/symlink testlari; read-back verification. |
| **Out of scope** | Workspace tashqarisidagi fayllarni ruxsat bilan yozish feature’i; bulut sync; real foydalanuvchi fayllarida test. |
| **Dependencies** | OJ-P6-M01, OJ-P4-M01 |
| **Inputs / existing evidence** | Mavjud file/workspace safety testlari; isolated `file_write` approval probe; `security/file_policy.py`; config workspace sozlamalari. |
| **Likely files / modules** | `tools/_safe_file_write.py`; `tools/_workspace.py`; `tools/_paths.py`; `computer/files.py`; `security/file_policy.py`; `tests/tools/test_safe_file_write.py`; `tests/security/`. |
| **Technical tasks** | 1) Path normalization va allowlist tekshiruvini audit qilish; 2) symlink/traversal testlari qo‘shish; 3) atomic write va read-back tasdiqlash; 4) approval plan hash bilan bog‘lanishini tekshirish; 5) xatoda original fayl saqlanishini test qilish; 6) regressiya suite’ini ishga tushirish. |
| **Interfaces / contracts** | Safe write API; workspace allowlist; path policy result; approval pending action; verification receipt. |
| **Security / safety constraints** | Workspace tashqarisi `BLOCKED`; symlink orqali chiqish bloklanadi; write oldidan approval; read-back muvaffaqiyatsiz bo‘lsa `not_verified`. |
| **Acceptance criteria** | Traversal/symlink testlari blocked; workspace ichidagi write isolated testda success + read-back; approval’siz write bajarilmaydi; mavjud file testlari 0 failed. |
| **Verification / tests** | Fail-before 7 failed, 4 passed, 1 skipped -> keyin 11 passed / 1 skipped (Windows symlink yaratish host ruxsati yo‘qligi sababli halol skip); targeted file/workspace subset 191 passed / 53 skipped; `pytest tests/computer` 277 passed / 2 skipped; `tests/tools` 1943 passed / 31 skipped; `tests/security` 1085 passed / 52 skipped; isolated probe `BLOCKED_SUCCESS_PROBE_OK` (simulated fixture). |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/` — `test_diff.patch`, pytest loglari, `blocked_success_probe.log`, `approval_pending.json`, `receipt_check.json`, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`. |
| **Risks & mitigation** | Windows path case/junction farqlari. Mitigation: `Path.resolve()` va realpath asosidagi testlar; allowlist root tekshiruvi. |
| **Rollback / recovery** | Yangi tekshiruvlar regressiya keltirsa, feature flag orqali eski yo‘lga qaytish emas — xavfsizlik tekshiruvini tuzatish ustuvor; kod backup’dan tiklanadi. |

### 13.17 OJ-P7-M01 — Orchestration planner/coordinator verification

**Phase:** Phase 7 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P7-M01 |
| **Title** | Orchestration planner/coordinator verification |
| **Phase** | Phase 7 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Ko‘p qadamli plan tuzish, dependency, dispatch, verification va synthesis zanjirini test va live dalil bilan tasdiqlash. |
| **User / product value** | Murakkab topshiriqlarni ishonchli bo‘laklarga ajratish va natijani tekshirish. |
| **In scope** | `TaskPlanner`, `Plan`, `PlanStep`; `OrchestrationCoordinator`; permissions; durable state; verification; calculator live receipt. |
| **Out of scope** | Yangi planning algorithm; parallel execution; model routing siyosatini o‘zgartirish. |
| **Dependencies** | OJ-P1-M01, OJ-P2-M01 |
| **Inputs / existing evidence** | `tests/orchestration/`; `orchestration/` 15 fayl; M6 calculator live natijasi; oldingi orchestration testlari. |
| **Likely files / modules** | `orchestration/planner.py`; `orchestration/coordinator.py`; `orchestration/permissions.py`; `orchestration/durable.py`; `orchestration/consistency.py`; `tests/orchestration/`. |
| **Technical tasks** | 1) Planner format va parse yo‘lini tekshirish; 2) coordinator step dispatch va verification oqimini kuzatish; 3) orchestration suite’ni ishga tushirish; 4) live calculator tool so‘rovida `verified_tools` va receipt’ni tekshirish; 5) cheklovlarni yozish. |
| **Interfaces / contracts** | `Plan`/`PlanStep`; `StepOutcome`; `OrchestrationResult`; tool receipt; durable checkpoint. |
| **Security / safety constraints** | Tool step’lari permission va approval’dan o‘tadi; unknown/high-risk step bloklanadi; live test isolated yoki read-only tool bilan. |
| **Acceptance criteria** | 479 orchestration test passed; live calculator `verified_tools=1`, `tool_evidence=verified`; plan→step→receipt zanjiri kuzatiladi; approval chegarasi buzilmagan. |
| **Verification / tests** | `pytest tests/orchestration` (479 passed, 45.63 s); live calculator API so‘rovi (99.068 s); trace/step tekshiruvi. |
| **Required evidence / artifacts** | 479 passed logi; calculator javobi va receipt; blueprint 4.2 jadvali. |
| **Risks & mitigation** | CPU prefill tufayli sekin; planner noto‘g‘ri tool tanlashi. Mitigation: verified tool evidence va consistent synthesis testlari. |
| **Rollback / recovery** | Verification mission; source o‘zgartirilmagan. Live probe loglari evidence sifatida saqlanadi. |

### 13.18 OJ-P7-M02 — Tool receipt, verification & synthesis consistency hardening

**Phase:** Phase 7 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P7-M02 |
| **Title** | Tool receipt, verification & synthesis consistency hardening |
| **Phase** | Phase 7 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Tool receipt va final javob o‘rtasidagi nomuvofiqlikni ushlash: raqamlar, manbalar, verification holati va synthesis. |
| **User / product value** | “Bajarildi” deyilgan amal aslida bajarilmagan yoki noto‘g‘ri natija bo‘lgan holatlarni oldini olish. |
| **In scope** | `core/verification.py`; `orchestration/consistency.py`; `research.py`; `relevance.py`; numeric evidence; `not_verified` holatini final javobda to‘g‘ri ko‘rsatish. |
| **Out of scope** | Yangi verification modeli o‘rnatish; tool natijalarini soxta yaxshilash; approval’siz tool chaqirish. |
| **Dependencies** | OJ-P7-M01, OJ-P9-M01 |
| **Inputs / existing evidence** | M6 calculator receipt; oldingi Notepad/desktop receipt’lari; `orchestration/consistency.py`; `core/verification.py`; research tests; oldingi mission `OJ-P6-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/`. |
| **Likely files / modules** | `core/verification.py`; `orchestration/consistency.py`; `orchestration/research.py`; `orchestration/relevance.py`; `tests/orchestration/test_consistency.py`; `tests/orchestration/test_receipts.py`. |
| **Technical tasks** | 1) Receipt statuslarini final javob bilan bog‘lash qoidalarini yozish; 2) raqamli synthesis mismatch testlari qo‘shish; 3) `verified_tools=0` holatida da’vo qilinmasligini tekshirish; 4) research manba va claim consistency testlarini kuchaytirish; 5) trace’da evidence ko‘rinishini ta’minlash. |
| **Interfaces / contracts** | `ToolResult` receipt; `VerifiedNumericOutputs`; synthesis check; research claim/source model; final response evidence maydonlari. |
| **Security / safety constraints** | Verification fail bo‘lsa `not_verified`/`failed` yashirilmaydi; foydalanuvchiga soxta muvaffaqiyat ko‘rsatilmaydi; evidence’da secret yo‘q. |
| **Acceptance criteria** | Mismatch testlari fail→pass; calculator va noto‘g‘ri receipt testlari 0 failed; final javobda evidence statusi aniq; regression 0 failed. |
| **Verification / tests** | Fail-before 16 failed / 3 passed -> keyin 19 passed (`tests/orchestration/test_receipts.py`, 9.00 s); regression subset 159 passed (16.90 s); `tests/orchestration tests/traces` 618 passed (94.38 s); isolated receipt/consistency probe `PROBE_OK` (simulated fixture: unverified/forged claim caveat, real receipt caveat’siz, summary limitation, trace evidence); ruff `--ignore E501` All checks passed; py_compile rc 0. |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/` — `test_diff.patch`, pytest loglari, `probe_receipt_consistency.py` + `.log` (`PROBE_OK`, simulated), `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`. |
| **Risks & mitigation** | Juda qattiq verification foydali javobni bloklashi. Mitigation: `not_verified` yorlig‘i bilan javob berish, lekin “verified” demaslik. |
| **Rollback / recovery** | Yangi qattiq qoidalarni flag bilan yumshatish; eski receipt ko‘rsatish xulqiga qaytish, evidence saqlanadi. |

### 13.19 OJ-P8-M01 — Wake/STT/LLM/TTS/stop synthetic loop verification

**Phase:** Phase 8 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P8-M01 |
| **Title** | Wake/STT/LLM/TTS/stop synthetic loop verification |
| **Phase** | Phase 8 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Wake listener, STT, LLM javob, Kokoro TTS `bm_george`, playback va stop komandasidan iborat to‘liq voice siklini sintetik audio bilan tasdiqlash. |
| **User / product value** | Voice interaction’ning barcha bosqichlari real process’larda ishlashini isbotlash. |
| **In scope** | Wake score; confirm; faster-whisper STT; LLM javob; Kokoro TTS; playback; stop tanilishi; `wake-session.json` holati; `failures=0`. |
| **Out of scope** | Real inson mikrofoni bilan akustik acceptance; barge-in; yangi wake model o‘rnatish; voice config’ni o‘zgartirish. |
| **Dependencies** | OJ-P4-M01 |
| **Inputs / existing evidence** | `speech/_wake_listener.py`, `_wake_runtime.py`, `_voice_pipeline.py`, `_assistant_loop.py`; `faster_whisper.py`; `kokoro_tts.py`; startup VBS; M2 live natijalari. |
| **Likely files / modules** | `src/openjarvis/speech/` (36 fayl); `tests/speech/`; `C:/Users/i7/.openjarvis/wake-session.json` (read-only); `OpenJarvis Wake.vbs` (read-only). |
| **Technical tasks** | 1) Voice siklini sintetik audio bilan ishga tushirish; 2) har bosqich latency’sini qayd etish; 3) STT transkriptni tekshirish; 4) TTS voice `bm_george` ekanini tasdiqlash; 5) stop command natijasini tekshirish; 6) listener holati va failures’ni yozish. |
| **Interfaces / contracts** | Wake listener state; transcript; assistant response; TTS audio/playback; stop signal; voice diagnostics JSONL. |
| **Security / safety constraints** | `--no-keep-awake`; bitta microphone owner; real user fayllari tegmaydi; audio diagnostika maxfiy matnni log’ga chiqarmasligi kerak. |
| **Acceptance criteria** | Wake score 0.536; `wake_confirm` 7047 ms; STT 5968.99 ms; reply 10827.999 ms; TTS 3563 ms; playback 3031 ms; total 21516 ms; stop tanildi; `failures=0`; holat `STANDBY/listening`; `keep_awake=false`. |
| **Verification / tests** | Voice suite (oldingi 1299 passed, 1 skipped); M2 live synthetic cycle; `wake-session.json` parse; process command line tekshiruvi. |
| **Required evidence / artifacts** | M2 latency breakdown; STT matni “What is two plus two?”; `wake-session.json` maydonlari; listener PID 18128 (`--no-keep-awake`). |
| **Risks & mitigation** | Ambient shovqin yoki audio device o‘zgarishi. Mitigation: keyingi mission’da real-mic acceptance va false-trigger metriklari. |
| **Rollback / recovery** | Verification mission; voice config/startup o‘zgartirilmagan. Test audio va loglar audit evidence sifatida saqlanadi. |

### 13.20 OJ-P8-M02 — Real-microphone acceptance, wake tuning & barge-in

**Phase:** Phase 8 · **Status:** `DONE` · **Priority:** Medium

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P8-M02 |
| **Title** | Real-microphone acceptance, wake tuning & barge-in |
| **Phase** | Phase 8 |
| **Priority** | Medium |
| **Status** | DONE |
| **Objective** | Haqiqiy mikrofon va inson ovozi bilan wake→STT→LLM→TTS→stop siklini qabul qilish; false-trigger va barge-in xulqini sozlash. |
| **User / product value** | Voice interaction’ni haqiqiy kundalik foydalanishga tayyorlash. |
| **In scope** | Real microphone test protokoli; wake threshold/confirm sozlamalari; false wake statistikasi; barge-in/cancel; xatolik holatlari (mic busy, jim). |
| **Out of scope** | Wake modelini almashtirish; cloud STT/TTS; `--no-keep-awake` talabini olib tashlash; foydalanuvchi mikrofon sozlamalarini o‘zgartirish. |
| **Dependencies** | OJ-P8-M01, OJ-P9-M01 |
| **Inputs / existing evidence** | M2 sintetik natijalar; `wake-session.json`; `speech/_wake_listener.py`; `speech/_voice_pipeline.py`; config `wake`/`speech` maydonlari. |
| **Likely files / modules** | `speech/_wake_listener.py`; `speech/_wake_runtime.py`; `speech/_voice_pipeline.py`; `speech/_assistant_loop.py`; `speech/_wake_acceptance.py`; `observability/status_registry.py`; `cli/wake_cmd.py`; `tests/speech/test_wake_live.py`; `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`. |
| **Technical tasks** | 1) Real-mic acceptance protokoli yozildi; 2) 10+ wake/stop urinishlari uchun timestampli jadval tayyor, tarixiy 22 session / 36 wake trial / 104 turn raqamli dalilga keltirildi (yangi owner-run 10+ NOT VERIFIED); 3) false-wake proxy hisoblandi (3 = 8.33% / 2.88%); 4) threshold/confirm tekshirildi, default 0.5 va `"Yes?"` o'zgartirilmadi, sensitivity jadvali qayd etildi; 5) barge-in/stop-over-reply testlari qo'shildi; 6) mic busy `DEGRADED` (event/persist/probe/CLI) va silent capture amalga oshirildi. |
| **Interfaces / contracts** | Wake score/threshold; listening state; cancel/stop signal; TTS playback state; diagnostics event. |
| **Security / safety constraints** | Mikrofon faqat wake listener tomonidan; `--no-keep-awake`; audio yozuvlari minimal va lokal; maxfiy suhbat log’ga yozilmaydi; config o‘zgarishi backup bilan. |
| **Acceptance criteria** | Tarixiy owner-run real-mic: 22 session, 36 wake trial, 104 turn (score 0.522–0.996, 0 < 0.5); false-wake proxy 3 (8.33% wake / 2.88% turn); stop/barge-in `stop_commands=1`, `stop_classification="stop"`, clean end; mic unavailable `DEGRADED` (`failed`+`degraded`, `failures=0`); silent capture empty-capture; `keep_awake=false`; **yangi 10+ owner-run real-mic trials NOT VERIFIED** (owner-consent gate). |
| **Verification / tests** | Targeted `tests/speech/test_wake_live.py` **21 passed**; regression `tests/speech tests/observability tests/cli/test_wake_cmd.py` **1425 passed, 1 skipped**; probe `PROBE_OK` **11/11** (simulated listener/capture/TTS; real mic ochilmadi); `ruff` All checks passed; py_compile rc 0. |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P8-M02/20261223-083608/` — `preflight.json`, `historical_diagnostics_summary.json`, `acceptance_trials_table.json`, `acceptance_table.md`, `probe_wake_acceptance.py`, `probe_result.json`, `probe.log`, `pytest_targeted.txt`, `pytest_wake_regression.txt`, `ruff.txt`, `acceptance.md`, `MISSION_REPORT.md`, `commands.log`, `post-state.json`, `run-summary.json`, `bp_render_checks.json`, `final_validation.json`, `manifest.json`; protocol `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`. |
| **Risks & mitigation** | Yangi 10+ owner-run real-mic trials bajarilmadi (egasi ishtiroki talab qilinadi); false-wake proxy jim qolgan foydalanuvchini haqiqiy false trigger'dan ajratmaydi; mic busy/stop-over-reply real qurilmada emas, fake edges bilan tekshirildi. Mitigation: threshold 0.5/confirm `"Yes?"` saqlangan, `--threshold` faqat explicit per-session, owner-run protokoli tayyor. |
| **Rollback / recovery** | Threshold/confirm va config o'zgarmagan; `_wake_runtime.py` degraded maydonlari, `_assistant_loop.py` degraded emit, `probe_wake` DEGRADED shoxi, `wake_cmd.py` degraded maydonlari hamda `_wake_acceptance.py` + testlarni olib tashlash; tarixiy `failed`/`ERROR` xulqi saqlanadi. |

### 13.21 OJ-P9-M01 — Approval/plan-hash/permission boundary verification

**Phase:** Phase 9 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P9-M01 |
| **Title** | Approval/plan-hash/permission boundary verification |
| **Phase** | Phase 9 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Riskli amallar approval’siz bajarilmasligini, approval plan hash bilan bog‘lanishini va permission chegaralari ishlashini tasdiqlash. |
| **User / product value** | Desktop, file va tashqi amallar ustidan foydalanuvchi nazoratini kafolatlash. |
| **In scope** | `security/confirmation.py`; `tools/approval_store.py`; `server/approval_routes.py`; `orchestration/permissions.py`; pending/approve/reject; isolated probe’lar. |
| **Out of scope** | Yangi auth provider; approval UI’ni qayta yozish; policy’ni bo‘shashtirish; real approval’larni avtomatik tasdiqlash. |
| **Dependencies** | OJ-P2-M01, OJ-P7-M01 |
| **Inputs / existing evidence** | `src/openjarvis/security/`; approval route’lari; M4 isolated `file_write` probe; oldingi approval/reject live evidence. |
| **Likely files / modules** | `security/confirmation.py`; `security/capabilities.py`; `tools/approval_store.py`; `server/approval_routes.py`; `orchestration/permissions.py`; `tests/security/`. |
| **Technical tasks** | 1) Approval pending ro‘yxatini tekshirish; 2) isolated riskli plan yaratib `AWAITING_APPROVAL` olish; 3) approve/reject oqimini tekshirish; 4) plan hash o‘zgarsa approval bekor bo‘lishini tekshirish; 5) permission/unknown tool testlarini ko‘rish; 6) cheklovlarni qayd etish. |
| **Interfaces / contracts** | Pending action; plan hash; approve/reject endpoint; permission enforcer; audit log. |
| **Security / safety constraints** | Real foydalanuvchi fayllariga ta’sir yo‘q; testlar isolated home; approve faqat bir xil plan hash uchun; reject amal bajarilmasligi shart. |
| **Acceptance criteria** | `/v1/approvals/pending` ishlaydi; isolated `file_write` `AWAITING_APPROVAL`; reject bajarilmaydi; o‘zgargan plan hash qayta approval talab qiladi; security testlari 0 failed. |
| **Verification / tests** | Isolated plan probe (`max_safety_level=3`, `AWAITING_APPROVAL`); live `GET /v1/approvals/pending` count 0; `pytest tests/security` subset; approval route probe. |
| **Required evidence / artifacts** | Pending/approval JSON; plan hash; reject probe logi; security test natijalari; blueprint 4.2 jadvali. |
| **Risks & mitigation** | Approval TTL yoki replay himoyasi to‘liq audit qilinmagan bo‘lishi. Mitigation: keyingi security hardening mission’ida test qilinadi. |
| **Rollback / recovery** | Verification mission; source/policy o‘zgartirilmagan. Test pending action’lari isolated home bilan birga tozalanadi. |

### 13.22 OJ-P9-M02 — Runtime status publisher & honest UNKNOWN reporting

**Phase:** Phase 9 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P9-M02 |
| **Title** | Runtime status publisher & honest UNKNOWN reporting |
| **Phase** | Phase 9 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Komponentlar real holatini yagona status registry’ga yozadigan publisher joriy etish va doctor/GUI’da `UNKNOWN`ni to‘g‘ri ko‘rsatish. |
| **User / product value** | Foydalanuvchi qaysi komponent haqiqatan tayyor, qaysi biri tekshirilmaganini aniq ko‘radi; soxta “hammasi yashil” yo‘qoladi. |
| **In scope** | Status modeli (`READY/STANDBY/DEGRADED/FAILED/UNKNOWN`); publisher; heartbeat; doctor verifier integratsiyasi; GUI/API status exposure; stale status expiry. |
| **Out of scope** | Yangi monitoring serveri o‘rnatish; cloud telemetry; doctor’dagi barcha WARN’ni yashirish; optional engine’larni soxta READY qilish. |
| **Dependencies** | OJ-P9-M01 |
| **Inputs / existing evidence** | `observability/`; `cli/doctor_cmd.py`; `m8_doctor.json` (75 check: 19 ok, 53 warn, 3 info); `server/routes.py`; `frontend/` settings/dashboard. |
| **Likely files / modules** | `observability/status_registry.py` (yangi yoki mavjud); `observability/`; `cli/doctor_cmd.py`; `server/routes.py`; `frontend/src/` status komponenti; `tests/observability/`. |
| **Technical tasks** | 1) Status sxemasi va timestamp/TTL’ni belgilash; 2) API, Ollama, GUI, wake, memory, browser, vision publisher’larini ulash; 3) doctor verifier’larini status registry bilan bog‘lash; 4) stale status → `UNKNOWN` qilish; 5) test va API/GUI ko‘rinishini tekshirish; 6) WARN sabablarini hujjatlashtirish. |
| **Interfaces / contracts** | `ComponentStatus {name, state, reason, updated_at, ttl}`; `/v1/status` yoki mavjud endpoint; doctor check natijasi; GUI status badge. |
| **Security / safety constraints** | Status’da secret yoki foydalanuvchi ma’lumoti yo‘q; failed sabablar sanitized; publisher crash qilsa boshqa komponentlar ishlashda davom etadi. |
| **Acceptance criteria** | Har asosiy komponent real holatni yozadi; verifier `UNKNOWN` o‘rniga dalil bo‘lsa `READY/DEGRADED/FAILED`; stale status `UNKNOWN`; doctor 0 FAIL; GUI’da holat ko‘rinadi. |
| **Verification / tests** | Yangi unit/integration testlar; doctor qayta ishga tushirish; API status probe; GUI Playwright check; stale TTL simulyatsiyasi. |
| **Required evidence / artifacts** | Status registry logi; doctor before/after; API JSON; GUI screenshot; test natijalari. |
| **Risks & mitigation** | Publisher’lar ko‘p joyda o‘zgarishi; circular dependency. Mitigation: kichik yozuv interfeysi, failure isolation, TTL. |
| **Rollback / recovery** | Publisher’ni feature flag bilan o‘chirib oldingi doctor xulqiga qaytish; status fayllari alohida, o‘chirish xavfsiz. |

### 13.23 OJ-P10-M01 — GUI 7-route runtime verification

**Phase:** Phase 10 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P10-M01 |
| **Title** | GUI 7-route runtime verification |
| **Phase** | Phase 10 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | GUI’ning barcha asosiy route’larini real brauzerda ochib, console/page error, HTTP≥400 va failed request yo‘qligini tasdiqlash. |
| **User / product value** | Foydalanuvchi interfeysi asosiy sahifalarining ishlashiga ishonch. |
| **In scope** | Route’lar `/`, `/dashboard`, `/data-sources`, `/agents`, `/logs`, `/settings`, `/get-started`; Vite GUI `127.0.0.1:5173`; screenshot; network/console log. |
| **Out of scope** | Yangi UI feature; dizaynni qayta qurish; `/v1/sessions` nuqsonini tuzatish (alohida mission). |
| **Dependencies** | OJ-P1-M02 |
| **Inputs / existing evidence** | `frontend/src/App.tsx`; `frontend/package.json`; live Vite server PID 22960 port 5173; Playwright. |
| **Likely files / modules** | `frontend/src/App.tsx`; `frontend/src/components/Sidebar.tsx`; `frontend/src/pages/`; `tests/` yoki Playwright probe skripti (temp). |
| **Technical tasks** | 1) Vite server health’ini tekshirish; 2) 7 route’ni Playwright’da ochish; 3) console/page error va failed request’larni yig‘ish; 4) HTTP status’larni tekshirish; 5) screenshot’larni saqlash; 6) natijani hujjatlashtirish. |
| **Interfaces / contracts** | Browser URL route; HTTP response; console events; page error events; screenshot. |
| **Security / safety constraints** | Faqat local GUI; real foydalanuvchi hisoblari yoki maxfiy matn kiritilmaydi; network loglarida secret yo‘q. |
| **Acceptance criteria** | 7 route: 0 console error, 0 page error, 0 HTTP≥400, 0 failed request; GUI 5173 HTTP 200; screenshot evidence mavjud. |
| **Verification / tests** | Playwright route check (M5); HTTP probes; screenshot tekshiruvi; server process tekshiruvi. |
| **Required evidence / artifacts** | M5 screenshot’lar `C:/Users/i7/AppData/Local/Temp/opencode/m5_gui_views`; route/error loglari; blueprint 4.2 jadvali. |
| **Risks & mitigation** | Vite process to‘xtab qolishi; API 500 route’da ko‘rinishi mumkin. Mitigation: process health va route-specific API check. |
| **Rollback / recovery** | Verification mission; frontend kodi o‘zgartirilmagan. Probe skript va screenshot’lar temp’da saqlanadi. |

### 13.24 OJ-P10-M02 — Session API repair & canonical session-store parity

**Phase:** Phase 10 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P10-M02 |
| **Title** | Session API repair & canonical session-store parity |
| **Phase** | Phase 10 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | `/v1/sessions` va `/v1/sessions/{id}` route’larini canonical `SessionStore` bilan ulash va xato yashirilishini bartaraf etish. |
| **User / product value** | Foydalanuvchi suhbat tarixini GUI/API orqali ko‘rishi va session parity buzilmasligi; keyingi GUI session E2E uchun asos. |
| **In scope** | `server/api_routes.py` noto‘g‘ri `openjarvis.sessions.store` importini canonical `sessions/session.py` bilan almashtirish; list/get/create/delete contract; structured error; testlar. |
| **Out of scope** | Yangi session compression algoritmi; session DB migratsiyasi (agar sxema mos bo‘lsa); GUI’ni qayta dizayn qilish; boshqa API route’larni refactor qilish. |
| **Dependencies** | OJ-P10-M01, OJ-P0-M03 |
| **Inputs / existing evidence** | Live nuqson: `GET /v1/sessions` → HTTP 200 `{"sessions":[],"error":"No module named 'openjarvis.sessions.store'"}`; `/v1/sessions/{id}` → 500; canonical store `sessions/session.py`; `tests/server/test_api_routes.py` faqat 200 tekshiradi. |
| **Likely files / modules** | `src/openjarvis/server/api_routes.py`; `src/openjarvis/sessions/session.py`; `tests/server/test_api_routes.py`; `tests/sessions/`; `frontend/src/` session iste’molchilari (kerak bo‘lsa). |
| **Technical tasks** | 1) Canonical `SessionStore` API’sini o‘qish; 2) route’larni canonical store’ga ulash; 3) mavjud bo‘lmagan session uchun 404; 4) backend xatosini 5xx structured error bilan qaytarish; 5) testlarni kuchaytirish: bo‘sh store, mavjud session, yo‘q session, create/list roundtrip; 6) live API restartdan keyin probe; 7) GUI session iste’molini tekshirish. |
| **Interfaces / contracts** | `GET /v1/sessions` → `{sessions: [...]}` (muvaffaqiyat) yoki structured error; `GET /v1/sessions/{id}` → session yoki 404; create/delete (agar mavjud bo‘lsa); canonical `SessionStore`. |
| **Security / safety constraints** | Session ma’lumotlari local; auth middleware saqlanadi; error response stack trace’ni chiqarmaydi; testlar isolated `OPENJARVIS_HOME`’da; real session fayllari o‘chirilmaydi. |
| **Acceptance criteria** | `GET /v1/sessions` error’siz muvaffaqiyatli ro‘yxat qaytaradi; mavjud session GET 200; yo‘q session 404; backend xatosi 500’da yashirilmaydi; canonical store yagona import; barcha yangi va mavjud server testlari 0 failed; live probe oldin/keyin dalili. |
| **Verification / tests** | `pytest tests/server/test_api_routes.py tests/sessions`; yangi testlar; live `GET /v1/sessions`, `GET /v1/sessions/{id}`; `Invoke-RestMethod`; API restartdan keyin probe. |
| **Required evidence / artifacts** | Before/after HTTP status va JSON; test diff; pytest natijasi; canonical store import tekshiruvi; GUI session smoke (agar mavjud bo‘lsa). |
| **Risks & mitigation** | Route javob sxemasi frontend kutganidan farq qilishi; canonical store method nomlari mos kelmasligi. Mitigation: mavjud `SessionStore` API’sini birinchi o‘qish, contract testlari. |
| **Rollback / recovery** | Faqat shu mission diff’ini qaytarish (git checkout emas — oldindan backup/commit yoki patch); live API’ni oldingi holatga restart qilish; session ma’lumotlariga migratsiya qilinmasa DB o‘zgarmaydi. |

### 13.25 OJ-P11-M01 — Channels/connectors/MCP/skills inventory verification

**Phase:** Phase 11 · **Status:** `DONE` · **Priority:** Medium

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P11-M01 |
| **Title** | Channels/connectors/MCP/skills inventory verification |
| **Phase** | Phase 11 |
| **Priority** | Medium |
| **Status** | DONE |
| **Objective** | Channels, connectors, MCP va skills modullarining mavjudligi, endpointlari va credential talablarini read-only inventarizatsiya qilish. |
| **User / product value** | Integratsiya imkoniyatlarini aniq bilish va qaysilari real ishlashi mumkinligini ajratish. |
| **In scope** | `channels/` 37 fayl; `connectors/` 41 fayl; `mcp/`; `skills/`; `/v1/channels/status`, `/v1/connectors`, `/v1/skills`, `/v1/templates`; optional dependency/credential ro‘yxati. |
| **Out of scope** | Yangi connector yozish; credential kiritish yoki OAuth oqimini real bajarish; tashqi xabarlar yuborish. |
| **Dependencies** | OJ-P2-M01 |
| **Inputs / existing evidence** | `src/openjarvis/channels/`; `connectors/`; `mcp/`; `skills/`; live API endpoint’lari; `/v1/tools` ichidagi kanal tool’lari; oldingi mission `OJ-P7-M02` evidence: `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/`. |
| **Likely files / modules** | `channels/`; `connectors/`; `mcp/`; `skills/`; `server/channel_bridge.py`; `tests/channels/`; `tests/connectors/`; docs inventarizatsiya. |
| **Technical tasks** | 1) Package/fayl inventarizatsiyasi; 2) endpointlar ro‘yxatini olish; 3) har integratsiya uchun credential/optional dependency talabini belgilash; 4) enabled/disabled holatni ajratish; 5) test mavjudligini tekshirish; 6) xulosa jadvalini docs’ga qo‘shish. |
| **Interfaces / contracts** | Channel status API; connector list; MCP loader; skills registry; tool channel adapterlari. |
| **Security / safety constraints** | Credential’lar ko‘rilmaydi/chiqarilmaydi; tashqi xizmatga yozilmaydi; OAuth real bajarilmaydi; faqat read-only ro‘yxat. |
| **Acceptance criteria** | Integratsiyalar to‘liq ro‘yxati; har biri uchun status va credential/dependency talabi; endpointlar ishlashi; real credential talab qiladiganlar `NOT VERIFIED` deb aniq belgilangan. |
| **Verification / tests** | In-process `TestClient` (real `create_app` factory; isolated temp HOME): `/v1/channels/status`, `/v1/channels`, `/v1/connectors` (27), `/v1/connectors/{id}` (27/27), `/v1/skills` 200; `agent_manager` bilan `/v1/templates` (4) va `/v1/tools` (89); live API 8000 yopiq — NOT VERIFIED. Package/fayl inventari (channels 42, connectors 41, mcp 6, skills 38/20 bundled); test fayllari 115; suite `pytest tests/channels tests/connectors tests/mcp tests/skills -q -p no:cacheprovider` -> 1948 passed, 6 skipped, 10 deselected (163.23 s, rc 0); skipped/deselected live/credential testlar NOT VERIFIED. |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/` — `INVENTORY.md`, `channels_inventory.json`, `connectors_inventory.json`, `mcp_inventory.json`, `skills_inventory.json`, `endpoints.json`, `endpoints_agent_manager.json`, `config_summary.json`, `tests_inventory.json`, `probe_summary.json`, `pytest_packages.txt`, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`. |
| **Risks & mitigation** | Integratsiyalar katta hajmda va ko‘pchiligi optional; credential yo‘qligini “buzilgan” deb noto‘g‘ri talqin qilish. Mitigation: status ustunlari aniq. |
| **Rollback / recovery** | Read-only mission; o‘zgartirish yo‘q. Inventar jadvalini yangilash yoki olib tashlash mumkin. |

### 13.26 OJ-P11-M02 — Extensibility/plugin contract & MCP pilot

**Phase:** Phase 11 · **Status:** `DONE` · **Priority:** Medium

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P11-M02 |
| **Title** | Extensibility/plugin contract & MCP pilot |
| **Phase** | Phase 11 |
| **Priority** | Medium |
| **Status** | DONE |
| **Objective** | MCP/skills orqali kengaytirishning xavfsiz contract’ini aniqlash va bitta lokal MCP pilotini approval/sandbox bilan sinash. |
| **User / product value** | OpenJarvis’ni yangi tool’lar bilan xavfsiz kengaytirish yo‘lini ochish. |
| **In scope** | Plugin/MCP manifest contract; tool schema; permission/approval; sandbox/allowlist; bitta lokal pilot; failure isolation. |
| **Out of scope** | Plugin marketplace; imzolangan third-party registry; bulutli MCP; approval chegaralarini bo‘shashtirish. |
| **Dependencies** | OJ-P11-M01, OJ-P9-M01 |
| **Inputs / existing evidence** | `mcp/loader.py`; `skills/`; `tools/mcp_adapter.py`; `recipes/`; `templates/`; channel/connector inventari; tool contract matritsasi; oldingi mission `OJ-P11-M01` inventari: `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/`. |
| **Likely files / modules** | `src/openjarvis/mcp/`; `src/openjarvis/skills/`; `tools/mcp_adapter.py`; `security/`; `tests/mcp/`; yangi pilot config (isolated); docs contract. |
| **Technical tasks** | 1) Manifest maydonlarini belgilash (nom, schema, permission, risk, version); 2) MCP loader’ni isolated pilot bilan sinash; 3) tool chaqiruvini ToolExecutor/approval’dan o‘tkazish; 4) timeout/crash isolation testi; 5) contract va cheklovlarni hujjatlashtirish. |
| **Interfaces / contracts** | MCP server manifest; tool schema; permission mapping; approval pending; failure result. |
| **Security / safety constraints** | Third-party tool untrusted; default approval/allowlist; secret env orqali; pilot lokal va isolated; tashqi tarmoq cheklangan. |
| **Acceptance criteria** | Pilot MCP tool registry’da ko‘rinadi; schema validation ishlaydi; riskli chaqiruv approval talab qiladi; server crash agentni to‘xtatmaydi; testlar 0 failed. |
| **Verification / tests** | Fail-before `pytest tests/mcp/test_plugin_contract.py` → RC 2 (`ModuleNotFoundError: openjarvis.mcp.manifest`), keyin **45 passed**; regressiya (`tests/mcp`, `tests/sdk/test_builder_mcp_cleanup.py`, `tests/server/test_mcp_tools_cache.py`, `tests/tools/test_mcp_adapter.py`, `tests/security/test_capabilities.py`) **338 passed**; broad (`tests/mcp tests/tools tests/skills tests/server/test_mcp_tools_cache.py tests/sdk/test_builder_mcp_cleanup.py tests/security/test_capabilities.py`) **2604 passed, 33 skipped, 5 deselected, 0 failed (176.48 s)**; ruff All checks passed; py_compile rc 0; real stdio pilot probe `PROBE_OK` 10/10 check (simulated local fixture; approval receipt `status=used`; crash/timeout isolation). |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P11-M02/20261223-115919/` — `pilot_manifest.json`, `pilot_config.json` (secret’siz), `pilot_server.py`, `probe_mcp_pilot.py`, `pilot_registry.json`, `approval_receipt_log.jsonl`, `pilot_result.json` (`all_passed=true`), `probe_mcp_pilot.log`, `preflight.json`, `pytest_before.txt`, `pytest_targeted.txt`, `pytest_regression.txt`, `pytest_broad.txt`, `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`; contract hujjati `docs/master_blueprint_v1.0/OPENJARVIS_PLUGIN_MCP_CONTRACT.md`; docs yangilanishi. |
| **Risks & mitigation** | Third-party server xavfsizlik riski; optional dependency yetishmasligi. Mitigation: pilot faqat lokal, untrusted default, bounded timeout. |
| **Rollback / recovery** | Pilot config va test MCP’ni o‘chirish; loader feature flag’ini o‘chirish; asosiy tool ekotizimi o‘zgarmaydi. |

### 13.27 OJ-P12-M01 — Performance baseline, P95 & regression gate

**Phase:** Phase 12 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P12-M01 |
| **Title** | Performance baseline, P95 & regression gate |
| **Phase** | Phase 12 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | Direct, SSE, planner tool, voice sintetik, browser va vision uchun takrorlanadigan benchmark va P95 regression gate yaratish. |
| **User / product value** | Performance o‘zgarishlarini o‘lchov bilan boshqarish; CPU-only foydalanuvchi tajribasini barqaror saqlash. |
| **In scope** | Benchmark skripti; warm/cold; P50/P95; prompt/token; RAM/VRAM; config timestamp; natija JSON/Markdown; CI-friendly thresholds. |
| **Out of scope** | GPU offload yoqish; 2B/9B routing o‘zgartirish; model o‘rnatish; production config’ni o‘zgartirish. |
| **Dependencies** | OJ-P1-M02, OJ-P7-M01 |
| **Inputs / existing evidence** | M6 o‘lchovlari; `bench/`; `evals/`; `telemetry/aggregator.py`; `/api/ps`; oldingi acceptance raqamlari. |
| **Likely files / modules** | `src/openjarvis/bench/`; `src/openjarvis/evals/`; `src/openjarvis/telemetry/`; benchmark skripti; `docs/master_blueprint_v1.0/OPENJARVIS_CURRENT_STATE.md`. |
| **Technical tasks** | 1) Scenario ro‘yxatini belgilash; 2) har scenario uchun 5+ takror o‘lchash; 3) P50/P95 hisoblash; 4) `/api/ps` VRAM va RAM qayd etish; 5) threshold’larni belgilash; 6) natijani JSON va jadvalga yozish; 7) regression gate’ni hujjatlashtirish. |
| **Interfaces / contracts** | Benchmark CLI; result JSON schema; telemetry endpoint; `/api/ps`; performance budget jadvali. |
| **Security / safety constraints** | Faqat local model/API; `size_vram=0` invariant tekshiriladi; config o‘zgartirilmaydi; natijada secret yo‘q. |
| **Acceptance criteria** | Har scenario uchun P50/P95 va sharoit qayd etilgan; baseline M6 raqamlari bilan solishtirilgan; VRAM 0; regression threshold ishlaydi; natijalar takrorlanadi. |
| **Verification / tests** | Benchmark skriptini 2 marta ishga tushirish; natijalarni solishtirish; `/api/ps`; `pytest` performance bo‘lmagan regressiya subset. |
| **Required evidence / artifacts** | Benchmark JSON; summary jadval; `/api/ps` snapshot; run timestamp va config hash. |
| **Risks & mitigation** | CPU throttling va fon process’lari natijani buzishi. Mitigation: run oldidan process ro‘yxati, 5+ takror, median/P95. |
| **Rollback / recovery** | Benchmark fayllarini o‘chirish; runtime/config o‘zgarmagan. Noto‘g‘ri threshold’ni tuzatish. |

### 13.28 OJ-P12-M02 — Reliability, flake recovery & full regression gate

**Phase:** Phase 12 · **Status:** `DONE` · **Priority:** High

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P12-M02 |
| **Title** | Reliability, flake recovery & full regression gate |
| **Phase** | Phase 12 |
| **Priority** | High |
| **Status** | DONE |
| **Objective** | To‘liq pytest regression’ni barqaror yakunlash, xdist flaky’larni ajratish va recovery/restart stsenariylarini tekshirish. |
| **User / product value** | Release oldidan 0 failed, 0 collection error va takrorlanadigan natijaga erishish. |
| **In scope** | To‘liq canonical suite; xdist vs standalone flaky tahlili; test isolation; service restart/recovery smoke; evidence log; timeout/parallelism sozlamalari. |
| **Out of scope** | Flaky testni o‘chirish; test coverage’ni pasaytirish; source’ni katta refactor qilish; production config’ni o‘zgartirish. |
| **Dependencies** | OJ-P12-M01, OJ-P10-M02 |
| **Inputs / existing evidence** | Oldingi full suite: 15,264 passed, 2 xdist flaky (standalone passed), 218 skipped, 288 s; M7 run 6%’da to‘xtatilgan (hujjat mission sababli); `tests/` 922 fayl. |
| **Likely files / modules** | `tests/`; `pyproject.toml`; `tests/conftest.py`; CI config (mavjud bo‘lsa); recovery testlari; regression log. |
| **Technical tasks** | 1) To‘liq suite’ni `-n auto` bilan ishga tushirish; 2) fail/flaky bo‘lsa standalone rerun; 3) test isolation va vaqtincha home tozalanishini tekshirish; 4) API/GUI/wake restart recovery smoke; 5) natijani log va JSON’ga yozish; 6) qolgan skip sabablarini tasniflash. |
| **Interfaces / contracts** | pytest marker’lari; xdist worker; test env `OPENJARVIS_HOME`; service health endpoints; test report. |
| **Security / safety constraints** | Testlar isolated home’da; live testlar marker bilan; real foydalanuvchi DB’si va config’iga yozilmaydi; parallel testlarda port to‘qnashuvi oldini olish. |
| **Acceptance criteria** | Full suite 0 failed, 0 collection error; flaky bo‘lsa standalone 0 failed va sabab yozilgan; skip’lar tasniflangan; restart recovery smoke pass; jami vaqt qayd etilgan. |
| **Verification / tests** | `pytest tests -n auto`; standalone rerun; `pytest --collect-only`; restart smoke; health probe; log parse. |
| **Required evidence / artifacts** | To‘liq pytest logi; summary satri; flaky tahlili; skip ro‘yxati; recovery smoke logi. |
| **Risks & mitigation** | Suite 90+ daqiqa davom etishi va CPU bandligi; xdist flaky. Mitigation: fon rejimida ishga tushirish, worker sonini cheklash, standalone ajratish. |
| **Rollback / recovery** | Test konfiguratsiyasi o‘zgargan bo‘lsa eski qiymatga qaytarish; test fayllari o‘chirilmaydi, faqat flaky tahlil natijasi saqlanadi. |

### 13.29 OJ-P13-M01 — Final integration scenarios A–G

**Phase:** Phase 13 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P13-M01 |
| **Title** | Final integration scenarios A–G |
| **Phase** | Phase 13 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Yakuniy mahsulotni A–G real stsenariylar bo‘yicha uchdan-uchiga tekshirish va har biri uchun receipt/evidence yig‘ish. |
| **User / product value** | Alohida komponentlar emas, foydalanuvchi kutgan to‘liq oqim ishlashini isbotlash. |
| **In scope** | A chat/voice; B desktop+file multi-step; C browser research; D memory/context; E security/approval; F GUI/API/CLI; G recovery/performance/status. |
| **Out of scope** | Yangi feature qo‘shish; test paytida real foydalanuvchi hujjatlarini o‘zgartirish; bulutli xizmatga majburiy bog‘lanish. |
| **Dependencies** | OJ-P2-M02, OJ-P4-M02, OJ-P5-M02, OJ-P6-M02, OJ-P7-M02, OJ-P8-M02, OJ-P9-M02, OJ-P10-M02, OJ-P11-M02, OJ-P12-M02 |
| **Inputs / existing evidence** | Barcha oldingi mission evidence’lari; live xizmatlar; isolated test workspace; acceptance scenario protokollari. |
| **Likely files / modules** | `docs/master_blueprint_v1.0/OPENJARVIS_CURRENT_STATE.md`; acceptance loglari; temp isolated workspace; mavjud integration testlari. |
| **Technical tasks** | 1) Har scenario uchun oldindan shart va kutilgan natijani yozish; 2) A–G ni ketma-ket isolated muhitda bajarish; 3) har qadamda trace/receipt yig‘ish; 4) fail bo‘lsa root cause va qayta test; 5) yakuniy matrix tuzish. |
| **Interfaces / contracts** | Chat/API/SSE; desktop/file primitives; browser tool; memory/context; approval endpoint; CLI/GUI; status/telemetry. |
| **Security / safety constraints** | Barcha riskli amallar approval bilan; real shaxsiy fayllar emas, isolated workspace; secret ishlatilmaydi; voice real mic acceptance alohida rozilik bilan. |
| **Acceptance criteria** | A–G stsenariylarining har biri PASS yoki aniq FAIL/BLOCKED sababi bilan; critical stsenariylarda 0 FAIL; barcha receipt/evidence saqlangan; 4B CPU-only invariant saqlangan. |
| **Verification / tests** | Bajarildi: isolated runner (`p13m01_scenarios.py`, real Ollama `qwen3.5:4b`/Chromium/Vite) A–G **7/7 PASS, 65/65 check** (A 13/13, B 11/11, C 7/7, D 9/9, E 9/9, F 8/8, G 8/8), `critical_failed=[]`, `post_state_ok` toza; targeted pytest **141 passed / 1 deselected** (97.07 s); `ruff check` All checks passed; `py_compile` rc 0; warm SSE 5606.6 ms (budget 20 000 ms, within); API restart 31.59 s; `/api/ps` `qwen3.5:4b size_vram=0`; real-mic owner-run trials NOT VERIFIED. |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/` — `runner_result.json` (overall PASS), `scenarios_matrix.json` (7/7, 65/65 check), `scenario_A..G.json`, `sse_stream.txt`, `voice_telemetry.jsonl`, `b_receipts/`, `c_screenshot.png`, `d_memory_stats.json`, `d_project_context.json`, `f_routes.json`, `f_gui_chat.png`, `f_cli_status.json`, `g_latency_samples.json`, `g_status.json`, API/GUI loglari, `preflight.json`, `post-state.json`, `pytest_targeted.txt`, `ruff.txt`, `py_compile.txt`, `p13m01_scenarios.py`, `p13m01_gui_probe.py`, `acceptance.md`, `MISSION_REPORT.md`, `run-summary.json`, `commands.log`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`; protocol `docs/architecture/OJ-P13-M01_FINAL_INTEGRATION_SCENARIOS_PROTOCOL.md`. |
| **Risks & mitigation** | Real mic yoki tashqi veb sayt o‘zgarishi; CPU sekinligi. Mitigation: local deterministic sahifa, vaqtinchalik chetlanish qayd etish, bloklovchi va bloklamaydigan natijani ajratish. |
| **Rollback / recovery** | Test faqat isolated workspace va temp fayllarda; yakunida tozalanadi. Real config/DB o‘zgartirilmaydi. |

### 13.30 OJ-P13-M02 — Final product acceptance & release sign-off

**Phase:** Phase 13 · **Status:** `DONE` · **Priority:** Critical

| Maydon | Qiymat |
|---|---|
| **Mission ID** | OJ-P13-M02 |
| **Title** | Final product acceptance & release sign-off |
| **Phase** | Phase 13 |
| **Priority** | Critical |
| **Status** | DONE |
| **Objective** | Barcha acceptance mezonlari, hujjatlar, evidence va recovery rejasi asosida v1.0 mahsulotni rasman qabul qilish yoki aniq bloklovchilar bilan rad etish. |
| **User / product value** | “Ishlaydi” degan da’voni imzolanadigan, tekshiriladigan qaror bilan yakunlash. |
| **In scope** | Final checklist; 22 blueprint bo‘limi bo‘yicha traceability; blocker ro‘yxati; release notes/changelog; final acceptance report; rollback/tayyorlik tasdig‘i. |
| **Out of scope** | Yangi implementation; blocker’larni yashirish; acceptance’siz release e’lon qilish; foydalanuvchi ma’lumotlarini o‘chirish. |
| **Dependencies** | OJ-P13-M01 |
| **Inputs / existing evidence** | A–G matrix; full regression logi; performance report; security/approval evidence; doctor/status; barcha mission tracker statuslari. |
| **Likely files / modules** | `docs/master_blueprint_v1.0/OPENJARVIS_MISSION_TRACKER.md`; `OPENJARVIS_CURRENT_STATE.md`; `OPENJARVIS_MASTER_CHANGELOG.md`; final acceptance report (docs yoki temp evidence). |
| **Technical tasks** | 1) Har phase gate’ini tekshirish; 2) blocker va risklarni tasniflash; 3) 20 maydonli mission evidence’larini solishtirish; 4) final checklistni to‘ldirish; 5) qaror: ACCEPTED yoki REJECTED/BLOCKED; 6) keyingi release rejasini yozish. |
| **Interfaces / contracts** | Mission tracker status; acceptance report; changelog; rollback runbook; release checklist. |
| **Security / safety constraints** | Final hisobotda secret yo‘q; foydalanuvchi ma’lumotlari sanitized; ochiq blocker’lar halol ko‘rsatiladi. |
| **Acceptance criteria** | Barcha critical acceptance mezonlari PASS; 0 critical blocker; full suite 0 failed; 4B CPU-only, 2B default-off, 9B explicit-only tasdiqlangan; rollback tayyor; hujjatlar bir-biriga mos. |
| **Verification / tests** | Bajarildi: checklist review; evidence cross-check (29 mission, dependency issues `[]`, refs missing `[]`); fresh full suite **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0; barge fix’dan keyin) + 7 former failing nodeid standalone rerun **7 passed / 0 failed**; speech suite **1315 passed / 1 skipped** (rc 0); real-mic post-fix diagnostics session `e8767a1b` 3 wake / 3/3 barge `stop`/`whole` / `failures=0` + owner written attestation (barge 5/5; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi — owner accepted-risk); skip tasnifi 219; 22-bo‘lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); `/api/ps` `qwen3.5:4b` (`size_vram=0`); doctor 81 check (16 ok / 62 warn / 3 info / 0 fail); status `readonly=true`, `verification` `unverified`; routing invariantlari 10/10 true; docs consistency PASS; PDF render + validation; manifest fixed-point `True`. Natija: **RELEASE ACCEPTED** (egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS, FA-20 PASS). |
| **Required evidence / artifacts** | `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` — `preflight.json`, `doctor.json`, `status.json`, `full_pytest.log`, `full_pytest_junit.xml`, `full_pytest_run.json`, `speech_pytest.log`, `speech_pytest_run.json`, `real_mic_acceptance.json`, `skip_classification.json`, `pytest_failed_rerun.txt`, `pytest_failed_rerun.json`, `traceability_22_sections.json` / `.md`, `evidence_crosscheck.json`, `post-state.json`, `final_checklist.json` / `.md`, `blockers.json`, `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `docs_consistency.json`, `commands.log`, `run-summary.json`, `acceptance.md`, `MISSION_REPORT.md`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`; helper skriptlar `p13m02_*.py`. |
| **Risks & mitigation** | Ochiq medium risklarni “critical emas” deb yengillashtirish; evidence eskirishi; blocker’larni yashirish. Mitigation: timestamp, mustaqil cross-check, blocker’lar alohida ID bilan; FA-12 `PASS` owner accepted-risk note bilan (post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi — egasi yozma tasdig‘i); full suite natijasi (0 failed) evidence bilan; release egasi yozma ruxsati bilan tasdiqlandi. |
| **Rollback / recovery** | Release accepted; evidence in-place `20261223-161200/` ichida yangilandi. Source/test o‘zgarishlari (blocker recovery: `core/registry.py`, `agents/tool_resolver.py`, `tools/approval_store.py`; Kokoro pythonw fix: `speech/kokoro_tts.py`; barge fix: `speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py`; testlar; matrix doc) alohida revert qilinishi mumkin; live config/DB/runtime policy o‘zgarmadi; evidence/docs untracked `docs/` ichida. |

---

# 14. Mission Dependency Graph

## 14.1 Grafik

```text
P0-M01 ──► P0-M02 ──► P0-M03 ───────────────────────────────┐
   │                                                         │
   └──► P1-M01 ──► P1-M02 ──► P10-M01 ──► P10-M02 ◄─────────┘
          │                                   │
          ├──► P2-M01 ──► P2-M02              │
          │      ├──► P4-M01 ──► P4-M02       │
          │      │       └──► P8-M01 ──► P8-M02
          │      ├──► P5-M01 ──► P5-M02 ◄── P12-M01
          │      ├──► P6-M01 ──► P6-M02      │
          │      └──► P11-M01 ──► P11-M02    │
          ├──► P3-M01 ──► P3-M02              │
          └──► P7-M01 ──► P7-M02 ◄── P9-M01 ──► P9-M02
                            ▲                  │
                            └── P9-M01         │
P1-M02, P7-M01 ──► P12-M01 ──► P12-M02 ◄────────┘
                                                 │
P2-M02, P4-M02, P5-M02, P6-M02, P7-M02, P8-M02, P9-M02,
P10-M02, P11-M02, P12-M02 ──► P13-M01 ──► P13-M02
```

## 14.2 Dependency ro‘yxati

| Mission ID | To‘g‘ridan-to‘g‘ri dependency’lar | Bosqich |
|---|---|---|
| OJ-P0-M01 | — | 0 |
| OJ-P0-M02 | OJ-P0-M01 | 1 |
| OJ-P0-M03 | OJ-P0-M02 | 1 |
| OJ-P1-M01 | OJ-P0-M01 | 1 |
| OJ-P1-M02 | OJ-P1-M01 | 1 |
| OJ-P2-M01 | OJ-P1-M01 | 1 |
| OJ-P2-M02 | OJ-P2-M01 | 2 |
| OJ-P3-M01 | OJ-P1-M01 | 1 |
| OJ-P3-M02 | OJ-P3-M01 | 2 |
| OJ-P4-M01 | OJ-P2-M01 | 1 |
| OJ-P4-M02 | OJ-P4-M01 | 2 |
| OJ-P5-M01 | OJ-P2-M01 | 1 |
| OJ-P5-M02 | OJ-P5-M01, OJ-P12-M01 | 3 |
| OJ-P6-M01 | OJ-P2-M01 | 1 |
| OJ-P6-M02 | OJ-P6-M01, OJ-P4-M01 | 2 |
| OJ-P7-M01 | OJ-P1-M01, OJ-P2-M01 | 2 |
| OJ-P7-M02 | OJ-P7-M01, OJ-P9-M01 | 3 |
| OJ-P8-M01 | OJ-P4-M01 | 1 |
| OJ-P8-M02 | OJ-P8-M01, OJ-P9-M01 | 3 |
| OJ-P9-M01 | OJ-P2-M01, OJ-P7-M01 | 2 |
| OJ-P9-M02 | OJ-P9-M01 | 2 |
| OJ-P10-M01 | OJ-P1-M02 | 1 |
| OJ-P10-M02 | OJ-P10-M01, OJ-P0-M03 | 2 |
| OJ-P11-M01 | OJ-P2-M01 | 1 |
| OJ-P11-M02 | OJ-P11-M01, OJ-P9-M01 | 3 |
| OJ-P12-M01 | OJ-P1-M02, OJ-P7-M01 | 2 |
| OJ-P12-M02 | OJ-P12-M01, OJ-P10-M02 | 3 |
| OJ-P13-M01 | OJ-P2-M02, OJ-P4-M02, OJ-P5-M02, OJ-P6-M02, OJ-P7-M02, OJ-P8-M02, OJ-P9-M02, OJ-P10-M02, OJ-P11-M02, OJ-P12-M02 | 4 |
| OJ-P13-M02 | OJ-P13-M01 | 4 |

## 14.3 Mantiqiy bosqichlar

| Bosqich | Mission’lar | Izoh |
|---|---|---|
| Foundation (bajarilgan) | P0-M01/M02/M03, P1-M01/M02, P2-M01/M02, P3-M01/M02, P4-M01/M02, P5-M01/M02, P6-M01/M02, P7-M01/M02, P8-M01/M02, P9-M01/M02, P10-M01/M02, P11-M01/M02, P12-M01/M02 | Asosiy oqimlar va runtime evidence mavjud |
| Immediate (keyingi) | **—** | Dependency-ready mission yo‘q; barcha 29 mission ko‘rib chiqilgan |
| Hardening | — | Barcha hardening mission'lari yopildi (P5-M02, P6-M02, P7-M02, P8-M02, P11-M02 DONE) |
| Scale/quality | P13-M01 | A–G integration (DONE) |
| Release | P13-M02 | Final acceptance va sign-off (**DONE — RELEASE ACCEPTED**; egasi yozma ruxsati; final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker) |

## 14.4 Critical path

`OJ-P0-M01 → OJ-P1-M01 → OJ-P1-M02 → OJ-P10-M01 → OJ-P10-M02 → OJ-P12-M02 → OJ-P13-M01 → OJ-P13-M02`.

`OJ-P0-M03` (backup/rollback rehearsal), `OJ-P10-M02` (session parity), `OJ-P9-M02` (runtime status honesty), `OJ-P12-M01` (performance baseline/P95 gate), `OJ-P12-M02` (full regression + recovery gate), `OJ-P2-M02` (capability/permission matrix va tool contract tests), `OJ-P4-M02` (desktop UIA grounding, stale-ID recovery va retry policy), `OJ-P6-M02` (file/workspace/app automation safety hardening), `OJ-P7-M02` (tool receipt, verification va synthesis consistency hardening), `OJ-P11-M01` (channels/connectors/MCP/skills inventory verification), `OJ-P11-M02` (extensibility/plugin contract & MCP pilot), `OJ-P5-M02` (vision latency & reliability hardening) va `OJ-P8-M02` (real-microphone acceptance, wake tuning & barge-in; yangi 10+ owner-run real-mic trials NOT VERIFIED) DONE; critical path’ning session, status, performance, reliability, contract, desktop grounding, file safety, receipt consistency, integratsiya inventari, plugin/MCP contract, vision latency va voice acceptance qismlari yopildi. `OJ-P13-M01` (final integration scenarios A–G) DONE — A–G 7/7 PASS, 65/65 check, targeted 141 passed, post-state toza; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/`. `OJ-P13-M02` (final product acceptance & release sign-off) **DONE — RELEASE ACCEPTED** (egasi yozma ruxsati; FA-12 PASS owner accepted-risk note bilan — barge-in fix + post-fix real-mic diagnostics 3/3 + egasi 5/5 tasdig‘i; fresh full suite **0 failed, 15,650 passed, 219 skipped, 0 error**, 15,869 total, rc 0; speech suite 1315 passed / 1 skipped; 7/7 former failing nodeid standalone passed; 22-bo‘lim traceability 22/22, BLOCKED 0; routing invariantlari 10/10 true; rollback tayyor); evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`, `real_mic_acceptance.json`. Hozirda dependency-ready mission yo‘q; barcha 29 mission DONE, v1.0 release accepted.

## 14.5 Graph qoidalari

1. Mission dependency’lari **DONE** bo‘lishi kerak. Agar yakka prerequisite hali `READY` bo‘lsa, mission `NEXT` deb belgilanadi, lekin u DONE bo‘lmaguncha implementation boshlanmaydi (`OJ-P13-M02` dependency `OJ-P13-M01` DONE; mission **DONE — RELEASE ACCEPTED**).
2. Circular dependency taqiqlanadi; yangi mission qo‘shilganda graph qayta tekshiriladi.
3. `PLANNED` mission’ni `READY` qilish uchun dependency evidence’si mission tracker’da yangilanadi.
4. `NEXT` faqat bitta bo‘lishi shart — hozirda `NEXT` mission yo‘q (barcha 29 mission DONE; `OJ-P13-M02` **DONE — RELEASE ACCEPTED**).
5. Dependency o‘zgarsa, mission spec’ning 10-maydoni va ushbu graph bir vaqtda yangilanadi.

---

# 15. Acceptance and Testing Framework

## 15.1 Test piramidasi

| Qatlam | Maqsad | Misol | Talab |
|---|---|---|---|
| Unit | Funksiya/klass shartnomasi | planner, safety, file policy, memory store | Tez, isolated, deterministic |
| Integration | Modullar orasidagi oqim | coordinator + tool executor; API + store | Isolated `OPENJARVIS_HOME`; real temp fayllar |
| Live/runtime | Haqiqiy xizmat bilan | Ollama chat, Playwright Chromium, voice synthetic | Opt-in marker; timestamp va evidence |
| Acceptance | Foydalanuvchi stsenariysi | A–G, GUI 7 route, voice loop | Receipt/evidence; pass/fail aniq |
| Regression | Butun suite | `pytest tests -n auto` | 0 failed, 0 collection error; flaky alohida |

## 15.2 Pytest siyosati

- Default marker: `not live and not cloud and not hub` (`pyproject.toml`). Live/cloud/hub testlari faqat explicit marker yoki isolated muhitda ishga tushiriladi.
- Testlar `tests/conftest.py` orqali vaqtinchalik `OPENJARVIS_HOME` oladi; real `C:/Users/i7/.openjarvis` test ma’lumoti sifatida ishlatilmaydi.
- `xdist` parallel ishlatilganda flaky testlar standalone qayta tekshiriladi; “passed” yoki “failed” yakuniy qarori standalone natija va log asosida.
- Suite vaqtida real foydalanuvchi fayllari, config, wake listener yoki DB o‘zgartirilmaydi.
- To‘liq suite oldingi natijasi: **15,264 passed, 2 xdist flaky (standalone passed), 218 skipped, 288 s**. Joriy M7 full run hujjat mission’i sababli 6%’da to‘xtatilgan; Phase 12 gate’ida qayta yakunlanadi.

## 15.3 Gate mezonlari

| Gate | O‘tish sharti | Bloklovchi natija |
|---|---|---|
| Mission Ready | Dependency’lar DONE; spec 20 maydon to‘liq; rollback ma’lum | Dependency ochiq |
| Mission Done | Acceptance criteria bajarilgan; testlar 0 failed; evidence saqlangan | Test fail yoki evidence yo‘q |
| Phase Done | Barcha phase mission’lari DONE yoki aniq “not applicable” asos bilan | Birorta critical mission ochiq |
| Security Gate | Approval/secret/unknown-tool testlari pass; secret scan toza | Bypass yoki secret leak |
| Performance Gate | Target budjetlar P95 bilan qayd etilgan; VRAM=0 | O‘lchovsiz da’vo yoki invariant buzilishi |
| Final Gate | A–G critical PASS; full regression 0 failed; 0 critical blocker | Critical fail yoki recovery yo‘q |

## 15.4 Acceptance scenario A–G

| ID | Stsenariy | Asosiy qadamlar | Pass mezoni |
|---|---|---|---|
| A | Chat / voice interaction | Fast-path savol; SSE javob; sintetik/real voice sikl | Javob to‘g‘ri; `agent=simple` qisqa chatda; voice stop ishlaydi; latency budjetda yoki chetlanish qayd etilgan |
| B | Desktop + file multi-step | Isolated workspace’da Notepad/ fayl ochish, yozish, saqlash, qayta o‘qish | Approval olinadi; read-back tasdiqlanadi; receipt `verified`; stale-ID recover ishlaydi |
| C | Browser research | Local/allowlist sahifada navigate, extract, source claim | Ma’lumot manba bilan; approval siyosati buzilmaydi; screenshot/receipt |
| D | Memory / context | Fakt saqlash, recall, project context, keyingi suhbatda foydalanish | Fakt lokal DB’da; recall to‘g‘ri; provenance ko‘rinadi |
| E | Security / approval | Unknown primitive, risky file write, reject/approve, plan hash o‘zgarishi | Unknown `BLOCKED`; reject bajarilmaydi; plan hash o‘zgarsa qayta approval |
| F | GUI / API / CLI parity | 7 GUI route, `/v1/sessions`, `/v1/tools`, CLI status | 0 HTTP≥400/konsol xatosi; session parity; CLI JSON exit 0 |
| G | Recovery / performance / status | API/wake restart smoke; status publisher; `/api/ps`; P95 | Service qayta tiklanadi; status `READY/DEGRADED/UNKNOWN` halol; `size_vram=0`; P95 budjetda |

## 15.5 Evidence formati

Har bir mission evidence’si quyidagi nomlash bilan saqlanadi:

```text
evidence/<mission_id>/<YYYYMMDD-HHMMSS>/
  manifest.json        # mission, timestamp, actor, env, config hash (secret'siz)
  commands.log         # ishga tushirilgan read-only/test buyruqlar (secret'siz)
  test-output.txt      # pytest yoki probe summary
  runtime-probe.json   # HTTP/CLI natijalari, secret'siz
  screenshots/         # kerak bo‘lsa
  acceptance.md        # PASS/FAIL/BLOCKED, criteria va izoh
```

## 15.6 Test muhiti matritsasi

| Muhit | Ishlatiladi | Taqiqlanadi |
|---|---|---|
| Isolated temp `OPENJARVIS_HOME` | Unit/integration, file write, approval, MCP pilot | Real user DB/config |
| Live local services | Read-only API, GUI route, voice synthetic, Ollama `/api/ps` | Secret tashqi credentiallar |
| Real microphone | `OJ-P8-M02` DONE (tarixiy real-mic + simulated); yangi owner-run 10+ trial faqat egasi roziligi bilan | Avtomatik fon testlari |
| Real desktop apps | Isolated workspace va Notepad kabi test | Foydalanuvchi hujjatlarini o‘zgartirish |

## 15.7 Acceptance natijasi qarori

- **PASS** — barcha majburiy mezonlar bajarilgan va evidence mavjud.
- **PARTIAL** — asosiy oqim ishlaydi, lekin birorta majburiy shart yoki evidence yetishmaydi.
- **FAIL** — kamida bitta majburiy mezon buzilgan yoki real nuqson tasdiqlangan.
- **BLOCKED** — tashqi dependency yoki egasi qarori kerak; sabab aniq yoziladi.

“PARTIAL” yoki “BLOCKED” hech qachon “DONE” deb hisoblanmaydi.

---

# 16. Agent Operating Protocol

## 16.1 Maqsad

Ushbu protocol har bir OpenJarvis implementation agenti uchun majburiy xulq qoidalarini belgilaydi. Asosiy tamoyil: **avval o‘qish va tekshirish, keyin kichik o‘zgartirish, so‘ng dalil bilan hisobot berish**. Agent tezlik uchun xavfsizlik, non-destructive qoida yoki evidence’ni chetlab o‘tmaydi.

> Har bir javob oxirida: “I don’t just tell you what I can do. I prove what I’ve done.” — va shu da’voni qo‘llab-quvvatlovchi aniq evidence.

## 16.2 16 ta majburiy qoida

1. **Mission ID’siz ish boshlamaslik.** Har bir topshiriq blueprint’dagi mission’ga yoki yangi aniq mission spec’iga bog‘lanadi.
2. **Avval o‘qish.** Kod, test, config va mavjud runtime holatini o‘zgartirishdan oldin tekshirish.
3. **Non-destructive Git.** `git reset`, `git clean`, `git restore`, `git checkout`, staging/commit — egasining aniq buyrug‘isiz taqiqlanadi. Dirty tree saqlanadi.
4. **Source va configni ajratish.** Mission scope’idan tashqari fayllarga tegmaslik; model routing, voice, wake, startup va Windows settings’ni asossiz o‘zgartirmaslik.
5. **Secret yo‘q.** Secret’ni chop etish, chat’ga so‘rash, faylga hardcode qilish yoki hujjatga qo‘shish taqiqlanadi. Config auditida redaction.
6. **Isolation.** Xavfli testlar va write/approval testlari vaqtinchalik `OPENJARVIS_HOME`’da; real user DB/fayllariga tegmaslik.
7. **Kichik, qaytariladigan o‘zgarish.** Bir mission — bitta aniq maqsad; katta refactor alohida mission.
8. **Reja va acceptance oldindan.** O‘zgartirishdan oldin qanday test/evidence mission’ni DONE qilishini yozish.
9. **Approval chegarasi.** Riskli amal, file write, desktop action yoki tashqi ta’sir approval’siz bajarilmaydi; policy’ni agent o‘zi pasaytirmaydi.
10. **To‘xtash qoidasi.** Dependency ochiq, unknown holat yoki test fail bo‘lsa — taxmin qilib davom etmaslik; `BLOCKED`/`FAILED` deb yozish.
11. **Evidence-first.** “Bajarildi” deyishdan oldin test, probe, log yoki screenshot olish; o‘lchovsiz performance da’vosi yo‘q.
12. **Muvaffaqiyatsizlikni yashirmaslik.** HTTP 200 ichida error, bo‘sh ro‘yxat yoki “ishladi” deb noto‘g‘ri xulosa taqiqlanadi.
13. **Regression.** Har o‘zgarishdan keyin eng arzon tegishli testlar; critical o‘zgarishda phase suite.
14. **Backup/rollback.** O‘zgartirishdan oldin qaytarish yo‘li yoziladi; destructive amal oldidan backup.
15. **Progress hisoboti.** Har bosqichda qisqa update: nima qilindi, nima tekshirildi, nima ochiq.
16. **Yakuniy hisobot.** Mission ID, o‘zgargan fayllar, test natijalari, evidence yo‘li, qolgan risklar va keyingi mission ko‘rsatiladi.

## 16.3 Mission hayotiy sikli

```text
READY → IN PROGRESS → VERIFYING → DONE
                   ↘ BLOCKED/FAILED → (tuzatish) → READY
```

| Bosqich | Agent nima qiladi | Chiqish |
|---|---|---|
| Pre-flight | Mission spec, dependency, git snapshot, service health, backup | Pre-flight yozuv |
| Plan | Kichik qadamlar, fayllar, testlar, rollback | Qisqa plan |
| Implement | Faqat scope ichida o‘zgartirish | Diff/patch |
| Verify | Unit/integration/live probe; evidence yig‘ish | Test log + evidence |
| Review | Acceptance mezonlariga solishtirish; ochiq risklar | PASS/PARTIAL/FAIL |
| Report | Mission tracker va changelog yangilash | Yakuniy hisobot |

## 16.4 Pre-flight checklist

- [ ] Mission ID va status `READY` yoki `NEXT`.
- [ ] Dependency’lar DONE yoki aniq istisno hujjatlashtirilgan.
- [ ] `git status --porcelain` snapshot olingan; dirty tree saqlanadi.
- [ ] Service health: `/health`, `/v1/info`, Ollama `/api/ps`.
- [ ] `size_vram=0`; config model `qwen3.5:4b`; `enable_fast_lane` default holati.
- [ ] Test uchun isolated `OPENJARVIS_HOME` tayyor.
- [ ] Backup/rollback yo‘li yozilgan.
- [ ] Secret ishlatilmaydi; loglar sanitized.

## 16.5 Taqiqlangan amallar

- `git reset --hard`, `git clean -fd`, `git checkout -- .`, `git restore .`, staging/commit — ruxsatsiz.
- `.env` yoki secret faylni o‘qish/chop etish; credential’ni chat’ga so‘rash.
- Real foydalanuvchi hujjatini yoki DB’sini test uchun o‘zgartirish/o‘chirish.
- Approval’siz file write/desktop action/tashqi xabar yuborish.
- Model routing invariantlarini (4B CPU-only, 2B default-off, 9B explicit-only) asossiz o‘zgartirish.
- Startup VBS, wake listener yoki voice config’ini mission scope’siz o‘zgartirish.
- Testni o‘chirish yoki skip qilib “pass” ko‘rsatish; muvaffaqiyatsizlikni yashirish.
- Boshqa agentning ochiq mission’ini ruxsatsiz o‘zgartirish.

## 16.6 Stop conditions

Agent ishni to‘xtatib `BLOCKED` deb belgilaydi, agar:

1. Mission dependency’si bajarilmagan yoki evidence yo‘q.
2. Required service (API/Ollama/GUI) ishlamayapti va scope uni tuzatishga ruxsat bermaydi.
3. Test muhiti real foydalanuvchi ma’lumotiga ta’sir qilishi mumkin.
4. Secret kerak bo‘lsa-yu, u mavjud emas yoki ochiq matnda so‘ralishi kerak bo‘lsa.
5. Model routing/voice invariantini buzish talab qilinsa.
6. Approval talab qilinadigan amal uchun approval olinmasa.
7. Test fail sababi noma’lum va taxminiy tuzatish xavfli bo‘lsa.
8. Destructive Git yoki DB amali talab qilinsa.

## 16.7 Retry va recovery qoidasi

- Retry faqat sabab tushunarli bo‘lsa va bounded (odatda ≤3) bo‘ladi.
- Har retry sababi log’ga yoziladi; bir xil xato qayta-qayta takrorlansa to‘xtash.
- Test flaky bo‘lsa standalone rerun; farq bo‘lsa flaky deb belgilanadi, “pass” deb yashirilmaydi.
- Xato o‘zgarish bo‘lsa rollback qilinadi va root cause yoziladi.
- Runtime service restart faqat zarur bo‘lsa va foydalanuvchi xizmatlariga ta’sir hisobga olingan holda.

## 16.8 Kommunikatsiya standarti

Progress update qisqa bo‘lishi kerak:

```text
Mission: OJ-P10-M02
Holat: IN PROGRESS
Qilindi: canonical SessionStore API o‘qildi; route importi aniqlandi.
Tekshirildi: pytest ... (natija).
Ochiq: live probe API restartdan keyin.
Keyingi: testni kengaytirish va live probe.
```

Yakuniy hisobotda:

```text
Mission: OJ-P10-M02 — Session API repair
Natija: PASS / PARTIAL / FAIL
O‘zgargan fayllar: ...
Verifikatsiya: <test natijasi>
Evidence: <yo‘l>
Qolgan risk: ...
Keyingi mission: ...
```

## 16.9 Hujjat va tracker yangilash

- Mission `DONE` bo‘lsa: `OPENJARVIS_MISSION_TRACKER.md` statusi, sana, evidence yo‘li yangilanadi.
- `OPENJARVIS_MASTER_CHANGELOG.md` ga o‘zgarish yoziladi.
- `OPENJARVIS_CURRENT_STATE.md` dagi tegishli subsystem statusi yangilanadi.
- Blueprint’dagi da’vo faqat yangi evidence bilan o‘zgartiriladi.
- Hujjatlar o‘rtasida mission ID, status va progress bir xil bo‘lishi shart.

---

# 17. Progress Calculation

## 17.1 Formula

Har bir mission uchun ball:

| Status | Mission score `s_m` | Izoh |
|---|---:|---|
| DONE | 100 | Acceptance evidence mavjud |
| READY | 50 | Dependency/tayyorgarlik bor, implementation yoki acceptance yo‘q |
| NEXT | 0 | Boshlanmagan (faqat prioritet belgisi) |
| PLANNED | 0 | Boshlanmagan |
| BLOCKED | 0 | Natija yo‘q; sabab alohida qayd etiladi |

Phase completion:

```text
c_i = (Σ mission score in phase i) / (mission count in phase i)
```

Umumiy weighted progress:

```text
P = Σ_i (w_i × c_i) / 100
```

Bu yerda `w_i` — phase og‘irligi (foizda), yig‘indisi 100.

## 17.2 Hozirgi hisob (v1.0 baseline)

| Phase | Weight `w_i` | Mission’lar | Phase score `c_i` | `w_i × c_i` |
|---|---:|---|---:|---:|
| P0 | 6 | 3×DONE = 300/3 | 100.00 | 6.00 |
| P1 | 8 | 2×DONE | 100.00 | 8.00 |
| P2 | 8 | 2×DONE = 200/2 | 100.00 | 8.00 |
| P3 | 8 | 2×DONE | 100.00 | 8.00 |
| P4 | 8 | 2×DONE = 200/2 | 100.00 | 8.00 |
| P5 | 7 | 2×DONE = 200/2 | 100.00 | 7.00 |
| P6 | 7 | 2×DONE = 200/2 | 100.00 | 7.00 |
| P7 | 9 | 2×DONE = 200/2 | 100.00 | 9.00 |
| P8 | 8 | 2×DONE = 200/2 | 100.00 | 8.00 |
| P9 | 7 | 2×DONE = 200/2 | 100.00 | 7.00 |
| P10 | 7 | 2×DONE = 200/2 | 100.00 | 7.00 |
| P11 | 6 | 2×DONE = 200/2 | 100.00 | 6.00 |
| P12 | 6 | 2×DONE = 200/2 | 100.00 | 6.00 |
| P13 | 5 | 2×DONE = 200/2 | 100.00 | 5.00 |
| **Jami** | **100** | **29 mission** | — | **100.00%** |

**Hozirgi weighted progress: 100.00%.** `OJ-P13-M01` `DONE` va `OJ-P13-M02` **DONE — RELEASE ACCEPTED** (P13 score 100.00; M01 DONE, M02 DONE; weighted 5.00) yakuni bo‘yicha jami 100.00% ni tashkil etadi; status taqsimoti DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0. Barcha 29 mission DONE; release egasi yozma ruxsati bilan qabul qilindi.

## 17.3 Keyingi mission ta’siri

`OJ-P13-M01` `NEXT` (0) dan `DONE` (100) ga o‘tdi: P13 score 0→50 bo‘ldi (M01 DONE, M02 NEXT) va umumiy progress:

```text
95.00 + (5 × (50 − 0) / 100) = 95.00 + 2.50 = 97.50%
```

`OJ-P13-M02` (avval `NEXT`/`BLOCKED` edi) **DONE** (100) bo‘ldi: P13 score 50→100 (ikkala mission DONE) va umumiy progress 97.50 + (5 × (100 − 50) / 100) = 97.50 + 2.50 = **100.00%**. Mission DONE bo‘lishi uchun barcha acceptance va evidence talablari bajarildi: final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker, FA-12 owner accepted-risk note bilan PASS (barge-in fix + post-fix real-mic diagnostics 3/3 + egasi 5/5 yozma tasdig‘i), fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0), speech suite 1315 passed / 1 skipped. Amaldagi qaror: **RELEASE ACCEPTED** (egasi yozma ruxsati).

## 17.4 Progress qoidalari

1. Mission statusi faqat evidence bilan o‘zgartiriladi.
2. `DONE` mission qayta ochilsa (regressiya), status `PARTIAL`/`FAILED` va ball pasayadi; tracker’da sabab yoziladi.
3. Phase vazni faqat blueprint yangi versiyasida o‘zgaradi; yig‘indi 100 bo‘lishi shart.
4. Progress foizi “mahsulot tayyorligi” emas, **rejalashtirilgan ish hajmining bajarilish darajasi**. Release qarori 20-bo‘limdagi acceptance gate bilan qabul qilinadi.
5. Hisob-kitob `OPENJARVIS_MISSION_TRACKER.md` bilan bir xil bo‘lishi shart; farq aniqlansa tracker va blueprint birga yangilanadi.

---

# 18. Known Technical Debt

## 18.1 Texnik qarz reyestri

| ID | Qarz | Dalil | Ta’sir | Mission / Phase | Prioritet |
|---|---|---|---|---|---|
| TD-01 (CLOSED) | `/v1/sessions` noto‘g‘ri `openjarvis.sessions.store` modulini import qiladi; xato HTTP 200 ichida yashirilgan | `OJ-P10-M02` da tuzatildi: canonical `sessions/session.py` store, 404/structured 500, live probe `evidence/OJ-P10-M02/20261222-201908/` | Yopildi | `OJ-P10-M02` / P10 | Critical |
| TD-02 (CLOSED) | Session route testi faqat HTTP 200’ni tekshiradi | `OJ-P10-M02`: empty store, canonical roundtrip, 404, create/get/delete, structured 500, import check testlari qo‘shildi | Yopildi | `OJ-P10-M02` / P10 | High |
| TD-03 (CLOSED) | Runtime status publisher yo‘q; doctor verifier’lari `UNKNOWN` | `OJ-P9-M02` da yopildi: yagona registry, heartbeat/probes, stale TTL → `UNKNOWN`, doctor/GUI exposure; evidence `evidence/OJ-P9-M02/20261222-204047/` | Yopildi | `OJ-P9-M02` / P9 | High |
| TD-04 (CLOSED) | Desktop UIA stale element ID bilan beqaror | `OJ-P4-M02` da yopildi: stale-ID aniqlash, cache invalidation, bounded re-observe/retry, identity guard va fokus precheck; evidence `evidence/OJ-P4-M02/20261223-095831/` | Yopildi | `OJ-P4-M02` / P4 | High |
| TD-05 | Browser extension bridge mavjud emas; faqat Playwright | `tools/browser*.py`; extension bridge kodi yo‘q | Ba’zi brauzer sessiyalari/extension integratsiyasi talab qilinsa qo‘llab-quvvatlanmaydi | Mahsulot chegarasi / P6 | Medium |
| TD-06 (CLOSED) | P95 va tizimli performance telemetriya yo‘q | `OJ-P12-M01` da yopildi: `jarvis bench perf`, 6 scenario P50/P95, 2 live run gate PASS, `/api/ps` `size_vram=0`; evidence `evidence/OJ-P12-M01/20261222-211031/` (planner/voice/browser/vision komponent-darajasida, `sse` run1 P95 budget’ning ~80% i — kuzatuvda) | Yopildi | `OJ-P12-M01` / P12 | High |
| TD-07 | SSE odatda yakuniy javobni bitta chunk qilib yuboradi | M6 SSE 5.717 s / first content 5.716 s | Foydalanuvchi token-token oqimini ko‘rmaydi | P12 / P1 keyingi hardening | Medium |
| TD-08 (CLOSED) | Full suite xdist’da 2 flaky test | `OJ-P12-M02` da yopildi: final rerun **15,400 passed, 218 skipped, 0 failed, 0 error** (13:11); 2 deterministik fast-path regression (`explicit_tools`) tuzatildi, 1 desktop cursor flake bounded 3-retry bilan mustahkamlandi; skip 218 tasniflangan; evidence `evidence/OJ-P12-M02/20261222-214009/` | Yopildi | `OJ-P12-M02` / P12 | High |
| TD-09 | Git working tree juda dirty va oldindan mavjud | `OJ-P13-M02` preflight/post-state: **718 porcelain entry: 343 modified, 375 untracked, 0 staged**; HEAD `debe666`; evidence `evidence/OJ-P13-M02/20261223-161200/` | Diff/review va rollback qiyin | `OJ-P0-M01/M03` / P0 | High |
| TD-10 | 2 ta eski EOF whitespace warning | Oldingi audit qaydi | Kosmetik; lint shovqini | P0 / keyingi cleanup | Low |
| TD-11 (MITIGATED) | Vision QA latency yuqori (~129.75 s CPU-only) | `OJ-P5-M02` da yumshatildi: region crop, OCR confidence + OCR-first fallback, bounded timeout/retry (max 2), trace timings; probe `PROBE_OK` 11/11 (real capture/OCR + simulated model); VLM live QA NOT VERIFIED (Ollama model yuklanmagan), M6 CPU-only 129.75 s (+8.1% budjetdan) hujjatlashtirilgan chetlanish; evidence `evidence/OJ-P5-M02/20261223-080609/` | Text-heavy ekranlar OCR-first bilan model chaqiruvsiz; sof VLM QA sekinligi saqlanadi | `OJ-P5-M02` / P5 | Medium |
| TD-12 (MITIGATED — accepted-risk) | Voice real mikrofon acceptance | `OJ-P8-M02`: tarixiy owner-run 22 session / 36 wake trial / 104 turn; false-wake proxy 3 = 8.33%; DEGRADED + stop-over-reply + silent capture simulated probe `PROBE_OK` 11/11; default 0.5/confirm `"Yes?"` saqlangan; `OJ-P13-M01` sintetik A stop-over-reply PASS; `OJ-P13-M02`: barge-in fix + post-fix real-mic diagnostics session `e8767a1b` 3 wake / 3/3 barge `stop`/`whole` / `failures=0` + egasi 5/5 yozma tasdig‘i va release ruxsati; **halol accepted-risk:** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED alohida qayta o‘lchanmadi (egasi avval bajarilganini yozma qayd etdi); evidence `evidence/OJ-P8-M02/20261223-083608/`, `evidence/OJ-P13-M02/20261223-161200/`, `real_mic_acceptance.json` | Ambient false-trigger bahosi va post-fix 10+ wake/silent/mic-busy alohida o‘lchanmagan (accepted-risk); `BLK-P13M02-01` resolved | `OJ-P8-M02` / P8; `OJ-P13-M02` | Medium → Resolved (accepted-risk) |
| TD-13 | Approval TTL/replay va audit retention to‘liq hujjatlashtirilmagan | Approval testlari bor; TTL/replay evidence yo‘q | Uzoq muddatli xavfsizlik noaniqligi | P9 / keyingi hardening | Medium |
| TD-14 (CLOSED) | Integratsiyalarning ko‘pchiligi credential yoki optional dependency talab qiladi | `OJ-P11-M01` da yopildi: read-only inventar — 30 kanal (27 credential talab qiladi), 27 connector (local 8, filesystem 2, oauth 14, token 3), 6 MCP modul, 20 bundled skill; real credential talab qiladiganlar `NOT VERIFIED` deb belgilandi; evidence `evidence/OJ-P11-M01/20261223-111412/` | Yopildi (“mavjud” va “sozlangan” ajratildi) | `OJ-P11-M01` / P11 | Medium |
| TD-15 | Tauri packaged desktop smoke alohida tekshirilmagan | `frontend/package.json` Tauri 2 mavjud; runtime tekshiruv Vite dev | Desktop distribution nuqsonlari yashirin qolishi mumkin | P11/P12 keyingi mission | Medium |
| TD-16 | Multi-device expansion arxitekturasi rejalashtirilgan, runtime acceptance yo‘q | `sdk.py`, `a2a/`, `gateway` mavjud; remote node evidence yo‘q | Multi-device feature hali mahsulot emas | P13 dan keyin / yangi phase | Low |
| TD-17 (CLOSED) | SSE/stream, planner prompt va token sarfi bo‘yicha P95 yo‘q | `OJ-P12-M01` da yopildi: SSE P50/P95 va direct prompt/completion token qayd etiladi; `planner_tool` komponent darajasida (model chaqirilmaydi), katta prompt to‘liq API o‘lchovi ochiq; evidence `evidence/OJ-P12-M01/20261222-211031/` | Yopildi (komponent darajasi) | `OJ-P12-M01` / P12 | Medium |
| TD-18 | Ba’zi tool’lar optional dependency/credential bilan ishlamaydi | `/v1/tools` 91 advertised; `OJ-P2-M02` contract matritsasi 91/61/30/59 (59 valid schema, optional dependency/credential availability ochiq); config 28 enabled; doctor WARN | Advertised tool ishlamasligi mumkin | P2 / P11 keyingi availability audit | Medium |
| TD-19 | Hujjat va runtime status o‘rtasida yagona avtomatik consistency check yo‘q | `OJ-P13-M02` da `p13m02_docs_consistency.py` / `docs_consistency.json` qo‘shildi (100.00%, DONE=29/BLOCKED=0/NEXT=0, 22 H1, 29 mission, 20×29 maydon, secret scan 0 hit); tarixiy bo‘limlar va P12-M02 mismatch’i alohida qayd etiladi; evidence `evidence/OJ-P13-M02/20261223-161200/` | Hujjat eskirishi kamaydi; skript mission-level, doimiy CI emas | P12/P13 docs check | Low → MITIGATED |
| TD-20 | `src.zip` eski arxiv va source-of-truth emas | Oldingi ziddiyat sababi | Yangi agent noto‘g‘ri fayldan o‘qishi mumkin | P0 docs / onboarding | Low |
| TD-21 (CLOSED) | `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` `vision_screen` 5 props, live registry 7 props (`region`/`ocr_first` P5-M02 da qo‘shilgan) | `OJ-P13-M02` blocker recovery: `python -X utf8 scripts/tool_contract_matrix.py --markdown --output ...` bilan qayta generatsiya qilindi (1-line `vision_screen` 5→7 props diff); `test_generated_matrix_document_is_in_sync` passed; fresh full suite 0 failed; evidence `evidence/OJ-P13-M02/20261223-161200/` | Yopildi; `BLK-P13M02-03` resolved | `OJ-P13-M02` blocker recovery | Resolved |
| TD-22 (CLOSED) | Live HTTP execution receipt contract drift — 2 test eski kutilmaga tayanadi (`assert "receipts" not in orch`; `receipts_summary.execution == {"blocked": 1}` vs actual `{"failed": 2, "blocked": 1}`) | `OJ-P13-M02` blocker recovery: `tests/integration/test_live_http_execution.py` early-failure receipt contract’ga moslashtirildi (test-only; `orchestration/summary.py` + `tools/_stubs.py` P2-M02 xulqi); `pytest_failed_rerun.json` 7/7 passed; fresh full suite 0 failed; evidence `evidence/OJ-P13-M02/20261223-161200/` | Yopildi; `BLK-P13M02-02` resolved | `OJ-P13-M02` blocker recovery | Resolved |

## 18.2 Qarzni boshqarish qoidasi

1. Har bir qarz mission yoki phase’ga bog‘lanadi; egasiz qarz qoldirilmaydi.
2. Critical/High qarz release gate’ini bloklaydi.
3. Qarz yopilganda test yoki runtime evidence talab qilinadi; “kod o‘zgardi” yetarli emas.
4. Yangi qarz mission davomida topilsa, tracker’ga qo‘shiladi va mission yakuniy hisobotida ko‘rsatiladi.
5. Qarzni yashirish yoki “keyinroq” deya evidence’siz yopish taqiqlanadi.

---

# 19. Risks and Recovery

## 19.1 Risk matritsasi

| ID | Risk | Ehtimol | Ta’sir | Trigger | Mitigation | Recovery |
|---|---|---|---|---|---|---|
| R-01 | Session API tuzatish boshqa API contract’ini buzadi | O‘rta | Yuqori | Frontend test yoki response schema farqi | Canonical `SessionStore` API’sini avval o‘qish; contract testlari | Diff’ni qaytarish; oldingi API restart; session DB’ga migratsiya qilmaslik |
| R-02 | Dirty Git tree’da noto‘g‘ri fayl o‘zgarishi | Yuqori | Yuqori | `git status`da kutilmagan fayl | Pre-flight snapshot; faqat scope fayllar; diff review | O‘zgargan faylni backup’dan tiklash; destructive Git ishlatmaslik |
| R-03 | Secret log yoki hujjatga tushishi | Past–O‘rta | Kritik | Config/debug chiqishida token ko‘rinishi | Redaction; secret’siz probe; chiqishni tekshirish | Secretni darhol rotate qilish (egasi bilan); logni tozalash; hujjatdan olib tashlash |
| R-04 | Testlar real foydalanuvchi DB/config’iga ta’sir qiladi | Past | Kritik | Write probe real home’da | Isolated `OPENJARVIS_HOME`; read-only live probe; backup | Backup’dan restore; zararlangan faylni almashtirish; testni tuzatish |
| R-05 | 4B VRAM’ga offload bo‘lib invariant buziladi | Past | Yuqori | `/api/ps` `size_vram>0` | `num_gpu=0` config/kod; `/api/ps` check | Ollama modelni qayta yuklash; offload config’ini tiklash; regression test |
| R-06 | 2B fast lane yoki 9B avtomatik yuklanadi | Past | Yuqori | `/api/ps` yoki trace model nomi | Config `enable_fast_lane=false`; `allow_deep=false`; testlar | Modelni tushirish; routing config’ini tiklash; incident yozish |
| R-07 | Full regression 90+ daqiqa yoki timeout | Yuqori | O‘rta | Test jarayoni uzoq davom etadi | Fon rejimida, worker soni cheklangan; subset avval | Jarayonni to‘xtatib logni saqlash; keyin qayta ishga tushirish |
| R-08 | xdist flaky test noto‘g‘ri “fail” beradi | O‘rta | O‘rta | Parallel run’da 1–2 fail | Standalone rerun; test isolation | Flaky deb belgilash; root cause tuzatish; release qarorida alohida ko‘rsatish |
| R-09 | Desktop UIA stale element tufayli noto‘g‘ri click | O‘rta | Yuqori | Grounding error yoki fokus o‘zgarishi | Re-observe; bounded retry; plan hash; isolated test | Action’ni to‘xtatish; observation yangilash; `BLOCKED` qaytarish; foydalanuvchiga xabar |
| R-10 | Approval chetlab o‘tiladi | Past | Kritik | Riskli amal approval’siz bajarildi | Permission/approval testlari; unknown default `BLOCKED` | Amalni to‘xtatish; audit log tekshirish; policy’ni tuzatish; incident |
| R-11 | Browser tashqi sayt o‘zgarishi yoki timeout | O‘rta | O‘rta | Live browser test fail | Local deterministic test sahifa; timeout/retry | Testni local fixture’ga o‘tkazish; browser tool xatosini qayd etish |
| R-12 | Voice false wake yoki mic busy | O‘rta | O‘rta | Real-mic acceptance’da noto‘g‘ri trigger | Threshold/confirm tuning; bitta mic owner; `DEGRADED` | Listener’ni `STANDBY`ga qaytarish; micni bo‘shatish; config backup’dan tiklash |
| R-13 | Vision/LLM CPU-only juda sekin | Yuqori | O‘rta | P95 budjetdan oshadi | Region crop; OCR-first; prompt qisqartirish; streaming | Timeout va qisqaroq rejim; foydalanuvchiga kechikish haqida aniq xabar |
| R-14 | Disk to‘lishi yoki evidence yo‘qolishi | Past | O‘rta | Temp/log hajmi o‘sadi | Retention qoidasi; manifest; muhim evidence’ni saqlash | Eski temp artefaktlarni tozalash; backup’dan evidence tiklash |
| R-15 | Scope creep — hujjat mission’ida implementation boshlanishi | O‘rta | O‘rta | Yangi kod o‘zgarishi | Mission scope va acceptance qat’iy; yangi ish alohida mission | O‘zgarishlarni qaytarish; yangi mission ochish |
| R-16 | Hujjatdagi da’vo runtime bilan mos kelmasligi | O‘rta | O‘rta | Test/runtime natijasi farq qiladi | Evidence-first; consistency check; sana ko‘rsatish | Hujjatni tuzatish; changelog’ga yozish; eski da’voni olib tashlash |

## 19.2 Recovery playbook

### A. Source/config xato o‘zgarishi

1. Xato scope’ni aniqlash (`git status --porcelain` va diff; destructive buyruq yo‘q).
2. O‘zgargan faylning backup nusxasini topish yoki mission oldidan qilingan patch’dan foydalanish.
3. Faqat shu mission fayllarini qaytarish; boshqa dirty fayllarga tegmaslik.
4. Tegishli testni qayta ishga tushirish; evidence yozish.

### B. Service ishlamay qolishi

1. `/health`, `/v1/info`, port listener va process’ni tekshirish.
2. Log oxirini o‘qish (secret chiqarmaslik).
3. Zarur bo‘lsa API/GUI/wake’ni qayta ishga tushirish; Ollama’ni alohida tekshirish.
4. `wake-session.json` va `failures`ni tekshirish; `--no-keep-awake` saqlanishi.
5. Recovery natijasini tracker’ga yozish.

### C. Memory/session DB xavfi

1. Real DB’ni o‘zgartirishni darhol to‘xtatish.
2. Backup nusxasini tekshirish va isolated home’da restore sinash.
3. Real DB’ni faqat egasi ruxsati bilan almashtirish.
4. Sababni tuzatmasdan qayta urinmaslik.

### D. Secret leak

1. Secret qiymatini chat/log/hujjatda takrorlamaslik.
2. Egasi yoki mas’ul shaxsga xabar berish; secretni rotate qilish.
3. Log/hujjatdan qiymatni olib tashlash; qolgan nusxalarni tekshirish.
4. Incident sababini yozish va redaction testini kuchaytirish.

### E. Test muhiti ifloslanishi

1. Test jarayonini to‘xtatish; logni saqlash.
2. Isolated `OPENJARVIS_HOME`ni yangidan yaratish.
3. Real home hash/vaqtini tekshirib, tegmaganiga ishonch hosil qilish.
4. Testni qayta ishga tushirish.

## 19.3 Incident severity

| Daraja | Ta’rif | Javob |
|---|---|---|
| S1 | Secret leak, approval bypass, real data yo‘qolishi | Darhol to‘xtash, egasiga xabar, rotate/restore, incident report |
| S2 | Service ishlamaydi yoki invariant buziladi (VRAM>0, 9B auto-load) | Tez tuzatish/restart, evidence, regression |
| S3 | Mission acceptance fail yoki flaky | Standalone tekshiruv, root cause, keyingi urinish |
| S4 | Kosmetik/doc mismatch | Keyingi hujjat yangilanishida tuzatish |

---

# 20. Final Product Acceptance

## 20.1 Yakuniy mahsulot ta’rifi

OpenJarvis v1.0 qabul qilingan hisoblanadi, agar foydalanuvchi Windows noutbukda local-first tarzda chat, voice, memory, desktop, browser, vision, approval/security va GUI/API/CLI oqimlaridan ishonchli foydalana olsa va har bir muhim amal evidence/receipt bilan tasdiqlansa.

## 20.2 Final acceptance mezonlari

| ID | Mezon | Majburiy | Hozirgi holat |
|---|---|---|---|
| FA-01 | 22 bo‘limli blueprint, 5 hamroh hujjat va PDF mavjud va bir-biriga mos | Ha | PASS (ushbu delivery) |
| FA-02 | 14 phase, 29 mission, har biri 20 maydonli spec | Ha | PASS (hujjat) |
| FA-03 | `OJ-P10-M02` session API nuqsoni tuzatilgan; list/get/404/error contract test | Ha | PASS — `OJ-P10-M02` (targeted 60, regression 710; live before/after) |
| FA-04 | Full regression 0 failed, 0 collection error; flaky tahlil qilingan | Ha | PASS — `OJ-P12-M02` final rerun 15,400 passed / 218 skipped / 0 failed / 0 error (evidence `20261222-214009`); `OJ-P13-M02` fresh full suite (barge fix’dan keyin) **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0; evidence `20261223-161200`); speech suite **1315 passed / 1 skipped** (rc 0); avvalgi 7 failure (xdist registry reload class identity, browser session singleton, matrix fixture ordering, `approval_store` sqlite init lock; live HTTP test expectations; matrix doc sync) root-cause qilib tuzatildi, 7/7 former failing nodeid standalone rerun passed (`BLK-P13M02-02` resolved) |
| FA-05 | 4B CPU-only (`size_vram=0`), 2B default-off, 9B explicit-only | Ha | PASS — `OJ-P13-M02` preflight routing invariantlari **10/10 true** (`qwen3.5:4b` CPU-only, `qwen3.5:2b` default-off, `qwen3.5:9b` explicit-only; config SHA-256 `ebb76273...847748` o‘zgarmagan; evidence `20261223-161200`) |
| FA-06 | 91 tool ro‘yxati va enabled 28 tool contract matritsasi bilan | Ha | PASS — `OJ-P2-M02` (91 advertised rows: 61 consequential / 30 read; 59 valid schemas; targeted 308 passed, broader 3088 passed / 82 skipped; evidence `20261223-083212`); `OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` qayta generatsiya qilindi (`vision_screen` 5→7 props; `test_generated_matrix_document_is_in_sync` passed; `BLK-P13M02-03` resolved; evidence `20261223-161200`) |
| FA-07 | Approval/plan-hash boundary security testlari pass | Ha | PASS asosiy; TTL/replay hardening ochiq |
| FA-08 | Unknown computer primitive `BLOCKED`, `file_write` approval | Ha | PASS — `OJ-P4-M01` + `OJ-P6-M02` (approval pending, plan-hash binding, tampered approval rad etiladi; fail-before 7 failed -> 11 passed / 1 skipped; evidence `20261223-101840`) + `OJ-P7-M02` (verification-claim qoidasi, coordinator caveat, research unknown citations, trace evidence; fail-before 16 failed -> 19 passed, regression 159, broad 618; evidence `20261223-105130`) |
| FA-09 | Desktop stale-ID recovery va bounded retry | Ha | PASS — `OJ-P4-M02` (targeted 13 passed, computer 277 passed / 2 skipped, probe PROBE_OK; evidence `20261223-095831`) |
| FA-10 | Browser Playwright live testlari pass | Ha | PASS (28 passed; suite 330) |
| FA-11 | Vision/OCR testlari va latency budjeti | Ha | PASS (VLM live QA NOT VERIFIED) — `OJ-P5-M02`: targeted 39 passed, vision regression 136 passed, probe `PROBE_OK` 11/11 (real capture/OCR + simulated model); real lokal komponentlar ≤120 s, M6 129.75 s chetlanish hujjatlashtirilgan; evidence `20261223-080609` |
| FA-12 | Voice sintetik sikl verified; real-mic acceptance | Ha | **PASS (owner accepted-risk note)** — sintetik PASS (shu jumladan `OJ-P13-M01` A synthetic stop-over-reply); `OJ-P8-M02` tarixiy real-mic (22 session / 36 wake / 104 turn; false-wake proxy 3 = 8.33%) + simulated PASS; barge-in root cause tuzatildi (echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction, “to‘xta” matcher; `speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar); post-fix real-mic diagnostics session `e8767a1b` — 3 wake / 3/3 barge `stop`/`whole` / `failures=0`; egasi yozma tasdig‘i (avvalgi 10+ wake/silent/mic-busy urinishlari + barge 5/5) va release ruxsati; **halol cheklov:** post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi; `real_mic_acceptance.json`; `BLK-P13M02-01` resolved |
| FA-13 | GUI 7 route 0 console/HTTP xato; session E2E | Ha | PASS — 7 route PASS (`OJ-P10-M01`; `OJ-P13-M01` F: 7 route 0 HTTP/console/page error, session create/list/get/delete parity, screenshot); session API `OJ-P10-M02` PASS |
| FA-14 | Runtime status publisher; doctor `UNKNOWN` asosli | Ha | PASS — `OJ-P9-M02` (targeted 27, regression 224, live probe, stale TTL, GUI; evidence `20261222-204047`) |
| FA-15 | Performance P95 baseline va regression gate | Ha | PASS — `OJ-P12-M01` (targeted 19, regression 295, 2 live run PASS, `size_vram=0`, evidence `20261222-211031`) |
| FA-16 | A–G acceptance stsenariylari critical PASS | Ha | PASS — `OJ-P13-M01` (A–G 7/7 PASS, 65/65 check; targeted 141 passed / 1 deselected; warm SSE 5606.6 ms within budget; restart 31.59 s; `/api/ps` `size_vram=0`; post-state toza; real-mic owner-run trials NOT VERIFIED; B desktop simulated, C loopback fixture, G overall honest `UNKNOWN`; evidence `20261223-090317`) |
| FA-17 | Rollback/backup va evidence retention mashq qilingan | Ha | PASS — `OJ-P0-M03` (evidence `20261222-200531`) |
| FA-18 | Hujjat, tracker, changelog sammiti bir xil; secret yo‘q | Ha | PASS — docs consistency PASS (`OJ-P13-M02` `docs_consistency.json`: 100.00%, DONE=29/BLOCKED=0/NEXT=0, 22 H1, 29 mission, 20×29 maydon, secret scan 0 hit), PDF validation PASS va manifest fixed-point `True`; evidence `20261223-161200` |
| FA-19 | Tauri packaged desktop smoke va multi-device | Yo‘q (v1.0 scope’idan tashqari) | PLANNED / future |
| FA-20 | Release sign-off va known blockers ro‘yxati | Ha | **PASS** — `OJ-P13-M02` yakuni: qaror **`RELEASE ACCEPTED`**; 0 open blocker (`BLK-P13M02-01` owner written accepted-risk + barge fix bilan resolved; `BLK-P13M02-02` Critical full suite va `BLK-P13M02-03` High matrix doc sync resolved); final checklist **20/20 PASS**, gate **6/6 PASS**; 22-bo‘lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); final acceptance report, release notes, blockers, rollback tasdig‘i tayyor; evidence `evidence/OJ-P13-M02/20261223-161200/` |

## 20.3 Hozirgi qaror

**OpenJarvis v1.0 RELEASE ACCEPTED.** `OJ-P13-M02` (final product acceptance & release sign-off) yakunlandi va **DONE — RELEASE ACCEPTED** deb belgilandi (egasi yozma release ruxsati bilan): final checklist **20/20 PASS**, gate **6/6 PASS**, 0 open blocker. FA-12 (Majburiy `Ha`) **PASS owner accepted-risk note bilan** — barge-in root cause tuzatildi (echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction, “to‘xta” matcher; `speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar), post-fix real-mic diagnostics session `e8767a1b` — 3 wake, 3/3 barge `stop`/`whole`, `failures=0`; egasi yozma tasdig‘i avvalgi 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari bajarilganligini va barge 5/5 ishlaganini qayd etadi (post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi — halol accepted-risk; `real_mic_acceptance.json`). Fresh full suite barge fix’dan keyin yashil: **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0), 7/7 former failing nodeid standalone rerun passed; speech suite **1315 passed / 1 skipped**; `BLK-P13M02-01`, `BLK-P13M02-02` (avvalgi full suite failure’lari) va `BLK-P13M02-03` (`OPENJARVIS_TOOL_CAPABILITY_MATRIX.md` `vision_screen` 5→7 props) **resolved**. Follow-up Kokoro pythonw TTS stdio fix (`src/openjarvis/speech/kokoro_tts.py` + regression test) va barge-in fix; live config/DB o‘zgarmadi. `OJ-P13-M02` 22-bo‘lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); routing invariantlari 10/10 true; rollback tayyor; docs consistency PASS; manifest fixed-point `True`; evidence `evidence/OJ-P13-M02/20261223-161200/`. `OJ-P13-M01` A–G final integration yakunlandi (7/7 PASS, 65/65 check; targeted 141 passed; post-state toza; B desktop simulated, C loopback fixture, G overall honest `UNKNOWN`; evidence `20261223-090317`). `OJ-P10-M02` session nuqsoni, `OJ-P0-M03` backup/rollback rehearsali, `OJ-P9-M02` runtime status honesty, `OJ-P12-M01` performance P95 regression gate, `OJ-P12-M02` full regression + recovery gate, `OJ-P2-M02` tool contract matritsasi, `OJ-P4-M02` desktop UIA grounding/retry, `OJ-P6-M02` file/workspace automation safety hardening, `OJ-P7-M02` tool receipt, verification & synthesis consistency hardening, `OJ-P11-M01` channels/connectors/MCP/skills inventory verification, `OJ-P11-M02` extensibility/plugin contract & MCP pilot, `OJ-P5-M02` vision latency & reliability hardening va `OJ-P8-M02` real-microphone acceptance support yopildi.

Hozirgi holat: **v1.0 RELEASE ACCEPTED (100.00% weighted; DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0)** — barcha 29 mission DONE, `OJ-P13-M02` DONE — RELEASE ACCEPTED (egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS; fresh full suite 0 failed / 15,650 passed / 219 skipped; speech suite 1315 passed / 1 skipped). Keyingi implementation mission yo‘q.

## 20.4 Release shartlari

1. Barcha critical/High qarzlar yopilgan yoki aniq accepted-risk sifatida egasi tomonidan tasdiqlangan.
2. `OJ-P13-M01` A–G matrix’da critical stsenariylar PASS (bajarilgan — 7/7 PASS, 65/65 check; targeted 141 passed / 1 deselected; post-state toza; real-mic owner-run trials NOT VERIFIED; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/`).
3. `OJ-P12-M02` full regression 0 failed (bajarilgan — final rerun 15,400 passed / 218 skipped / 0 failed / 0 error, recovery smoke PASS; evidence `20261222-214009`).
4. `OJ-P9-M01/M02` security va status honest gate’lari PASS (bajarilgan — `OJ-P9-M02` evidence `20261222-204047`).
5. `OJ-P10-M02` session parity PASS (bajarilgan — evidence `20261222-201908`).
6. `OJ-P0-M03` rollback/backup rehearsal PASS (bajarilgan — evidence `20261222-200531`).
7. `OJ-P12-M01` performance P95 regression gate PASS (bajarilgan — evidence `20261222-211031`; komponent-darajasidagi scenario’lar va SSE P95 caveat’lari `MISSION_REPORT.md` da halol yozilgan); vision latency hardening `OJ-P5-M02` bajarildi (region crop, OCR-first, bounded timeout/retry, trace timings; VLM live QA NOT VERIFIED, M6 129.75 s chetlanish hujjatlashtirilgan; evidence `20261223-080609`); voice real-mic acceptance support `OJ-P8-M02` bajarildi (tarixiy owner-run + simulated DEGRADED/stop-over-reply/silent capture; probe `PROBE_OK` 11/11; yangi 10+ owner-run real-mic trials NOT VERIFIED; evidence `20261223-083608`).
8. `OJ-P13-M02` final checklist va sign-off bajarilgan — **natija `RELEASE ACCEPTED`** (egasi yozma ruxsati; final checklist **20/20 PASS**, gate **6/6 PASS**, 0 open blocker; FA-12 `PASS` owner accepted-risk note bilan — barge-in fix + post-fix real-mic diagnostics 3/3 + egasi 5/5 tasdig‘i; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi; fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error**, 15,869 total, rc 0; speech suite 1315 passed / 1 skipped; 7/7 former failing nodeid standalone passed; `BLK-P13M02-01`/`-02`/`-03` resolved; 22-bo‘lim traceability 22/22, BLOCKED 0; routing invariantlari 10/10 true; rollback tayyor; docs consistency PASS; manifest fixed-point `True`; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`, `real_mic_acceptance.json`).

## 20.5 Acceptance evidence paketi

Release qarori uchun quyidagilar bir joyda saqlanadi:

- Final acceptance report (checklist va qaror).
- Full pytest log va flaky tahlili.
- Performance P50/P95 JSON va `/api/ps` snapshot.
- Security/approval test logi va secret scan natijasi.
- A–G matrix, trace/receipt va screenshot’lar.
- Mission tracker snapshot, changelog va blueprint versiyasi.
- Backup/restore sinovi va rollback runbook.
- `OJ-P13-M02` yakuniy paketi: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` — `final_checklist.json` / `.md`, `blockers.json`, `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `traceability_22_sections.json` / `.md`, `evidence_crosscheck.json`, `docs_consistency.json`, `full_pytest.log` / `full_pytest_junit.xml` / `full_pytest_run.json`, `speech_pytest.log` / `speech_pytest_run.json`, `real_mic_acceptance.json`, `pytest_failed_rerun.txt` / `.json`, `skip_classification.json`, `preflight.json`, `doctor.json`, `status.json`, `post-state.json`, `bp_render_checks.json`, `render.log`, `final_validation.json`, `manifest.json`, `commands.log`, `run-summary.json`, `acceptance.md`, `MISSION_REPORT.md`.

---

# 21. Glossary

| Atama | Ta’rif |
|---|---|
| Agent | So‘rovni bajarish uchun pipeline/plan/tool’lardan foydalanadigan bajaruvchi komponent (`JarvisAgent`, `SimpleAgent`, `NativeReact` va boshqalar) |
| Approval | Foydalanuvchi tomonidan riskli amalni tasdiqlash; plan hash bilan bog‘langan |
| `AWAITING_APPROVAL` | Amal bajarilmay, foydalanuvchi qarorini kutayotgan holat |
| `BLOCKED` | Xavfsizlik, dependency yoki unknown holat sababli amal bajarilmayotgan holat |
| Capability | Tool yoki agent uchun talab qilinadigan ruxsat/inkoniyat turi |
| Canonical store | Ma’lumot turi uchun yagona rasmiy saqlash moduli; session uchun `sessions/session.py` |
| Cold / Warm | Model hali yuklanmagan / allaqachon yuklangan holat |
| Coordinator | `OrchestrationCoordinator`; planni bajaradi, step’larni boshqaradi, verification/synthesis qiladi |
| `DONE` | Mission acceptance evidence’si bilan yakunlangan |
| Evidence | Test logi, probe JSON, screenshot, trace yoki o‘lchov ko‘rinishidagi isbot |
| Fast path | Qisqa, tool’siz chat uchun planner’siz `simple` agent yo‘li |
| Grounded element | Desktop observer tomonidan topilgan va identifikatsiya qilingan UI element |
| `OPENJARVIS_HOME` | OpenJarvis config, DB va state directory’si; live `C:/Users/i7/.openjarvis` |
| P50 / P95 | Median va 95-percentil latency; performance gate uchun |
| Plan hash | Plan mazmunining identifikatori; approval shu hash’ga bog‘lanadi |
| `READY` | Dependency’lar bajarilgan, mission boshlanishi mumkin, lekin hali DONE emas |
| Receipt | Tool yoki action natijasining verification holati bilan yozilgan isboti |
| Runtime status | Komponentning `READY/STANDBY/DEGRADED/FAILED/UNKNOWN` holati |
| Session | Foydalanuvchi suhbati identity va tarixi; canonical `SessionStore`’da saqlanadi |
| `size_vram` | Ollama `/api/ps` javobidagi VRAM bandligi; 4B uchun `0` bo‘lishi shart |
| Trace | Run davomida yozilgan qadamlar, tool chaqiruvlari va metrikalar izi |
| UIA | Windows UI Automation; desktop elementlarini topish va boshqarish interfeysi |
| `UNKNOWN` | Holat tekshirilmagan yoki ma’lumot yetishmaydi; “READY” emas |
| Wake word | `"Jarvis"` kabi trigger so‘z; openWakeWord listener orqali aniqlanadi |
| 2B / 4B / 9B | `qwen3.5:2b` fast-lane (default-off), `qwen3.5:4b` default CPU-only, `qwen3.5:9b` explicit-only |
| Receipt verification | Tool natijasining haqiqiy ta’sirini tekshirish; `verified`, `not_verified`, `failed` |
| Functional / non-functional | Mahsulot nima qiladi / qanday sifat va cheklovlar bilan qiladi |

---

# 22. Appendix: Repository Map

## 22.1 Root directory

```text
C:/Users/i7/AppData/Local/OpenJarvis/src/
├─ src/openjarvis/              Python backend (40+ package)
├─ frontend/                    React 19 + Vite 8 + Tauri 2 GUI
├─ tests/                       932 ta test fayli (`OJ-P13-M02` preflight)
├─ docs/                        mavjud arxitektura hujjatlari
│  └─ master_blueprint_v1.0/    ushbu 6 ta deliverable
├─ configs/                     default config/prompt/template
├─ deploy/                      deployment fayllari
├─ desktop/                     desktop packaging
├─ rust/                        native/Tauri qismi (mavjud bo‘lsa)
├─ examples/                    misollar
├─ assets/                      statik resurslar
├─ uploads/                     blueprint PDF/extracted text
├─ JARVIS_*.md                  oldingi audit/mission hujjatlari (tegilmadi)
├─ src.zip                      eski arxiv (source-of-truth emas)
├─ pyproject.toml               project metadata va pytest config
└─ .venv/                       Python 3.12 virtual environment
```

## 22.2 Backend package map (asosiy)

| Path | Vazifa | Asosiy fayllar |
|---|---|---|
| `src/openjarvis/agents/` | Agentlar va Jarvis pipeline | `jarvis.py`, `simple.py`, `native_react.py` |
| `src/openjarvis/intelligence/` | Understanding va request pipeline | `pipeline.py`, `understanding.py` |
| `src/openjarvis/orchestration/` | Planning, coordination, routing, verification | `planner.py`, `coordinator.py`, `permissions.py`, `consistency.py`, `durable.py` |
| `src/openjarvis/engine/` | Ollama/local engine adapterlari | `ollama.py`, `offload.py`, `_discovery.py` |
| `src/openjarvis/tools/` | 91 advertised tool va executor | `_stubs.py`, `browser.py`, `desktop.py`, `_safe_file_write.py` |
| `src/openjarvis/computer/` | Windows desktop engine | `engine.py`, `planner.py`, `safety.py`, `observer.py`, `store.py`, `files.py` |
| `src/openjarvis/vision/` | Screen capture, OCR, vision provider | `capture.py`, `ocr.py`, `service.py`, `provider.py` |
| `src/openjarvis/speech/` | Wake, STT, TTS, voice loop | `_wake_listener.py`, `_wake_runtime.py`, `_voice_pipeline.py`, `_assistant_loop.py`, `faster_whisper.py`, `kokoro_tts.py` |
| `src/openjarvis/memory/` | Persistent memory | `store.py`, `recall.py`, `extractor.py`, `service.py`, `request_context.py` |
| `src/openjarvis/context/` | Loyiha/shaxsiy kontekst | `engine.py`, `retrieval.py`, `projects.py` |
| `src/openjarvis/goals/` | Goal lifecycle | `service.py` |
| `src/openjarvis/tasks/` | Task planning/store | `service.py`, `planner.py` |
| `src/openjarvis/ops/` | Operations center | `service.py`, `monitor.py` |
| `src/openjarvis/security/` | Capabilities, approval, taint, sandbox | `confirmation.py`, `capabilities.py`, `guardrails.py`, `file_policy.py` |
| `src/openjarvis/server/` | FastAPI app va route’lar | `app.py`, `routes.py`, `api_routes.py`, `approval_routes.py`, `auth_middleware.py` |
| `src/openjarvis/sessions/` | Session persistence | `session.py` `SessionStore` |
| `src/openjarvis/traces/` | Trace store/collector | `store.py`, `collector.py`, `analyzer.py` |
| `src/openjarvis/telemetry/` | Inference/energy/cost metrics | `aggregator.py` |
| `src/openjarvis/observability/` | Diagnostics/status registry (honest `UNKNOWN`) | `status_registry.py`, `runtime_status.py`, `snapshot.py`, `redaction.py` |
| `src/openjarvis/learning/` | Routing policy va optimization | `routing/selection.py`, `routing/tiered_policy.py` |
| `src/openjarvis/channels/` | Messaging adapterlari | 37 fayl |
| `src/openjarvis/connectors/` | Data source connectorlari | 41 fayl |
| `src/openjarvis/mcp/` | MCP loader/adapter | `loader.py` |
| `src/openjarvis/skills/` | Skill registry | `skills/` |
| `src/openjarvis/workflow/` | Workflow engine/state | `engine.py`, `state.py` |
| `src/openjarvis/system/` | System builder/runtime | `builder.py`, `core.py` |
| `src/openjarvis/evals/` | Eval/benchmark framework | 147 fayl |
| `src/openjarvis/cli/` | Typer CLI | 69 fayl; `serve.py`, `doctor_cmd.py`, `computer_cmd.py`, `wake_cmd.py` |

## 22.3 Frontend map

| Path | Vazifa |
|---|---|
| `frontend/package.json` | `openjarvis-chat` 1.0.1; React 19.3, Vite 8.3, TypeScript 7.0, Tailwind 4.3, Tauri 2.12, Vitest 5.1 |
| `frontend/src/App.tsx` | Route’lar: `/`, `/dashboard`, `/data-sources`, `/agents`, `/logs`, `/settings`, `/get-started` |
| `frontend/src/components/` | Sidebar, chat va UI komponentlari |
| `frontend/src/pages/` | Route sahifalari |
| `frontend/src/lib/` yoki API client | Backend `/v1/*` bilan aloqa (mavjud tuzilma bo‘yicha) |

## 22.4 Config va state

| Path | Vazifa | Ushbu mission’da |
|---|---|---|
| `C:/Users/i7/.openjarvis/config.toml` | Live config: model, speech, memory, tools, security | O‘qildi (redacted), o‘zgartirilmadi |
| `C:/Users/i7/.openjarvis/memory.db` | Memory SQLite DB | Tegilmadi |
| `C:/Users/i7/.openjarvis/wake-session.json` | Wake listener holati | O‘qildi, o‘zgartirilmadi |
| `%APPDATA%/Microsoft/Windows/Start Menu/Programs/Startup/OpenJarvis Wake.vbs` | Login startup | O‘qildi, o‘zgartirilmadi |

## 22.5 Runtime endpoint map

| Endpoint / port | Maqsad | Audit holati |
|---|---|---|
| `http://127.0.0.1:8000/health` | API health | 200 `{"status":"ok"}` |
| `http://127.0.0.1:8000/v1/status` | Runtime component status | 200 snapshot; api heartbeat, probes throttled, stale TTL → `UNKNOWN` (OJ-P9-M02) |
| `http://127.0.0.1:8000/v1/status?source=gui` | GUI heartbeat bilan status | 200; `gui` READY 30s TTL, barcha 7 fresh bo'lganda overall READY (OJ-P9-M02) |
| `http://127.0.0.1:8000/v1/info` | Model/agent/engine | 200 `qwen3.5:4b`, `jarvis`, `ollama` |
| `http://127.0.0.1:8000/v1/tools` | Tool ro‘yxati | 200, 91 tool |
| `http://127.0.0.1:8000/v1/approvals/pending` | Pending approval’lar | 200, count 0 |
| `http://127.0.0.1:8000/v1/sessions` | Session ro'yxati | 200 `{"sessions":[]}` (OJ-P10-M02) |
| `http://127.0.0.1:8000/v1/sessions/{id}` | Session detail | 200 mavjud session; 404 yo'q session (OJ-P10-M02) |
| `http://127.0.0.1:8000/openapi.json` | API schema | 98 path |
| `http://127.0.0.1:5173/` | Vite GUI | HTTP 200, 7 route 0 error |
| `http://127.0.0.1:11434/api/ps` | Ollama loaded models | `qwen3.5:4b`, `size_vram=0`, `context_length=16384` |

## 22.6 Deliverable fayllar

| Fayl | Mazmun |
|---|---|
| `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` | Asosiy 22 bo‘limli blueprint |
| `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.pdf` | A4 PDF render |
| `docs/master_blueprint_v1.0/OPENJARVIS_MISSION_TRACKER.md` | 29 mission status, dependency, evidence jadvali |
| `docs/master_blueprint_v1.0/OPENJARVIS_CURRENT_STATE.md` | Joriy tekshirilgan holat va runtime snapshot |
| `docs/master_blueprint_v1.0/OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` | Agentlar uchun qoidalar va checklist |
| `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md` | Versiya va o‘zgarishlar tarixi |

## 22.7 Manual tekshirish uchun read-only buyruqlar

```powershell
# Repository snapshot
git branch --show-current
git rev-parse --short HEAD
git status --porcelain

# Python/Node versiyalari
.\.venv\Scripts\python.exe --version
node --version
uv --version

# API health (local)
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/v1/info
Invoke-RestMethod http://127.0.0.1:8000/v1/tools

# Ollama VRAM invariant
Invoke-RestMethod http://127.0.0.1:11434/api/ps

# Doctor (read-only; OPENJARVIS_HOME live config'ni o'qimaydi/o'zgartirmaydi)
$env:OPENJARVIS_HOME = 'C:\Users\i7\.openjarvis'
.\.venv\Scripts\python.exe -m openjarvis.cli doctor --json
```

> Yuqoridagi buyruqlar faqat diagnose uchun. Implementation yoki destructive Git buyruqlari ushbu hujjat mission’i doirasida emas.

## 22.8 Hujjat yakuni

Ushbu Master Development Blueprint v1.0 audit, arxitektura, mission rejasi va acceptance qoidalarini yagona manbada birlashtiradi. Barcha 29 mission bo‘yicha yakuniy holat: **DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0**; weighted progress **100.00%**; `OJ-P13-M01` DONE (A–G 7/7 PASS, 65/65 check; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M01/20261223-090317/`); `OJ-P13-M02` **DONE — RELEASE ACCEPTED** (final product acceptance & release sign-off; egasi yozma ruxsati; final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; FA-12 PASS owner accepted-risk note bilan — barge-in fix + post-fix real-mic diagnostics 3/3 + egasi 5/5 tasdig‘i, post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi; fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error**, 15,869 total, rc 0; speech suite 1315 passed / 1 skipped; 7/7 former failing nodeid standalone passed; `BLK-P13M02-01`/`-02`/`-03` resolved; 22-bo‘lim traceability 22/22, BLOCKED 0; routing invariantlari 10/10 true; rollback tayyor; docs consistency PASS; manifest fixed-point `True`; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`, `real_mic_acceptance.json`); `OJ-P9-M02`, `OJ-P10-M02`, `OJ-P0-M03`, `OJ-P12-M01`, `OJ-P12-M02`, `OJ-P2-M02`, `OJ-P4-M02`, `OJ-P6-M02`, `OJ-P7-M02`, `OJ-P11-M01`, `OJ-P11-M02`, `OJ-P5-M02` va `OJ-P8-M02` DONE (P8-M02: tarixiy real-mic + simulated + 2026-12-23 barge fix/accepted-risk). Hozirda dependency-ready mission yo‘q; barcha 29 mission DONE va v1.0 release accepted.
