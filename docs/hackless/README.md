# HACKLESS — Hybrid AI Cybersecurity Platform (lab-only)

HACKLESS is OpenJarvis ichidagi alohida kibermuhafaza platformasi: Attack va Defense engine alohida, AI Security Orchestrator ularni boshqaradi.

## Sikl

DISCOVER -> ANALYZE -> VALIDATE -> PRIORITIZE -> REMEDIATE -> VERIFY -> REPORT

## Engine'lar (12)

| Engine | Kind | Vazifa |
|---|---|---|
| attack | attack | Scope-gated TCP banner grab + xizmat nomlari; nmap mavjud bo'lsa `-sT -Pn -p <lab ports> -oX` (XML parse, permission gate, sandbox) |
| defense | defense | Listener inventari (psutil); sezgir portlar (21/23/3306/5432/6379/9200/27017/11434) loopback emasda HIGH; config literal-credential tekshiruvi |
| vulnerability | intelligence | Secret/PII skan (secret->secret_redact kind) + manifest audit (stale pin CWE-1104, unpinned); Gitleaks dir-skan (redacted, dublikatlar filtrlanadi); Semgrep CE ish maydoni bo'yicha bir marta; pip-audit faqat aniq pinlangan requirements.txt uchun (--no-deps); Trivy fs vuln skan ish maydoni bo'yicha bir marta (JSON parse, dedupe, CWE-1395) |
| ai_security | ai_security | InjectionScanner probalari + kengaytirilgan (system-prompt extract, base64/template injection) + benign control |
| web_api | attack | HEAD header tekshiruvi + bounded GET cookie-flags (CWE-614) + Server disclosure + TLS cert expiry (<21 kun finding); ZAP baseline (spider + passive scan) loopback daemon API orqali (on-demand, API key, faqat scope URL) |
| network | intelligence | Reverse DNS + nslookup/dig adapteri (mavjud bo'lsa) |
| malware_forensics | intelligence | Fayl triage (hash+entropy+MZ/PK magic) + script loader heuristikasi (Invoke-Expression, DownloadString, base64, powershell -enc...) HIGH CWE-506; YARA built-in 4 qoida yara-python orqali (skript/PE tekshiruvi); ClamAV clamscan (`--database`, infected output -> HIGH finding) |
| osint | intelligence | Faqat siyosat evidence; maigret/holehe integratsiya qilinmagan va e'lon qilinmaydi (uchinchi shaxs enumeratsiyasi taqiqlangan) |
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

## Tier 1 tashqi vositalar (2027-01-01 dan)

Auditdan keyin tasdiqlangan Tier 1 to'plami o'rnatildi; barchasi faqat on-demand va tools.execute ruxsati ostida ishlaydi:

| Vosita | Versiya | Litsenziya | Joylashuv | Ishlatilishi |
|---|---|---|---|---|
| Gitleaks | 8.30.1 | MIT | ~/.openjarvis/tools/gitleaks/gitleaks.exe | gitleaks dir redacted JSON report; native SecretScanner bilan bir xil fayldagi dublikatlar filtrlanadi |
| YARA | yara-python 4.5.4 | BSD-3 | venv Python moduli | 4 built-in qoida (PowerShell encoded, download cradle, loader APIs, PE suspicious strings); suspicious fayllar (<=50, 1MB) |
| pip-audit | 2.10.1 | Apache-2.0 | .venv/Scripts/pip-audit.exe | faqat aniq pinlangan requirements.txt (--no-deps --disable-pip); CVE'lar HIGH finding |
| Semgrep CE | 1.190.0 | LGPL-2.1 | .venv/Scripts/semgrep.exe | ish maydoni bo'yicha bir marta --config auto; ~10-14s, peak ~750MB RAM (on-demand) |

- HACKLESS_DISABLE_EXTERNAL_TOOLS=1 env flag barcha tashqi tool adapterlarini o'chiradi.
- DefenseEngine ro'yxatidan integratsiya qilinmagan suricata/wazuh-agent olib tashlandi (avval listed-only edi).
- Tool qidirish: PATH -> venv Scripts -> ~/.openjarvis/tools. Ruxsat yetmasa evidence *_skipped: permission denied: tools.execute yoziladi.
- Semgrep --config auto registry qoidalarini internetdan oladi va metrics yuborishi mumkin (CE standarti); oflayn muhitda semgrep adapteri evidence yozib o'tkazib yuboradi.

## Tier 2 tashqi vositalar (2027-01-01 dan)

Barchasi on-demand, `tools.execute` ruxsati va `HACKLESS_DISABLE_EXTERNAL_TOOLS=1` kill-switch ostida:

| Vosita | Versiya | Litsenziya | Joylashuv | Ishlatilishi |
|---|---|---|---|---|
| Trivy | 0.77.0 | Apache-2.0 | ~/.openjarvis/tools/trivy/trivy.exe | `trivy fs --scanners vuln --format json` ish maydoni bo'yicha bir marta; JSON parse + dedupe; ~18s (birinchi DB bilan) |
| nmap | 7.92 | NPSL/GPL-2.0 | ~/.openjarvis/tools/nmap/nmap.exe | `-sT -Pn -T3 -p <lab ports> -oX` scope hostga; XML parse open portlar; Npcap yo'q → connect mode |
| OWASP ZAP | 2.17.1 (+ Temurin JRE 17.0.21.1) | Apache-2.0 | ~/.openjarvis/tools/zap, ~/.openjarvis/tools/java | `-daemon -silent` 127.0.0.1 random port, API key; spider + passive scan (baseline, active scan YO'Q); ~18s, `-Xmx768m` |
| ClamAV | 1.5.5 | GPL-2.0 | ~/.openjarvis/tools/clamav | `freshclam` DB (~113MB) + `clamscan --database --infected`; infected output -> HIGH CWE-506 |

- ZAP faqat `scope.check_url` o'tgan http/https lab URL uchun; API faqat 127.0.0.1'da, random API key bilan; daemon har safar shutdown qilinadi.
- ZAP `-dir ~/.openjarvis/tools/zap/home` ishlatadi (foydalanuvchi home'iga aralashmaydi).
- `web_api.tools` dan integratsiyasiz `curl` olib tashlandi; `osint.tools` dan maigret/holehe olib tashlandi (siyosat).
- ClamAV Windows Defender bilan bir vaqtda EICAR test faylini skan qilolmaydi (Defender faylni bloklaydi); benign fayl skani rc=0 tasdiqlangan, infected output parser unit test bilan tekshirilgan.
- Tier 3/4 (Wazuh, Suricata, MISP, SpiderFoot, HexStrike, Shannon, Strix, Gideon, Vigil/AgentSec) o'rnatilmadi — resident og'ir / Docker+LLM / tashqi API kalit / loyiha identifikatsiyasi noaniq (audit 11-bo'limga qarang).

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
- `GET /v1/hackless/assessments` (history; summary includes `created_at`, `updated_at`, `severity_counts`, `engines`, `evidence_head`) · `GET /v1/hackless/assessments/{id}`
- `POST /v1/hackless/scope/validate` {target, workspace_root, owner_confirmation, scope_entries[]} — hech qanday probe ishga tushirmaydi, faqat scope/permission/target natijasini qaytaradi
- `GET /v1/hackless/tools?refresh=true|false` — real binar inventari (mavjudligi, versiyasi, yo'li, engine mapping, oxirgi ishlatilgani, unavailable ro'yxati, tools directory)
- `POST /v1/hackless/assessments/{id}/findings/{fp}/plan|approve|apply|verify|rollback`
- `GET /v1/hackless/assessments/{id}/report?format=json|md`
- `GET /v1/hackless/assessments/{id}/evidence/verify`
- `GET /v1/hackless/plugins` (plugin kartalari + `directory` + manifest `diagnostics`) · `POST /v1/hackless/plugins/{id}/enable|disable`

## GUI — dedicated HACKLESS workspace (2027-01-01)

`/hackless/*` — OpenJarvis’ning umumiy Layout’idan tashqarida alohida grafit/cyan ish maydoni; Sidebar’dagi “Run HACKLESS” tugmasi va Dashboard’dagi “HACKLESS Lab Security” kartasi orqali ochiladi. A–H bo‘limlari:

| Bo‘lim | Route | Mazmun |
|---|---|---|
| A · Command Center | `/hackless` | `/v1/status`, `/v1/resources`, engine/tool inventari, assessment tarixi, oxirgi pipeline va halol unavailable ro‘yxati |
| B · AI Security Brain | `/hackless/brain` | `POST /v1/chat/completions` (`stream:false`, `no_context:true`) orqali OpenJarvis’da tanlangan chat model bilan lab-only maslahat; assessment konteksti ixtiyoriy, javob simulyatsiya qilinmaydi |
| C · Security Engines | `/hackless/engines` | 12 engine, kind, permission, phase hook, tool mavjudligi va qidiruv/filtr |
| D · Security Operations | `/hackless/operations` | target/workspace, scope entry’lari, owner confirmation (faqat xotirada, localStorage’ga yozilmaydi), real `scope/validate` va assessment ishga tushirish |
| E · Remediation Center | `/hackless/remediation` | plan → approve → apply → verify → rollback; approval token talab qiladi, manual kind’lar auto-apply qilinmaydi, `.hackless-bak` backup |
| F · Security Tools Center | `/hackless/tools` | real inventar, available/unavailable, versiya/yo‘l/engine mapping, `?refresh=true` |
| G · Plugin Center | `/hackless/plugins` | plugin kartalari (file, sha256, permissions, enabled/loaded), enable/disable, manifest diagnostics va halol bo‘sh holat |
| H · Evidence & Reports | `/hackless/evidence` | findings jadvali/qidiruv/severity filtr, finding detail, hash-zanjirli evidence trail, on-demand chain verify, Markdown/JSON preview va yuklab olish, fingerprint bo‘yicha baseline comparison |

Workspace holati (`target`, `workspaceRoot`, scope entry’lari, tanlangan engine/assessment) xavfsiz maydonlar bilan `localStorage`’da saqlanadi; owner confirmation va acknowledgement faqat xotirada qoladi. Barcha ko‘rsatkichlar backend javobidan olinadi; yuklanish/xato/bo‘sh holatlar ochiq ko‘rsatiladi.

**Halol cheklovlar:** assessment bekor qilish (cancel) endpoint’i yo‘q; ZAP faqat passive baseline; Docker daemon yo‘q; Tier 3/4 og‘ir vositalar o‘rnatilmagan; `dig` yo‘q; plugin’lar hozircha o‘rnatilmagan; ClamAV EICAR Windows Defender bloklashi sababli tasdiqlanmagan.

Qo'shimcha: [OSS baholash](OSS_EVALUATION.md) · [Acceptance](ACCEPTANCE.md)
