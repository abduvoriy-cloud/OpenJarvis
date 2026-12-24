# OPENJARVIS — BACKUP, RESTORE & ROLLBACK RUNBOOK

**Master Development Blueprint v1.0 hamroh runbook** · Mission `OJ-P0-M03` natijasi

| Maydon | Qiymat |
|---|---|
| Versiya | 1.0 |
| Sana | 2026-12-22 |
| Live home | `C:/Users/i7/.openjarvis` |
| Repository | `C:/Users/i7/AppData/Local/OpenJarvis/src` |
| Rehearsal evidence | `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/` |
| Backup archive (temp, ACL restricted) | `C:/Users/i7/AppData/Local/Temp/opencode/oj_p0_m03/backup/openjarvis_home_backup_20261222-200531.zip` |
| Archive size / SHA-256 (short) | 251,049 bytes / `c41df876c9345cba` |

> **Xavfsizlik.** Backup arxivida `config.toml` va SQLite DB’lar bo‘lishi mumkin; ular maxfiy maydonlarni saqlashi mumkin. Archive **repo ichiga qo‘yilmaydi**, faqat joriy Windows foydalanuvchisi uchun ACL bilan saqlanadi, manifestda esa faqat fayl nomi, hajm va hash bo‘ladi. Hech qanday secret qiymati log, manifest yoki hujjatga chiqarilmaydi.

## 1. Maqsad va qamrov

Runbook har bir implementation mission oldidan `OPENJARVIS_HOME` muhim fayllarini backup qilish, isolated muhitda restore muvaffaqiyatini tekshirish va xato o‘zgarishdan keyin rollback qilish tartibini beradi.

- **In scope:** allowlisted config, SQLite DB, state JSON/JSONL va kichik state subdir’lari; manifest; isolated restore; evidence retention; rollback checklist.
- **Out of scope:** production config’ni rejalashtirilgan almashtirish, real foydalanuvchi DB’sini o‘chirish, Windows System Restore, `models/` katta keshini zaxiralash.

## 2. Backup allowlist

**Top-level patterns:**

- `config.toml`
- `config.toml.bak-*`
- `*.db` (12 ta: `agents`, `approvals`, `audit`, `digest`, `history`, `knowledge`, `memory`, `scheduler`, `sync_state`, `tasks`, `telemetry`, `traces`)
- `traces.db.verification-key`
- `goals.json`, `goals.json.bak`
- `memory_facts.jsonl`
- `frontend.json`, `server.json`, `version-check.json`

**Subdirectories:**

- `status/` — runtime status JSON
- `verifier_health/` — verifier health JSON
- `computer/` (recursive) — persisted computer plans/receipts

**Excluded va sababi:**

| Excluded | Sabab |
|---|---|
| `models/` | Katta model keshi; qayta yuklab olish mumkin, rollback uchun shart emas |
| `run/` | Ephemeral wake/voice runtime; qayta yaratiladi, private audio diagnostika bo‘lishi mumkin |
| `*.db-wal`, `*.db-shm` | SQLite sidecar’lari; o‘rniga backup API orqali consistent snapshot olinadi |
| `*.lock`, `*.pid` | Ephemeral process lock |
| `*.log`, `server.log` | Log fayllar; suhbat metama’lumoti bo‘lishi mumkin |

Allowlistdan tashqari fayllar backup’ga qo‘shilmaydi. Yangi muhim fayl turi qo‘shilsa, avval shu runbook va mission manifest allowlist’i yangilanadi.

## 3. Backup manifest sxemasi

Manifest JSON (`manifest.json`) tarkibi:

```json
{
  "mission_id": "OJ-P0-M03",
  "timestamp": "YYYYMMDD-HHMMSS",
  "created_at": "ISO-8601",
  "live_home": "C:/Users/i7/.openjarvis",
  "archive": {
    "name": "openjarvis_home_backup_<TS>.zip",
    "path": "<temp>/backup/openjarvis_home_backup_<TS>.zip",
    "size": 0,
    "sha256": "<64 hex>",
    "acl_restricted": {"attempted": true, "ok": true, "detail": "..."}
  },
  "allowlist": {"top_level_patterns": [], "subdirs": [], "excluded": {}},
  "files": [
    {
      "path": "config.toml",
      "category": "live_config",
      "source": {"size": 0, "mtime_ns": 0, "sha256": "<64 hex>"},
      "snapshot": {"size": 0, "mtime_ns": 0, "sha256": "<64 hex>"}
    }
  ],
  "restore": {
    "isolated_home": "<temp>/restore/openjarvis_home",
    "file_hashes_ok": true,
    "config_expectations_ok": true,
    "sqlite_integrity_ok": true,
    "openjarvis_load_config_ok": true,
    "openjarvis_memory_stats_ok": true
  },
  "live_home_unchanged": {"unchanged": true, "changed": [], "new_files": []}
}
```

Qoidalar:

1. Manifest **fayl mazmunini emas**, faqat metadata va SHA-256 hash’ni saqlaydi.
2. SQLite DB uchun `source` — live fayl holati, `snapshot` — backup API bilan olingan consistent nusxa.
3. `acl_restricted.ok=false` bo‘lsa backup “xavfsiz” hisoblanmaydi; ACL tuzatilmaguncha davom etilmaydi.
4. Manifest va evidence repo ichida sanitized holda saqlanadi; archive tashqarida qoladi.

## 4. Backup olish tartibi (rehearsed)

1. **Pre-flight:** `git status --porcelain` snapshot; `/health`, `/v1/info`, Ollama `/api/ps` tekshirish. Xizmatlarni to‘xtatish shart emas; SQLite backup API online ishlaydi.
2. **Live home allowlist snapshot:** har fayl `path,size,mtime_ns,sha256` yoziladi.
3. **Backup papka:** timestamp bilan temp directory:
   `C:/Users/i7/AppData/Local/Temp/opencode/oj_p0_m03/backup/`
4. **SQLite DB:** har `.db` uchun **read-only** ulanish (`file:<path>?mode=ro`) va Python `sqlite3.Connection.backup()` orqali snapshot olish. Live DB yozilmaydi. Snapshotda `PRAGMA integrity_check` `ok` bo‘lishi shart.
5. **Boshqa fayllar:** `config.toml`, `config.toml.bak-*`, state JSON/JSONL, verification key va allowlist subdir’lari read-only nusxalanadi.
6. **Archive:** snapshot fayllar ZIP qilinadi. Snapshot working directory darhol o‘chiriladi.
7. **ACL:** `icacls <archive> /inheritance:r /grant:r "<USERNAME>:F"`; backup directory ham faqat joriy foydalanuvchiga cheklanadi.
8. **Manifest:** archive size, SHA-256, fayllar ro‘yxati, SQLite metodlari va natijalari yoziladi.

> Rehearsalda ishlatilgan skript: `C:/Users/i7/AppData/Local/Temp/opencode/oj_p0_m03/rehearse.py` (temp ishchi fayl; uning bajarilgan natijasi evidence’da saqlangan). Har bir mission oldidan shu tartib qayta bajariladi va yangi timestampli evidence yaratiladi.

## 5. Isolated restore va validatsiya

**Hech qachon real `~/.openjarvis` ichida restore sinamang.** Har doim yangi vaqtinchalik directory ishlatiladi:

1. Yangi `OPENJARVIS_HOME` yaratish: `.../work/<TS>/restore/openjarvis_home`.
2. Archive’ni shu directory’ga extract qilish.
3. Har bir fayl uchun restored SHA-256 manifestdagi `snapshot.sha256` bilan solishtiriladi — 100% mos bo‘lishi shart.
4. Restored `config.toml` TOML parse qilinadi va **safe maydonlar** tekshiriladi:
   - `default_model == "qwen3.5:4b"`
   - `speech.backend == "faster-whisper"`, `voice_id == "bm_george"`
   - `memory.enabled == true`
   - raw config’da `tools.enabled` soni 28
   - `enable_fast_lane` yo‘q yoki `false`
5. Har bir restored SQLite DB’da `PRAGMA integrity_check` → `ok`; jadval soni va row count manifest bilan mos.
6. OpenJarvis integratsiya smoke:
   - `OPENJARVIS_HOME=<restored>` bilan `openjarvis.core.config.load_config()` chaqirib model/voice/memory/tools safe qiymatlarini tekshirish.
   - `python -m openjarvis.cli memory stats` exit code 0.
7. Live home allowlist fayllari backup oldidan va keyin qayta hash qilinadi; changed/new bo‘lmasligi kerak (aks holda sabab aniqlanadi).
8. Restore directory darhol o‘chiriladi (unda user data nusxasi bor).

## 6. Rollback checklist (real xato o‘zgarishdan keyin)

### 6.1 Qaror va tayyorgarlik

- [ ] Rollback sababi yozildi (nima buzildi, qaysi mission).
- [ ] Backup archive va `manifest.json` topildi; archive SHA-256 manifestdagi bilan mos.
- [ ] Archive ACL faqat joriy foydalanuvchiga cheklanganini tekshirish.
- [ ] Qaysi scope qaytariladi: faqat `config.toml`, bitta DB, yoki to‘liq allowlist.
- [ ] Hozirgi live holatdan ham yangi backup olinadi (rollbackdan oldin).

### 6.2 Restore procedurasi

- [ ] OpenJarvis API, GUI va wake listener kabi tegishli xizmatlarni to‘xtatish (fayl lock va WAL aralashmasligi uchun). Ollama’ni to‘xtatish shart emas, agar model DB’siga tegmasa.
- [ ] Archive’ni vaqtinchalik papkaga extract qilish; manifest hash solishtiruvi 100% mos.
- [ ] Restored config/DB’ni isolated tekshiruvdan o‘tkazish (5-bo‘lim).
- [ ] `config.toml` qaytarilsa: hozirgi `config.toml`ni timestampli `.bak-rollback-*` qilib saqlash, keyin restored `config.toml`ni `C:/Users/i7/.openjarvis/config.toml` ustiga yozish.
- [ ] SQLite DB qaytarilsa: xizmatlar to‘xtagan holatda eski `<db>`, `<db>-wal`, `<db>-shm` fayllarini `.pre-rollback-<TS>` suffix bilan saqlash; restored snapshot’ni `<db>` nomi bilan qo‘yish; sidecar’larni yangi yaratishga ruxsat berish. **WAL/SHM’ni eski DB bilan aralashtirmaslik.**
- [ ] Boshqa allowlist fayllarini (JSON/state/verification key) xuddi shunday backup bilan almashtirish; lock/pid fayllarini qo‘lda nusxalamaslik.

### 6.3 Post-rollback verification

- [ ] OpenJarvis xizmatlarini qayta ishga tushirish (API `serve`, GUI kerak bo‘lsa, wake `assist --no-keep-awake`).
- [ ] `GET /health` → 200 `{"status":"ok"}`.
- [ ] `GET /v1/info` → model `qwen3.5:4b`, agent `jarvis`, engine `ollama`.
- [ ] Ollama `/api/ps` → yuklangan bo‘lsa `size_vram=0`; 2B default-off; 9B yuklanmagan.
- [ ] Config safe maydonlari: voice `bm_george`, memory enabled; 28 enabled tools.
- [ ] Wake listener `--no-keep-awake` bilan ishlayapti; `wake-session.json` `failures=0`.
- [ ] `GET /v1/sessions` (agar mission shu route bilan bog‘liq bo‘lsa) kutilgan holatda.
- [ ] Tegishli unit/integration testlar va runtime probe qayta ishga tushirilgan; evidence yozilgan.
- [ ] Changelog va mission tracker’da rollback sababi qayd etilgan.

### 6.4 Rollbackdan keyin

- [ ] Xato sababi tuzatilmaguncha mission qayta boshlanmaydi.
- [ ] Yangi backup va incident yozuvi evidence’ga qo‘shiladi.
- [ ] `OPENJARVIS_MASTER_CHANGELOG.md` ga `Reverted` yozuvi kiritiladi.

## 7. Evidence retention va cleanup qoidasi

**Nomlash:**

```text
docs/master_blueprint_v1.0/evidence/<MISSION_ID>/<YYYYMMDD-HHMMSS>/
  manifest.json
  commands.log
  test-output.txt
  runtime-probe.json
  acceptance.md
```

- `MISSION_ID` — blueprint ID (masalan `OJ-P0-M03`).
- Timestamp — backup/rehearsal boshlangan mahalliy vaqt `YYYYMMDD-HHMMSS`.
- Bitta mission qayta bajarilsa, yangi timestampli papka yaratiladi; eski evidence o‘chirilmaydi (tarix sifatida qoladi), lekin tracker eng so‘nggi PASS evidence’ga ishora qiladi.
- Evidence fayllari **sanitized**: secret, token, password, credential, foydalanuvchi suhbat matni, audio yoki fayl mazmuni bo‘lmaydi. Faqat metadata, hash, test summary va safe konfiguratsiya maydonlari.

**Retention:**

| Artefakt | Joy | Muddat / qoida |
|---|---|---|
| Evidence (manifest/log/report) | `docs/master_blueprint_v1.0/evidence/...` | Loyiha tarixida saqlanadi; release evidence’si o‘chirilmaydi |
| Backup archive | Temp backup papkasi, ACL restricted | 30 kun yoki keyingi muvaffaqiyatli mission/rollbackgacha; undan keyin egasi/agent tomonidan xavfsiz o‘chiriladi |
| Restore working copy | Temp restore papkasi | Validatsiyadan keyin darhol o‘chiriladi |
| Snapshot working copy | Temp snapshot papkasi | ZIP yaratilgach darhol o‘chiriladi |
| Katta log/benchmark fayllari | Temp evidence | 7 kun yoki release evidence’ga ko‘chirilgach tozalanadi |

**Cleanup qoidasi:** faqat agent o‘zi yaratgan temp backup/restore/snapshot yo‘llarini tozalash mumkin. Live `C:/Users/i7/.openjarvis`, repo source, boshqa foydalanuvchi fayllari va oldingi evidence papkalari ruxsatsiz o‘chirilmaydi.

## 8. Rehearsal natijasi (OJ-P0-M03)

| Tekshiruv | Natija | Dalil |
|---|---|---|
| Allowlisted files backup | PASS — 44 fayl | `manifest.json` `files[]` |
| SQLite consistent snapshots | PASS — 12/12 DB, barchasi `sqlite_backup_api_read_only`, `integrity=ok` | `manifest.json` `sqlite` maydonlari |
| Archive ACL restriction | PASS | `manifest.json` `archive.acl_restricted.ok=true` |
| Isolated restore file hashes | PASS — barcha fayllar mos | `runtime-probe.json` |
| Restored config safe fields | PASS — 4B, `bm_george`, memory enabled, 28 tools, fast-lane false | `runtime-probe.json` |
| Restored SQLite integrity | PASS — 12/12 `ok` | `runtime-probe.json` |
| OpenJarvis `load_config` isolated smoke | PASS — rc 0 | `runtime-probe.json` |
| Isolated CLI `memory stats` | PASS — rc 0 | `runtime-probe.json` |
| Live allowlisted files unchanged | PASS — changed 0, new 0 | `runtime-probe.json` |
| Rollback checklist | Tayyor | Ushbu runbook 6-bo‘lim |

**Xulosa:** `OJ-P0-M03` acceptance shartlari bajarildi; `OJ-P10-M02` uchun backup/rollback prerequisite gate ochildi.
