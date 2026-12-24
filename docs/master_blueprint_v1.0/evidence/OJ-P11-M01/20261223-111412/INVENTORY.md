# OJ-P11-M01 — Channels / Connectors / MCP / Skills Inventory

**Mission:** OJ-P11-M01 · **Phase:** Phase 11 · **Sana:** 2026-12-23
**Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P11-M01/20261223-111412/`

**Method (read-only):** manba fayllari statik skan (AST import + env var nomlari), runtime registry
introspeksiyasi (`ChannelRegistry`, `ConnectorRegistry`, `SkillRegistry`), bundled `skills/data/*.toml`
`discover_skills()` bilan o‘qish, real `create_app` factory + in-process Starlette `TestClient`
orqali endpoint javoblari. Probe `DEFAULT_CONFIG_DIR` ni temp home’ga izolyatsiya qildi — real user DB’lari
va `C:\Users\i7\.openjarvis\connectors` kredensial fayllari ochilmadi. Credential qiymatlari o‘qilmadi,
yozilmadi va chop etilmadi — faqat env var nomlari, fayl nomlari va `has_credentials` boolean’i qayd etildi.
Live API `http://127.0.0.1:8000` holatda ishlamadi (connection refused), shuning uchun endpointlar
ilovaning haqiqiy FastAPI app factory’si orqali in-process tekshirildi.

**Xulosa:** 30 kanal, 27 connector, 6 MCP modul, 20 bundled skill, 6 endpoint marshruti va 115 test fayli
mavjud. Hech bir integratsiya live kredensial bilan sozlanmagan — barcha kanal/connector holati
`disconnected`; 27 connector’dan 26 tasi `connected=false`, `hackernews` (local, credential talab
qilmaydi) `connected=true`; hammasi `chunks=0`. Real credential talab qiladigan barcha integratsiyalar
ushbu mission’da **NOT VERIFIED** (scope: read-only inventar; credential kiritish/OAuth real bajarish yo‘q).

---

## 1. Umumiy hisob

| Subsystem | Manba fayllari (OpenJarvis o‘z fayllari) | Registry / modul soni | Test fayllari |
|---|---:|---:|---:|
| Channels | 42 (37 Python + 5 `whatsapp_baileys_bridge/` fayli; `node_modules/` hisobga olinmagan) | 30 kanal (`ChannelRegistry`) | 35 |
| Connectors | 41 Python fayl | 27 connector (`ConnectorRegistry`) | 47 |
| MCP | 6 Python modul | 6 modul (`__init__`, `client`, `loader`, `protocol`, `server`, `transport`) | 11 |
| Skills | 38 fayl (13 asosiy modul + 5 `sources/` moduli + 20 bundled TOML) | 20 bundled skill; `SkillRegistry` bo‘sh | 22 |
| Server (tegishli) | `server/channel_bridge.py`, `server/connectors_router.py`, `server/api_routes.py`, `server/agent_manager_routes.py`, `server/routes.py` | — | 5 server test fayli |

Spec’da `channels/` uchun 37 fayl, `connectors/` uchun 41 fayl ko‘rsatilgan. Connectors mos keladi;
channels’da 37 Python fayl + 5 Node bridge fayli (`whatsapp_baileys_bridge/dist/bridge.js`,
`package.json`, `package-lock.json`, `src/bridge.ts`, `tsconfig.json`) mavjud.

---

## 2. Channels (30 kanal)

Barcha 30 kanal no-arg konstruksiya qilinadi (`constructible=true`) va boshlang‘ich holati
`disconnected` (`inbound=false`, `outbound=false`). Barcha 30 kanal kaliti `/v1/tools` ro‘yxatida
ham tool nomi sifatida mavjud (kredensial talab qiladi, `configured=false`).
Credential env var’lari faqat **nomi** bilan keltirilgan.

| # | Kanal | Klass | Credential env var nomlari | Optional dependency | Initial status |
|---:|---|---|---|---|---|
| 1 | `bluebubbles` | `BlueBubblesChannel` | `BLUEBUBBLES_PASSWORD`, `BLUEBUBBLES_URL` | `httpx` | disconnected |
| 2 | `discord` | `DiscordChannel` | `DISCORD_BOT_TOKEN` | `discord`, `httpx` | disconnected |
| 3 | `email` | `EmailChannel` | `EMAIL_PASSWORD`, `EMAIL_USERNAME` | — | disconnected |
| 4 | `feishu` | `FeishuChannel` | `FEISHU_APP_ID`, `FEISHU_APP_SECRET` | `httpx` | disconnected |
| 5 | `gmail` | `GmailChannel` | `GMAIL_CREDENTIALS_PATH`, `GMAIL_TOKEN_PATH` | `google`, `google_auth_oauthlib`, `googleapiclient` | disconnected |
| 6 | `google_chat` | `GoogleChatChannel` | `GOOGLE_CHAT_WEBHOOK_URL` | `httpx` | disconnected |
| 7 | `irc` | `IRCChannel` | `IRC_NICK`, `IRC_PASSWORD`, `IRC_PORT`, `IRC_SERVER` | — | disconnected |
| 8 | `line` | `LineChannel` | `LINE_CHANNEL_ACCESS_TOKEN`, `LINE_CHANNEL_SECRET` | `linebot` | disconnected |
| 9 | `mastodon` | `MastodonChannel` | `MASTODON_ACCESS_TOKEN`, `MASTODON_API_BASE_URL` | `mastodon` | disconnected |
| 10 | `matrix` | `MatrixChannel` | `MATRIX_ACCESS_TOKEN`, `MATRIX_HOMESERVER` | `httpx` | disconnected |
| 11 | `mattermost` | `MattermostChannel` | `MATTERMOST_TOKEN`, `MATTERMOST_URL` | `httpx` | disconnected |
| 12 | `messenger` | `MessengerChannel` | `MESSENGER_ACCESS_TOKEN` | `pymessenger` | disconnected |
| 13 | `nostr` | `NostrChannel` | `NOSTR_PRIVATE_KEY`, `NOSTR_RELAYS` | `pynostr` | disconnected |
| 14 | `reddit` | `RedditChannel` | `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_PASSWORD`, `REDDIT_USERNAME`, `REDDIT_USER_AGENT` | `praw` | disconnected |
| 15 | `rocketchat` | `RocketChatChannel` | `ROCKETCHAT_AUTH_TOKEN`, `ROCKETCHAT_PASSWORD`, `ROCKETCHAT_URL`, `ROCKETCHAT_USER`, `ROCKETCHAT_USER_ID` | `rocketchat_API` | disconnected |
| 16 | `sendblue` | `SendBlueChannel` | `SENDBLUE_API_KEY_ID`, `SENDBLUE_API_SECRET_KEY`, `SENDBLUE_FROM_NUMBER` | `httpx` | disconnected |
| 17 | `signal` | `SignalChannel` | `SIGNAL_API_URL`, `SIGNAL_PHONE_NUMBER` | `httpx` | disconnected |
| 18 | `slack` | `SlackChannel` | `SLACK_APP_TOKEN`, `SLACK_BOT_TOKEN` | `httpx`, `slack_sdk` | disconnected |
| 19 | `teams` | `TeamsChannel` | `TEAMS_APP_ID`, `TEAMS_APP_PASSWORD`, `TEAMS_SERVICE_URL` | `httpx` | disconnected |
| 20 | `telegram` | `TelegramChannel` | `TELEGRAM_BOT_TOKEN` | `httpx`, `telegram` | disconnected |
| 21 | `twilio` | `TwilioSMSChannel` | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER` | `twilio` | disconnected |
| 22 | `twitch` | `TwitchChannel` | `TWITCH_ACCESS_TOKEN`, `TWITCH_CHANNELS`, `TWITCH_CLIENT_ID`, `TWITCH_NICK` | `httpx`, `twitchio` | disconnected |
| 23 | `twitter` | `TwitterChannel` | `TWITTER_ACCESS_SECRET`, `TWITTER_ACCESS_TOKEN`, `TWITTER_API_KEY`, `TWITTER_API_SECRET`, `TWITTER_BEARER_TOKEN`, `TWITTER_BOT_USER_ID` | `httpx` | disconnected |
| 24 | `viber` | `ViberChannel` | `VIBER_AUTH_TOKEN`, `VIBER_BOT_AVATAR`, `VIBER_BOT_NAME` | `viberbot` | disconnected |
| 25 | `webchat` | `WebChatChannel` | — (env talab qilinmagan) | — | disconnected |
| 26 | `webhook` | `WebhookChannel` | — (env talab qilinmagan) | `httpx` | disconnected |
| 27 | `whatsapp` | `WhatsAppChannel` | `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` | `httpx` | disconnected |
| 28 | `whatsapp_baileys` | `WhatsAppBaileysChannel` | — (env talab qilinmagan; Node bridge) | — | disconnected |
| 29 | `xmpp` | `XMPPChannel` | `XMPP_JID`, `XMPP_PASSWORD`, `XMPP_PORT`, `XMPP_SERVER` | `slixmpp` | disconnected |
| 30 | `zulip` | `ZulipChannel` | `ZULIP_API_KEY`, `ZULIP_EMAIL`, `ZULIP_RC`, `ZULIP_SITE` | `zulip` | disconnected |

**Channel credential xulosasi:** 27 kanal env var orqali credential talab qiladi; 3 kanal
(`webchat`, `webhook`, `whatsapp_baileys`) env var talab qilmaydi (webhook URL/inbound orqali,
webchat local, whatsapp_baileys QR/bridge orqali). `gmail` qo‘shimcha Google OAuth fayllari
(`GMAIL_CREDENTIALS_PATH`, `GMAIL_TOKEN_PATH`) va Google client kutubxonalarini talab qiladi.
**Real credential bilan live ulanish: NOT VERIFIED** (read-only scope).

---

## 3. Connectors (27 connector)

Barcha 27 connector registry’da ro‘yxatdan o‘tgan; `/v1/connectors` 27 tasini qaytardi, har biri uchun
`GET /v1/connectors/{id}` 200 qaytardi (27/27). Izolyatsiya qilingan temp muhitda hammasi
`connected=false` (26 ta; `hackernews` local connector `connected=true`), `chunks=0` — real credential
yoki sync o‘tkazilmadi.

### 3.1 Auth turi bo‘yicha taqsimot

| Auth type | Soni | Connector’lar |
|---|---:|---|
| `local` | 8 | `apple_calendar`, `apple_contacts`, `apple_health`, `apple_music`, `apple_notes`, `hackernews`, `imessage`, `news_rss` |
| `filesystem` | 2 | `obsidian`, `whatsapp` |
| `oauth` | 14 | `dropbox`, `gcalendar`, `gcontacts`, `gdrive`, `gmail`, `gmail_imap`, `google_tasks`, `granola`, `imap`, `notion`, `outlook`, `slack`, `spotify`, `strava` |
| `token` | 3 | `github_notifications`, `oura`, `weather` |

### 3.2 To‘liq ro‘yxat

| # | Connector | Nomi | Auth type | Credential / dependency talabi | MCP tools (`/v1/connectors/{id}`) | Holat |
|---:|---|---|---|---|---|---|
| 1 | `apple_calendar` | Apple Calendar | local | macOS Calendar SQLite (local only) | `calendar_upcoming`, `calendar_search` | disconnected |
| 2 | `apple_contacts` | Apple Contacts | local | macOS Contacts SQLite (local only) | `contacts_search`, `contacts_get_contact` | disconnected |
| 3 | `apple_health` | Apple Health | local | local Health fayllari | — | disconnected |
| 4 | `apple_music` | Apple Music | local | macOS Music.app (AppleScript) | — | disconnected |
| 5 | `apple_notes` | Apple Notes | local | macOS Notes SQLite (local only) | `notes_search`, `notes_get_note` | disconnected |
| 6 | `dropbox` | Dropbox | oauth | `connectors/dropbox.json`; `httpx` | `dropbox_search_files`, `dropbox_get_file`, `dropbox_list_recent` | disconnected |
| 7 | `gcalendar` | Google Calendar | oauth | `connectors/gcalendar.json` + shared `google.json`; OAuth provider `google` | `calendar_get_events_today`, `calendar_search_events`, `calendar_next_meeting` | disconnected; `has_credentials=false` |
| 8 | `gcontacts` | Google Contacts | oauth | `connectors/gcontacts.json` + shared `google.json`; provider `google` | `contacts_find`, `contacts_get_info` | disconnected; `has_credentials=false` |
| 9 | `gdrive` | Google Drive | oauth | `connectors/gdrive.json` + shared `google.json`; provider `google` | `gdrive_search_files`, `gdrive_get_document`, `gdrive_list_recent` | disconnected; `has_credentials=false` |
| 10 | `github_notifications` | GitHub Notifications | token | `connectors/github.json`; `httpx` | — | disconnected |
| 11 | `gmail` | Gmail | oauth | `connectors/gmail.json` + shared `google.json`; provider `google`; `httpx` | `gmail_search_emails`, `gmail_get_thread`, `gmail_list_unread` | disconnected; `has_credentials=false` |
| 12 | `gmail_imap` | Gmail (IMAP) | oauth | `connectors/gmail_imap.json` | `gmail_search_emails`, `gmail_list_unread` | disconnected |
| 13 | `google_tasks` | Google Tasks | oauth | `connectors/google_tasks.json` + shared `google.json`; provider `google`; `httpx` | — | disconnected; `has_credentials=false` |
| 14 | `granola` | Granola | oauth | `connectors/granola.json`; `httpx` | `granola_search_notes`, `granola_get_note` | disconnected |
| 15 | `hackernews` | Hacker News | local | public API; `httpx` | — | `connected=true` (local, credential’siz); `chunks=0` |
| 16 | `imap` | Email (IMAP) | oauth | `connectors/imap.json` | — | disconnected |
| 17 | `imessage` | iMessage | local | macOS Messages DB (local only) | `imessage_search_messages`, `imessage_get_conversation` | disconnected |
| 18 | `news_rss` | News / RSS | local | `connectors/news_rss.json`; `httpx` | — | disconnected |
| 19 | `notion` | Notion | oauth | `connectors/notion.json`; `httpx` | `notion_search_pages`, `notion_get_page` | disconnected |
| 20 | `obsidian` | Obsidian / Markdown | filesystem | local vault path | `obsidian_search_notes` | disconnected |
| 21 | `oura` | Oura Ring | token | `connectors/oura.json`; `httpx` | — | disconnected |
| 22 | `outlook` | Outlook / Microsoft 365 | oauth | `connectors/outlook.json`; `httpx` | `gmail_search_emails`, `gmail_list_unread` | disconnected |
| 23 | `slack` | Slack | oauth | `connectors/slack.json`; `httpx` | `slack_search_messages`, `slack_get_thread`, `slack_list_channels` | disconnected |
| 24 | `spotify` | Spotify | oauth | `connectors/spotify.json`; provider `spotify`; `httpx` | — | disconnected; `has_credentials=false` |
| 25 | `strava` | Strava | oauth | `connectors/strava.json`; provider `strava`; `httpx` | — | disconnected; `has_credentials=false` |
| 26 | `weather` | Weather | token | `connectors/weather.json`; `httpx` | — | disconnected |
| 27 | `whatsapp` | WhatsApp | filesystem | local export fayllari | `whatsapp_search_messages`, `whatsapp_get_chat` | disconnected |

**Connector credential fayllari (nomlar bo‘yicha):** `dropbox.json`, `gcalendar.json`,
`gcontacts.json`, `gdrive.json`, `github.json`, `gmail.json`, `gmail_imap.json`,
`google_tasks.json`, `granola.json`, `imap.json`, `news_rss.json`, `notion.json`, `oura.json`,
`outlook.json`, `slack.json`, `spotify.json`, `strava.json`, `weather.json` hamda umumiy
`google.json`. **OAuth provider’lar:** `google`, `strava`, `spotify`.
Credential papkasi `C:\Users\i7\.openjarvis\connectors` hozir mavjud emas.
**Real credential talab qiladigan barcha connector’lar: NOT VERIFIED** (credential yo‘q, OAuth
oqimi ishga tushirilmadi, sync bajarilmadi). macOS-only `local` connector’lar Windows’da ishlamaydi.

---

## 4. MCP

| Modul | Bayt | Klass / funksiyalar | Env var |
|---|---:|---|---|
| `src/openjarvis/mcp/__init__.py` | 653 | eksport (`MCPClient`, `MCPServer`, transport’lar, protokol tiplari) | — |
| `src/openjarvis/mcp/client.py` | 5629 | `MCPClient` | — |
| `src/openjarvis/mcp/loader.py` | 6785 | `load_mcp_tools_from_config` (config → transport → client → tools) | — |
| `src/openjarvis/mcp/protocol.py` | 3808 | `MCPRequest`, `MCPResponse`, `MCPNotification`, `MCPError` | — |
| `src/openjarvis/mcp/server.py` | 13465 | `MCPServer` | — |
| `src/openjarvis/mcp/transport.py` | 14942 | `MCPTransport`, `InProcessTransport`, `StdioTransport`, `StreamableHTTPTransport`, `SSETransport` | — |

**Live config holati:** `tools.mcp.enabled=true`, `tools.mcp.servers` bo‘sh (`servers_configured=false`,
`server_count=0`); `config.toml` da `[tools.mcp]` bo‘limi yo‘q (default qiymatlar ishlaydi).
**MCP pilot:** sozlangan server yo‘q — real MCP server ulanishi **NOT VERIFIED** (keyingi
`OJ-P11-M02` scope’i).

---

## 5. Skills

**Package tarkibi:** 13 asosiy modul (`__init__`, `dependency`, `executor`, `importer`, `index`,
`loader`, `manager`, `overlay`, `parser`, `security`, `tool_adapter`, `tool_translator`, `types`) +
5 `sources/` moduli (`base`, `github`, `hermes`, `openclaw`, `__init__`) + 20 bundled TOML.

### 5.1 Bundled skills (20 ta, `src/openjarvis/skills/data/*.toml`)

| # | Skill | Versiya | Step | Tool’lar | Tavsif |
|---:|---|---|---:|---|---|
| 1 | `backup-files` | 0.1.0 | 3 | `shell_exec`, `think` | Timestamped backup archive |
| 2 | `calendar-prep` | 0.1.0 | 3 | `memory_search`, `think` | Upcoming calendar briefing |
| 3 | `code-lint` | 0.1.0 | 3 | `file_read`, `think` | Code quality analysis |
| 4 | `code-test-gen` | 0.1.0 | 4 | `code_interpreter`, `file_read`, `think` | Unit test generation |
| 5 | `compare-docs` | 0.1.0 | 4 | `file_read`, `think` | Document diff summary |
| 6 | `daily-digest` | 0.1.0 | 3 | `memory_search`, `think` | Daily activity digest |
| 7 | `data-analyze` | 0.1.0 | 4 | `file_read`, `think` | Data file statistical insights |
| 8 | `dependency-audit` | 0.1.0 | 4 | `file_read`, `think`, `web_search` | Dependency vulnerability/outdated check |
| 9 | `email-draft` | 0.1.0 | 3 | `think` | Professional email draft |
| 10 | `file-deduplicator` | 0.1.0 | 3 | `shell_exec`, `think` | Duplicate file report |
| 11 | `file-organizer` | 0.1.0 | 4 | `shell_exec`, `think` | Organize files by type |
| 12 | `knowledge-extract` | 0.1.0 | 3 | `file_read`, `memory_store`, `think` | Structured knowledge extraction |
| 13 | `meeting-notes` | 0.1.0 | 3 | `file_read`, `think` | Structured meeting notes |
| 14 | `pdf-summarize` | 0.1.0 | 3 | `pdf_extract`, `think` | PDF text summary |
| 15 | `search-and-index` | 0.1.0 | 4 | `memory_index`, `memory_search`, `shell_exec`, `think` | Search + index into memory |
| 16 | `security-scan` | 0.1.0 | 3 | `file_read`, `think` | Source code security scan |
| 17 | `todo-from-notes` | 0.1.0 | 3 | `file_read`, `think` | Extract actionable todos |
| 18 | `topic-research` | 0.1.0 | 4 | `memory_search`, `memory_store`, `think`, `web_search` | Topic research + synthesis |
| 19 | `translate-doc` | 0.1.0 | 4 | `file_read`, `llm_call`, `think` | Document translation |
| 20 | `web-summarize` | 0.1.0 | 3 | `http_request`, `think` | Web page key points |

`discover_skills(skills/data)` 20/20 skillni topdi; `load_skill` 20/20 TOML’ni muvaffaqiyatli
o‘qidi. Hech birida `depends` yoki `required_capabilities` yo‘q, signature yo‘q.

**Live config holati:** `skills.enabled=true`, `auto_discover=true`,
`skills_dir = C:\Users\i7\.openjarvis\skills` — papka **mavjud emas**; `SkillRegistry.keys()` bo‘sh.

---

## 6. Endpointlar

### 6.1 Asosiy app (`create_app`, `agent_manager` yo‘q)

| Endpoint | Status | Javob (secret’siz) |
|---|---:|---|
| `GET /v1/channels/status` | 200 | `{"status":"not_configured","adapters":[]}` |
| `GET /v1/channels` | 200 | `{"channels":[],"message":"Channel bridge not configured"}` |
| `GET /v1/connectors` | 200 | 27 connector; 26 tasi `connected=false`, `hackernews` `connected=true`; hammasi `chunks=0` |
| `GET /v1/connectors/{id}` (27 ta) | 200 (27/27) | `connector_id`, `auth_type`, `mcp_tools` ro‘yxati, `oauth_setup` (Google/Spotify/Strava: `has_credentials=false`) |
| `GET /v1/skills` | 200 | `{"skills":[]}` |
| `GET /v1/templates` | 200 | SPA HTML fallback (router `agent_manager` mavjud bo‘lganda mount bo‘ladi) |
| `GET /v1/tools` | 200 | SPA HTML fallback (xuddi shu sabab) |

### 6.2 `agent_manager` ulangan app (izolyatsiya qilingan temp DB)

| Endpoint | Status | Natija |
|---|---:|---|
| `GET /v1/templates` | 200 | 4 template: `code_reviewer` (Code Reviewer), `inbox_triager` (Inbox Triager), `personal_deep_research` (Personal Deep Research), `research_monitor` (Research Monitor) |
| `GET /v1/tools` | 200 | 89 tool; 30 kanal kaliti tool sifatida + `channel_send`, `channel_list`, `channel_status`, `skill_manage`; credential talab qiladigan tool’lar `configured=false` |
| `GET /v1/skills` | 200 | `{"skills":[]}` |

Router manbalari: `server/routes.py` (`/v1/channels`, `/v1/channels/send`, `/v1/channels/status`),
`server/connectors_router.py` (`/v1/connectors` CRUD/connect/disconnect/oauth/sync — 8 route),
`server/api_routes.py` (`/v1/skills` GET/POST + DELETE `/{skill_name}`),
`server/agent_manager_routes.py` (`/v1/templates` GET + instantiate, `/v1/tools` GET + credentials,
`/v1/channels/sendblue/*` 4 route).

---

## 7. Live config va fayl tizimi holati

| Ko‘rsatkich | Qiymat |
|---|---|
| Config SHA-256 | `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bayt, o‘zgarmagan) |
| Config bo‘limlari | `[intelligence]`, `[speech]`, `[agent]`, `[memory]`, `[learning.routing]`, `[tools]`, `[tools.desktop]`, `[tools.browser]`, `[security]` — `[channels]`, `[connectors]`, `[skills]`, `[tools.mcp]` yo‘q |
| `channel.enabled` | `false` |
| `tools.mcp.enabled` / `servers_configured` | `true` / `false` |
| `skills.enabled` / `skills_dir` mavjudligi | `true` / **yo‘q** (`C:\Users\i7\.openjarvis\skills`) |
| `C:\Users\i7\.openjarvis\connectors` | **yo‘q** |
| `C:\Users\i7\.openjarvis\skills` | **yo‘q** |

---

## 8. Test inventari

| Suite | Fayl | Ro‘yxat |
|---|---:|---|
| `tests/channels/` | 35 | `test_agent_channel_e2e.py`, `test_bluebubbles.py`, `test_channel_approvals.py`, `test_channel_config.py`, `test_channel_contract.py`, `test_channel_registry.py`, `test_channel_turn.py`, `test_channels_phase21.py`, `test_config.py`, `test_discord_channel.py`, `test_email_channel.py`, `test_feishu.py`, `test_google_chat.py`, `test_imessage_daemon.py`, `test_irc_channel.py`, `test_matrix_channel.py`, `test_mattermost.py`, `test_registry_recovery.py`, `test_sendblue.py`, `test_signal_channel.py`, `test_slack.py`, `test_slack_messaging.py`, `test_stubs.py`, `test_teams.py`, `test_telegram.py`, `test_tier1_gmail.py`, `test_twilio_sms.py`, `test_twitter_bot_e2e.py`, `test_twitter_channel.py`, `test_webchat.py`, `test_webhook.py`, `test_whatsapp.py`, `test_whatsapp_baileys.py`, `test_whatsapp_baileys_bridge.py`, `test_wire_channel_approvals.py` |
| `tests/connectors/` | 47 | `test_apple_calendar.py`, `test_apple_contacts.py`, `test_apple_health.py`, `test_apple_music.py`, `test_apple_notes.py`, `test_attachment_store.py`, `test_chunker.py`, `test_connector_health.py`, `test_connectors_architecture_doc.py`, `test_connectors_router_oauth.py`, `test_dropbox.py`, `test_embedding_store.py`, `test_embeddings.py`, `test_gcalendar.py`, `test_gcontacts.py`, `test_gdrive.py`, `test_github_notifications.py`, `test_gmail.py`, `test_gmail_rate_limits.py`, `test_google_tasks.py`, `test_granola.py`, `test_hackernews.py`, `test_hybrid_search.py`, `test_imap.py`, `test_imessage.py`, `test_incremental_sync.py`, `test_integration.py`, `test_live_smoke.py`, `test_new_connectors_live.py`, `test_news_rss.py`, `test_notion.py`, `test_oauth_flow.py`, `test_obsidian.py`, `test_oura.py`, `test_outlook.py`, `test_pipeline.py`, `test_pipeline_attachments.py`, `test_retriever.py`, `test_scheduler.py`, `test_slack_connector.py`, `test_spotify.py`, `test_store.py`, `test_strava.py`, `test_stubs.py`, `test_sync_engine.py`, `test_weather.py`, `test_whatsapp.py` |
| `tests/mcp/` | 11 | `test_client.py`, `test_client_extended.py`, `test_discovery.py`, `test_loader.py`, `test_mcp_tools_matrix.py`, `test_protocol.py`, `test_resolve_mcp_servers.py`, `test_server.py`, `test_server_upgrade.py`, `test_streamable_http_transport.py`, `test_transport.py` |
| `tests/skills/` | 22 | `test_bundled_skills.py`, `test_cli_install.py`, `test_dependency.py`, `test_importer.py`, `test_index.py`, `test_integration_live.py`, `test_loader_discover.py`, `test_loader_markdown.py`, `test_manager.py`, `test_manager_discover_from_traces.py`, `test_native_react_few_shot.py`, `test_overlay.py`, `test_parser.py`, `test_security.py`, `test_skill_tool_metadata_tagging.py`, `test_skill_trace_tagging_integration.py`, `test_skills.py`, `test_source_refresh_fallback.py`, `test_sources.py`, `test_sources_git_hardening.py`, `test_tool_adapter_v2.py`, `test_tool_translator.py` |
| `tests/server/` (tegishli) | 5 | `test_channel_routes.py`, `test_connectors_router.py`, `test_connector_test_isolation.py`, `test_agent_manager_routes.py`, `test_api_routes.py` |

`test_live_smoke.py`, `test_new_connectors_live.py`, `test_integration_live.py` kabi live testlar
real credential talab qilishi mumkin — ularning real-credential natijalari **NOT VERIFIED**.

---

## 9. Topilgan bo‘shliqlar (gap findings)

1. **`/v1/skills` 20 bundled skill’ni ko‘rsatmaydi.** Endpoint `SkillRegistry.keys()` dan
   o‘qiydi; bundled `skills/data/*.toml` `discover_skills()` orqali topilsa ham registry’ga
   ro‘yxatdan o‘tmaydi va `skills_dir` (`~/.openjarvis/skills`) mavjud emas. Natijada endpoint
   `{"skills":[]}` qaytaradi, holbuki 20 skill package’da mavjud va yuklanadi.
2. **`/v1/templates` va `/v1/tools` `agent_manager` bo‘lmasa SPA HTML 200 qaytaradi.** Bu
   router’lar `include_all_routes` da faqat `app.state.agent_manager` mavjud bo‘lganda mount bo‘ladi;
   aks holda frontend fallback HTML qaytadi (JSON kutilgan klientlar uchun chalkash).
3. **Live API (port 8000) ishlamayapti.** Endpointlar `create_app` + in-process `TestClient` orqali
   tekshirildi; `jarvis serve` jonli nusxasi bu mission’da ko‘rilmadi.
4. **Hech bir integratsiya sozlanmagan.** Channel bridge yo‘q (`channel.enabled=false`), connector
   credential papkasi yo‘q, MCP server ro‘yxati bo‘sh, user skills papkasi yo‘q — barcha
   `/v1/connectors` yozuvlari asosan `connected=false`, `chunks=0` (`hackernews` local connector
   `connected=true`, `chunks=0`).
5. **Spec fayl soni farqi.** Channels 37 Python fayl + 5 Node bridge fayli = 42 (spec 37 deb
   ko‘rsatgan); connectors 41 (mos).
6. **Real credential talab qiladigan integratsiyalar tekshirilmadi** (scope bo‘yicha): 27 kanal,
   19 connector (ooauth/token), 3 OAuth provider, MCP server’lar, skills live execution —
   **NOT VERIFIED**.

## 10. Evidence fayllari

- `preflight.json` — mission, dependencies, git baseline, config SHA-256, live API holati.
- `channels_inventory.json` — 30 kanal: klass, manba, env var nomlari, 3rd-party import, status.
- `connectors_inventory.json` — 27 connector: auth turi, manba, display name, import.
- `mcp_inventory.json` — 6 modul tahlili va live config.
- `skills_inventory.json` — package fayllari, 20 bundled skill manifest’i, `discover_skills`, live config.
- `endpoints.json` — asosiy app endpoint javoblari + 27 per-connector detail.
- `endpoints_agent_manager.json` — `agent_manager` bilan `/v1/templates` (4), `/v1/tools` (89), `/v1/skills`.
- `config_summary.json` — config hash, bo‘limlar, boolean holatlar, papkalar mavjudligi.
- `tests_inventory.json` — test fayllari ro‘yxati (115 test fayli + 5 server related).
- `pytest_packages.txt` — `pytest tests/channels tests/connectors tests/mcp tests/skills -q` natijasi.
- `probe_summary.json` — probe yakuniy xulosasi.
