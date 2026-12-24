# OJ-P17-M01 - Deferred constraint closure (post-v1.0 acceptance)

- **Mission:** `OJ-P17-M01` (post-v1.0 closure of constraints deferred by `OJ-P15-M01` / `OJ-P16-M01`)
- **Status:** `DONE` - local closure acceptance PASS (owner/hardware-dependent items
  explicitly deferred below)
- **Date (UTC):** 2026-12-24
- **Decision label:** `DEFERRED_CONSTRAINT_CLOSURE_ACCEPTED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P17-M01/20261224-172417/`

## Objective

Close or formally defer the constraints left open by `OJ-P15-M01` (and carried
through `OJ-P16-M01`) without touching active v1.0 docs, live home data, or
overstating what this host can verify:

1. A2A TLS live handshake / HTTPS client-server probe
2. Browser extension bridge question (CDP attach boundary)
3. Missing optional host binaries (`ffmpeg`, `cloudflared`, `openssl`, `docker`)
4. Real microphone busy / owner hardware test
5. MSI system-wide install and installer signing
6. Real second physical device

## Closure matrix

| Constraint | Disposition | Evidence |
|---|---|---|
| A2A TLS live | **RESOLVED** - real CA + server cert (Git-bundled OpenSSL 3.5.9, SAN localhost/127.0.0.1/LAN IP) generated in temp; `jarvis a2a serve --tls-cert/--tls-key` served HTTPS; TLSv1.3 handshake; untrusted cert rejected; master + paired-device tokens accepted, wrong token 401; device list hides token, revoke works; non-loopback LAN IP `card`/`send` worked; unauthenticated non-loopback serve refused; graceful stop closed port. **16/16 checks PASS** | `tls_live_probe.json` |
| Extension bridge | **CLOSED BY DESIGN** - extension/native-messaging bridge remains intentionally unshipped; direct CDP attach is the supported path. Live-verified against installed Edge 159 launched on a loopback remote-debugging port: capability `transport=cdp`, existing tab reused, page navigation over CDP, `browser_navigate` tool success, browser process survives session close. **9/9 checks PASS**. Boundary doc section 8 updated with the closure decision | `cdp_live_probe.json`, `docs/design/2026-12-11-browser-integration-boundary.md` |
| `ffmpeg` host binary | **RESOLVED** - installed user-scope via winget (`Gyan.FFmpeg` 9.1-full_build); doctor optional check now `ok` | `doctor_optional_deps.json`, `environment_probe.json` |
| `cloudflared` host binary | **RESOLVED** - installed user-scope via winget (`Cloudflare.cloudflared` 2026.12.2); doctor optional check now `ok` | `doctor_optional_deps.json`, `environment_probe.json` |
| `openssl` host binary | **AVAILABLE (not on PATH)** - Git-bundled OpenSSL 3.5.9 exists and was used directly for the TLS probe; no OpenJarvis runtime feature depends on an `openssl` executable and doctor does not check it. No PATH mutation was made | `environment_probe.json`, `tls_live_probe.json` |
| `docker` host binary | **DEFERRED (host prerequisite)** - requires administrator rights / WSL2; shell is non-admin (`is_admin=false`). Doctor continues to report it as a warning with install hint. Core assistant and tests do not require it | `doctor_optional_deps.json`, `environment_probe.json` |
| Real mic-busy owner test | **DEFERRED (owner at machine)** - agent did not open or reconfigure the microphone and did not touch the wake listener. Mic-busy hardening is covered by simulated-hardware regression tests | `pytest_cdp_micbusy_doctor.out` |
| MSI system install | **DEFERRED (admin required)** - `is_admin=false`, so Program Files was not modified. OJ-P15 administrative-extract/NSIS temp smoke remains the installer evidence; current MSI/NSIS/built exe hashes still match OJ-P15 exactly | `environment_probe.json` |
| Installer signing | **DEFERRED (external certificate)** - no code-signing certificate and no `signtool` on host; all three binaries verified `NotSigned` | `environment_probe.json` |
| Real second physical device | **DEFERRED (hardware)** - no second physical device available. Strongest local substitute performed: non-loopback LAN IP HTTPS card/send over TLS on this host (same-host, not claimed as a physical second device) | `tls_live_probe.json` |

## Delivered

- **Closure evidence** in this directory: TLS live probe, CDP live probe,
  sanitized doctor optional-deps snapshot, environment/installer probe,
  regression test outputs, docs-consistency / fixed-point / mojibake / post
  checks, and this acceptance report.
- **Design boundary closure note** appended to
  `docs/design/2026-12-11-browser-integration-boundary.md` section 8
  (extension bridge intentionally unshipped; CDP attach live-verified; no new
  extension code).
- **Host optional tooling (outside repo, non-admin, user scope):**
  `ffmpeg` 9.1 and `cloudflared` 2026.12.2 installed via winget. No system-wide
  PATH rewrite, no admin elevation, no live-home writes.
- **No Python/source/test code changed in this mission**; therefore the
  previously delivered hardening code and tests are unchanged.

## Verification

| Check | Result | Evidence |
|---|---|---|
| TLS live probe (temp home, git-bundled OpenSSL certs) | **16/16 checks PASS**, `all_pass=true` | `tls_live_probe.json` |
| CDP live probe (installed Edge 159, temp profile, loopback CDP) | **9/9 checks PASS**, `all_pass=true` | `cdp_live_probe.json` |
| `jarvis doctor --json` optional binaries (temp home, sanitized) | FFmpeg `ok`, cloudflared `ok`, Docker `warn`; rc 0 | `doctor_optional_deps.json` |
| Environment / installer metadata probe | `is_admin=false`; MSI/NSIS/built exe hashes match OJ-P15; all `NotSigned`; `microphone_opened=false` | `environment_probe.json` |
| `pytest tests/a2a -q` | **46 passed** | `pytest_a2a.out` |
| `pytest tests/tools/test_browser_cdp.py tests/speech/test_mic_busy.py tests/cli/test_doctor_cmd.py tests/cli/test_doctor_labels.py -q` | **59 passed** | `pytest_cdp_micbusy_doctor.out` |
| `python -m compileall -q src` | rc 0 | `py_compileall.out` |
| `ruff check --select F,E9 src tests` (repo-wide, informational) | rc 1: 138 pre-existing findings; **no Python source changed in OJ-P17** | `ruff_repo_wide_FE9.out` |
| Docs consistency read-only | **41/41, `all_consistent=true`** | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | `FIXED_POINT=true`, 41 manifest files, 0 mismatches | `fixed_point.out` |
| Mojibake fast scan | 3183 text files scanned, 0 with mojibake | `mojibake_scan.out` |
| Post checks | HEAD unchanged, 0 staged, live config SHA unchanged, no leftover probe processes/profiles | `post_checks.json` |

### TLS live probe details (`tls_live_probe.json`)

Isolated temp `OPENJARVIS_HOME`; CA and server cert generated with Git-bundled
OpenSSL 3.5.9 (SAN: `localhost`, `127.0.0.1`, LAN IP; files deleted at end).
Checks: certificates generated; loopback HTTPS server ready; TLSv1.3
`TLS_AES_256_GCM_SHA384` handshake; CLI `a2a card --ca-cert`; untrusted known
cert rejected; `a2a send` master token; wrong token 401; device pairing;
device token send; `a2a devices` hides token; revoke then 401; port closed
after stop; LAN IP HTTPS server ready; LAN IP card/send; non-loopback
unauthenticated serve refused. `loopback_only=false`,
`physical_second_device=false`.

### CDP live probe details (`cdp_live_probe.json`)

Installed Edge (`Edg/159.0.4402.78`) started headless with a temp profile and a
loopback remote-debugging port; profile removed and browser terminated in
cleanup. Checks: installed browser found; CDP endpoint ready; capability
reports `transport=cdp` and not simulated; session attached over CDP; page
navigation succeeded (existing tab reused); existing tab reused and kept open
across client close; `browser_navigate` tool succeeded over CDP; session state
still CDP-attached; browser process survived session close. No extension was
installed or claimed.

## Owner/hardware follow-ups (not verified here)

1. **Real mic-busy test**: with the owner present, hold the microphone busy
   from another app and exercise voice capture; confirm busy/unavailable is
   classified transiently and retried without opening the device from the
   agent side.
2. **Second physical device**: serve A2A with `--host 0.0.0.0 --tls-cert ...
   --tls-key ...`, pair the device (`jarvis a2a pair`), and call from the
   second machine with `--ca-cert <CA PEM>`. Use a certificate whose SAN covers
   the served hostname/IP.
3. **MSI system install / signing**: run the installer elevated on a test
   machine, then sign MSI/NSIS artifacts with a real code-signing certificate.
4. **Docker**: install Docker Desktop + WSL2 as administrator; `jarvis doctor`
   should then report the Docker optional check as `ok`.

## Not verified / limits

- Physical second device, real microphone contention, elevated MSI install,
  and installer signing remain owner/environment dependent and are not claimed
  as verified.
- TLS certs were generated with Git-bundled OpenSSL; `cryptography`/`trustme`
  Python packages remain absent.
- `openssl`/`docker` are still not on PATH; `docker` is absent. `openssl` is
  only needed as an external helper and is available from Git at its bundled
  location.
- No live LLM/browser web content beyond `https://example.com/` was exercised
  for CDP attach; no live-home config/DB/status files were written.
- Repo-wide `ruff --select F,E9` reports 138 pre-existing findings unrelated to
  this mission; no Python file was changed in OJ-P17-M01.
- Active v1.0 blueprint/tracker/state/protocol were not modified; only the
  non-active browser integration design doc section 8 received the closure
  note. `OJ-P13-M02` evidence/fixed-point manifest remains intact.

## Rollback / recovery

- No destructive git operations, staging, commits, or live-home writes were
  performed. Tree remains dirty as before (HEAD
  `debe66644223943788c843e1c5341b3e421c9f10`, 0 staged).
- Repo changes from this mission: this evidence directory and the closure
  paragraph in `docs/design/2026-12-11-browser-integration-boundary.md`.
- Host changes (outside repo, user scope): winget-installed FFmpeg and
  cloudflared packages. They can be removed with
  `winget uninstall --id Gyan.FFmpeg` / `winget uninstall --id Cloudflare.cloudflared`
  if no longer wanted.
- Temporary probe scripts/temp homes lived under the approved temp directory
  and were cleaned; no live secrets or tokens are stored in evidence.
