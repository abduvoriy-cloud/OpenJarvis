# OJ-P21-M01 - Mission report

- **Mission:** `OJ-P21-M01` - MSI system-wide install (owner-elevated,
  post-v1.0)
- **Date (UTC):** 2026-12-24
- **Status:** `DONE` (elevated install + verify + clean uninstall PASS)
- **Decision label:** `MSI_SYSTEM_INSTALL_ACCEPTED`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P21-M01/20261224-205736/`

## Summary

Closed the elevated MSI system-wide install deferral from `OJ-P17-M01`:

1. **Baseline** captured read-only (non-admin shell, no existing install,
   MSI/NSIS `NotSigned`, config SHA).
2. **Attempt 1** failed before install (MSI log code 2, "Failed to access
   database"): the bundle MSI lived in a user-profile ACL readable only by
   `i7`; the elevated msiexec server could not open it. Fix: copy to
   `C:\ProgramData`.
3. **Attempt 2** installed with status 0, but into the stale temp
   `INSTALLDIR` from the `OJ-P15-M01` NSIS smoke test's leftover
   `HKCU\Software\openjarvis\OpenJarvis\InstallDir`. Cleaned up by uninstalling
   the misplaced product and removing the stale key.
4. **Attempt 3** (clean retry) installed with status 0 into
   `C:\Program Files\OpenJarvis\`; owner verified
   `openjarvis-desktop.exe` 22,392,832 B version `1.0.1` and HKLM uninstall
   entry `OpenJarvis 1.0.1` at Program Files. Silent uninstall returned status
   0 and the post snapshot shows the dir, registry entries, shortcuts, stale
   temp dir and HKCU key all gone.
5. Config SHA unchanged; docs consistency 41/41, fixed-point true, mojibake 0.
   The GUI app was never launched and the agent ran no elevated commands.

## Files in this evidence directory

- `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`
- `owner_runbook_msi.md` - owner elevated procedure (with attempt notes)
- `msi_baseline.json` - pre-install snapshot
- `msi_attempt1_failure.json` - ACL/access failure details
- `msi_attempt2_unexpected_target.json` - stale InstallDir target details
- `msi_installed_observed.json` - clean install verification (owner output +
  MSI log key lines)
- `msi_after_uninstall.json` - post-uninstall read-only snapshot
- `docs_consistency.json`, `docs_consistency.out`
- `fixed_point.out`, `mojibake_scan.out`

## Host-side changes

- Owner installed `OpenJarvis 1.0.1` system-wide under `C:\Program Files\OpenJarvis`
  via elevated `msiexec`, verified it, then silently uninstalled it.
- Owner removed the stale `HKCU\Software\openjarvis\OpenJarvis` key left by the
  `OJ-P15-M01` NSIS smoke test and the temporary `C:\ProgramData` MSI copy.
- No live-home config/DB/status file was edited by the agent.

## Probe / collector scripts (not committed; approved temp directory)

- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p21-probes\collect_msi_baseline.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p21-probes\collect_msi_post.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p21-probes\inspect_msi_log.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p21-probes\inspect_state.py`

## Verification checklist

| Check | Result |
|---|---|
| Elevated MSI install (clean state) | status 0, `INSTALLDIR=C:\Program Files\OpenJarvis\` |
| Payload | `openjarvis-desktop.exe` 22,392,832 B, version 1.0.1 |
| Uninstall registration | HKLM `OpenJarvis 1.0.1`, Program Files location |
| Elevated uninstall | status 0, removal completed successfully |
| Clean state after uninstall | dir/registry/shortcuts/HKCU/temp copy removed |
| Docs consistency | 41/41 all true |
| Fixed-point | TRUE, 41 files, 0 mismatches |
| Mojibake scan | 0 / 3218 files |
| Config SHA-256 | unchanged (`ebb76273...847748`) |

## Remaining owner/admin deferrals (from OJ-P17-M01)

- Installer code-signing (requires certificate + signtool)
- Real second physical device (requires second machine)
