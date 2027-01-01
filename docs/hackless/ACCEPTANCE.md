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
