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
