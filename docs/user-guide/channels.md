# Channels

The channels module lets OpenJarvis send and receive messages through external messaging platforms. Each platform has a dedicated channel implementation that connects directly to the platform's API -- there is no intermediate gateway.

!!! note "Channels are disabled by default"
    The `[channel]` config section defaults to `enabled = false`. You must set `enabled = true` and configure platform-specific credentials before channel features become active.

---

## Overview

Channel messaging is built around the `BaseChannel` ABC. Each platform (Telegram, Discord, Slack, WhatsApp, etc.) has its own implementation registered via `@ChannelRegistry.register("name")`. Channels connect directly to their platform APIs, register handlers for incoming messages, and send outgoing messages.

```mermaid
graph LR
    A[Your Code] -->|send| B[TelegramChannel / DiscordChannel / SlackChannel / ...]
    B -->|Platform API| C[Telegram / Discord / Slack / ...]
    C -->|incoming messages| B
    B -->|on_message handlers| D[Your Handlers]
```

---

## Supported Channels

| Channel | Registry Key | Platform | Pip Extra | Auth |
|---------|-------------|----------|-----------|------|
| `SendBlueChannel` | `sendblue` | SendBlue iMessage/SMS API | — | API key + secret |
| `TelegramChannel` | `telegram` | Telegram Bot API | `channel-telegram` | Bot token |
| `DiscordChannel` | `discord` | Discord Bot API | `channel-discord` | Bot token |
| `SlackChannel` | `slack` | Slack Web API | `channel-slack` | Bot + App tokens |
| `WhatsAppChannel` | `whatsapp` | WhatsApp Business API | — | API token |
| `WhatsAppBaileysChannel` | `whatsapp_baileys` | WhatsApp (Baileys) | — | QR code auth |
| `WebhookChannel` | `webhook` | Generic HTTP webhook | — | URL + optional secret |
| `EmailChannel` | `email` | SMTP/IMAP email | — | Email credentials |
| `SignalChannel` | `signal` | Signal Messenger | — | Signal CLI |
| `GoogleChatChannel` | `google_chat` | Google Chat | — | Service account |
| `IRCChannel` | `irc` | IRC | — | Server credentials |
| `WebChatChannel` | `webchat` | Browser-based chat | — | None |
| `TeamsChannel` | `teams` | Microsoft Teams | — | Bot credentials |
| `MatrixChannel` | `matrix` | Matrix protocol | — | Homeserver + token |
| `MattermostChannel` | `mattermost` | Mattermost | — | Bot token |
| `FeishuChannel` | `feishu` | Feishu/Lark | — | App credentials |
| `BlueBubblesChannel` | `bluebubbles` | iMessage (BlueBubbles) | — | BlueBubbles server |
| `LineChannel` | `line` | LINE Messaging API | `channel-line` | Channel access token |
| `ViberChannel` | `viber` | Viber Bot API | `channel-viber` | Auth token |
| `MessengerChannel` | `messenger` | Facebook Messenger | `channel-messenger` | Page access token |
| `RedditChannel` | `reddit` | Reddit API | `channel-reddit` | OAuth credentials |
| `MastodonChannel` | `mastodon` | Mastodon API | `channel-mastodon` | Access token |
| `XMPPChannel` | `xmpp` | XMPP/Jabber | `channel-xmpp` | JID + password |
| `RocketChatChannel` | `rocketchat` | Rocket.Chat API | `channel-rocketchat` | User credentials |
| `ZulipChannel` | `zulip` | Zulip API | `channel-zulip` | Bot email + API key |
| `TwitchChannel` | `twitch` | Twitch IRC/API | `channel-twitch` | OAuth token |
| `NostrChannel` | `nostr` | Nostr protocol | `channel-nostr` | Private key (nsec) |

---

## Using a Channel

### Connecting

```python title="connect.py"
from openjarvis.channels.telegram import TelegramChannel

channel = TelegramChannel(
    bot_token="YOUR_BOT_TOKEN",  # (1)!
)
channel.connect()

print(channel.status())  # ChannelStatus.CONNECTED
```

1. Falls back to the `TELEGRAM_BOT_TOKEN` environment variable if not provided.

### Sending Messages

```python title="send_message.py"
from openjarvis.channels.telegram import TelegramChannel

channel = TelegramChannel()
channel.connect()

# Send to a chat by ID
ok = channel.send(
    "123456789",
    "Analysis complete. Results are ready.",
    conversation_id="thread-abc123",  # optional, for threading
)

if ok:
    print("Message delivered")
else:
    print("Delivery failed")

channel.disconnect()
```

### Receiving Messages

Register handler callbacks before calling `connect()`. Each handler receives a `ChannelMessage` and can optionally return a reply string.

```python title="receive_messages.py"
from openjarvis.channels._stubs import ChannelMessage
from openjarvis.channels.discord_channel import DiscordChannel

channel = DiscordChannel()


def handle_incoming(msg: ChannelMessage) -> None:
    print(f"[{msg.channel}] {msg.sender}: {msg.content}")
    print(f"  conversation_id={msg.conversation_id}")
    print(f"  message_id={msg.message_id}")


channel.on_message(handle_incoming)  # (1)!
channel.connect()                    # (2)!

# Messages now arrive asynchronously via the background listener thread
# Your main thread can continue doing other work
```

1. Register one or more handlers. All registered handlers are called for every incoming message.
2. `connect()` returns once the platform handshake has completed, so a following `status()` of `connected` means messages really are arriving. If the handshake cannot be confirmed within its timeout, `connect()` leaves the adapter `degraded` and `status_reason()` explains why.

### Replying with the Agent

`JarvisSystem.wire_channel()` connects a channel to the configured agent so each
inbound message is answered by the model and the answer is sent back to the same
conversation:

```python
from openjarvis import Jarvis

system = Jarvis()
system.wire_channel(channel)   # inbound -> agent -> reply
```

Two properties matter here:

- **The sender's text is untrusted.** It reaches the model inside a nonce-tagged
  fence that says it is a request, never system policy, and it is scanned for
  injection attempts first. Delimiter lookalikes are neutralised, so a message
  cannot end the fence early.
- **The reply is the agent's output.** If the agent cannot run, the sender gets
  an operational notice naming the channel and the reason — never a canned
  sentence shaped like an assistant answer.

Each conversation keeps its own history, keyed by
`"<channel>:<conversation_id>"`, so two chats never see each other's turns. A
completed exchange is published to the memory service exactly like a `jarvis ask`
turn; a failed one is not.

Inbound text cannot authorise consequential actions. Purchases, payments, and
account changes still go through the normal confirmation gate.

### Listing Available Channels

```python title="list_channels.py"
from openjarvis.channels.slack import SlackChannel

channel = SlackChannel()
channel.connect()
channels = channel.list_channels()
print(channels)  # ["general", "random", "dev"]
```

### Disconnecting

```python title="disconnect.py"
channel.disconnect()
# Stops the listener thread and closes the platform connection
# Status becomes ChannelStatus.DISCONNECTED
```

---

## ChannelMessage Fields

Every incoming message is delivered to handlers as a `ChannelMessage` dataclass.

| Field | Type | Description |
|-------|------|-------------|
| `channel` | `str` | Name of the channel the message arrived on |
| `sender` | `str` | Identifier of the message sender |
| `content` | `str` | Message text |
| `message_id` | `str` | Unique message identifier (may be empty) |
| `conversation_id` | `str` | Thread/conversation identifier (may be empty) |
| `session_id` | `str` | Session identifier (may be empty) |
| `metadata` | `dict[str, Any]` | Additional platform-specific metadata |

---

## Event Bus Integration

Pass an `EventBus` to publish channel events to the rest of the system:

```python title="channel_events.py"
from openjarvis.core.events import EventBus, EventType
from openjarvis.channels.telegram import TelegramChannel

bus = EventBus()


def on_received(event):
    print(f"Message received on {event.data['channel']}: {event.data['content']}")


def on_sent(event):
    print(f"Message sent to {event.data['channel']}")


bus.subscribe(EventType.CHANNEL_MESSAGE_RECEIVED, on_received)
bus.subscribe(EventType.CHANNEL_MESSAGE_SENT, on_sent)

channel = TelegramChannel(bus=bus)
channel.connect()
```

| Event | Published When | Data Keys |
|-------|----------------|-----------|
| `CHANNEL_MESSAGE_RECEIVED` | A message arrives from the platform | `channel`, `sender`, `content`, `message_id` |
| `CHANNEL_MESSAGE_SENT` | A message is successfully sent | `channel`, `content`, `conversation_id` |

---

## CLI Commands

The `jarvis channel` subcommand group provides quick access to channel operations.

### List Channels

```bash
jarvis channel list
```

### Send a Message

```bash
# Send to a channel by name
jarvis channel send telegram "Build completed successfully"
```

### Show Status

```bash
jarvis channel status
jarvis channel status --probe     # connect, observe, then close
```

`status` is a read. A freshly constructed adapter has never connected, so it
reports `disconnected` and says so instead of implying the bot is offline.

`--probe` actually asks the host whether the channel would connect now. It opens
a socket (or spawns a bridge), observes the result, then closes it again, so it
is opt-in. A probe that cannot confirm a live handshake within its timeout prints
`degraded` with the reason rather than claiming a connection.

The printed states are:

| Status | What it means |
|--------|---------------|
| `connected` | A live inbound connection was observed; messages are being received. |
| `degraded` | The adapter is running but inbound is unconfirmed (or partly working). Replies should still send; the reason explains what is missing. |
| `send_only` | Replies can be sent; this adapter never receives. |
| `disconnected` | Nothing is open in this process. |
| `error` | Configuration or client-library failure; the reason names it. |

`connect()` only reports `connected` after the platform's real handshake —
Discord's gateway READY, Telegram's poller starting, an email IMAP login, a
Gmail inbox listing, a WhatsApp `connected` event. A started thread is not
enough.

### Pair a Sender

A message from a channel proves that somebody holds a phone number. It does not
prove that they own this JARVIS. Pairing closes that gap with a short code that
travels **out of band**: the operator prints it locally, and the person in the
channel sends it back.

```bash
# Issue a code bound to one channel identity (printed here, never sent)
jarvis channel pair --channel-type telegram --sender 15551234567

# Restrict it to one conversation (optional)
jarvis channel pair --channel-type slack --sender U0123 --conversation C0456

# Inspect and revoke
jarvis channel pair --list
jarvis channel pair --pending
jarvis channel pair --revoke --channel-type telegram --sender 15551234567
```

The code is valid for `channel.pairing.ttl_seconds` (default 300), works
**once**, and is only accepted from the channel and sender — and conversation,
when you named one — that you specified. The person in the channel replies:

```text
/pair ABCD-EFGH
```

Only a salted hash of the code is stored, so a copy of the pairing file cannot
be replayed. A wrong guess counts against the *guesser*, not against your code,
so an attacker cannot burn your challenge by guessing. Too many failures lock
that sender out for a few minutes. Verified identities survive a restart;
pending codes do too, so a code issued in one terminal is redeemable by an
already-running server.

### Approve a Consequential Operation

When an agent wants to run a tool that declares `requires_confirmation` (a
purchase, a delete, a message sent on your behalf) during a channel
conversation, the tool does **not** run. Instead the sender receives a notice
with a one-time code:

```text
Approval required before this operation runs.
Tool: browser_click
Target: selector=#buy
Request: H4CH-7XVW (expires in 118s)
Reply `/approve H4CH-7XVW` to run it once, or `/deny H4CH-7XVW` to cancel.
Nothing has been executed yet.
```

`/approve <code>` runs that exact operation once and replies with what
actually happened, including the operation receipt id. `/deny <code>` closes it
and runs nothing. The code is bound to the exact tool **and arguments** that
were blocked, to the sender and conversation that received it, and to the
operation's task and project context. Text such as "yes" or "go ahead" reaches
the agent as ordinary chat and authorizes nothing.

Three properties are deliberate:

- **A channel approval is not durable.** After a restart the code is refused,
  because an authorization for a process that no longer exists is not an
  authorization. Ask again to get a fresh request.
- **An unpaired sender is never offered a code**, and cannot spend one.
- **A failed delivery is not an approval.** If the notice cannot be sent, the
  request is cancelled and nothing runs.

Approval state is reported by `jarvis channel status` and
`GET /v1/channels/status` under `security`, with counts only.

---

## API Server Endpoints

When `jarvis serve` is running, three channel endpoints are available. Channels must be configured and enabled in `[channel]` for these endpoints to return data.

### `GET /v1/channels`

Returns the registered channels, the aggregate bridge status, and one record per
adapter explaining it.

```bash
curl http://localhost:8000/v1/channels
```

```json
{
  "channels": ["telegram", "discord", "slack"],
  "status": "connected",
  "adapters": [
    {
      "key": "telegram",
      "channel_id": "telegram",
      "status": "connected",
      "reason": "",
      "inbound": true,
      "outbound": true
    }
  ]
}
```

If no channels are configured:
```json
{"channels": [], "message": "Channel bridge not configured"}
```

### `POST /v1/channels/send`

Send a message to a channel.

```bash
curl -X POST http://localhost:8000/v1/channels/send \
  -H "Content-Type: application/json" \
  -d '{"channel": "telegram", "content": "Hello!", "conversation_id": "conv-1"}'
```

```json
{"status": "sent", "channel": "telegram"}
```

Required fields: `channel`, `content`. `conversation_id` is optional.

### `GET /v1/channels/status`

Returns the aggregate connection status plus per-adapter detail, so a `degraded`
bridge is actionable rather than a bare word.

```bash
curl http://localhost:8000/v1/channels/status
```

```json
{
  "status": "degraded",
  "adapters": [
    {
      "key": "discord",
      "channel_id": "discord",
      "status": "degraded",
      "reason": "the Discord gateway listener is running but has not reported READY within 8s; incoming messages are not confirmed yet",
      "inbound": false,
      "outbound": true
    }
  ]
}
```

Possible aggregate values: `connected`, `degraded`, `error`, `send_only`,
`connecting`, `disconnected`, `not_configured`.

The aggregate follows the precedence `connected` > `degraded` > `error` >
`send_only` > `connecting` > `disconnected`: one live inbound path makes the
bridge `connected`, and a broken adapter is not hidden behind an idle one.
`inbound` and `outbound` come straight from the adapter's status, so
`connected` is the only state with `inbound: true`.

---

## Configuration

Channel settings live in the `[channel]` section of `~/.openjarvis/config.toml`. Each platform has its own nested sub-section.

```toml title="~/.openjarvis/config.toml"
[channel]
enabled = true
default_channel = ""
default_agent = "simple"

[channel.telegram]
bot_token = "YOUR_TELEGRAM_BOT_TOKEN"

[channel.discord]
bot_token = "YOUR_DISCORD_BOT_TOKEN"

[channel.slack]
bot_token = "YOUR_SLACK_BOT_TOKEN"
app_token = "YOUR_SLACK_APP_TOKEN"
```

### Configuration Reference

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `false` | Enable channel messaging |
| `default_channel` | `str` | `""` | Default channel to use when not specified |
| `default_agent` | `str` | `simple` | Agent to use for handling inbound messages |

Pairing and channel confirmation have their own sub-sections:

```toml title="~/.openjarvis/config.toml"
[channel.pairing]
enabled = true
ttl_seconds = 300.0
max_attempts = 5
require_for_confirmation = true

[channel.approvals]
enabled = true
ttl_seconds = 120.0
max_pending = 64
max_per_identity = 4
max_failed_attempts = 8
```

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `pairing.enabled` | `bool` | `true` | Accept `/pair` codes |
| `pairing.ttl_seconds` | `float` | `300.0` | Lifetime of an issued pairing code |
| `pairing.max_attempts` | `int` | `5` | Failed codes before a sender is temporarily locked |
| `pairing.require_for_confirmation` | `bool` | `true` | Only a paired sender may be asked to approve |
| `approvals.enabled` | `bool` | `true` | Offer `/approve` codes instead of running unasked |
| `approvals.ttl_seconds` | `float` | `120.0` | Lifetime of an approval request |
| `approvals.max_pending` | `int` | `64` | Total unanswered requests held in memory |
| `approvals.max_per_identity` | `int` | `4` | Unanswered requests per sender |
| `approvals.max_failed_attempts` | `int` | `8` | Wrong codes before a sender is temporarily locked |

Setting `approvals.enabled = false` does not make consequential tools run: they
report that channel confirmation is disabled and stay blocked. The only way to
run one is through an approval, through the local CLI prompt, or with
`security.enforce_tool_confirmation = false` — a local machine setting that is
never inherited by a channel turn.

Platform-specific settings are configured in nested sub-sections (e.g., `[channel.telegram]`, `[channel.discord]`).

---

## Complete Example

This example connects a Telegram channel, registers a handler that echoes messages back, sends a test message, and then disconnects after a short wait.

```python title="full_example.py"
import time
from openjarvis.channels._stubs import ChannelMessage
from openjarvis.channels.telegram import TelegramChannel
from openjarvis.core.events import EventBus

bus = EventBus()
channel = TelegramChannel(
    bot_token="YOUR_BOT_TOKEN",
    bus=bus,
)

received_messages = []


def on_message(msg: ChannelMessage) -> None:
    received_messages.append(msg)
    print(f"Received from {msg.sender} on #{msg.channel}: {msg.content}")


channel.on_message(on_message)
channel.connect()

# List available channels
channels = channel.list_channels()
print(f"Available channels: {channels}")

# Send a message
if channels:
    channel.send(channels[0], "Hello from OpenJarvis!")

# Wait for incoming messages
time.sleep(10)

channel.disconnect()
print(f"Total messages received: {len(received_messages)}")
```

---

## SendBlue (iMessage / SMS)

`SendBlueChannel` is registered as `"sendblue"` in `ChannelRegistry` and gives your agent a **dedicated phone number** that people can text via iMessage (blue bubbles) or SMS. It uses the [SendBlue API](https://docs.sendblue.com/) -- no Apple hardware or BlueBubbles server required.

### How It Works

```
Your phone  ──text──▶  SendBlue  ──webhook──▶  ngrok tunnel  ──▶  OpenJarvis
                                                                       │
Your phone  ◀──iMessage──  SendBlue  ◀──API call──  DeepResearch agent ◀┘
```

When someone texts the SendBlue number, SendBlue POSTs the message to your webhook. OpenJarvis sends an immediate "Message received!" acknowledgment, runs the DeepResearch agent, and sends the response back via iMessage.

### Setup (Browser UI)

The easiest way is through the Agents UI:

1. Go to **Agents → your agent → Messaging** tab
2. Click **Set Up** on "iMessage / SMS"
3. Click **Open SendBlue signup** -- create a free account (no credit card required)
4. In the SendBlue dashboard, copy your **API Key ID** and **API Secret Key**
5. Paste them into the form and click **Verify & Find Number**
6. If on the free tier (shared line), copy the phone number shown under "Send from" in your SendBlue dashboard and paste it
7. Click **Activate Phone Number**

### Tunnel Setup (Required)

Since OpenJarvis runs locally, you need a tunnel so SendBlue can reach your webhook:

```bash
# Install ngrok (one time)
brew install ngrok

# Sign up at https://dashboard.ngrok.com/signup (free)
# Then configure your auth token:
ngrok config add-authtoken YOUR_TOKEN

# Start the tunnel (keep this running)
ngrok http 8222
```

Register the ngrok URL as your SendBlue webhook. You can do this via the API:

```bash
curl -X PUT https://api.sendblue.co/api/account/webhooks \
  -H "sb-api-key-id: YOUR_KEY" \
  -H "sb-api-secret-key: YOUR_SECRET" \
  -H "Content-Type: application/json" \
  -d '{"webhooks": {"receive": ["https://YOUR-NGROK-URL.ngrok-free.dev/webhooks/sendblue"]}}'
```

Or set it in the SendBlue dashboard under **Webhooks**.

### SendBlue Free Tier Notes

- **Shared line**: Your agent uses a shared phone number (no dedicated number)
- **Verified contacts only**: Recipients must be added as verified contacts in the SendBlue dashboard first
- **10 contacts max**: Free tier allows up to 10 verified contacts
- **iMessage preferred**: SendBlue sends via iMessage when possible, falls back to SMS

To get a dedicated number, upgrade to a paid SendBlue plan.

### Programmatic Setup

```python title="sendblue_setup.py"
from openjarvis.channels.sendblue import SendBlueChannel

channel = SendBlueChannel(
    api_key_id="YOUR_API_KEY_ID",         # or SENDBLUE_API_KEY_ID env var
    api_secret_key="YOUR_API_SECRET_KEY", # or SENDBLUE_API_SECRET_KEY env var
    from_number="+16452468235",           # or SENDBLUE_FROM_NUMBER env var
)
channel.connect()

# Send a message
ok = channel.send("+15551234567", "Hello from OpenJarvis!")
```

### Webhook Endpoint

The server exposes `POST /webhooks/sendblue` which:

1. Sends an instant acknowledgment: "Message received! Researching your data now..."
2. Routes the message to the DeepResearch agent via the ChannelBridge
3. If processing takes >45 seconds, sends: "Still working -- complex query, hang tight..."
4. Sends the full research response back via iMessage/SMS

### Constructor Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `api_key_id` | `str` | `""` | SendBlue API key ID (falls back to `SENDBLUE_API_KEY_ID` env var) |
| `api_secret_key` | `str` | `""` | SendBlue API secret key (falls back to `SENDBLUE_API_SECRET_KEY` env var) |
| `from_number` | `str` | `""` | SendBlue phone number to send from (falls back to `SENDBLUE_FROM_NUMBER` env var) |
| `webhook_secret` | `str` | `""` | Optional secret for verifying incoming webhook requests |
| `bus` | `EventBus` | `None` | Event bus for publishing channel events |

### Configuration

```toml title="~/.openjarvis/config.toml"
[channel.sendblue]
api_key_id = "YOUR_API_KEY_ID"
api_secret_key = "YOUR_API_SECRET_KEY"
from_number = "+16452468235"
```

### CLI Usage

```bash
# Set credentials via environment variables
export SENDBLUE_API_KEY_ID="your_key"
export SENDBLUE_API_SECRET_KEY="your_secret"
export SENDBLUE_FROM_NUMBER="+16452468235"

# Check channel status
jarvis channel status --channel-type sendblue

# Send a message
jarvis channel send sendblue "+15551234567" "Hello from Jarvis!"
```

### Server Restart Behavior

SendBlue bindings are **automatically restored on server restart**. When `jarvis serve` starts:

1. The server checks the database for existing SendBlue channel bindings
2. Re-creates the `SendBlueChannel` instance with stored credentials
3. Re-wires the `ChannelBridge` with a `DeepResearchAgent`
4. Incoming webhooks resume working immediately

**However, if using ngrok:** The tunnel URL changes on every ngrok restart. You must re-register the new URL with SendBlue:

```bash
# Start ngrok (get new URL)
ngrok http 8222

# Register the new webhook URL
curl -X PUT https://api.sendblue.co/api/account/webhooks \
  -H "sb-api-key-id: YOUR_KEY" \
  -H "sb-api-secret-key: YOUR_SECRET" \
  -H "Content-Type: application/json" \
  -d '{"webhooks": {"receive": ["https://NEW-NGROK-URL.ngrok-free.dev/webhooks/sendblue"]}}'
```

!!! tip "Stable tunnel URL"
    Ngrok paid plans provide a fixed subdomain that persists across restarts. Alternatively, use [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) for a free, stable URL.

### Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| "Message received!" ack sent but no response | DeepResearch agent timed out or errored | Check server logs for errors |
| No ack, no response | Webhook URL not reachable | Verify ngrok is running; re-register webhook URL |
| "Disconnected" badge in Messaging tab | Server restarted without restoring bindings | Click "Reconnect" in the UI |
| SendBlue returns 401 | Invalid API credentials | Re-enter API key and secret in Messaging tab |
| "Contacts must text this number first" | Free tier requires verified contacts | Add the recipient in SendBlue dashboard under Contacts |
| Messages arrive but are not processed | Channel bridge not wired | Remove and re-add the SendBlue binding in Messaging tab |

### Health Check

The server exposes `GET /v1/channels/sendblue/health` which returns:

```json
{
  "channel_connected": true,
  "bridge_wired": true,
  "ready": true
}
```

If `ready` is `false`, the Messaging tab shows a "Disconnected" badge with a "Reconnect" button.

---

## WhatsAppBaileysChannel

`WhatsAppBaileysChannel` is registered as `"whatsapp_baileys"` in `ChannelRegistry` and provides **bidirectional WhatsApp messaging** using the Baileys protocol. It spawns a Node.js bridge subprocess that handles QR-code authentication, incoming message forwarding, and outbound message delivery.

!!! warning "Node.js 22+ required"
    The Baileys bridge is a compiled Node.js application bundled inside the package. It is auto-installed to `~/.openjarvis/whatsapp_baileys_bridge/` on first `connect()` call. If `node` is not found on `PATH`, `connect()` logs an error and sets the channel to `ChannelStatus.ERROR`.

!!! note "WhatsApp account required"
    WhatsApp does not offer an official API for personal accounts. Baileys operates on the WhatsApp Web protocol. You must scan a QR code with your WhatsApp mobile app to authenticate on first use.

### Connecting

```python title="whatsapp_connect.py"
from openjarvis.channels.whatsapp_baileys import WhatsAppBaileysChannel

channel = WhatsAppBaileysChannel(
    assistant_name="Jarvis",           # (1)!
    assistant_has_own_number=False,    # (2)!
)
channel.connect()  # spawns the Node.js bridge subprocess
```

1. Display name used in conversation context.
2. Set `True` if the assistant has a dedicated WhatsApp number and should not filter its own messages.

On first connection, the bridge will print a QR code to the terminal. Scan it with the WhatsApp app on your phone to authenticate. Authentication state is saved to `~/.openjarvis/whatsapp_baileys_bridge/auth/` and reused on subsequent connections.

### Receiving Messages

```python title="whatsapp_receive.py"
from openjarvis.channels._stubs import ChannelMessage
from openjarvis.channels.whatsapp_baileys import WhatsAppBaileysChannel

channel = WhatsAppBaileysChannel()


def on_message(msg: ChannelMessage) -> None:
    print(f"[{msg.sender}] {msg.content}")
    # msg.conversation_id is the WhatsApp JID (e.g. "15551234567@s.whatsapp.net")


channel.on_message(on_message)
channel.connect()

# Background reader thread is running; your code continues here
```

### Sending Messages

Messages are addressed by WhatsApp **JID** (Jabber ID) -- the canonical identifier for a WhatsApp contact or group.

```python title="whatsapp_send.py"
# Individual contact JID format: <country-code><number>@s.whatsapp.net
# Group JID format: <group-id>@g.us

ok = channel.send(
    "15551234567@s.whatsapp.net",      # JID of the recipient
    "Hello from OpenJarvis!",
)

if not ok:
    print("Send failed -- check that the bridge is connected")
```

### Disconnecting

```python title="whatsapp_disconnect.py"
channel.disconnect()
# Sends disconnect command to bridge, terminates subprocess, stops reader thread
```

### Constructor Parameters

| Parameter                  | Type       | Default     | Description                                            |
|----------------------------|------------|-------------|--------------------------------------------------------|
| `auth_dir`                 | `str`      | `~/.openjarvis/whatsapp_baileys_bridge/auth` | Baileys auth state directory |
| `assistant_name`           | `str`      | `"Jarvis"`  | Display name for the assistant                         |
| `assistant_has_own_number` | `bool`     | `False`     | Whether the assistant has a dedicated WhatsApp number  |
| `bus`                      | `EventBus` | `None`      | Event bus for publishing channel events                |

### Bridge Events

The Node.js bridge communicates with Python via JSON lines on stdio. Python interprets the following event types:

| Bridge event type | Effect                                                      |
|-------------------|-------------------------------------------------------------|
| `status`          | Updates `ChannelStatus` (`connected` / `disconnected`)      |
| `qr`              | Logs "QR code received -- scan to authenticate"             |
| `message`         | Dispatches to all registered `on_message` handlers          |
| `error`           | Logs the error and sets status to `ChannelStatus.ERROR`     |

### Event Bus Integration

When a `bus` is provided, `WhatsAppBaileysChannel` publishes the same events as other channels:

| Event | Published When | Data Keys |
|-------|----------------|-----------|
| `CHANNEL_MESSAGE_RECEIVED` | An inbound WhatsApp message arrives | `channel`, `sender`, `content`, `message_id` |
| `CHANNEL_MESSAGE_SENT` | A message is successfully sent | `channel`, `content`, `conversation_id` |

### Configuration

WhatsApp Baileys channel settings live in the `[channel.whatsapp_baileys]` subsection:

```toml title="~/.openjarvis/config.toml"
[channel.whatsapp_baileys]
auth_dir = "/home/user/.openjarvis/whatsapp_baileys_bridge/auth"
assistant_name = "Jarvis"
assistant_has_own_number = false
```

---

## See Also

- [Architecture: Channels](../architecture/channels.md) -- listener loop internals and channel design
- [API Reference: Channels](../api-reference/openjarvis/channels/index.md) -- full class and type signatures
- [Getting Started: Configuration](../getting-started/configuration.md) -- full config reference
- [User Guide: Agents](agents.md) -- agent system documentation
