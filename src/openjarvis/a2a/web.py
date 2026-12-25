"""Installable mobile web client (PWA) for an A2A node.

The A2A HTTP server is deliberately tiny: discovery card plus one JSON-RPC
endpoint. That is enough for CLI peers and scripts, but a phone on the same
LAN has no browser UI to pair a token with or to send a task. This module
supplies the static shell for that client:

* ``GET /`` - a single-page, mobile-first chat form;
* ``GET /manifest.webmanifest`` - web-app manifest (standalone display);
* ``GET /sw.js`` - service worker caching only the public shell;
* ``GET /icon.svg`` and ``GET /icons/icon-{192,512}.png`` - icons.

Everything here is public and static. The bearer token is entered by the
user and kept in browser storage; it is never embedded in any served file,
and the service worker never caches ``/a2a/`` (task) responses.
"""

from __future__ import annotations

import json
import struct
import zlib
from functools import lru_cache
from typing import Any, Dict

_CACHE_NAME = "openjarvis-a2a-v1"

WEB_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0b1220">
<meta name="color-scheme" content="dark">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="OpenJarvis">
<title>OpenJarvis Node</title>
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/icons/icon-192.png">
<style>
  :root {
    --bg: #0b1220;
    --panel: #111a2e;
    --panel-2: #16223b;
    --line: #24324f;
    --text: #e6eefc;
    --muted: #93a4c4;
    --accent: #38bdf8;
    --accent-ink: #04131f;
    --ok: #34d399;
    --warn: #fbbf24;
    --error: #f87171;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; }
  body {
    min-height: 100vh;
    background: radial-gradient(circle at 20% 0%, #15233f 0%, var(--bg) 55%);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 16px;
    line-height: 1.45;
    padding: env(safe-area-inset-top) env(safe-area-inset-right)
             env(safe-area-inset-bottom) env(safe-area-inset-left);
    display: flex;
    justify-content: center;
  }
  main {
    width: 100%;
    max-width: 560px;
    padding: 20px 16px 32px;
  }
  header { display: flex; align-items: center; gap: 12px; margin-bottom: 18px; }
  header img { width: 40px; height: 40px; border-radius: 10px; }
  h1 { font-size: 1.15rem; margin: 0; letter-spacing: 0.01em; }
  .subtitle { margin: 2px 0 0; color: var(--muted); font-size: 0.85rem; }
  form {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 16px;
    padding: 16px;
    display: grid;
    gap: 10px;
  }
  label { font-size: 0.8rem; color: var(--muted); display: block; margin-bottom: 4px; }
  input, textarea {
    width: 100%;
    background: var(--panel-2);
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 12px;
    font: inherit;
    font-size: 16px;
  }
  textarea { resize: vertical; min-height: 84px; }
  input:focus, textarea:focus { outline: 2px solid var(--accent); outline-offset: 1px; }
  button {
    min-height: 48px;
    background: var(--accent);
    color: var(--accent-ink);
    border: 0;
    border-radius: 12px;
    font: inherit;
    font-weight: 650;
    cursor: pointer;
  }
  button:disabled { opacity: 0.55; cursor: progress; }
  .status { min-height: 1.4em; margin: 12px 4px 0; font-size: 0.9rem; color: var(--muted); }
  .status.ok { color: var(--ok); }
  .status.warn { color: var(--warn); }
  .status.error { color: var(--error); }
  #result {
    margin-top: 12px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 16px;
    padding: 14px 16px;
  }
  #result[hidden] { display: none; }
  .state {
    display: inline-block;
    font-size: 0.75rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--ok);
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 2px 10px;
    margin-bottom: 8px;
  }
  #output {
    margin: 0;
    white-space: pre-wrap;
    word-break: break-word;
    font: inherit;
  }
  footer { margin-top: 18px; color: var(--muted); font-size: 0.78rem; text-align: center; }
</style>
</head>
<body>
<main>
  <header>
    <img src="/icon.svg" alt="">
    <div>
      <h1 id="node-name">OpenJarvis Node</h1>
      <p class="subtitle" id="node-description">A2A remote node</p>
    </div>
  </header>
  <form id="form" autocomplete="off">
    <div>
      <label for="token">Bearer token</label>
      <input id="token" name="token" type="password" autocomplete="off"
             autocapitalize="off" spellcheck="false"
             placeholder="Node or paired-device token (blank if no auth)">
    </div>
    <div>
      <label for="prompt">Message</label>
      <textarea id="prompt" name="prompt" rows="3"
                placeholder="Ask this node..."></textarea>
    </div>
    <button id="send" type="submit">Send</button>
  </form>
  <p id="status" class="status" role="status" aria-live="polite"></p>
  <section id="result" hidden>
    <span class="state" id="task-state"></span>
    <pre id="output"></pre>
  </section>
  <footer>OpenJarvis A2A node</footer>
</main>
<script>
(function () {
  "use strict";
  var TOKEN_KEY = "openjarvis.a2a.token";
  var form = document.getElementById("form");
  var tokenInput = document.getElementById("token");
  var promptInput = document.getElementById("prompt");
  var sendButton = document.getElementById("send");
  var statusEl = document.getElementById("status");
  var resultEl = document.getElementById("result");
  var stateEl = document.getElementById("task-state");
  var outputEl = document.getElementById("output");
  var nameEl = document.getElementById("node-name");
  var descEl = document.getElementById("node-description");

  function readToken() {
    try { return localStorage.getItem(TOKEN_KEY) || ""; } catch (e) { return ""; }
  }
  function writeToken(value) {
    try {
      if (value) { localStorage.setItem(TOKEN_KEY, value); }
      else { localStorage.removeItem(TOKEN_KEY); }
    } catch (e) {}
  }
  function setStatus(text, kind) {
    statusEl.textContent = text;
    statusEl.className = "status" + (kind ? " " + kind : "");
  }
  function newId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return String(Date.now()) + "-" + Math.random().toString(16).slice(2);
  }

  tokenInput.value = readToken();
  tokenInput.addEventListener("change", function () {
    writeToken(tokenInput.value.trim());
  });

  fetch("/.well-known/agent.json")
    .then(function (response) { return response.json(); })
    .then(function (card) {
      if (card && card.name) {
        nameEl.textContent = card.name;
        document.title = card.name;
      }
      if (card && card.description) {
        descEl.textContent = card.description;
      }
    })
    .catch(function () {});

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    var text = promptInput.value.trim();
    if (!text) {
      setStatus("Enter a message first.", "warn");
      promptInput.focus();
      return;
    }
    var token = tokenInput.value.trim();
    writeToken(token);
    sendButton.disabled = true;
    resultEl.hidden = true;
    setStatus("Sending...", "");
    var headers = { "Content-Type": "application/json" };
    if (token) { headers["Authorization"] = "Bearer " + token; }
    var body = {
      jsonrpc: "2.0",
      id: newId(),
      method: "tasks/send",
      params: {
        input: text,
        message: { role: "user", parts: [{ text: text }] }
      }
    };
    try {
      var response = await fetch("/a2a/tasks", {
        method: "POST",
        headers: headers,
        body: JSON.stringify(body)
      });
      var data = null;
      try { data = await response.json(); } catch (e) { data = null; }
      if (!response.ok || !data || data.error) {
        var message = (data && data.error && data.error.message) ||
          ("HTTP " + response.status);
        setStatus("Error: " + message, "error");
        return;
      }
      var task = data.result || {};
      stateEl.textContent = task.state || "unknown";
      outputEl.textContent = task.output || "";
      resultEl.hidden = false;
      setStatus("Done", "ok");
    } catch (err) {
      var detail = (err && err.message) ? err.message : String(err);
      setStatus("Network error: " + detail, "error");
    } finally {
      sendButton.disabled = false;
    }
  });

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {});
    });
  }
})();
</script>
</body>
</html>
"""

SERVICE_WORKER_JS = """/* OpenJarvis A2A shell service worker.
 * Caches only the public app shell. Task requests (/a2a/) and discovery
 * (/.well-known/) always go to the network and are never cached.
 */
const CACHE_NAME = "%s";
const SHELL = [
  "/",
  "/manifest.webmanifest",
  "/icon.svg",
  "/icons/icon-192.png",
  "/icons/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (
    request.method !== "GET" ||
    url.origin !== self.location.origin ||
    url.pathname.startsWith("/a2a/") ||
    url.pathname.startsWith("/.well-known/")
  ) {
    return;
  }
  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) {
        return cached;
      }
      return fetch(request)
        .then((response) => {
          if (response && response.ok) {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(() => caches.match("/"));
    })
  );
});
""" % _CACHE_NAME

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="OpenJarvis">
  <rect width="64" height="64" rx="14" fill="#0b1220"/>
  <circle cx="32" cy="32" r="21" fill="none" stroke="#38bdf8" stroke-width="5"/>
  <circle cx="32" cy="32" r="9" fill="#38bdf8"/>
</svg>
"""


def build_manifest(name: str = "OpenJarvis Node", description: str = "") -> Dict[str, Any]:
    """Return the web-app manifest for a node with the given card fields."""
    return {
        "name": name or "OpenJarvis Node",
        "short_name": "OpenJarvis",
        "description": description or "OpenJarvis A2A remote node",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#0b1220",
        "theme_color": "#0b1220",
        "icons": [
            {
                "src": "/icons/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/icons/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/icon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any",
            },
        ],
    }


def manifest_json(name: str = "OpenJarvis Node", description: str = "") -> str:
    """Serialize :func:`build_manifest` as UTF-8 JSON."""
    return json.dumps(build_manifest(name, description), ensure_ascii=False, indent=2)


@lru_cache(maxsize=4)
def icon_png(size: int) -> bytes:
    """Generate a square PNG node icon at *size* pixels (no binary assets)."""
    if size <= 0:
        raise ValueError("icon size must be positive")
    bg = (11, 18, 32, 255)
    accent = (56, 189, 248, 255)
    core = (15, 23, 42, 255)
    center = (size - 1) / 2.0
    outer = size * 0.42
    inner = size * 0.20
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        dy = y - center
        for x in range(size):
            dx = x - center
            distance = (dx * dx + dy * dy) ** 0.5
            if distance <= inner:
                color = core
            elif distance <= outer:
                color = accent
            else:
                color = bg
            raw.extend(color)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _chunk(b"IEND", b"")
    )


__all__ = [
    "ICON_SVG",
    "SERVICE_WORKER_JS",
    "WEB_HTML",
    "build_manifest",
    "icon_png",
    "manifest_json",
]
