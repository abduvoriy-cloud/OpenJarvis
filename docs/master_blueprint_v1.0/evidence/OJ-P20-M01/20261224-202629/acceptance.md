# OJ-P20-M01 - Docker optional dependency acceptance (owner-installed)

- **Mission:** `OJ-P20-M01` (closes the Docker host-prerequisite band deferred by
  `OJ-P17-M01`)
- **Status:** `DONE` - Docker Desktop + WSL2 installed by owner; Docker optional
  dependency accepted (`jarvis doctor` = `ok`)
- **Date (UTC):** 2026-12-24
- **Decision label:** `DOCKER_OPTIONAL_DEPENDENCY_ACCEPTED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P20-M01/20261224-202629/`
- **Owner:** user (ran every elevated/admin step: WSL2 install, reboot, Docker
  Desktop install, Docker Desktop sign-in skip and engine startup)

## Objective

Close the deferred Docker host-prerequisite item from `OJ-P17-M01`:

1. record the pre-install baseline (non-admin shell, WSL not installed,
   Docker absent, `jarvis doctor` Docker `warn`);
2. have the owner install WSL2 + Docker Desktop with elevation;
3. confirm the Docker engine is reachable and `jarvis doctor --json` reports
   the optional Docker check as `ok`;
4. confirm config unchanged (SHA-256), no active v1.0 docs edits, fixed point
   intact.

## Method (owner-operated)

1. **Baseline** (agent, read-only): `docker_baseline.json` - `is_admin=false`,
   `hypervisor_present=true` (VBS running; CIM `VirtualizationFirmwareEnabled`
   is unreliable under VBS), `wsl_installed=false` (`wsl --status` reported
   "not installed"), `docker_on_path=false`, doctor Docker `warn`
   ("Not found on PATH (install Docker Desktop)"), winget candidate
   `Docker.DockerDesktop 4.103.0`. Owner runbook:
   `owner_runbook_docker.md` (`wsl --install --no-distribution` -> reboot ->
   `winget install --id Docker.DockerDesktop -e` -> Docker Desktop, continue
   without signing in -> engine Running).
2. **Owner install:** installed WSL2 (no Linux distribution; WSL1 optional
   component not enabled) and Docker Desktop; reported plain PowerShell output
   from the project folder:
   - `docker --version` -> `Docker version 29.10.2, build 57d3ebd`
   - `docker info --format '{{.ServerVersion}}'` -> `29.10.2`
   - `jarvis doctor --json` -> `Optional: Docker sandbox / eval environments`
     `status: "ok"`, message
     `C:\Program Files\Docker\Docker\resources\bin\docker.EXE`
3. **Agent post-install collection** (read-only, sanitized):
   `docker_installed.json` - Docker on PATH
   (`C:\Program Files\Docker\Docker\resources\bin\docker.EXE`), engine
   `29.10.2`, platform `linux/x86_64`, `docker info` rc 0, WSL installed with
   `docker-desktop` distribution (version 2), `winget list` shows
   `Docker.DockerDesktop 4.103.0`, doctor Docker `ok`, config SHA unchanged.
   Note: the non-admin agent shell had a stale PATH from before the install;
   the collector refreshed PATH from the registry (Machine + User) read-only,
   matching what a new terminal sees.

## Acceptance matrix

| Criterion | Expected | Observed | Result |
|---|---|---|---|
| WSL2 present | WSL installed, no Linux distro required | `wsl --status` installed; `docker-desktop` v2 distribution | PASS |
| Docker CLI installed | version prints | `Docker version 29.10.2, build 57d3ebd` | PASS |
| Docker engine reachable | `docker info` server version | server `29.10.2`, `linux/x86_64`, rc 0 | PASS |
| `jarvis doctor --json` | Docker optional check `ok` | `status: "ok"`, path `...\Docker\Docker\resources\bin\docker.EXE` | PASS |
| Other doctor optional checks unaffected | FFmpeg/cloudflared ok, no new failures | FFmpeg `ok`, cloudflared `ok`, Ollama `ok`, Python 3.12.10, Node v26.13.1 | PASS |
| Config unchanged | same SHA-256 | `ebb76273...847748` unchanged (`config_sha_unchanged=true`) | PASS |
| Docker/doctor regression suites | all pass | `pytest` (5 files) -> **80 passed** | PASS |
| Active v1.0 docs / fixed point | untouched | docs consistency 41/41, FIXED_POINT=true, 41 manifest files, 0 mismatches | PASS |
| Mojibake scan | 0 | 0 / 3208 text files | PASS |

## Verification

| Check | Result | Evidence |
|---|---|---|
| Baseline snapshot | recorded | `docker_baseline.json` |
| Post-install snapshot | recorded | `docker_installed.json` |
| Owner runbook | recorded | `owner_runbook_docker.md` |
| `pytest tests/cli/test_doctor_cmd.py tests/cli/test_doctor_labels.py tests/deployment/test_docker.py tests/tools/test_code_exec_confirmation.py tests/tools/test_code_interpreter_docker.py -q` | 80 passed | `pytest_docker_optional.out` |
| Docs consistency read-only | 41/41, `all_consistent=true` | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | TRUE, 41 files, 0 mismatches | `fixed_point.out` |
| Mojibake fast scan | 3208 files scanned, 0 mojibake | `mojibake_scan.out` |

## Honest limits

- No container image was pulled and no container was run (`docker run
  --rm hello-world` would download from Docker Hub); acceptance relies on
  `docker --version`, `docker info` (engine reachable) and the `jarvis doctor`
  optional check as specified in the `OJ-P17-M01` follow-up.
- Docker Desktop GUI sign-in was skipped by the owner ("Continue without
  signing in"); no Docker Hub credentials are used or stored by the agent.
- The agent did not run the elevated install commands; the owner did. The
  agent shell was non-admin (`is_admin=false`) and remains non-admin.
- `wsl --status` also notes WSL1 is not enabled; this is intentional (no Linux
  distribution installed, `--no-distribution`), Docker Desktop uses WSL2.
- No active v1.0 docs were modified; `OJ-P17-M01` evidence was left untouched
  (its manifest stays valid). This mission is additive evidence.
- Diagnostics/no microphone actions were involved; `microphone_opened_by_agent`
  is false.

## Follow-up

- Remaining `OJ-P17-M01` deferrals: elevated MSI system-wide install
  (admin required), installer code-signing (certificate + signtool), real
  second physical device.
