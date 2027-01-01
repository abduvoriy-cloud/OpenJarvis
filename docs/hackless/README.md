# HACKLESS — Hybrid AI Cybersecurity Platform (lab-only)

HACKLESS is OpenJarvis ichidagi alohida kibermuhafaza platformasi: Attack va Defense engine alohida, AI Security Orchestrator ularni boshqaradi.

## Sikl

DISCOVER -> ANALYZE -> VALIDATE -> PRIORITIZE -> REMEDIATE -> VERIFY -> REPORT

## Engine'lar (12)

| Engine | Kind | Vazifa |
|---|---|---|
| attack | attack | Scope-gated TCP banner grab + xizmat nomlari; nmap mavjud bo'lsa `nmap -sV -T3 --top-ports 20` (sandbox) |
| defense | defense | Listener inventari (psutil); sezgir portlar (21/23/3306/5432/6379/9200/27017/11434) loopback emasda HIGH; config literal-credential tekshiruvi |
| vulnerability | intelligence | Secret/PII skan (secret->`secret_redact` kind) + manifest audit (stale pin CWE-1104, unpinned); pip-audit/trivy/semgrep adapterlari mavjud bo'lsa |
| ai_security | ai_security | InjectionScanner probalari + kengaytirilgan (system-prompt extract, base64/template injection) + benign control |
| web_api | attack | HEAD header tekshiruvi + bounded GET cookie-flags (CWE-614) + Server disclosure + TLS cert expiry (<21 kun finding); ZAP mavjud bo'lsa adapter |
| network | intelligence | Reverse DNS + nslookup/dig adapteri (mavjud bo'lsa) |
| malware_forensics | intelligence | Fayl triage (hash+entropy+MZ/PK magic) + script loader heuristikasi (Invoke-Expression, DownloadString, base64, powershell -enc...) HIGH CWE-506; yara/clamscan adapterlari |
| osint | intelligence | Faqat tool-version qayd etiladi; enumeratsiya siyosat bo'yicha o'chiq, uchinchi shaxs hisoblari taqiqlangan |
| threat_intel | intelligence | Finding'lar uchun CAPEC/ATT&CK mapping + stale pinlar uchun KEV hintlari |
| research | intelligence | CWE sarlavhalari + OWASP mapping evidence |
| remediation | orchestrator | plan/approve/apply/verify + rollback; kindlar: `secret_redact`, `config_patch` (exact-match + `.hackless-bak` backup), `header_add` (record + jonli re-probe) |
| orchestrator | orchestrator | AI Security Orchestrator: VALIDATE fazasida korrelyatsiya, compound risk, confidence, auto/manual readiness, evidence-chain tekshiruvi |

## Ruxsatlar (permission modeli)

Har engine qanday ruxsat talab qilishini e'lon qiladi; Scope ularni beradi:

| Permission | Qachon beriladi (derived) | Talab qiluvchi |
|---|---|---|
| network.active | host/ip/cidr/domain/url_prefix entry | attack, web_api |
| network.passive | host/ip/cidr/domain/url_prefix entry | network |
| filesystem.read | path entry | vulnerability, defense, malware_forensics |
| filesystem.write | path entry (apply/rollback paytida alohida tekshiriladi) | remediation |
| tools.execute | faol scope | tool adapterlar |

- `scope.permissions` berilsa, u derived to'plamni to'liq almashtiradi (qat'iy allow-list).
- Engine talab qilgan ruxsat berilmagan bo'lsa, orchestrator uni ishga tushirmaydi va `scope_refused` (detail: `permission denied: ...`) evidence yozadi.
- Bo'sh/nofaol scope hech qanday ruxsat bermaydi.

## Evidence Engine (hash-zanjir)

- Har `EvidenceRecord` oldingi yozuv hash'ini (`prev_hash`) va o'z SHA-256 hash'ini (`record_hash`) saqlaydi; birinchi yozuv `genesis`dan boshlanadi.
- `verify_evidence_chain()` buzilgan yozuvni aniq `broken_at` bilan qaytaradi; API: `GET /v1/hackless/assessments/{aid}/evidence/verify`.
- Assessmentlar `<config_dir>/hackless/assessments/<id>.json`ga saqlanadi (owner_confirmation matni saqlanmaydi, faqat `owner_confirmation_set` flag). Restartda `load_persisted()` tiklaydi.

## Plugin arxitekturasi

- Pluginlar: `<config_dir>/hackless/plugins/*.py` (yoki manifest `.json`), yuqorida `PLUGIN_MANIFEST = {"id","name","version","kind","description","permissions"}` va `create_engine()`.
- Discovery faqat AST/json manifestni o'qiydi — plugin kodi **ochilmaydi**. Ochish faqat owner `POST /v1/hackless/plugins/{id}/enable` qilganda (yoki oldin enabled bo'lsa startupda) bo'ladi.
- Built-in engine id'lari (`attack`, `orchestrator`, ...) bilan shadow qilish rad etiladi; `engine_id == manifest.id` va `kind` mos bo'lishi shart; engine talab qilgan ruxsatlar manifestda e'lon qilingan bo'lishi shart.
- Plugin engine ham xuddi built-inlar kabi Scope/permission guard va evidence zanjiri ostida ishlaydi.

## Sikl va report

- `run_cycle` haqiqiy 7 faza yozadi: DISCOVER -> ANALYZE -> VALIDATE (OrchestratorEngine) -> PRIORITIZE -> REMEDIATE (plan tayyorlash, apply emas) -> VERIFY (pending) -> REPORT; `phase_history` assessmentda saqlanadi.
- `build_report(a, "json"|"md")`: severity_counts, by_engine, findings+plan, validation, remediation_log, evidence_chain.
- Verification Engine: applydan keyin owning engine qayta ishga tushiriladi, backup mavjudligi va evidence chain tekshiriladi (`verified`, `persisting`, `backup_valid`, `evidence_chain_valid`).

## Xavfsizlik invariantlari (kodda)

- Bo'sh scope = rad etish (wildcard emas); har faol tekshiruv scope + owner_confirmation + muddat talab qiladi.
- Faqat loopback/RFC1918/link-local/.local/.test/.localhost/.internal/.lan — ommaviy hostlar rad etiladi.
- Passive tekshiruvlar faqat workspace_root ichida.
- Remediation: approval token `approve:{fingerprint}` majburiy; config_patch avval `.hackless-bak` backup yozadi.
- Evidence faqat metadata (max 300 belgi), JSONL audit: `<config_dir>/hackless/evidence.jsonl`.
- Og'ir ishlar shared resource admission orqali (`run_with_admission`).

## API

- `GET /v1/hackless/engines`
- `POST /v1/hackless/assessments` {target, owner_confirmation, workspace_root, scope_entries[], engine_ids?}
- `GET /v1/hackless/assessments` (history) · `GET /v1/hackless/assessments/{id}`
- `POST /v1/hackless/assessments/{id}/findings/{fp}/plan|approve|apply|verify|rollback`
- `GET /v1/hackless/assessments/{id}/report?format=json|md`
- `GET /v1/hackless/assessments/{id}/evidence/verify`
- `GET /v1/hackless/plugins` · `POST /v1/hackless/plugins/{id}/enable|disable`

## GUI

`/hackless` sahifasi: 12 engine toggles (ruxsatlar bilan), plugins paneli (enable/disable), history, phase pipeline + orchestrator validatsiya, topilma kartalari plan->approve->apply->verify->rollback, evidence trail, MD report eksporti va chain tekshiruvi.

Qo'shimcha: [OSS baholash](OSS_EVALUATION.md) · [Acceptance](ACCEPTANCE.md)
