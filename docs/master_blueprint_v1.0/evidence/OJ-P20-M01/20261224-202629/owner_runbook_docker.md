# OJ-P20-M01 - Owner runbook: Docker optional dependency

- **Mission:** `OJ-P20-M01` (closes the Docker band deferred by `OJ-P17-M01`)
- **Baseline:** `docker_baseline.json` - `is_admin=false`, `hypervisor_present=true`,
  `wsl_installed=false`, `docker_on_path=false`, doctor Docker `warn`
  ("Not found on PATH (install Docker Desktop)"), winget candidate
  `Docker.DockerDesktop 4.103.0`.
- **Why admin is needed:** installing WSL2 and Docker Desktop modifies Windows
  features/Program Files; the agent shell is non-admin (`is_admin=false`).

## Steps (owner, elevated PowerShell)

Open **PowerShell as Administrator** (Win+X -> "Terminal (Admin)" / "Windows
PowerShell (Admin)") and run:

```powershell
wsl --install --no-distribution
```

Then **reboot** Windows.

After reboot, open elevated PowerShell again and run:

```powershell
winget install --id Docker.DockerDesktop -e --accept-package-agreements --accept-source-agreements
```

Then **sign out / reboot** (or start Docker Desktop once). Start **Docker
Desktop** from Start menu:

1. Accept the service agreement.
2. Choose "Continue without signing in" (or skip sign-in).
3. Wait until the engine status shows **Running**.

Then in a **normal** (non-admin) PowerShell in the project folder:

```powershell
docker --version
docker info --format '{{.ServerVersion}}'
.venv\Scripts\jarvis.exe doctor --json
```

Expected: `docker --version` prints a version, `docker info` returns a server
version, and `jarvis doctor --json` shows the
`Optional: Docker sandbox / eval environments` check with `status: ok`.

## Notes

- No Docker image needs to be pulled for the acceptance; `docker info` proves
  the engine is reachable. If you also run `docker run --rm hello-world`, it
  downloads an image from Docker Hub.
- If `wsl --install --no-distribution` reports that virtualization is disabled,
  enable Intel VT-x in BIOS; this host already shows `HypervisorPresent=true`
  and VBS running, so that is not expected here.
- If Docker Desktop prompts for WSL2 kernel update, accept it.
- Report back when `jarvis doctor --json` shows Docker `ok`; the agent will
  collect the post-install snapshot and close `OJ-P20-M01`.
