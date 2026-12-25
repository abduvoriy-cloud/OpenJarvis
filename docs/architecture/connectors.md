# Connectors: turning personal sources into searchable knowledge

A connector reads one source — a mailbox, a Drive folder, a Slack workspace, an
Obsidian vault — and normalises it into `Document` objects. A pipeline chunks
and stores those documents in a local SQLite knowledge base. A retriever answers
questions over that corpus.

This is a **third** subsystem with a name that sounds like memory. The
differences matter:

| | `connectors/` (this page) | `memory/` facts | `tools/storage/` retrieval |
|---|---|---|---|
| Input | your mail, files, notes, calendars | a chat turn | text you index yourself |
| Storage | `knowledge.db` (SQLite + FTS5) | `memory_facts.jsonl` | `memory.db` |
| Search | BM25, optional vectors, filters | none — appended to the prompt | BM25 / vector backend |
| Enable | `jarvis connect` + a sync | `memory.enabled` | `[tools.storage]` |

Nothing on this page writes to `memory_facts.jsonl`, and nothing in the memory
service reads `knowledge.db`.

## The package at a glance

| Module | Responsibility |
|---|---|
| `_stubs.py` | `BaseConnector` ABC, `Document`, `Attachment`, `SyncStatus` |
| `__init__.py` | imports every connector so its `@ConnectorRegistry.register` runs |
| `store.py` | `KnowledgeStore` — SQLite/FTS5 `MemoryBackend` |
| `pipeline.py` | `IngestionPipeline` — dedupe, chunk, change-detect, embed |
| `chunker.py` | `SemanticChunker` — doc-type-aware splitting |
| `embeddings.py` | `OllamaEmbedder` (`nomic-embed-text` by default) |
| `embedding_store.py` | optional on-disk ColBERT token-embedding cache |
| `sync_engine.py` | `SyncEngine` — checkpoint/resume around a sync |
| `scheduler.py` | `SyncScheduler` — periodic incremental sync |
| `retriever.py` | `TwoStageRetriever` — BM25 recall + optional rerank |
| `hybrid_search.py` | `HybridSearch` — BM25 + dense, fused with RRF |
| `attachment_store.py` | `AttachmentStore` — content-addressed blobs |
| `oauth.py`, `google_auth.py` | OAuth flows, token refresh |
| 27 adapters | one per source (see the registry table below) |

## The connector contract

```python
class BaseConnector(ABC):
    connector_id: str
    auth_type: str            # "oauth" | "token" | "local" | "filesystem"

    @abstractmethod
    def is_connected(self) -> bool: ...
    @abstractmethod
    def sync(self, *, since=None, cursor=None) -> Iterator[Document]: ...
    @abstractmethod
    def sync_status(self) -> SyncStatus: ...
    @abstractmethod
    def disconnect(self) -> None: ...

    # Optional, with defaults:
    def auth_url(self) -> str: ...
    def handle_callback(self, code: str) -> None: ...
    def mcp_tools(self) -> List[ToolSpec]: ...
    def knowledge_sources(self) -> tuple[str, ...]: ...
    def indexed_sources(self) -> list[str]: ...
```

`sync()` is an **iterator**, not a list. That is what lets the engine stream a
large mailbox without holding it in memory, and what makes cursor-based resume
possible.

### `Document`: the universal schema

Every adapter normalises into this, so the pipeline and store never branch on
source:

```python
@dataclass(slots=True)
class Document:
    doc_id: str                       # "{source}:{native id}"
    source: str                       # "gmail", "obsidian", …
    doc_type: str                     # "email", "message", "note", "event", "contact", "document"
    content: str
    title: str
    author: str
    participants: List[str]
    timestamp: datetime
    thread_id: Optional[str] = None
    url: Optional[str] = None
    attachments: List[Attachment] = []
    metadata: Dict[str, Any] = {}
    # v1 provenance — default to "" so old adapters still compile
    source_id: str = ""
    participants_raw: List[str] = []
    channel: Optional[str] = None
```

`source_id` defaults to the `doc_id` with its `{source}:` prefix stripped, so
dedupe and blob linkage work for adapters that never set it. `thread_id` is
namespaced to `{source}:{thread_id}` by the pipeline before storage, because two
sources can both have a thread called `42`.

`Attachment` carries `filename`, `mime_type`, `size_bytes`, `sha256` and the raw
bytes (excluded from `repr` so a log line cannot dump a file).

`SyncStatus` reports `state`, `items_synced`, `items_total`, `last_sync`,
`cursor` and `error`.

## Registration and optional dependencies

`connectors/__init__.py` imports every adapter inside `try/except ImportError`:

```python
import openjarvis.connectors.obsidian            # required, no guard
try:
    import openjarvis.connectors.gmail           # needs httpx
except ImportError:
    pass
```

The result is a registry that may be missing adapters on a given machine:

```
27 registered connectors
auth_type: oauth 14, local 8, token 3, filesystem 2
```

| `auth_type` | Count | Examples | What `jarvis connect` does |
|---|---|---|---|
| `oauth` | 14 | `gmail`, `gdrive`, `gcalendar`, `slack`, `notion` | browser consent + localhost callback |
| `local` | 8 | `imessage`, `apple_notes`, `hackernews`, `news_rss` | reads local data or a public feed |
| `token` | 3 | `oura`, `weather`, `github_notifications` | prompts for a personal access token |
| `filesystem` | 2 | `obsidian`, `whatsapp` | requires `--path` |

**Registered is not the same as working.** An adapter whose optional client
library is absent never registers, and an adapter can register but fail
`is_connected()` because its token file is missing. `jarvis connect --list`
instantiates each connector and reports the honest result, catching exceptions
per adapter rather than aborting the table.

The full inventory as it registers on a host with every optional dependency
present:

| Connector | `auth_type` | What it reads |
|---|---|---|
| `apple_calendar` | `local` | events from the macOS Calendar SQLite database |
| `apple_contacts` | `local` | contacts from the macOS Contacts SQLite database |
| `apple_health` | `local` | health data from Apple Health (local files only) |
| `apple_music` | `local` | tracks from the local Music.app library via AppleScript |
| `apple_notes` | `local` | notes from the macOS Notes SQLite database |
| `hackernews` | `local` | the current top stories from Hacker News |
| `imessage` | `local` | messages from the macOS Messages SQLite database |
| `news_rss` | `local` | headlines from configured RSS/Atom feeds |
| `obsidian` | `filesystem` | a local Obsidian (or plain Markdown) vault |
| `whatsapp` | `filesystem` | exported WhatsApp `.txt` history |
| `github_notifications` | `token` | unread GitHub notifications |
| `oura` | `token` | sleep, readiness and activity data from an Oura Ring |
| `weather` | `token` | current weather and short-term forecast (OpenWeatherMap) |
| `dropbox` | `oauth` | files from Dropbox (REST API v2) |
| `gcalendar` | `oauth` | events from Google Calendar (REST API v3) |
| `gcontacts` | `oauth` | contacts from Google Contacts (People API v1) |
| `gdrive` | `oauth` | files from Google Drive (REST API v3) |
| `gmail` | `oauth` | emails from Gmail (REST API) |
| `gmail_imap` | `oauth` | Gmail over IMAP with an app password |
| `google_tasks` | `oauth` | tasks from Google Tasks |
| `granola` | `oauth` | meeting notes from Granola (public REST API) |
| `imap` | `oauth` | any email provider over IMAP |
| `notion` | `oauth` | pages from Notion (REST API) |
| `outlook` | `oauth` | Outlook over IMAP with an app password |
| `slack` | `oauth` | channel message history (Slack Web API) |
| `spotify` | `oauth` | recently played tracks |
| `strava` | `oauth` | recent activities |

Optional-dependency map, as imported by the modules themselves:

| Package | Needed by |
|---|---|
| `httpx` | all REST adapters (Gmail, Drive, Notion, Slack, Strava, Spotify, Oura, …) |
| `pdfplumber` | PDF text extraction inside `IngestionPipeline` (lazy import, returns `""` on failure) |
| `numpy` | `HybridSearch`, `embeddings.decode_embedding` |
| `requests` | `OllamaEmbedder` |
| `torch` | `ColBERTReranker`, `EmbeddingStore` (both degrade without it) |

macOS adapters (`imessage`, `apple_notes`, `apple_contacts`, `apple_calendar`,
`apple_health`) read local SQLite/AppleScript data. On a non-macOS host they
register but cannot connect; that is reported, not hidden.

## Ingestion

`IngestionPipeline.ingest(documents)` returns the number of **chunks** written
(not documents). The steps, in order:

```mermaid
graph TD
    D["Document"] --> DUP{"doc_id already seen<br/>in this call?"}
    DUP -->|yes| SKIP["skip"]
    DUP -->|no| META["derive source_id,<br/>namespace thread_id"]
    META --> CHUNK["SemanticChunker.chunk()<br/>(doc_type aware)"]
    CHUNK --> HASH{"chunk hashes equal<br/>to stored ones?"}
    HASH -->|"yes, and embeddings current"| SKIP2["skip (no embedder calls)"]
    HASH -->|"no, or vectors stale"| DEL["delete doc_id rows"]
    DEL --> EMB["embed each chunk<br/>(optional)"]
    EMB --> STORE["KnowledgeStore.store()"]
    STORE --> ATT{"attachments?"}
    ATT -->|yes| BLOB["AttachmentStore.store()<br/>+ extract text + index chunks"]
    ATT -->|no| DONE["done"]
    BLOB --> DONE
```

Details that are easy to get wrong and are deliberate here:

- **Dedupe is per call, not per pipeline.** A long-lived pipeline is reused by
  `SyncEngine` across syncs, where a previously seen document may now contain
  edits. A permanent `seen` set would hide those edits forever.
- **Change detection is by chunk hash, before embedding.** An unchanged vault
  costs zero embedder calls on re-sync. Only body chunks are compared;
  attachments never change without their parent.
- **Changed documents are deleted wholesale, then rewritten.** Rewriting in
  place would leave orphaned trailing chunks behind when a document shrinks.
- **Stale vectors force a rewrite even when the text is unchanged.** If an
  embedder is configured and the stored rows carry a different
  `embedding_model_version` — including `""` from before the model was
  available — the document is re-ingested so hybrid search gets vectors. With no
  embedder configured, existing vectors are left alone.
- **Attachment text is indexed under a synthetic source id**,
  `{source_id}#{filename}`. That keeps `UNIQUE(source, source_id, chunk_index)`
  intact while attachment chunks still share the parent `doc_id` for dedupe and
  blob linkage.
- **A flaky embedder never blocks a sync.** `_embed_chunk()` returns
  `(None, "")` on failure and the row is stored lexically.

### Chunking

`SemanticChunker(max_tokens=512)` uses two hard caps — tokens and characters
(default `max_tokens * 4`) — plus an overlap tail copied into the next chunk
(default `min(100, max_tokens // 5)`).

| `doc_type` | Strategy |
|---|---|
| `event`, `contact` | always one chunk, size ignored |
| `email` | email-aware splitting (quoted replies, signatures) |
| `message` | message-aware splitting (chat turns) |
| anything else | paragraph packing, over-long paragraphs sub-split by sentence |

Overlap is applied once, globally, after the strategy produces its raw chunks,
so the token budget accounting stays in one place.

## Storage

`KnowledgeStore` is a `MemoryBackend` implementation (`backend_id =
"knowledge"`) over SQLite with FTS5.

```python
KnowledgeStore(db_path="")     # default: ~/.openjarvis/knowledge.db
```

- One row per chunk. `UNIQUE(source, source_id, chunk_index)` is what makes a
  re-ingest idempotent.
- Columns include the full provenance set (`doc_id`, `title`, `author`,
  `participants`, `participants_raw`, `timestamp`, `thread_id`, `channel`, `url`,
  `doc_type`, `metadata`, `content_hash`, `last_synced`) plus optional
  `embedding` (float32 blob) and `embedding_model_version`.
- `retrieve(query, top_k=5, source=…, doc_type=…, author=…, since=…, until=…)`
  runs FTS5 BM25 with column filters. The query is **tokenised** into words and
  OR-joined as quoted terms, because a plain apostrophe or hyphen would
  otherwise be parsed as FTS5 syntax and turn a match into an empty result.
- `chunk_hashes(doc_id, source_id)` and `embedding_versions(...)` are the
  change-detection primitives the pipeline relies on.
- Handles are opened with `check_same_thread=False` and WAL, so a background
  sync and a foreground query can coexist.

`AttachmentStore` is content-addressed: bytes go to
`{base_dir}/{sha256[:2]}/{sha256}`, metadata to `attachments.db` beside them.
The default base directory is `~/.openjarvis/blobs`. Storing the same bytes
twice updates the `source_doc_ids` list instead of duplicating the file.

## Sync: checkpoints and watermarks

`SyncEngine.sync(connector, cancel_event=...)` wraps a connector's iterator:

```mermaid
sequenceDiagram
    participant E as SyncEngine
    participant C as Connector
    participant P as IngestionPipeline
    participant S as sync_state.db
    E->>S: load checkpoint (cursor, items, last_sync)
    E->>E: sync_started_at = now (UTC)
    E->>C: sync(since=last_sync, cursor=prior_cursor)
    loop every 100 documents
        E->>P: ingest(batch)
        E->>S: checkpoint(cursor, items) — last_sync NOT advanced
    end
    E->>P: ingest(remainder)
    E->>S: checkpoint(..., last_sync=sync_started_at)
```

The watermark rule is the important part:

- **`last_sync` advances only on successful completion.** A progress checkpoint
  saves the cursor and item count so a retry can resume, but never the
  watermark. Advancing it mid-run would permanently skip whatever the failed run
  never reached.
- **`sync_started_at` is captured before the first fetch**, not at the end, so
  items created while the sync was running are still covered by the *next*
  sync's `since` filter.
- **Cancellation preserves the prior watermark.** A cancelled source was not
  exhausted, so it is treated like a failure for watermark purposes.
- **Errors are recorded *and* re-raised.** The checkpoint gets the error string
  for `sync_status()`, and the caller still sees the exception.
- State lives in `~/.openjarvis/sync_state.db`, one row per `connector_id`.

`SyncScheduler` is a daemon thread that calls `run_once()` every
`interval_seconds` (default **3600**) over the connectors added with `add()`.
The first run happens after one full interval, not at startup. `start()`/`stop()`
are explicit; importing the module starts nothing, and a failing connector is
logged per connector rather than ending the loop.

## Retrieval

There are two retrievers because there are two questions.

### `TwoStageRetriever` — cheap recall, optional rerank

Stage 1 pulls `max(recall_k, top_k * 3)` candidates from `KnowledgeStore` by
FTS5/BM25 (default `recall_k=100`). Stage 2 optionally passes them through a
`Reranker`.

`ColBERTReranker` lazily loads `colbert-ir/colbertv2.0`. If `colbert-ai` or
`torch` is not installed it logs once and **returns the BM25 ordering
unchanged** — a missing optional dependency degrades ranking quality, it does
not break retrieval.

### `HybridSearch` — two legs fused

`HybridSearch(store, embedder=None, bm25_weight=0.5, vector_weight=0.5,
rrf_k=60, recall_k=200)` runs a lexical leg and a dense-cosine leg and fuses
them with reciprocal rank fusion:

```
score = bm25_weight / (rrf_k + rank_bm25) + vector_weight / (rrf_k + rank_vector)
```

- With no embedder the vector leg contributes nothing and results are BM25-only
  (`vector_score=0`).
- Ranking is by **rank**, not raw score, so the two legs do not need comparable
  scales.
- `search()` also accepts `person`, `time_range` and `sources` filters, and
  supports an **empty query** for pure metadata lookups ("all mail from X in
  May"). Calendar timeline questions are returned nearest-first; other
  metadata-only fallbacks return the most recent rows.

The query is normalised, never the stored documents: FTS5 punctuation handling
is a property of the index, and rewriting stored text would corrupt the corpus.

## OAuth and tokens

`oauth.py` holds an `OAUTH_PROVIDERS` table. Google is one provider covering
`gdrive`, `gcalendar`, `gcontacts`, `gmail` and `google_tasks`, so **one consent
authorises all five** and tokens are written to every credential file for that
provider.

```bash
jarvis connect gmail      # browser opens, localhost callback catches the code
```

- Redirect URI: `http://{callback_host}:{callback_port}{callback_path}`
  (default `127.0.0.1:8789/callback`).
- Client credentials resolve in order: function argument → stored → environment.
  First-run setup prints the provider's `setup_url` and `setup_hint` and prompts
  for a client ID/secret.
- The token payload includes `client_id`/`client_secret` so a refresh does not
  need a second interactive step.
- Tokens are written with owner-only permissions via
  `security.file_utils.secure_write_json`, under
  `~/.openjarvis/connectors/<connector>.json`.
- `require_access_token()` rejects a token response that is really a client
  registration or an error shape, so a failed exchange cannot be persisted as a
  false success.

`google_auth.py` provides `current_access_token()`,
`refresh_access_token()` and `call_with_refresh()` for adapters that need a
fresh token mid-sync.

## CLI surface

```bash
jarvis connect --list                    # table of sources + status
jarvis connect obsidian --path ~/vault   # filesystem connectors need a path
jarvis connect gmail                     # OAuth flow
jarvis connect --disconnect gmail        # remove tokens
jarvis connect --sync                    # incremental sync of connected sources
jarvis connect obsidian --path ~/vault --sync  # sync one source (with a path)
jarvis deep-research-setup               # detect sources, ingest, open a chat
```

`jarvis connect --sync` runs the same `KnowledgeStore` + `IngestionPipeline` +
`SyncEngine` path as the server's `/v1/connectors/{id}/sync` endpoint. With no
source it syncs every connected connector and skips unconnected ones; with a
source (and `--path` for filesystem connectors) it syncs just that connector.
Checkpoints live in `sync_state.db`, so a second run resumes incrementally.
When no embedding daemon is reachable it indexes lexical-only (BM25) and says
so. Failures are reported per source and exit non-zero.

`jarvis connect <source>` dispatches on the connector's `auth_type`:

- `filesystem` → requires `--path`, then `is_connected()` on that path;
- `oauth` → skip if already connected, otherwise run the browser flow;
- `token` → prompt, save JSON, save tokens;
- anything else → instantiate and report status.

Every branch catches its own exception and prints it, because one broken
connector must not take down the command.

## What this is not

- **Not a sync daemon out of the box.** `SyncScheduler` exists and works, but
  nothing starts it implicitly; a sync happens when a caller runs one.
- **Not semantic-only.** FTS5/BM25 is the always-available leg. Dense retrieval
  requires an embedder (`nomic-embed-text` by default) and is absent offline
  unless the model is pulled.
- **Not cloud-free by accident.** OAuth adapters talk to their provider's API by
  definition. The *index* is local SQLite; the fetch is not.
- **Not a secret store.** Tokens live in per-connector JSON files with
  owner-only permissions — the same files `jarvis connect --disconnect` deletes.
  Nothing here writes to `credentials.toml`.
- **Not the same memory.** See the comparison table at the top: different
  storage, different retrieval, different switches.
