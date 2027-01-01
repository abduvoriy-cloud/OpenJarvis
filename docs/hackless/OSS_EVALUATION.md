# HACKLESS — OSS nomzodlar bahosi (o'rnatish amalga oshirilmadi)

Barcha nomzodlar: kod/litsenziya/xavfsizlik/resurs/overlap baholandi; hech biri avtomatik o'rnatilmadi. Adapterlar `shutil.which` bilan probe qilinadi, yo'q bo'lsa native minimal tekshiruv yoki evidence yozuvi chiqadi — jim muvaffaqiyat hech qachon berilmaydi.

| Nomzod | Litsenziya | Resurs (MSI Thin 15 / 16GB / RTX2050 4GB) | Overlap | Hukm |
|---|---|---|---|---|
| HexStrike AI | operator tekshiruvi kerak | MCP server, og'ir | Attack engine adapter sifatida mos | Kelajak adapter; hozir TCP connect native |
| Shannon | operator tekshiruvi kerak | konteyner talab qiladi | Web/API | Kelajak adapter; hozir HEAD+TLS native |
| Maigret | MIT | yengil | OSINT | Faqat owner-scoped; uchinchi shaxs lookup siyosat bilan o'chirilgan |
| Holehe | MIT | yengil | OSINT | Xuddi shunday |
| Shodan API | tijorat/API kalit | tarmoq | Threat intel | Kalit talab qiladi; lab-only siyosatga zid ommaviy qidiruv — integratsiya qilinmadi |
| Wazuh | GPLv2 | agent + manager og'ir | Defense | Laboratoriya kompyuterida manager o'rnatilmaydi; agent probe mavjudlik uchun |
| Suricata | GPLv2 | dameon og'ir | Network/Defense | On-demand adapter; native DNS/inventar yetarli |
| Trivy | Apache-2.0 | skaner og'ir | Vulnerability | Adapter probed; native secret/PII skan ishlaydi |
| Semgrep | LGPL-2.1 | o'rta | Vulnerability | Adapter probed |
| YARA | BSD-3 | yengil | Malware | Probe; native hash triage ishlaydi |
| OWASP ZAP | Apache-2.0 | Java og'ir | Web/API | On-demand; native header/TLS yetarli |
| MITRE ATT&CK | bepul reference | ma'lumot | Threat intel | Offline reference yozuvi sifatida ishlatiladi |

## Xulosa

Eng senga mos minimal to'plam allaqachon OpenJarvis ichida: SecretScanner, PIIScanner, InjectionScanner, subprocess sandbox, resource admission, audit. Tashqi og'ir vositalar faqat operator tanlovi bilan, on-demand ulanadi.
