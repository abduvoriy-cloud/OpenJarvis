# HACKLESS v3 — Complete Open-Source Integration Audit

**Sana:** 2027-01-01
**Audit qilingan commit:** `7d3f75f4` (HACKLESS v3, `HEAD == origin/main`)
**Muhit:** MSI Thin 15 (16 GB RAM, RTX 2050 4 GB VRAM), Windows, repo `C:/Users/i7/AppData/Local/OpenJarvis/src`
**Maqsad:** yangi kod yozishdan oldin integratsiyalar inventarizatsiyasi va real kod auditini dalillar bilan yakunlash.

> **Yakuniy hukm: HACKLESS v3 100% tayyor emas va barcha OSS loyihalarni birlashtirgan emas.**
> Audit davomida hech qanday yangi OSS vosita o'rnatilmadi va yangi kod yozilmadi. Barcha xulosalar kod inventarizatsiyasi, hostdagi real probe va GitHub repo/litsenziya tekshiruviga asoslangan.

## 1. Metodologiya

1. **Kod inventarizatsiyasi:** `rg` bilan quyidagi fayllar tekshirildi:
   - `src/openjarvis/hackless/` (core, engines, plugins, report)
   - `src/openjarvis/server/hackless_routes.py`
   - `frontend/src/pages/HacklessPage.tsx`
   - `docs/hackless/`
2. **Host runtime probe:** Python skript (`shutil.which` + `importlib.util.find_spec`) hostdagi 27 binary va 15 Python modulni tekshirdi.
3. **Repo/litsenziya tekshiruvi:** GitHub qidiruvlari (web_search) va `raw.githubusercontent.com/LICENSE` fayllari (`curl`). GitHub API `api.github.com` bu tarmoqdan 403 qaytardi, shuning uchun litsenziya matni bevosita LICENSE faylidan olindi.

### Klassifikatsiya ta'riflari

| Belgi | Ma'nosi |
|---|---|
| **real integration** | Kod mavjud, adapter `shutil.which` bilan topadi **va** hozirgi hostda real ishlaydi (probe tasdiqladi) |
| **dormant adapter** | Adapter kodi mavjud, lekin hostda vosita yo'q — hozir ishlamaydi |
| **adapter-only (policy off)** | Adapter faqat versiya/borligini o'qiydi; enum siyosat bilan o'chirilgan |
| **listed-only** | Faqat `tools = (...)` ro'yxatida bor, ishga tushiruvchi kod yo'q |
| **absent** | Kodda umuman havola yo'q |
| **service-only** | Tashqi servis/API, OSS o'rnatish emas |
| **NOT VERIFIED** | Repo/litsenziya yoki qaysi loyiha nazarda tutilgani tasdiqlanmadi |

## 2. Host runtime probe (dalil)

Probe natijasi (`shutil.which` / `find_spec`):

**Mavjud (faqat 4 ta):**
- `nslookup` — `C:\WINDOWS\system32\nslookup.EXE`
- `curl` — `C:\WINDOWS\system32\curl.EXE`
- `docker` — `C:\Program Files\Docker\Docker\resources\bin\docker.EXE`
- `git` — `C:\Program Files\Git\cmd\git.EXE`

**Yo'q (probe `available=false`):**
- Binarylar: `nmap`, `trivy`, `semgrep`, `pip-audit`, `zap.sh`, `zap`, `yara`, `clamscan`, `clamdscan`, `maigret`, `holehe`, `wazuh-agent`, `suricata`, `gitleaks`, `spiderfoot`, `sf.py`, `dig`, `nikto`, `nuclei`, `osv-scanner`, `grype`, `syft`, `shannon`
- Python modullar: `yara`, `maigret`, `holehe`, `shodan`, `semgrep`, `pip_audit`, `trivy`, `strix`, `gideon`, `vigil`, `agentsec`, `pymisp`, `spiderfoot`, `zaproxy`, `gitleaks`

**Xulosa:** audit paytida HACKLESS'ning birorta ham OSS security adapteri hostda real ishlamaydi (nslookup/curl OS vositalari bundan mustasno).

## 3. Kod inventarizatsiyasi (dalil)

| Engine | `tools` (engines.py) | Haqiqiy ishga tushirish kodi | Holat |
|---|---|---|---|
| attack | `("nmap",)` qator 174 | qator 212: `shutil.which("nmap")` → TCP/port probe | dormant adapter |
| defense | `("suricata", "wazuh-agent")` qator 230 | **yo'q** — engine faqat config/posture o'qiydi | **listed-only** |
| vulnerability | `("trivy", "semgrep", "pip-audit")` qator 347 | qator 494/506/516: mos ravishda pip-audit/trivy/semgrep | dormant adapter (native secret/PII/manifest skan ishlaydi) |
| web_api | `("zap.sh", "curl")` qator 627 | qator 791: faqat `zap.sh`; `curl` uchun alohida ejecution topilmadi | dormant adapter + listed `curl` |
| network | `("dig", "nslookup")` qator 812 | qator 834/842: nslookup (mavjud), dig (yo'q) | **real integration** (OS nslookup) |
| malware_forensics | `("yara", "clamscan")` qator 860 | qator 964: `shutil.which` bilan ishga tushirish | dormant adapter |
| osint | `("maigret", "holehe")` qator 985 | qator 994: faqat `--version` probe; enum siyosat bilan o'chirilgan | adapter-only (policy off) |
| threat_intel | `()` qator 1020 | tashqi vosita yo'q | native/local reference |
| research | `()` qator 1065 | tashqi vosita yo'q | native/LLM |
| ai_security | `()` qator 536 | tashqi vosita yo'q | native |
| remediation | `()` qator 1098 | tashqi vosita yo'q | native |
| orchestrator | `()` qator 1425 | tashqi vosita yo'q | native |

Izoh: `BaseEngine.describe()` (qator 54-60) `tools` ro'yxatini `available` flag bilan qaytaradi, shuning uchun GUI'da bor-yo'qligi ko'rinadi — lekin `defense` ro'yxatidagi `suricata`/`wazuh-agent` "integratsiya" emas, faqat e'lon.

**Kodda umuman yo'q (grep 0 natija):** Gideon, Strix, Vigil, SpiderFoot, AgentSec, MISP, Gitleaks, HexStrike, Shannon, Shodan, nikto, nuclei, osv-scanner, grype, syft.

## 4. Loyihalar bo'yicha to'liq jadval

| Loyiha | GitHub repo | Litsenziya (tasdiqlangan) | HACKLESS kodida | Hostda ishlaydimi | Klassifikatsiya |
|---|---|---|---|---|---|
| **Wazuh** | `wazuh/wazuh` | GPL-2.0 (engine qismi AGPL-3.0) | faqat `defense.tools` ro'yxatida | yo'q | listed-only / NOT integrated |
| **Gideon** | `Cogensec/Gideon` (42★, 2026-01) | MIT | yo'q | yo'q | absent |
| **Strix** | `usestrix/strix` | Apache-2.0 (LICENSE tekshirildi) | yo'q | yo'q | absent |
| **Vigil** | nomzodlar: `Vigil-SOC/vigil` (Apache-2.0) yoki `vigil-agency/vigil` (AGPL-3.0) | **noaniq** — bir nechta loyiha "Vigil" | yo'q | yo'q | absent / NOT VERIFIED (qaysi loyiha) |
| **SpiderFoot** | `smicallef/spiderfoot` (25.9k★) | MIT | yo'q | yo'q | absent |
| **AgentSec** | `debu-sinha/agentsec` (Apache-2.0) yoki `semiotic-ai/agentsec` (MIT) | **noaniq** — bir nechta mayda loyiha | yo'q | yo'q | absent / NOT VERIFIED (qaysi loyiha) |
| **MISP** | `MISP/MISP` (6.8k★) | AGPL-3.0 | yo'q | yo'q | absent |
| **HexStrike AI** | `0x4m4/hexstrike-ai` (17.5k★) | MIT | faqat docs eslatmasi | yo'q | absent (docs-only) |
| **Trivy** | `aquasecurity/trivy` | Apache-2.0 | adapter (`vulnerability`) | yo'q | dormant adapter |
| **Semgrep** | `semgrep/semgrep` | LGPL-2.1 (CE engine; qoidalar Semgrep Rules License v1.0) | adapter (`vulnerability`) | yo'q | dormant adapter |
| **Gitleaks** | `gitleaks/gitleaks` | MIT (LICENSE tekshirildi) | yo'q (native SecretScanner bor) | yo'q | absent |
| **YARA** | `VirusTotal/yara` (10.1k★) | BSD-3-Clause (maintenance mode, YARA-X stable) | adapter (`malware_forensics`) | yo'q | dormant adapter |
| **OWASP ZAP** | `zaproxy/zaproxy` (16.6k★) | Apache-2.0 | adapter (`web_api`, zap.sh) | yo'q | dormant adapter |
| **Shannon** | `KeygraphHQ/shannon` | AGPL-3.0 | faqat docs eslatmasi | yo'q | absent (docs-only) |
| **Maigret** | `soxoj/maigret` | MIT (LICENSE tekshirildi) | adapter-only (`osint`) | yo'q | dormant / policy off |
| **Holehe** | `megadose/holehe` (16.3k★) | **GPL-3.0** (avvalgi hujjatda MIT deb xato yozilgan) | adapter-only (`osint`) | yo'q | dormant / policy off |
| **Shodan API** | — (tijorat API) | commercial / API key | docs da ataylab rad etilgan | yo'q | service-only, integratsiya qilinmadi |
| **Suricata** | `OISF/suricata` | GPL-2.0 | faqat `defense.tools` ro'yxatida | yo'q | listed-only / NOT integrated |
| **MITRE ATT&CK** | `mitre-attack/attack-stix-data` | reference data (litsenziya bu pasda tekshirilmadi) | engine ichida lokal reference | native | reference-only |
| **nmap** | `nmap/nmap` | bu pasda tekshirilmadi (NPSL/GPL) | adapter (`attack`) | yo'q | dormant adapter |
| **pip-audit** | `pypa/pip-audit` | bu pasda tekshirilmadi | adapter (`vulnerability`) | yo'q | dormant adapter |
| **ClamAV** | `Cisco-Talos/clamav` | bu pasda tekshirilmadi | adapter (`malware_forensics`) | yo'q | dormant adapter |

## 5. Takroriy funksiyalar va keraksiz og'ir integratsiyalar

| Overlap | Baho |
|---|---|
| Trivy (deps/container) + pip-audit (Python deps) + native manifest audit | Trivy universal; pip-audit faqat Python uchun. Native manifest audit saqlanadi; ikkalasi ham on-demand. |
| Semgrep (SAST) + native SecretScanner | Semgrep kod naqshlari uchun; native SecretScanner doimiy ishlaydi. Overlap qisman, lekin Semgrep qo'shimcha. |
| Gitleaks + native SecretScanner | Gitleaks git tarixini skanlaydi (native buni qilmaydi) — qo'shimcha qiymat, lekin defaultda native yetarli. |
| YARA + ClamAV | YARA fayl klassifikatsiyasi (qoidalar), ClamAV antivirus (imzo DB og'ir). YARA yengilroq — birinchi navbatda YARA. |
| Maigret + Holehe + SpiderFoot | Barchasi OSINT; siyosat uchinchi shaxs enumini taqiqlaydi. SpiderFoot og'ir server + ko'p API kalit; hozircha kerak emas. |
| Wazuh + Suricata | Ikkalasi ham doimiy monitoring agent/daemon; MSI Thin 15 uchun resident og'ir. Native posture yetarli. |
| OWASP ZAP + Shannon + Strix | Uchalasi ham app security testing. ZAP deterministik va yetuk; Shannon/Strix AI-agent bo'lib Docker/LLM talab qiladi. Bir vaqtda bittasi. |
| HexStrike AI | 150+ tool MCP server — HACKLESS'ning o'z orchestrator'i bilan overlap; og'ir. Hozircha kerak emas. |
| Gideon | MIT, lekin Bun/Node + tashqi API kalitlar (OpenRouter/VT/AbuseIPDB/Exa) talab qiladi; HACKLESS'ning native threat_intel/research engine'lari bilan overlap. |

## 6. MSI Thin 15 uchun tavsiya etilgan arxitektura

**Prinsip:** doimiy daemon yo'q; barcha tashqi vositalar faqat on-demand CLI adapter sifatida, `tools.execute` ruxsati va scope ostida. 16 GB RAM / 4 GB VRAM da resident xizmatlar (Wazuh manager, MISP, SpiderFoot, Suricata) ishlamasligi kerak.

| Bosqich | Vositalar | Resurs | Holat |
|---|---|---|---|
| **Tier 1 — yengil, yuqori qiymat** | Gitleaks (Go binary, MIT), YARA (yengil, BSD-3), pip-audit (Python, mavjud venv), Semgrep CE (on-demand) | ~30–100 MB disk, scan vaqtida oz RAM | Tavsiya: birinchi integratsiya |
| **Tier 2 — on-demand, o'rtacha** | Trivy (single binary, Apache-2.0), nmap (mavjud adapter), OWASP ZAP (JVM, faqat web scan paytida 1–2 GB heap) | scan vaqtida o'rtacha | Keyingi bosqich, alohida rozilik bilan |
| **Tier 3 — hozircha defer** | Wazuh (manager+indexer, og'ir), Suricata (NIC capture daemon), MISP (PHP+MySQL+Redis), SpiderFoot (server+API kalitlar), HexStrike (MCP+150 tool), Shannon (Docker+LLM), Strix (Docker/LLM), ClamAV (imzo DB og'ir) | resident og'ir / tashqi kalit | O'rnatilmaydi |
| **Tier 4 — baholangan, lekin past ustuvorlik** | Gideon (Bun + API kalitlar), Vigil / AgentSec (yosh loyihalar, "Vigil"/"AgentSec" nomlari noaniq) | o'rtacha | Avval identity/scope aniqlanishi kerak |

**Dedupe qarori:** har category uchun bitta asosiy vosita:
- Secrets → Gitleaks (git tarixi) + native SecretScanner (doimiy)
- SAST → Semgrep CE
- Dependencies → Trivy (universal) yoki pip-audit (Python)
- Malware/classification → YARA
- Web/API → OWASP ZAP
- OSINT → native passive + owner-scoped (Maigret/Holehe faqat operator qo'lida)
- Threat intel → native + MITRE reference (MISP keyinroq, agar sharing kerak bo'lsa)

## 7. Xavfsizlik va permission talablari

1. **Barcha tashqi vositalar** `tools.execute` ruxsati ostida, faqat scope ichidagi target bilan ishga tushirilishi shart; hozir `BaseEngine` permission modeli mavjud.
2. **Argument sanitizatsiyasi:** `_safe_token` mavjud (nmap/zap/nslookup yo'llarida); yangi adapterlar ham xuddi shu pattern bilan yozilishi kerak (shell=True yo'q, ro'yxat argumentlar, timeout).
3. **Natijalar:** har adapter chiqishi evidence zanjiriga yozilishi va hash-zanjir buzilmasligi kerak; xom chiqishdagi maxfiy ma'lumot redact qilinishi kerak.
4. **Plugin sandbox:** audit doirasida to'liq isbotlanmagan — plugin kodi AST discoveryda ochilmaydi va explicit enable talab qiladi, lekin runtime izolyatsiya (subprocess/OS sandbox) yo'q. Bu alohida xavfsizlik ishi.
5. **Copyleft ogohlantirishi:** MISP, Shannon (AGPL-3.0), Semgrep CE (LGPL-2.1), Wazuh/Suricata/Holehe (GPL). Agar kelajakda tarqatilsa yoki tarmoq servisi sifatida o'zgartirilsa, huquqiy tekshiruv kerak. Hozir faqat lokal CLI chaqiruv (alohida process) — linking yo'q.
6. **Tashqi API kalitlar:** Gideon/HexStrike/Shodan kabi vositalar API kalit va internetga chiqish talab qiladi; lab-only siyosatga mos emas — hozircha kiritilmaydi.

## 8. Aniqlangan muammolar (kod/hujjat)

| # | Muammo | Dalil | Tavsiya |
|---|---|---|---|
| 1 | `DefenseEngine.tools = ("suricata", "wazuh-agent")` integratsiya emas | `engines.py:230`; ishga tushirish kodi yo'q | Keyingi bosqichda ro'yxatdan olib tashlash yoki "planned" deb belgilash |
| 2 | `OSS_EVALUATION.md` da Holehe MIT deb yozilgan | GitHub LICENSE: GPL-3.0 | Hujjatni tuzatish (shu audit bilan) |
| 3 | `OSS_EVALUATION.md` da Shannon "operator tekshiruvi kerak" | GitHub LICENSE: AGPL-3.0 | Tuzatish |
| 4 | `OSS_EVALUATION.md` da HexStrike litsenziyasi noaniq | GitHub: MIT | Tuzatish |
| 5 | `OSS_EVALUATION.md` da Wazuh GPLv2 | Repo: GPL-2.0 + engine AGPL-3.0 | Tuzatish |
| 6 | `web_api.tools` da `curl` bor, lekin maxsus execution yo'q | `engines.py:627` vs faqat `zap.sh` qator 791 | Aniqlashtirish |
| 7 | "Vigil" va "AgentSec" nomlari bilan bir nechta turli repo bor | web qidiruv | Qaysi loyiha kerakligini foydalanuvchi tasdiqlashi kerak |

## 9. Keyingi qadam (foydalanuvchi roziligidan keyin)

1. Shu audit asosida **Tier 1** ni tanlab integratsiya qilish: Gitleaks adapteri, YARA runtime tekshiruvi, pip-audit/Semgrep on-demand.
2. `DefenseEngine` ro'yxatini tuzatish (listed-only muammo).
3. Har bir yangi adapter uchun test + hostda real probe + evidence yozuvi.
4. Tier 2 (Trivy, ZAP) — alohida rozilik bilan, faqat on-demand.
5. Tier 3/4 — hozircha o'rnatilmaydi.

**Hech qanday OSS vosita bu audit davomida o'rnatilmadi.**

## 10. Post-audit: Tier 1 integratsiyasi (2027-01-01, foydalanuvchi roziligidan keyin)

Audit xulosasi o'zgarishsiz (audit vaqtida hech narsa o'rnatilmagan edi). Rozilikdan keyin Tier 1 amalga oshirildi:

- O'rnatildi: Gitleaks 8.30.1 (MIT, ~/.openjarvis/tools/gitleaks/gitleaks.exe), yara-python 4.5.4 (BSD-3, Python moduli), pip-audit 2.10.1 (Apache-2.0, .venv/Scripts), Semgrep CE 1.190.0 (LGPL-2.1, .venv/Scripts).
- Kod: engines.py — _resolve_tool (PATH/venv/user tools), Gitleaks adapteri (redacted JSON, dublikat filtr, secret_redact), Semgrep adapteri (workspace bo'yicha bir marta, JSON->finding), pip-audit (pinned requirements, --no-deps --disable-pip, JSON->HIGH finding, dublikat dedupe), YARA built-in qoidalar (yara-python), DefenseEngine listed-only tools olib tashlandi.
- Xavfsizlik: barcha adapterlar tools.execute ruxsati va HACKLESS_DISABLE_EXTERNAL_TOOLS kill-switch ostida; argumentlar _quote_arg bilan xavfsiz quote qilinadi; Windows path quote xatosi tuzatildi.
- Real smoke: Semgrep subprocess-shell-true topildi (~12s, peak ~750MB); pip-audit 5 unikal vuln (requests==2.19.0, ~2s); Gitleaks fake API key (redacted); YARA loader.ps1 da 3 rule match.
- Testlar: hackless 41 passed, ruff toza. Eski testlar konftest orqali tashqi vositalardan izolyatsiya qilingan; Tier 1 testlari real vositalar bilan ishlaydi.

## 11. Post-audit: Tier 2 / Tier 3 bosqichi (2027-01-01, "hammasi tierlarni ..." direktivasidan keyin)

Foydalanuvchi barcha tierlarni boshlashni va tanlovni menga qoldirdi. MSI Thin 15 (16 GB RAM) chegarasida on-demand, yengil/portable variantlar o'rnatildi; resident og'ir yoki tashqi kalit talab qiladiganlar o'rnatilmadi.

### O'rnatilgan va integratsiya qilingan

- **Trivy 0.77.0** (Apache-2.0) — `~/.openjarvis/tools/trivy/trivy.exe` (~181 MB): `trivy fs --scanners vuln --format json` ish maydoni bo'yicha bir marta; JSON parse, dublikat dedupe, CWE-1395; permission gate; ~18s (DB bilan).
- **nmap 7.92** (NPSL/GPL-2.0) — `~/.openjarvis/tools/nmap` portable: `-sT -Pn -T3 -p <lab ports> -oX`; XML open port parse; Npcap yo'qligi uchun connect mode (warning), lab scope hostga; permission gate.
- **OWASP ZAP 2.17.1** (Apache-2.0) + **Temurin JRE 17.0.21.1** — `~/.openjarvis/tools/zap`, `~/.openjarvis/tools/java`: `-daemon -silent -dir tools/zap/home` 127.0.0.1 random port, random API key; faqat spider + passive scan (baseline, active scan YO'Q); `-Xmx768m`; ~18s; har safar API shutdown; permission gate.
- **ClamAV 1.5.5** (GPL-2.0) — `~/.openjarvis/tools/clamav` (MSI'dan msiexec /a bilan portable extract; dev .pdb/.lib olib tashlangan): `freshclam` DB (main 63, daily 28228, bytecode 339; ~113 MB); `clamscan --database --infected --recursive`; infected output -> HIGH CWE-506; resolver `clamav` subdir alias.
- **Kod:** `engines.py` — `_resolve_zap`, `_parse_trivy_report`, `_parse_nmap_xml`, `_parse_clamscan_output`, `_zap_risk_level`; Trivy per-manifest eski adapteri olib tashlanib, workspace bo'yicha bir marta ishlaydigan qilindi; nmap `shutil.which` dan `_resolve_tool` + permission gate ga o'tkazildi; ZAP `-quickurl` dan daemon API baseline ga o'tkazildi.
- **Tozalash:** `web_api.tools` dan integratsiyasiz `curl` olib tashlandi (audit #6); `osint.tools` dan maigret/holehe olib tashlandi — uchinchi shaxs username/email enumeratsiyasi HACKLESS chegarasi bilan taqiqlangan, listed-only e'lon qilinmaydi.

### Real tekshiruv dalillari

- **Unit/smoke:** Trivy `requests==2.19.0, flask==0.12.2` -> 9 unikal vuln (JSON parse); nmap 127.0.0.1 -> open [8000, 11434], ~6s; ZAP baseline temp HTTP serverda 15 alert, 18.4s; ClamAV benign scan rc=0.
- **Jonli E2E (exe server, 2027-01-01):**
  - Workspace assessment (vulnerability + malware_forensics): 34.8s, Trivy 9, pip-audit 9, Semgrep 1, Gitleaks, YARA 3; keyin ClamAV resolver tuzatilgach qayta yugurtirildi: 50.0s, `clamscan_scan ok infected=0`, engines endpoint `clamscan=True`.
  - Web/attack assessment (`http://127.0.0.1:8000`, attack + web_api): 100.9s, nmap `ok=True open=[8000, 11434]`, `zap_scan ok alerts=20 findings=16 informational=4 spider=100`, evidence chain valid (25 yozuv).
- **Testlar:** `tests/hackless/` 51 passed, ruff toza; conftest eski testlarda tashqi vositalar (jumladan ZAP) izolyatsiyalangan.

### On-demand cheklovlar / halol eslatmalar

- ClamAV EICAR test faylini Windows Defender real-time himoyasi bloklaydi (`Can't open file ...: 225`); shuning uchun ClamAV'ning real infected skani hostda EICAR bilan tasdiqlanmadi. Benign fayl skani rc=0 va infected output mapping unit test bilan tekshirilgan.
- Trivy DB yangilanishi va Semgrep `--config auto` internet talab qiladi; oflayn bo'lsa evidence'da xato yoziladi, native skanerlar ishlashda davom etadi.
- ZAP — JVM ~768 MB heap bilan on-demand; doimiy daemon emas. Docker daemon bu mashinada ishlamayapti (Shannon/Strix uchun muhim).
- pip-audit va Trivy bir xil Python paketlar uchun turli ID (PYSEC vs CVE) bilan ikkalasi ham finding berishi mumkin — ikki mustaqil manba sifatida qoldirildi.

### O'rnatilmagan Tier 3 / Tier 4 (sabab bilan)

- **Wazuh** — manager+indexer resident og'ir; yolg'iz agent labda qiymat bermaydi (native listener/posture yetarli).
- **Suricata** — NIC capture daemon, Npcap/admin driver talab qiladi.
- **MISP** — PHP+MySQL+Redis stack + sharing; hozircha threat intel native/MITRE bilan.
- **SpiderFoot** — server + ko'p API kalit; OSINT uchinchi shaxs enum siyosatiga mos emas.
- **HexStrike** — MCP + ~150 tool, janubiy og'ir, API kalitlar.
- **Shannon / Strix** — Docker + LLM talab qiladi; Docker daemon ishlamayapti, tashqi kalit.
- **Gideon** — Bun/Node + OpenRouter/VT/AbuseIPDB/Exa API kalitlari; native threat_intel/research bilan overlap.
- **Vigil / AgentSec** — bir nechta turli loyiha nomi, identifikatsiya noaniq; avval qaysi loyiha ekanini foydalanuvchi tasdiqlashi kerak.
- **Shodan / Maigret / Holehe** — tashqi API kalit yoki uchinchi shaxs enumeratsiyasi; lab-only/owner-scoped siyosatga zid.
