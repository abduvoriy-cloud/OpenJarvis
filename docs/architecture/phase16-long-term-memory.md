# Phase 16: Long-Term Memory Architecture

OpenJarvis 2.0 Phase 16 implements a production-quality long-term memory system
that allows JARVIS to retain, organize, retrieve, update, and use relevant
information across conversations and projects. The system is local-first, uses
no paid APIs or cloud dependencies, and persists across process restarts.

## Architecture Overview

The long-term memory system lives in `src/openjarvis/memory/` and consists of
four layers:

| Layer | Module | Responsibility |
|-------|--------|--------------|
| Storage | `store.py` | Persistent JSONL fact store with dedupe, cross-process locking, TTL expiry, supersede/conflict tracking |
| Intelligence | `intelligence.py` | Conflict-aware write path (`remember`), ranked recall (`rank`), conflict resolution (`resolve`), consolidation |
| Service | `service.py` | Background fact extraction service (`MemoryService`) — runs out of band, never blocks requests |
| Request integration | `request_context.py` | Project-scoped memory retrieval per request (`RequestMemoryProvider`), episode recording (`record_completed_task`) |

### Memory Fact

A `Fact` is a durable memory entry with:

- `text` — the statement
- `source` — provenance ("user", "auto", "doc:…", "coordinator", …)
- `created_at` / `updated_at` — temporal tracking
- `trust` — provenance tier (`auto`, `trusted`, `untrusted`)
- `id` — stable identity for supersede chains and conflict resolution
- `project` — project scope slug (empty = global)
- `kind` — `fact` (current value) or `event` (something that happened)
- `importance` — ranking prior in [0, 1]
- `status` — `active`, `conflicted`, or `superseded`
- `supersedes` / `superseded_by` — bidirectional supersede chain

Only `active` + recallable trust tier facts are injected into prompts.

## Capabilities Implemented

### 1. Persistent user memory

Stable preferences and instructions are stored as `Fact` records with
`source="user"` and `trust="trusted"` (when explicitly vouched for) or
`trust="auto"` (when auto-extracted and scanner-clean). Memory provenance
(`source`, `trust`, `created_at`, `id`) is recorded on every fact. Confidence
is represented by the trust tier and importance field.

### 2. Project-scoped memory

Every fact may carry a `project` slug. Recall (`rank()`) and
`load_configured_facts()` filter by project: with a project selected, only
that project's facts plus global facts are visible; with no project, only
global facts are visible. This prevents cross-project context leakage.

Project scopes are managed via `ProjectStore` (durable JSON registry) and
CLI commands (`jarvis memory project add/list/remove`).

### 3. Episodic memory

Events (`kind="event"`) record something that happened, not a current value.
`is_substantive_event()` requires at least two identifying words so trivial
turns ("hi", "thanks") are not stored. `record_completed_task()` writes an
episode only for verified, successful, multi-step work — a failed or unverified
run is never remembered as a success. Episodes survive across restarts and
respect project scope.

### 4. Temporal memory

Every fact carries `created_at` and `updated_at`. Superseded facts keep their
history via `supersedes`/`superseded_by` chains — nothing is silently
overwritten. TTL ageing (`ttl_days`) expires only `auto` facts older than the
cutoff; `trusted` and `untrusted` facts are never auto-expired, and facts with
unknown age (`created_at == 0`) are kept.

Conflicting facts from different channels are stored as `conflicted` (neither
recalled) and require a human decision via `jarvis memory resolve`.

### 5. Intelligent retrieval

`rank()` scores recallable facts using a weighted sum:

| Signal | Weight | Meaning |
|--------|--------|---------|
| Relevance | 0.55 | Share of query content words in the record |
| Recency | 0.25 | Exponential decay, 30-day half-life |
| Importance | 0.20 | Stored prior in [0, 1] |

Retrieval is project-scoped, filters out conflicted/superseded/untrusted
records, and reports withheld counts so "nothing found" is distinguishable
from "found but withheld". Provenance (source, trust, created_at, id) is
included in all recall output.

`RequestMemoryProvider` combines fact recall with document retrieval from the
storage backend (`tools/storage`) into a single bounded context block per
request.

### 6. Memory lifecycle

- **Update**: `FactStore.update()` modifies a record by id
- **Supersede**: `remember()` marks older values `superseded`, keeping both directions of the chain
- **Archive/conflict**: Cross-channel disagreements are stored as `conflicted`, never deleted
- **Forget**: `jarvis memory forget <query>` removes facts by text match (human-only, confirmation required)
- **Expire**: `jarvis memory expire` removes old `auto` facts by TTL
- **Consolidate**: `jarvis memory consolidate` merges duplicate records, preserving provenance

All destructive operations require explicit user confirmation (`--yes` to skip).

### 7. Reliability

- **Graceful degradation**: Memory is best-effort. A broken store, missing
  scanner, or failed extraction never fails a request
- **No fabricated memories**: Facts are only created from extracted text or
  explicit user statements — never invented
- **No false save claims**: `submit()` failures are logged and swallowed; the
  caller is never told a fact was saved when it wasn't
- **Persistence**: Facts are written to JSONL via atomic temp file + `fsync` +
  `os.replace`, with cross-process file locking. Data survives restarts

## Integration Points

### `jarvis ask` (Phase 16 change)

Previously `jarvis ask` only **read** memory context via
`RequestMemoryProvider`. It now also **writes**: after generating a response
(both agent mode and direct-to-engine mode), the completed exchange is handed
to the background `MemoryService` via `memory_service.submit()` for fact
extraction. This matches the behavior of `jarvis chat` and `jarvis serve`.

Memory is opt-in (`memory.enabled = false` by default). When disabled, no
service is built and no facts are extracted.

### `jarvis chat`

Starts a `MemoryService` on the REPL lifecycle. After each turn,
`publish_completed_exchange()` publishes the exchange to the event bus, which
the service picks up for background extraction.

### `jarvis serve`

Starts a `MemoryService` at server boot. Each completed chat exchange is
recorded via `_remember_exchange()`. The service is stopped on server
shutdown.

## Files Changed

| File | Change |
|------|--------|
| `src/openjarvis/cli/ask.py` | Added MemoryService build/start after model resolution; `memory_service.submit()` after both agent-mode and direct-mode responses; try/except around submit so failures never fail the ask; service stop on cleanup |
| `tests/cli/test_ask_memory_write.py` | New: 10 tests covering memory service lifecycle, submit wiring, best-effort failure handling, end-to-end fact storage, persistence across store reopening |

## Database/Schema Changes

No schema changes. The fact store remains JSONL at
`~/.openjarvis/memory_facts.jsonl` (or `memory.facts_path`). The
`ProjectStore` remains JSON at `~/.openjarvis/memory_projects.json`. Both
formats were already defined in Phase 2–13 and require no migration.

## Tests Executed

All tests run with `PYTHONPATH` pointing at the workspace `src/` directory.

| Test suite | Result |
|------------|--------|
| `tests/memory/` (551 tests) | 551 passed, 11 skipped |
| `tests/cli/test_ask_memory_write.py` (10 new tests) | 10 passed |
| `tests/cli/test_ask_context.py` | Passed |
| `tests/cli/test_ask_e2e.py` | Passed |
| Full test suite | Running in background |

## Performance Measurements

Not yet measured for Phase 16. Memory retrieval is a local, in-process
lexical ranker over the in-memory fact list — no model call is added to the
request path. Fact extraction runs on a background thread and never blocks
the user.

## Known Limitations

1. **`jarvis ask` extraction is best-effort**: The one-shot `ask` command
   starts and stops the memory service per invocation. If extraction takes
   longer than the service stop timeout (2s), the fact may not be stored
   before the process exits. This is acceptable for a one-shot command;
   `jarvis chat` and `jarvis serve` run the service continuously so
   extraction always completes.

2. **Fact recall is lexical, not semantic**: The fact ranker uses content-word
   overlap (lexical relevance), not embedding-based semantic search. Semantic
   retrieval is available for documents via `tools/storage` (FAISS, ColBERT,
   BM25 backends) but requires optional dependencies.

3. **Memory is off by default**: `memory.enabled = false`. Users must opt in
   to fact extraction. This is a privacy-conscious default.

4. **Single-writer enforcement is in-process only**: Cross-process file
   locking serializes concurrent access to the JSONL fact store, but a second
   process can still open the file. This matches the existing design.

## Remaining Work

1. Measure retrieval quality and latency for fact recall under load
2. Consider adding semantic recall for facts (would require embeddings —
   blocked by "no model downloads" constraint)
3. Add `jarvis ask` end-to-end test with a live Ollama instance
4. Cross-process single-writer enforcement for the fact store (T-25)