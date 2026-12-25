# Windows code signing

OpenJarvis ships Windows desktop artifacts as the desktop exe plus the MSI and
NSIS installers. There are two signing paths in this repository.

## 1. Release CI: SignPath (trusted)

`.github/signpath/` contains the production workflow helpers used by
`.github/workflows/desktop.yml`:

- `sign-file.mjs` and `artifact-configuration.xml` - SignPath submission hook
  wired through Tauri's `bundle.windows.signCommand`.
- `verify-signature.ps1` and `verify-installers.ps1` - post-build verification
  of the installer and the signed binaries inside it.

The production certificate is issued by the SignPath Foundation program; it is
not checked into this repository and is configured as a CI secret/thumbprint.
Until that production thumbprint is set, stable Windows release builds are not
published. See `.github/signpath/README.md` for account setup.

## 2. Local / manual: `scripts/sign_windows.ps1`

Use this for local release candidates, smoke tests and signing-pipeline checks.

```powershell
# CA-issued certificate already installed in CurrentUser\My or LocalMachine\My
.\scripts\sign_windows.ps1 `
  -Path .\OpenJarvis_1.0.1_x64-setup.exe,.\OpenJarvis_1.0.1_x64_en-US.msi `
  -Thumbprint <CERT-THUMBPRINT>

# Self-signed pipeline check (NOT trusted by Windows; SmartScreen still warns)
.\scripts\sign_windows.ps1 `
  -Path .\OpenJarvis_1.0.1_x64-setup.exe,.\OpenJarvis_1.0.1_x64_en-US.msi `
  -TestCertificate

# Verify only
.\scripts\sign_windows.ps1 -Path .\OpenJarvis_1.0.1_x64-setup.exe `
  -Thumbprint <CERT-THUMBPRINT> -VerifyOnly
```

Behaviour:

- Locates `signtool.exe` from `PATH`, `$env:ProgramFiles(x86)\Windows Kits\10\bin`
  or `-SignToolPath`.
- Signs with SHA-256 digests and a DigiCert RFC 3161 timestamp by default
  (`-TimestampUrl`, or `-NoTimestamp` to skip).
- Refuses to run without either an explicit `-Thumbprint` or
  `-TestCertificate`.
- Verifies every artifact after signing: signer thumbprint must match, a
  timestamp must be present, and the status must be `Valid` for a trusted
  certificate. For `-TestCertificate` an `UnknownError` status is accepted only
  because the root is intentionally untrusted.
- `-VerifyOnly` performs the same checks without modifying files.

## Switching to a trusted certificate

1. Import the CA-issued code-signing certificate (with private key) into
   `Cert:\CurrentUser\My` or `Cert:\LocalMachine\My`.
2. Pass its thumbprint to `scripts/sign_windows.ps1`, or set
   `bundle.windows.certificateThumbprint` in
   `frontend/src-tauri/tauri.conf.json` for Tauri's own bundler.
3. Sign the exe, MSI and NSIS setup. For CI releases use the SignPath workflow,
   which also re-verifies the exe inside both installers.

## Honest limits

- A self-signed certificate cannot make SmartScreen or Windows trust the
  installer; it only proves the pipeline.
- `frontend/src-tauri/tauri.conf.json` keeps `certificateThumbprint: null`
  because CI injects signing through `signCommand`; do not hardcode a private
  or test thumbprint there.
