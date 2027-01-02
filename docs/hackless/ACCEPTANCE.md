# HACKLESS — Acceptance mezonlari

- [x] Bo'sh scope faol tekshiruvni rad etadi (test)
- [x] Owner confirmation yo'q / muddati o'tgan scope rad etiladi (test)
- [x] Ommaviy host scope'da bo'lsa ham rad etiladi (test)
- [x] Workspace'dan tashqariga passive path rad etiladi (test)
- [x] Secret workspace skani topadi (test)
- [x] Remediation approval'siz qo'llanilmaydi; manual kind auto-apply bo'lmaydi (test)
- [x] Bitta engine xatosi siklni to'xtatmaydi (test)
- [x] API: engines + assessment + plan/approve/apply/verify jonli tekshirildi
- [x] GUI `/hackless` sahifasi build'dan o'tdi
- [x] Jonli localhost baholash: DISCOVER->REPORT, evidence JSONL
- [x] v2: secret_redact jonli apply->verify->rollback (backup, 403 approve-siz) 2027-01-01
- [x] v2: header_add jonli apply honest `present_now=false` (app header qo'ymagani to'g'ri xabar) 
- [x] v2: engine toggles + history + evidence panel GUI; assessments list API
- [x] v2 jonli: 14 findings, 127 evidence, ~23s, err empty; tool adapterlar yo'q bo'lsa dormant (falsely claim qilinmaydi)
Yana tekshiriladi: iPhone LAN TLS (qurilma yo'q).

- [x] v3: permission modeli — engine ruxsatlari scope'dan olinadi, ruxsatsiz engine scope_refused bilan o'tkazib yuboriladi (test)
- [x] v3: evidence hash-zanjiri buzilishni aniq yozuvda aniqlaydi; JSON roundtrip valid (test)
- [x] v3: 12 engine (orchestrator bilan), 7 faza phase_history, validation + remediation planlar (test)
- [x] v3: OrchestratorEngine compound risk topadi (test)
- [x] v3: VerificationEngine verified/persisting/backup_valid/evidence_chain_valid (test)
- [x] v3: report JSON + Markdown; assessment persistence (owner_confirmation matni saqlanmaydi) (test)
- [x] v3: plugin arxitekturasi — AST discovery kod ochmaydi, enable explicit, undeclared permission rad, reserved id rad, disable unregister (test)
- [x] v3: API report / evidence-verify / plugins/ enable / disable (test)
Yana tekshiriladi: haqiqiy owner plugin fayli bilan jonli enable (testda temp plugin bilan tekshirilgan).

- [x] Tier 1: Gitleaks adapteri real skan qiladi, redacted JSON, dublikat filtr, permission skip (test)
- [x] Tier 1: YARA built-in qoidalar yara-python orqali skriptni klassifikatsiya qiladi (test)
- [x] Tier 1: pip-audit pinned requirements JSON -> HIGH finding, dublikat yo'q; unpinned -> skipped evidence (test parser + smoke)
- [x] Tier 1: Semgrep CE ish maydoni bo'yicha bir marta skan qiladi, JSON -> finding, permission skip (test)
- [x] DefenseEngine listed-only suricata/wazuh-agent ro'yxatdan olib tashlandi (test)
- [x] Tier 1: hackless 41 passed, ruff toza; HACKLESS_DISABLE_EXTERNAL_TOOLS kill-switch

- [x] Tier 2: Trivy 0.77.0 real fs scan — JSON parse + dedupe, 9 vuln (smoke + live), permission skip (test)
- [x] Tier 2: nmap 7.92 real connect scan — XML open portlar [8000,11434] (smoke + live), permission skip (test)
- [x] Tier 2: OWASP ZAP 2.17.1 baseline (spider + passive) — live alerts=20 findings=16 informational=4; API 127.0.0.1 + key; permission skip (test)
- [x] Tier 2: web_api'dan listed-only `curl` olib tashlandi; osint'dan maigret/holehe olib tashlandi (uchinchi shaxs enum taqiqlangan)
- [x] Tier 3: ClamAV 1.5.5 + freshclam DB (~113MB) — clamscan --database, resolver alias, infected parser -> HIGH finding (test); live ok infected=0
- [x] Tier 3/4: Wazuh, Suricata, MISP, SpiderFoot, HexStrike, Shannon, Strix, Gideon, Vigil/AgentSec o'rnatilmadi (sabablar OSS_AUDIT_v3.md 11-bo'lim)
- [x] Tier 2/3: hackless 51 passed, ruff toza; ZAP har skandan keyin shutdown (resident daemon yo'q)

## Dedicated HACKLESS UI workspace A–H (2027-01-01)

- [x] Alohida `/hackless/*` workspace (OpenJarvis Layout'idan tashqarida), A–H sidebar va OpenJarvis'ga qaytish navigatsiyasi (SSR test + headless Chrome click-through)
- [x] Dashboard'da real “HACKLESS Lab Security” kartasi (oxirgi assessment, severity, Run HACKLESS/Evidence/Remediation) va Sidebar'da “Run HACKLESS” launcher
- [x] A Command Center: real `/v1/status`, `/v1/resources`, tool/plugin/engine/assessment ma'lumotlari; yuklanish/xato/unavailable holatlari halol
- [x] B AI Security Brain: OpenJarvis chat modeli bilan `stream:false`, `no_context:true`; jonli javob `HACKLESS_OK` (3.4s), assessment konteksti tanlash ko'rsatiladi
- [x] C Security Engines: 12 engine, kind/permission/tool mavjudligi, qidiruv/filtr
- [x] D Security Operations: scope validate jonli `scope active` + `target in scope`; owner confirmation localStorage'ga yozilmasligi tekshirildi
- [x] `url_prefix` scope regression tuzatildi: host/port/path-prefix chegarasi bilan moslik; birodar path va boshqa port rad etiladi (test + jonli)
- [x] E Remediation Center: assessment tanlash, 6 plan, xavfsiz Plan amali bajarildi; Approve/Apply/Verify/Rollback tugmalari va audit log ko'rsatiladi; manual kind'lar auto-apply emas
- [x] F Security Tools Center: 10/11 mavjud, `dig` unavailable, tools directory, refresh `?refresh=true`
- [x] G Plugin Center: 0 plugin halol bo'sh holati, directory, manifest diagnostics, enable/disable API
- [x] H Evidence & Reports: 46 finding, 53 evidence, chain verify `valid`, Markdown preview 19,568 belgi, fingerprint comparison (bcf6a69e0f3a vs d04d8031b738), finding detail
- [x] Frontend: 35 fayl / **203 passed**, `tsc -b` toza, production build muvaffaqiyatli
- [x] Backend HACKLESS: **56 passed**, `ruff check` toza; UI API support testlari qo'shildi
- [x] Headless Chrome click-through: barcha A–H bo'limlar, interaktiv amallar, konsol xatolari/exceptions yo'q; skrinshotlar `artifacts/hackless-ui/`
- [x] Tauri production build (pastdagi yakuniy statusga qarang) va yangi `.exe` ishga tushirildi
- [ ] NOT VERIFIED: assessment cancel (endpoint yo'q), ZAP active scan (faqat passive baseline), ClamAV EICAR (Windows Defender bloklaydi), Docker/Tier 3–4 og'ir vositalar (o'rnatilmagan), real plugin enable (plugin fayli yo'q), iPhone LAN TLS (qurilma yo'q), real-mic wake/barge-in qayta o'lchovi

## Yakuniy tuzatishlar va tekshiruvlar (2027-01-02)

- [x] `/v1/hackless/tools` latency: birinchi chaqiriq ~30.5s → ~1.6–2.4s, keshdan ~0.65s; probe'lar ThreadPoolExecutor bilan parallel, `_CACHE_TTL_S` 30 → 300s
- [x] `semgrep` 1.190.0 va `pip-audit` versiyalari CLI probe o'rniga `importlib.metadata` orqali (venv scripti bo'lsa), probe timeout'da jarayon daraxti `taskkill /F /T` bilan o'ldiriladi; `test_python_tools_read_version_from_metadata_without_cli_probe` qo'shildi
- [x] Wake persisted state: `wake_cmd.on_event` avval `runtime.apply_event` keyin `assistant.observe_event`; `AlwaysReadyRuntime._notify_state` `_notify_lock` bilan ketma-ketlashtirildi — `MODEL_READY` `LISTENING_READY` bilan qaytarib yozilmaydi (2 regressiya testi)
- [x] False-wake guard: yuqori ishonchli signal ham 3 ta ketma-ket kadr talab qiladi (`DEFAULT_WAKE_HIGH_CONFIRM_FRAMES=3`); real model bilan tekshirilgan (Zira/David peak 0.998–0.999, 4–8 kadr)
- [x] Desktop ochiq bo'lganda GUI heartbeat: `App.tsx` 15s poll `/v1/status?source=gui` — `gui` komponent panel yopiq bo'lsa ham READY (30s TTL)
- [x] Desktop mavjud backend'ga attach: Tauri `boot_backend` `/health` probe timeout'i 2s → 5s va 4 martali retry (band server 2.4s+ javob berganda "Port 8000 is not available" chiqardi); qayta builddan keyin desktop asosiy UI'ga chiqdi, `overall=READY` (6 READY, 1 STANDBY, 0 UNKNOWN)
- [x] Rust extension (`openjarvis_rust`) `maturin develop --release` bilan qayta qurildi — `BM25Memory.delete`/`clear` mavjud; memory to'plami **45 passed, 8 skipped** (avvalgi 7 ta suite failure shu sababdan edi)
- [x] Startup VBS tekshirildi: `pythonw -m openjarvis.cli serve` 40s ichida `/health` 200; wake listener `wake assist --no-keep-awake` mustaqil ishga tushadi va `MODEL_READY` holatiga chiqadi
- [x] Testlar: frontend **35 fayl / 203 passed**, `tsc -b` exit 0; backend tegishli to'plam **1596 passed, 1 skipped** (speech + wake_cmd + hud_cmd + hud_routes + hackless), wake/hud/always_ready **94 passed**, hackless **57 passed**; Rust extension rebuilddan keyin memory to'plami **45 passed, 8 skipped**
- [ ] **NOT VERIFIED — full backend regression suite qayta yugurtirilmagan** (avvalgi to'liq yugurish: 16,680 passed, 187 skipped, 7 failed — 7 failure BM25 `delete`/`clear` yo'qligidan edi; extension rebuilddan keyin faqat memory to'plami qayta tekshirilgan)
- [x] `ruff check` o'zgartirilgan Python fayllarda toza; `/health`, `/v1/hackless/tools`, `/v1/speech/health`, `/v1/speech/tts/health`, `/v1/info`, `/v1/hackless/engines`, `/v1/hackless/assessments`, `/hud`, `/hud/full`, `/hackless` 200
- [ ] `jarvis health` UNVERIFIED — Mission 7H U-2/U-3/U-4 avtomatik status publisher hali implement qilinmagan (arxitektura cheklovi, kod xatosi emas)
- [ ] Startup VBS wake listener bir marta 241s (`init_ms 241203`) bilan sekin ochilgan; sabab aniqlanmagan (keyingi ishga tushirishda tez keldi)
