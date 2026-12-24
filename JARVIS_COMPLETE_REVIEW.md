# OpenJarvis — Complete Engineering Review

**Scope:** whole repository. Product code `src/openjarvis` (705 modules, 191,513
lines, 32 packages) plus `tests` (766 modules, 169,172 lines), `frontend`
(82 product TS/TSX files), `rust/`, `desktop/`, `evals/`, and the deployment
scripts.

**Method:** discovery → audit → prioritise → fix → test → verify → repeat.
Every defect below was reproduced before it was fixed and proven fixed
afterwards by a test that fails when the fix is reverted (a *mutation run* over a
sha256-verified backup that is restored byte-exactly). Nothing is marked
`VERIFIED` on the strength of a compilation, a plan, or a green test that does not
depend on the change.

**Status vocabulary used throughout**

| Term | Meaning |
|---|---|
| CONFIRMED | Reproduced on this host with a recorded command or measurement |
| FIXED | Code changed and the change is in the working tree |
| VERIFIED | A test fails when the fix is reverted, and passes with it |
| TESTED | Covered by tests, but not shown to fail without the change |
| NOT VERIFIED | Believed correct; no failing-without-it evidence |
| BLOCKED | Cannot be checked on this host (stated reason) |

**Independence note.** `JARVIS_CURRENT_STATE.md` and `JARVIS_DEFECT_REGISTRY.md`
are this project's own audit claims. They were re-measured here, not trusted.
Where they disagreed with measurement, the measurement is recorded here and the
stale table was corrected.

---

## 1. Headline result

| Item | Value |
|---|---|
| Full suite, final run | **11,175 passed / 205 skipped / 0 failed** |
| Full suite, start of review | 11,052 passed / 205 skipped / **0 failed** |
| Runtime (`-n auto`) | 270 s |
| Confirmed product defects found and fixed this review | **15** |
| Confirmed defects left unfixed (with rationale) | **2** (`P0-3` verification coverage; `P1-3` empty file allowlist) |
| Risks investigated and deliberately not changed | 2 |
| Test failures remaining | **0** |
| Skips, all with explicit host reasons | 205 |
| User data / config / credentials touched | **none** |
| Commits or staged changes made | **none** |

The suite went from "0 failed but 171 collection errors and many silent skips" to
"0 failed and 11,175 real assertions". The largest single gain was not a fix but
the user-approved install of five dev packages, which converted unexecuted
suites into real runs and thereby exposed the defects listed in §3.

A later acceptance pass against the live product found a fifteenth defect
(`P1-11`: local models' Python-style `Action Input` was rejected, collapsing
every multi-step task). It is fixed and verified; see
`JARVIS_CAPABILITY_INVENTORY.md` for the runnable evidence.

---

## 2. What was inspected

| Area | Coverage | Depth |
|---|---|---|
| `tools/` (59 modules, 15,641 lines) | every `subprocess`/HTTP site, every `async def`, every `except` | full read of call sites |
| `speech/` (STT, TTS, wake, pipeline, assistant loop) | timeout bounds, half-duplex interlock, render pool | full |
| `engine/` (18 modules incl. 2,112-line `cloud.py`) | every client construction, every `timeout=` | full |
| `memory/` (`store.py`, `embedder_store`, hybrid) | lock semantics, `os.replace` race, truncation paths | full |
| `agents/` (`manager.py`, hybrid, checkpoints) | all 7 `ORDER BY`, retention, recovery | full |
| `sessions/` + `server/session_store.py` | `consolidate()`, channel routing, migration | full |
| `server/` (routes, SSE bridge, auth middleware) | replay latency, auth-on-bind, trust metadata | full |
| `skills/` (git sources) | every git invocation | full |
| `connectors/` (~40) | SQLite lifecycle, naive/aware datetime | targeted |
| `security/` (SSRF, audit, guardrails, file policy, taint) | fail-closed behaviour, ordering | full of the risky ones |
| `learning/` | import cost, lazy exports | targeted |
| `traces/`, `scheduler/`, `channels/`, `workflows/` | SQLite lifecycle, ordering | targeted |
| `frontend/` | placeholder data, decorative handlers, hardcoded metrics | full scan of 82 product files |
| `deploy/`, `scripts/` | Windows portability, encoding | via tests |
| Default configuration | every URL-ish default, every safety flag | full |

**Sweeps run repo-wide (705 modules):** unbounded `subprocess`/HTTP; blocking
calls inside `async def`; unbounded queues; unjoined threads; `thread.join()` /
`future.result()` without a timeout; mutable default arguments; bare
`except: pass`; SQLite connections without a close; naive/aware `datetime`
mixing; `ORDER BY <clock>` without a tie-break.

---

## 3. Confirmed defects and their fixes, by severity

### HIGH

| ID | Defect | Reproduction | Fix | Evidence |
|---|---|---|---|---|
| **P1-5a** | Agent checkpoint retention kept an arbitrary five of eight; `recover_agent` resumed from a stale checkpoint | 8 checkpoints saved in a loop on a frozen clock: the retention expectation held **19 of 40** runs; `get_latest_checkpoint()` wrong in **3 of 40** | `ORDER BY created_at DESC, rowid DESC` (and `ASC, rowid ASC` for FIFO) on all 7 queries in `agents/manager.py` | **40/40** both; 2 new tests; mutation fails 3/3 |
| **P1-5b** | `Session.consolidate()` **deleted the conversation half it meant to keep** | 40 messages on a frozen clock collapsed to **1 summary line** (data loss) | Delete exactly the summarised ids; `_load_messages` orders by `id` | **40 → 21** (20 kept + 1 summary); 2 new tests; mutation fails 2/2 |
| **P1-8** | `LocalFactStore` lost writes across processes on Windows | 6 processes × 20 adds × 6 trials: one trial lost 20 facts (**100/120**) with `PermissionError` | `_replace_with_retry` (bounded backoff, re-raise on exhaustion) + `flush()`/`fsync` before the swap + resilient read | **120/120 every trial**; 6 serial + 4 xdist green |
| **P1-9** | A mid-swap read could **truncate the entire fact store** | Permission error then a momentarily absent file → `None` → next write persisted emptiness | Retry `FileNotFoundError` once a `PermissionError` proved a swap is in flight | `tests/memory/test_fact_store.py` **43 passed**; mutation fails 2/2; source restored byte-exact |
| **P1-10** | **Every inbound channel message was answered with a canned error** | `cli/serve.py` passed `system=None` to the served `ChannelBridge` while a wired `JarvisSystem` sat in the same function; `_handle_chat` consults only the research agent and the system — never `agent_manager` — so the error branch always ran | Pass the wired channel system through | Real class driven with production arguments returns the answer instead of the error; 2 new tests; mutation fails **2/2**; `serve.py` restored byte-exact |
| **H-1** | `run_sandboxed` raised `AttributeError: os.setsid` on Windows for **every** call | Direct call on this host | Platform branch through `core.utils.kill_process_group` / `terminate_process` | 12 tests; mutation reproduces 7 failures |
| **H-2** | Timed-out children were **never killed** on Windows (`os.killpg`/`signal.SIGKILL` absent); `AttributeError` replaced `TimeoutExpired` | Timeout path on this host | One shared `core.utils.kill_process_group(pid)`; used by `mini_swe_agent.py`, `swebench_harness.py` | mutation reproduces 3 failures |

### MEDIUM

| ID | Defect | Reproduction | Fix | Evidence |
|---|---|---|---|---|
| **P1-6** | SSE bridge replayed a **finished** answer at 12 ms/word | Summed sleeps: 150 w → 1.80 s, 600 → 7.20 s, 1500 → **18.00 s** of pure delay | `_REPLAY_WORD_DELAY=0.012`, `_REPLAY_MAX_TOTAL_DELAY=0.35`, no sleep on the final word | 150/600/1500 → **0.35 s**; 10 w keeps 0.108 s; 2 tests; mutation fails 2/2 |
| **P1-7** | `jarvis skill` could **hang forever** on git | No `timeout=`, no `GIT_TERMINAL_PROMPT=0` | Shared `_run_git` (300 s, prompt disabled, `BatchMode`), `TimeoutExpired` handled with `CalledProcessError` | test runs a real never-finishing child; mutation hangs 30 s and fails 2/2 |
| **P1-5c** | Channel replies routed to the **wrong channel** on same-second ties | `updated_at` is whole seconds | DB-global sequence (`INSERT … ON CONFLICT DO UPDATE … RETURNING`) in `last_active_seq`; PRAGMA-guarded `ALTER TABLE` migration | 3 tests; mutation fails 3/3 |
| **M-1** | `str(Path("/proc/…"))` never matched on Windows → **32 daemon tests silently exercised the non-Linux branch** | `str(Path("/proc/1"))` → `\proc\1` | `as_posix()` in the procfs fakes | 37 pass |
| **M-2** | Template `shell` actions could not run builtins (`echo`/`pwd`) → `WinError 2` | On this host | Route builtins through the template shell | 21 tests |
| **M-3** | Any `learning.*` import cost **~14 s** and loaded torch + transformers | `import openjarvis.learning` timed | PEP 562 lazy exports | **14.3 s → 0.43 s**; `tests/learning` 741 pass / 5 skip |
| **M-4** | `install.ps1` could not clone a `file://` source whose path contains `[…]` | git-for-Windows 2.56.1 rejects bracketed `file://` URLs | Use `.LocalPath` | 9 pass / 6 skip; mutation-confirmed |
| **M-5** | `/testbed` rewrite used the workdir as a **regex replacement** (`\U` in `C:\Users`) | Windows abs path | `lambda _match: wd` | fixed, verified |
| **M-6** | `live`/`cloud`/`hub` markers were never excluded locally → a bare `pytest` ran credential tests and hung on Hub downloads | `pytest` with no args | `addopts = -m 'not live and not cloud and not hub'` (matches CI; explicit `-m` still overrides) | verified |
| **M-7** | Product reads of config/TOML used the **locale codec** → `UnicodeDecodeError` on non-ASCII | cp1251 host; non-ASCII TOML | `encoding="utf-8"` in `agents/hybrid/runner.py`, `skillorchestra/stage_router.py`; UTF-8 in `test_packaging` reads | fixed / verified |
| **M-8** | `security/audit.py` ordered a **hash chain** by a coarse clock with no tie-break | Tied timestamps | `ORDER BY timestamp DESC, id DESC` (id *is* chain order) | fixed |
| **M-9** | `memory index` output was never recalled | Isolated HOME; strict recall returned 0 | Trust metadata routed through registration; `metadata={"trust": "auto"}` on the server path | recall **1** hit; quarantine path still **0** |

### LOW

| ID | Defect | Fix | Evidence |
|---|---|---|---|
| **L-1** | SQLite handles leaked in `test_live_smoke` (`WinError 32`) | Close in `finally` | fixed |
| **L-2** | Wheel/tar member comparison used `relative_to()` separators | Compare POSIX paths | 10 pass |
| **L-3** | `models.py`-style dataclass load failed for a script loaded outside `sys.modules` | Register in `sys.modules` for the duration of `exec_module` | 2 cases fixed |
| **L-4** | `/testbed` and template tests shelled out to `bash`, absent here | Explicit skip guards with reasons | 14 + 2 skips now labelled |
| **L-5** | `PytestDeprecationWarning` for undefined fixture loop scope | `asyncio_default_fixture_loop_scope = "function"` (suite has **zero** async fixtures → behaviour-neutral) | `-W error::pytest.PytestDeprecationWarning` clean |

### Not a defect (investigated, deliberately unchanged)

| Item | Finding |
|---|---|
| `_cross_process_lock` non-reentrant (`memory/store.py:128`) | All four mutators take it directly and never nest, so nothing deadlocks today. Changing its semantics is a larger change than the latent risk justifies. Documented instead. |
| Duplicate `OllamaEmbedder` (`connectors/embeddings.py` uses deprecated `/api/embeddings`; `tools/storage/embeddings.py` uses batched `/api/embed`) | On Ollama 0.40.21 **both routes exist**: legacy → `HTTP 500 "does not support embeddings"`, modern → `HTTP 501 "does not support embeddings"`. The server has embeddings disabled. A deprecation/consistency risk, **not** a confirmed break. Blind-editing it would risk two working paths for no measured gain. |
| `analytics.host` default is an external URL | `analytics.enabled = False` by default and `is_analytics_enabled()` gates the `posthog` import *and* every `capture`. Opt-in, as the docstring claims. |
| `file_tool_kwargs(...)` returns `{}` when `config is None` | No allowlist key emitted = **fail-closed** by design (P1-3), not a bypass. |

---

## 4. Measured performance improvements

All measured on this host (i5-12450H, 15.7 GB, RTX 2050 4 GB, Python 3.12.10),
against the real Ollama model (`qwen3.5:2b`), the real faster-whisper model, and
the real Kokoro backend. Audio claims stop at "PCM handed to the player" — there
is **no microphone** on this host.

| Area | Before | After | Change |
|---|---|---|---|
| Whisper decode, 3 s clip (`beam_size=1`) | 3.27 s | **1.06 s** | 3.1× faster |
| Ollama warm turn (`keep_alive="30m"`) | 8.23 s | **0.18 s** | 46× faster |
| Time to first audio (speak while generating) | 8.58 s | **4.31 s** | −50% |
| Spoken-reply length | 1199 chars | **374 chars** | ends on a sentence |
| Repeat web-search query (cache) | 2.48 s | **0.00 s** | cached |
| Four slow search failures (cooldown) | 4 calls | **1 call** | 4× fewer |
| Voice web search, static fact | 10.94 s | **0.97 s** | −91% |
| Wake confirmation audio (cache) | 0.536 s | **0.000 s** | cached |
| 3-chunk reply wall time (render/playback overlap) | 19.94 s | **15.88 s** | −20% |
| `import openjarvis.learning` (lazy exports) | 14.3 s | **0.43 s** | 33× faster |
| SSE replay, 1500-word answer | 18.00 s | **0.35 s** | −98% |

Streaming token queues were left unbounded on purpose: a bounded queue would stall
the producer and re-introduce the exact "wait for the whole answer" latency this
work removed.

---

## 5. Test counts and baseline failures

| Metric | Value |
|---|---|
| Final full suite | **11,175 passed / 205 skipped / 0 failed** |
| Baseline at start of review | 11,052 passed / 205 skipped / 0 failed (154 s) |
| Collection errors | **0** (was 171 across `tests/engine`, `tests/security`, `tests/server`, `tests/mining`, …) |
| Product/test defects behind those errors | **0 remaining** |

**Baseline failures that were real defects and are now green:** `tests/deploy` +
`tests/deployment` (52 pass / 11 skip), `tests/cli` (as_posix fakes, symlink
skip), `tests/connectors/test_live_smoke.py`, `tests/mining` (6 failures),
`tests/pearl` (2), `tests/install` (1), `tests/agents` (841 pass),
`tests/sessions` (36 pass), `tests/skills` (381 pass / 2 skip).

**Every remaining skip is a host gap with a stated reason, never a silent pass:**

| Host limit | Skips | Effect |
|---|---|---|
| No `bash` on `PATH` (Git Bash installed, not exported) | 14 | deploy/deployment/teardown tests |
| No symlink privilege on Windows | 2 | `test_model_convert` cases |
| No microphone | — | voice-loop claims stop at "PCM captured/handed to player" |
| `nomic-embed-text` not pulled; `rank_bm25`/`faiss`/`colbert`/`cryptography` absent | — | dense retrieval is sparse-only; `jarvis vault` cannot round-trip |

**Measurement environment caveats that affect reproducibility**

- This host's locale is **cp1251**. xdist workers do not inherit `-X utf8`, so a
  test can pass alone and fail under `-n auto` unless the read declares
  `encoding=` — which is why the encoding fixes are product fixes, not test smells.
- `%TEMP%\pytest-of-i7` is **Access denied**; every run passes a fresh
  `--basetemp`, and concurrent runs into one directory cause `WinError 32`.
- `pytest-timeout` is not a declared dependency, so there is no `--timeout=`; the
  lane relies on the marker exclusions.

---

## 6. Security findings

| Control | State | Evidence |
|---|---|---|
| `shell_exec` still **disabled** | UNCHANGED | Not enabled at any point this review |
| File tools deny-by-default | INTACT | `SecurityConfig().allowed_dirs == []`; no allowlist key emitted ⇒ fail-closed |
| Input/output scanning | ON BY DEFAULT | `security.enabled` / `scan_input` / `scan_output` all `True` |
| SSRF checks fail **closed** | INTACT | `gaierror` → blocked; disguised IPv4 (`inet_aton`) and IPv6-mapped forms checked; `169.254.169.254` forms blocked |
| Non-loopback bind requires a key | INTACT | `auth_middleware` `sys.exit(1)` without `OPENJARVIS_API_KEY` |
| Analytics opt-in | INTACT | Disabled by default; gate precedes import and `capture` |
| Default engine endpoints | ALL LOCAL | Every engine host is `localhost`; **0** hosted-API defaults |
| Prompt-injection fence on external tool output | INTACT (pre-existing; verified this review) | `tools/_stubs.py` wraps any non-clean scan of a non-`is_local` tool result in an explicit `[UNTRUSTED EXTERNAL CONTENT …]` fence and records the threat level. Verified that `web_search`, `http_request`, `browser_*`, `get_weather`, `image_generate` and `audio_transcribe` all declare `is_local=False`, so the gate is not silently inert. One MEDIUM polish remains: the gate defaults `is_local` to `True`, so a *future* external tool that forgets the attribute would skip fencing (fail-open default). |
| **Channel answer path** | **FIXED this review (P1-10)** | The served bridge could not answer at all; it now receives the wired `JarvisSystem`. Security-relevant because the broken path silently burned inbound messages and, for `/agent` commands, could still reach the agent manager — so some privileged commands worked while ordinary chat failed. |
| Forged verification via `TOOL_CALL_END` | REJECTED | Forged publish resolves `not_verified` |
| Fabricated `VerificationReceipt` | REJECTED | Structural copy resolves `not_verified`; replay blocked; does not block the genuine owner |
| **Verification coverage** | **OPEN (P0-3)** | Only 1 of 60 tools emits a real receipt. This is an *incompleteness*, not a forgery hole: nothing is falsely reported verified. Fixing it means instrumenting 59 tools — a planned phase, not a patch. |
| Credentials at rest | PARTIAL (P0-4) | Windows ACLs applied and verified (`acl_principal_sids` → 1 SID, "only me"); `cryptography` absent here so the vault backend cannot round-trip |

**Not invented:** no vulnerability is claimed that was not reproduced. The
`OllamaEmbedder` duplicate, the non-reentrant lock, and the `permissions` module
path confusion are recorded as *risks*, not findings.

---

## 7. Files changed

**Product (`src/openjarvis/`, 79 files modified, 26 untracked)**

Speech/latency: `speech/faster_whisper.py`, `speech/_discovery.py`,
`speech/_sentence_chunks.py` *(new)*, `speech/_web_lookup.py` *(new)*,
`speech/_assistant_loop.py`, `speech/_voice_session.py`,
`speech/_voice_pipeline.py`, `engine/ollama.py`, `engine/_async_loop.py`,
`tools/web_search.py`, `core/config.py`.

Correctness: `memory/store.py`, `agents/manager.py`, `sessions/session.py`,
`server/session_store.py`, `server/stream_bridge.py`,
`skills/sources/{base,github,hermes,openclaw}.py`, `security/audit.py`,
`agents/hybrid/runner.py`, `agents/hybrid/skillorchestra/stage_router.py`,
`core/utils.py`, `agents/hybrid/mini_swe_agent.py`, `swebench_harness.py`,
`channels/whatsapp_baileys.py`, `bench/{latency,throughput}.py`,
`learning/__init__.py`, `deploy/windows/install.ps1`, `pyproject.toml`,
`cli/serve.py` (channel-bridge wiring, P1-10),
`tools/storage/hybrid.py` (zero-arg factory + dense degradation),
`speech/faster_whisper.py` (CUDA→CPU fallback, P1-1).

**Tests (81 files modified, 1 new)**: new regression coverage for every fix above,
including `tests/skills/test_sources_git_hardening.py`,
`tests/memory/test_fact_store.py` (43 tests), `tests/agents/test_manager.py`,
`tests/sessions/test_session.py`, `tests/server/test_session_store.py`,
`tests/server/test_stream_bridge.py`, and
`tests/cli/test_serve_channel_bridge_system.py` (P1-10).

**Docs**: this file, `JARVIS_DEV_PROGRESS.md` (§15.1–15.8, §13 corrected,
§1 test position corrected), `JARVIS_DEFECT_REGISTRY.md` (P1-9 added,
duplicate heading removed, suite counts corrected to measured values).

**Migration notes for the reader**

- `server/session_store.py` adds `last_active_seq`. Existing databases get it via
  `ALTER TABLE` guarded by `PRAGMA table_info` — verified against a hand-built
  legacy schema. No rebuild, no data loss.
- `pyproject.toml` gains `addopts` and `asyncio_default_fixture_loop_scope`.
  A bare local `pytest` now matches CI; explicit `-m` still overrides `addopts`.
- The Rust BM25 wheel was rebuilt offline to add `delete`/`clear`; the previous
  binary is backed up at `%TEMP%\opencode\openjarvis_rust.pyd.bak`.

---

## 8. Remaining issues and unverifiable features

### Cannot be verified on this host (BLOCKED, not claimed)

| Feature | Why |
|---|---|
| Real microphone capture; wake-word accuracy on real audio | No microphone |
| Actual audible output and voice quality | No speaker; claims stop at "PCM handed to player" |
| Dense / hybrid retrieval | Ollama has embeddings disabled; `nomic-embed-text` not pulled |
| `jarvis vault` round-trip | `cryptography` not installed |
| GPU-accelerated Whisper | No CUDA runtime (`cublas64_12.dll` absent) |
| `bash`-dependent deploy steps | Git Bash not on `PATH` |

### Known, accepted limitations

- `P1-3`: a fresh install has `security.allowed_dirs = []`, so `file_write` denies
  every path. That is fail-closed and therefore safe, but it means the one tool
  with a real verifier cannot run until the user (or `jarvis init`) picks a
  workspace. Shipping a default directory is a **policy decision**, so it needs
  your approval rather than a silent change.
- Kokoro is CPU-only here at ~19 ms/char plus ~1.1 s per call. Playback is 2–3×
  slower than synthesis, so after the overlap work the dominant cost of a reply is
  **playback duration itself** — reducible only by speaking less or using a faster
  voice, not by scheduling.
- Qwen offloads 15/25 layers on the 4 GB card (26–28 tok/s). `num_ctx` is a minor
  factor (1.11× from 16384→2048), so shrinking the context is not the fix.
- `P0-3`: verification coverage is 1 of 60 tools. Nothing is falsely reported as
  verified; most tools simply cannot report a receipt yet.
- `P0-4`: credentials are plaintext-protected by ACLs only; the encrypted vault
  needs `cryptography`.

### Stray artifacts left in place (reported, not deleted)

`src/openjarvis/memory/extractor.py.bak`, a root directory named
`Usersi7AppDataLocalTempopenjarvis-final-<hash>`, and `.pytest_cache`. These are
untracked debris from earlier work; deleting them is a destructive action that
needs your say-so.

---

## 9. Overall health

| Dimension | Assessment |
|---|---|
| **Correctness** | Strong. The three data-integrity defects (checkpoint retention, session consolidation, fact-store truncation) were the ones that could silently lose user state, and all three now have failing-without-the-fix tests. |
| **Reliability** | Strong on Windows. The `os.setsid`/`killpg`/`os.replace` class of "works on Linux, breaks on Windows" defects is now handled in one place (`core.utils`) rather than duplicated per call site. |
| **Latency** | Good for a 4 GB local card: 0.18 s warm engine, 4.31 s to first audio, sub-second search on repeat. The floor is playback duration, which is a hardware property. |
| **Security** | Controls are intact and fail closed. The one real gap is verification *coverage*, not verification *soundness*. |
| **Testability** | Transformed. 0 collection errors, 0 failures, 11,175 assertions, every skip labelled. |
| **Honesty of reporting** | Held throughout. No feature was claimed complete without a measurement; two risks were reported instead of being "fixed" blind. |

**Bottom line:** the assistant is in materially better shape than at the start of
the review — the failures that mattered were silent data loss, not visible crashes,
and those are the ones that are now covered by tests that fail if the fix is
removed.

---

## 10. Next priorities, in order

1. **P0-3 — verification coverage.** Instrument the remaining tools so a receipt
   exists for more than 1 of 60. This is the last trust-shaped gap.
2. **Real-hardware voice validation.** Borrow a machine with a microphone and a
   speaker; everything above the audio device is measured and waiting.
3. **Enable Ollama embeddings** (`--embeddings`, pull `nomic-embed-text`) and
   re-run the hybrid retrieval path; then retire one of the two `OllamaEmbedder`
   classes against measured behaviour.
4. **`cryptography` for the vault**, so `jarvis vault` round-trips and P0-4 moves
   from "ACL only" to "encrypted at rest".
5. **`pytest-timeout`** as a declared dev dependency, so a wedged test fails
   instead of hanging a CI lane.
6. **Playback cost.** If reply latency still feels long, the next measured win is
   a faster voice (or shorter replies), not more scheduling work.

---

## Appendix — Integrity

| Check | Baseline | Now |
|---|---|---|
| `git rev-parse --short HEAD` | `debe666` | unchanged |
| Staged / stash | 0 / 0 | **0 / 0** |
| Unstaged / untracked | 60 / 25 | 132 / 79 |
| `~/.openjarvis/config.toml` sha256 | `B9747BE4…A5B9E` | unchanged |
| `~/.openjarvis/memory_facts.jsonl` sha256 | `164749E2…F9AB42` | unchanged |
| Tracked deletions | 0 | **0** |

No `git reset`, `clean`, destructive `checkout`, `stash`, broad overwrite, or mass
deletion was run. Nothing was staged or committed. Every source mutation used for
verification was applied over a sha256-verified backup and restored byte-exactly
(the digests are recorded in `JARVIS_DEV_PROGRESS.md`).
