# Telemetry

OpenJarvis offers **optional external usage analytics** so an operator can
understand where the product breaks, which features are used, and what to
improve. This page documents what can be collected, where it goes, and how
to enable or disable it.

## TL;DR

- **Off by default, and no destination ships with the code.** Both
  `[analytics] host` and `[analytics] key` are empty by default. Sending
  requires the operator to configure both plus `enabled = true`; any missing
  piece fails closed and no SDK is initialised.
- **No built-in key is sent anywhere.** There is no fallback PostHog endpoint
  or project key in the Python package, frontend, or installer.
- **Installation ID** — one random UUID links install and usage events.
  A random identifier is not a guarantee of legal anonymity.
- **No chat content, ever.** Only counts, timings, and allowlisted metadata.
- **Destination** — whatever endpoint and project key the operator configures.
- **Retention** — set by the receiving service the operator chooses; the
  client does not claim or enforce a default retention period.

## Choosing whether to share

### Installer

The Bash installer only prompts and only sends install beacons when both
`OPENJARVIS_ANALYTICS_HOST` and `OPENJARVIS_ANALYTICS_KEY` are explicitly set
in the environment. Without both it prints that analytics are off and sends
nothing, even if `--analytics` is passed. With both configured, the prompt
says **Press Enter or Y to consent, or N to decline**; Enter enables sharing,
while EOF, cancellation, or an unattended run does not.

```bash
OPENJARVIS_ANALYTICS_HOST=https://analytics.example.com \
OPENJARVIS_ANALYTICS_KEY=phc_your_project_key \
  bash install.sh --analytics
# Or explicitly decline:
OPENJARVIS_ANALYTICS_HOST=https://analytics.example.com \
OPENJARVIS_ANALYTICS_KEY=phc_your_project_key \
  bash install.sh --no-analytics
```

### CLI and runtime

`jarvis init` records a choice in `config.toml`, but analytics still send
nothing until both `host` and `key` are configured. To enable:

```bash
jarvis config set analytics.host https://analytics.example.com
jarvis config set analytics.key phc_your_project_key
jarvis config set analytics.enabled true
# To disable:
jarvis config set analytics.enabled false
```

Restart the server and reload the frontend after changing the setting. An
existing `enabled = true` without a configured host and key fails closed:
`GET /v1/analytics/identity` returns an empty key and an empty installation
ID, and neither backend nor frontend initialises a sender.

In the browser and desktop apps, the **Share Your Savings** dialog offers
explicit buttons without a checkbox. Displaying or closing the dialog does
not enable analytics. A saved UI choice takes effect immediately in both the
frontend and running backend, but sending still requires an operator-configured
destination and key.

## What can be collected

### Lifecycle events

| Event | Source | Why it exists |
|---|---|---|
| `install_started` | `install.sh` (configured installs only) | Top of install funnel |
| `install_stage_completed` | `install.sh` | Per-stage timing |
| `install_completed` | `install.sh` | Did the install succeed? |
| `install_failed` | `install.sh` | Which stage failed, and on what OS |
| `app_opened` | Backend + frontend | Launch activity |
| `setup_completed` | Frontend | First-run wizard finished |
| `first_chat_sent` | Backend | First-ever message — activation |
| `uninstall_started` | `uninstall.sh` (if run) | Churn signal |

### Usage events

| Event | Purpose |
|---|---|
| `chat_session_ended` | Aggregated per-session turn count, tokens, latency, tool count |
| `tool_first_used` | Which built-in tools are adopted |
| `model_changed` | How often users switch models (hashed model IDs) |
| `feature_used` | Which top-level features get traffic |
| `connector_auth_completed` | Which connectors are set up |
| `error_shown_to_user` | User-visible error class (not stack trace) |
| `feedback_submitted` | Rating presence and comment presence only |
| `settings_changed` | Allowlisted setting key |
| `usage_daily_summary` | Once-per-day aggregated counts |

The canonical list with every property name, enum, and type validator lives
in [`src/openjarvis/analytics/events.py`](../src/openjarvis/analytics/events.py).

## Safeguards

### Backend

Backend events use a property allowlist and value-level redaction:

- Chat content, prompts, outputs, tool arguments, stack traces — never sent.
- File paths matching `~/`, `$HOME`, `/Users/<name>`, `/home/<name>`, `file://`.
- Emails, IP addresses, MAC addresses, personal `.local` hostnames.
- API keys, OAuth tokens, JWTs, bearer tokens, password/secret assignments.
- Lists, dicts, sets and other composite values are dropped.
- Strings longer than 200 characters are dropped; declared short strings are
  further capped at 64 characters.

Two independent filters run for backend events:

1. [`src/openjarvis/analytics/redaction.py`](../src/openjarvis/analytics/redaction.py) — value-level PII patterns and length cap.
2. [`src/openjarvis/analytics/events.py`](../src/openjarvis/analytics/events.py) — event + property allowlist and type validation.

### Frontend

The frontend wrapper ([`frontend/src/lib/analytics.ts`](../frontend/src/lib/analytics.ts))
mirrors the same two layers before calling `posthog-js`:

- Event names are restricted to the Python registry.
- Per-event property names are allowlisted; unknown properties are dropped.
- String values pass the same PII regex set and 200-character cap, and must
  pass the declared type/enum/hash validator.
- Autocapture, pageviews, pageleave, session recording, and feature-flag
  `/decide` calls are disabled; person profiles are never created. The app
  version comes from `frontend/package.json` at build time.
- `posthog-js` can still add its own SDK/library metadata and the receiving
  server can observe the connection IP. Backend `disable_geoip=True` and
  frontend `ip: false` disable SDK IP geolocation, not network-level logging.

### Installer

Installer beacons use fixed fields (OS, arch, elapsed time, stage, exit code,
random installation ID) assembled in shell and are sent only when an operator
configured both endpoint and key and consent was given.

## Where the data goes

There is **no default endpoint**. When configured, events go to the PostHog
compatible endpoint in `[analytics] host` using the ingestion key in
`[analytics] key`. The operator who configures that endpoint is responsible
for its hosting, logging, access, and retention settings. An ingestion key is
write-only in PostHog, but it is still operator configuration and is not
committed to this repository.

| `enabled` | `host` | `key` | effect |
|---|---|---|---|
| false / unset | any | any | off |
| true | unset | any | fail closed — no key/ID, no sender |
| true | set | unset | fail closed — no key/ID, no sender |
| true | set | set | events can be sent to that configured project |

## Retention and deletion

- No retention period is enforced by the client. Configure retention on the
  receiving service; client code does not delete remote analytics events.
- Replacing the local installation ID changes the identifier used for future
  events. It does not delete previously collected events.
- Delete `~/.openjarvis/anon_id` to generate a fresh UUID next time analytics
  are enabled. Previously collected events remain on the receiving service
  until deleted there.

## Savings Leaderboard (separate from analytics)

The leaderboard is a separate, voluntary feature that publicly shares a
display name, contact email (not displayed), and savings totals through a
Supabase project. No Supabase URL or anon key is built into the frontend:
the leaderboard is disabled unless both `VITE_SUPABASE_URL` and
`VITE_SUPABASE_ANON_KEY` are explicitly set at build time.

- **Stop leaderboard updates** removes local sharing settings and stops
  future submissions from this app. It does not delete the existing entry.
- **Delete leaderboard entry** (desktop dashboard: **Delete Entry**) calls
  the configured Supabase `savings_entries` table with a `DELETE` filtered by
  the local `anon_id`. It only succeeds if the leaderboard project's RLS
  policy permits that anon-key delete; if the service rejects it, the UI
  reports the failure and the entry remains. There is no server-side
  delete endpoint in OpenJarvis itself.
- Analytics and leaderboard choices are independent: enabling or disabling
  one does not change the other.

## For researchers and contributors

- **Adding an event**: edit `src/openjarvis/analytics/events.py` and mirror it
  in `frontend/src/lib/analytics.ts`, then update this page.
- **Adding a PII pattern**: update both `redaction.py` and `analytics.ts`,
  and add tests on both sides.
- **Inspecting what your install sends**: run with `OPENJARVIS_LOG_LEVEL=DEBUG`
  and look for `Analytics` log lines.

## Related

- Local telemetry (FLOPs, energy, latency stored in `~/.openjarvis/telemetry.db`)
  is a separate subsystem in [`src/openjarvis/telemetry/`](../src/openjarvis/telemetry/).
  It never leaves the machine and is controlled by `[telemetry]` in
  `config.toml`.