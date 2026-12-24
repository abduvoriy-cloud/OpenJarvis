# OJ-P22-M01 - Installer signing pipeline acceptance (self-signed test certificate)

- **Mission:** `OJ-P22-M01` (installer signing band deferred by `OJ-P17-M01`)
- **Status:** `DONE` for the signing pipeline with a **self-signed test
  certificate** (owner chose this option); **publicly trusted signing remains
  an external follow-up** requiring a real certificate
- **Date (UTC):** 2026-12-24
- **Decision label:** `SELF_SIGNED_INSTALLER_SIGNING_PIPELINE_VERIFIED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P22-M01/20261224-211743/`
- **Owner:** user chose self-signed test signing; agent ran non-admin
  cert creation + signtool signing/verification

## Objective

1. record signing baseline (signtool available, no code-signing cert, all
   three artifacts `NotSigned`);
2. create a self-signed code-signing certificate in `CurrentUser\My` (no
   admin, no trust-store modification);
3. sign `openjarvis-desktop.exe`, the MSI and the NSIS setup with SHA-256 +
   DigiCert timestamp via `signtool`;
4. verify signature presence, signer identity, timestamp, MSI database
   validity, new hashes;
5. confirm config unchanged, docs untouched, fixed point intact.

## Method and observations

1. **Baseline** (`signing_baseline.json`): `is_admin=false`, signtool present
   at `C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe`,
   no code-signing cert in `CurrentUser\My`, all three artifacts `NotSigned`:
   - exe 22,392,832 B `sha256 f256ccfc...7e24e44`
   - MSI 9,527,296 B `sha256 1bc0a504...f9c28e0ea`
   - NSIS 7,071,098 B `sha256 c7604b00...59347f60`
2. **Certificate**: `New-SelfSignedCertificate -Type CodeSigningCert
   -Subject "CN=OpenJarvis Test Signing (self-signed, not trusted)"
   -CertStoreLocation Cert:\CurrentUser\My -KeyUsage DigitalSignature
   -KeyAlgorithm RSA -KeyLength 3072 -HashAlgorithm SHA256
   -NotAfter (Get-Date).AddYears(1)`.
   Thumbprint `2E484C5B73B68673D9B4AEAE49BDFA0FF52698C1`, serial
   `77D065AF75D0E4AF47B2F7398185F0BC`, `HasPrivateKey=True`, valid
   2026-12-24 -> 2027-12-24. Not added to Root/TrustedPublisher.
3. **Signing** (`signing_commands.out`): `signtool sign /fd SHA256 /sha1
   <thumb> /tr http://timestamp.digicert.com /td SHA256 <artifact>` on all
   three artifacts -> `rc=0`, `Successfully signed`.
4. **Verification** (`signing_post.json`, `signing_verify.out`):
   - `Get-AuthenticodeSignature`: all three `Status=UnknownError`
     ("chain terminated in a root certificate which is not trusted", expected
     for a self-signed cert not in any trust store), signer
     `CN="OpenJarvis Test Signing (self-signed, not trusted)"`, thumbprint
     `2E484C5B...98C1`, timestamp
     `CN=DigiCert SHA256 RSA4096 Timestamp Responder 2026 1, O="DigiCert, Inc.", C=US`.
   - `signtool verify /v /pa`: every artifact lists the signer chain and the
     DigiCert timestamp chain (roots `DigiCert Assured ID Root CA` ->
     `DigiCert Trusted Root G4` -> timestamp CA -> responder); only error is
     the untrusted self-signed root; no digest/hash mismatch reported.
   - Signed MSI still opens via `WindowsInstaller.Installer`: ProductName
     `OpenJarvis`, ProductVersion `1.0.1`, ProductCode
     `{2DB5C794-86FD-4C80-91A4-F1711597218E}`, Manufacturer `openjarvis`
     (`msi_database_after_sign.out`).
   - Post-sign hashes:
     - exe 22,400,736 B `sha256 bb48eb2f...888e724f`
     - MSI 9,535,488 B `sha256 612a9bcf...3718f5a`
     - NSIS 7,079,008 B `sha256 6b5f0d84...259f650`
5. **Pipeline documentation**: `signing_pipeline.md` (commands, verification,
   how to switch to a real certificate later). Pre-signing artifacts backed up
   in the temp approved folder for rollback.

## Acceptance matrix

| Criterion | Expected | Observed | Result |
|---|---|---|---|
| Signing tool available | signtool present | Windows Kits 10.0.26100.0 x64 signtool | PASS |
| Certificate created without admin | self-signed code-signing cert in CurrentUser\My | created, RSA 3072, SHA256, EKU 1.3.6.1.5.5.7.3.3, private key present | PASS |
| Sign built exe | rc 0, signature present | `Successfully signed`; signer = test cert; timestamp present | PASS |
| Sign MSI | rc 0, signature present | `Successfully signed`; signer = test cert; timestamp present | PASS |
| Sign NSIS setup | rc 0, signature present | `Successfully signed`; signer = test cert; timestamp present | PASS |
| Timestamp | RFC 3161 SHA-256 | DigiCert timestamp chain verified | PASS |
| Signed MSI still valid MSI | installer DB readable | ProductName/Version/ProductCode/Manufacturer read | PASS |
| Trust status | NOT publicly trusted (self-signed) | `UnknownError` untrusted root, `signtool verify /pa` rc 1 only for chain root | HONEST LIMIT |
| Config unchanged | same SHA-256 | `ebb76273...847748` unchanged | PASS |
| Active v1.0 docs / fixed point | untouched | docs 41/41, FIXED_POINT=true, 41 files, 0 mismatches | PASS |
| Mojibake scan | 0 | 0 / 3224 files | PASS |

## Verification

| Check | Result | Evidence |
|---|---|---|
| Baseline snapshot | recorded | `signing_baseline.json` |
| Signing commands | 3/3 rc 0 | `signing_commands.out` |
| Post snapshot (status/signer/timestamp/hashes) | recorded | `signing_post.json` |
| `signtool verify /v /pa` | signature + timestamp chains present; untrusted-root only | `signing_verify.out` |
| Signed MSI DB read | valid | `msi_database_after_sign.out` |
| Pipeline doc | recorded | `signing_pipeline.md` |
| Docs consistency read-only | 41/41 | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | TRUE, 41 files, 0 mismatches | `fixed_point.out` |
| Mojibake fast scan | 3224 files, 0 mojibake | `mojibake_scan.out` |

## Honest limits

- **The signatures are not publicly trusted.** The certificate is self-signed
  and not installed into any trusted root; SmartScreen/Windows will still warn
  until a real CA-issued code-signing certificate (or Azure Trusted Signing) is
  used. This mission proves the tooling/command pipeline, not trust.
- Signing the outer MSI/NSIS bundles does **not** re-sign the
  `openjarvis-desktop.exe` embedded inside the already-built MSI/NSIS
  packages; the standalone built exe was signed separately. A production build
  should sign the app exe before bundling or configure
  `bundle.windows.certificateThumbprint` in `tauri.conf.json` with a real cert.
- Signing changed the three build artifacts' sizes/hashes; prior evidence
  (`OJ-P15-M01`, `OJ-P17-M01`) recorded the original unsigned hashes. Original
  artifacts were backed up in the approved temp folder, and new hashes are
  recorded here.
- No signing script was added to the repo; the pipeline is documented in
  `signing_pipeline.md`.
- The self-signed test certificate remains in `CurrentUser\My` (owner can
  remove it later with `Remove-Item Cert:\CurrentUser\My\2E484C5B73B68673D9B4AEAE49BDFA0FF52698C1`);
  it was not trusted and grants no trust.

## Follow-up

- Real (trusted) installer signing: obtain a CA-issued code-signing
  certificate or Azure Trusted Signing account, then re-run the documented
  `signtool sign` command (see `signing_pipeline.md`).
- Remaining `OJ-P17-M01` deferral: real second physical device.
