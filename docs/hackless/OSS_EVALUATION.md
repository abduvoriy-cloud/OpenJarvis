# HACKLESS — OSS nomzodlar bahosi (o'rnatish amalga oshirilmadi)

Barcha nomzodlar: kod/litsenziya/xavfsizlik/resurs/overlap baholandi; hech biri avtomatik o'rnatilmadi. Adapterlar `shutil.which` bilan probe qilinadi, yo'q bo'lsa native minimal tekshiruv yoki evidence yozuvi chiqadi — jim muvaffaqiyat hech qachon berilmaydi.

| Nomzod | Litsenziya | Resurs (MSI Thin 15 / 16GB / RTX2050 4GB) | Overlap | Hukm |
|---|---|---|---|---|
| HexStrike AI | MIT | MCP server, og'ir | Attack engine adapter sifatida mos | Kelajak adapter; hozir TCP connect native |
| Shannon | AGPL-3.0 | konteyner talab qiladi | Web/API | Kelajak adapter; hozir HEAD+TLS native |
| Maigret | MIT | yengil | OSINT | Faqat owner-scoped; uchinchi shaxs lookup siyosat bilan o'chirilgan |
| Holehe | GPL-3.0 | yengil | OSINT | Xuddi shunday |
| Shodan API | tijorat/API kalit | tarmoq | Threat intel | Kalit talab qiladi; lab-only siyosatga zid ommaviy qidiruv — integratsiya qilinmadi |
| Wazuh | GPL-2.0 (+AGPL-3.0 engine) | agent + manager og'ir | Defense | Laboratoriya kompyuterida manager o'rnatilmaydi; agent probe mavjudlik uchun |
| Suricata | GPLv2 | dameon og'ir | Network/Defense | On-demand adapter; native DNS/inventar yetarli |
| Trivy | Apache-2.0 | skaner og'ir | Vulnerability | Adapter probed; native secret/PII skan ishlaydi |
| Semgrep | LGPL-2.1 | o'rta | Vulnerability | Adapter probed |
| YARA | BSD-3 | yengil | Malware | Probe; native hash triage ishlaydi |
| OWASP ZAP | Apache-2.0 | Java og'ir | Web/API | On-demand; native header/TLS yetarli |
| MITRE ATT&CK | reference data | ma'lumot | Threat intel | Offline reference yozuvi sifatida ishlatiladi |


> **2027-01-01:** To'liq kod/runtime/litsenziya auditi: [OSS_AUDIT_v3.md](OSS_AUDIT_v3.md).
> Unda har bir loyiha uchun GitHub repo, tasdiqlangan litsenziya, HACKLESS kodidagi holat
> (real integration / dormant adapter / listed-only / absent) va host probe natijalari berilgan.
> Qisqa hukm: audit vaqtida hech bir OSS security adapteri hostda real ishlamaydi; HACKLESS 100% tayyor emas.
>
> **Yangilanish (2027-01-01):** keyin Tier 1 (Gitleaks, YARA, pip-audit, Semgrep CE), Tier 2 (Trivy, nmap, OWASP ZAP) va Tier 3 dan ClamAV real o'rnatilib integratsiya qilindi; qolgan Tier 3/4 (Wazuh, Suricata, MISP, SpiderFoot, HexStrike, Shannon, Strix, Gideon, Vigil/AgentSec) o'rnatilmadi. Batafsil: [OSS_AUDIT_v3.md](OSS_AUDIT_v3.md) 10–11-bo'limlar.

## Xulosa

Eng senga mos minimal to'plam allaqachon OpenJarvis ichida: SecretScanner, PIIScanner, InjectionScanner, subprocess sandbox, resource admission, audit. Tashqi og'ir vositalar faqat operator tanlovi bilan, on-demand ulanadi.
