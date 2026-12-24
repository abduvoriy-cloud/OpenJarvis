# Mission Report — OJ-P0-M03

**Mission ID:** `OJ-P0-M03`  
**Title:** Rollback, backup & evidence retention rehearsal  
**Phase:** Phase 0  
**Status:** **DONE**  
**Priority:** High  
**Date/time:** 2026-12-22 20:05:31 (local)  
**Result:** **PASS**

## 1. Objective

Har bir implementation mission oldidan config, memory DB va evidence uchun backup/restore va rollback tartibini mashq qilish.

## 2. Pre-flight

- Repository: branch `main`, HEAD `debe666`; baseline dirty tree: 698 porcelain (336 modified, 362 untracked, 0 staged; `docs/master_blueprint_v1.0/` untracked).
- API `/health` 200; `/v1/info` → `qwen3.5:4b` / `jarvis` / `ollama`; Ollama `/api/ps` → `{"models":[]}` (hozir model yuklanmagan; 4B default config, VRAM invariant buzilmagan).
- Dependency: `OJ-P0-M03` depends on `OJ-P0-M02` (DONE). `OJ-P10-M02` depends on `OJ-P0-M03` (was READY) — shuning uchun `OJ-P10-M02` boshlanmadi.
- `OPENJARVIS_HOME=C:/Users/i7/.openjarvis`; secret qiymatlari o‘qilmadi/chop etilmadi.

## 3. Implementation

1. Allowlist aniqlandi: `config.toml`, `config.toml.bak-*`, 12 SQLite `.db`, `traces.db.verification-key`, state JSON/JSONL, `status/`, `verifier_health/`, `computer/`.
2. Excluded: `models/` (katta kesh), `run/` (ephemeral voice runtime), SQLite `-wal`/`-shm`, lock/pid, loglar.
3. Live allowlist fayllari metadata + SHA-256 snapshot olindi (44 fayl).
4. 12 SQLite DB read-only `sqlite3.Connection.backup()` orqali consistent snapshot qilindi; har biri `PRAGMA integrity_check=ok`.
5. Boshqa fayllar read-only nusxalandi; ZIP archive yaratildi:
   - Archive: `openjarvis_home_backup_20261222-200531.zip`
   - Size: 251,049 bytes
   - SHA-256 short: `c41df876c9345cba`
   - ACL: `icacls` archive va backup directory’ni faqat joriy foydalanuvchiga chekladi (`acl_restricted.ok=true`).
6. Snapshot working directory ZIP’dan keyin o‘chirildi.
7. Yangi isolated `OPENJARVIS_HOME` yaratilib, archive extract qilindi va tekshirildi:
   - Barcha fayl hash’lari manifest bilan mos.
   - Config safe fields: `qwen3.5:4b`, `faster-whisper`, `bm_george`, memory enabled, 28 enabled tools, fast-lane false.
   - Restored 12/12 SQLite DB integrity `ok`.
   - `load_config()` rc 0; `memory stats` rc 0.
8. Restore working directory o‘chirildi.
9. Live allowlist fayllari qayta hash qilindi: changed 0, new 0.
10. Runbook (`OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md`) va protocol 14-bo‘limi yangilandi.

## 4. Evidence

| Artifact | Joy |
|---|---|
| Manifest | `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/manifest.json` |
| Runtime probe | `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/runtime-probe.json` |
| Test summary | `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/test-output.txt` |
| Commands log | `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/commands.log` |
| Acceptance | `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/acceptance.md` |
| Backup archive (temp, ACL restricted) | `C:/Users/i7/AppData/Local/Temp/opencode/oj_p0_m03/backup/openjarvis_home_backup_20261222-200531.zip` |

## 5. Files changed by this mission

- Added `docs/master_blueprint_v1.0/OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md`
- Added `docs/master_blueprint_v1.0/evidence/OJ-P0-M03/20261222-200531/*`
- Updated `docs/master_blueprint_v1.0/OPENJARVIS_AGENT_OPERATING_PROTOCOL.md` (section 14, precondition note)
- Updated `docs/master_blueprint_v1.0/OPENJARVIS_MASTER_CHANGELOG.md`
- Updated `docs/master_blueprint_v1.0/OPENJARVIS_MISSION_TRACKER.md`
- Updated `docs/master_blueprint_v1.0/OPENJARVIS_CURRENT_STATE.md`
- Updated main blueprint status/progress (`OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md` va PDF) — evidence bilan P0-M03 DONE.

Source code, live config, memory DB, model routing, voice/wake/startup va boshqa dirty fayllar o‘zgartirilmadi.

## 6. Risks / rollback

- Archive ichida maxfiy config/DB bo‘lishi mumkin — repo’ga qo‘yilmadi, ACL cheklangan, 30 kun retention.
- Noto‘g‘ri directory’dan restore xavfi — runbook isolated restore va hash/integrity tekshiruvini talab qiladi.
- Rehearsal rollback: faqat temp backup/restore/snapshot fayllarini o‘chirish; live home va repo source tegmagan.

## 7. Keyingi mission

`OJ-P10-M02` — Session API repair & canonical session-store parity (prerequisite `OJ-P0-M03` endi PASS).
