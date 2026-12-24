# OJ-P22-M01 - Signing pipeline (self-signed test certificate)

- **Scope:** prove the `signtool` signing pipeline on the three shipped Windows
  artifacts with a self-signed code-signing certificate in `CurrentUser\My`.
- **Honest limit:** the certificate is **not** publicly trusted and was **not**
  added to any trusted root store. Windows shows `UnknownError` /
  "chain terminated in a root certificate which is not trusted". Production
  signing still requires a real CA-issued code-signing certificate (or Azure
  Trusted Signing).

## Tooling

- `signtool.exe`:
  `C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe`
- Certificate store: `Cert:\CurrentUser\My` (no admin needed)
- Timestamp server: `http://timestamp.digicert.com` (SHA-256, RFC 3161)

## Certificate created (baseline had no code-signing cert)

```powershell
New-SelfSignedCertificate `
  -Type CodeSigningCert `
  -Subject "CN=OpenJarvis Test Signing (self-signed, not trusted)" `
  -CertStoreLocation Cert:\CurrentUser\My `
  -KeyUsage DigitalSignature -KeyAlgorithm RSA -KeyLength 3072 `
  -HashAlgorithm SHA256 -NotAfter (Get-Date).AddYears(1)
```

Observed: subject
`CN="OpenJarvis Test Signing (self-signed, not trusted)"`,
thumbprint `2E484C5B73B68673D9B4AEAE49BDFA0FF52698C1`,
serial `77D065AF75D0E4AF47B2F7398185F0BC`,
valid 2026-12-24 21:08 -> 2027-12-24 21:18 (+05:00),
`HasPrivateKey=True` (private key kept non-exported in the user profile store).

## Signing command (per artifact)

```powershell
$signtool = "C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe"
$thumb = "2E484C5B73B68673D9B4AEAE49BDFA0FF52698C1"
& $signtool sign /fd SHA256 /sha1 $thumb /tr "http://timestamp.digicert.com" /td SHA256 <artifact>
```

Artifacts:

1. `frontend/src-tauri/target/release/openjarvis-desktop.exe`
2. `frontend/src-tauri/target/release/bundle/msi/OpenJarvis_1.0.1_x64_en-US.msi`
3. `frontend/src-tauri/target/release/bundle/nsis/OpenJarvis_1.0.1_x64-setup.exe`

All three returned `rc=0` and `Successfully signed` (see
`signing_commands.out`).

## Verification performed

- `signtool verify /v /pa <artifact>`: signature and DigiCert timestamp chain
  are present; verification reports only the expected untrusted-root error
  (`Number of files successfully Verified: 0`, `Number of errors: 1`). A
  tampered file would report a digest mismatch before/with the chain result;
  none was seen (see `signing_verify.out`).
- `Get-AuthenticodeSignature`: `Status=UnknownError`,
  `StatusMessage="A certificate chain processed, but terminated in a root
  certificate which is not trusted by the trust provider"`,
  signer subject and thumbprint match the certificate, timestamp subject
  `CN=DigiCert SHA256 RSA4096 Timestamp Responder 2026 1, O="DigiCert, Inc.", C=US`
  (see `signing_post.json`).
- `WindowsInstaller.Installer.OpenDatabase` on the signed MSI still reads
  `ProductName=OpenJarvis`, `ProductVersion=1.0.1`,
  `ProductCode={2DB5C794-86FD-4C80-91A4-F1711597218E}`,
  `Manufacturer=openjarvis` (`msi_database_after_sign.out`).

## Switching to real (trusted) signing later

1. Import a CA-issued code-signing certificate (with private key) into
   `Cert:\CurrentUser\My` or `LocalMachine\My`.
2. Replace `$thumb` with its thumbprint (or set
   `bundle.windows.certificateThumbprint` in `frontend/src-tauri/tauri.conf.json`).
3. Re-run the same `signtool sign ... /tr http://timestamp.digicert.com /td SHA256`
   command; `Get-AuthenticodeSignature` should then be `Valid` and
   `signtool verify /pa` should succeed with rc 0.

## Original artifacts

Pre-signing copies of all three artifacts are kept outside the repo at
`C:\Users\i7\AppData\Local\Temp\opencode\oj-p22-probes\originals\` for rollback
if unsigned binaries are needed again.
