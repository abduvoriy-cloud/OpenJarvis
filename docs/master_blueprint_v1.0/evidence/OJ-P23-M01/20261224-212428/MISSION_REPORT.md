# OJ-P23-M01 - Mission report

- **Mission:** `OJ-P23-M01` - real second physical device (iPhone) over LAN
  TLS A2A (post-v1.0)
- **Date (UTC):** 2026-12-24 (setup) / 2026-12-25 (acceptance)
- **Status:** `DONE`
- **Decision label:** `IPHONE_LAN_TLS_A2A_ACCEPTED`
- **Evidence directory:** `docs/master_blueprint_v1.0/evidence/OJ-P23-M01/20261224-212428/`

## Summary

1. **Host setup (temp home):** TLS A2A node on `0.0.0.0:8765`
   (`https://192.168.1.165:8765`, agent card `OJ-P23 iPhone Node`,
   `auth=bearer+device-registry`, handler `echo`), test CA + server cert with
   SAN `DNS:localhost,IP:127.0.0.1,IP:192.168.1.165`, CA helper on `0.0.0.0:8080`,
   paired device `iphone-owner`. Same-host sanity task `lan sanity` completed.
2. **iPhone steps (owner):** installed the profile from
   `http://192.168.1.165:8080/ca.crt`, enabled full trust, viewed the card at
   `https://192.168.1.165:8765/.well-known/agent.json` without warnings.
3. **Task send:** iOS Shortcuts header `Value` field could not be opened, so a
   host-served HTTPS browser form (`https://192.168.1.165:8443/`, same LAN
   cert) was provided; its helper attaches the paired iPhone device token
   server-side and forwards `tasks/send` to the A2A node. Local form sanity
   `form sanity` completed (`echo:form sanity`).
4. **iPhone acceptance:** owner pressed "Yuborish" with default input
   `salom iphone` -> "ishladi". Temp task store now contains
   `id=1292d4d67f6542eb`, `state=completed`, `output=echo:salom iphone`
   (`2026-12-25T04:32:39.392123+00:00`); device `iphone-owner`
   `last_seen_at=2026-12-25T04:32:39.359633+00:00`; form log
   `POST /send input_len=12 upstream_status=200`.
5. **Cleanup and checks:** all three helper processes stopped (ports
   8765/8080/8443 free); no token in evidence; config SHA unchanged
   (`ebb76273...847748`); docs consistency 41/41, fixed-point true, mojibake 0.
   Agent never opened the mic, never started the wake listener, never edited
   the live `~/.openjarvis` home.

## Files in this evidence directory

- `acceptance.md`, `MISSION_REPORT.md`, `manifest.json`
- `owner_runbook_iphone.md` - owner iPhone procedure (CA, card, Shortcuts,
  browser-form fallback, limits)
- `lan_setup.json` - setup snapshot (URLs, SAN, sanity; no tokens)
- `lan_acceptance.json` - sanitized acceptance snapshot (tasks, devices without
  token hash, logs, config SHA)
- `docs_consistency.json`, `docs_consistency.out`
- `fixed_point.out`, `mojibake_scan.out`

## Host-side changes

- Temporary files only under the approved temp folder
  `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-lan\`
  (`certs/`, `home/`, `logs/`, `ca_helper.py`, `form_helper.py`, token files,
  pid files). Live `~/.openjarvis` untouched.
- Owner iPhone: temporary profile `OpenJarvis LAN Test CA` installed with full
  trust (owner may remove it after the test via Settings -> General -> VPN &
  Device Management).
- All helper processes started for the test were stopped at the end.

## Probe / collector scripts (not committed; approved temp directory)

- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-probes\setup_lan_server.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-probes\start_form_helper.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-probes\restart_lan_servers.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-probes\form_sanity.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-probes\inspect_temp_home.py`
- `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-probes\collect_acceptance.py`

## Verification checklist

| Check | Result |
|---|---|
| TLS A2A node on LAN (`0.0.0.0:8765`) | listening, card `OJ-P23 iPhone Node`, bearer |
| Cert SAN | `DNS:localhost,IP:127.0.0.1,IP:192.168.1.165` |
| iPhone task in temp DB | `1292d4d67f6542eb` completed, `echo:salom iphone` |
| Paired device last_seen | `2026-12-25T04:32:39.359633+00:00`, revoked 0 |
| Form helper `/send` (iPhone) | `input_len=12 upstream_status=200` |
| Services stopped | ports 8765/8080/8443 free |
| Tokens in evidence | none |
| Docs consistency | 41/41 all true |
| Fixed-point | TRUE, 41 files, 0 mismatches |
| Mojibake scan | 0 / 3234 files |
| Config SHA-256 | unchanged (`ebb76273...847748`) |

## Remaining follow-up

- Real trusted code-signing certificate / Azure Trusted Signing for publicly
  trusted installers (external purchase/identity verification; honest limit
  from `OJ-P22-M01`). All other `OJ-P17-M01` deferrals are closed.
