# OJ-P23-M01 - Owner runbook: iPhone LAN TLS A2A acceptance

- **Mission:** `OJ-P23-M01` - real second physical device (iPhone) over the
  same Wi-Fi LAN against the OpenJarvis TLS A2A node
- **Owner:** user (runs every step on the iPhone)
- **Agent side:** temp `OPENJARVIS_HOME` under the approved temp folder; live
  `~/.openjarvis` is never used or edited. Tokens live only in a temp file and
  never appear in this evidence directory or in chat.

## Agent-side setup (already running when this runbook is handed over)

| Item | Value |
|---|---|
| LAN IP | `192.168.1.165` (same Wi-Fi as the iPhone) |
| A2A TLS node | `https://192.168.1.165:8765` (bind `0.0.0.0`) |
| Agent card (public) | `https://192.168.1.165:8765/.well-known/agent.json` |
| Task endpoint (bearer) | `https://192.168.1.165:8765/a2a/tasks` |
| CA helper (plain HTTP) | `http://192.168.1.165:8080/ca.crt` |
| CA file on PC | `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-lan\certs\ca.crt` |
| iPhone device token file (PC only) | `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-lan\iphone-token.txt` |
| Auth | `bearer+device-registry` (paired iPhone device token or master token) |
| Handler | `echo` -> returns `echo:<text>` |
| Cert SAN | `DNS:localhost, IP:127.0.0.1, IP:192.168.1.165` |
| Temp home | `C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-lan\home` |

Same-host LAN sanity (Python, trust CA, POST with paired token) already
returned `state=completed`. The iPhone steps below are the real second-device
acceptance.

## Step 1 - trust the test CA on the iPhone

1. Connect the iPhone to the **same Wi-Fi** as the PC.
2. In Safari open: `http://192.168.1.165:8080/ca.crt`
3. Allow the profile download, then:
   **Settings -> Profile Downloaded -> Install** (enter passcode, Install,
   Install).
4. Enable full trust:
   **Settings -> General -> About -> Certificate Trust Settings** -> turn ON
   full trust for `OpenJarvis LAN Test CA`.

This CA is a temporary test CA created for this acceptance only; remove the
profile after the test if desired (Settings -> General -> VPN & Device
Management -> OpenJarvis LAN Test CA -> Remove Profile).

## Step 2 - open the agent card in Safari

Open: `https://192.168.1.165:8765/.well-known/agent.json`

Expected: JSON (no certificate warning) with `"name": "OJ-P23 iPhone Node"`
and `"authentication"` describing bearer.

## Step 3 - copy the paired device token on the PC

Open on the PC (do **not** paste into chat or into evidence):

`C:\Users\i7\AppData\Local\Temp\opencode\oj-p23-lan\iphone-token.txt`

Copy the single line as the bearer token for the next step.

## Step 4 - send a task from the iPhone (Shortcuts)

Shortcuts app -> **+** -> Add Action -> **Get Contents of URL** and configure:

| Field | Value |
|---|---|
| URL | `https://192.168.1.165:8765/a2a/tasks` |
| Method | `POST` |
| Headers | `Authorization: Bearer <token from step 3>` |
| Request Body | `JSON` |

JSON body:

```json
{
  "jsonrpc": "2.0",
  "id": "iphone-1",
  "method": "tasks/send",
  "params": { "input": "salom iphone" }
}
```

Add **Quick Look** on the result (or just run it and tap the result) to read
the response.

Expected response:

```json
{
  "jsonrpc": "2.0",
  "id": "iphone-1",
  "result": {
    "id": "<task id>",
    "state": "completed",
    "input": "salom iphone",
    "output": "echo:salom iphone",
    "history": [{"role": "agent", "content": "echo:salom iphone"}],
    "metadata": {}
  }
}
```

## Fallback (if Shortcuts header UI is unclear): browser form

The host also serves a tiny HTTPS form at `https://192.168.1.165:8443/` using
the same LAN test certificate (already trusted via the CA from Step 1). The
page has a single text field (default `salom iphone`) and a **Yuborish**
button. On submit it POSTs JSON-RPC `tasks/send` to the A2A node on
`127.0.0.1:8765` attaching the paired iPhone device token server-side (the
token is never shown in the page or logs), and prints the JSON response.

- Local sanity for the form path: `input="form sanity"` -> `state=completed`,
  `output="echo:form sanity"`, page contains no token string.

## Step 5 - optional negative check

Duplicate the shortcut, replace the token with any wrong value, run it, expect
HTTP 401 and a JSON-RPC error body:

```json
{
  "jsonrpc": "2.0",
  "id": "iphone-1",
  "error": { "code": -32001, "message": "Unauthorized" }
}
```

## What to report back

1. Step 1 result (profile installed + full trust ON or any error text).
2. Step 2 result (card visible, any certificate warning).
3. Step 4 response JSON shown by Shortcuts (state + output).
4. Optional: Step 5 status/body.

The agent then checks the temp-home tasks database for the `salom iphone`
task (`state=completed`, `output=echo:salom iphone`), records the sanitized
acceptance snapshot, stops the server/CA helper, and closes the band.

## Honest limits

- The A2A HTTP server does not log client IP addresses, so the evidence shows
  the iPhone-originated task exists in the temp task store and was submitted
  from the owner's iPhone; there is no server-side client-IP log line.
- This is a LAN test with a temporary self-signed test CA on a `Public`
  network profile; it does not replace a production PKI.
- The agent never opens the microphone, never starts the wake listener, and
  never touches the live `~/.openjarvis` home.
