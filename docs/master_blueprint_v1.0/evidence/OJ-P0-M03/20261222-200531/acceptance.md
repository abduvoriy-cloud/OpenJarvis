# Acceptance — OJ-P0-M03

**Mission:** `OJ-P0-M03` — Rollback, backup & evidence retention rehearsal  
**Phase:** Phase 0 · **Status:** DONE · **Priority:** High  
**Timestamp:** 2026-12-22 · `20261222-200531`  
**Result:** **PASS**

| Acceptance criterion | Natija | Dalil |
|---|---|---|
| Manifest to‘liq | PASS — 44 allowlisted fayl, metadata + SHA-256, archive metadata, allowlist/exclusions | `manifest.json` |
| Backup archive yaratildi | PASS — 251,049 bytes; SHA-256 short `c41df876c9345cba`; ACL restricted | `manifest.json` → `archive` |
| SQLite consistent snapshots | PASS — 12/12 DB, `sqlite_backup_api_read_only`, `integrity=ok` | `manifest.json` → `files[].sqlite` |
| Isolated restore | PASS — barcha restored fayl hash’lari manifest bilan mos | `runtime-probe.json` |
| Isolated config validation | PASS — 4B, faster-whisper, `bm_george`, memory enabled, 28 enabled tools, fast-lane false | `runtime-probe.json` |
| Isolated SQLite integrity | PASS — 12/12 `ok` | `runtime-probe.json` |
| Isolated OpenJarvis smoke | PASS — `load_config` rc 0; CLI `memory stats` rc 0 | `runtime-probe.json` / `test-output.txt` |
| Real `~/.openjarvis` o‘zgarmagan | PASS — live allowlist changed 0, new 0 | `runtime-probe.json` → `live_home_unchanged` |
| Rollback qadamlari aniq va bajariladigan | PASS — runbook 6-bo‘lim | `OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md` |
| Evidence retention qoidasi | PASS — nomlash/cleanup/ACL hujjatlashtirildi | Runbook 7-bo‘lim, protocol 14-bo‘lim |

**Xulosa:** mission acceptance gate’i PASS. `OJ-P10-M02` uchun prerequisite `OJ-P0-M03` bajarildi.
