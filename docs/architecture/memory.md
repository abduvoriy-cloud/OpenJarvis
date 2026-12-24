# Memory: two systems, one name

OpenJarvis has **two unrelated subsystems that both get called "memory"**, and
they live in different packages. Confusing them is the most common source of
"where do I change this?" questions.

| | Automatic long-term memory | Storage & retrieval primitive |
|---|---|---|
| Package | `src/openjarvis/memory/` | `src/openjarvis/tools/storage/` |
| What it stores | short factual statements **about the user** ("prefers concise answers") | arbitrary documents you index |
| Written by | a background extractor after each chat exchange | you, via `memory index` / the `memory_store` tool |
| Read by | the agent, prepended to prompts as facts | `memory search`, `retrieval`, context injection |
| Config | `[memory]` (`enabled`, `backend`, `extraction_model`, `max_facts`) | `[tools.storage]`, `agent.context_from_memory` |
| CLI | `jarvis memory list` / `trust` / `clear` / `forget` / `expire` | `jarvis memory index` / `search` / `stats` |
| Default | **off** (`memory.enabled = false`) | SQLite/FTS5 backend |
| Storage | `~/.openjarvis/memory_facts.jsonl` | `~/.openjarvis/memory.db` |

The rest of this page covers the **retrieval primitive** first (it is the older,
larger subsystem), then the **automatic fact memory**.

---

## Part 1 - The storage and retrieval primitive

The Memory primitive provides **persistent, searchable storage** for documents and knowledge. It enables context injection -- retrieving relevant information from indexed documents and prepending it to prompts so the LLM can answer questions grounded in specific content.

---

## MemoryBackend ABC

All memory backends implement the `MemoryBackend` abstract base class:

```python
class MemoryBackend(ABC):
    backend_id: str

    @abstractmethod
    def store(
        self,
        content: str,
        *,
        source: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Persist *content* and return a unique document id."""

    @abstractmethod
    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        **kwargs: Any,
    ) -> List[RetrievalResult]:
        """Search for *query* and return the top-k results."""

    @abstractmethod
    def delete(self, doc_id: str) -> bool:
        """Delete a document by id. Return True if it existed."""

    @abstractmethod
    def clear(self) -> None:
        """Remove all stored documents."""
```

Three lifecycle methods — `list_documents()`, `forget_documents(query)` and
`expire_documents(ttl_seconds=…)` — are concrete on the ABC and raise
`NotImplementedError` by default. Ageing/erasure is host maintenance, not a
retrieval requirement, so a backend that cannot do it stays usable; the CLI and
the sweep report the missing capability instead of pretending the store is
clean. Only the SQLite backend implements them.

### RetrievalResult

Search results are returned as `RetrievalResult` objects:

```python
@dataclass(slots=True)
class RetrievalResult:
    content: str                  # The document text
    score: float = 0.0            # Relevance score (higher is better)
    source: str = ""              # Originating file path or identifier
    metadata: Dict[str, Any] = field(default_factory=dict)
```

---

## Backend Comparison

| Backend | Registry Key | Index Type | Extra Dependencies | GPU Required | Quality | Speed | Persistence |
|---------|-------------|-----------|-------------------|-------------|---------|-------|-------------|
| **SQLite/FTS5** | `sqlite` | Full-text (BM25) | None | No | Good | Fast | Disk (SQLite) |
| **FAISS** | `faiss` | Dense vector | `faiss-cpu`, `sentence-transformers` | Optional | Very Good | Fast | In-memory |
| **ColBERTv2** | `colbert` | Late interaction | `colbert-ai`, `torch` | Optional | Excellent | Slower | In-memory |
| **BM25** | `bm25` | Term-frequency | `rank-bm25` | No | Good | Fast | In-memory |
| **Hybrid** | `hybrid` | RRF fusion | Depends on sub-backends | Depends | Best | Moderate | Depends |

### SQLite/FTS5 (Default)

The zero-dependency default backend. Uses SQLite's built-in FTS5 extension for full-text search with BM25 ranking.

- **Storage:** Documents stored in a `documents` table with automatic FTS5 indexing via triggers
- **Search:** FTS5 `MATCH` queries with BM25 ranking (more negative rank = better match, converted to positive scores)
- **Query escaping:** Each word is quoted to avoid FTS5 syntax errors
- **Persistence:** Data persists across restarts in `~/.openjarvis/memory.db`

### FAISS

Dense retrieval using Facebook AI Similarity Search. Documents are embedded into vector space and searched via cosine similarity.

- **Index type:** `IndexFlatIP` (inner-product, equivalent to cosine similarity when vectors are L2-normalized)
- **Embedding model:** `all-MiniLM-L6-v2` by default (384-dim, ~22 MB)
- **Deletion:** Soft-delete (documents are marked as deleted but remain in the index)
- **Persistence:** In-memory only -- data is lost on restart

### ColBERTv2

Late interaction retrieval using token-level embeddings with MaxSim scoring. Provides the highest retrieval quality at the cost of higher latency.

- **Scoring:** For each query token, finds the maximum cosine similarity across all document tokens, then sums across query tokens
- **Checkpoint:** `colbert-ir/colbertv2.0` (lazily loaded on first use)
- **Persistence:** In-memory only

!!! warning "Heavy dependencies"
    ColBERTv2 requires `colbert-ai` and `torch`, which are large packages. Install with:
    `uv sync --extra memory-colbert`

### BM25

Classic Okapi BM25 probabilistic ranking function using the `rank_bm25` library.

- **Tokenization:** Lowercase whitespace split
- **Index:** Rebuilt on every `store()` and `delete()` operation
- **Filtering:** Results are filtered to require at least one shared token with the query (handles edge cases where BM25 assigns IDF=0)
- **Persistence:** In-memory only

### Hybrid (RRF Fusion)

Combines a sparse retriever and a dense retriever using Reciprocal Rank Fusion:

$$\text{RRF}(d) = \sum_{i} \frac{w_i}{k + \text{rank}_i(d)}$$

- **Sub-backends:** Any two `MemoryBackend` implementations (e.g., SQLite + FAISS)
- **Over-fetch:** Retrieves `top_k * 3` results from each sub-backend for better fusion
- **Configurable:** RRF constant `k` (default 60) and per-backend weights

```python
from openjarvis.tools.storage.sqlite import SQLiteMemory
from openjarvis.tools.storage.faiss_backend import FAISSMemory
from openjarvis.tools.storage.hybrid import HybridMemory

hybrid = HybridMemory(
    sparse=SQLiteMemory(db_path="memory.db"),
    dense=FAISSMemory(),
    sparse_weight=1.0,
    dense_weight=1.5,  # Weight dense retrieval more heavily
)
```

!!! note "Backward compatibility"
    The old imports (e.g., `from openjarvis.memory.sqlite import SQLiteMemory`) still work via backward-compatibility shims in the `memory/` package, but the canonical location is now `openjarvis.tools.storage.*`.

---

## Chunking Pipeline

Large documents are split into manageable chunks before storage. The chunking pipeline is defined in `tools/storage/chunking.py` (previously `memory/chunking.py`).

### ChunkConfig

```python
@dataclass(slots=True)
class ChunkConfig:
    chunk_size: int = 512      # Maximum tokens per chunk (whitespace-split)
    chunk_overlap: int = 64    # Tokens to overlap between consecutive chunks
    min_chunk_size: int = 50   # Minimum tokens for a chunk to be kept
```

### Chunk

```python
@dataclass(slots=True)
class Chunk:
    content: str               # The chunk text
    source: str = ""           # Originating file path
    offset: int = 0            # Token offset within the original document
    index: int = 0             # Chunk index (0, 1, 2, ...)
    metadata: Dict[str, Any] = field(default_factory=dict)
```

### Chunking Algorithm

The `chunk_text()` function splits text using paragraph boundaries:

1. Split the document on double newlines (`\n\n`) into paragraphs
2. Accumulate paragraphs into the current chunk until `chunk_size` is exceeded
3. When a chunk is full, flush it and keep the last `chunk_overlap` tokens as overlap for the next chunk
4. If a single paragraph exceeds `chunk_size`, split it into fixed-size windows with overlap
5. Discard chunks smaller than `min_chunk_size`

```python
from openjarvis.tools.storage.chunking import chunk_text, ChunkConfig

config = ChunkConfig(chunk_size=256, chunk_overlap=32)
chunks = chunk_text(document_text, source="docs/guide.md", config=config)
```

---

## Document Ingestion

The `tools/storage/ingest.py` module (previously `memory/ingest.py`) handles reading files and directories into chunks.

### File Type Detection

| Extension | Detected Type |
|-----------|--------------|
| `.md`, `.markdown`, `.mdx` | `markdown` |
| `.pdf` | `pdf` |
| `.py`, `.js`, `.ts`, `.rs`, `.go`, `.java`, `.c`, `.cpp`, `.yaml`, `.json`, `.html`, `.css`, ... | `code` |
| Everything else | `text` |

### `ingest_path(path, config=None)`

Ingests a file or directory into chunks:

- **Single file:** Reads the file, detects its type, and chunks the content
- **Directory:** Recursively walks the tree, skipping:
    - Hidden directories (starting with `.`)
    - Common non-content directories (`__pycache__`, `node_modules`, `.git`, `.venv`, etc.)
    - Binary files (images, audio, video, archives, compiled files)
    - Hidden files (starting with `.`)

```python
from pathlib import Path
from openjarvis.tools.storage.ingest import ingest_path

# Ingest a single file
chunks = ingest_path(Path("docs/guide.md"))

# Ingest an entire directory
chunks = ingest_path(Path("./docs/"))
```

### PDF Support

PDF files are read using `pdfplumber`, extracting text from each page and joining with double newlines. This requires the optional `pdfplumber` dependency:

```bash
uv sync --extra memory-pdf
```

---

## Embeddings

Dense retrieval backends (FAISS, ColBERT) require text embeddings. The `tools/storage/embeddings.py` module (previously `memory/embeddings.py`) provides the `Embedder` ABC and a default implementation.

### Embedder ABC

```python
class Embedder(ABC):
    @abstractmethod
    def embed(self, texts: list[str]) -> Any:
        """Embed texts and return a numpy array of shape (n, dim)."""

    @abstractmethod
    def dim(self) -> int:
        """Return the dimensionality of the embedding vectors."""
```

### SentenceTransformerEmbedder

The default embedder wraps the `sentence-transformers` library:

- **Default model:** `all-MiniLM-L6-v2` (384 dimensions, ~22 MB)
- **Output:** NumPy arrays of shape `(n, dim)`

```python
from openjarvis.tools.storage.embeddings import SentenceTransformerEmbedder

embedder = SentenceTransformerEmbedder(model_name="all-MiniLM-L6-v2")
vectors = embedder.embed(["Hello world", "How are you?"])
# Shape: (2, 384)
```

---

## Context Injection

The context injection pipeline retrieves relevant documents and prepends them to the prompt with source attribution. This is defined in `tools/storage/context.py` (previously `memory/context.py`).

### ContextConfig

```python
@dataclass(slots=True)
class ContextConfig:
    enabled: bool = True           # Whether context injection is active
    top_k: int = 5                 # Maximum results to retrieve
    min_score: float = 0.1         # Minimum relevance score threshold
    max_context_tokens: int = 2048 # Maximum tokens of context to inject
```

### `inject_context()`

The main function for context injection:

```python
def inject_context(
    query: str,
    messages: List[Message],
    backend: MemoryBackend,
    *,
    config: Optional[ContextConfig] = None,
) -> List[Message]:
```

How it works:

1. Retrieves results from the memory backend using the query
2. Filters results below `min_score`
3. Truncates to `max_context_tokens` (approximate token count via whitespace split)
4. Formats results with source attribution tags: `[Source: docs/guide.md] The content...`
5. Creates a system message with the formatted context
6. Returns a **new** message list with the context message prepended

```python
from openjarvis.tools.storage.context import inject_context, ContextConfig

config = ContextConfig(top_k=3, min_score=0.2)
messages = inject_context("What is the API?", messages, backend, config=config)
```

### Source Attribution

Context is injected as a system message with clear source tags:

```
The following context was retrieved from the knowledge base. Use it to
inform your response, citing sources where applicable:

[Source: docs/api.md] The API exposes a /v1/chat/completions endpoint...

[Source: docs/setup.md] To configure the API server, edit config.toml...
```

---

## Document lifecycle: ageing and erasure

Indexed chunks are not facts: they live in `memory.db` (`documents` plus the
`documents_fts` index) and have their own human-only commands. Both operations
fail closed, because they delete irreversibly.

### Ageing (`expire-docs`)

```toml
[tools.storage]
document_ttl_days = 30.0   # 0.0 (the default) disables ageing
```

`jarvis serve`, `jarvis ask` and `jarvis chat` call `sweep_document_memory()`
once per run. It does nothing unless the TTL is positive, and never raises: a
broken store must not take down the assistant. `jarvis memory expire-docs`
applies the same rule on demand.

| Condition | Outcome | Why |
|---|---|---|
| `trust = "auto"` and older than the TTL | expired | scanner-clean ingested content ages out |
| `trust = "trusted"` | kept | a person vouched for it |
| `trust = "untrusted"` | kept | retained as audit evidence |
| missing/legacy `trust` | kept | a document with no tier is not assumed safe to delete |
| stored timestamp unreadable (`NULL`, `0`, negative) | kept | unknown age is not "old" |
| `ttl_seconds <= 0` | `ValueError` | "expire everything" must be spelled `clear` |

### Erasure (`forget-docs`)

```bash
jarvis memory forget-docs "old address" --dry-run
jarvis memory forget-docs "old address" --yes
```

`forget_documents(query)` removes every chunk whose **content** contains
`query`, case-insensitively, and returns what it removed. It searches content
only (never `source` or `trust`), refuses a blank query, and removes chunks of
any trust tier — erasure is a user right, not a privilege of the `auto` tier.
`--dry-run` shows the matches; without `--yes` the CLI asks before deleting.

### Backfilling legacy chunks (`retag-docs`)

`jarvis memory index` used to record chunks with no `trust` tier. Strict recall
passes `allow_legacy=False`, so those chunks were stored and paid for but never
returned. They are visible in `jarvis memory documents` as trust `legacy`.
`jarvis memory retag-docs` repairs them without deleting or rewriting content:

```bash
jarvis memory retag-docs --dry-run
jarvis memory retag-docs
```

Each untiered chunk is re-scanned with the writer's own classifier
(`classify_document_trust`): scanner-clean text becomes `auto` and recallable,
flagged text becomes `untrusted` and stays quarantined. The command never
overwrites an existing tier, never changes `content` or `created_at`, and leaves
metadata that is not a JSON object untouched rather than flattening it. It is
idempotent and, like `forget-docs`/`expire-docs`, human-only — not an agent tool.

### Schema and rollback

The lifecycle adds no content table and rewrites no row. At open time the SQLite
backend applies an idempotent migration:

```sql
CREATE TABLE IF NOT EXISTS memory_schema (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_documents_created_at ON documents(created_at);
INSERT OR IGNORE INTO memory_schema VALUES ('documents_lifecycle_version', '1', <now>);
```

Rolling it back is equally additive:

```sql
DROP INDEX IF EXISTS idx_documents_created_at;
DELETE FROM memory_schema WHERE key = 'documents_lifecycle_version';
```

Every document remains; an older release that does not know `memory_schema`
ignores it. `created_at` keeps the Rust backend's **Julian day number**
(`julianday('now')`, ≈2,460,000). Legacy Unix-epoch values are also accepted;
both are decoded by `tools/storage/lifecycle.py`, and anything outside the two
plausible ranges is unknown age. A database whose `documents` table predates
`created_at` is refused with an explicit error instead of being migrated: no
migration can invent an age for rows that never had one. Deletion removes the
`documents` row and its `documents_fts` row in one transaction, so search can
never keep returning a "forgotten" chunk.

`jarvis memory documents` shows the age (`5d`, `<1d`, `?`), trust tier, source
and a preview; `jarvis memory stats` summarises unknown-age and trust counts.

---

## Backend Registration

Memory backends are registered via the `@MemoryRegistry.register("name")` decorator:

```python
from openjarvis.core.registry import MemoryRegistry
from openjarvis.tools.storage._stubs import MemoryBackend

@MemoryRegistry.register("my-backend")
class MyMemoryBackend(MemoryBackend):
    backend_id = "my-backend"

    def store(self, content, *, source="", metadata=None) -> str: ...
    def retrieve(self, query, *, top_k=5, **kwargs) -> list: ...
    def delete(self, doc_id) -> bool: ...
    def clear(self) -> None: ...
```

The default backend is configured in `~/.openjarvis/config.toml`. Storage settings live under `[tools.storage]`, and context injection is controlled by `agent.context_from_memory`:

```toml
[agent]
context_from_memory = true

[tools.storage]
default_backend = "sqlite"
db_path = "~/.openjarvis/memory.db"
context_top_k = 5
context_min_score = 0.1
context_max_tokens = 2048
chunk_size = 512
chunk_overlap = 64
```

!!! note "Backward compatibility"
    The `[memory]` TOML section is still accepted as a backward-compatible alias for `[tools.storage]`. The old `context_injection` field is automatically migrated to `agent.context_from_memory` at load time.

---

## Part 2 - Automatic long-term memory (facts)

This is the part implemented in `src/openjarvis/memory/`. Nothing above
describes it: there is no `MemoryBackend`, no embedder, and no chunking. It is
a small, deliberately narrow feature that extracts durable statements about the
user from a conversation and stores them so a later session can recall them.

It is **off by default**. Enabling it means the assistant starts remembering
things about you across sessions.

```toml
[memory]
enabled = true                # opt in; false by default
backend = "local"             # fact-store backend ("local" = on-disk JSONL)
extraction_model = ""         # "" = use the active chat model
max_facts = 1000              # cap; the OLDEST facts are evicted past it
facts_path = "~/.openjarvis/memory_facts.jsonl"   # the default
ttl_days = 0.0                # expire auto facts older than this; 0 = never
```

`[memory]` is not a separate config object: `load_config` applies the section
onto `tools.storage`, so these five fields sit next to `default_backend`,
`db_path` and the context-injection knobs. That is a historical accident of the
`[memory]` → `[tools.storage]` alias, but it is why the two subsystems share a
config block while sharing no code.

### How a fact is produced

```mermaid
graph LR
    X["Completed chat exchange"] --> EV["CHAT_EXCHANGE_COMPLETED<br/>event"]
    EV --> Q["MemoryService queue<br/>(background thread, 256)"]
    Q --> EX["Fact extractor<br/>(user text only)"]
    EX --> TS["Per-fact injection scan"]
    TS --> AUTO["trust=auto<br/>(recallable)"]
    TS --> QUAR["trust=untrusted<br/>(quarantined)"]
    AUTO --> J["~/.openjarvis/memory_facts.jsonl"]
    QUAR --> J
```

1. `jarvis serve` / `jarvis chat` publish `CHAT_EXCHANGE_COMPLETED` with the
   user and assistant text.
2. `MemoryService` enqueues it on a dedicated daemon thread, so extraction never
   blocks a request. The queue holds 256 jobs; a full queue **drops** the
   exchange rather than blocking or growing.
3. The **user's text only** is scanned for prompt injection. The assistant's
   message is not sent to the extractor at all, so the model cannot promote its
   own output into a remembered fact.
4. A **high or critical** finding skips the whole exchange. Lower-severity hits
   (a quoted shell one-liner, a role-delimiter fence in a code discussion) are
   ordinary developer traffic: the exchange is still extracted, and each
   resulting fact is scanned individually.
5. The extractor asks a small local model for durable, user-specific facts under
   200 characters. It is told to ignore the assistant turn, quoted or
   attributed speech, pleasantries, questions, and one-off task details, and
   bare arithmetic is dropped on the way out — "what is 48*37" must not become
   "the user's number is 1776".
6. Clean facts are stored as `trust="auto"`. Facts whose own text trips the
   scanner are stored as `trust="untrusted"` — kept for audit, never injected.

Extraction is best-effort by design: any failure (dropped engine connection,
timeout, `BrokenPipeError` when the client went away, unparseable model output)
degrades to "no facts" and the worker keeps running.

### Fact shape and trust

```python
@dataclass(slots=True)
class Fact:
    text: str
    source: str = ""          # "auto", "review", …
    created_at: float = 0.0
    trust: str = ""           # "", "auto", "trusted", "untrusted"
```

Trust is a **binary gate on recall**, not a weight:

| `trust` | Written by | Placed in a prompt? |
|---|---|---|
| `auto` | the extractor, scanner-clean | **yes** |
| `trusted` | you, via `jarvis memory trust <#>` | **yes** |
| `untrusted` | the extractor, scanner flagged | **no** — retained for audit only |
| `""` (legacy) | older versions / hand-edited files | **no** — fails closed |

`Fact.trusted_for_recall` is the single predicate, and unrecognised values fail
closed rather than becoming prompt input. There is **no** "recalled with lower
weight" tier: a quarantined fact is either reviewed and promoted, or it stays
out of every model-facing path. `jarvis memory list` marks quarantined rows
with ⚠.

Trust is not the only gate. Two active, trusted rows can still contradict each
other, for example when a fact was written by `record`, imported, or edited by
hand instead of going through the conflict-aware write path. Request retrieval
therefore re-runs the same conservative "one subject, two values" comparison on
the rows it is about to inject. A contradictory pair is withheld from the fact
block and rendered under a *conflicting remembered records* heading that tells
the model to ask which value is current; the pair is counted in `withheld` and
`conflicts` so the X-Ray distinguishes it from an empty index. Records about
different subjects ("plant-a is 42 MW", "plant-b is 50 MW") are not conflicts
and are both kept.

### Managing facts

```bash
jarvis memory list          # numbered facts with source and trust
jarvis memory trust 3       # promote fact #3 (1-based) after reading it
jarvis memory clear         # delete all facts; prompts unless --yes
```

!!! warning "`jarvis memory stats` is not about facts"
    `stats` (and `index`/`search`) operate on the **retrieval** backend from
    Part 1 — documents in `memory.db`. It reports `Documents`, not facts, and
    therefore says nothing about the fact store. `list`/`trust`/`clear` are the
    fact commands.

`trust` refuses to promote a fact that is already recallable, and
`promote_reviewed()` re-checks the text it was given, so a concurrent write
between `list` and `trust` cannot promote a different fact than the one shown.

The store is one JSON object per line at `~/.openjarvis/memory_facts.jsonl` (or
`memory.facts_path`). Plain text on purpose: readable, greppable, editable,
easy to back up.

- Writes rewrite the file through a uniquely named temp file, `fsync`, then
  `os.replace` — never a partial file. On Windows the replace and the read both
  retry briefly, because another handle (an editor, a `jarvis` process) makes
  the rename fail for one syscall.
- A cross-process file lock (`.lock` beside the JSONL) serialises
  load → modify → flush, because `jarvis serve` and `jarvis chat` may both be
  running. `threading.Lock` alone would only cover one process.
- Duplicate text is skipped case-insensitively. A later hostile derivation of
  an existing fact **downgrades** it to `untrusted`; the reverse promotion
  requires explicit human review.
- `max_facts` evicts the **oldest** entries, so recent memory survives.

### Lifecycle: ageing and erasure

Facts accumulate, so the store needs a way to shed what no longer applies and to
honour "forget that". Both operations live on `FactStore` and both **fail
closed**, because they run unattended and delete irreversibly.

#### Ageing (`expire`)

```toml
[memory]
ttl_days = 30.0   # 0.0 (the default) disables ageing entirely
```

`MemoryService` converts `ttl_days` to seconds and calls
`FactStore.expire(ttl_seconds=...)` **once at `start()` and once per background
pass**, before the exchange is scanned or extracted. A quiet install therefore
still ages out facts; a dropped or empty exchange does not pause the clock.

```bash
jarvis memory expire            # uses [memory] ttl_days
jarvis memory expire --days 30  # or an explicit age for this run
jarvis memory expire --days 30 --dry-run   # show, remove nothing
```

Three rules make unattended deletion safe:

| Condition | Outcome | Why |
|---|---|---|
| `trust = "auto"` and older than the TTL | **expired** | the extractor's own guesswork ages out |
| `trust = "trusted"` | kept | a person vouched for it |
| `trust = "untrusted"` | kept | retained as audit evidence |
| `created_at <= 0` (no timestamp recorded) | kept | unknown age is not "old" |
| `ttl_seconds <= 0` | `ValueError` | "expire everything" must be spelled `clear` |

The cutoff is exclusive: a fact exactly on the boundary survives, and only a
strictly older one expires. Ageing is not silent — the count is logged — and it
is best-effort: a store that only implements the original four methods inherits
the `NotImplementedError` stub, which the service logs once and then ignores, so
extraction is never lost to a missing capability.

#### Erasure (`forget`)

```bash
jarvis memory forget berlin --dry-run   # show matches, remove nothing
jarvis memory forget berlin             # prompts for confirmation
jarvis memory forget berlin --yes       # no prompt
```

`forget(query)` removes every fact whose **text** contains `query`,
case-insensitively, and returns what it removed. It is deliberately narrow:

- only `text` is searched — never `source` or `trust`, so a metadata label can't
  be used as a deletion selector;
- a blank or whitespace-only query raises `ValueError` instead of matching the
  whole store, so a shell quoting mistake cannot erase your memory;
- it removes facts of **any** trust tier. Erasure is a user right, not a
  privilege of the `auto` tier; a quarantined fact holding a stale address is
  exactly what you asked to forget.

Both `forget` and `expire` are **human-only CLI commands**. Neither is exposed as
an agent tool: a model must not be able to delete durable memory about the
person it is talking to. `jarvis memory list` shows an `Age` column (`5d`,
`<1d`, or `?` when the timestamp is unknown) so you can see what a TTL would
claim before you set one.

### What this is not

- **It is not retrieval.** Facts are not searched by query: every recallable
  fact is appended to the system prompt, newest first, until the token budget
  runs out. There is no lexical or semantic ranking of facts. (Documents from
  Part 1 *are* retrieved by query.)
- **It is not on when you don't ask.** `memory.enabled = false` means no
  service, no extraction, and no fact loading — `load_configured_facts()`
  returns `[]` and `resolve_memory_facts()` reports nothing.
- **It is not the retrieval backend.** `agent.context_from_memory` controls
  document retrieval from `[tools.storage]`; `memory.enabled` gates fact
  extraction *and* fact recall. They are independent switches, and setting one
  does not imply the other.

For the user-facing walkthrough (what gets remembered, how to inspect and
delete it), see [the user guide](../user-guide/memory.md).
