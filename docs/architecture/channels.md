# Channels Architecture

The channels module provides a transport-agnostic messaging layer for receiving and sending messages through external platforms. The design follows the same registry-plus-ABC pattern used throughout OpenJarvis: a `BaseChannel` interface defines the contract, and concrete implementations for each platform (Telegram, Discord, Slack, WhatsApp, etc.) are registered for runtime discovery.

---

## Design Principles

- **Transport-agnostic ABC.** `BaseChannel` defines six abstract methods covering the full lifecycle: connect, disconnect, send, status, list channels, and message handler registration.
- **Direct platform integration.** Each channel connects directly to its platform API -- there is no intermediate gateway.
- **Background listener thread.** Incoming messages are delivered via a daemon thread, not an event loop, so channels work from synchronous code without requiring async infrastructure.
- **Registry-driven discovery.** All channel implementations self-register via `@ChannelRegistry.register("name")` and are discoverable at runtime.

---

## BaseChannel ABC

```mermaid
classDiagram
    class BaseChannel {
        <<abstract>>
        +channel_id str
        +connect() None
        +disconnect() None
        +send(channel, content, conversation_id, metadata) bool
        +status() ChannelStatus
        +list_channels() list~str~
        +on_message(handler) None
    }
    class TelegramChannel {
        -_token str
        -_handlers list
        -_listener_thread Thread
        -_stop_event Event
        +connect() None
        +disconnect() None
        +send(...) bool
        +status() ChannelStatus
        +list_channels() list~str~
        +on_message(handler) None
    }
    class DiscordChannel {
        -_token str
        -_handlers list
        -_listener_thread Thread
        -_stop_event Event
    }
    class SlackChannel {
        -_bot_token str
        -_app_token str
        -_handlers list
    }
    BaseChannel <|-- TelegramChannel
    BaseChannel <|-- DiscordChannel
    BaseChannel <|-- SlackChannel
```

All `BaseChannel` subclasses must be registered via `@ChannelRegistry.register("name")` to be discoverable at runtime. For example, `TelegramChannel` is registered as `"telegram"`, `DiscordChannel` as `"discord"`, etc.

---

## Channel Lifecycle

The connection lifecycle is split in two: "the adapter started" and "a live
inbound path exists". Only the second is `CONNECTED`, because only the second
means a message someone sends will actually arrive.

Exactly one event proves a live inbound path, and it differs per platform:
Discord's gateway `on_ready`, `start_polling()` returning for Telegram, a
completed IMAP login for email, the first successful inbox listing for Gmail,
the first 2xx mentions response for Twitter, and a `connected` status from the
Baileys bridge for WhatsApp. Adapters set a `threading.Event` from that
callback; `connect()` waits on it with a bounded timeout, outside the lifecycle
lock so `disconnect()` is never blocked. When the timeout expires the adapter is
`DEGRADED` with a reason, not `CONNECTED`.

```mermaid
stateDiagram-v2
    [*] --> DISCONNECTED: __init__

    DISCONNECTED --> CONNECTING: connect() called
    CONNECTING --> CONNECTED: real handshake observed\n(gateway READY, poller started, IMAP login, ...)
    CONNECTING --> DEGRADED: listener running but handshake\nunconfirmed within the timeout
    CONNECTING --> SEND_ONLY: inbound impossible\n(SDK missing, no IMAP host)
    CONNECTING --> ERROR: configuration/library failure

    CONNECTED --> DEGRADED: gateway reported disconnected\n(bridge still reconnecting)
    CONNECTED --> DISCONNECTED: disconnect() called
    DEGRADED --> DISCONNECTED: listener thread exited
    DISCONNECTED --> CONNECTING: reconnect attempt
    ERROR --> DISCONNECTED: disconnect() called
```

`ChannelStatus` has six members, and only one of them claims reception:

| Status | Meaning | `can_receive` | `can_send` |
|--------|---------|---------------|-----------|
| `CONNECTED` | A live inbound handshake was observed and message delivery is active. | yes | yes |
| `DEGRADED` | Running, but the inbound path is unconfirmed or only partly working. `status_reason()` says why. | no | yes |
| `SEND_ONLY` | Outbound works; inbound is impossible by design or configuration (no IMAP host, SDK not installed, outbound-only webhook). | no | yes |
| `DISCONNECTED` | Nothing is open: never connected, or deliberately stopped. | no | no |
| `CONNECTING` | Transitional only. A finished `probe()` never returns it. | no | no |
| `ERROR` | Configuration or client-library failure. `status_reason()` says why. | no | no |

Never report `CONNECTED` because credentials are configured or a thread was
started. Both are true of an adapter that receives nothing, and that was the
defect this contract exists to prevent. A listener thread exiting without a
stop request moves the adapter to `DISCONNECTED` with the reason, because a dead
listener that still claims `CONNECTED` loses messages silently.

### Probing a channel

`status()` is a pure read, so a freshly constructed adapter is `DISCONNECTED`
even when the host is perfectly capable of connecting. `probe()` answers "would
this connect right now?" by connecting, observing, then disconnecting. It is
opt-in because it opens a socket or spawns a bridge.

Because `probe()` closes the connection, the observed state is kept in
`last_probe()`. A probe that is still `CONNECTING` at the timeout is reported as
`DEGRADED` with an explicit reason: `CONNECTING` would leave the caller guessing
and `CONNECTED` would be a claim nothing verified.

### Aggregating several adapters

`ChannelBridge` fronts every adapter a process has open, and both `status()` and
`status_detail()` are the single source of truth for the CLI and the HTTP
endpoints. Precedence is `CONNECTED` > `DEGRADED` > `ERROR` > `SEND_ONLY` >
`CONNECTING` > `DISCONNECTED`: `CONNECTED` wins because one live inbound path is
what the bridge is for, and `DEGRADED` outranks `SEND_ONLY` because a running
adapter with an unconfirmed path is closer to working than one that can never
receive. `ERROR` outranks `DISCONNECTED` so a broken adapter is not hidden behind
an idle one.

---

## Listener Loop Pattern

Most channel implementations use a background daemon thread for receiving messages. The pattern is consistent across channels:

1. The listener thread is started in `connect()`.
2. It polls or listens for messages from the platform API.
3. Incoming messages are parsed into `ChannelMessage` dataclass instances.
4. All registered handlers are called sequentially.
5. If an `EventBus` is provided, a `CHANNEL_MESSAGE_RECEIVED` event is published.
6. On disconnect or error, the thread handles reconnection or exits cleanly.

Handler exceptions are caught individually so that a failing handler does not prevent subsequent handlers from running:

```python
for handler in self._handlers:
    try:
        handler(msg)
    except Exception:
        logger.exception("Channel handler error")
```

---

## Event Flow

Channel events are published to the `EventBus` using two event types:

| Event | Published By | When | Payload |
|-------|-------------|------|---------|
| `CHANNEL_MESSAGE_RECEIVED` | Listener loop | Message received from platform | `channel`, `sender`, `content`, `message_id` |
| `CHANNEL_MESSAGE_SENT` | `send()` | Message successfully delivered | `channel`, `content`, `conversation_id` |

These events allow other modules to react to channel activity without depending on the channel implementation directly. For example, a logging subscriber can record all sent and received messages, or an agent can be wired to respond to incoming channel messages by subscribing to `CHANNEL_MESSAGE_RECEIVED`.

```mermaid
flowchart TB
    A[TelegramChannel / DiscordChannel / ...] -->|CHANNEL_MESSAGE_RECEIVED| B[EventBus]
    A -->|CHANNEL_MESSAGE_SENT| B
    B --> C[TelemetryStore\nor other subscriber]
    B --> D[Custom handler\nvia bus.subscribe]
```

---

## Handler Registration

Multiple handlers can be registered. They are stored in a list and called sequentially within the listener thread. Returning a value from a handler has no effect on message routing -- the return type `Optional[str]` is reserved for future use (for example, auto-reply routing).

```python
# ChannelHandler type alias
ChannelHandler = Callable[[ChannelMessage], Optional[str]]
```

---

## Inbound Turns

Every inbound message reaches a model through one shared module,
`openjarvis.channels.turn`, whether it arrives on an adapter's `on_message`
callback (`JarvisSystem.wire_channel`) or through a webhook
(`ChannelBridge.handle_incoming`). The two paths doing this differently is how
the webhook path once returned canned text while the adapter path used the real
agent.

One turn does five things:

1. **Fence the text as untrusted.** Sender text is wrapped in nonce-tagged
   delimiters with an instruction that it is a request, never system policy.
   Delimiter lookalikes in the body are neutralised, so a sender cannot close the
   fence early even if they guess its shape.
2. **Scan for injection.** Findings are logged by pattern name only — never the
   matched text, which may contain a credential — and never silently drop the
   message. The fence has already denied the content any authority.
3. **Bind an operation context.** Every tool call made while answering joins one
   task id, so channel work produces the same execution receipts as `jarvis ask`.
4. **Run the real agent.** No canned conversational fallback is ever substituted
   for an answer.
5. **Publish the completed exchange** so the memory service can extract facts.
   Operational failures are not exchanges and are not published as facts.

When the agent cannot run, the sender gets `channel_failure_reply()`: an
operational notice naming the channel and the reason, stating that no answer was
produced. It never impersonates an assistant reply.

Inbound text cannot authorise consequential actions. Purchases, payments, and
account changes require explicit human confirmation through the normal
confirmation gate, and message text alone never satisfies it.

### Duplicate suppression

Providers retry webhooks, and some re-deliver messages on their own schedule.
Both inbound paths keep a bounded, time-expiring memory of recent deliveries
(`openjarvis.channels.inbound.InboundDeduplicator`). The key includes the
channel, conversation, sender, provider message id **and** a digest of the body
(`inbound_key()`): a retry is identical in all five and is dropped, while a
genuinely different message that happens to reuse an id is still processed. A
message with no provider id is never deduplicated by content, because "ok" twice
is a legitimate thing for a person to send.

### Pairing and channel confirmation

A channel message cannot grant authority to the sender. Two narrow commands are
handled *before* chat routing, in `handle_security_command()`, so both inbound
paths cannot disagree about them:

| Command | Effect |
|---------|--------|
| `/pair <code>` | Consumes a short-lived, single-use code issued locally by `jarvis channel pair`. Bound to channel, sender and (optionally) conversation. |
| `/approve <code>` | Redeems one pending approval and runs its exact captured tool call once. |
| `/deny <code>` | Closes the request and runs nothing. |

Everything else — including "yes" and "approve it" — falls through to the agent
as ordinary text, where it authorizes nothing.

The confirmation architecture is not duplicated. `ConfirmationBroker` still
issues the one `ConfirmationRecord` per blocked call, bound to a digest of the
tool name and its arguments:

```mermaid
sequenceDiagram
    participant S as Sender
    participant E as ToolExecutor gate
    participant A as ChannelConfirmationHandler
    participant B as ChannelApprovalBroker
    S->>E: agent asks for a consequential tool
    E->>E: broker.request() — pending record, bound digest
    E->>A: handle_confirmation(ConfirmationRequest)
    A->>A: sender paired?
    A->>B: request() — capture call + mint code
    A->>S: notice with one-time code
    A-->>E: CONFIRMATION_DEFERRED
    E-->>S: blocked receipt, "nothing executed"
    S->>B: /approve CODE
    B->>B: verify binding, mark used (single-use)
    B->>E: ToolExecutor(preapproved=record).execute()
    E->>E: broker.consume() — still a gate check
    E-->>S: execution evidence + operation receipt
```

The gate's `handle_confirmation(context)` hook and the
`CONFIRMATION_DEFERRED` answer are what let a channel carry the question outside
the turn: the record stays pending, nothing runs, and only the approval layer can
later redeem it. Deferred execution re-enters the executor with
`enforce_confirmation=True` and redeems through `broker.consume()`, so a second
reply, an expired record, or mutated arguments are refused rather than re-run.

The approval layer is process-local and deliberately not persisted: an
authorization that survives a restart is an authorization for a process that no
longer exists. After a restart the code is unknown and refused, which the sender
sees and can recover from by asking again. Pairing *is* persisted — hashed — so a
verified identity outlives the process.

---

## Threading Model

Channel implementations use Python's `threading` module rather than asyncio. This is a deliberate choice: OpenJarvis's core inference path is synchronous, and daemon threads are simpler to compose with synchronous code than coroutines.

| Component | Thread | Notes |
|-----------|--------|-------|
| `connect()`, `send()`, `disconnect()` | Caller thread | All public methods are thread-safe |
| Listener loop | Background daemon thread | Started in `connect()`, joined in `disconnect()` |
| Handler callbacks | Background daemon thread | Called from listener thread -- use thread-safe data structures |

!!! warning "Handler thread safety"
    Handler callbacks run on the listener thread, not the thread that called `connect()`. If your handler modifies shared state, protect it with a lock or use thread-safe data structures such as `queue.Queue`.

---

## Adding a New Channel Backend

To add a new channel backend:

1. Create a new file in `src/openjarvis/channels/`.
2. Subclass `BaseChannel` and implement all six abstract methods.
3. Set `channel_id` as a class attribute.
4. Decorate with `@ChannelRegistry.register("name")`.
5. Add the module name to `_CHANNEL_MODULES` in `channels/__init__.py`.

```python
from openjarvis.channels._stubs import BaseChannel, ChannelMessage, ChannelStatus
from openjarvis.core.registry import ChannelRegistry

@ChannelRegistry.register("my_platform")
class MyPlatformChannel(BaseChannel):
    channel_id = "my_platform"

    def connect(self) -> None: ...
    def disconnect(self) -> None: ...
    def send(self, channel, content, *, conversation_id="", metadata=None) -> bool: ...
    def status(self) -> ChannelStatus: ...
    def list_channels(self) -> list[str]: ...
    def on_message(self, handler) -> None: ...
```

After registration, the backend is discoverable via `ChannelRegistry.get("my_platform")`.

---

## One Construction Path: `build_channel_bridge`

A `ChannelBridge` is only useful when every service it needs is attached. Before
this contract, three separate call sites built one — the CLI server entry point,
the HTTP app, and the agent-manager routes — and each assembled a slightly
different set of collaborators. The divergence was invisible until a message
arrived over a path whose bridge was missing the approval broker: the turn failed
at the first consequential tool with *"no confirmation callback is available"*,
regardless of what the user had approved.

`server/bridge_factory.py` is now the only place a bridge is built:

```python
from openjarvis.server.bridge_factory import build_channel_bridge

bridge = build_channel_bridge(
    channels=channels,            # the adapter instances to front
    bus=bus,
    config=config,
    system=system,                # the live agent/pairing/approval runtime
    agent_manager=agent_manager,
)
```

Every caller passes the same `system`, which is the source of the pairing store,
the approval broker, and the memory service. The startup restore path for
persisted SendBlue bindings goes through the same factory, so a binding
redeemed before a restart is re-attached with the runtime the process actually
has — not a bare bridge with no approval channel.

`create_app()` accepts `system=` and stores it as `app.state.system`, so a
bridge built after startup (for example, when a binding is created from the
Messaging tab) can attach the real runtime instead of `None`.

Regression coverage is structural as well as behavioural
(`tests/server/test_bridge_factory.py`): it asserts each path wires the same
services, that the persisted pairing is hashed rather than stored in clear, and
that approvals remain unpersisted.

---

## See Also

- [User Guide: Channels](../user-guide/channels.md) -- how to use channels in practice
- [API Reference: Channels](../api-reference/openjarvis/channels/index.md) -- complete class and type signatures
- [Architecture: Overview](overview.md) -- where channels fit in the overall system
- [Architecture: Design Principles](design-principles.md) -- registry pattern and ABC conventions
