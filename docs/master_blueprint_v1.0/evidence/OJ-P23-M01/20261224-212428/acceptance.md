# OJ-P23-M01 - Real second physical device (iPhone over LAN TLS A2A)

- **Mission:** `OJ-P23-M01` (closes the "real second physical device" deferral
  from `OJ-P17-M01`)
- **Status:** `DONE` - iPhone (second physical device) on the same Wi-Fi LAN
  reached the TLS A2A node, trusted the test CA, and submitted a task that
  completed with the echo handler output
- **Date (UTC):** 2026-12-24 setup / 2026-12-25 acceptance
- **Decision label:** `IPHONE_LAN_TLS_A2A_ACCEPTED`
- **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P23-M01/20261224-212428/`
- **Owner:** user (performed all iPhone steps: CA install + full trust, card
  view, browser-form submit); agent ran temp-home TLS server, CA helper, form
  helper, and read-only verification

## Objective

1. run the OpenJarvis A2A node over TLS on the LAN (`--host 0.0.0.0`) in a
   temp `OPENJARVIS_HOME` (live `~/.openjarvis` untouched), with a cert whose
   SAN covers the LAN IP `192.168.1.165`;
2. pair a device (iPhone) in the temp device registry (bearer token);
3. have the owner iPhone install and fully trust the temporary test CA, view
   the agent card, and send a JSON-RPC `tasks/send` task;
4. verify the task appears completed in the temp task store with the echo
   output; record sanitized evidence; stop services; commit.

## Method and observations

1. **Setup** (`lan_setup.json`): temporary `OPENJARVIS_HOME` at
   `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-lan\home`; Git-bundled
   OpenSSL test CA (`CN=OpenJarvis LAN Test CA`) and server cert with SAN
   `DNS:localhost,IP:127.0.0.1,IP:192.168.1.165`; A2A TLS server on
   `https://0.0.0.0:8765` (`auth=bearer+device-registry`, handler `echo`,
   agent card name `OJ-P23 iPhone Node`); CA helper HTTP `0.0.0.0:8080`
   serving `ca.crt`; device `iphone-owner` paired in temp registry. Same-host
   LAN sanity (Python with CA trust, POST paired token) returned
   `state=completed`, `echo:lan sanity`.
2. **iPhone CA trust**: owner downloaded `http://192.168.1.165:8080/ca.crt`
   in Safari, installed the profile, enabled full trust in
   `Settings -> General -> About -> Certificate Trust Settings`.
   Owner opened `https://192.168.1.165:8765/.well-known/agent.json` in Safari
   without a certificate warning (card `OJ-P23 iPhone Node`, bearer).
3. **Task submission**: Shortcuts header Value field was unclear on the
   owner's iOS, so the host-served HTTPS browser form was used
   (`https://192.168.1.165:8443/`, same LAN cert already trusted via the CA).
   The form's helper attaches the paired iPhone device token server-side and
   POSTs JSON-RPC `tasks/send` to `https://127.0.0.1:8765/a2a/tasks`. Local
   sanity of that path (`input="form sanity"`) returned `completed`,
   `echo:form sanity`; the page contains no token string. Owner ran the form
   from the iPhone with default input `salom iphone` -> "ishladi".
4. **Acceptance verification** (`lan_acceptance.json`, agent read-only):
   - temp `a2a_tasks.db` now has 3 completed tasks: `lan sanity` (same-host
     agent sanity), `form sanity` (agent form-path sanity), and
     `salom iphone` -> `id=1292d4d67f6542eb`, `state=completed`,
     `output=echo:salom iphone`, `history=[{agent: echo:salom iphone}]`,
     `updated_at=2026-12-25T04:32:39.392123+00:00`;
   - temp `a2a_devices.db`: device `iphone-owner` (`device_id
     df889dfc8987`) `last_seen_at=2026-12-25T04:32:39.359633+00:00` (matches
     the `salom iphone` task time), `revoked=0`; token hash omitted from
     evidence;
   - `form-helper.log`: `POST /send input_len=12 upstream_status=200` (the
     `salom iphone` request; the earlier `input_len=11` line is the agent's
     `form sanity`);
   - `a2a-server.log`: node listening line only (uvicorn access logs not
     emitted at this log level and the server does not log client IPs).
5. **Cleanup**: A2A server, CA helper and form helper stopped (ports
   8765/8080/8443 no longer listening). Temp home/certs/logs remain under the
   approved temp folder. Config SHA-256 unchanged
   (`ebb76273...847748`, 1352 B). Active v1.0 docs consistency 41/41,
   fixed point true, mojibake scan 0/3234.

## Acceptance matrix

| Criterion | Expected | Observed | Result |
|---|---|---|---|
| LAN TLS server, cert SAN covers LAN IP | `https://192.168.1.165:8765`, SAN includes `IP:192.168.1.165` | listening `0.0.0.0:8765`, SAN `DNS:localhost,IP:127.0.0.1,IP:192.168.1.165` | PASS |
| Auth enforced | bearer + paired device registry | same-host sanity + owner iPhone task via paired `iphone-owner` device | PASS |
| Second physical device (iPhone) on same LAN | reaches node over Wi-Fi | owner iPhone trusted CA, opened card without warning | PASS |
| Agent card | `OJ-P23 iPhone Node`, bearer | observed in `lan_setup.json` + owner browser | PASS |
| Task submitted from iPhone | `tasks/send` accepted, `completed` | temp DB task `1292d4d67f6542eb` `input=salom iphone`, `state=completed`, `output=echo:salom iphone` | PASS |
| Device token used | `iphone-owner` last_seen updated | `last_seen_at=2026-12-25T04:32:39.359633+00:00`, `revoked=0` | PASS |
| Form helper path | HTTPS page, no token in page, `/send` 200 | page 200 (no `Bearer` string), `POST /send input_len=12 upstream_status=200` | PASS |
| Services stopped | ports 8765/8080/8443 free | 0 listeners after stop | PASS |
| Live config unchanged | same SHA-256 | `ebb76273...847748` (1352 B) | PASS |
| Active v1.0 docs / fixed point | untouched | docs 41/41, FIXED_POINT=true, 41 files, 0 mismatches | PASS |
| Mojibake scan | 0 | 0 / 3234 files | PASS |

## Verification

| Check | Result | Evidence |
|---|---|---|
| Setup snapshot (URLs, SAN, sanity) | recorded | `lan_setup.json` |
| Owner runbook (iPhone steps + fallback) | recorded | `owner_runbook_iphone.md` |
| Sanitized acceptance snapshot | recorded | `lan_acceptance.json` |
| Docs consistency read-only | 41/41 | `docs_consistency.json`, `docs_consistency.out` |
| Fixed-point check | TRUE, 41 files, 0 mismatches | `fixed_point.out` |
| Mojibake fast scan | 3234 files, 0 mojibake | `mojibake_scan.out` |

## Honest limits

- The A2A node does not log client IP addresses, and uvicorn access logs were
  not emitted at this log level. The evidence proves the `salom iphone` task
  was submitted at 2026-12-25T04:32:39Z through the paired `iphone-owner`
  device path (device `last_seen_at` matches) after the owner reported running
  the step on the iPhone; there is no server-side client-IP log line attributing
  the HTTP connection to the iPhone's IP.
- The owner iPhone sent the task through the host-served HTTPS browser form
  (port 8443) rather than directly from the Shortcuts app, because the iOS
  Shortcuts header `Value` field could not be opened in the UI. The form
  helper attaches the paired device token on the host side and forwards the
  JSON-RPC request to the A2A server over loopback; the page itself carries no
  token. The iPhone did perform HTTPS to the LAN host with the trusted test CA
  in both cases (card view and form submit).
- The CA is a temporary self-signed test CA (Git-bundled OpenSSL) on a
  `Public` network profile; the owner iPhone still has the profile installed
  unless removed manually (`Settings -> General -> VPN & Device Management`).
  This is a LAN acceptance, not production PKI.
- Tokens were never written to this evidence directory or chat; the temp
  device token file remains only under the approved temp folder.
- The agent did not open the microphone or start the wake listener; the live
  `~/.openjarvis` home was not modified.

## Follow-up

- External production follow-up from `OJ-P22-M01`: real CA-issued
  code-signing certificate / Azure Trusted Signing for publicly trusted
  installers.
