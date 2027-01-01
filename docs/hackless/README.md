# HACKLESS — Hybrid AI Cybersecurity Platform (lab-only)

HACKLESS is OpenJarvis ichidagi alohida kibermuhafaza platformasi: Attack va Defense engine alohida, AI Security Orchestrator ularni boshqaradi.

## Sikl

DISCOVER -> ANALYZE -> VALIDATE -> PRIORITIZE -> REMEDIATE -> VERIFY -> REPORT

## Engine'lar (11 + remediation)

| Engine | Kind | Vazifa |
|---|---|---|
| attack | attack | Scope-gated lab recon (TCP connect, nmap mavjudligi provayder sifatida) |
| defense | defense | Ish stantsiyasi holati, config bind-posture |
| vulnerability | intelligence | Workspace secret/PII passive skan (mavjud SecretScanner/PIIScanner) |
| ai_security | ai_security | InjectionScanner probalari (mavjud scanner) |
| web_api | attack | HEAD security headers + TLS handshake |
| network | intelligence | DNS inventar |
| malware_forensics | intelligence | Fayl triage (hash+size), YARA/ClamAV probed |
| osint | intelligence | Faqat adapter mavjudligi; uchinchi shaxs hisoblari taqiqlangan |
| threat_intel | intelligence | Offline MITRE/KEV reference yozuvi |
| research | intelligence | CWE mapping evidence |
| remediation | orchestrator | plan/approve/apply/verify, backup+rollback config_patch uchun |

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
- `POST /v1/hackless/assessments/{id}/findings/{fp}/plan|approve|apply|verify`

## GUI

`/hackless` sahifasi: engine katalogi, assessment ishga tushirish, topilma kartalari plan->approve->apply->verify bilan.

Qo'shimcha: [OSS baholash](OSS_EVALUATION.md) · [Acceptance](ACCEPTANCE.md)
