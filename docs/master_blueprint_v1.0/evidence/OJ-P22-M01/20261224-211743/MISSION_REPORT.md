# OJ-P22-M01 - Mission report

- **Mission:** `OJ-P22-M01` - Installer signing pipeline with a self-signed
  test certificate (post-v1.0)
- **Date (UTC):** 2026-12-24
- **Status:** `DONE` for the signing pipeline with a self-signed test
  certificate (owner-selected); publicly trusted signing remains an external
  follow-up
- **Decision label:** `SELF_SIGNED_INSTALLER_SIGNING_PIPELINE_VERIFIED`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P22-M01/20261224-211743/`

## Summary

1. **Baseline**: signtool available
   (`C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe`),
   no code-signing certificate, built exe/MSI/NSIS all `NotSigned`.
2. **Certificate**: created a self-signed code-signing cert in
   `Cert:\CurrentUser\My` (`CN="OpenJarvis Test Signing (self-signed, not
   trusted)"`, RSA 3072 SHA-256, thumbprint
   `2E484C5B73B68673D9B4AEAE49BDFA0FF52698C1`), not added to any trust store.
3. **Signing**: `signtool sign /fd SHA256 /sha1 <thumb>
   /tr http://timestamp.digicert.com /td SHA256` signed all three artifacts
   with rc 0.
4. **Verification**: each artifact now carries the test-cert signature plus a
   DigiCert RFC 3161 timestamp; `Get-AuthenticodeSignature` reports
   `UnknownError` (untrusted self-signed root) with the correct signer and
   timestamp; `signtool verify /v /pa` shows the signer and timestamp chains
   and only the expected untrusted-root error (no digest mismatch); the signed
   MSI still opens in `WindowsInstaller.Installer` with the expected product
   properties.
5. New artifact hashes recorded; originals backed up outside the repo. Config
   SHA unchanged, docs consistency 41/41, fixed-point true, mojibake 0.

## Files in this evidence directory

- `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`
- `signing_pipeline.md` - reproducible signing commands + real-cert switch
- `signing_baseline.json` - pre-signing snapshot
- `signing_post.json` - post-signing snapshot (status/signer/timestamp/hashes)
- `signing_commands.out` - signtool sign outputs (3x rc 0)
- `signing_verify.out` - signtool verify outputs
- `msi_database_after_sign.out` - signed MSI property read
- `docs_consistency.json`, `docs_consistency.out`
- `fixed_point.out`, `mojibake_scan.out`

## Host-side changes

- Added one self-signed code-signing test certificate with private key to
  `Cert:\CurrentUser\My` (no trust-store changes).
- Signed the three untracked build artifacts under
  `frontend/src-tauri/target/release/` in place; unsigned originals backed up
  at `C:\Users\i7\AppData\Local\Temp\opencode\oj-p22-probes\originals\`.
- No live-home config/DB/status file was edited by the agent.

## Probe / collector scripts (not committed; approved temp directory)

- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p22-probes\collect_signing.py`

## Verification checklist

| Check | Result |
|---|---|
| signtool sign (3 artifacts) | 3/3 rc 0, `Successfully signed` |
| Signature status | `UnknownError` (expected: self-signed root untrusted) |
| Signer thumbprint | `2E484C5B73B68673D9B4AEAE49BDFA0FF52698C1` on all three |
| Timestamp | DigiCert RFC 3161 timestamp present on all three |
| Signed MSI database | ProductName `OpenJarvis`, Version `1.0.1`, ProductCode `{2DB5C794-86FD-4C80-91A4-F1711597218E}` |
| Docs consistency | 41/41 all true |
| Fixed-point | TRUE, 41 files, 0 mismatches |
| Mojibake scan | 0 / 3224 files |
| Config SHA-256 | unchanged (`ebb76273...847748`) |

## Remaining follow-ups

- Real trusted code-signing certificate / Azure Trusted Signing (external
  purchase + identity verification) for production trust.
- Real second physical device (requires second machine).
