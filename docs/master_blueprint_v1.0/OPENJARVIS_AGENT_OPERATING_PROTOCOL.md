# OPENJARVIS — AGENT OPERATING PROTOCOL

**Master Development Blueprint v1.0 hamroh hujjati**

| Maydon | Qiymat |
|---|---|
| Versiya | v1.0 |
| Sana | 2026-12-23 |
| Amal qiladi | Barcha implementation agentlari va yordamchi agentlar |
| Asosiy tamoyil | Avval o‘qish → kichik o‘zgarish → tekshirish → evidence bilan hisobot |
| Maksimal mission scope | Bitta mission spec’i (20 maydon) |
| Hozirgi keyingi mission | **—** (barcha 29 mission DONE; `OJ-P13-M02` **DONE** — **RELEASE ACCEPTED**) |
| Joriy weighted progress | **100.00%** (DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0) |

> **Agent uchun qat’iy qoida:** “I don’t just tell you what I can do. I prove what I’ve done.” Har bir da’vo test, probe, log, trace yoki screenshot bilan tasdiqlanadi.

## 1. Mission hayotiy sikli

```text
READY → IN PROGRESS → VERIFYING → DONE
                    ↘ BLOCKED / FAILED → (tuzatish) → READY
```

| Bosqich | Nima qilinadi | Majburiy chiqish |
|---|---|---|
| Pre-flight | Mission spec, dependency, git snapshot, service health, backup | Yozma pre-flight natijasi |
| Plan | Kichik qadamlar, fayllar, testlar, rollback | Qisqa plan |
| Implement | Faqat scope ichidagi o‘zgarish | Diff/patch |
| Verify | Unit/integration/live probe; evidence yig‘ish | Test log + evidence |
| Review | Acceptance mezonlariga solishtirish | PASS / PARTIAL / FAIL / BLOCKED |
| Report | Tracker, changelog, current state yangilash | Yakuniy hisobot |

## 2. 16 ta majburiy qoida

1. **Mission ID’siz ish boshlamaslik.** Har bir topshiriq blueprint mission’iga yoki aniq yangi spec’ga bog‘lanadi.
2. **Avval o‘qish.** Kod, test, config va runtime holatini o‘zgartirishdan oldin tekshirish.
3. **Non-destructive Git.** `git reset`, `git clean`, `git restore`, `git checkout`, staging yoki commit — egasining aniq buyrug‘isiz taqiqlanadi. Dirty tree saqlanadi.
4. **Source va config chegarasi.** Mission scope’idan tashqari fayllarga tegmaslik. Model routing, voice, wake, startup va Windows settings’ni asossiz o‘zgartirmaslik.
5. **Secret yo‘q.** Secret’ni chop etish, chat’ga so‘rash, faylga hardcode qilish yoki hujjatga qo‘shish taqiqlanadi. Config auditida redaction.
6. **Isolation.** Xavfli testlar va write/approval testlari vaqtinchalik `OPENJARVIS_HOME`’da. Real user DB va fayllariga tegmaslik.
7. **Kichik, qaytariladigan o‘zgarish.** Bir mission — bitta aniq maqsad; katta refactor alohida mission.
8. **Acceptance oldindan.** O‘zgartirishdan oldin qanday test/evidence mission’ni DONE qilishini yozish.
9. **Approval chegarasi.** Riskli amal, file write, desktop action yoki tashqi ta’sir approval’siz bajarilmaydi. Policy’ni agent o‘zi pasaytirmaydi.
10. **To‘xtash qoidasi.** Dependency ochiq, unknown holat yoki test fail bo‘lsa — taxmin qilib davom etmaslik; `BLOCKED` yoki `FAILED` deb yozish.
11. **Evidence-first.** “Bajarildi” deyishdan oldin test, probe, log yoki screenshot olish. O‘lchovsiz performance da’vosi yo‘q.
12. **Muvaffaqiyatsizlikni yashirmaslik.** HTTP 200 ichida error, bo‘sh ro‘yxat yoki noto‘g‘ri “ishladi” xulosasi taqiqlanadi.
13. **Regression.** Har o‘zgarishdan keyin eng arzon tegishli testlar; critical o‘zgarishda phase suite.
14. **Backup/rollback.** O‘zgartirishdan oldin qaytarish yo‘li yoziladi; destructive amal oldidan backup.
15. **Progress hisoboti.** Har bosqichda qisqa update: nima qilindi, nima tekshirildi, nima ochiq.
16. **Yakuniy hisobot.** Mission ID, o‘zgargan fayllar, test natijalari, evidence yo‘li, qolgan risklar va keyingi mission ko‘rsatiladi.

## 3. Pre-flight checklist

Har bir mission boshida:

- [ ] Mission ID, 20 maydonli spec va status (`READY` yoki `NEXT`) aniq.
- [ ] Barcha dependency’lar DONE yoki istisno yozma asoslangan.
- [ ] `git status --porcelain` snapshot olingan; dirty tree saqlanadi.
- [ ] Repository HEAD va branch qayd etilgan.
- [ ] API health: `/health` 200.
- [ ] `/v1/info` kutilgan model/agent/engine bilan mos.
- [ ] Ollama `/api/ps`: 4B yuklangan bo‘lsa `size_vram=0`.
- [ ] Config model `qwen3.5:4b`; `enable_fast_lane` default-off; 9B yuklanmagan.
- [ ] Wake listener command’ida `--no-keep-awake` (agar tegishli bo‘lsa).
- [ ] Test uchun isolated `OPENJARVIS_HOME` tayyor.
- [ ] Backup va rollback yo‘li yozilgan.
- [ ] Secret ishlatilmaydi; loglar sanitized bo‘ladi.

Agar mission write qiladigan bo‘lsa, avval backup/rollback rejasi tayyor bo‘lishi shart.

## 4. Taqiqlangan amallar

### 4.1 Git

- `git reset --hard`
- `git clean -fd` yoki `git clean -fdx`
- `git checkout -- .`, `git restore .`
- Ruxsatsiz staging yoki commit
- Boshqa missionning o‘zgarishlarini qaytarish

Dirty tree avvaldan mavjud (697 porcelain entry baseline). Agent faqat o‘z mission fayllarini biladi; qolgan fayllarga tegmaydi.

### 4.2 Secret va maxfiylik

- `.env`, token, key, password fayllarini o‘qish yoki chop etish.
- Foydalanuvchidan secret’ni chat’ga yozishni so‘rash.
- Config’dagi secret qiymatini hujjat, log yoki PDF’ga qo‘shish.
- Real suhbat, audio yoki ekran mazmunini ruxsatsiz saqlash.

### 4.3 Foydalanuvchi ma’lumotlari

- Real `C:/Users/i7/.openjarvis/memory.db`, session store yoki foydalanuvchi hujjatlarini test uchun o‘zgartirish/o‘chirish.
- Real desktop oynalarda approval’siz click/type.
- Real tashqi xizmatga xabar, email yoki OAuth oqimini ruxsatsiz yuborish.

### 4.4 Runtime va invariantlar

- 4B modelni GPU’ga majburiy offload qilish (`size_vram>0`).
- 2B fast lane’ni default yoqish.
- 9B modelni avtomatik yuklash yoki default qilish.
- Cloud inference’ni majburiy dependency qilish.
- Wake listener’dan `--no-keep-awake`ni olib tashlash.
- Voice `bm_george` yoki boshqa config’ni mission scope’siz o‘zgartirish.
- Startup VBS yoki Windows settings’ni ruxsatsiz o‘zgartirish.

### 4.5 Test va hisobot

- Testni o‘chirish, skip qilib “pass” ko‘rsatish yoki flaky’ni yashirish.
- HTTP 200 bo‘lgani uchun error JSON’ni “success” deb hisoblash.
- O‘lchovsiz performance da’vosi.
- Boshqa agentning ochiq mission’ini ruxsatsiz o‘zgartirish.

## 5. Stop conditions (`BLOCKED`)

Agent ishni to‘xtatib `BLOCKED` deb belgilaydi, agar:

1. Mission dependency’si bajarilmagan yoki evidence yo‘q.
2. Required service (API/Ollama/GUI) ishlamayapti va scope uni tuzatishga ruxsat bermaydi.
3. Test muhiti real foydalanuvchi ma’lumotiga ta’sir qilishi mumkin.
4. Secret kerak, lekin u mavjud emas yoki ochiq matnda so‘ralishi kerak bo‘lsa.
5. Model routing, voice yoki startup invariantini buzish talab qilinsa.
6. Approval talab qilinadigan amal uchun approval olinmasa.
7. Test fail sababi noma’lum va taxminiy tuzatish xavfli bo‘lsa.
8. Destructive Git yoki DB amali talab qilinsa.
9. Mission scope’idan tashqari katta refactor zarur bo‘lsa.
10. Full suite yoki resurs limiti mission timeout’idan oshib ketsa (qayta rejalashtirish kerak).

`BLOCKED` sababi aniq yoziladi: nima yetishmayapti, kim/qaysi mission uni hal qiladi, qanday evidence kerak.

## 6. Retry va recovery

- Retry faqat sabab tushunarli bo‘lsa va bounded (odatda ≤3) bo‘ladi.
- Har retry sababi log’ga yoziladi; bir xil xato takrorlansa to‘xtash.
- Test flaky bo‘lsa standalone rerun; farq bo‘lsa “flaky” deb belgilanadi, “pass” deb yashirilmaydi.
- Xato o‘zgarish bo‘lsa rollback qilinadi va root cause yoziladi.
- Runtime service restart faqat zarur bo‘lsa va boshqa xizmatlarga ta’sir hisobga olingan holda.
- Recovery playbook: backup’dan tiklash, sababni tuzatmasdan qayta urinmaslik.

## 7. Evidence standarti

```text
evidence/<mission_id>/<YYYYMMDD-HHMMSS>/
  manifest.json        # mission, timestamp, actor, env, config hash (secret'siz)
  commands.log         # read-only/test buyruqlar (secret'siz)
  test-output.txt      # pytest yoki probe summary
  runtime-probe.json   # HTTP/CLI natijalari, secret'siz
  screenshots/         # kerak bo‘lsa
  acceptance.md        # PASS/FAIL/BLOCKED, criteria va izoh
```

Har bir evidence’da:

- Mission ID va sana.
- Repository HEAD va dirty snapshot holati.
- Ishlatilgan isolated home yoki live read-only ekani.
- Buyruq yoki test nomi.
- Natija (summary, muhim qator).
- Qolgan risk yoki chetlanish.

## 8. Kommunikatsiya standarti

Progress update qisqa bo‘lsin:

```text
Mission: OJ-P2-M02
Holat: IN PROGRESS
Qilindi: 91 advertised tool va capability/risk inventari o‘qildi.
Tekshirildi: pytest ... (natija).
Ochiq: tool contract matrix va approval bypass testlari.
Keyingi: schema testlari va evidence.
```

Yakuniy hisobot:

```text
Mission: OJ-P2-M02 — Capability/permission matrix & tool contract tests
Natija: PASS / PARTIAL / FAIL / BLOCKED
O‘zgargan fayllar: ...
Verifikatsiya: <test natijasi>
Evidence: <yo‘l>
Qolgan risk: ...
Keyingi mission: ...
```

Har bir yakuniy javobda da’vo evidence bilan bog‘lanadi. “I don’t just tell you what I can do. I prove what I’ve done.”

## 9. Mission statusini yangilash

| Natija | Tracker statusi | Qo‘shimcha |
|---|---|---|
| Barcha acceptance PASS | DONE | Sana, evidence path, test summary |
| Asosiy oqim bor, lekin majburiy shart ochiq | PARTIAL | Ochiq shart va keyingi qadam |
| Majburiy mezon buzilgan / real nuqson | FAILED | Root cause, regression, qayta ochish sharti |
| Dependency yoki owner qarori kerak | BLOCKED | Blocker ID va mas’ul |
| Boshlandi | IN PROGRESS | Faqat faol mission uchun |
| Boshlanmagan | READY / NEXT / PLANNED | Dependency holatiga qarab |

Status o‘zgarsa:

1. `OPENJARVIS_MISSION_TRACKER.md` yangilanadi.
2. `OPENJARVIS_CURRENT_STATE.md` tegishli bo‘limi yangilanadi.
3. `OPENJARVIS_MASTER_CHANGELOG.md` ga yozuv qo‘shiladi.
4. `OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` dagi da’vo faqat yangi evidence bilan tuzatiladi.
5. Progress qayta hisoblanadi.

## 10. Config, service va environment qoidalari

- Environment: `$env:OPENJARVIS_HOME='C:\Users\i7\.openjarvis'` live config uchun; test uchun vaqtinchalik home.
- Python: `.venv\Scripts\python.exe` (3.12.10).
- PowerShell `>` redirect UTF-16LE BOM yaratadi; JSON parse qilishda encoding tekshiriladi.
- Test default marker: `not live and not cloud and not hub`; live/cloud/hub testlari opt-in.
- Service tekshiruvlari read-only: `/health`, `/v1/info`, `/v1/tools`, `/api/ps`.
- API restart faqat mission talab qilsa; GUI/wake/Ollama’ni asossiz to‘xtatmaslik.
- Ollama local `localhost:11434`; cloud inference dependency emas.
- API/GUI default local bind; remote exposure alohida security mission.

## 11. Hujjat va deliverable qoidalari

- Hujjatlar `docs/master_blueprint_v1.0/` ichida saqlanadi.
- Asosiy blueprint 22 bo‘limli, mission spec’lari 20 maydonli bo‘lishi shart.
- Mission ID’lar `OJ-P{phase}-M{number}` formatida; phase 0–13.
- 29 mission va 14 phase soni o‘zgarsa, blueprint, tracker, progress va dependency graph birga yangilanadi.
- PDF Markdown bilan mazmunan mos bo‘lishi; render va vizual tekshiruvdan o‘tishi kerak.
- Eski `JARVIS_*.md` va boshqa original hujjatlar ruxsatsiz o‘zgartirilmaydi.
- `src.zip` source-of-truth emas.

## 12. Definition of Done (har qanday mission uchun)

Mission DONE bo‘lishi uchun:

- [ ] 20 maydonli spec’dagi acceptance criteria bajarilgan.
- [ ] Kod o‘zgargan bo‘lsa, scope ichidagi fayllar aniq ro‘yxatda.
- [ ] Unit/integration/live testlar tegishli darajada o‘tgan; 0 failed.
- [ ] Evidence manifest va acceptance yozuvi saqlangan.
- [ ] Secret yo‘q; loglar sanitized.
- [ ] Real foydalanuvchi ma’lumotlari va config’i o‘zgarmagan (yoki ruxsat bilan backup qilingan).
- [ ] Model routing/voice/startup invariantlari saqlangan.
- [ ] Rollback yo‘li hujjatlashtirilgan.
- [ ] Tracker, current state va changelog yangilangan.
- [ ] Yakuniy hisobotda ochiq risklar halol ko‘rsatilgan.

## 13. Hozirgi mission holati uchun eslatma

**`OJ-P13-M02` - Final product acceptance & release sign-off — `DONE` / `RELEASE ACCEPTED`**

- Natija: mission scope’idagi barcha tekshiruvlar bajarildi (final checklist 20/20 PASS, 6/6 gate PASS, 22-bo‘lim traceability 22/22, blocker ro‘yxati 0 open, release notes/changelog, final acceptance report, rollback tasdig‘i, fresh full suite, speech suite, real-mic acceptance, doctor/status, docs consistency, PDF render, manifest fixed-point). Barge-in root cause tuzatildi (echo-over-stop Whisper merge/garbling, `too_short` gate, internal stop extraction, “to‘xta” matcher; `speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` + testlar); post-fix real-mic diagnostika 3/3 `stop`/`whole` (`e8767a1b`); egasi yozma release ruxsati va accepted-risk tasdig‘i olindi (`real_mic_acceptance.json`). Egasi avvalgi 10+ wake/silent/mic-busy urinishlari bajarilganligini va barge 5/5 ishlaganini yozma qayd etdi; post-fix 10+ wake/silent/mic-busy alohida qayta o‘lchanmadi (halol accepted-risk).
- Asosiy natijalar: 22-bo‘lim traceability — 13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED; fresh full suite — **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total, rc 0), former failing 7 nodeid standalone rerun **7 passed / 0 failed**; speech suite — **1315 passed / 1 skipped** (rc 0); skip tasnifi 219 (platform 140, optional dep 48, credential 22, env 5, collector 4); doctor 81 check (16 ok / 62 warn / 3 info / 0 fail); status `readonly=true`, `overall_status="unverified"`; routing invariantlari 10/10 true; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` o‘zgarmagan; live DB snapshot P13-M01 post-state bilan mos; porcelain 718 (343 modified, 375 untracked, 0 staged); post-state wake PIDs `[9160, 19044]` (preflight `[]`, owner restart gap).
- Blocker’lar: 0 open; **BLK-P13M02-01 (Critical)** FA-12 owner accepted-risk + barge fix bilan **resolved**; **BLK-P13M02-02 (Critical)** full suite va **BLK-P13M02-03 (High)** capability matrix doc sync **resolved** — registry reload identity, browser session singleton, matrix fixture ordering, `approval_store` sqlite init lock, live HTTP test expectations (test-only) va matrix doc regeneratsiyasi.
- Progress: weighted **100.00%**; DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0; P13 100.00% (weighted 5.00).
- Evidence: `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/` (`final_checklist.*`, `blockers.json`, `final_acceptance_report.md`, `release_notes.md`, `mission_status_snapshot.json`, `changelog_entry.md`, `full_pytest_run.json`, `speech_pytest_run.json`, `real_mic_acceptance.json`, `pytest_failed_rerun.json`, `skip_classification.json`, `traceability_22_sections.*`, `docs_consistency.json`, `post-state.json`, `final_validation.json`, `manifest.json`).
- Focus (keyingi): keyingi implementation mission yo‘q; barcha 29 mission DONE, v1.0 release accepted.
- Rollback: release accepted; blocker recovery, Kokoro pythonw fix va barge fix source/test o‘zgarishlari alohida revert qilinishi mumkin; live config/DB o‘zgarmadi; evidence va docs untracked `docs/` ichida.

## 14. Backup, restore va evidence retention (OJ-P0-M03 natijasi)

To‘liq tartib: [OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md](OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md).

### 14.1 Backup qoidasi

1. Har bir yozuv qiluvchi mission oldidan `OPENJARVIS_HOME` allowlist fayllari backup qilinadi: `config.toml`, `config.toml.bak-*`, 12 ta SQLite `.db`, `traces.db.verification-key`, state JSON/JSONL, `status/`, `verifier_health/`, `computer/`.
2. SQLite DB’lar **read-only** ulanish va `sqlite3.Connection.backup()` orqali consistent snapshot qilinadi; `PRAGMA integrity_check` `ok` bo‘lishi shart.
3. `models/`, `run/`, `*.db-wal`, `*.db-shm`, lock/pid va log fayllar backup’ga kiritilmaydi.
4. Backup archive repo tashqarisida (temp backup papkasida) saqlanadi; `icacls` orqali faqat joriy foydalanuvchiga ACL cheklanadi. Snapshot working copy ZIP yaratilgach darhol o‘chiriladi.
5. Manifest faqat fayl nomi, hajm, mtime, SHA-256 va SQLite integrity/table metadata’sini saqlaydi; fayl mazmuni yoki secret qiymati yozilmaydi.

### 14.2 Isolated restore qoidasi

1. Restore faqat yangi temp `OPENJARVIS_HOME`’da sinaladi; real `C:/Users/i7/.openjarvis` ichida hech qachon restore qilinmaydi.
2. Har bir restored fayl hash’i manifest bilan 100% mos bo‘lishi shart.
3. Restored `config.toml` safe maydonlari tekshiriladi: `qwen3.5:4b`, `faster-whisper`, `bm_george`, memory enabled, 28 enabled tools, fast-lane false.
4. Har bir restored SQLite DB `PRAGMA integrity_check` → `ok`; OpenJarvis `load_config()` va `memory stats` isolated smoke ishlaydi.
5. Restore working directory validatsiyadan keyin darhol o‘chiriladi.

### 14.3 Evidence joyi va retention

```text
docs/master_blueprint_v1.0/evidence/<MISSION_ID>/<YYYYMMDD-HHMMSS>/
  manifest.json
  commands.log
  test-output.txt
  runtime-probe.json
  acceptance.md
  MISSION_REPORT.md
```

- Evidence faqat sanitized metadata/loglardan iborat; secret, token, suhbat matni, audio yoki fayl mazmuni yozilmaydi.
- Backup archive temp’da 30 kun yoki keyingi muvaffaqiyatli mission/rollbackgacha saqlanadi; repo’ga commit qilinmaydi.
- Restore va snapshot working copy darhol o‘chiriladi; faqat agent o‘zi yaratgan temp yo‘llar tozalanadi.
- Har mission qayta bajarilsa yangi timestampli evidence papkasi yaratiladi; tracker eng so‘nggi PASS evidence’ga ishora qiladi.

### 14.4 Rollback qoidasi (qisqa checklist)

- Sabab, archive SHA-256 va rollback scope’ni yozish; rollback oldidan hozirgi holatdan ham backup olish.
- Tegishli xizmatlarni to‘xtatish; SQLite DB uchun eski `-wal`/`-shm` fayllarni aralashtirmaslik.
- Archive’ni isolated extract qilib hash va integrity tekshirish; `config.toml`/DB/state fayllarni backup bilan almashtirish.
- Xizmatlarni qayta ishga tushirib `/health`, `/v1/info`, Ollama `/api/ps` (`size_vram=0`), voice `bm_george` va wake `--no-keep-awake` holatini tekshirish.
- Rollback sababini changelog va tracker’ga yozish; sabab tuzatilmaguncha mission qayta boshlanmaydi.
