# OJ-P21-M01 - MSI system-wide install acceptance (owner-elevated)

- **Mission:** `OJ-P21-M01` (closes the elevated MSI system-wide install band
  deferred by `OJ-P17-M01`; installer signing remains a separate band)
- **Status:** `DONE` - elevated MSI install/uninstall PASS on clean state
- **Date (UTC):** 2026-12-24
- **Decision label:** `MSI_SYSTEM_INSTALL_ACCEPTED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P21-M01/20261224-205736/`
- **Owner:** user (ran every elevated PowerShell command; agent non-admin)

## Objective

1. record baseline (non-admin shell, no OpenJarvis install, MSI/NSIS
   `NotSigned`, config SHA);
2. install `OpenJarvis_1.0.1_x64_en-US.msi` system-wide as administrator;
3. verify payload in `C:\Program Files\OpenJarvis`, exe version, HKLM
   uninstall entry;
4. uninstall silently and verify clean removal;
5. confirm live config unchanged, active v1.0 docs untouched, fixed point
   intact.

## Method (owner-operated) and findings

1. **Baseline** (`msi_baseline.json`): `is_admin=false`, Program Files/Local
   AppData OpenJarvis dirs absent, MSI 9,527,296 B
   `sha256 1bc0a504...f9c28e0ea NotSigned`, NSIS 7,071,098 B
   `sha256 c7604b00...59347f60 NotSigned`, config SHA
   `ebb76273...847748`.
2. **Attempt 1 (failed, pre-install)** (`msi_attempt1_failure.json`):
   `msiexec /i <user-profile bundle msi>` returned MSI log `returning 2`,
   `Error: Failed to access database`: the MSI dir ACL had only
   `DESKTOP-7FD5FBN\i7` (no SYSTEM/Administrators), so the elevated msiexec
   server could not read it. Nothing was installed (`Program Files` and
   registry clean). Fix: copy MSI to `C:\ProgramData` first.
3. **Attempt 2 (succeeded but wrong target)** (`msi_attempt2_unexpected_target.json`):
   install status `0`, but `INSTALLDIR` resolved to
   `C:\Users\i7\AppData\Local\Temp\opencode\oj-installer-smoke-final\nsis-install\`
   because the MSI directory search read stale
   `HKCU\Software\openjarvis\OpenJarvis\InstallDir` left by the `OJ-P15-M01`
   NSIS temp-install smoke test (its uninstall removed files/uninstaller but
   not this HKCU key). Fixed by silent uninstall of the misplaced product,
   removing the stale HKCU key, then retrying. Also `$LASTEXITCODE` was empty
   because `msiexec.exe` is a GUI-subsystem process; status was verified from
   the MSI log.
4. **Attempt 3 (clean retry, PASS)**:
   - MSI copied to `C:\ProgramData\OpenJarvis_1.0.1_x64_en-US.msi`;
     `msiexec /i ... /qn /norestart` (`install2` log):
     `INSTALLDIR = C:\Program Files\OpenJarvis\`, `ALLUSERS = 1`,
     `ProductCode = {2DB5C794-86FD-4C80-91A4-F1711597218E}`,
     `Installation completed successfully`, status `0`,
     `MainEngineThread is returning 0`.
   - Owner normal-PowerShell verification (`msi_installed_observed.json`):
     `C:\Program Files\OpenJarvis` contains `openjarvis-desktop.exe`
     (22,392,832 B, FileVersion `1.0.1`) and `Uninstall OpenJarvis.lnk`;
     HKLM uninstall entry `DisplayName=OpenJarvis`,
     `DisplayVersion=1.0.1`,
     `InstallLocation=C:\Program Files\OpenJarvis\`,
     `UninstallString=MsiExec.exe /X{2DB5C794-86FD-4C80-91A4-F1711597218E}`;
     `%LOCALAPPDATA%\Programs\OpenJarvis` absent.
   - Owner elevated silent uninstall (`uninstall2` log):
     `Removal completed successfully`, status `0`,
     `MainEngineThread is returning 0`.
5. **Post-uninstall snapshot** (`msi_after_uninstall.json`, agent read-only):
   Program Files dir absent, no OpenJarvis uninstall entries (HKLM/WOW6432/
   HKCU), Start Menu and Public Desktop shortcuts absent, stale NSIS temp dir
   absent, `HKCU\Software\openjarvis` gone, `C:\ProgramData` MSI copy removed,
   config SHA unchanged, GUI app never launched.

## Acceptance matrix

| Criterion | Expected | Observed | Result |
|---|---|---|---|
| Elevated silent MSI install (clean state) | status `0` | `Installation success or error status: 0` | PASS |
| Installed payload | `C:\Program Files\OpenJarvis\openjarvis-desktop.exe` 1.0.1 | 22,392,832 B, FileVersion `1.0.1` | PASS |
| Uninstall registration | HKLM `OpenJarvis 1.0.1` at Program Files | `DisplayName=OpenJarvis`, `DisplayVersion=1.0.1`, `InstallLocation=C:\Program Files\OpenJarvis\` | PASS |
| No user-scope dir | `%LOCALAPPDATA%\Programs\OpenJarvis` absent | `False` | PASS |
| Elevated silent uninstall | status `0` | `Removal completed successfully`, `returning 0` | PASS |
| Clean removal | dir/registry/shortcuts gone | all absent (`msi_after_uninstall.json`) | PASS |
| Live config unchanged | same SHA-256 | `ebb76273...847748` unchanged | PASS |
| Active v1.0 docs / fixed point | untouched | docs 41/41, FIXED_POINT=true, 41 files, 0 mismatches | PASS |
| Mojibake scan | 0 | 0 / 3218 files | PASS |

## Verification

| Check | Result | Evidence |
|---|---|---|
| Baseline snapshot | recorded | `msi_baseline.json` |
| Attempt 1 failure | recorded (ACL/access) | `msi_attempt1_failure.json` |
| Attempt 2 wrong target | recorded (stale HKCU InstallDir) | `msi_attempt2_unexpected_target.json` |
| Attempt 3 install + verify | PASS | `msi_installed_observed.json`, install2 log tail |
| Uninstall + post snapshot | PASS | `msi_after_uninstall.json`, uninstall2 log tail |
| Owner runbook | recorded | `owner_runbook_msi.md` |
| Docs consistency read-only | 41/41 | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | TRUE, 41 files, 0 mismatches | `fixed_point.out` |
| Mojibake fast scan | 3218 files, 0 mojibake | `mojibake_scan.out` |

## Honest limits

- Installers remain `NotSigned`; signing is the next separate band.
- The MSI honours an existing `HKCU\Software\openjarvis\OpenJarvis\InstallDir`
  value (from a prior NSIS install) instead of defaulting to Program Files;
  acceptance used clean state after removing the `OJ-P15-M01` leftover key.
  This is recorded as an installer behaviour nuance, not changed in code.
- The GUI application was not launched during this test (keeps the live
  `~/.openjarvis` home untouched); acceptance covers installation, payload,
  registration and clean uninstall, not a first-run UI smoke.
- The agent did not run any elevated command; all install/uninstall commands
  were run by the owner. The agent only read MSI logs, registry and file
  metadata.
- Active v1.0 docs and prior evidence manifests were left untouched.

## Follow-up

- Remaining `OJ-P17-M01` deferrals: installer code-signing (certificate +
  signtool), real second physical device.
