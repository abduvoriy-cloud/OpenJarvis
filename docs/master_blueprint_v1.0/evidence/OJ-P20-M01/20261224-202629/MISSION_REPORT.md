# OJ-P20-M01 - Mission report

- **Mission:** `OJ-P20-M01` - Docker optional dependency (owner-installed,
  post-v1.0)
- **Date (UTC):** 2026-12-24
- **Status:** `DONE` (owner-installed Docker Desktop + WSL2; doctor Docker `ok`)
- **Decision label:** `DOCKER_OPTIONAL_DEPENDENCY_ACCEPTED`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P20-M01/20261224-202629/`

## Summary

Closed the Docker host-prerequisite deferral from `OJ-P17-M01`:

1. **Baseline** captured read-only: non-admin shell (`is_admin=false`),
   `HypervisorPresent=true` (VBS running), WSL not installed, Docker absent,
   doctor Docker `warn`.
2. **Owner install:** the owner ran elevated PowerShell to install WSL2 with
   `wsl --install --no-distribution` (no Linux distribution), rebooted, then
   installed Docker Desktop with winget (`Docker.DockerDesktop 4.103.0`), started
   Docker Desktop, skipped sign-in, and waited for the engine to run.
3. **Post-install verification:** `docker --version` -> 29.10.2 (build
   57d3ebd), `docker info` server 29.10.2 (`linux/x86_64`, rc 0), and
   `jarvis doctor --json` reports `Optional: Docker sandbox / eval
   environments` = `ok`.
4. Config SHA-256 unchanged; docs consistency 41/41 and fixed-point true;
   Docker/doctor regression tests 80 passed; mojibake 0.

The agent did not run elevated install commands, did not start or stop Docker
Desktop, did not pull images, and did not modify live config.

## Files in this evidence directory

- `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`
- `owner_runbook_docker.md` - step-by-step owner procedure and pass criteria
- `docker_baseline.json` - pre-install snapshot
- `docker_installed.json` - post-install snapshot (sanitized)
- `pytest_docker_optional.out` - doctor/docker regression suites (80 passed)
- `docs_consistency.json`, `docs_consistency.out`
- `fixed_point.out`, `mojibake_scan.out`

## Host-side changes

- Owner enabled WSL2 (Windows feature, default distribution `docker-desktop`
  v2; WSL1 optional component not enabled, no Linux distro installed) and
  installed Docker Desktop under `C:\Program Files\Docker\Docker`.
- Owner skipped Docker Desktop sign-in; no credentials stored.
- No live-home config/DB/status file was edited by the agent.

## Probe / collector script (not committed; approved temp directory)

- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p20-probes\collect_docker_post.py`

## Verification checklist

| Check | Result |
|---|---|
| `docker --version` | `Docker version 29.10.2, build 57d3ebd` |
| `docker info --format '{{.ServerVersion}}'` | `29.10.2` (rc 0, `linux/x86_64`) |
| `jarvis doctor --json` Docker item | `status: ok` |
| WSL present | yes (`docker-desktop` v2) |
| `pytest` doctor/docker suites | 80 passed |
| Docs consistency | 41/41 all true |
| Fixed-point | TRUE, 41 files, 0 mismatches |
| Mojibake scan | 0 / 3208 files |
| Config SHA-256 | unchanged (`ebb76273...847748`) |

## Remaining owner/admin deferrals (from OJ-P17-M01)

- Elevated MSI system-wide install (requires admin)
- Installer code-signing (requires certificate + signtool)
- Real second physical device (requires second machine)
