# OJ-P21-M01 - Owner runbook: MSI system-wide install (elevated)

- **Mission:** `OJ-P21-M01` (closes the elevated MSI install band deferred by
  `OJ-P17-M01`; installer signing is a separate band)
- **Baseline:** `msi_baseline.json` - `is_admin=false`, Program Files/Local
  AppData OpenJarvis dirs absent, MSI
  `OpenJarvis_1.0.1_x64_en-US.msi` (9,527,296 B,
  sha256 `1bc0a504...f9c28e0ea`, `NotSigned`), NSIS setup
  `OpenJarvis_1.0.1_x64-setup.exe` (7,071,098 B,
  sha256 `c7604b00...59347f60`, `NotSigned`), config SHA unchanged.
- **Scope:** system-wide MSI install -> verify installed payload + uninstall
  registry entry -> silent uninstall -> verify clean removal. The GUI app is
  **not launched** (keeps live `~/.openjarvis` untouched by this test).
- **Why admin:** MSI writes under `C:\Program Files` and HKLM uninstall
  registry; the agent shell is non-admin (`is_admin=false`).

## Attempt 1 note (failed before install; see `msi_attempt1_failure.json`)

Running `msiexec /i <bundle msi>` directly from the user-profile build path
returned MSI error `2` with `Error: Failed to access database` in the log: the
MSI file/dir ACL only grants `i7` FullControl (no SYSTEM/Administrators), so
the elevated msiexec server could not read it. PowerShell also surfaced
`Exception getting "ExitCode"` because the process object raced. Fix: copy the
MSI to `C:\ProgramData` first and invoke `msiexec.exe` synchronously.

## Attempt 2 note (install succeeded but into stale temp path; see `msi_attempt2_unexpected_target.json`)

The second run completed with MSI status `0`, but the MSI's AppSearch read the
stale `HKCU\Software\openjarvis\OpenJarvis\InstallDir` left by the `OJ-P15-M01`
NSIS temp-install smoke test
(`C:\Users\i7\AppData\Local\Temp\opencode\oj-installer-smoke-final\nsis-install\`)
and installed there instead of `Program Files`. It created the MSI uninstall
entry, Start Menu/Public Desktop shortcuts and the exe under that temp folder.
Also, `$LASTEXITCODE` was empty because `msiexec.exe` is a GUI-subsystem
process; the PowerShell prompt returned before the engine finished (log tail
shows the status). Cleanup + retry are required, see the steps below.

## Steps (owner, elevated PowerShell) - clean retry

Open **PowerShell as Administrator** and run:

```powershell
# 1. Uninstall the misplaced MSI product
& msiexec.exe /x "{2DB5C794-86FD-4C80-91A4-F1711597218E}" /qn /norestart /l*v "$env:TEMP\openjarvis-msi-uninstall.log"
Start-Sleep -Seconds 4
Test-Path "C:\ProgramData\Microsoft\Windows\Start Menu\Programs\OpenJarvis"
Test-Path "C:\Users\Public\Desktop\OpenJarvis.lnk"
Test-Path "C:\Users\i7\AppData\Local\Temp\opencode\oj-installer-smoke-final\nsis-install"
```

Expected: all three `False` (if the temp dir still exists, inspect it and send
the listing before deleting).

```powershell
# 2. Remove the stale InstallDir key left by the OJ-P15 NSIS smoke test
Remove-Item -Path "HKCU:\Software\openjarvis\OpenJarvis" -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem "HKCU:\Software\openjarvis" -ErrorAction SilentlyContinue
```

Expected: key gone (or parent empty; remove parent too if empty).

```powershell
# 3. Fresh install from the C:\ProgramData copy
$dst = "C:\ProgramData\OpenJarvis_1.0.1_x64_en-US.msi"
if (-not (Test-Path $dst)) {
  Copy-Item -LiteralPath "C:\Users\i7\AppData\Local\OpenJarvis\src\frontend\src-tauri\target\release\bundle\msi\OpenJarvis_1.0.1_x64_en-US.msi" -Destination $dst -Force
}
Start-Process msiexec.exe -ArgumentList "/i `"$dst`" /qn /norestart /l*v `"$env:TEMP\openjarvis-msi-install2.log`"" -Wait
Start-Sleep -Seconds 2
Get-Content "$env:TEMP\openjarvis-msi-install2.log" -Encoding Unicode -Tail 5
```

Expected: `Installation success or error status: 0` and
`INSTALLDIR` resolves to `C:\Program Files\OpenJarvis\`.

## Verification (normal PowerShell)

```powershell
Get-ChildItem "$env:ProgramFiles\OpenJarvis" | Select-Object Name,Length | Format-Table -AutoSize
Get-Item "$env:ProgramFiles\OpenJarvis\openjarvis-desktop.exe" | Select-Object Name,Length,@{n='Version';e={$_.VersionInfo.FileVersion}} | Format-List
Get-ItemProperty "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*" -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match 'OpenJarvis' } | Select-Object DisplayName,DisplayVersion,InstallLocation,UninstallString | Format-List
Test-Path "$env:LOCALAPPDATA\Programs\OpenJarvis"
```

Expected: `C:\Program Files\OpenJarvis\openjarvis-desktop.exe` version `1.0.1`,
HKLM uninstall entry with Program Files `InstallLocation`, Local AppData dir
`False`.

## Uninstall + final cleanup (elevated PowerShell)

```powershell
$dst = "C:\ProgramData\OpenJarvis_1.0.1_x64_en-US.msi"
Start-Process msiexec.exe -ArgumentList "/x `"$dst`" /qn /norestart /l*v `"$env:TEMP\openjarvis-msi-uninstall2.log`"" -Wait
Start-Sleep -Seconds 4
Get-Content "$env:TEMP\openjarvis-msi-uninstall2.log" -Encoding Unicode -Tail 5
Remove-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
Remove-Item -Path "HKCU:\Software\openjarvis\OpenJarvis" -Recurse -Force -ErrorAction SilentlyContinue
```

Expected: uninstall status `0`. Then in normal PowerShell:
`Test-Path "$env:ProgramFiles\OpenJarvis"` -> `False`, no OpenJarvis rows in
HKLM uninstall, and `HKCU:\Software\openjarvis` gone/empty.

Then in a **normal** (non-admin) PowerShell:

```powershell
Get-ChildItem "$env:ProgramFiles\OpenJarvis" | Select-Object Name,Length | Format-Table -AutoSize
Get-Item "$env:ProgramFiles\OpenJarvis\openjarvis-desktop.exe" | Select-Object Name,Length,@{n='Version';e={$_.VersionInfo.FileVersion}} | Format-List
Get-ItemProperty "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*" -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match 'OpenJarvis' } | Select-Object DisplayName,DisplayVersion,InstallLocation,UninstallString | Format-List
Test-Path "$env:LOCALAPPDATA\Programs\OpenJarvis"
```

Expected: install dir under `C:\Program Files\OpenJarvis` exists with
`openjarvis-desktop.exe` (version `1.0.1`), an uninstall registry entry with
`DisplayName = OpenJarvis`, `DisplayVersion = 1.0.1`, `InstallLocation` in
Program Files; Local AppData dir still absent.

Then **elevated PowerShell** again to uninstall the test install (from the
same `C:\ProgramData` copy) and remove the copy:

```powershell
$dst = "C:\ProgramData\OpenJarvis_1.0.1_x64_en-US.msi"
& msiexec.exe /x "$dst" /qn /norestart /l*v "$env:TEMP\openjarvis-msi-uninstall.log"
"UNINSTALL_EXIT=$LASTEXITCODE"
Remove-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
```

Expected: `UNINSTALL_EXIT=0`. Then verify removal (normal PowerShell):

```powershell
Test-Path "$env:ProgramFiles\OpenJarvis"
Get-ItemProperty "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*" -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match 'OpenJarvis' } | Select-Object DisplayName | Format-List
```

Expected: both empty (`False` / no rows).

## What to send back

Paste the exit codes and the verification command outputs (or write
"tayyor"). The agent will then read the two MSI logs from `%TEMP%`
(sanitized summary only), regenerate the post-install/post-uninstall snapshot,
run the standard checks, and close `OJ-P21-M01`.

## Pass criteria

| Criterion | Expected |
|---|---|
| Elevated silent MSI install | exit code `0` |
| Installed payload | `C:\Program Files\OpenJarvis\openjarvis-desktop.exe`, version 1.0.1 |
| Uninstall registration | HKLM uninstall entry `OpenJarvis` 1.0.1 with Program Files location |
| No user-scope mutation | `%LOCALAPPDATA%\Programs\OpenJarvis` still absent |
| Elevated silent uninstall | exit code `0` |
| Clean removal | Program Files dir gone, uninstall entry gone |
| Live config untouched | SHA-256 `ebb76273...847748` unchanged |
| GUI app not launched | no `~/.openjarvis` live writes by this test |

## Notes

- If `/qn` is blocked by policy or returns non-zero, send the exit code and
  the last lines of `%TEMP%\openjarvis-msi-install.log`; do not switch to
  interactive install without telling the agent.
- The installers are currently `NotSigned`; Windows SmartScreen/Defender may
  show a warning on interactive launch — that is expected until the separate
  installer-signing band is done.
