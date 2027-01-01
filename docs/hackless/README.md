# HACKLESS — Hybrid AI Cybersecurity Platform (lab-only)

HACKLESS is OpenJarvis ichidagi alohida kibermuhafaza platformasi: Attack va Defense engine alohida, AI Security Orchestrator ularni boshqaradi.

## Sikl

DISCOVER -> ANALYZE -> VALIDATE -> PRIORITIZE -> REMEDIATE -> VERIFY -> REPORT

## Engine'lar (11 + remediation)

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

## GUI

`/hackless` sahifasi: engine toggles, assessment ishga tushirish, history ro'yxati, topilma kartalari plan->approve->apply->verify->rollback bilan, evidence trail paneli.

Qo'shimcha: [OSS baholash](OSS_EVALUATION.md) · [Acceptance](ACCEPTANCE.md)
