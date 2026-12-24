# OJ-P6-M02 — Acceptance (File/workspace/app automation safety hardening)

**Sana:** 2026-12-23 · **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P6-M02/20261223-101840/`

**Scope:** isolated fixture testlar va simulated probe. Real foydalanuvchi fayllari, live desktop, production config yoki runtime policy o'zgartirilmadi.

| # | Acceptance criterion | Natija | Dalil |
|---:|---|---|---|
| 1 | Path traversal va workspace tashqarisiga write bloklanadi | PASS | `test_traversal_and_outside_writes_are_blocked`; probe `traversal_blocked` (`permission_denied`, outside file yo'q) |
| 2 | Symlink/junction orqali workspace tashqarisiga chiqish bloklanadi, original nusxa almashtirilmaydi | PASS (symlink testi host'da skip) | `test_directory_link_escape_is_blocked` (live Windows junction); `test_symlink_target_is_blocked_and_never_replaced` — filesystem symlink yaratishga ruxsat bermagani uchun halol skip; probe `directory_link_escape_blocked` |
| 3 | Windows NTFS alternate data stream (`file:stream`) yozish/o'qish bloklanadi | PASS | `test_windows_ntfs_alternate_data_stream_is_blocked`; probe `ntfs_ads_blocked` |
| 4 | `security.allowed_dirs` da NUL byte va blank yozuvlar rad etiladi | PASS | `test_validate_allowed_dirs_rejects_nul_and_blank_bytes` (fail-before'da fail) |
| 5 | Workspace ichida write + append + read-back izolyatsiya qilingan muhitda ishlaydi | PASS | `test_workspace_write_success_and_read_back_isolated`; probe `read_back_ok=true`, `append_read_back_ok=true`, temp leftovers yo'q |
| 6 | Xato (fsync/replace) yuz berganda original fayl saqlanadi va temp fayl qolmaydi | PASS | 4 ta preservation testi; probe `original_preserved_on_error=true`, `temp_leftovers=[]` |
| 7 | `file_write` approval talab qiladi va approval plan hash bilan bog'langan; tamper qilingan approval rad etiladi; yangi approval bilan receipt VERIFIED | PASS | `test_file_write_requires_approval_bound_to_plan_hash`; `approval_pending.json` (`run_without_approval_blocked=true`), `receipt_check.json` (VERIFIED, content receipt'da yo'q, desktop_backend_actions=0) |
| 8 | Read-back muvaffaqiyatsiz bo'lsa status UNVERIFIED va postconditions `not_verified` | PASS | `test_file_write_failed_read_back_reports_not_verified` |
| 9 | Mavjud file/security/computer testlari 0 failed | PASS | targeted 191 passed / 53 skipped; computer 277 passed / 2 skipped; tools 1943 passed / 31 skipped; security 1085 passed / 52 skipped |
| 10 | Config va hardware/model routing invariantlari o'zgarmagan | PASS | config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bytes) o'zgarmagan; runtime policy tahrirlanmadi |

**Fail-before:** `pytest_before.txt` — 7 failed, 4 passed, 1 skipped (workspace append read-back, ADS bloklanmasligi, NUL qabul qilinishi, 4 ta original-preservation testi).

**Simulated belgisi:** probe `FixtureDesktopBackend` va temp direktorlardan foydalanadi, har bir yozuvda `"simulated": true` mavjud. Symlink yaratish host ruxsati yo'qligi sababli skip qilingan — skip containment dalili sifatida hisoblanmaydi.

**Qaror:** PASS (simulated fixture scope, honest skip bilan).
