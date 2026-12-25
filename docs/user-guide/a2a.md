# A2A Remote Node and Mobile Web Client

`jarvis a2a` exposes one OpenJarvis node to other devices over the A2A
protocol (an agent discovery card plus a JSON-RPC 2.0 task endpoint). A
paired phone on the same network can use the built-in installable web client
(PWA) instead of a separate app.

## Serve a node

```bash
# loopback smoke test
jarvis a2a serve --allow-unauthenticated --handler echo

# LAN node with TLS and a bearer token (or OPENJARVIS_A2A_TOKEN)
jarvis a2a serve --host 0.0.0.0 --port 8765 \
  --token "$(openssl rand -hex 24)" \
  --tls-cert cert.pem --tls-key key.pem \
  --handler jarvis --engine ollama --model qwen3.5:4b
```

Endpoints:

| Route | Purpose |
|---|---|
| `GET /.well-known/agent.json` | Public agent discovery card |
| `POST /a2a/tasks` | JSON-RPC 2.0 (`tasks/send`, `tasks/get`, `tasks/cancel`) |
| `GET /` | Installable mobile web client |
| `GET /manifest.webmanifest` | Web-app manifest (`display: standalone`) |
| `GET /sw.js` | Service worker (caches only the public shell) |
| `GET /icon.svg`, `GET /icons/icon-{192,512}.png` | App icons |

Pass `--no-web` to serve the protocol routes only.

## Pair a device

```bash
jarvis a2a pair --name "iPhone"      # prints a one-time device token
jarvis a2a devices                   # list devices (tokens are never shown)
jarvis a2a revoke <device_id>
```

The device token works anywhere the master token does. Store it on the
device; the registry keeps only a hash.

## Use the mobile web client

1. Open `http(s)://<node-host>:<port>/` in the phone browser. For a LAN node
   with a private/test certificate, trust that CA on the phone first; PWA
   installability and service-worker registration require a secure origin
   (HTTPS or loopback).
2. Enter the device token in the **Bearer token** field. It is kept in this
   browser's local storage and sent only as the `Authorization: Bearer` header
   to `/a2a/tasks`; the served page and service worker never contain or cache
   it.
3. Type a message and tap **Send**. The page posts JSON-RPC `tasks/send` and
   shows the task `state` and `output`.

Use the browser's **Add to Home Screen** / **Install app** action to run the
client full-screen. The service worker caches the static shell so the form
still opens offline, but task requests always go to the network.

## Call a remote node from the CLI

```bash
jarvis a2a card https://node.example:8765 --ca-cert ca.pem
jarvis a2a send https://node.example:8765 "hello" --token "$NODE_TOKEN" --ca-cert ca.pem
jarvis a2a get  https://node.example:8765 <task_id> --token "$NODE_TOKEN" --ca-cert ca.pem
jarvis a2a cancel https://node.example:8765 <task_id> --token "$NODE_TOKEN" --ca-cert ca.pem
```

## Security notes

- `serve` refuses to start unauthenticated unless it is bound to loopback and
  `--allow-unauthenticated` is passed.
- Use a certificate whose SAN covers the hostname/IP peers use, and prefer a
  CA-issued certificate for anything beyond a LAN test.
- The web client is a static shell; it has no server-side secret. Anyone who
  can reach `/` still needs a valid token to submit tasks.
