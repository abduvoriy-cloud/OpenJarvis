# OJ-P27-M01 — Distribution readiness assessment

- **Date (UTC):** 2026-12-27
- **Method:** read-only inspection of `frontend/src-tauri/tauri.conf.json`,
  `frontend/src-tauri/Cargo.toml`, `frontend/src-tauri/scripts/download-ollama.sh`,
  `.github/workflows/desktop.yml`, `deploy/windows/install.ps1`, `scripts/install/install.sh`,
  `docs/architecture/WINDOWS_CODE_SIGNING.md`, `docs/code-signing.md`, `scripts/sign_windows.ps1`,
  and prior OJ-P25/P26 evidence. No builds, no installer runs, no certificates purchased.
- **Status:** assessment only; no distribution defaults changed.

## 1. Production code signing

| Platform | Observed configuration | Finding |
|---|---|---|
| Windows | `frontend/src-tauri/tauri.conf.json:53` `certificateThumbprint: null`; CI release gating in `.github/workflows/desktop.yml`; `docs/architecture/WINDOWS_CODE_SIGNING.md:16–19`: SignPath Foundation production certificate is not in repo, configured as CI secret/thumbprint; stable Windows builds not published until set | **Blocker:** production signing certificate/thumbprint not configured in repo. Self-signed test certificate only proves the pipeline (`docs/architecture/WINDOWS_CODE_SIGNING.md:67–69`); SmartScreen still warns. `desktop.yml:66–80` pauses Windows edge builds until `SIGNPATH_CERTIFICATE_THUMBPRINT` is set. |
| macOS | `frontend/src-tauri/tauri.conf.json:50` `signingIdentity: "-"` (ad-hoc), `providerShortName: null`; no notarization config found | **Blocker / unverified:** ad-hoc signing is not Developer ID notarized; Gatekeeper will warn/block on distribution. Needs owner Apple Developer identity. |
| Pipeline verification | `.github/workflows/desktop.yml:202–214` trusts pinned SignPath test certificate (SHA-256 of `.cer` `D7456CD6…`); test job only, no release published; `tests/security/test_signing.py`; `scripts/sign_windows.ps1` | Test pipeline exists and is pinned/verified for onboarding. Production path requires SignPath account/vars/secrets owned by owner. No paid certificate was purchased. |
| Linux | Bundles via Tauri `targets: "all"`; no signing policy verified | Not verified (no signing enforcement observed). |

## 2. Updater / secure update mechanism

| Item | Observed | Finding |
|---|---|---|
| Updater active | `tauri.conf.json:59–64` `"active": true`, minisign `pubkey` present | Signature-verified updater design (Tauri minisign) is a strength. |
| Update endpoint | `https://github.com/open-jarvis/OpenJarvis/releases/download/desktop-latest/latest.json` | **Provenance mismatch:** this fork's builds point to the **upstream** GitHub repository's release channel. This fork does not control that feed or key custody; conversely, updates signed by upstream keys would be accepted. Owner must decide the release channel and updater key ownership. |
| Updater artifacts | `tauri.conf.json:33` `"createUpdaterArtifacts": false`; workflow test config also `false` | No update artifacts are produced by the inspected config; verify release workflow before claiming working auto-update. |
| Release pipeline | `.github/workflows/desktop.yml` pins `tauri-apps/tauri-action@v1`, SignPath action to commit `f6fab669…`; secrets from GitHub; Windows release gated on SignPath | CI hygiene mostly good (pinned actions, isolated signing-test job). No evidence of updater signing in this fork's config. |

## 3. Installer integrity and sidecar verification

| Item | Observed | Finding |
|---|---|---|
| Ollama sidecar (desktop bundle) | `frontend/src-tauri/scripts/download-ollama.sh:76` uses `releases/latest/download/...`; no version pin, no checksum; `.github/workflows/desktop.yml:194–198,228` downloads and bundles `externalBin: ['binaries/ollama']` | **High:** supply-chain risk — latest release can change, no hash verification, no license text bundled. |
| Ollama installer (Windows) | `deploy/windows/install.ps1:418–441` downloads `https://ollama.com/download/OllamaSetup.exe`, no checksum/Authenticode check, runs `/S` | **High:** integrity not verified before executing an installer. |
| Ollama installer (Bash) | `scripts/install/install.sh:642` `curl -fsSL https://ollama.com/install.sh \| sh` | **High:** unverified pipe-to-shell execution. |
| Installer source repo | `install.ps1:284–287` and `install.sh:16,233` default clone `https://github.com/open-jarvis/OpenJarvis.git` (upstream), overridable via `OPENJARVIS_REPO_URL`; release links point to upstream (`install.sh:66`) | **Provenance:** the fork's installers fetch upstream code, not this fork, unless overridden. Must align with intended distribution source. |
| Starter model | `install.ps1:479–485` auto-pulls `qwen3.5:2b` (~1.5 GB) | Distribution default; model license notice not bundled; network/model license verification needed. |
| Windows installer requirements | Clones repo to `$env:LOCALAPPDATA\OpenJarvis` (`install.ps1:271–274`), installs Python/Rust toolchain and compiles `openjarvis-rust` extension (`install.ps1:331–374`), optional service mode | Installation is heavy (compiles from source) and depends on external toolchains; not a simple signed MSI for typical users. |
| `scripts/sign_windows.ps1` | Refuses to run without explicit `-Thumbprint` or `-TestCertificate`; verifies signer thumbprint and chain after signing; for test cert accepts `UnknownError` only for the known self-signed cert (`docs/architecture/WINDOWS_CODE_SIGNING.md:46–53`) | Good pipeline guard; not a substitute for production cert. |

## 4. Installation defaults

- Analytics: `install.sh` defaults `ANALYTICS_ENABLED=0` (explicit consent required for beacons);
  runtime analytics opt-in default OFF (`core/config.py`).
- Credentials: default install without `security-signing` extra stores tool/channel credentials in
  plaintext TOML (owner-only ACL) — see `credential_protection_assessment.md`. **Blocker for
  distribution hardening.**
- Network bind: loopback by default; non-loopback requires `OPENJARVIS_API_KEY` (bind-safety).
- Ollama: auto-downloaded/installed and starter model auto-pulled (no checksum).
- Consequence: a default Windows install executes an unverified downloaded installer, clones
  upstream source, compiles Rust code, and may store credentials in plaintext unless the user
  installs an extra. None of these defaults were changed in this pass.

## 5. Uninstallation behaviour

- **No uninstall implementation/documentation was found** in the inspected repo (`deploy/`,
  `scripts/`, `docs/`, Tauri config). There is an analytics event name `uninstall_started` in
  `analytics/events.py`, but no uninstaller hook emitting it was located.
- Tauri/NSIS/MSI default uninstall behavior was **not verified** in this environment (no
  installer build/run in P27). User data under `~/.openjarvis` (config, SQLite stores, credentials
  file/key, anon_id) and the `install.ps1` source clone under `%LOCALAPPDATA%\OpenJarvis` have no
  documented cleanup/retention behavior.
- Residual risk: user data (including secrets) may remain after uninstall; conversely, an
  aggressive uninstaller could delete user data unexpectedly. Owner decision + explicit
  uninstaller design needed.

## 6. Database backup and recovery

- No generic/periodic backup implementation was found in the repo (runbook/manual only, per P26).
- Prior P26 finding (still applicable, not changed): `sessions/session.py` and
  `server/session_store.py` do not set SQLite WAL / foreign-key pragmas; no corruption/recovery
  simulation was run.
- Local stores live under `~/.openjarvis` (`knowledge.db`, `memory.db`, `sessions`, `traces.db`,
  `scheduler.db`, `telemetry.db`, `credentials.toml`, `config.toml`). There is no built-in export,
  backup scheduling, integrity-check, or restore command verified; credentials key lives beside
  the encrypted credential file (backup coupling risk).
- **Not verified:** Windows service install mode behavior, installer upgrade preserving user data,
  rollback behavior.

## 7. Windows deployment requirements (summary)

- Code signing: production CA-issued certificate or SignPath production thumbprint (owner-owned,
  not purchased here); currently absent → SmartScreen warnings; stable release paused.
- Installer integrity: needs pinned Ollama version + SHA-256 verification (or authenticated
  Ollama setup) and matching source repo/updater ownership.
- Runtime prerequisites: Python, Git, Rust build toolchain (compiled `openjarvis-rust`), Ollama,
  starter model, WebView2 (Tauri) per Windows install script; source clone at
  `%LOCALAPPDATA%\OpenJarvis`.
- Uninstall + backup/restore procedures need to be defined before public distribution.

## 8. Proposed scoped fixes (NOT implemented; distribution defaults require explicit owner approval)

1. Pin Ollama sidecar/installer versions and verify SHA-256 checksums in
   `download-ollama.sh`, `install.ps1`, and `install.sh`; bundle required Ollama license/attribution.
2. Align download/update/clone URLs with the fork's intended distribution repository (or document
   upstream delegation) and decide updater key/endpoint ownership; verify updater artifact
   creation/signing.
3. Windows code signing: configure production SignPath certificate thumbprint via CI vars/secrets
   when owner provides it; document macOS notarization requirements; verify signed build.
4. Credentials: default encryption / OS store (see credential assessment) — **approval required**.
5. Backup/restore: add safe backup/restore command or documented procedure, add SQLite WAL/FK
   pragmas, integrity check, and backup tests (owner-approved scope).
6. Uninstaller: define and test data-retention/cleanup behavior; document residual user data.
7. Add installer integrity/regression checks to CI where feasible (e.g. checksum verification tests
   for sidecar download script; existing signing tests remain).