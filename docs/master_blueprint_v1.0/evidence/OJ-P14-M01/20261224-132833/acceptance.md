# OJ-P14-M01 — Multi-device expansion runtime acceptance (A2A remote node)

- **Mission:** `OJ-P14-M01` (post-v1.0, FR-16 / TD-16)
- **Status:** `DONE` — runtime acceptance PASS
- **Date (UTC):** 2026-12-24
- **Decision label:** `REMOTE_NODE_RUNTIME_ACCEPTED` (local loopback acceptance; no release docs changed)

## Objective

Turn the existing `a2a/` protocol code into a working remote-node path: an HTTP
A2A server that enforces bearer authentication, a client that sends credentials
and surfaces errors, and CLI/SDK entry points for another device to discover,
send, inspect, and cancel tasks.

## Delivered

- `src/openjarvis/a2a/http.py` — FastAPI transport:
  - `GET /.well-known/agent.json` (public discovery card)
  - `POST /a2a/tasks` (JSON-RPC 2.0; bearer auth enforced when configured)
  - missing/wrong token → HTTP 401 with JSON-RPC `-32001`
  - malformed JSON → HTTP 400 with `-32700`; invalid request object → `-32600`
- `src/openjarvis/a2a/client.py` — `A2AClient(auth_token=...)` sends
  `Authorization: Bearer ...` on discovery and task calls; parses the card's
  `authentication` field; raises `A2AClientError` for HTTP errors and JSON-RPC
  error objects instead of returning empty tasks.
- `src/openjarvis/a2a/protocol.py` — `A2ATask.to_dict()` accepts both enum and
  string task states (client results previously crashed JSON serialisation).
- `src/openjarvis/cli/a2a_cmd.py` — new `jarvis a2a` group:
  - `serve --host --port --name --token --allow-unauthenticated --handler echo|jarvis --engine --model`
  - `card URL`, `send URL TEXT`, `get URL TASK_ID`, `cancel URL TASK_ID`
  - token resolved from `--token` or `OPENJARVIS_A2A_TOKEN`; never printed
- `src/openjarvis/cli/__init__.py` — registers `a2a`.
- `src/openjarvis/cli/ask.py` — restored `_get_memory_facts` (missing in the
  pre-existing dirty tree, broke SDK memory context during the live agent
  probe; found and fixed while running acceptance).

## Security model

- Bearer token checked with `secrets.compare_digest` on the server.
- Discovery card stays public so peers can learn the required scheme; it only
  advertises `{"schemes": ["bearer"]}`, never the token.
- `jarvis a2a serve` fails closed: without a token it refuses to start, except
  loopback hosts with an explicit `--allow-unauthenticated` smoke flag.
  Non-loopback + unauthenticated is always refused.
- Client sends the token only via the `Authorization` header; token values are
  not recorded in evidence or output.
- Inbound agent execution runs through the existing local `Jarvis` SDK path
  (no new network egress, no shell tool grant added).

## Verification

| Check | Result |
|---|---|
| `pytest tests/a2a tests/cli/test_a2a_cmd.py tests/cli/test_cli.py tests/security/test_data_boundary_audit.py -q` | **301 passed, 4 skipped** (`pytest_a2a_regression.out`) |
| `pytest tests/sdk -q` | **99 passed** (`pytest_sdk.out`) |
| `ruff check` on new/changed A2A + CLI files | All checks passed (`ruff.out`) |
| `py_compile` on new/changed files | rc 0 (`py_compile.out`) |
| `live_probe.json` (echo handler, loopback) | **13/13 checks PASS** |
| `live_probe_agent_handler.json` (`--handler jarvis`, `qwen3.5:2b`, Ollama) | **3/3 checks PASS** |

### Live loopback probe (`live_probe.json`)

Topology: CLI (`jarvis a2a`) and Python SDK (`A2AAgentTool`) clients against a
separate `jarvis a2a serve` process on `127.0.0.1` (isolated temp
`OPENJARVIS_HOME`, synthesized data).

- node started; discovery card `name=Jarvis Remote Node`, `auth=bearer`
- no token / wrong token over HTTP → `401` + `-32001`
- CLI `card` OK; `send` → `state=completed`, output echo match; `get` → same
  task `completed`; `cancel` → `state=canceled`
- CLI unauthorized `send` → rc 1 with `Unauthorized`
- SDK `A2AAgentTool` → `success=true`, echo match, category `a2a`
- `serve` without token → rc 1 refused; `serve --host 0.0.0.0 --allow-unauthenticated`
  → rc 1 refused
- node stopped cleanly

### Real agent handler probe (`live_probe_agent_handler.json`)

- `--handler jarvis --model qwen3.5:2b` (Ollama, local model; `simulated=false`)
- remote `send "Reply with exactly: OK"` → `state=completed`, non-empty output
  containing `OK`, **7,536.1 ms** end-to-end, node stopped cleanly.

## Not verified / limits

- No TLS termination or token refresh/rotation; use loopback or a trusted
  private network / reverse proxy with TLS.
- No persistent device registry/pairing UI and no NAT traversal.
- Task store lives in process memory (`A2AServer._tasks`); restarting the node
  loses task history.
- `jarvis serve` still does not mount A2A routes (unchanged by design; the
  remote node is the explicit `jarvis a2a serve` command).
- Real multi-device hardware acceptance (second physical device) is not
  performed — acceptance is loopback two-client on this machine.
- Active v1.0 release docs/tracker/blueprint were intentionally left unchanged
  to preserve the `OJ-P13-M02` fixed-point manifest and 41/41 docs consistency.

## Rollback / recovery

- New files: `src/openjarvis/a2a/http.py`, `src/openjarvis/cli/a2a_cmd.py`,
  `tests/a2a/test_a2a_http.py`, `tests/a2a/test_a2a_client.py`,
  `tests/cli/test_a2a_cmd.py`, this evidence directory.
- Modified files: `src/openjarvis/a2a/client.py`, `src/openjarvis/a2a/protocol.py`,
  `src/openjarvis/a2a/__init__.py`, `src/openjarvis/cli/__init__.py`,
  `src/openjarvis/cli/ask.py` (all tracked in the pre-existing dirty tree;
  revert individually with standard diff review — no destructive git commands
  were used).
