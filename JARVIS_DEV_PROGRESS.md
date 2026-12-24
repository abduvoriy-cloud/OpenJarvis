# JARVIS Development Progress

Evidence-based log of work on the OpenJarvis voice assistant. Every claim below
was measured or executed on this host; nothing is projected.

**Host:** i5-12450H, 15.7 GB RAM, RTX 2050 4 GB (driver 621.14), Python 3.12.10,
Ollama 0.40.21 with `qwen3.5:2b`, faster-whisper `base`, Kokoro TTS.

**Status key:** PLANNED · IN PROGRESS · IMPLEMENTED · TESTED · VERIFIED · BLOCKED

---

## 1. Summary of this session

Seven latency workstreams and one correctness workstream were taken from audit
finding to measured fix. All are backed by regression tests and by end-to-end
runs against the real engine, the real Whisper model, and the real Kokoro
backend.

| # | Change | Measured effect | Status |
|---|--------|-----------------|--------|
| 1.1 | Whisper greedy decoding (`beam_size=1`) | 3 s clip: **3.27 s → 1.06 s** (3.1×) | VERIFIED |
| 1.3 | Ollama `keep_alive="30m"` | warm turn: **8.23 s → 0.18 s** | VERIFIED |
| 2.1 | Sentence chunker (pure module) | enables 2.2; lossless over 3000 fuzzed inputs | TESTED |
| 2.2 | Speak while generating | time to first audio: **8.58 s → 4.31 s** (50%) | VERIFIED |
| 1.2 | Spoken-reply budget | chatty answer bounded, ends on a full stop | VERIFIED |
| 1.4 | Search cache + failure cooldown | 4 slow failures → **1**; repeat query **0.00 s** | VERIFIED |
| 1.5 | Voice web search | static fact answered **10.94 s → 0.97 s** | VERIFIED |
| 2.3 | Confirmation-phrase audio cache | **0.536 s → 0.000 s** per wake | VERIFIED |
| 2.4 | TTS synthesis overlapped with playback | 3-chunk reply **19.94 s → 15.88 s** (−20%) | VERIFIED |
| 3.1 | Conversation history bookkeeping | duplicated turns → one per turn; truncated turns no longer lost | VERIFIED |

**Test position:** `tests/speech` **683 passed, 1 skipped** (baseline at the
start of this work: 491 passed, 1 skipped). `tests/cli` was **840 passed, 34
failed** when this work began; after the full review those failures were real
defects and are fixed — `tests/cli` is now green. Whole-suite position at the
latest run: **11,175 passed / 205 skipped / 0 failed** (`-n auto`, 128 s).
That figure includes the 17 regression tests added for `P1-11` (the ReAct
`Action Input` repair found during the live acceptance pass), the reminder
suite (25 parser + 42 tool + 7 CLI tests), the scheduler reminder-notification
suite (5), and the TTS warm-up and scheduler-wiring suites.

---

## 2. Milestone 1.1 — Whisper decode width

**Problem.** faster-whisper defaults to `beam_size=5`, decoding every candidate
hypothesis. On this CPU path (no CUDA runtime — `cublas64_12.dll` is absent, so
inference falls back to `int8` on CPU) a short command took longer to recognise
than the command itself lasted (RTF ≈ 1.1).

**Change.** `beam_size: int = 1` on `SpeechConfig`, clamped to `>= 1`, forwarded
to the backend and to `model.transcribe` only when the target accepts the
keyword. The same `**kwargs`-aware signature check that guarded `hotwords` now
guards `beam_size`, so older faster-whisper releases and test doubles still work.

**Evidence.** Real backend, real model, 3 s clip:

```
cfg.speech.beam_size = 1
2.0s audio -> 1.02s  RTF=0.51
3.0s audio -> 1.06s  RTF=0.35
5.0s audio -> 1.02s  RTF=0.20
```

**Tests.** `tests/speech/test_whisper_beam_size.py` (6 tests) plus 22 existing
whisper tests. Mutation-checked: reverting the default and dropping the
pass-through are both caught.

**Trade-off.** Greedy decoding is less accurate. It is a config value, so
dictation can raise it back to 5.

---

## 3. Milestone 1.3 — Ollama model residency

**Problem.** Ollama unloads a model 5 minutes after the last request. Voice turns
arrive minutes apart, so a normal pause forced a full reload. Measured cold load
on this card: 5.2–11.4 s.

**Change.** `keep_alive` sent on every request body (`generate`, `stream`,
`stream_full`) at the top level, not inside `options`. Default `"30m"`,
overridable with `JARVIS_OLLAMA_KEEP_ALIVE`.

**Evidence.** Forced unload, then two calls through the real engine:

```
after forced unload, /api/ps: []
FIRST call through engine: 8.23s (pays the load)
resident now: [('qwen3.5:2b', '2026-12-06T18:47:45')]
SECOND call: 0.18s  reply='Ready.'
```

Control run without `keep_alive` reloaded and paid 7.30 s of load time, so the
difference is the setting and not the warm cache.

**Tests.** `tests/engine/test_ollama_keep_alive.py` (9 tests), including that
`0` is honoured as "unload now" rather than treated as missing.

---

## 4. Milestone 2.1 — Sentence chunker

A pure module (`speech/_sentence_chunks.py`) that turns an arriving token stream
into speakable chunks. No engine, no TTS, no I/O, so the boundary rules are
testable exactly.

Rules: split on sentence ends; do not split on `Dr.`/`e.g.`; keep a closing quote
with its sentence; merge fragments under 24 chars forward; never exceed 220
chars; and make the **first** chunk short (clause boundary at ~30 chars, word
boundary fallback at 90) because only the first chunk affects latency.

**Why the early cut matters.** Kokoro costs a fixed ~1.1 s per call plus
~19 ms/char, so a 120-char opening sentence costs ~2.3 s before the first word is
heard. Cutting the opening at a clause boundary roughly thirds that.

**Tests.** 34 tests, including the lossless round-trip invariant. Ten mutations
(tail dropped, no flush, truncation instead of splitting, off-by-one boundary,
guard removed, ceiling removed, min-length ignored, whitespace stripped on emit,
and others) were all caught. A 3000-string fuzz with random token splits found
zero mismatches.

**Bug found by mutation testing.** An off-by-one in `feed` did not fail a test —
it hung the suite. A hang in the voice loop is the worst failure mode, so the
loop now requires the buffer to shrink each iteration and logs rather than spins.

---

## 5. Milestone 2.2 — Speaking while generating

**Problem.** The reply was generated in full, synthesised in full, then played.
On this host that meant waiting for both.

**Change.** `LocalResponder.iter_tokens` bridges the async engine stream into the
blocking voice loop over a queue; `stream_into(text, on_chunks=...)` drives the
chunker and hands finished sentences to the speaker as they complete. The
`respond: Callable[[str], str]` contract is unchanged, so
`wrap_with_stop_words_tracking` still works and now forwards `stream_into` — a
plain function would otherwise silently disable streaming for every real turn.
`VoicePipelineTts.speak_chunks` holds the half-duplex interlock **once** for the
whole reply; bracketing each chunk would open the microphone between sentences
and let the assistant transcribe its own voice.

**Evidence.** Real engine, real Kokoro, `bm_george`, both warmed, median of 3:

```
A whole-reply :  8.58s to first audio
B streamed    :  4.31s to first audio
improvement   :  4.26s  (50% faster)
```

Streaming also returns exactly what it spoke (asserted in tests), and the first
chunk now leaves the generator at **0.98 s**.

**Tests.** `tests/speech/test_voice_streaming_integration.py` (23 tests) covers
token streaming, the non-streaming fallback, mid-stream failure (partial reply is
still spoken), history, both stop-word wrappers, and the TTS shim.

**Bug found and fixed.** The first version put a blocking `queue.put` inside a
coroutine and stopped the loop from its own thread — a self-join that made the
suite take 464 s. Rewritten with an unbounded `SimpleQueue` and shutdown from the
consumer thread.

---

## 6. Milestone 1.2 — Spoken-reply budget

**Problem.** A chatty answer is seconds of speech the user did not ask for.
Synthesis is linear in length: measured 306 chars → 6.65 s.

**Change.** `ReplyBudget` stops at a sentence boundary once the reply would pass
`DEFAULT_SPOKEN_BUDGET` (480 chars ≈ 9 s). It refuses to *start* a sentence that
would overshoot rather than truncating mid-word. The returned reply is what was
actually spoken, not what the model produced.

**Evidence.** Real engine, deliberately chatty prompt:

```
budget 240 chars : 206 chars, 1 sentence, 3.42s, ends on '.'
budget 480 chars : 374 chars, 2 sentences, 5.14s, ends on '.'
budget unlimited : 1199 chars, 6 sentences, 9.85s
```

**Tests.** `tests/speech/test_reply_budget.py` (12 tests). A bug was found here
too: the returned reply originally included sentences the budget had refused to
speak, because `SentenceStream.spoken` records everything emitted.

---

## 7. Milestone 1.4 — Search cache and failure cooldown

**Problem.** Keyless You.com rate-limits every other call on this host. Each
failure cost 5.7–6.8 s and returned a 31-character error, and nothing remembered
it.

**Change.** A 120 s TTL cache (`_ResultCache`, bounded at 32 entries, key
normalised over engine/limit/query) and a 60 s per-engine cooldown
(`_FailureCooldown`). Cache hits carry `metadata["cached"] = True` so a hit is
distinguishable from a fresh search without guessing from timings.

**Evidence.** Simulated slow failure (2 s) across four queries:

```
query 1: 2.00s  attempts=1  degraded=True
query 2: 0.00s  attempts=1  degraded=True
query 3: 0.00s  attempts=1  degraded=True
query 4: 0.00s  attempts=1  degraded=True
total engine attempts across 4 queries: 1
```

Real host, repeated query: **2.48 s → 0.00 s**.

**Bug found.** The first version only armed the cooldown on exceptions. Keyless
You.com *returns* a failed `ToolResult` instead of raising, so the cooldown never
fired in practice — the verification run showed four full timeouts. Both shapes
now arm it, and a regression test pins the returning-failure case.

**Tests.** `tests/tools/test_web_search_cache.py` (20 tests); the 119 existing
`web_search` tests still pass.

---

## 8. Milestone 1.5 — Voice web search

**Problem.** Voice mode had no path to the web at all. The only search route was
the ReAct agent, measured at 66–98 s for a single search because it caps
generation at 1024 tokens without streaming.

**Change.** A fast path: a pure heuristic decides whether the question needs
current information, one tool call fetches it, and one short generation summarises
it for speech (`speech/_web_lookup.py`). It is deliberately conservative — it
answers "who won last night" and "what's the latest news", not static facts.

**Why the heuristic is narrow.** The first version also searched static facts.
Measured: "What is the capital of Iceland?" took **10.94 s** with a search and
**0.97 s** without, and the searched answer was no better. Static knowledge now
stays local.

**Evidence.** Real engine, real search:

```
Q: What is the capital of Iceland?
   search decision: False     0.97s  "The capital of Iceland is Reykjavík. ..."
Q: What is the latest news about technology?
   search decision: True      6.13s  "You can check the latest tech news from Reuters, CBS News, ..."
Q: Tell me a short joke.
   search decision: False     0.69s  "..."
```

**Privacy and configuration.** Search is **off by default** (`speech.web_search`).
A voice assistant that quietly sends every question to a search API is making a
privacy decision on the user's behalf. Enable it with `[speech] web_search = true`
in config; verified that TOML is honoured and that `build_assistant_loop` reads
the flag. This project has no environment-variable layer for config, so there is
no env spelling.

**Failure behaviour.** A failed or empty search never fails the turn: it falls
back to the model's own knowledge, and an empty result set is never presented to
the model as evidence.

**Tests.** `tests/speech/test_web_lookup.py` (43 tests).

---

## 9. Milestone 2.3 — Confirmation-phrase audio cache

**Problem.** The wake confirmation (`"Yes?"`) is synthesised from scratch on
**every** wake, before the microphone even opens. Measured on the real Kokoro
backend: **0.536 s per wake**, steady state, five consecutive wakes.

**Change.** `VoicePipelineTts` gained `speak_fixed()` for phrases the caller
promises are verbatim and repeatable, backed by a bounded LRU
(`_ShortUtteranceCache`, 16 entries, 24-character guard). `speak()` itself never
caches.

**Why explicit opt-in, not a length heuristic.** A real bug surfaced while
writing the tests: `"What time is it?"` is 16 characters, so any length-based
rule would cache its *answer* and repeat a stale clock reading forever. A
heuristic cannot tell a fixed acknowledgement from a question, so the caller
declares intent instead. The 24-char guard is a backstop against misuse only —
it was tightened from 40 after `"Paris is the capital of France."` (31 chars)
slipped through.

**Evidence.** Real host, real Kokoro:

```
speak_fixed("Yes?")  wake 1: 2.095s (model warm-up)
                     wake 2: 0.000s   wake 3: 0.000s
                     wake 4: 0.000s   wake 5: 0.000s   wake 6: 0.000s
speak("Yes?")        mean 0.5355s per turn — never cached
```

Cache key includes text, voice id and speed: a different voice gets its own
audio (verified), and whitespace variants share an entry.

**Tests.** `tests/speech/test_tts_cache.py` (22 tests) plus 2 routing tests in
`tests/speech/test_assistant_loop.py` (the loop prefers `speak_fixed`, falls
back to `speak` for shims without it, and a dead speaker never raises into the
turn).

---

## 10. Milestone 2.4 — Synthesis overlapped with playback

**Problem.** `speak_chunks` synthesised chunk *n*, played it, then synthesised
chunk *n+1*. Playback is ~2–3× slower than synthesis here, so the CPU sat idle
during every chunk. A 3-chunk reply measured **19.94 s**, of which 5.45 s was
synthesis and 14.30 s playback — strictly additive.

**Change.** One chunk of lookahead: chunk *n+1* is submitted to a single-worker
executor *before* chunk *n* is played, and resolved after. One worker, not a
pool, because Kokoro/torch is not guaranteed thread-safe. The executor is
created lazily, so a one-chunk reply or an unused shim starts no thread.

**Evidence.** Real Kokoro, real audio, player sleeps the true PCM duration:

```
sequential (measured before)   19.94s
overlapped run 1               15.92s
overlapped run 2               15.88s
chunk play starts              1.72s, 6.24s, 11.62s
gap between chunk 1 and 2      4.53s = chunk 1's playback exactly
```

The gap equalling chunk 1's playback time proves synthesis of chunk 2 finished
while chunk 1 was still playing — it is fully hidden, and 15.88 s is within
measurement noise of the 14.30 s playback floor.

**Regression caught by the suite.** The first version dropped the "do not hand
empty audio to the player" guard, which `test_voice_pipeline.py` caught
immediately. Restored.

**Tests.** 6 added to `tests/speech/test_voice_streaming_integration.py` (29
total): overlap wiring, first-chunk-before-playback, in-order playback, a render
error after partial playback surfacing, and lazy/no worker creation. Mutation
harness (`$TEMP\opencode\mut_guard.py`): baseline **PASS**, guard removed
**CAUGHT** at `test_tts_without_audio_does_not_play`. A separate 5-mutation
harness gave 4/5 caught; "plays empty audio" was MISSED there only because that
harness ran a subset of files that excludes the test proving it.

---

## 11. Milestone 3.1 — Conversation history bookkeeping

**Problem.** Two copy-paste bugs in `LocalResponder.iter_tokens`, both invisible
because no test asserted the *number* of history entries:

1. `self._remember(text, ...)` was present **twice** in a row. Every completed
   streamed reply recorded the user's question and the answer twice, so the next
   prompt contained the previous turn duplicated — wasted context and a model
   primed to repeat itself.
2. Recording lived *after* the `for` loop inside a generator. `stream_into`
   `break`s when the spoken budget is reached, which closes the generator early,
   so the trailing statement never ran. **A budget-truncated reply recorded the
   turn zero times** — the user's question silently disappeared from context on
   exactly the long answers where it matters most.

**Evidence before the fix** (deterministic, fake streaming engine):

```
full stream consumed       user turns recorded: 2  (expected 1)
budget-truncated reply     user turns recorded: 0  (expected 1)
```

**Change.** Recording moved out of the generator and into `stream_into`'s
`finally`, which runs on normal completion, on the budget `break`, on a stop
word, and on an exception. History stores what was actually **spoken** (`said`)
rather than what the model generated, so the next turn is never told about text
the user did not hear. `iter_tokens` is now documented as not recording.

**Evidence after the fix:**

```
budget-truncated reply     user turns recorded: 1  (expected 1)
assistant entry            = the 475 chars actually spoken, not the 1991 generated
real engine, 2 turns       history = 4 messages, one user entry per turn
                           follow-up "what language do they speak there?"
                           answered "They primarily speak French..." with context
```

**Tests.** 6 added to `tests/speech/test_voice_streaming_integration.py` (35
total): recorded exactly once, recorded despite truncation, stores spoken rather
than generated text, and still records a turn whose stream failed midway.
Mutation harness (`$TEMP\opencode\mut_memory.py`): baseline PASS; "record twice"
**CAUGHT**; "lose on truncation" **CAUGHT**.

**Also fixed here.** An empty reply used to be written to history as a blank
`assistant` message, which a small model can read as "say nothing" and which
burned one of the bounded history slots. The exchange is now recorded only when
the user text is non-empty, the assistant message only when an answer exists,
and all history text is whitespace-normalised:

```
empty engine reply   history = [("user", "hello there")]            no blank entry
normal reply         history = [("user", ...), ("assistant", ...)]
```

**Note on a stale test.** `test_web_lookup.py` calls `iter_tokens` directly and
asserts on history. It only passed before because the bug happened to leave the
record behind; the test's *intent* (history stores the user's words, not the
injected search prompt) is now covered on the path that actually records.

---

## 12. Feature matrix

Only what this session touched plus what was previously verified. Nothing here is
marked complete on the strength of a compilation.

| Capability | State | Evidence |
|---|---|---|
| Whisper greedy decoding, configurable | VERIFIED | 3.27 s → 1.06 s; 6 tests |
| Whisper CUDA→CPU fallback keeps decode width | TESTED | regression test |
| Ollama model residency across turns | VERIFIED | 8.23 s → 0.18 s; 9 tests |
| Sentence chunking, lossless | TESTED | 34 tests, 10/10 mutations, 3000-string fuzz |
| Speak while generating | VERIFIED | 8.58 s → 4.31 s; 23 tests |
| Half-duplex held across a streamed reply | TESTED | interlock opened once per reply |
| Stop words still work with streaming | TESTED | 4 parametrised words, no model call |
| Spoken-reply budget, ends on a sentence | VERIFIED | 240→206 chars, full stops; 12 tests |
| Search result cache | VERIFIED | 2.48 s → 0.00 s; 20 tests |
| Failed-engine cooldown | VERIFIED | 4 failures → 1 |
| Voice web search for current information | VERIFIED | news question grounded in 6.13 s; 43 tests |
| Voice web search for static facts | VERIFIED ABSENT BY DESIGN | 10.94 s → 0.97 s by not searching |
| Wake confirmation audio cache | VERIFIED | 0.536 s → 0.000 s per wake; 22 tests |
| Synthesis overlapped with playback | VERIFIED | 19.94 s → 15.88 s; 29 tests |
| Conversation history per streamed turn | VERIFIED | once per turn; truncated turns kept; 35 tests |
| Local reminders (`reminder_*` + `jarvis reminder`) | VERIFIED | create → real poll loop fires → fresh process reads back; 42 tests |
| Scheduled tasks actually execute | VERIFIED | dry run now honest; builder attaches the system; 66 + 2 tests |
| First TTS utterance after the wake word | VERIFIED | 4.60 → 2.40 s, 7.23 → 3.62 s; 6 tests |
| Wake word distinguishes the phrase from other speech | VERIFIED (synthetic audio) | 0.997–0.999 vs 0.000–0.003 on controls |
| Real microphone capture | BLOCKED | no microphone on this host; never claimed |
| Wake-word accuracy on real audio | BLOCKED | needs a human + microphone |
| Implicit cloud fallback when the local engine is down | CONFIRMED DEFECT, needs approval | prompt reached `integrate.api.nvidia.com`; see P0-12 |

---

## 13. Known limitations and pre-existing failures

These are recorded so they are not mistaken for regressions. **Updated after the
full engineering review** — the entries that used to be here for
`tests/cli`, `tests/tools/test_template_loader_security.py`, and the eval hangs
were real defects and are fixed (see `## 15`).

- **Resolved: the four missing dev packages are installed.** `pytest-asyncio`,
  `respx`, `polars` and `pytest-cov` were declared in `pyproject.toml` but absent
  from this venv. With the user's approval all four (plus `pytest-xdist`) were
  installed, which is what turned ~171 collection errors into executable tests.
  `tests/engine`, `tests/security/test_guardrails.py`, `tests/server`,
  `tests/telemetry`, `tests/sdk`, `tests/mining`,
  `tests/connectors/test_notion.py`, `tests/tools/test_http_request.py` and
  `tests/evals/comparison/test_table_gen.py` now run. The defects those suites
  had been hiding are listed in the table below.
- **No `pytest-timeout`.** It is not a declared dependency, so runs have no
  `--timeout=` flag; a genuinely wedged test would hang rather than fail. The
  lane relies on `addopts = -m 'not live and not cloud and not hub'` instead.
- **One test measured the machine instead of the product (fixed).**
  `tests/tools/test_tool_timeout.py::test_timed_out_tool_does_not_delay_process_exit`
  spawned a child that imports this package and allowed it only 3 s. Startup is
  ~1.1 s idle (measured) but exceeds 3 s under `-n auto`, so the test failed in a
  full run while passing alone (1.6 s). The bound now covers startup and the test
  asserts the property it documents — every thread holding the blocked call is a
  *daemon* thread — which a non-daemon worker fails, and which also hangs the
  interpreter (both confirmed by mutation). Measured for the neighbouring
  `test_subprocess_registers_actual_python_pid`: `import openjarvis.cli` costs
  **4.2 s** idle against a 15 s budget, so it was left unchanged.
- **Kokoro is CPU-only** here (`torch` is the `+cpu` build) at ~19 ms/char plus
  ~1.1 s per call. Playback is ~2–3× slower than synthesis, so after the overlap
  work the dominant remaining cost of a reply is **playback duration itself**,
  which cannot be reduced by scheduling — only by speaking less (the reply
  budget) or by a faster voice. Actual synthesis is now fully hidden behind
  playback for multi-chunk replies.
- **Qwen offloads 15/25 layers** (41% CPU / 59% GPU) on the 4 GB card and runs at
  26–28 tokens/s. `num_ctx` was shown to be a minor factor (1.11× from
  16384→2048), so shrinking the context is not the fix.
- **Real audio hardware is present and measured.** 22 devices (13 inputs, 9
  outputs), default pair `[1, 3]`. `GuardedMicrophoneCapture` records live audio
  (2 s: peak 608, RMS 117, 93.67% non-zero samples) and a raw 16 kHz
  `RawInputStream` works (RMS 215.2, 95.59% non-zero). Wake detection was
  therefore verified acoustically through the shipped command (§16.3).
- **Injected speech cannot drive a full assist turn on this host.** The default
  Intel Smart Sound microphone array applies hardware echo cancellation to audio
  played on the same output: a 3.12 s phrase collapses from 1223 RMS at the onset
  to 30–120 RMS for the remaining ~3 s (measured, §16.3). So a speaker-based
  harness cannot stand in for a person. Real near-end speech is not the echo
  reference and is expected to pass, but that is **not verified here**. Voice
  quality and audibility remain for the user to judge.
- **WDM-KS devices cannot be used by the app's capture.** Stereo Mix (device 14)
  and the raw Realtek mic (device 13) are exposed only under Windows WDM-KS,
  where PortAudio rejects blocking reads (`PaErrorCode -9999: 'Blocking API not
  supported yet'`). The app opens the device with a blocking `RawInputStream`, so
  an explicit `--device` pointing at such an index fails with that error instead
  of silently recording nothing. The default (MME) device is unaffected.
- **No `bash` on PATH** (Git Bash is installed but not exported). 13
  deploy/deployment tests execute real workflow shell steps and now skip with an
  explicit reason instead of failing red.
- **No symlink privilege**, so two `test_model_convert` cases skip explicitly.

---

## 14. Files changed

Source:

- `src/openjarvis/speech/faster_whisper.py` — `beam_size`, `_accepts_kwarg`
- `src/openjarvis/speech/_discovery.py` — forwards `beam_size`
- `src/openjarvis/core/config.py` — `SpeechConfig.beam_size`, `.web_search`
- `src/openjarvis/engine/ollama.py` — `keep_alive` on all three payloads
- `src/openjarvis/engine/_async_loop.py` — additive `submit()`
- `src/openjarvis/speech/_sentence_chunks.py` — **new** chunker
- `src/openjarvis/speech/_web_lookup.py` — **new** search fast path
- `src/openjarvis/speech/_assistant_loop.py` — streaming, budget, grounding,
  `speak_fixed` on the confirmation, history recorded once per turn in
  `stream_into`
- `src/openjarvis/speech/_voice_session.py` — stream-aware `run_turn`
- `src/openjarvis/speech/_voice_pipeline.py` — `speak_chunks`, `speech_window`,
  `speak_fixed`, `_ShortUtteranceCache`, `_render_pool`
- `src/openjarvis/tools/web_search.py` — cache, cooldown
- `src/openjarvis/cli/serve.py` — pass the wired channel `JarvisSystem` to
  `ChannelBridge` (P1-10); previously `system=None`
- `src/openjarvis/agents/native_react.py` — `_canonicalize_action_input` (P1-11)
- `src/openjarvis/speech/tts.py` — `TTSBackend.warm()` default no-op (P1-13)
- `src/openjarvis/speech/kokoro_tts.py` — `KokoroTTSBackend.warm()` (P1-13)
- `src/openjarvis/scheduler/scheduler.py` — `set_system()`, honest dry-run
  (P1-12), reminders fire without the model
- `src/openjarvis/system/builder.py` — attach the built system to its scheduler
- `src/openjarvis/cli/scheduler_cmd.py` — build a real system, or refuse to start
- `src/openjarvis/tools/reminder_tools.py` — **new**: `reminder_*` tools
- `src/openjarvis/cli/reminder_cmd.py` — **new**: `jarvis reminder`
- `src/openjarvis/speech/_reminder_intent.py` — **new**: spoken "remind me…"
  parser, used by the voice fast path
- `src/openjarvis/speech/_assistant_loop.py` — `LocalResponder._try_action`
  fast path (blocking and streaming) + `_spoken_when`
- `src/openjarvis/security/capabilities.py` — capability floor for the new tools

Tests added: `test_whisper_beam_size.py`, `test_ollama_keep_alive.py`,
`test_sentence_chunks.py`, `test_voice_streaming_integration.py`,
`test_reply_budget.py`, `test_web_lookup.py`, `test_web_search_cache.py`,
`test_tts_cache.py`, plus, from the full review, `test_sources_git_hardening.py`,
`tests/cli/test_serve_channel_bridge_system.py`,
`tests/agents/test_native_react_action_input.py`,
`tests/speech/test_tts_warm.py`, `tests/scheduler/test_scheduler_wiring.py`,
`tests/speech/test_reminder_intent.py`, and
`tests/tools/test_reminder_tools.py`.

No user data, memory database, credential, vault, or live configuration file was
modified. Nothing was staged or committed.

---

## 15. Correctness and latency defects found in the full audit

These came from re-auditing the whole repository, not from a failing test. Each
one below was reproduced first, fixed second, and then proven fixed by a
mutation run that restores the old code and shows the new test failing. All
source mutations were applied over a sha256-verified backup and restored
byte-exactly.

### 15.1 Coarse `time.time()` ordering (a whole bug class)

`time.time()` advances in ~15.6 ms steps on Windows. Measured here: **20
consecutive calls returned a single distinct value.** Any table that orders by a
`time.time()` column with no secondary key therefore has undefined row order,
and nothing about it fails on a fast Linux box. Twelve `ORDER BY <clock>`
statements existed in `src/`; three sites were real defects.

| Site | Symptom |
| --- | --- |
| `agents/manager.py` (7 queries) | Checkpoint retention kept an arbitrary five of eight; `recover_agent` resumed from a stale checkpoint |
| `sessions/session.py` | `consolidate()` **deleted conversation history** it intended to keep |
| `server/session_store.py` | Replies routed to the wrong channel |

**Agent manager.** With eight checkpoints saved in a loop, the test that expects
`tick-003` as the oldest survivor passed **19 of 40** runs, and
`get_latest_checkpoint()` returned a stale tick in **3 of 40**. Retention now
breaks ties on `rowid` (the implicit insertion counter): **40/40**, and the
latest checkpoint is correct 40/40. Applied to checkpoints, tasks, messages
(both directions), and the learning log.

**Session messages — data loss.** `consolidate()` summarised the oldest half and
then ran `DELETE ... WHERE timestamp <= oldest_ts`. With tied timestamps that
range covers *every* row, so the half it exists to preserve was deleted.
Measured on a frozen clock: **40 messages collapsed to 1 summary line.** Fixed
by deleting exactly the ids of the summarised half and ordering history by `id`;
tied and distinct clocks now both yield 21 rows (20 kept + 1 summary).

**Channel routing.** `updated_at` is `datetime('now')` — whole seconds — so two
channels touched in the same second were indistinguishable and the answer could
go to the wrong one. `rowid` cannot fix this (an `UPDATE` keeps it), and a
per-row counter cannot either (5 touches on each of two channels does not say
which happened later — measured). A database-global sequence row is allocated
atomically with `INSERT ... ON CONFLICT DO UPDATE ... RETURNING`, bumped by
`get_or_create`, `append_message`, `set_pending_response`, and
`set_notification_preference`. Existing databases get the column through an
`ALTER TABLE` guarded by `PRAGMA table_info`, verified against a hand-built
legacy schema.

Also tie-broken, as cheap hardening: `security/audit.py` (`timestamp DESC, id
DESC`). Those rows form a hash chain, so `id` order is the real chain order. The
remaining eight `ORDER BY <clock>` sites hold no position-dependent meaning
(full scans, display only) and were deliberately left alone.

### 15.2 SSE replay added up to 18 s of pure delay

`server/stream_bridge.py` replayed the agent's **already finished** answer at a
fixed 12 ms per word before sending `[DONE]` — latency in which no work at all
was happening. Measured by summing the sleeps the bridge requests:

| Answer length | Before | After |
| --- | --- | --- |
| 10 words | 0.12 s | 0.11 s |
| 60 words | 0.72 s | 0.34 s |
| 150 words | 1.80 s | 0.35 s |
| 600 words | 7.20 s | 0.35 s |
| 1500 words | 18.00 s | 0.35 s |

Short replies keep the 12 ms typewriter cadence; the total is capped at 350 ms
and the final word no longer sleeps. Streamed content is byte-identical, which
the tests assert.

### 15.3 `jarvis skill` could hang forever on git

`skills/sources/*` ran `git clone`/`pull`/`rev-parse` with no `timeout=` and no
`GIT_TERMINAL_PROMPT=0`, so a private or mistyped repo stopped on a credential
prompt, and a dead network hung with no output. All four calls now go through a
shared `_run_git` (300 s timeout, `GIT_TERMINAL_PROMPT=0`,
`ssh -oBatchMode=yes`). `TimeoutExpired` is handled *with* `CalledProcessError`
so no previously-succeeding path can turn into an uncaught exception: a failed
refresh of an existing cache still falls back with the stale warning, and a
timed-out initial clone raises a message naming the repo. A test runs a real
never-finishing child and asserts the timeout fires.

### 15.4 Windows `os.replace` race in `LocalFactStore`

Separate interpreter runs lost writes (~1 in 6 trials, 106 of 120 facts). Root
cause: `_flush` publishes with `os.replace`, and on Windows that rename fails
while *any* other handle has the target open, while a reader that opens the file
mid-swap gets `PermissionError`. Verified minimally, then fixed with a bounded
retry on both the replace and the read, plus `flush()`/`fsync` before the swap.
41 tests pass; 6 serial + 4 xdist runs green; a standalone 6-process × 20-add ×
6-trial probe went from losing writes to 120/120 every trial.

A constructor-level lock was tried and **reverted**: two tests deliberately hold
the cross-process lock while a child constructs a store, which proves the
*operation* waits rather than the constructor. Note the lock is non-reentrant —
nesting it inside `store.add` deadlocks.

### 15.6 A mid-swap read could truncate the whole fact store

15.4 fixed the lost-write direction of the Windows `os.replace` race. Re-reading
`_read_text_resilient` for this pass found the complementary hole: it retried
`PermissionError` but returned `None` immediately on `FileNotFoundError`.

`os.replace` *removes* the destination name before publishing the new file, so a
reader can observe a momentarily absent target. `None` from this helper is read
as "the store has no facts", so the next mutation would persist that emptiness —
silent, total memory loss, and rarer than the write race because it needs the
read to land inside a single-syscall window.

The fix only changes the case that is provably a swap: once a `PermissionError`
has shown a swap is in flight, a following `FileNotFoundError` is retried with
the same bounded backoff. A file that was never written still reads as empty, and
a permanent permission error still raises.

| Probe | Result |
| --- | --- |
| `test_read_retries_a_disappearing_file_after_a_permission_error` | permission error, then two absent reads, then success → the fact survives |
| `test_genuinely_absent_file_still_reads_as_empty` | absent file → `[]`, `count() == 0`, no wait |
| mutation restoring the immediate `return None` | **1 failed** on both of 2 runs |
| `tests/memory/test_fact_store.py` | **43 passed** |
| source restored | sha256 `cf19f0d6…` byte-exact |

### 15.7 Phase 2 audit sweeps — what was checked and found clean

After the fixed defects, the remaining risk was "unknown unknowns". These sweeps
covered the classes that produce real assistant failures — hangs, event-loop
stalls, leaked handles, fabricated status — and found no confirmed defect.

| Sweep | Scope | Result |
| --- | --- | --- |
| `subprocess`/HTTP without a timeout | `tools/` (59 modules, 15 641 lines) | 5 `subprocess` sites, **all bounded**; 0 HTTP calls |
| Same, repo-wide | 705 modules | 58 sites lacking `timeout=` — all daemon spawns (`slack_daemon`, `whatsapp_baileys`, `mcp/transport`, `opencode`, `_pearl_subprocess`) or interactive CLI commands the user can Ctrl-C; **none in a request path** |
| Blocking calls inside `async def` | 705 modules | **0** (`time.sleep`, sync HTTP, `subprocess`) |
| `except: pass` | `tools/` | **0** |
| Unbounded queues | 705 modules | 4, all streaming token queues (unbounded by design) |
| `thread.join()` / `future.result()` with no timeout | 705 modules | 8, all on bounded work (TTS render worker, per-request async loop) |
| SQLite handle leaks | 27 modules opening connections | **0** — every connection closed via `finally:` or explicit `close()` |
| Mutable default arguments | 705 modules | **0** |
| Non-daemon threads | 705 modules | 1 (`telemetry/energy_nvidia.py` process-lifetime sampler, benign) |
| Frontend placeholder/decorative UI | 82 product TS/TSX files | 0 mock datasets, 0 handler-less buttons, 0 hardcoded metrics, 1 benign TODO (version string) |
| Default config pointing at a paid/cloud endpoint | `JarvisConfig()` | **0**; every engine host is `localhost` |
| Analytics truly opt-in | `analytics/` | gated on `is_analytics_enabled` before any `posthog` import or `capture`; disabled by default |
| SSRF fail-closed | `security/ssrf.py` | fails **closed** on `gaierror`; disguised-IPv4 (`inet_aton`) and IPv6-mapped forms checked |
| Auth on non-loopback bind | `server/auth_middleware.py` | `sys.exit(1)` if no `OPENJARVIS_API_KEY` |
| Naive/aware `datetime` mixing | 705 modules | 2 deliberate (`digest_store` ZoneInfo fallback, `hybrid_search` tzinfo-following); connector `since` defaults are only API params, never compared to aware values |

Two items were **investigated and deliberately left unchanged**:

- `_cross_process_lock` is non-reentrant. All four mutators take it directly and
  never nest, so nothing deadlocks today; changing its semantics is a bigger
  change than the risk warrants.
- `connectors/embeddings.py` and `tools/storage/embeddings.py` both define
  `OllamaEmbedder`. The connector one uses the deprecated `/api/embeddings`.
  Measured on the installed Ollama 0.40.21: the legacy route returns `HTTP 500`
  "does not support embeddings" and `/api/embed` returns `HTTP 501`, i.e. both
  routes exist and the server simply has embeddings disabled. A deprecation
  risk, not a confirmed break — reported rather than blind-edited.

### 15.8 Encoding: locale-dependent reads

Windows `read_text()`/`open()` default to the locale codec. This host's locale is
cp1251, so any non-ASCII file raises `UnicodeDecodeError`. Repo-wide scan: 709
sites without an explicit encoding, 134 in `src/`, most of them reading our own
`json.dumps` output (ASCII by construction). Two product reads take
configuration paths that can legitimately be non-ASCII and were fixed:
`agents/hybrid/runner.py` (TOML) and
`agents/hybrid/skillorchestra/stage_router.py` (`StageSkillHandbook.load`). The
failing deployment test read the UTF-8 box-drawing in `scripts/quickstart.sh`.

### 15.9 Every inbound channel message was answered with a canned error

`cli/serve.py` constructed the served `ChannelBridge` with `system=None` even
though a fully wired `JarvisSystem` (`_wire_system`, built four lines above for
exactly the channel path) was in scope.

`ChannelBridge._handle_chat` tries `_deep_research_agent`, then `_system`, then
gives up. It **never consults `_agent_manager`**, so `system=None` made the
second branch unreachable and every non-command inbound message fell to:

> "Sorry, I couldn't process that right now. Try again in a moment."

Reproduced by driving the real class with the production constructor arguments —
ordinary text returned the canned error, and the same call with a system attached
returned the answer. `inspect.getsource(ChannelBridge._handle_chat)` contains no
reference to `_agent_manager`, which is why passing `agent_manager=` looked
sufficient and was not.

| Probe | Before | After |
| --- | --- | --- |
| `handle_incoming("+1555…", "What is the weather?", "twilio")` with `serve.py` wiring | canned error | the system's answer |
| `ChannelBridge(..., system=<wired system>)` | answer | answer |
| `tests/cli/test_serve_channel_bridge_system.py` | n/a (new) | 2 passed |
| mutation restoring `system=None` | — | **2 failed** on both of 2 runs |
| `tests/cli` + `tests/server` | — | 1425 passed / 5 skipped |

Scope note: the SendBlue *restore* path in `server/app.py` also builds a bridge
without a `system`, but it attaches a `deep_research_agent`, so it answers via the
research agent instead of the channel agent. Degraded rather than broken; recorded
in the registry rather than changed, because switching it to a channel system is a
routing decision.

---

## 16. New capability added: local reminders (Windows has no usable calendar)

The only calendar tools shipped (`calendar_search`, `calendar_upcoming`) read the
local **Apple Calendar** database, so on Windows they cannot work at all, and no
tool could create a reminder. "Remind me to…" — one of the most common assistant
requests — therefore had no path.

Reminders are now modelled as **one-shot scheduled tasks** with
`metadata.kind == "reminder"`, stored in the `scheduler.db` the scheduler already
owns. No second database, no duplicated state, no new dependency.

| Piece | Where |
| --- | --- |
| `reminder_create` / `reminder_list` / `reminder_due` / `reminder_cancel` | `tools/reminder_tools.py` |
| `resolve_when()` — ISO, `in 15 minutes`, `18:00`, `at 6pm`, `tomorrow 7:30 am` | same module |
| `jarvis reminder create/list/due/cancel` (works with no model at all) | `cli/reminder_cmd.py` |
| Capability floor (`schedule:create`) | `security/capabilities.py` |
| Reminders fire **without** invoking the language model | `scheduler/scheduler.py::_execute_task` |

Why firing skips the model: a reminder's "execution" is making itself durably
due, which the run log already does. Calling a 2B model to phrase the user's own
note back would add seconds of latency and a chance to paraphrase it wrongly.
An ordinary scheduled *prompt* still requires a real system (P1-12).

Delivery is stated honestly in the tool's own output: there is no desktop toast
(that needs an extra dependency), so a reminder becomes due while JARVIS runs and
is *also* reported as overdue by `reminder_due` if JARVIS was closed at the time —
so nothing is lost by closing the app.

**A fired reminder is now visible in the terminal.** Measured on the shipped
commands, the daemon recorded the fire but printed nothing, so a user who left
`jarvis scheduler start` running was never told; and `jarvis reminder list --all`
printed `id   when — text` with the status silently deleted, because Rich treats
`[completed]` as a style tag. Both are fixed:

| Surface | Before | Now |
| --- | --- | --- |
| `scheduler start`, reminder fires | nothing printed | `Reminder (10:32): take the bins out  (c16aca9ecb2647d1)` |
| `reminder list --all`, fired row | `id  when — text` (status swallowed) | `id [completed] when — text` |
| `reminder create/list`, text containing `[…]` | brackets deleted from user text | printed verbatim (`markup=False`) |

The scheduler takes an optional `on_reminder(task_id, text)` callback and calls
it **after** the run log and the status update are committed, so a printing
callback can never make the store disagree with what the user was told; a raising
callback is logged and does not stop polling. Ordinary scheduled prompts never
invoke it.

The same renderer hazard existed on three other read-back surfaces, so the whole
class was fixed rather than the one instance (`P1-15` in the registry). The rule
measured here is blunt: Rich deletes **almost every** `[word]` (`[note]`,
`[todo]`, `[completed]`, `[draft]`, `[urgent]`…) and keeps only numeric markers
like `[1]`; the deletion is silent and the command still exits 0.

| Surface | Before | Now |
| --- | --- | --- |
| `memory search` title and cells | query/document/source bracket words dropped | `escape()` on title and every cell |
| `chat` `/history` | `ASSISTANT: see [todo] and [note]…` → `see and …` | stored turns escaped |
| deep-research chat | answer and source names lost bracket words | `_print_agent_result()` with `markup=False`; errors `escape()`d |

| Probe | Result |
| --- | --- |
| `reminder_create "in 6 seconds"` in an isolated home | id `d8931a5d…`, row in `scheduler.db` |
| real `TaskScheduler` poll loop, 1 s interval | fired in ~6 s: `success=1`, `result="drink water"`, **no `ask` call** |
| fresh process: `reminder list` / `reminder due` | `[completed] … drink water` / `FIRED … drink water` |
| `jarvis ask … --agent react --tools reminder_create` | 2 turns, `success: true`, id returned |
| shipped loop: `reminder create --when "in 15 seconds"` + `scheduler start --poll-interval 1` | fired 15 s later; terminal printed `Reminder (10:32): take the bins out`; `list --all` shows `[completed]` |
| `tests/tools/test_reminder_tools.py` | **42 passed** |
| `tests/scheduler/test_scheduler_reminder_notify.py` | **5 passed** (callback text, ordering after the log, failing callback, ordinary task excluded, silent default) |
| `tests/cli/test_reminder_cmd.py` | **7 passed** (incl. `[completed]` survives rendering, bracketed user text survives) |

A real model hit a genuine usability edge here: qwen3.5:2b sent
`when="in 1 minutes."` and the whole reminder failed on the trailing full stop.
The parser now strips trailing sentence punctuation and accepts `at 6pm` /
`6pm` / bare-hour clock forms, because a 2B model will keep writing them that
way. Also fixed while testing: "tomorrow 7:30 am" said at 9 am no longer rolls
two days forward, and "today 18:00" said at 19:00 is rejected instead of being
silently moved to tomorrow.

### 16.1 Voice mode can set reminders without a tool loop

Voice mode answers with a single engine call and has no ReAct loop, so
"remind me to…" spoken aloud could not act at all. A ReAct loop on this host
measured 66–98 s, and its spoken answer would be what the model *claims*, not
what the store holds.

`speech/_reminder_intent.py` recognises that one request shape
(`remind me to`, `please remind me to`, `set a reminder to/for`; time from
`at/by/around`, `in`, `today`, `tomorrow`). `LocalResponder._try_action` then
calls the real `reminder_create` tool and returns a short spoken confirmation.
Anything else returns `None` and is answered by the model exactly as before, so
a question such as "remind me what you said about the budget" is never
swallowed.

Two parser edges were found by running it, not by reading it:

| Input | Wrong behaviour | Now |
| --- | --- | --- |
| `remind me to call the plumber tomorrow at 7:30 am` | `tomorrow` ended up inside the reminder text and the time became today's 7:30 | day word stays part of the time (`resolve_when` also accepts `tomorrow at …`) |
| `Hey Jarvis, remind me to stretch at 18:00` | no match, because the wake phrase leaked into the transcript | leading `hey/ok jarvis` is stripped |

The spoken confirmation's clock format was chosen from measurement, not taste.
Rendering three variants through the real TTS and back through real STT:

| Written | Heard |
| --- | --- |
| `at 09:28` | `at 09-28` (read as a number pair) |
| `at 9:28` | `at 928` |
| `at 9:28 AM` | `at 9.28am` |

So the confirmation uses a 12-hour clock. End to end with the real responder,
real Kokoro and real faster-whisper: *"Okay. I'll remind you to take the bins
out at 6:30 PM."* → 4.33 s audio → heard as *"…at 6.30pm."*

Full voice-path acceptance, three separate processes on an isolated home:

| Stage | Result |
| --- | --- |
| `LocalResponder.stream_into("Hey Jarvis, remind me to call the dentist in 8 seconds")` | **0.795 s**, reply *"Okay. I'll remind you to call the dentist at 9:28 AM."*, one spoken chunk, **0 engine calls** (`generate_calls=0`, `stream_calls=0` — the engine raises if touched), reminder `982d3abe…` due 8 s ahead |
| real `TaskScheduler` poll loop | fired at the due second: `success=1`, `result="call the dentist"` |
| fresh process: `reminder list` / `reminder due` | `[completed] … call the dentist` / `FIRED … call the dentist` |

Tests: `tests/speech/test_reminder_intent.py` — **25 passed** (parser shapes,
the two regression cases above, an engine that fails the test if it is called
on either the blocking or the streaming path, and a model-path control).
`tests/speech` → **683 passed / 1 skipped**.

### 16.2 Voice mode now refuses a cloud engine at startup, not three turns in

`build_assistant_loop` documented that it "refuses early if the config points at
a cloud provider", but the only refusal lived in `LocalResponder`, i.e. per
turn. With Ollama asleep, `get_engine` resolves `nim` (see `P0-12`), so the user
heard *"turn failed"* three times and the supervisor disarmed instead of being
told to start their local engine.

The check now runs immediately after engine resolution and **before** model
selection or any device is opened, with the actionable message:

> voice mode needs a local engine, but 'nim' is a cloud provider; start your
> local engine (e.g. `ollama serve`) and retry

This does not widen what may leave the machine — the cloud engine was already
refused — it only moves the same refusal earlier and makes it legible. The
single rule now lives in `_is_local_engine_name`, used by both call sites, with
a test asserting the check happens before model selection.

### 16.3 What the real audio hardware can and cannot prove

The wake path was verified end to end with sound, not with injected buffers. The
*continuous turn* was not, and the reason is a property of this host's
microphone, not of the code. Recording that distinction here keeps a future
reader from either over-claiming the turn or mis-filing the cause as a defect.

**Verified acoustically** (real speaker -> room -> real microphone -> detector):

| Run | Result |
| --- | --- |
| `jarvis wake listen` (shipped command), wake phrase played into the room | `WAKE 'Hey Jarvis' at frame 15 (1.20s, score 0.9761)`, exit 0 |
| same command, control phrase | exit 1, `no wake word in 20s (243 frames scored)` |
| direct detector on a 2 s room recording | wake 0.9972 / 8 frames, wake 0.9930 / 6 frames, control 0.0082 / **0** frames |
| `jarvis wake assist`, wake stage | `wake detected (score 0.865)` and `(score 0.954)` |

**Not verifiable by injecting speech through the speakers.** `jarvis wake assist`
detected the wake word but then reported `no speech detected; listening again`
for the question. The first hypothesis was a quiet laptop speaker, and it was
wrong. Measured on the capture class the app uses, with the phrase played for
3.12 s at 100% system volume and unity gain:

| Window (0.25 s) | Max chunk RMS | Window | Max chunk RMS |
| --- | --- | --- | --- |
| 0.00 | 8.7 | 1.79 | 530.3 |
| 0.26 | 164.6 | 2.05 | 79.0 |
| **0.51** | **1223.7** | 2.30 | 120.4 |
| 0.77 | 83.8 | 2.56 | 76.5 |
| 1.02 | 36.5 | 2.82 | 25.1 |
| 1.28 | 41.8 | 3.07 | 230.9 |
| 1.54 | 35.4 | 3.33 | 155.5 |

Playback began 0.50 s into the capture and ran to 3.62 s. Energy is loud at the
onset (1223.7) and then collapses to 25–120 for the rest of a phrase that is
still playing: **3 of 86 chunks** exceeded the 500-RMS gate. Raising gain 4× did
not change the count (2 of 66) even as the peak rose — the mark of a suppressor,
not a level problem. The Intel Smart Sound array performs hardware echo
cancellation against whatever the default output is playing, so it treats the
injected phrase as its own echo and removes it. Two consequences follow:

* A short wake phrase survives on its onset, which is why every wake figure
  above is real despite the same effect.
* The assistant's *own* reply cannot be recorded back through the same array for
  the same reason — the 75 s observation recording came back empty — so a
  successful turn leaves no audio to inspect.

A loopback input exists (`Стерео микшер`, device 14) and would have given a clean
digital copy, but it is exposed only under Windows WDM-KS, where PortAudio
rejects blocking reads (`PaErrorCode -9999: 'Blocking API not supported yet'`).
The app opens devices with a blocking `RawInputStream`, so that route is closed.

**Status.** The gate value (`_CAPTURE_SILENCE_THRESHOLD = 500` RMS per 64 ms) was
left unchanged: nothing here shows it is wrong, and near-end speech arrives far
above it (idle room noise alone measures 117 RMS with peaks at 608). The honest
position is:

* wake detection and the wake stage of `assist` — **INDEPENDENTLY VERIFIED
  acoustically**;
* the full spoken turn — **BLOCKED by this host's echo cancellation**, which is
  expected not to affect a person speaking (near-end speech is not the echo
  reference) but is **not proven here**. The user can settle it in one command:
  `jarvis wake assist`, say "Hey Jarvis", then ask a question.

### 16.4 Voice, re-measured with the headset connected

AirPods Pro were connected for this pass and the audio probes were re-run on
real hardware. The automated chain now works end to end on real audio:

| Check | Result |
| --- | --- |
| TTS synthesis (Kokoro, `bm_george`) | one sentence → 253,244-byte WAV in 4.26 s (5.28 s of audio) |
| STT transcription (faster-whisper `base`) | that WAV → the exact sentence in 1.81 s, **13/13 words** |
| Round-trip TTS → STT | **WORKED** |
| Wake detector on 3 s of silence | peak score **0.0000** |
| Wake detector on synthesized "Hey Jarvis" | peak score **0.9978** (threshold 0.5) |
| `GuardedMicrophoneCapture`, Intel array (device 1) | resolved 16 kHz mono, returned via silence gate in 1.09 s |
| `GuardedMicrophoneCapture`, AirPods (device 2) | resolved 16 kHz mono, returned via silence gate in 1.71 s |

Echo path while a tone plays through the default output (2 s, 0.18 amplitude,
recorded concurrently):

| Device | quiet max | mean during | max during |
| --- | --- | --- | --- |
| Intel array MME (1) | 0.0 | 69.8 | 270.8 |
| AirPods MME (2) | 0.0 | 15.5 | 68.8 |
| Intel array WASAPI (7) | 0.0 | 0.0 | 0.0 |
| WDM-KS array (14) / WASAPI AirPods (15) | — | invalid sample rate | — |

Both capture devices stay well under the 500-RMS gate even during playback, and
the half-duplex interlock refuses capture while JARVIS is speaking regardless,
so neither echo path can be mistaken for speech. Default in/out remain Intel
array in / AirPods out (`[1, 4]`) and work as-is; the AirPods input (device 2) is
an equally valid headset path with lower echo, and no config change is required.

**Still needs a person.** Wake → speak → STT → reply → TTS in one live turn. The
microphone open, detector, transcription, synthesis and playback are each
verified above; only the human voice in the loop is not, and it is **not claimed
as verified**. One command settles it: `jarvis wake assist`, say "Hey Jarvis",
then ask a question.

---

## 17. Everyday readiness (P4/P5)

**P4 — vision / browser / screen, measured without installing anything.**

| Surface | Status | Evidence |
| --- | --- | --- |
| Screen capture (Windows) | **WORKS** | `cli/_screen.py` uses the built-in .NET `System.Drawing` stack; produced a real 636,158-byte, 1536×864 PNG, no PIL/mss needed |
| Vision inference | **BLOCKED** | only `qwen3.5:2b` is installed (text-only); image understanding needs a multimodal model pull — approval required |
| Browser automation | **SUPERSEDED — see §62.6** | At P4, `playwright` was absent and `browser_navigate` returned `playwright not installed. Install with: uv sync --extra browser`. Phase 6 installed Playwright 1.65.1 + Chromium and the tools now run and verify against a real browser. |
| Desktop control (`pyautogui`/`mss`) | **BLOCKED** | not installed; not needed for Windows screen capture |

So "show me my screen" is one model download away from working; "drive the
browser" is one package + browser download away, and both fail closed with an
actionable message rather than a traceback.

**P5 - everyday acceptance test.** `tests/integration/test_everyday_acceptance.py`
drives the real `ToolExecutor` through a normal day - remember a preference, save
and edit a note, set a reminder, queue and record an approval decision, add
graph knowledge, do arithmetic - and asserts every user-visible write resolves
`VERIFIED`, the arithmetic stays `NOT_VERIFIED`, a post-hoc edit fails, and one
tool's receipt cannot be replayed as another's. 4 tests, plus a non-vacuity
mutation that breaks a verifier and is caught.

## 18. Milestone 4 - Unified orchestration + the GUI startup crash

### 18.1 The startup crash, reproduced and fixed

The desktop app died at launch with:

```
ValueError: Only an imported built-in tool can register a verifier
```

Reproduced deterministically (`%TEMP%\opencode\repro_dup.py`): when a tool
module is imported a second time under a non-canonical package path - here
`src.openjarvis.tools.apply_patch` with the repo root on `sys.path` - the class
objects that reach `_register_builtin_verifier` have `__module__` values that
are not on `_TRUSTED_BUILTIN_CLASSES`, so the strict identity check fires and the
import kills the process.

The trust check itself was right; a module import being able to *kill* the app
was not. Two changes:

- `_verifier_registration_error()` now names the exact failing condition
  (module missing, not on the allowlist, stale duplicate class, bad id) instead of
  one generic sentence. The old message made this crash undiagnosable from a
  terminal.
- `_register_builtin_verifier` stays strict and still raises; the 11 module-level
  import-time call sites now use `_register_builtin_verifier_safely`, which never
  raises, records into `_VERIFIER_REGISTRATION_PROBLEMS` (exposed by
  `verifier_registration_problems()` for `jarvis doctor`), and simply leaves the
  tool unverifiable. Registration is idempotent for an identical class, so a
  double import is a no-op rather than a fatal error.

Fail-closed is preserved exactly: a tool that cannot prove its identity never
becomes trusted, so its results stay `NOT_VERIFIED`.

A second, unrelated GUI failure turned out to be stale runtime state, not code:
an old `~/.openjarvis/server.pid` and `server.json` from a 09:41 daemon blocked
`jarvis serve` with `RuntimeError: Another server is already registered (PID
27084)`. That registration was cleared (runtime state only; no user data touched)
and the server then bound normally. The single-server guard is deliberate
behaviour, covered by `tests/cli/test_daemon_state.py`.

Verified with the desktop shell's own command shape
(`jarvis serve --port ... --engine ollama --model qwen3.5:2b --agent jarvis`,
and the same via `uv run`): bound port, `/health` 200, and a real completion.

### 18.2 What the unified assistant is

New package `src/openjarvis/orchestration/`, composed entirely from primitives
that already existed - no parallel agent list, no second model catalog, no
private verifier.

| Module | Responsibility |
| --- | --- |
| `capabilities.py` | `ModelCapabilities` built from live Ollama `/api/show` -> catalog -> unknown. Never guesses; `None` means "no evidence" |
| `router.py` | `ModelRouter` picks a model per step, fails closed, and records the winning reasons plus every rejection |
| `planner.py` | `TaskPlanner` asks the model for strict JSON, validates it, and degrades to a single-step plan rather than failing the request |
| `coordinator.py` | plans, dispatches each step to a registered specialist, verifies against tool receipts, retries once, synthesises |
| `permissions.py` | `PermissionEnforcer` can only deny more than the tool executor, never grant more |
| `agents/jarvis.py` | `@AgentRegistry.register("jarvis")` - the single interface the GUI now boots |

Live capability evidence for the only installed model, `qwen3.5:2b`, comes from
the engine itself: capabilities `completion, vision, tools, thinking`, context
262144, 1.9B parameters. Those numbers are read, never assumed.

One permission rule was decided by a failing test: both the orchestrator *and*
the specialist must hold a required capability. Checking only the orchestrator
would let a delegated step escalate into an agent the operator had explicitly
denied.

Verification evidence comes only from `verification_receipt`. A tool call that
ran without a trusted verifier is counted as **unverified**, not as success, and
that distinction reaches the user.

### 18.3 What the user can now see

`ChatCompletionResponse.orchestration` (non-streaming) and the SSE finish chunk
(the GUI's actual path) carry a reduced, plain-data summary: the validated plan,
each step's agent and model, per-step verified/failed/unverified tool counts,
whether a step recovered, and any unresolved problems. Internal routing
rejections and step content stay server-side.

The UI renders it in the X-Ray footer: a step count in the collapsed row, and an
expandable trace with the plan source, each step, and an **evidence grade**.

The evidence grade is deliberately separate from "did every step complete". A
model-only answer grades `none`; a tool with no verifier grades `unverified`; a
tool whose verifier ran and failed grades `failed`; only a real receipt grades
`verified`. An early version of this block reported `verified: true` for a plain
chat answer that ran no tools at all - which is exactly the overstatement that
makes a green check worthless. The field is now `ok` with `tool_evidence`
alongside it, and `tests/orchestration/test_verification_grading.py` pins the
whole seam using a real `FileWriteTool` through a real `ToolExecutor`:
successful write -> `file_write.read_back` receipt -> `verified`; raw
`tool.execute` (no receipt) -> `unverified`; security-denied write -> never
`verified`.

### 18.4 Live demonstration

Against the running server the desktop shell starts:

- `2 + 2` -> answer, `tool_evidence: "none"`, no false verification.
- calculator task -> real `calculator` tool call in `tool_results`, answer
  correct (`178,377`), graded `unverified` with the note "step 1 ran 1 tool
  call(s) with no independent verification" - truthful, because `calculator`
  ships no verifier.
- verified write path -> `file_write.read_back`, `tool_evidence: "verified"`.
- streaming path -> the same block arrives on the finish chunk.
- a table cell in `InputArea.tsx`/`XRayFooter.tsx` gap: a malformed ReAct action
  input (`{...}` followed by prose, "Extra data") is now repaired by
  `_leading_json_object` only when the JSON is unambiguous; anything else still
  reports the honest executor error.

### 18.5 Tests

`tests/orchestration/` (66), `tests/server/test_orchestration_response.py` (10),
`tests/core/test_verifier_registration_startup.py` (6, including a subprocess
duplicate-import guard and a live GUI-flag bind), `tests/orchestration/test_verification_grading.py` (4),
`tests/agents/test_action_input_repair.py` (9). Full suite: **11,299 passed,
205 skipped, 0 failed** (baseline 11,222 passed / 205 skipped).

### 18.6 Honest limitations

- Verification coverage is now 14 registered verifier classes
  (`calculator`, `file_read` and `memory_manage` gained verifiers in section 19;
  measured at runtime via `verifier_registration_problems()` returning `()`).
  `think` and `web_search` have no verifier, so they still grade `unverified` —
  correctly: an echo and a network read have nothing durable to check.
- `file_write` is refused live because `security.allowed_dirs` is empty (P1-3,
  needs approval). The verified path above used an explicitly scoped tool
  instance; the config was not modified.
- Only `qwen3.5:2b` is installed, so multi-specialist routing quality is limited
  by a 2B planner; plan quality, not the plumbing, is the current bottleneck.

## 19. Milestone 5 - Making the evidence grade mean something

Section 18 introduced an evidence grade so the UI could stop claiming
verification it did not have. A live run then showed the grade was still wrong
in both directions, so this section is about the grade itself.

### 19.1 `calculator` now has a verifier

It was the commonest tool call and the only honest thing the UI could say about
it was "ran without a verifier". Nothing had ever checked the arithmetic.

`CalculatorTool._verify_with_context` re-derives the answer from the requested
expression and compares it to the value the tool reported. The tool itself
prefers the Rust extension while the verifier walks the pure-Python AST
evaluator, so when Rust is present the two values come from different
implementations - a genuine cross-check rather than a re-read of the same
number. Evidence key: `recomputed_value_matched`, verifier id
`calculator.recompute`.

Registration went through the audited allowlist (`_TRUSTED_BUILTIN_CLASSES`,
`AFFIRMATIVE_OUTCOME_KEYS`, `_SAFE_VERIFICATION_EVIDENCE_KEYS`) - and the first
attempt was *rejected* until the allowlist was updated, which is the security
gate working as designed.

`tests/tools/test_calculator_verifier.py` (11 cases) proves it is not vacuous:
a subclass returning `999999.0` for `4821*37` fails, non-numeric output fails, an
unparsable expression fails, and the same claimed value checked against a
*different* expression fails.

### 19.2 A failed tool call was reported as "unverified"

Live, the 2B model emitted an action whose *name* was a prose sentence:

```
tool_name: "Use the calculator tool with the expression '4821*37'."
success:   false
content:   "Unknown tool: Use the calculator tool"
```

The block reported `unverified_tools: 1` and "step 1 ran 1 tool call(s) with no
independent verification". Nothing ran. The grade credited work that never
happened - the same overstatement as calling a tool-free answer verified, in the
opposite direction.

`_tool_counts` now separates three facts: a call that did not succeed is
**failed**; a call that succeeded with a trusted receipt is **verified**; a call
that succeeded without one is **unverified**. `_first_failure_reason` carries
the executor's own message into `StepOutcome.tool_error`, which reaches the
server block and the X-Ray footer, and the retry note now quotes the real
problem instead of blaming verification. The planner's fallback `notes` are
surfaced too, so `source: fallback` can be distinguished from a broken planner.

### 19.3 Live demonstration

Same server, same agent the desktop app boots:

- `Compute 1234*5678 with the calculator tool.` -> real `calculator` call,
  answer `7006652`, `tool_evidence: "verified"`, `verified_tools: 1`.
- `Use the teleport tool to send me to Mars.` -> no invented tool, no fabricated
  success; the model declined in prose and the block graded `none`.
- An unknown-tool turn persists as `failed_tools: 1` with the executor's own
  message, not as "unverified".

### 19.4 `file_read` proves it returned the file's real bytes

Reading a document was the other common call that could never verify, so answers
built on a file always graded `unverified`. `file_read.read_back` re-opens the
path in Python and compares to what the tool returned, after first checking the
reported path matches the requested one.

It opens with `newline=""` deliberately: Python's text mode rewrites `\r\n` to
`\n`, while the tool's Rust reader preserves it. A verifier that opened the file
normally would have failed every correct read of a Windows file — a verifier
that cries wolf is worse than none. `tests/tools/test_file_read_verifier.py`
(6 cases) covers both line endings, truncation, a missing file, a lying
subclass, and a path mismatch. That last test is what forced the request/metadata
check: the first version trusted the tool's own `metadata["path"]`.

### 19.5 `memory_manage` proves it changed the memory file as claimed

"Remember that I prefer tea" is core behaviour, and every such call graded
`unverified`. `memory_manage.read_back` snapshots the file *before* a mutating
action, re-opens it afterwards, and compares the result to the exact edit the
action promised — so a tool that reports success while writing nothing fails,
and so does one that writes something else.

That snapshot is what makes the check meaningful in both directions. Re-reading
the file alone only proves *something* is on disk; comparing against the
pre-write content plus the requested edit proves the tool did what it said and
nothing more. Without a snapshot the verifier fails closed rather than claim an
unproven success. `tests/tools/test_memory_manage_verifier.py` (9 cases) covers
add-twice, update-once, remove, read, a lying subclass, a post-write edit by
something else, and the missing-context case.

### 19.6 A prose action name produced a wall of text in the UI

The very next live turn (same server, same agent) showed the failure path
working *and* a display defect behind it. The 2B model put its whole reasoning
trace into the action **name**:

```
tool_name: skill_calculator(expression="4821*37")` or just the name if it's
           auto-discovered. Given the error message "Unknown tool: call
           `calculator` with expression...", it seems the system tried to
           invoke a function named `call` ...
```

The grade was right (`failed_tools: 1`), but the name was echoed verbatim into
`needs_attention` and the X-Ray footer — a paragraph where a tool name belongs.

Two bounds now: `_display_tool_name` reports a name that could not be a tool name
as `'...' (not a valid tool name)` instead of quoting it, and `tool_name`,
`needs_attention` entries are capped (80 / 300 chars, 8 entries) at the server
boundary. The reason string keeps the executor's real message, which is the part
that matters: `step 1 (native_react) failed: skill_calculator: Unknown tool:
skill_calculator`.

Worth recording what this turn actually proves: `skill_calculator` is not
advertised by `/v1/tools` (85 tools, no such name) — the model coined it after
seeing `skill_manage`. So the model hallucinated a tool, the executor refused
it, the grade said `failed`, and the model's prose still claimed "the computed
value is 178,377" from its own arithmetic. The block told the truth about all of
that. On the same server, `Use the calculator tool with expression 1234*5678.`
twice gave `tool_evidence: "verified"`, `verified_tools: 1`, answer `7006652`.

### 19.7 Tests

`tests/tools/test_calculator_verifier.py` (11),
`tests/tools/test_file_read_verifier.py` (6),
`tests/tools/test_memory_manage_verifier.py` (9),
`tests/orchestration/test_tool_failure_grading.py` (9),
`tests/server/test_orchestration_response.py` (+4, now 14),
`tests/core/test_verifier_registration_startup.py`,
`tests/integration/test_everyday_acceptance.py` and
`tests/cli/test_skill_run_security.py` updated for the new fixtures and the new
(stronger) grade — `think` stands in for "a tool with nothing to verify" now
that `calculator` is verifiable, and a skill step running `calculator` reports
`verification=verified` while the skill *composition* still reports
`not_verified`. Frontend `tsc -b` clean. Full suite: 11,344 passed, 205 skipped,
0 failed.

## 20. Milestone 6 - A real scheduler instead of a straight line

Section 18's coordinator walked `plan.steps` in order, one at a time. That is a
pipeline, not an orchestrator. It could not express three things a multi-agent
system needs:

- "these steps are independent" - so everything was needlessly serial,
- "this step needs that step's result" - so ordering was implicit and
  unverifiable,
- "this step must not run because its input never arrived" - so a doomed step
  still ran and produced confident text from nothing.

### 20.1 The dependency graph

`PlanStep.depends_on` holds earlier step indexes. The planner prompt now asks for
it, and `_parse_depends_on` accepts only references to *strictly earlier* steps.
That one rule makes cycles impossible, so the scheduler needs no cycle detection
and a hallucinated `depends_on: [3]` on step 1 is simply dropped. A malformed
dependency never loses the whole plan.

The important subtlety is the default. `depends_on is None` means the planner
said nothing, and the safe reading of an ordered list from a small local model is
"this step follows the previous one". An explicit `[]` means the planner declared
the step independent. Making omission mean "parallel" was tried first and broke
existing coordinator tests, correctly: it ran a logical chain concurrently and
fed steps the wrong input. Concurrency is now opt-in.

`OrchestrationCoordinator._ready_steps` splits pending steps into runnable and
dead (a dependency finished badly). `run()` loops over rounds, runs the ready set,
marks dead steps `blocked`, and guards against an unresolvable plan so it can
never spin.

### 20.2 Concurrency is measured, not assumed

`_run_group` runs independent steps through a `ThreadPoolExecutor` capped by
`max_parallel` (default 2: this host has 4 GB of VRAM and one resident model, so
"parallel" means a few in-flight requests). Each parallel step gets a copy of the
conversation as it stood when the group began, so no step observes another's
half-written output and merge order stays plan order.

`result.parallel_groups` records a group only when `max_parallel > 1` and more
than one step ran. Previously it recorded `[[1, 2]]` even with `max_parallel=1`,
which claimed concurrency the run did not perform. The test that caught it uses a
`threading.Barrier(2)`: serial execution deadlocks and fails on the barrier
timeout, while real overlap passes.

### 20.3 Blocked is not failed

A step whose dependency failed is recorded with `blocked=True`, agent `""`, and
`error="depends on step N, which did not succeed"`. It is reported as
`step N blocked: ...`, never as a failure of its own agent. A permission denial is
also `blocked`: the agent never ran, so blaming it would be a lie. `StepOutcome.ok`
is now false for a blocked step, so `result.ok` cannot be true for a run with a
hole in it.

### 20.4 Reassignment is to a different agent, never a stolen one

With one local model there is no other model to switch to, so recovery reassigns
the *agent*. `_alternative_specialist` prefers `simple`, `native_react`, `react`,
and records the replaced agent in `StepOutcome.reassigned_from`.

The first version also let reassignment pick an agent that already owned a
different step in the same plan. That ran the dependent step's work early and
made a blocked-dependency test pass for the wrong reason. `_execute_step` now
receives the plan's agent set and forbids stealing any agent assigned to another
step.

### 20.5 Conflicts only where they are checkable

`_detect_conflicts` reports two successful steps writing the same `path` with
different `size_bytes`. That is a real disagreement visible in data the tools
already emit, so it cannot be a false alarm. Contradictions in free text would
need a second model and would be guesswork, so they are not claimed.

### 20.6 Surfacing

The server `_orchestration_metadata` now emits per-step `blocked` and
`reassigned_from`, plus top-level `parallel_groups` (single-step groups and
non-integer junk dropped) and `conflicts`, all bounded. `types/index.ts` and
`XRayFooter.tsx` render them: a blocked step reads `blocked: <reason>` and skips
tool counts, a reassigned step names the previous owner, a `Parallel` row states
which steps genuinely overlapped, and a `Conflict` row shows the contradiction.

### 20.7 Tests

`tests/orchestration/test_dependency_scheduler.py` (15) covers dependency
defaults, explicit independence, invalid-edge dropping, measured thread overlap,
dependent-sees-output, blocked propagation, permission-as-blocked, reassignment,
conflicting and agreeing writes, `max_parallel=1`, and impossible-plan
termination. `tests/orchestration` is 85 passed; `tests/orchestration
tests/server tests/core tests/tools` is 2251 passed, 30 skipped. Frontend
`tsc -b` exit 0.

### 20.8 A flaky test found while proving the suite green

The first full parallel run after the scheduler landed reported
`1 failed, 11361 passed, 205 skipped`. The failure was
`test_session_store.py::test_same_second_ties_route_to_the_truly_latest_channel`
and it failed on its *own* precondition, `len(stamps) == 1`, with two wall-clock
seconds (`09:01:04`, `09:01:05`) rather than on the product behaviour. Three
appends straddling a second boundary under `-n auto` load is not a defect in
`SessionStore`.

Left alone, that flake would eventually hide a genuine tie-break regression, so
the test now pins the three rows to one timestamp and lets `last_active_seq` be
the only ordering input — the mechanism under test. A mutation that drops
`, last_active_seq DESC` from the `ORDER BY` makes it fail with
`'discord' == 'slack'`, and `session_store.py` was restored byte-identically
(sha256 prefix `907e5604b356f4e0`). Recorded as P3-1 in
`JARVIS_DEFECT_REGISTRY.md`.

## 21. Milestone 7 - "recovered" was hiding an abandoned tool

Live turns showed a shape the scheduler tests could not: the model's tool call
failed, the retry answered **in prose with no tool at all**, and the block
reported `recovered: true` with `verified_tools: 0`. The answer then claimed
"111 x 111 = 12321, computed locally". Nothing had been computed.

`StepOutcome` now carries two extra facts:

- `prior_failure` - why the earlier attempt failed, preserved when a later
  attempt succeeds. Recovery used to replace the outcome outright, so the most
  useful diagnostic (the executor's own message) was discarded at exactly the
  moment it became interesting.
- `abandoned_tool` - true when an earlier attempt tried a tool and the attempt
  that succeeded used none. Set by `_attribute_recovery`, which compares the
  first attempt's failure and tool use against the recovered attempt's.

`run()` emits `step N recovered without using a tool (<reason>); its answer is
not verified` for those steps, the server passes `prior_failure` and
`abandoned_tool` through (bounded), and the X-Ray renders
`(recovered WITHOUT the tool: answer unverified)` instead of a bare
`(recovered)`, plus an "earlier failure" row. Reassignment records the same
information, so a reassigned step cannot quietly drop its original cause either.

### 21.1 The planner note now says which failure it was

`plan.notes` said `model did not return a valid plan` for every cause. That
cannot distinguish an empty response (timeout, truncation) from prose (the model
ignoring the format) from JSON without steps, and it is the only diagnostic a
fallback plan carries. `_diagnose_plan_failure` classifies the four cases and
bounds the length, so `source: fallback` is now actionable.

### 21.2 Tests

`tests/orchestration/test_tool_failure_grading.py` +3 (recovery that drops the
tool is flagged unverified and keeps the reason; a retry that really calls a tool
is not flagged; a reassigned step keeps the original cause) and
`tests/orchestration/test_planner.py` +4 (empty response, JSON without steps,
steps without goals, bounded note).

## 22. Milestone 8 - Making the scheduler reachable, and the grade account for it

The scheduler was real but unused: a live run planned a single step every time,
so the dependency graph and the thread pool had no work to do. And once the
scheduler *did* run two steps, the evidence grade was wrong in a new way.

### 22.1 Few-shot examples made the 2B planner emit real plans

Measured against the real engine (`temperature=0`, `max_tokens=512`), the 2B
planner answered **every** goal with exactly one step, including
"Compute 111*111 and separately compute 222*222" and "Compute 37*48, then double
the answer". The instructions already said how to express dependencies; the model
ignored them.

Three compact examples (`_PLAN_EXAMPLES`) changed the behaviour measurably:

| Goal | Before | After |
|---|---|---|
| "Compute 111*111 and separately compute 222*222." | 1 step | 2 steps, `depends_on: []`, `[]` |
| "Compute 37*48, then double the answer." | 1 step | 2 steps, `depends_on: []`, `[1]` |
| "What is the capital of France?" | 1 step | 1 step (unchanged - correct) |
| "Two unrelated jobs: … 111*111 … 222*222" | 1 step | 2 steps, `[]`, `[]` |

The examples name the agent placeholder `AGENT`, substituted at call time with a
registered agent, so the prompt can never advertise an agent the registry does
not have. A simple question still gets one step; that is the behaviour that must
not regress, and a test pins it.

### 22.2 Live: the scheduler actually ran steps together

Same server, same agent the desktop app boots, `qwen3.5:2b`:

```
Compute 111*111 and separately compute 222*222.

plan: model
   plan step 1: [native_react/general] Compute 111*111
   plan step 2: [native_react/general] Compute 222*222
parallel_groups: [[1, 2]]
```

and for the chain:

```
Compute 37*48, then double the answer.
   plan step 1: [native_react/general] Compute 37*48
   plan step 2: [native_react/general] Double the result from the previous step
parallel_groups: None        <- a dependency, so it waited
```

`parallel_groups: [[1, 2]]` is recorded only when the run really overlapped, and
`None` for the chain is the negative control.

### 22.3 The grade was wrong once two steps were involved

That first concurrent run reported `tool_evidence: "verified"` while step 1 had
recovered by writing prose with no tool at all. The grade counted tool calls
only, so one receipt from step 2 was enough to certify the whole run.

`_orchestration_metadata` now counts steps with `abandoned_tool`, and one such
step downgrades the run to `unverified` (a `failed` tool still outranks it). The
count is surfaced as `abandoned_steps`, the Evidence row says
`ran without a verifier (1 step(s) dropped their tool)`, and the receipt that did
exist is still reported. Re-run live:

```
ok: False | evidence: unverified | v/f/u: 0 0 0
   ATTENTION: step 1 recovered without using a tool (calculator: Invalid
              arguments: expected a JSON object, got str.); its answer is not verified
   ATTENTION: step 2 recovered without using a tool ('Use the calculator tool to
              compute $222...' (not a valid tool name): Unknown tool: ...); its
              answer is not verified
```

The model's answer even echoed "not verified" itself, because the coordinator's
`needs_attention` list was fed into synthesis. The block and the prose agreed,
which is the whole point.

### 22.4 What this exposed, and did not fix

The failures behind those notes are the model's, not the scheduler's, and they
are now visible instead of hidden:

- `native_react` emitted tool *arguments* that were a bare string, not a JSON
  object (`expected a JSON object, got str`), then the retry emitted a tool
  *name* that was a sentence. Both are the 2B model misusing the tool protocol.
- The answer's arithmetic was also wrong (`111*111 = 123,454`). The block said
  `unverified`, so nothing claimed otherwise.

Making a 2B model reliably form valid tool calls is a separate piece of work
(arguments repair, or a stricter action schema in the agent prompt). It is
recorded, not claimed as done.

### 22.5 Tests

`tests/orchestration/test_planner.py` +3 (the examples exist and show both
`"depends_on":[]` and `"depends_on":[1]`; the example agent is one that is
actually registered; a simple goal is still asked for one step).
`tests/server/test_orchestration_response.py` +3 (an abandoned step withholds
`verified`, a failed tool outranks it, no key when every step kept its tool).
`tests/orchestration` 92 passed; `tests/orchestration tests/server tests/core
tests/tools` 2266 passed, 30 skipped. `tsc -b` exit 0.

Full suite after all of §20-22: **11,377 passed, 205 skipped, 0 failed** (33 more
tests than the 11,344 baseline). Integrity re-checked afterwards: HEAD `debe666`,
241 status lines, 0 deletions, live `~/.openjarvis/config.toml` sha256 prefix
`B9747BE4` and `memory_facts.jsonl` `B6201E8E` (7,572 bytes, 49 lines) unchanged.

## 23. Milestone 9 - Shared memory that actually reaches a specialist

The orchestrator accepted a `memory_provider` and put its output on
`AgentContext.memory_results`. `BaseAgent._build_messages` never read that field.
Every delegated step therefore ran with **no memory at all**, while the config
switch, the coordinator parameter and (after §22) the X-Ray all looked wired. A
silently dead parameter is worse than a missing feature: it makes the system
report a capability it does not have.

Reading the real path first is what surfaced it: `agents/executor.py` and
`agents/rlm.py` consume `memory_results`, but the base class the specialists
inherit from only reads the conversation, and memory reaches a prompt on this
codebase through **system messages**, not through `AgentContext`.

### 23.1 One selection path, not two

`inject_context` already owned the trust filtering and the budgeting. Copying
that logic into the orchestration layer would have produced a second copy of
security rules - a second place to be wrong. `select_context()` was extracted
from it as the single implementation, returning a `ContextSelection`
(results, facts, tokens); `inject_context` now renders that selection. The
refactor is behaviour-preserving: `tests/memory tests/cli/test_ask_context.py
tests/tools` 1507 passed immediately after it and before any new wiring.

### 23.2 A per-step provider

`orchestration/memory_context.py` adds `StepMemory` (messages + counts + error)
and `StepMemoryProvider`:

- the query is the **step's own goal**, so two steps retrieve what each needs
  instead of both inheriting one answer's context;
- provenance is **counts only** - never a character of memory content in
  metadata, a log line, or the API;
- the rendered message is bounded independently of the token budget, because
  that budget is an estimate;
- every failure is caught and returned as `error`, so a broken backend costs a
  step some context, never the step.

`from_config` honours `agent.context_from_memory`. It deliberately does **not**
gate on `memory.enabled`: that switch starts the background fact-extraction
service, and the chat path still injects retrieved documents when it is off.
Gating on it would have made delegated steps weaker than the turn that started
them - a live probe showed a default config returning `used=False` while the same
config's chat path could still retrieve, and the unit test was then corrected.

### 23.3 Memory cannot leak between steps

Memory goes into a **step-local copy** of the conversation, never the shared one.
If it went into the shared conversation, step 1's retrieved context would
accumulate into step 2's prompt and then into the final synthesis, so a fact
relevant to step 1 would read as authoritative for step 3. A test pins both
halves: step 2 sees step 1's *output* but not step 1's *retrieved memory*.

The older list-returning provider contract is still accepted and rendered
through the same formatter, so existing callers and tests keep working.

### 23.4 Live proof, and what it cost to get an honest one

Demo home is a temp `OPENJARVIS_HOME`; the live `~/.openjarvis` was never used.
A note was indexed (`jarvis memory index`), then `jarvis serve --port 8895
--agent jarvis` answered:

- `According to my saved notes, which drink do I prefer?` -> **"I prefer jasmine
  tea."** with `memory: {"used": true, "results": 1, "tokens": 16}` and **no
  `facts` key** - the answer came from the indexed document, not from extracted
  facts (that home's fact service was off and it has no facts file at all).
- The same turn recorded a real reassignment: the planner chose `minions`, which
  failed with `ModuleNotFoundError: No module named 'anthropic'`, and the step was
  reassigned to `simple` with `prior_failure` preserved and `abandoned_tool:
  false` because the recovered attempt kept its tool path.

### 23.5 Two extractor defects the demo exposed

The first demo run used a home with the fact service **on**. Afterwards the fact
file contained `Hello`, `I am here`, `How can I help?` - the assistant's own
pleasantries stored as durable facts about the user. Probing the extractor
directly showed why, and a second defect next to it:

| User text | Model output | Stored before | Stored now |
|---|---|---|---|
| `Say hello in three words.` | `["Hello", "I am here", "How can I help?"]` | 3 bogus facts | nothing |
| `My name is Sam and I live in Tbilisi.` | `[{"fact": "Sam lives in Tbilisi."}]` | **nothing** (real fact lost) | the fact |

So the extractor was simultaneously inventing memory and discarding it. Fixes:
object-shaped facts are resolved through their string value instead of rejecting
the whole array; questions and an exact-match closed set of pleasantries are
rejected with a debug log; the prompt now forbids greetings and questions. On
the live 2B model the greeting case returns `[]` and the personal statement is
captured.

The closed list is deliberate: guessing at phrasing would start dropping real
facts, and a fact is a statement - never a question.

### 23.6 Surfacing and X-Ray

`StepOutcome.memory` -> `_memory_provenance()` in `server/routes.py` (whitelist:
`used`, `results`, `facts`, `tokens`, truncated `error`) -> `OrchestrationSummary`
-> `XRayFooter` rows `Step N memory` with `N fact(s), M document(s)`, or
`unavailable: <reason>` in warning colour.

### 23.7 Tests

`tests/orchestration/test_step_memory.py` +16: the specialist receives the
remembered text; each step is queried with its own goal; memory does not leak
into the shared conversation; a disabled switch does not even query; a disabled
fact service still permits document recall; untagged documents fail closed;
quarantined facts never reach a step; the legacy list contract still renders; a
broken provider does not break the step; the provenance dict carries no content;
the rendered context is bounded.

`tests/memory/test_fact_extractor.py` +4 / 1 rewritten (object-shaped facts,
mixed arrays, unusable elements still rejected, questions dropped, greetings
dropped). `tests/server/test_orchestration_response.py` gained the `memory` key
in its expected summary.

`tests/memory tests/cli/test_ask_context.py tests/tools` 1507 passed after the
`select_context` refactor; `tests/orchestration tests/memory tests/server
tests/cli` 1870 passed; full suite **11,393 passed, 205 skipped, 0 failed**
(16 more than the 11,377 baseline). `tsc -b` exit 0; `npm run build` built.

### 23.8 Still open

`memory.enabled` remains off by default, so on a stock config the fact store is
empty and only indexed documents are recallable - correct, but it means "JARVIS
remembers you" requires the user to turn the service on.

## 24. Milestone 10 - Three defects that only showed up on the real model

§22.4 recorded the 2B model's tool-call formation as "recorded, not fixed". With
memory wired, the next live goal exposed it directly, and following it down
turned up two more defects in the same path. All three are fixed and each one is
measured on `qwen3.5:2b`, not on a fixture.

The live symptom was a run whose answer said *"I've computed 47*89 using the
calculator tool"* while the block said `tool_evidence: none` and
`tool_results: []`. That block was **honest** - no tool had run. The model had
written a sentence where a tool name belongs, the executor answered
`Unknown tool: I will construct a sentence that starts with Hello...`, and the
step then "recovered" by answering in prose.

### 24.1 A sentence is not a tool name (native_react)

`_resolve_tool_name()` matches the model's `Action` text to a registered tool:
exact match first, then a case/backtick-insensitive match, and only then a
registered name found in the text — and in that last case **only when the text
shows it is being used as a tool**. Two or zero matches is ambiguous, so the text
is passed through untouched and the executor still reports the honest
`Unknown tool` error. JARVIS never picks a tool the model did not name.

The marker requirement is not decoration. `think` is both a registered tool and
an ordinary English verb, so a plain-token match would have turned "I think I
should compute this by hand" into a `think` tool call — the same class of
invented call this section exists to remove, just in the other direction. A
candidate is accepted only when it is quoted/backticked, follows
`use/using/call/calling/invoke/with/tool` (optionally `the`), or is
identifier-shaped (`_` or `.`, which prose does not contain). Otherwise the text
is left alone.

Effect: a fabricated tool failure disappears. "Say hello in three words" now
grades `tool_evidence: none` with **no** `needs_attention` entry, instead of
reporting `abandoned_steps: 1` caused by a call the model never made.

### 24.2 A bare string argument for a one-parameter tool

`Action Input: "project notes"` is valid JSON - a string - so the executor
rejected it with *"expected a JSON object, got str"*. `_repair_action_input()`
wraps it as `{"query": "project notes"}` **only** when the named tool has
exactly one required parameter (or exactly one parameter at all, absent a
`required` list). Two required parameters is ambiguous and is passed through, so
the model still gets the real error instead of a guessed argument.

Test-only proof of the bound: `test_a_multi_parameter_tool_is_never_guessed`.
Live proof of the repair: `Use the calculator tool to compute 977*331` ->
`323387`, `tool_results: [{calculator, success, verified}]`,
`tool_evidence: "verified"`, receipt evidence `recomputed_value_matched: true`.

### 24.3 The planner threw away complete plans, and blamed the wrong cause

While checking that the few-shot examples still worked, the planner logged
`returned prose, not a JSON object` - and the excerpt was a **complete, valid
plan**. Reproducing it turned up two mis-escapes from the same model:

| Model output | `json` error | Recovery |
|---|---|---|
| real newline inside a string value | `Invalid control character` | `strict=False` |
| `"goal":"…",` + newline + `"agent":…` (stray quote at every line end) | `Expecting ':' delimiter` | drop the stray quote between separator and line break |

`_loads_lenient()` applies strict parsing first, then `strict=False`, then the
narrow stray-quote repair. Every step still requires the result to be valid JSON,
so a truncated reply, a trailing comma, or prose still fails closed - pinned by
`test_parse_plan_still_rejects_structural_json_damage` and
`test_quote_repair_does_not_touch_legitimate_string_content`.

The diagnosis was also wrong: text that starts with `{` and cannot be parsed is
**malformed JSON**, not prose, and the two have different causes. It now says so.
Live: the goal that failed three times out of three now returns `source: model`
three times out of three.

### 24.4 The planner predicted answers it could not know

My own §22 few-shot examples said `"acceptance":"calculator reports 12321"`.
Taught that shape, the model wrote
`"acceptance":"calculator reports 121990999678"` for `987654*123457`, whose real
value is `121932799878`. Acceptance is metadata and never used to grade, so no
answer was wrong - but the plan asserted a value a **correct** answer would fail,
which is the same unearned certainty §19-22 removed.

The prompt now says acceptance describes the *form of the evidence* and must
never predict a result or contain a number not given in the goal, and all three
examples were rewritten (`"the answer states the calculator's result for
37*48"`). `test_planner_examples_never_predict_a_result` fails if a shipped
example asserts a value. Verified live on three goals: every acceptance is now
evidence-shaped and carries no fabricated number.

### 24.5 Tests and suite

`tests/agents/test_native_react_tool_call_repair.py` (21 cases: name resolution
exact/fuzzy/quoted/phrase-marked/identifier-shaped/ambiguous/none, the
plain-verb bound, argument repair single/multi/no-schema/invalid, end-to-end
repair and end-to-end honest failure).
`tests/orchestration/test_planner.py` +6 (stray quotes, literal newline,
structural damage still rejected, legitimate quotes preserved, malformed-vs-prose
diagnosis, no predicted results).

`tests/orchestration tests/agents tests/memory tests/server` **1881 passed, 11
skipped**. `tests/agents/test_native_react*.py` 118 passed.

### 24.6 Still open

The bigger question behind all three is why a 2B model is asked to form JSON tool
calls at all. These repairs make its *unambiguous* mistakes recoverable and keep
its ambiguous ones honest; they do not make the model reliable. A model with
native tool calling would remove the class, and that is a model-quality change,
not a code change.


## 25. Milestone 11 - Six surfaces that promised what they could not deliver

All six defects below were measured on the demo home with the real server, and
all have the same shape as everything since §19: a surface stating something it
could not back.

### 25.1 The planner was offered agents that cannot run here

`specialist_keys()` returned every registered agent except a short hard-coded
deny-list. The planner therefore wrote plans naming `minions`, and the step died
with `ModuleNotFoundError: No module named 'anthropic'`. Live, the exact turn
"According to my saved notes, which drink do I prefer?" planned

```json
{"step": 1, "goal": "Retrieve your saved notes", "agent": "minions"}
```

failed, and only answered after a recovery reassignment. The user saw a plan
promise work JARVIS had no capability to do.

The registry answers "what can be constructed", which is not the question the
planner is asking. Each agent class now answers it for itself:

```python
@classmethod
def is_delegable(cls) -> Tuple[bool, str]: ...
```

- `BaseAgent` defaults to `(True, "")`, so third-party agents that predate the
  hook keep working.
- `LocalCloudAgent` returns `False` for all nine hybrid paradigms: they
  coordinate a *cloud* supervisor against a locally served model and read
  bench-shaped `context.metadata` (`problem_statement`, hints). They stay
  reachable by name (`jarvis chat --agent minions`); they are just not
  advertised as general specialists.
- `OpenCodeAgent` checks `shutil.which("opencode")`.
- `ClaudeCodeAgent` checks node, npm, the runner, and the SDK package itself.

The coordinator filters through `_delegable()`, which is deliberately defensive:
a probe that raises is read as **unavailable**, because the safe reading of
"unknown" is "do not promise the user this step".

Two follow-on bugs the filter exposed:

1. `_default_specialist()` still preferred `native_react` by name without
   checking availability, so it could return exactly the agent just withheld. It
   now checks, then falls through to the first available specialist.
2. A registered agent used as the *default* is not the same as one the planner
   may *name*, so the two paths share one predicate.

Withheld agents are not silent. `OrchestrationResult.unavailable_agents` carries
`{agent: reason}`, the server caps it at 8 entries / 120 chars per reason, and
the X-Ray shows `minions unavailable — hybrid local+cloud bench harness; needs a
cloud provider`. Live on the same turn, `minions` is gone from the planner's
choices and the run reports ten withheld agents with reasons.

### 25.2 A paraphrased step goal lost the retrieval

Even with a sane specialist, the same turn answered "I do not have access to your
saved notes" - while the identical home returned "My preferred drink is jasmine
tea" for the user's own wording. Retrieval was queried with the *step goal*,
and the planner had paraphrased the question down to "Retrieve your saved notes",
which shares no term with the indexed note. Sparse-only retrieval here scores
every hit `0.0`, so term overlap is the entire mechanism.

`StepMemoryProvider.for_step(goal, *, turn_goal="")` now queries the step goal
first and, only if that retrieved nothing, retries with the user's own turn. The
step goal still wins when it works (a step knows best what it needs), and
`query_source` records which one won as `"step"` or `"turn"` - a mode name, never
content, so it can cross the API boundary and make a weak recall diagnosable.

Three bounds keep the fallback honest:

- an identical fallback string is not queried twice;
- a backend *error* is reported, not retried into silence;
- the coordinator catches `TypeError` from providers with the older
  single-argument signature, so a third-party provider keeps working (only the
  fallback is lost) and logs that it did.

The last point was itself a bug I introduced. `for_step` accepted `turn_goal`
but `__call__` - which is what the coordinator actually calls - did not, so every
orchestrated step raised `TypeError`, took the one-argument branch, and the live
turn still reported `memory: {used: false}` while the same object probed
correctly in isolation. The signature mismatch was invisible because the
`TypeError` handler was doing its job. `__call__` now forwards the keyword and
the handler logs when it fires.

### 25.3 A quoted tool name in a call phrase was not a call
A live two-step run logged this Action in `needs_attention`:

```
step 1 recovered without using a tool ('Call `calculator` with the expression
'48*37' (not a valid tool name): Unknown tool: Call `calculator` with the
expression '48*37'.); its answer is not verified
```

The step got the right answer anyway, but the receipt said the calculator was
abandoned — so the arithmetic was graded unverified. §24.1's matcher had a
docstring claiming quoted names are accepted; the regex was
`verb \s+ (?:the\s+)? name`, so a backtick between the verb and the name broke
the match. The name was then passed through verbatim and the executor honestly
reported an unknown tool — honest, but about a call the model had made clearly.

The phrase pattern now tolerates one quote character (`` ` ``, `'`, `"`) on
either side of the optional article. The quote is still only considered *after*
a tool verb, so a bare quoted mention ("I won't use the word `think`") does not
become a call. Verified against the real `jarvis serve` tool set, not a fake
dict: `Call \`calculator\` with the expression '48*37'` → `calculator`.

### 25.4 The argument was not JSON at all

With the name resolved, the same call still failed — differently:

```
Invalid arguments JSON: Extra data: line
```

`_repair_action_input` only wrapped text that was *valid* JSON (`"48*37"`, a
string). The model wrote `48*37` with no quotes, which is not JSON, so it went
to the executor untouched and the calculator received nothing. Fixing the name
only moved the failure one layer down — which is why the end-to-end probe (real
tool objects, real executor, scripted model text) was necessary: the unit tests
for name resolution were all green while the call still could not execute.

The repair now also wraps a bare scalar, under bounds that keep "never guess"
intact:

- exactly one candidate parameter (one required, or one at all);
- that parameter is declared `string` — a numeric parameter does not say the
  model meant this text;
- one line, no `{}[]"`, at most 200 chars, and not starting with `-`/`#`;
- a schema with no declared type disqualifies it.

Damaged structures (`{"query": "unterminated`, `[1, 2`) are still passed
through so the executor reports the true error. End to end with the real
calculator: `48*37` → `1776.0`, `verification: VERIFIED`.

### 25.5 Memory replaced the system prompt instead of joining it

A third thing surfaced once the memory fallback started working. Two-step live
run: both steps reported `memory: {used: true, results: 1}`, and the second
answered *"the notes do not contain information about which drink you prefer"* —
while the note it had just been handed says exactly that.

`BaseAgent._build_messages` decided whether to add the config-level system prompt
like this:

```python
_context_has_system = any(m.role == Role.SYSTEM for m in context_messages)
```

It meant "the caller already supplied instructions", but memory context is also
a system message, so a step whose only system message was injected memory got
**no instructions at all** and kept the facts. Memory and persona were fighting
for one slot instead of sharing it. The check now ignores messages tagged
`memory_context`, because injected data is not a caller instruction.

The two are folded, not concatenated twice: `system_parts` joins the built prompt
and every system message into one leading system message, which the Qwen-family
chat templates require anyway.

Verified at 1951 tests across `tests/orchestration tests/agents tests/memory
tests/server tests/prompt`, and live in a run where a step kept its instructions
*and* its recalled fact.

### 25.6 Prose claimed a tool that never ran

With everything above fixed, the live server produced this answer:

```
QUESTION: Compute 48*37 with the calculator.
ANSWER: The computation for 48x37 has been completed using the calculator:
```

`TOOL_RESULTS: []`, `tool_evidence: none`, `needs_attention: []`. The metadata was
honest and the sentence the user reads was not: it said the calculator had done
the work, printed no number, and nothing contradicted it. The X-Ray lives in a
collapsed footer; the answer is what a user believes.

`OrchestrationCoordinator._claimed_tool_names()` now detects a tool name the
prose says it used. Three bounds keep it from becoming an accusation machine:

- **only names the step actually had**, so a stray word is not reported;
- **a claim marker must be adjacent** — a use-verb within 24 characters ("using
  the calculator", "with the calculator", "I ran the calculator") or an
  attribution ("from the calculator", "by the calculator") — so a passing
  mention is not a claim;
- **advice is not a claim**: a modal within the preceding 24 characters ("you
  could use the calculator", "we should call it next") makes the sentence a
  suggestion and it is skipped. Without this bound, the first version told a user
  their *correct* answer was suspect.

Only a **successful** call counts as having used the tool. A failed call is
already graded `failed`; a step that never called anything yet describes the
result is the defect being targeted.

Two surfaces move, because a claim has two audiences:

- `StepOutcome.claimed_tools` (→ server `claimed_tools`, capped at 5) and a
  `needs_attention` entry: *"step 1 says it used calculator, but no such tool
  call succeeded in this run"*, plus an X-Ray `claimed tool` row;
- one appended sentence in the answer itself, so the reader is told without
  opening anything: *"Note: no calculator call succeeded in this run, so any
  result above attributed to it is the model's own text, not a tool result."*

The model's own words are never rewritten — that would be inventing. The denial
is a separate machine-generated sentence, so what the model wrote and what the
system verified stay visibly distinct.

Live, three consecutive runs of the same goal: two produced the false claim and
both were flagged and denied; the one that answered cleanly (`The result of 48 ×
37 is **1,776**.`) got no note.

### 25.7 Tests and suite

`tests/orchestration/test_specialist_availability.py` (12 cases: available
offered, unavailable withheld with reason, a raising probe treated as
unavailable, a hookless agent still offered, a non-tuple return read as
availability, the planner only shown available names, the list reaching the run
record, the default never landing on a withheld agent, the hybrid declaration
and its subclass parity, and the missing-binary reason).

`tests/orchestration/test_step_memory.py` +5 (fallback query, step goal wins when
it works, no fallback without a turn goal, identical fallback not re-queried, a
broken first query not retried, and the coordinator-uses-`__call__` regression).
`tests/server/test_orchestration_response.py` +2 (unavailable agents exposed with
reason; bounded, sorted and optional).

`tests/agents/test_native_react_tool_call_repair.py` +8 (quoted name in a call
phrase, quoted name after the article, a quoted mention without a verb still not
a call, a bare scalar filling a single string parameter, and five bounds: numeric
parameter, untyped parameter, multiline, JSON-shaped, multi-parameter, overlong).
`tests/agents/test_native_react*.py` 129 passed.

`tests/agents/test_base_agent.py` +2 (memory context does not suppress the
default prompt; nor a caller-supplied one).

`tests/orchestration/test_tool_claims.py` (24 cases: four claim phrasings caught;
six advice/plain-prose forms not caught; an ambiguous everyday verb (`think`) only
caught with explicit tool evidence or a quote; a name that was never available not
accused; the claim recorded on the step and in `to_dict`; the answer corrected; a
successful call not accused; a failed call still counted as not using the tool; a
clean answer untouched; both tools named once; a repeated claim producing one
note). `tests/server/test_orchestration_response.py` +1 more (claimed tools
exposed and bounded).

`tests/orchestration tests/agents tests/memory tests/server tests/prompt`
**1976 passed, 11 skipped**.

Full suite: **11,501 passed / 205 skipped / 0 failed** in 201 s (`-n auto`).

### 25.8 What these six share

Every one of them was a surface that stated something it could not back:

| Surface | Claim | Reality |
|---|---|---|
| the plan | "step 1 uses minions" | no `anthropic` module on this host |
| the memory row | "used: false" | the fact was indexed and one query away |
| `needs_attention` | "the calculator was abandoned" | the model called it correctly, quoted |
| the executor | "Invalid arguments JSON" | the model gave a plain expression |
| the step prompt | `memory: used` | the memory was included, the instructions were not |
| the answer | "completed using the calculator:" | no calculator call ran at all |

The pattern is the same as §19-24: the system knows enough to either do the work
or say precisely why it cannot, and the defects are all places where it did
neither. None of them required weakening a check, and none of them made a passing
demo by lowering a bar.

One honest limitation: the claim detector reads English patterns. It catches the
phrasings this model actually produced and it deliberately stays silent when the
sentence is ambiguous, so an unusual wording ("the calculator performed admirably")
would pass unreported. That is the same trade as §24.1 — a missed caveat is
better than an accusation against a correct answer — and it is why
`tool_evidence: none` remains the authoritative signal, with the detector as a
second line for the text.


## 26. Milestone 12 - The calculator's answers became the user's "facts"

This one started as an incident, not a feature. The live
`~/.openjarvis/memory_facts.jsonl` had grown to 8,247 B / 56 lines, and the
newest entries were:

```
48*37=1776
48*37 = 1,776.
plus 2 equals 4
You prefer jasmine tea
```

The first three are the *output of a calculator step*, stored as durable facts
about the user. Because retrieval injects stored facts back into later prompts,
a stale computed number could later surface as something JARVIS believes.

### 26.1 First, rule out the demo server

The writes were timestamped 16:38:39 and 16:39:08 — while a demo server I had
started was serving. That looked like a leak from the demo home into the real
home, so I checked it before touching any code:

| Check | Result |
|---|---|
| demo home `jarvis_memdemo_home2` `[memory]` | `enabled = false` |
| "Memory svc" line in each 8895 server log | only the earliest server (pointed at the *enabled* home, 15:30–15:33) |
| facts path a home2 process resolves | `…\jarvis_memdemo_home2\memory_facts.jsonl`, not the live file |
| live facts mtime across my 16:45 and 16:54 demo runs | unchanged at 16:39:08 |

So the demo servers provably did not write the live file: they had no extractor
and resolved the demo path. The writes came from a process using the live home —
the pre-existing server the user runs. Nothing was reverted or edited; the live
facts remain the user's data and a cleanup still needs explicit approval.

The same check settled the older pollution too. `Hello`, `I am here` and
`How can I help?` are now rejected by `_clean_fact` (the §23.5 fix), so their
presence dates the write to the stale 14:49 process that was still running the
pre-fix code. A restart stops that source; no new code was needed there.

### 26.2 The defect the check *did* find

`_clean_fact` still accepted the arithmetic results:

```python
>>> ext._clean_fact("48*37=1776")
'48*37=1776'
```

That is the same class as §23.5: the extractor is told to keep durable,
user-specific facts and the model returns a task result instead, so a post-filter
is the reliable place to stop it. The arithmetic values could not have come from
the assistant message either — the extractor is only ever given the user's text —
so this is the 2B model inventing a fact from the question, then it being stored.

`_is_arithmetic_result()` rejects a candidate only when all of these hold:

- it contains a digit **and** an arithmetic operator (`* × + / ÷ ^ =`) or word
  (`plus`, `equals`, …);
- it mentions no person (`I`, `my`, `you`, `we`, …), because
  `my rent is 1200 + 300` is a real fact about the user;
- after removing digits, operators and arithmetic words, nothing remains but
  punctuation — so `The sum is 12` and `User runs 5 km daily` stay.

The first version removed the words with `str.replace` over a `frozenset`, and it
was order-dependent: stripping `equal` from `equals` leaves `s`, so `plus 2
equals 4` was dropped or kept depending on set iteration order. It passed when
called alone and failed inside the real parse loop — which is exactly why the
end-to-end check below uses the service, not the helper. Whole-word matching
(`\b(?:…)\b`, longest first) fixed it.

### 26.3 Verification

`tests/memory/test_fact_extractor.py` +4 (the measured arithmetic strings
dropped; a computation about the user kept; non-arithmetic numbers kept; a
sentence about a sum kept). `tests/memory/test_memory_service.py` +1 that runs
the **real** `FactExtractor` inside the real `MemoryService` and asserts the
store ends up with only the real fact — so a filter that is correct alone but
bypassed in wiring cannot pass.

`tests/memory tests/server tests/orchestration tests/agents` **1,947 passed,
11 skipped**. Full suite: **11,501 passed / 205 skipped / 0 failed** in 201 s.

Executed proof (`%TEMP%\opencode\probe_arithmetic_memory.py`, real store +
service, scripted model text taken from the live file):

```
model proposed : ['48*37=1776', '48*37 = 1,776.', 'plus 2 equals 4', 'You prefer jasmine tea']
store kept     : ['You prefer jasmine tea']
```

### 26.4 What stays open

- The already-stored arithmetic rows are still in the live file. Removing them
  is an edit to user data and needs explicit approval.
- The filter is English word-based, like §23.5 and §25.6. An unusual phrasing of
  a computation can pass; the goal is to stop the class this model produces, not
  to prove arithmetic detection.


## 27. Milestone 13 - A relevance threshold that silently deleted all memory

`memory.context_min_score` reads like a relevance cut-off in `[0, 1]`, so `0.3`
is a natural value for "only keep decent matches". On this host it deleted every
retrieved document, and nothing anywhere said so.

### 27.1 Measured on the real index

```
backend: sqlite
query 'which drink do I prefer'  -> score=3.375e-06  "My preferred drink is jasmine tea..."
query 'tea'                      -> score=1.222e-06  same document
query 'completely unrelated...'  -> 0 hits
```

The sparse backend returns reciprocal-rank magnitudes, not similarity in
`[0, 1]`. So the same threshold means opposite things depending on the backend:

| `min_score` | documents retrieved | what the user sees |
|---|---|---|
| `0.0` (default) | 1 | memory works |
| `0.001` | 0 | "I do not have access to your notes" |
| `0.3` | 0 | same |

`min_score=0.0` is the default, which is why this had not bitten yet — and also
why a user who tunes it once loses memory with no error, no log line, and a
`memory: {used: false}` row indistinguishable from "nothing matched".

The robust fix is not to reinterpret the number (a dense backend legitimately
uses `[0, 1]`, and rescaling one backend's scores into another's units invites
exactly the silent behaviour this is about). The fix is to make the deletion
**observable**:

- `ContextSelection.dropped_by_score` counts what the threshold removed;
- a positive threshold that removes *everything* logs one warning per process
  (`memory.context_min_score=0.3 removed all 1 retrieved document(s); scores are
  backend-specific (this sparse backend returns ~1e-6, not 0-1), so set 0.0 to
  disable the filter`);
- `ContextConfig.min_score`'s docstring now states that `0.0` is the only value
  safe across backends;
- `StepMemory.dropped` carries the count, the server exposes it under `memory.dropped`,
  and the X-Ray shows `2 result(s) below context_min_score`.

### 27.2 The fallback interaction

A below-threshold hit counts as a *miss* for §25.2's fallback, and that is
deliberate: the threshold is the user's relevance bar, so a step goal that only
produced a below-bar match has not answered the step. The user's own wording is a
genuinely different query and may clear the bar — and it did in the test, ending
with `query_source: "turn"` and `dropped: 0`. If both queries are filtered,
`dropped` is reported and the step honestly has no memory.

### 27.3 Verification

- `tests/memory/test_context.py` +5: total removal counted; zero threshold counts
  nothing; partial removal still reports; the emptying threshold warns exactly
  once; a threshold that keeps something does not warn.
- `tests/orchestration/test_step_memory.py` +3: the provider keeps the drop count
  (`to_dict()["dropped"]`); a filtered step falls back to the turn wording and
  recovers; both queries filtered reports the drop and no memory.
- `tests/server/test_orchestration_response.py` +1: `memory.dropped` reaches the
  X-Ray payload.
- Live on a demo home with `context_min_score = 0.3`: X-Ray
  `memory: {used: false, query: "turn", dropped: 1}` and the one-time server
  warning above. The answer named the real cause instead of implying an empty index.
- `tsc -b` exit 0.

The threshold is still not scale-aware; that would need per-backend units, which
is a larger design change. What is fixed is that it can no longer delete memory
quietly.


## 28. Milestone 14 - A scratchpad downgraded a verified answer

`think` is a zero-cost reasoning scratchpad: it echoes its input. It is
registered as a tool, it succeeds, and it has no verifier - so `_tool_counts`
counted it as "a tool ran without independent verification".

The effect, measured live on the two-step demo run:

```
TOOL_RESULTS: [{"tool_name": "calculator", "success": true,
                "verification": {"status": "verified",
                                 "evidence": {"recomputed_value_matched": true}}},
               {"tool_name": "think", "success": true,
                "verification": {"status": "not_verified"}}]
"tool_evidence": "unverified"
```

The arithmetic had been independently recomputed and matched. The grade said the
run was unverified - because the model thought out loud in the approved tool.
That is the §25 defect pointing the other way: not an unearned green check, an
unearned amber one. A warning that fires on correct behaviour teaches the user to
ignore warnings.

### 28.1 The fix is a declaration, not a list

The tool says what it is, next to where it is defined:

```python
class BaseTool:
    #: Whether this tool's output can carry evidence about the world.
    contributes_evidence: bool = True
```

```python
class ThinkTool(BaseTool):
    contributes_evidence = False
```

`OrchestrationCoordinator._evidence_free_tools()` reads that declaration from the
tool objects it already holds. There is no hard-coded `{"think"}` in the
orchestrator, so a future scratchpad is classified where someone creates it, and
a tool that never declares the attribute keeps the stricter grade.

`_tool_counts(result, evidence_free=...)` skips a *successful* call to such a
tool. Two bounds:

- a **failed** call still counts as failed - the tool is a no-op but the failure
  is real and must not vanish;
- only declared tools are skipped - `web_search` without a receipt is still
  `unverified`, because its output does assert something about the world.

A step that used only the scratchpad now has `(0, 0, 0)` evidence, which grades
`none`. That is accurate: thinking is not evidence, and `none` says exactly that.

### 28.2 Verification

`tests/orchestration/test_tool_failure_grading.py` +5: a verified result is not
diluted by a successful scratchpad; a scratchpad-only step has no evidence rather
than bad evidence; a failed scratchpad call still counts; an undeclared tool keeps
the stricter grade; the coordinator reads the declaration from the tool object.

Executed proof (`%TEMP%\opencode\probe_think_grading.py`) - real `think` and
`calculator`, real executor, real `NativeReActAgent`:

```
counts without the fix (think counted): (1, 0, 1)   (verified, failed, unverified)
counts with the fix    (think skipped): (1, 0, 0)
```

The full-suite figure below is from the run after all four §26-28 changes.


## 29. Milestone 15 - Memory answered questions it had no match for

A live two-step run asked the web for the latest Python release and to compute
`48*37`. Step 1 reported `memory: {used: true, results: 1, query: "step"}`. The
retrieved document was the demo note *"My preferred drink is jasmine tea"*.

That note shares exactly one word with the step goal: **"the"**.

### 29.1 Why the sparse backends returned it

Both shipped lexical backends turn a query into an `OR` of its tokens and score
documents with BM25 (`rust/crates/openjarvis-tools/src/storage/sqlite.rs:207`,
`bm25.rs:119`). An `OR` is right for content words - a document is relevant if it
contains *any* of them - but function words are in almost every English document,
so they match for grammatical reasons, not topical ones.

With one tea note indexed:

| query | sqlite score | bm25 score | correct? |
|---|---|---|---|
| `the` | `1e-6` | `0.2877` | no |
| `Find the latest Python release` | `1e-6` | `0.2877` | no |
| `which drink do I prefer` | `3e-6` | `0.6832` | yes |

The scores do **not** separate the cases, which is why §27's threshold could not
have caught this: a genuine sparse match also scores `1e-6`. The retrieval was
reported as used with full provenance, so every surface was honest about a
document that had nothing to do with the question. The step prompt then carried
a tea preference into a Python question.

### 29.2 Dropping function words from the query, not the score

`openjarvis/tools/storage/_query.py` owns the rule:

- `lexical_terms(query)` splits exactly like the Rust layer (on any
  non-alphanumeric character, so `48*37` is two terms), lowercases, deduplicates
  and removes English function words;
- `lexical_query(query)` returns the joined content words, or `""` when nothing
  topical is left.

A query with no content words cannot express a topic, so both backends return no
results instead of passing it on. Only the *query* is filtered - stored documents
keep their function words, so a selected note still reads normally.

The list is English only and contains no content word: no verbs of asking
(`find`, `show`, `search`) and no nouns, so nothing a user could be asking about
is dropped. `test_non_english_topics_are_not_dropped` pins the consequence: a
note in another language stays searchable, because its words are not in the list.

Dense/embedding backends are untouched: their similarity does not depend on
shared tokens, so filtering the query would only lose information there.

### 29.3 Verification

- `tests/memory/test_query_prep.py` (new, 7 tests): function words dropped,
  content words kept and ordered; an all-function-word query has no search form;
  splitting matches the backend; a contraction remnant is dropped; non-English
  words survive; the search form keeps content words only; empty query.
- `tests/memory/test_sqlite.py` +3 and `tests/memory/test_bm25.py` +3: `the`
  and `is it in the` retrieve nothing; a question sharing only a function word
  retrieves nothing; `which drink do I prefer`, `tea` and `coffee` still retrieve
  the tea note.
- `tests/memory` + `tests/orchestration`: 496 passed, 11 skipped.

Live on the demo home, the two-step `Search the web ... and also compute 48*37`
run that originally reported `memory: {used: true, results: 1}` for the tea note
now reports `"used": false` for both steps - the Python question no longer
matches the tea note - while the tea question itself still retrieves it:

```
which drink do I prefer?  ->  memory: {used: true, results: 1, query: "step"}
                          ->  ANSWER: According to your saved notes, you prefer jasmine tea.
```

The stopword list is a heuristic, like §23.5 and §25.6. The goal is to stop the
class of false retrieval measured above, not to model English.


## 30. Milestone 16 - The server routed the chosen model to a different engine

While re-running §29 live, the demo server answered
`EngineConnectionError: vllm engine at http://localhost:8000 returned HTTP 500`
for a request to `qwen3.5:2b`, and a step later reported
`recovered: true` from it. The server had been started with
`--engine ollama --model qwen3.5:2b`, and Ollama was healthy with that model.

### 30.1 Two engines claimed the same model id

`GET /v1/models` on this machine showed `qwen3.5:2b` advertised by two backends:

| engine | host | advertises `qwen3.5:2b` | health |
|---|---|---|---|
| ollama | `localhost:11434` | yes (1 model) | healthy |
| vllm | `localhost:8000` | yes (26 models) | **unhealthy** (HTTP 500 on chat) |

`serve.py` builds `MultiEngine([(requested_engine, engine)] + discovered)` and
`MultiEngine._refresh_map()` assigned `model_map[model_id] = engine` for every
entry in order. A later engine therefore **overwrote** an earlier owner. The
requested engine is first, so it lost its own model: every `qwen3.5:2b` request
went to the vLLM server that was answering 500. The build itself was healthy -
`vllm: health=False` - so the broken backend was not in the map at startup; it
became an owner on a later refresh, when it had models to list.

Every surface then agreed on a wrong answer: `/v1/info` said
`{"engine": "multi"}`, the X-Ray named `qwen3.5:2b`, and the failure appeared as
a transient "prior failure" that recovery papered over.

### 30.2 First engine keeps ownership, collision is reported

`MultiEngine` now assigns ownership only if no earlier engine claimed the model:

```python
owner_key = key_map.get(model_id)
if owner_key is not None and owner_key != key:
    duplicates.setdefault(model_id, []).append(key)
    self._note_duplicate(model_id, owner_key, key)
    continue
```

This matches how both callers order their list (configured default first in
`discover_engines`, explicitly requested engine first in `serve.py`), so the
user's choice wins. Two additions make it visible rather than merely correct:

- a one-time warning per `(model, winner, loser)`:
  `Model 'qwen3.5:2b' is advertised by more than one engine (ollama and vllm); routing to ollama. Unload or rename it on the other engine if you meant to use that one.`
- `duplicate_models()` exposes the map, and `/v1/info` reports
  `served_by` plus `ambiguous_models` when a MultiEngine is in use.

Ownership is not sticky: if the winning engine stops serving the model, the next
refresh gives it to the other engine (pinned by a test). Only an *ambiguous*
claim is first-wins; a model nobody else has still moves freely.

### 30.3 Verification

- `tests/engine/test_engine_wrappers.py` +5: the first engine keeps the shared
  id and a request reaches it; the collision warns exactly once even across
  repeated refreshes (`list_models()` refreshes on every call); the map is
  exposed; the second engine takes over once the first stops serving the model;
  a real `generate()` call goes to the winner.
- `tests/server/test_routes.py` +2: `/v1/info` reports `served_by` and
  `ambiguous_models`; with no ambiguity the payload shape is unchanged.
- `tests/server` + `tests/engine`: 1,256 passed, 25 skipped.
- Executed proof (`%TEMP%\opencode\probe_multi_ownership.py`) with the **real**
  engines on this machine, not fakes:

```
vllm advertises qwen3.5:2b: True (26 models)
ollama advertises qwen3.5:2b: True
WARNING Model 'qwen3.5:2b' is advertised by more than one engine
        (ollama and vllm); routing to ollama.
owner of 'qwen3.5:2b': ollama
duplicate_models(): {'qwen3.5:2b': ['vllm']}
content: 'ok'      <- a real generate() call, no vLLM HTTP 500
```

The underlying ambiguity remains the operator's: two engines serving one model
id is a configuration smell. What is fixed is that the app no longer silently
sends requests to the engine that was not chosen, and says so when it happens.

### 30.4 Live after the fix

The demo server restarted with `--engine ollama --model qwen3.5:2b` now answers
`GET /v1/info` with:

```
{"model":"qwen3.5:2b","agent":"jarvis","engine":"multi","served_by":"ollama"}
```

That request path had previously returned vLLM's HTTP 500. The route's ambiguity
fields were proven separately with both **real** engines on this machine and the
real app (`%TEMP%\opencode\probe_info_route.py`):

```
ollama has qwen3.5:2b: True
vllm   has qwen3.5:2b: True
duplicate_models(): {'qwen3.5:2b': ['vllm']}
GET /v1/info ->
  served_by: ollama
  ambiguous_models: ['qwen3.5:2b']
```

That this server instance logged no duplicate warning is consistent, not a gap:
vLLM's `health()` was `False` at its startup, so it was not in the map to
collide. It was healthy at an earlier startup, which is exactly how the original
mis-route happened, and why ownership is now first-wins rather than
last-wins.

### 30.5 Full suite

**11,521 passed / 205 skipped / 0 failed** in 201 s (`-n auto`), run with no
source edits in flight. That is +20 over the §26-28 figure: 7 query-preparation
tests, 6 backend retrieval tests, 5 ownership tests and 2 route tests.

## 31. Milestone 17 - The context budget deleted memory and called it a miss

The last three milestones all had the same shape: a setting did its job, and the
result was indistinguishable from a different, more alarming outcome. §27 was a
relevance threshold that emptied the recall. §29 was a stopword-only match that
looked like a real hit. This one is the token budget.

### 31.1 Measured on the real backend first

`%TEMP%\opencode\probe_budget_drops.py`, real `SQLiteMemory` through the Rust
extension, `min_score` left at `0.0` so score filtering could not be confused
with it:

```
case 1: budget=120, 2 matches
  results: 1        total_tokens: 9   dropped_by_score: 0
case 3: only the oversized document matches
  results: 0        total_tokens: 0   dropped_by_score: 0
case 2: facts + a document that only fits alone
  documents kept: 1 facts kept: 2
  facts given up to fit a document: 4
  reported anywhere: 0
```

Three separate problems, one cause. `ContextSelection` carried `results`,
`facts`, `total_tokens` and `dropped_by_score`, so a **capacity** decision had
no field to be reported in.

The worst of the three is case 3. A document that matches is retrieved, does not
fit, and is discarded — and every surface then says the index had no match. That
is a user re-indexing data that was fine, or concluding memory is broken, when
the only thing wrong is a number in their config. Case 2 is quieter but worse in
principle: facts the user wrote are the highest-value thing in memory, and four
of them were evicted to make room for one document with nothing recorded.

### 31.2 Capacity gets its own counts

`ContextSelection` now carries two more:

| Field | Meaning |
|---|---|
| `dropped_by_budget` | Documents retrieved but not placed in the prompt because they did not fit `context_max_tokens` |
| `facts_dropped` | Trusted facts the budget refused, including facts cleared to make room for one oversized document |

They are deliberately separate from `dropped_by_score` because the two have
opposite fixes: a score drop wants a lower `context_min_score`, a budget drop
wants a higher `context_max_tokens`. Collapsing them into one "dropped" number
would tell the user to adjust the wrong knob.

The fact-eviction branch is the subtle one. When the first document does not fit
beside the selected facts but fits the total budget alone, the code clears the
facts and keeps the document — a reasonable preference, since the document is
what the query asked for. Those facts were already counted as *kept*, so they
are added to `facts_dropped` at the moment they are given up, not before.

`_warn_if_budget_emptied` mirrors §27's warning: a budget that removes *every*
retrieved document logs one bounded, per-budget-value warning, because that is
the case that reads as a broken index rather than a small window. A partial trim
is the budget doing its job and stays silent.

### 31.3 The path to the X-Ray

`select_context` is still the only implementation of the rule; the counts travel
the same route §27's did:

```
select_context  ->  ContextSelection.dropped_by_budget / facts_dropped
                ->  StepMemory.dropped_by_budget / facts_dropped
                ->  StepMemory.to_dict()
                ->  routes._memory_provenance()   (positive integers only)
                ->  orchestration.steps[].memory
                ->  XRayFooter "Step N memory budget" row
```

`_memory_provenance` only forwards values `> 0`, so a step whose memory fit
looks exactly as it did before this change.

### 31.4 Verification

Tests (6 new): `tests/memory/test_context.py` for a partial capacity drop, a
budget that removes the only match (count + one warning), and facts evicted for
a document; `tests/orchestration/test_step_memory.py` for the empty-recall and
partial-trim provenance; `tests/server/test_orchestration_response.py` for the
boundary reduction. The three touched files: **100 passed**.

Live, on a demo home with two matching notes and `context_max_tokens = 8`
(`jarvis_memdemo_home4`, `-a jarvis`, port 8897):

```
step 1: {"used": true, "results": 1, "tokens": 6, "query": "step",
         "dropped_by_budget": 1}
```

The second note exists and was refused; before this change the payload said only
`results: 1`. On `jarvis_memdemo_home5` (`context_max_tokens = 3`, nothing fits)
the server logged

```
WARNING openjarvis.tools.storage.context: memory.context_max_tokens=3 removed
all 2 retrieved document(s); raise it or the step sees no memory where a match
existed
```

and the payload read `{"used": false, "query": "turn", "dropped_by_budget": 2}`
— an empty recall that now names its reason instead of looking like a miss.

The model's prose in that run ("there is no tool available to access personal
data") is still the model's own narrative, not a claim about the index; the
X-Ray row is the part that is machine-measured.

### 31.5 Full suite

**11,527 passed / 205 skipped / 0 failed** in 152 s (`-n auto`), run with no
source edits in flight. That is +6 over §30's 11,521, and the six are exactly the
tests added here.

---

## 32. Milestone 18 - A tool that was resolved, then thrown away

Every milestone so far was found by reading code. These two were found by
*using* the product the way a new user would: `jarvis ask --tools calculator
"compute 331 * 7"`, then the SDK equivalent. Both answered in prose.

### 32.1 What the user actually got

Measured first, on the real model (`qwen3.5:2b` through Ollama), not inferred:

```
$ jarvis ask --json --tools calculator "Use the calculator to compute 331 * 7"
{
  "content": "I can help you with that! 331 * 7 is 2317.",
  "turns": 1,
  "tool_results": []
}
```

The answer happened to be right, which is what makes the defect dangerous: the
prose is unverified model output with no receipt, and the harness reports
`tool_results: []` — a silent downgrade from "verified" to "trust me". Two
separate causes were stacked on top of each other.

### 32.2 Cause A — a bad tool name vanished without a word

`SystemBuilder._resolve_tools` looked each requested name up in `ToolRegistry`
and kept the hits:

```python
tools = [ToolRegistry.get(name) for name in names if ToolRegistry.contains(name)]
```

A misspelling, a tool disabled by config, or a name that moved between versions
was simply not in the list. Measured: `["calculator", "calcualtor"]` yielded
`["calculator"]` with no output; `["calcualtor"]` alone yielded `[]`, and the
assistant then ran with no tools at all while the caller believed it had one.

That is the failure mode that matters — not a wrong answer, but a *configuration
error that presents as model incompetence*. The fix logs the ignored names once,
bounded (`+N more`), with the count of tools that do exist, and warns separately
when a whole requested toolset resolves to nothing:

```
WARNING openjarvis.system.builder: Tool(s) requested but not available,
ignored: calcualtor (available: 60)
```

The builder still does not invent a substitute or fail the call. An unknown name
is a typo to report, not a decision to make on the user's behalf.

### 32.3 Cause B — the default agent declares it cannot use tools

Even with a correct name, `jarvis ask` builds its toolkit, passes it to the
agent, and the agent ignores it: `config.agent.default_agent` is `simple`, and
`SimpleAgent.accepts_tools` is `False`. So `--tools` resolved `calculator`,
handed it over, and the turn ran without it — no error, no warning, and a
`tool_results: []` that reads exactly like a model that chose not to call.

There was already a swap for this in `AgentExecutor` (an `OrchestratorAgent`
substitution gated on `supports_managed_tool_fallback`), but it lived only in the
executor path. The CLI and the SDK orchestrator each built their agent directly
and never went near it.

The fix puts the decision where the knowledge is: `BaseAgent` grows

```python
def resolve_tool_execution_class(self) -> tuple[type[BaseAgent], bool]:
    """The class that should run a tool-enabled turn, and whether it changed."""
```

Default is `(type(self), False)`. `SimpleAgent` overrides it to return
`(OrchestratorAgent, True)` when it is handed tools, which is the same opt-in it
already declared via `supports_managed_tool_fallback` — now expressed once and
honoured by all three call sites (`cli/ask.py`, `system/orchestrator.py`, and the
existing executor swap). This is deliberately *not* a guessed class swap chosen
by the caller; an agent that cannot use tools is the only thing that knows what
to do instead, and an agent that says nothing keeps its class.

Both call sites warn when the substitution happens, because the user asked for a
specific agent and got a different one for this turn:

```
WARNING openjarvis.cli.ask: Agent 'simple' does not accept tools; running this
tool-enabled turn through OrchestratorAgent so the 1 requested tool(s) are usable
```

### 32.4 The same command afterwards

```
$ jarvis ask --json --tools calculator "Use the calculator to compute 331 * 7"
WARNING ... Agent 'simple' does not accept tools; running this tool-enabled turn
through OrchestratorAgent so the 1 requested tool(s) are usable
{
  "content": "2317.0",
  "turns": 2,
  "tool_results": [{
    "tool_name": "calculator",
    "content": "2317.0",
    "success": true,
    "verification": {"status": "verified", "verifier": "calculator.recompute",
                     "evidence": {"recomputed_value_matched": true}}
  }]
}
```

And through the SDK, with one good and one misspelled name:

```
SystemBuilder(...).tools(["calculator", "calcualtor"]).ask("17 * 23")
-> WARNING ... ignored: calcualtor (available: 60)
-> WARNING ... Agent 'simple' does not accept tools; ...
-> tool_results: [{'tool_name': 'calculator', 'success': True,
                   'verification': {'status': 'verified',
                                    'verifier': 'calculator.recompute', ...}}]
```

Both names now appear in the output — the one that worked with a receipt, the one
that did not with a reason.

### 32.5 A test-infrastructure defect this exposed

Adding tests for the above turned up an unrelated failure that only appeared in
*combined* runs: `tests/agents/test_executor_error_detail.py` passed alone and
failed after `tests/cli`, downgrading `fatal` and `escalate` to `retryable`.

Cause: `tests/cli/test_serve_single_build.py` and `test_serve_tools.py` re-ran
the wiped `@register` decorators by blanket-reloading **every**
`openjarvis.agents.*` module. That recreates every class object in those modules,
including `openjarvis.agents.errors.FatalError`, while `AgentExecutor`'s
`isinstance` chain still referenced the old one — so every error fell through to
the final `retryable` branch. Fifteen of the reloaded modules contained no
registration at all and never needed reloading.

The fix is a shared helper, `tests/cli/_registry_reload.py::reload_registers`,
that reloads a module **only if its source contains `.register(` or
`register_value(`**. Verified: 22 agents, 60 tools, 5 memory backends still
repopulate, and `FatalError` keeps its identity. A regression test
(`tests/cli/test_registry_reload.py`) pins both halves so the blanket reload
cannot return.

### 32.6 Verification

| Suite | Result |
|---|---|
| `tests/sdk/test_system.py::TestSystemBuilderToolResolution` | 5 new |
| `tests/agents/test_base_agent.py::TestToolExecutionClassResolution` | 4 new |
| `tests/test_query_orchestrator.py::TestToolFallbackRouting` | 4 new |
| `tests/cli/test_ask_agent.py::TestAskToolFallbackRouting` | 3 new |
| `tests/cli/test_registry_reload.py` | 2 new |
| `tests/cli + tests/agents + tests/sdk + tests/test_query_orchestrator.py` | **1,897 passed / 5 skipped / 0 failed** |

### 32.7 Full suite

**11,543 passed / 205 skipped / 2 failed** in 524 s (`-n auto`). The pass count
is +16 over §31's 11,527, and the sixteen are exactly the tests added here.

The two failures were unrelated tests that only fail under parallel load, and
both are test-side timing assumptions rather than product defects:

| Test | Failure | Why, and the fix |
|---|---|---|
| `tests/tools/test_tool_timeout.py::test_repeated_timeouts_use_bounded_workers` | `assert any("capacity is exhausted" ...)` | The stuck tool used `sleep(0.3)`. If submissions were slower than that under 8-way contention, a worker freed a queue slot and the burst never saturated the pool — so no call was refused. Now the tool blocks on a `threading.Event` the test releases in a `finally`, so nothing can finish mid-burst and exhaustion is deterministic. |
| `tests/cli/test_daemon_cmd.py::test_subprocess_registers_actual_python_pid` | `assert ready_file.exists()` | The child gets 15 s to start a fresh interpreter and import the CLI. On a saturated 8-thread host that was not always enough, and the child's log was empty (still importing). Raised to 60 s, and the loop now breaks early if the child exits so a real traceback is shown instead of a timeout. |

Both passed alone; both now pass in the combined run below.

---

## 33. Milestone 19 - The ahead-of-time bug for reasons unknown

Memory is optional by design, and "optional" had been implemented three times
with three different sets of rules.

### 33.1 Three copies, two behaviours

| Call site | Passes `db_path` to | On failure |
|---|---|---|
| `cli/ask.py::_get_memory_backend` | sqlite only | `DEBUG`, silent |
| `sdk.py` | (delegates to the above) | silent |
| `system/builder.py::_resolve_memory` | **every** backend | `WARNING` |
| `cli/ask.py::_get_memory_facts` | — | `DEBUG`, silent |

The first two columns disagree, and that is a real crash: `bm25`'s constructor
takes no arguments, so `memory.default_backend = "bm25"` worked from
`jarvis ask` and raised `TypeError` inside `SystemBuilder`. The SDK inherited
the CLI's copy, so SDK users and CLI users could get different memory
behaviour from the same config.

The third column is the one this project keeps fixing. A backend that is
configured but cannot be opened produced a turn with no memory and *no signal*
— identical, from the outside, to a healthy store that had no matching
document. Every milestone from §27 to §31 has been a variant of that shape.

### 33.2 One implementation, and it speaks

`openjarvis/tools/storage/resolve.py` now owns the policy:

```python
resolve_memory_backend(config, *, purpose="memory context", warn=True)
resolve_memory_facts(config, *, purpose="memory context")
```

Both are called by `cli/ask.py` (and therefore the SDK), and
`SystemBuilder._resolve_memory` delegates instead of keeping a second copy.

The reporting rules, which are the point:

* `db_path` is passed **only** to sqlite. Other backends get no arguments, so a
  configured `bm25`/`dense`/`hybrid` no longer fails with `TypeError`.
* A configured-but-unopenable backend logs **once per distinct failure**, naming
  the backend, the path, the exception type and its message, and says which
  feature lost its store:

  ```
  WARNING openjarvis.tools.storage.resolve: Memory backend 'sqlite' is
  configured but could not be opened, so memory context is disabled for this
  run: RuntimeError: IO error: unable to open database file:
  .../memfail_live/not-a-db (path=.../memfail_live/not-a-db)
  ```

* An unregistered backend name lists what *is* available, because the common
  cause is a typo or a missing optional dependency:

  ```
  Memory backend 'sqlite_typo' is configured but not available, so memory
  context is disabled. Available backends: sqlite, bm25, colbert, dense, hybrid.
  ```

* `memory.enabled = false` is not a failure. It is a deliberate setting, so
  `resolve_memory_facts` returns `[]` silently. An enabled store that cannot be
  *read* is a failure and is reported — those are the user's facts going
  missing from the prompt.
* Deduplication is process-wide and keyed by `(backend, reason)`. `jarvis ask`
  asks three times per command (`--tools` construction, context injection, the
  direct-generation path) and `chat` builds one per session; a warning per call
  would be trained away by the user within a day.
* The backend is still `None` on failure. Memory stays optional — it just stops
  being silently optional, and the turn still runs.

### 33.3 Verification

Seven new tests in `tests/tools/storage/test_resolve.py`: healthy backend
returns a usable empty store; an unopenable one reports once with the path; the
same failure repeated three times logs once; an unknown name lists the
available backends; a non-sqlite backend is constructed without a path
(the `bm25` `TypeError`); `warn=False` stays silent for probing callers; an
empty backend name is reported.

Live, `%TEMP%\opencode\memfail_live` (throwaway `OPENJARVIS_HOME`, sqlite
pointed at a *directory*):

```
$ jarvis ask "Say OK."
WARNING openjarvis.tools.storage.resolve: Memory backend 'sqlite' is configured
but could not be opened, so memory context is disabled for this run: RuntimeError:
IO error: unable to open database file: .../not-a-db (path=.../not-a-db)
OK.
```

One warning, one warning only, and the command still answered. On a healthy
throwaway home (`memok_live`, real `memory.db`) the same command printed no
warning at all.

### 33.4 What this does not change

`context_from_memory = true` with a broken backend now *tells* you memory is
off. It does not fall back to another backend, create a fresh database, or fail
the turn: all three would be decisions made on the user's behalf about their
data. The fix is a signal, in the place where the data was silently absent.

### 33.5 Affected suites

`tests/cli + tests/tools + tests/memory + tests/server + tests/sdk + tests/agents`
→ **3,997 passed / 43 skipped / 0 failed** in 78 s (`-n auto`). The two
load-sensitive failures from §32.7 are gone.

---

## 34. Milestone 20 - "Local transcription is not implemented" was not true

`audio_transcribe` has two providers. One of them said this:

```python
if provider == "local":
    return ToolResult(
        tool_name="audio_transcribe",
        content="Local transcription provider is not yet implemented.",
        success=False,
    )
```

The same repository ships `FasterWhisperBackend`, and voice mode has been
transcribing with it since §1. The assistant told the model — and therefore the
user — that an on-device option did not exist, so the only working path was the
one that uploads the recording to OpenAI.

### 34.1 What "already implemented" means here

This is not a new feature. The work was to stop the tool from lying and to point
it at the existing backend:

```
audio_transcribe(provider="local")
  -> openjarvis.speech._discovery.get_local_speech_backend(config)
  -> FasterWhisperBackend (same model_size / device / compute_type / beam_size
     as config.speech)
  -> TranscriptionResult
```

Reusing `config.speech` matters: model size, device, compute type and beam width
are the same values voice mode uses, so the two paths cannot disagree about what
"local STT" means on this machine. The backend is resolved lazily and cached on
the tool instance — constructing 60 tools at startup must not load a Whisper
model just because the tool exists.

### 34.2 The privacy bug I nearly shipped

`get_speech_backend(config)` honours `config.speech.backend`. Its first line of
docstring could have been `provider="local"`'s implementation, and that would
have been wrong: with `speech.backend = "deepgram"`, a caller explicitly asking
for local transcription would have uploaded the audio to Deepgram. A privacy
request must never be answered with the configured cloud default.

So the resolution is separate, and it fails closed:

* `SpeechBackend.is_local = False` on the base class. A backend that does not
  declare itself local is treated as remote.
* `FasterWhisperBackend.is_local = True` — it is CTranslate2 on this machine.
* `get_local_speech_backend(config)` only considers backends that declare
  `is_local`, and skips unhealthy ones. `config.speech.backend` is used as a
  *preference* only when that entry is itself local.

A future on-device backend that forgets the flag is simply not selected by the
local path; it does not become a silent upload.

### 34.3 Behaviour on failure

| Situation | Result |
|---|---|
| No local backend installed / unhealthy | `success=False`, message says to install faster-whisper or check `speech.backend`, and states the audio was not sent anywhere |
| Backend rejects the container format | `success=False`, names the format and what the backend accepts |
| Backend raises (corrupt model, CUDA) | `success=False`, `Local transcription error: <reason>` |
| Silence | `success=False`, `No speech detected in the audio.` — an empty transcript is not a successful transcription |
| Speech | `success=True`, text plus `provider`, `backend`, `language`, `duration_ms`, `confidence`, `segments` |

The cloud path is untouched: the default provider is still `openai`, so the
data-boundary audit still classifies the tool as cloud-capable. Its warning now
reads "…unless provider='local' is used for on-device transcription", because
the previous wording implied audio always leaves the machine.

### 34.4 Verification

`tests/tools/test_audio_tool.py`: the stale "not yet implemented" assertion is
replaced by five behavioural tests — a fake backend transcribes and its metadata
surfaces; no backend explains itself and confirms the audio stayed local; a
format the backend rejects is refused; silence fails; backend exceptions are
reported with their cause.

`tests/speech/test_local_only_discovery.py` (4 new): the base class is not local
by default; a local request ignores a configured cloud backend; the ordinary
resolver still honours it; an unhealthy local backend is not returned.

Live, end to end through the CLI, on a WAV synthesised by Windows SAPI
(David, en-US, "Please turn on the kitchen lights."):

```
$ jarvis ask --json --tools audio_transcribe "Call the audio_transcribe tool
    with file_path='...tts_sample_en.wav' and provider='local'. Report only the
    transcribed text."
WARNING openjarvis.cli.ask: Agent 'simple' does not accept tools; running this
tool-enabled turn through OrchestratorAgent so the 1 requested tool(s) are usable
WARNING openjarvis.speech.faster_whisper: CTranslate2's device='auto' cannot run
inference (...cublas64_12.dll...); falling back to device='cpu', compute_type='int8'
{
  "content": "The audio file has been transcribed to: \"Please turn on the
               kitchen lights.\"",
  "turns": 2,
  "tool_results": [{
    "tool_name": "audio_transcribe",
    "content": "Please turn on the kitchen lights.",
    "success": true,
    "verification": {"status": "not_verified", "verifier": "", "evidence": {}}
  }]
}
```

The transcription is exact, including the fallback from a broken CUDA runtime to
CPU int8 — the same path §1 fixed for voice mode. `not_verified` is correct and
unchanged: a transcript has no independent read-back to verify against, and the
verifier allowlist is coverage-limited by correctness, not by ambition.

Affected suites: `tests/security/test_data_boundary_audit.py` + `tests/speech`
→ **884 passed / 5 skipped / 0 failed**.

---

## 35. Milestone 21 - A security switch that switched nothing

`security.enforce_tool_confirmation = true` is in the default config, in
`config.toml`'s generated template, and asserted in
`tests/core/test_config.py`. Nothing read it.

### 35.1 What was actually happening

`ToolExecutor` did check `tool.spec.requires_confirmation`, and blocked when no
interactive callback existed. But that is a fixed policy, not a setting: with
`enforce_tool_confirmation = false`, a `shell_exec` or `git_commit` call was
*still* refused in `jarvis ask` (no callback in a piped/CI context), and with
`true` nothing extra was enforced. The knob was decorative — a documented
security toggle that a user could reasonably believe was protecting them, or
that they could reasonably believe they had turned off.

### 35.2 Where it now lands

```
config.security.enforce_tool_confirmation
  -> BaseAgent.__init__  (resolved once when the caller passes nothing)
  -> ToolExecutor(enforce_confirmation=...)
  -> skips the callback prompt when False
```

`ToolExecutor` takes `enforce_confirmation: bool = True`, so every existing
construction keeps the current, safe behaviour by default. `BaseAgent` resolves
the value from config when its caller does not pass it, which is why the eight
agent subclasses (`orchestrator`, `native_react`, `operative`,
`monitor_operative`, `native_openhands`, `deep_research`, `rlm`, …) needed no
constructor change. `cli/ask.py`'s skill pipeline executor passes the configured
value explicitly.

Three deliberate details:

* **Turning it off is not silent.** Running a sensitive tool unasked logs one
  warning per tool per executor:

  ```
  Tool 'guarded' requires confirmation, but confirmation is disabled
  (security.enforce_tool_confirmation = false); running it without asking.
  ```

  An audit trail that cannot tell "the user approved this" from "confirmation
  was off" is the defect being fixed, not a side effect to reintroduce.
* **Config failure fails closed.** If `load_config()` raises, enforcement stays
  on. A security default must not be loosened by a broken config file.
* **`True` is the default in every layer** — constructor default, config
  default, and the `except` branch — so forgetting to pass the flag can never
  mean "no confirmation".

One bug was caught by the existing suite while doing this: my first version
imported `load_config` locally inside `ToolUsingAgent.__init__`, which shadowed
the module-level name for the rest of the function, so `max_turns` silently
stopped reading config. `tests/agents/test_config_defaults.py` failed with
`assert 10 == 15`. The import is now aliased (`_load_cfg`) with a comment saying
why.

### 35.3 Verification

`tests/security/test_enforce_tool_confirmation.py` (8 new): the default still
demands confirmation; disabled enforcement runs the tool with no callback; the
skip is logged exactly once across three calls; a callback is not consulted when
enforcement is off; explicitly-enabled enforcement still denies; `BaseAgent`
takes the value from config and the executor's *decision* follows it; the
default is enforcing; a broken config keeps enforcement on.

Live, two throwaway `OPENJARVIS_HOME`s differing only in the setting, with a
real `NativeReActAgent` and a real `ToolExecutor`:

```
--- confirm_on  → config_enforce: True,  executor_enforce: True,
                  success: False, "requires confirmation but no confirmation
                  callback is available."
--- confirm_off → config_enforce: False, executor_enforce: False,
                  success: True,  "ran anyway"
                  + warning: "...confirmation is disabled ...; running it
                    without asking."
```

Affected suites: `tests/security + tests/tools + tests/agents + tests/cli`
→ **3,919 passed / 80 skipped / 0 failed** (after the shadowing fix).

---

## 36. Milestone 22 - Two code executors that never asked

`shell_exec` declared `requires_confirmation=True`. `git_commit` did.
`agent_kill` did. `code_interpreter` and `docker_shell_exec` — the two tools
that run arbitrary code — did not:

```python
# tools/code_interpreter.py, spec()
category="code",               # no requires_confirmation -> False

# tools/docker_shell_exec.py, spec()
requires_confirmation=False,
```

So `jarvis chat`, whose default `tools.enabled` is
`["code_interpreter", "web_search", "file_read", "shell_exec"]`, would run
model-written Python without asking, while refusing to run a shell command
without asking. The stricter tool was the one that merely runs a command.

### 36.1 What was actually verified about Windows containment

P2-3 also says the POSIX rlimits do not exist on Windows. That is true, and the
temptation is to bolt on a Windows equivalent that looks convincing. Measured
before writing any:

| Claim to test | Measurement | Verdict |
|---|---|---|
| A Job Object caps child memory | `JOB_OBJECT_LIMIT_PROCESS_MEMORY` + `JOB_OBJECT_LIMIT_JOB_MEMORY` = 256 MB, child started `CREATE_SUSPENDED`, assigned, resumed: **2,000 MB allocated**, exit 0 | Not enforced on this host |
| `psapi.GetProcessMemoryInfo` tracks the child | `sys.executable` is the venv launcher: launcher pid 28,128, real interpreter 16,324. The counters describe the launcher (2 MB private while the child held 400 MB) | Wrong process |
| The wall-clock timeout kills the interpreter | Killed the launcher pid; the real child was gone 0.4 s later. The venv launcher puts its child in a job object, so the kill propagates | Real |

So a poll-based memory cap would have been a claim, not a bound — the same
thing this codebase keeps deleting. Instead the module docstring now states the
platform difference explicitly, and the first Windows execution logs it once:

```
WARNING openjarvis.tools.code_interpreter: code_interpreter applies no OS
resource limits on nt: RLIMIT_CPU, RLIMIT_AS and RLIMIT_FSIZE are POSIX-only.
The AST filter, isolated interpreter and 30s wall-clock timeout still apply,
but a memory-hungry program can consume this machine until then. Use
code_interpreter_docker for untrusted code.
```

That last sentence is not a shrug: `code_interpreter_docker` starts a fresh
container per call with `mem_limit`, `cpu_count`, `pids_limit` and
`network_disabled=True`. It is the real containment on Windows, and it is why
it was left without a confirmation prompt — there is nothing on this machine to
approve.

### 36.2 Confirmation for `docker_shell_exec`, without breaking the benchmark

`docker_shell_exec` has exactly one working context: a container bound by
`set_active_container()`, which only the TerminalBench v2.1 environment does.
With no container it returns an error and runs nothing. An unconditional
`requires_confirmation=True` would therefore have been theatre in a user
session and a hard blocker in the unattended benchmark that the tool exists
for, since the eval agent has no confirmation callback.

The rule is therefore one line and one meaning:

```python
requires_confirmation=get_active_container() is None
```

Binding a disposable container *is* the harness's explicit statement that the
run is unattended and sandboxed; every other situation asks. The test suite
pins both directions, and a third test proves confirmation is not the only
guard: with enforcement disabled there is still no container, so nothing runs.

### 36.3 Behaviour now

| Surface | `code_interpreter` | `docker_shell_exec` |
|---|---|---|
| `jarvis chat` / `jarvis ask --tools` | prompts; `n` and EOF deny | no container → refuses |
| SDK / `SystemBuilder` (no callback) | blocked with `requires confirmation` | blocked unless a container is bound |
| `security.enforce_tool_confirmation = false` | runs, one warning per tool | runs if a container is bound |
| TerminalBench eval | not used | runs unattended inside the task container |
| MCP server | blocked, exactly like `shell_exec` already was | same |

The MCP and scheduled-task surfaces are worth naming: they have no callback, so
sensitive tools were already unavailable there. `code_interpreter` now joins
them rather than being the exception. An operator who wants code execution in an
unattended surface sets `security.enforce_tool_confirmation = false` knowingly,
and the executor logs a warning naming the tool each time it bypasses the
prompt.

### 36.4 Verification

`tests/tools/test_code_exec_confirmation.py` (9): the spec declares
confirmation; no callback blocks and the code's output is absent; approval runs
it; refusal denies it and shows the prompt; the Windows/no-rlimit warning
appears exactly once and only where it is true; `docker_shell_exec` requires
confirmation without a container and not with one bound; enforcement being off
does not create a container.

Live, through the CLI, on a throwaway `OPENJARVIS_HOME`:

```
$ echo y | jarvis ask --tools code_interpreter \
      "Use the code_interpreter tool to compute 331 * 7 ..."
WARNING ... code_interpreter applies no OS resource limits on nt ...
Allow execution of tool 'code_interpreter' with args
  {'code': 'result = 331 * 7\nprint(result)'}? [y/N]: The result of
  $331 \times 7$ is **2317**.
Tool outcomes: code_interpreter: execution succeeded; verification not_verified

$ echo n | jarvis ask --tools code_interpreter ...
Allow execution of tool 'code_interpreter' ... [y/N]: Allow execution ...
  [y/N]: I'm sorry, but I'm unable to execute code in this environment.
Tool outcomes: code_interpreter: execution failed (x2)
```

Approval ran the snippet and the model reported the printed value; refusal
blocked it, the model said so instead of pretending, and the audit line called
it a failure.

---

## 37. Milestone 23 - A sandbox claim that was only a flag

`subprocess_sandbox` had already been fixed for Windows (`CREATE_NEW_PROCESS_GROUP`
instead of `preexec_fn=os.setsid`), but two of its promises were untested:

| Promise | What was actually true |
|---|---|
| "Timeout enforcement with process tree kill" | `timed_out` and `killed` are set by the same code that claims the kill. Nothing checked the OS. |
| "Output truncation" | `proc.communicate()` read the **entire** stream into memory, then sliced it. The cap bounded the return value, not the allocation. |

Measured before changing anything:

* A script that spawns a grandchild, run with `timeout=3` → parent and grandchild
  both gone afterwards. So the kill was real; the test suite just could not say so.
* A script printing 200 MB with `max_output_bytes=1024` → **400 MB peak Python
  heap**, 1 KB returned. Exactly the shape of a bound that is not one.

The fix mirrors `shell_exec`: stdout/stderr go to `tempfile.TemporaryFile()` and
are read through `_read_limited()`, which reads `limit + 1` bytes, decodes, and
reports truncation in a new `SandboxResult.output_truncated`. Pipes were also the
wrong primitive on Windows: a grandchild inheriting the write handle makes the
read wait for EOF that never arrives.

`tests/security/test_subprocess_sandbox.py` now has 15 tests, three of which are
the ones that would have caught the old behaviour:

```python
# 200 MB stream, 1 KB cap -> returned 1024 bytes, peak < 20 MB
# truncation is reported instead of silent
# the timeout kills the process *and its grandchild*, polled through psutil
```

`killed=True` is still set by this module; the difference is that a test now
asks the operating system whether the process is gone. That is the only way to
distinguish a kill from a flag.

The module still has **no production caller**. That is deliberate and now stated
in its docstring: it is a primitive, and policy (which commands, and whether the
user approved them) belongs to `shell_exec`, `code_interpreter` and friends.

---

## 38. Milestone 24 - Sessions that forgot the conversation and never cleaned up

Two defects in `sessions/session.py`, both invisible without looking at data
rather than at flags.

### 38.1 Consolidation kept 20% of what it deleted

`consolidate()` split the history in half, then built the summary from
`old_messages[:10]` with each content cut to 100 characters — and then deleted
**all** of the old half.

With the default `consolidation_threshold = 100`, that is 50 discarded messages
represented by at most 10 × 100 = 1,000 characters. Messages 11-50 of the old
half disappeared with no marker. Worse, the summary was itself a message: on the
next consolidation it was truncated to 100 characters like any other, so even the
small trace was destroyed the second time round.

The replacement (`_render_summary`) is extractive and loss-reporting:

```python
_SUMMARY_ENTRY_CHARS = 200    # one huge message cannot starve the rest
_SUMMARY_TOTAL_CHARS = 10_000 # default old half (50) fits; larger is capped
```

* one line per discarded message, in order;
* an earlier summary is folded in at its original position (header stripped), not
  nested and truncated;
* if the total budget is exceeded, the **oldest** lines are dropped — the lines
  nearest the retained recent half are the useful ones — and the header says
  `(N earlier line(s) omitted for space)`.

Measured on the shipped class, 150 messages, default threshold, two
consolidations: 52 rows remained (50 verbatim + 2 summary rows) and **every one
of message ids 0-149 was still present** either verbatim or as an exact
`[role] mN` line. The old code retained roughly ten.

### 38.2 `decay()` had no caller

`get_or_create()` noticed an expired session and created a new one, leaving the
old row and all its messages behind. `decay()` existed but was called only from
tests, so `~/.openjarvis/sessions.db` could only grow.

Two changes, at two different levels:

1. `get_or_create()` now calls `maybe_decay()` before looking up the session.
   That method runs `decay()` at most once per hour per store
   (`_DECAY_INTERVAL_SECONDS`), so a busy channel does not issue a `DELETE` scan
   per message, but idle rows are still reclaimed.
2. When the lookup finds the session it is about to replace, it deletes that row
   immediately (`_delete_session`) instead of waiting up to an hour — the one
   session we know is dead should not linger.

`decay(max_age_hours=0)` also now means zero, not "use the default": the old
`max_age_hours or self._max_age_hours` treated an explicit `0` as unset.

Live probe on a throwaway home:

```
sessions before get_or_create : 1     (one session, last_activity 48 h old)
stale session rows after      : 0
stale message rows after      : 0
```

### 38.3 The channel bridge's `expire_sessions` was dead too

`server/session_store.py` is a *different* store for webhook channels
(`sms`, `slack`, WhatsApp). It keeps history as a JSON array per
`(sender, channel)` row, capped at 20 turns, and defines `expire_sessions()` to
clear histories idle for a day. Nothing called it: `rg expire_sessions` found
one test and no production site. An install that had ever heard from a thousand
senders kept a thousand histories forever.

Same treatment as `decay`: `get_or_create()` — the first line of every inbound
message — calls `maybe_expire()`, which sweeps at most hourly per instance. A
freshly started store sweeps on its first message, which is the important case
(server restart, then the next `sms` arrives).

One deliberate distinction: the *row* survives. `preferred_notification_channel`
is a durable choice about where to reach the person; `conversation_history` and
`pending_response` are what goes stale. Clearing all three would silently
unsubscribe people. The live probe confirms the split:

```
before restart: history entries = 5     notified via = slack
after restart : history entries = 0     notified via = slack
```

`cli/serve.py` now passes `config.sessions.max_age_hours` into this store instead
of letting it keep its own hardcoded 24.

### 38.4 The scheduler executor honoured a different setting

While wiring the second `ToolExecutor` construction site, one more instance of
the P2-5 dead-config defect surfaced: `cli/serve.py` builds a scheduler executor
without `enforce_confirmation`, so `security.enforce_tool_confirmation = false`
changed what chat did but not what scheduled work did. It now passes the same
value as `SystemBuilder._make_tool_executor`.

### 38.5 Verification

`tests/sessions` + `tests/server/test_session_store.py` → **47 passed** (16 new).
The new cases cover: every discarded message gets a line; a second consolidation
keeps the first summary; a 5,000-character message is capped per entry without
dropping its neighbours; dropped lines are counted; `get_or_create` sweeps a
48-hour-old session; replacing an expired session deletes the old row; the sweep
is throttled and forceable; and on the channel store, idle history is swept while
the notification preference survives.

---

## 39. Milestone 25 - A builder that built no tools and never listened

P2-10 said `system/builder.py` "builds no tools and never wires channels". Both
halves were real, and both were invisible from a code read because the code that
does exist looks complete.

### 39.1 The measured starting point

Building a system the way an SDK user does, with a stock `JarvisConfig()`:

```
tools.enabled        :
agent.tools          :
system.tools         : []
system.tool_executor : NoneType
system.channel       : NoneType
```

A reasoning assistant with no calculator, no file reader, and no tools at all.
Meanwhile `jarvis init`'s own generated template writes
`enabled = ["code_interpreter", "web_search", "file_read", "shell_exec"]`. So the
documented entry point produced a strictly less capable assistant than the
wizard's config file, and nothing said so.

The cause was one line: `raw = config.tools.enabled or config.agent.tools`, then
`tool_names = []` when empty. Both `enabled = []` and "the key was never written"
parse to `""`, and the old code treated those two opposite meanings identically.

### 39.2 Distinguishing "nobody said" from "none"

`load_config` now records whether the loaded file ever named a tool list:

```python
cfg.__dict__["_tools_explicitly_configured"] = bool(
    (isinstance(_tools_data, dict) and "enabled" in _tools_data)
    or (isinstance(_agent_data, dict) and "tools" in _agent_data)
)
```

Only the presence of the key matters, not its value, so `enabled = []` stays a
decision. `SystemBuilder._resolve_tools` then applies `DEFAULT_TOOL_NAMES`
(`calculator`, `think`, `file_read`, `web_search`) **only** when the user never
expressed an opinion, and logs it once at INFO. The set deliberately excludes
`code_interpreter` and `shell_exec`: both now require confirmation, and an SDK
process has no keyboard, so including them would hand the model two tools that
can only ever answer "requires confirmation". A test pins that property
(`test_the_defaults_never_need_a_confirmation_prompt`).

`jarvis serve`'s `_resolve_allowed_tools` had the same inversion — `enabled = []`
returned its defaults — and is fixed the same way. Its default set stays
narrower (`think`, `calculator`, `web_search`) because it exposes tools over
HTTP; widening a network-facing surface is a security decision, so the two sets
are documented as intentionally different rather than merged.

### 39.3 The channel existed and nothing listened

`_resolve_channel()` has always produced a bound channel instance, and
`build()` put it on the system. Nothing called `wire_channel`. Only
`jarvis serve` did, and it did so by constructing a second channel of the same
type (`serve.py:520` then `:791`). A library user who set
`[channel] enabled = true` got an object with credentials and zero
`on_message` handlers: messages arrived nowhere.

`build()` now ends with `_wire_resolved_channel()`, and the distinction is made
explicit with a fluent switch:

* **wiring** is local bookkeeping (register the handler) and always happens;
* **connecting** opens a network socket and is opt-in via
  `SystemBuilder().connect_channels()` — a library call must not silently start
  listening to the outside world.

Both steps are failure-isolated with a named warning, because a channel that
cannot open its socket must not take the assistant down with it.

### 39.4 Verification

`tests/sdk/test_builder_tools_and_channels.py` → **16 passed**. Notably:

* default tools appear for a silent config, and none require confirmation;
* `enabled = []` yields zero tools and no executor (both the builder and serve);
* the config file's presence-of-key provenance is recorded correctly, including
  the `[agent] tools = [...]` fallback;
* `build()` registers exactly one handler on a channel and does **not** connect;
* `connect_channels()` connects;
* a handler delivered to that channel routes through `ask` and the reply comes
  back through `send`;
* a channel that refuses the handler, and one that cannot connect, both leave a
  working system plus a named warning.

Live, end-to-end, with a real builder, a fake engine and the in-memory `webchat`
channel:

```
tools                : ['calculator', 'file_read', 'think', 'web_search']
channel type         : WebChatChannel
channel status       : ChannelStatus.CONNECTED
handlers registered  : 1
outbound replies     : ['reply from agent']
explicit [] tools    : []
from file: explicit  : True
```

That run also surfaced one honesty issue worth naming: the default agent is
`simple`, which does not accept tools, so a tool-enabled turn is routed through
`OrchestratorAgent` with a warning. That substitution is correct and pre-existing
— but it means the defaults plus the default agent produce a logged fallback on
the first tool turn rather than a silent one.

## 40. Milestone 26 - A silence detector that could not explain itself

P2-9 asked for "no wake word / real VAD" and for the duplicated silence logic to
be consolidated. The second half was a real defect with visible consequences.
The first half cannot be satisfied honestly on this host, and this milestone
says so in the code rather than shipping a bluffer's version of it.

### 40.1 The same decision, written twice, and already drifting

Push-to-talk (`speech/voice_io.py`) and the wake-command capture
(`_voice_pipeline.GuardedMicrophoneCapture`) each owned a copy of the state
machine: *has speech started, how long has it been quiet, when do we give up*.
They had already drifted apart:

| Behaviour | `voice_io` | `GuardedMicrophoneCapture` |
|---|---|---|
| RMS helper | `voice_io._rms` | imported `_rms` (one copy) |
| Odd trailing byte | truncated, recording continues | n/a |
| Detector scale | raw int16 units | raw int16 units |
| Wake detector scale | — | `_wake_word._rms_int16`, **normalized 0..1** |
| Threshold | 500 hard-coded | 500 hard-coded |
| Onset | 1 loud frame | 1 loud frame |
| Reason a capture ended | not recorded | not recorded |

The arithmetic existed twice more: `_wake_word` had its own decoder and a
private `_INT16_SCALE = 32768.0`. Two decoders disagreed about the same input —
`voice_io` silently dropped a stray byte, `_wake_word`'s `array("h").frombytes`
raised `ValueError: bytes length not a multiple of item size` on it.

None of this was observable. A capture that heard nothing returned a perfectly
valid silent WAV, STT returned an empty transcript, and the user got
`Nothing heard`. There was nothing to act on: no measured level, no threshold,
no direction.

### 40.2 One module, and an honest name for what it does

`speech/_silence.py` now holds the single implementation:

* `iter_int16` / `rms_int16` / `normalized_rms` — one decoder, one RMS, and
  `INT16_SCALE` in one place. A trailing odd byte is ignored rather than fatal.
* `SilenceTracker` — the start/stop policy (`process(frame) -> StopDecision`),
  with `onset_frames`, `trailing_silence_seconds`, `startup_silence_seconds`
  and `max_seconds` all explicit.
* `StopDecision` — *why* the capture ended: `speech-then-silence`,
  `startup-timeout`, or `max-duration`.
* `CaptureReport` — the measurements: frames, chunk duration, ambient RMS,
  peak RMS, threshold, reason.

`voice_io._rms` is now a **reference** to the shared function, not a copy
(`assert voice_io._rms is rms_int16` in the suite), and
`_wake_word._rms_int16` / `_iter_int16` / `_INT16_SCALE` delegate the same way.

The module docstring says plainly what this is not: **an energy gate, not a
model VAD**. There is no spectral model, no speaker model, no noise
classification. `webrtcvad` and `silero_vad` are not installed on this host and
nothing here pretends they are. A sustained background at the same level as a
voice is indistinguishable from that voice — which is why the next two
subsections exist instead of a marketing claim.

### 40.3 Two things an energy gate can honestly improve

**Onset hysteresis.** `onset_frames` requires N consecutive loud frames before
speech is confirmed. The wake-command capture defaults to 2, because a wake-word
click routinely leaves one transient frame behind; with the old rule that single
frame armed a recording that then waited out the whole ceiling. Push-to-talk
keeps 1: the user pressed Enter deliberately, so the first loud frame is
already the intended start.

**One knob.** `speech.silence_threshold` (default `500`, raw int16 RMS, about
-36 dBFS) is read by both `jarvis chat`'s push-to-talk and `jarvis wake`'s
capture. The wake path used to hard-code 500 and the chat path read nothing at
all. A high-gain microphone whose idle level sits at 700 RMS can now be
corrected in `config.toml` without a code change.

### 40.4 A diagnosis instead of `Nothing heard`

`CaptureReport.diagnosis()` returns a sentence built from what was measured, or
`""` when nothing looks wrong. Three shapes:

* never confirmed speech, quiet input → *"No speech above the 500 RMS threshold
  was heard in 4.9s (ambient about 25 RMS). If you did speak, lower
  speech.silence_threshold (for example 50)."*
* never confirmed speech, ambient close to the threshold → *"Your microphone
  idles at about 430 RMS, close to the 500 speech threshold, so speech could not
  be separated from the background. Set speech.silence_threshold above 430 (for
  example 750)."*
* speech confirmed and never ended → *"The recording ran to its 30.0s ceiling
  because the input never dropped below the 500 RMS threshold. If you were not
  speaking the whole time, the input level is too high: set
  speech.silence_threshold above the background (try 750)."*

A fourth shape matters for honesty: a capture whose `max_seconds` is shorter
than its `startup_silence_seconds` ends at the ceiling without ever confirming
speech. That used to fall through every branch and return `""` — an empty
transcript with no reason, which is exactly the failure this milestone exists to
remove. The "never confirmed speech" branch now covers both stop reasons
(`startup-timeout` and `max-duration`), and a test pins it.

`record_voice` prints it in yellow before the empty transcript, and
`GuardedMicrophoneCapture` logs it once at WARNING and keeps the report on
`last_report` for callers that want to inspect it.

### 40.5 Verification

`tests/speech tests/cli/test_chat_cmd.py` → **750 passed / 1 skipped**. That
includes ~28 new tests in `tests/speech/test_silence.py` (decoder edge cases,
tracker decisions for each stop reason, onset 1 vs 2, invalid configuration,
the real recorder against a scripted device, and both capture paths) plus two
new CLI tests (the configured threshold reaching the recorder, and the
no-speech diagnosis being printed).

Live, with a **real recorded clip** — SAPI *"Please turn on the kitchen
lights."*, 2.6 s, converted to 16 kHz mono — fed through the shipped tracker at
the shipped default threshold, with synthetic room tone before and after:

```
speech clip: 2.60s at 16000 Hz
speech RMS : 2797 (normalized 0.085)
quiet room     ambient=  30  speech detected=True  onset_frame=20  stop=speech-then-silence  after=4.29s  peak=7783
typical room   ambient= 120  speech detected=True  onset_frame=20  stop=speech-then-silence  after=4.29s  peak=7783
office noise   ambient= 300  speech detected=True  onset_frame=20  stop=speech-then-silence  after=4.29s  peak=7783
```

Same clip through the shipped `record_until_silence_detailed` with a fake
device, three rooms:

```
normal room : speech=True  reason=speech-then-silence  frames_read=59  wav_bytes=120876
              diagnosis=''
loud room   : speech=True  reason=max-duration  frames_read=4
              diagnosis='The recording ran to its 0.3s ceiling because the input never dropped below the 500 RMS threshold. If you were not speaking the whole time, the input level is too high: set speech.silence_threshold above the background (try 750).'
silent room : speech=False reason=startup-timeout frames_read=4
              diagnosis='No speech above the 500 RMS threshold was heard in 0.3s (ambient about 25 RMS). If you did speak, lower speech.silence_threshold (for example 50).'
quiet+ceiling: speech=False reason=max-duration frames_read=3
              diagnosis='No speech above the 500 RMS threshold was heard in 0.2s (ambient about 25 RMS). If you did speak, lower speech.silence_threshold (for example 50).'
```

`voice_io._rms is rms_int16` → `True`; `VoiceSession(cfg).get_silence_threshold()`
with a configured 900 → `900`.

What this does **not** prove: a real human voice through a real microphone,
waking the assistant, being transcribed, and answered aloud. That needs a
person at the machine (`jarvis wake assist`). The probe proves the gate measures
and explains real audio correctly; it cannot prove the device or the room.

### 40.6 Suite status after this milestone

`tests/speech tests/cli tests/server tests/sessions tests/agents
tests/integration tests/operators tests/evals tests/core tests/security
tests/tools` (`-n auto`) → **6,417 passed / 94 skipped / 0 failed in 132 s**.
`tests/channels tests/sdk tests/mcp tests/skills` are not in that group and are
re-run with the channel work in §41.

## 41. Milestone 27 - "Connected" meant nothing was being received

P2-1 named two files, `discord_channel.py:91` and `slack.py:70-83`, for
reporting `CONNECTED` with a fake token and a missing SDK. Reading the whole
channel package showed it was wider than two files: 22 of the 30-odd adapters
returned `CONNECTED` from `connect()` while holding no inbound path at all, and
ten of them raised `ImportError` out of `connect()` instead of reporting
anything.

### 41.1 What the word was being asked to carry

`ChannelStatus.CONNECTED` was doing three unrelated jobs:

* "the credentials are present" — true for a webhook URL;
* "the library imported" — true for an adapter whose listener thread had not
  started;
* "an inbound socket is live" — the only reading a user would take from a
  status command.

The first two were reported as the third. `jarvis channel status` therefore
said `connected` for a Discord adapter with no `discord.py` installed, for a
Slack adapter with no Socket Mode app token, and for every outbound-only
adapter in the package. In each case every incoming message was dropped with no
error anywhere.

### 41.2 Three states, each with a reason

`ChannelStatus.SEND_ONLY` is new, and the meanings are now pinned:

| State | Means |
|---|---|
| `CONNECTED` | an inbound path is live; messages arrive |
| `SEND_ONLY` | outbound `send()` works, nothing receives |
| `DISCONNECTED` | no connection is open in this process |
| `ERROR` | the channel cannot work; the reason says why |

`BaseChannel` gained `_status_reason` and a `status_reason()` accessor
(non-abstract, so existing adapters stay valid). Every degraded path now sets a
sentence, and `jarvis channel status` prints it.

The listener adapters also had an ordering bug: Discord, Slack and Telegram set
`CONNECTED` *after* `thread.start()`, so a listener that failed on its first
call could be overwritten by a success claim. All three now publish `CONNECTED`
before starting the thread, letting an early failure win. Their loop-level
`except` blocks only repaint `ERROR` when the stop event is **not** set — a
deliberate `disconnect()` unwinds through the same handler and must not become
an error.

Email is the interesting one. It can send over SMTP with no inbox at all, so
SMTP-only is `SEND_ONLY`. With an IMAP host configured, a started thread still
proves nothing: credentials can be rejected. `_imap_healthy` is set only after
`imap.login()` succeeds, and a poll failure before that first success reports
`SEND_ONLY` with *"the IMAP login has not succeeded yet"* instead of claiming
an inbox it has never read.

### 41.3 The adapters that could not report at all

Ten adapters — zulip, xmpp, viber, twitch, mastodon, line, rocketchat, reddit,
nostr, messenger — did this:

```python
try:
    import zulip
except ImportError:
    raise ImportError("zulip not installed. Install with: uv sync --extra channel-zulip")
```

`connect()` raising is a contract violation (`BaseChannel.connect` must report
through `status()`), and it made `jarvis channel status` die with a traceback
on any host missing an optional extra. They now set `ERROR` with the install
hint in the reason, and keep the import guard's message so the fix is still
named. A test asserts `connect()` never raises for any channel in the registry.

### 41.4 What the user sees

`jarvis channel status` now prints the reason and, for `SEND_ONLY`, one line
saying replies can be sent but nothing is received. It also explains
`disconnected`: a fresh adapter has never connected, which is not the same as
"the bot is offline".

A new `--probe` flag connects, reports, then disconnects. It is opt-in because
the degraded states are only knowable **after** `connect()` has inspected the
host, and connecting opens a socket — a plain status check must not do that.
`--probe` never tracebacks: a raising `connect()` is printed as
`Probe failed: <reason>` with exit 0.

`ChannelBridge.status()` aggregates honestly: any `CONNECTED` wins; otherwise
any `SEND_ONLY`; otherwise `ERROR` only when every channel is an error. Before
this, a bridge holding only outbound adapters reported `DISCONNECTED`, which is
just as wrong in the other direction.

### 41.5 Verification

`tests/channels` → **869 passed / 2 skipped**. Adding the CLI, bridge and
route suites → **880 passed / 2 skipped**. New and rewritten tests:

* `test_stubs.py` — the five state values, and that `CONNECTED` and `SEND_ONLY`
  are distinguishable.
* `test_discord_channel.py` — missing `discord.py` is `SEND_ONLY` with no
  listener thread; `CONNECTED` is visible from inside the started thread; a
  gateway login failure lands on `ERROR` with a reason.
* `test_slack_messaging.py` — rewritten around a `_fake_slack_sdk()` helper,
  because patching only `_socket_mode_loop` left the SDK import failing and the
  test was passing for the wrong reason. Covers bot+app token (`CONNECTED`),
  bot token only (`SEND_ONLY`, reason names `app_token`), no SDK (`SEND_ONLY`)
  and no token (`ERROR`).
* `test_email_channel.py` — SMTP-only is `SEND_ONLY`; with an IMAP host a
  thread is started and the status is `CONNECTED`.
* `test_channels_phase21.py` — the `ImportError`-raising class became
  "reports a missing library": the install hint must survive in the reason.
* `test_channel_contract.py` — the allowed-state set includes `SEND_ONLY`, plus
  a new test that `connect()` never raises for **every** registered channel.
* `test_channel_bridge.py` — `SEND_ONLY` when nothing receives, and a
  `CONNECTED` channel outranking a send-only one.
* `test_channel_cmd.py` — the reason line for `send_only` and `error`, the
  `disconnected` explanation, `--probe` reporting what connecting found, and
  `--probe` surviving a raising `connect()`.

Live, through the real console script on this host (where `discord` and
`slack_sdk` are **not** installed — the exact case the old code called
connected):

```
discord (no discord.py)    send_only  discord.py is not installed, so replies can be sent but incoming messages are not received
slack (no slack-sdk)       send_only  slack-sdk is not installed, so replies can be sent but incoming messages are not received
webhook (outbound only)    send_only  this adapter is outbound only; incoming messages are not received
email (SMTP only)          send_only  no IMAP host is configured, so mail can be sent but incoming mail is not received
zulip (no zulip lib)       error      the client library is not installed; install the 'channel-zulip' extra
discord (no token)         error      no Discord bot token configured
```

and the CLI itself, in throwaway `OPENJARVIS_HOME`s:

```
$ jarvis channel status --channel-type discord --probe
Status: send_only
Reason: discord.py is not installed, so replies can be sent but incoming messages are not received
Replies can be sent; no incoming messages are received.

$ jarvis channel status          # configured outbound-only webhook, no probe
Status: disconnected
No connection is open in this process. `jarvis serve` connects the configured
channel when it starts, or `jarvis channel status --probe` checks it now.

$ jarvis channel status --probe   # same home
Status: send_only
Reason: this adapter is outbound only; incoming messages are not received
```

What this does **not** prove: a real inbound message arriving from Discord,
Slack or Telegram. That needs credentials and a live service. The probe proves
the status vocabulary and the reporting path; it cannot prove the gateway.

### 41.6 A note on how the bulk edit was applied

Repointing 22 adapters was done with small rewrite scripts. One of them used a
`raise ImportError(...)` pattern whose repetition was not anchored tightly
enough; it consumed the rest of `connect()` **and the methods after it** in six
files. The damage was caught immediately (`compile()` on every source file),
those six files were restored from `git show HEAD:` and the change re-applied
with an anchored pattern plus a line-count guard that fails if a file shrinks
more than the edit removes. Every channel file compiles; `tests/channels`
confirms the method bodies are intact. The lesson is in the repo's own history
now: anchor a regex to the exact block, and assert the file did not shrink.

### 41.7 Suite status after this milestone

`tests/channels tests/sdk tests/mcp tests/skills tests/cli tests/server
tests/sessions tests/agents tests/integration tests/operators tests/evals
tests/core tests/security tests/tools tests/speech` (`-n auto`) →
**7,906 passed / 98 skipped / 0 failed in 110 s**. That supersedes the 6,417
group in §40.6: it now also includes `tests/channels`, `tests/sdk`,
`tests/mcp` and `tests/skills`.

The **whole suite** (`tests`, `-n auto`) at this point: **11,678 passed /
205 skipped / 0 failed in 139 s**, up from the 11,527 recorded in the registry
before this session's P2 work. Nothing regressed; the added tests are the ones
written for §33–§41.

## 42. Milestone 28 - A bridge that could not build itself

P2-2 listed three things for the WhatsApp Baileys adapter: use `npm.cmd` on
Windows, catch `OSError`, and add a CI compile step. The first two were
symptoms; the real defect was that **the adapter could not produce its own
bridge on a machine that had never built it**.

### 42.1 The Windows `npm` call that never started

`subprocess.run(["npm", "install", "--production"])` raises
`FileNotFoundError` on Windows even when Node.js is installed:
`CreateProcess` resolves `.exe`, not the `npm.cmd` shim. Measured here:

```
subprocess.run('npm')      -> FileNotFoundError: [WinError 2] The system cannot find the file specified
subprocess.run('npm.cmd')  -> exit 0  version 11.20.0
```

The old code caught `FileNotFoundError` and reported

> npm was not found on PATH, so the WhatsApp bridge dependencies cannot be
> installed. Install Node.js 22+ …

on a host where `node` and `npm.cmd` were both present. The instruction was
false and the channel could never start.

`_npm_executable()` now resolves the binary first (`npm.cmd` then `npm` on
Windows, `npm` elsewhere) and returns the absolute path, so the subprocess
genuinely starts. A missing npm is still reported — truthfully, because the
lookup already failed.

### 42.2 Only `RuntimeError` was caught

`_ensure_bridge()` documented `RuntimeError` and `connect()` caught exactly
that, but `shutil.copytree` raises `OSError` (permissions, a file where a
directory belongs, a full disk) and `Popen` raises `OSError` for a missing or
unusable executable. Both escaped `connect()` as tracebacks. `connect()` now
catches `(RuntimeError, OSError)` and distinguishes them in the reason:

* setup failure → *"the WhatsApp bridge files could not be prepared in
  &lt;dir&gt;: &lt;OS error&gt;"*
* start failure → *"the Node.js bridge could not be started: &lt;error&gt;"*

Live, with a file where the `src` directory belongs:

```
connect() returned; status=error
reason: the WhatsApp bridge files could not be prepared in C:\...\locked:
[WinError 267] The directory name is invalid: 'C:\...\locked\src'
```

No traceback, and the path a user must fix is in the message.

### 42.3 The bundle could not compile itself, by construction

`dist/` is gitignored (`.gitignore:7`), so a fresh checkout — and the wheel
built from it, which force-includes the bridge directory — ships
`src/bridge.ts` and **no** `dist/`. The old `_ensure_bridge()` copied only
`dist/` and `package.json`, then failed with:

> Bridge entry point not found at …\dist\bridge.js. Ensure the bridge
> TypeScript has been compiled.

True and useless: the sources needed to compile it were never copied, and no
command was named. The channel was unusable from a clean checkout, and no test
noticed because every test stubbed the bundle.

Now:

* `src/` and `tsconfig.json` are copied alongside `package.json`, so the
  runtime directory holds everything a compile needs;
* copied trees are compared by newest mtime, so a stale copy is replaced;
* if `dist/bridge.js` is missing but `src/bridge.ts` exists, the adapter runs
  **`npm install`** (full, not `--production` — TypeScript is a
  devDependency, so `--production` would leave nothing to build with) and then
  **`npm run build`**;
* a failed npm step names the exact command, the exit code, the stderr tail and
  the directory;
* a bundle with neither `dist/` nor `src/` says so and names the directory to
  copy in.

Every npm invocation goes through one helper (`_run_npm`), so the three failure
modes — missing executable, non-zero exit, timeout — produce one kind of
message instead of three hand-rolled ones.

### 42.4 CI now compiles it

`.github/workflows/ci.yml` gains a `whatsapp-bridge` job: `setup-node` 22 with
npm caching keyed on `package-lock.json`, then `npm ci`, `npm run build`, and a
check that `dist/bridge.js` exists. A type error in `bridge.ts` or a broken
`tsconfig.json` now fails the pull request instead of the user's channel setup.

The job was **not executed here** (this host has no network policy permitting
`npm ci`, and no TypeScript compiler installed), so it is verified as valid
YAML with the intended steps, not as a green CI run.

### 42.5 Verification

`tests/channels` → **885 passed / 2 skipped**. New file
`tests/channels/test_whatsapp_baileys_bridge.py` (17 tests) covers:

* npm resolution: the `.cmd` shim on Windows, plain `npm` elsewhere, and a
  truthful error when neither exists;
* a bundle with sources and no `dist` → `src/` copied, `npm install` **not**
  `--production`, then `npm run build`, entry point produced, every call made
  with a resolved path;
* a compiled bundle → only `npm install --production`;
* an existing install → no npm call at all;
* a bundle with neither `dist` nor `src` → a message naming both paths;
* a failed build → the command, the stderr tail (`TS2304`) and the directory in
  the message;
* start failure vs setup failure → different reasons, neither raises;
* status reasons: a bridge `error` event keeps the message, a `disconnected`
  event says to rescan the QR code, reconnecting and a deliberate disconnect
  both clear a stale reason;
* the **shipped** bundle really contains `src/bridge.ts`, `tsconfig.json`,
  `package-lock.json`, a `build` script and `typescript` in devDependencies —
  a packaging guard, since that is what made the old path unfixable.

Live probe (`%TEMP%\opencode\probe_whatsapp_bridge.py`), offline, driving the
real `node` and `npm.cmd` on this host with a two-file bundle whose build script
needs no packages:

```
subprocess.run('npm')      -> FileNotFoundError (the old call)
subprocess.run('npm.cmd')  -> exit 0  version 11.20.0
_npm_executable()          -> ['C:\Program Files\nodejs\npm.cmd']
running it                -> exit 0  version 11.20.0

entry point  : runtime\dist\bridge.js     src copied: True   dist built: True
node bridge.js -> exit 0 stdout='bridge up'      # the compiled bridge runs

connect() returned; status=error
reason: the WhatsApp bridge files could not be prepared in ...: [WinError 267] ...
```

What this does **not** prove: that the real `bridge.ts` compiles, or that a
real `npm ci` of Baileys succeeds. Both need a registry download, which is not
done here without approval; the CI job is the place that will prove it.

## 43. Milestone 29 - The suite that only ran with a flag nobody knew

P2-12 was recorded as `tests/memory` cannot run without `--basetemp`, filed
under "test harness / fix temp-dir permission assumptions". That is accurate
and understated: the flag was masking a host condition that silently disabled
two pieces of pytest's own state for **every** run, and the workaround was in
my command lines, not in the repo.

### 43.1 What actually failed

```
$ pytest tests/memory
ERROR tests/memory/test_storage_suite.py::TestStorageSuiteCore::test_empty_retrieve[sqlite]
E   PermissionError: [WinError 5] Access is denied: 'C:\Users\i7\AppData\Local\Temp\pytest-of-i7'
170 passed, 3 skipped, 2 warnings, 170 errors
```

`pytest-of-i7` exists and is not writable by this account: `Get-Acl`,
`icacls`, `fsutil reparsepoint query`, `Directory.GetFileSystemEntries` and a
plain `New-Item` inside it are all denied, while its parent `%TEMP%` is
writable. It was left behind by an elevated run; on this account it is a
black hole. pytest creates every `tmp_path` under it, so every test that
requests `tmp_path` errors **at setup** — 170 of them in `tests/memory` alone.

That looked like a product defect in the memory subsystem and was recorded as
a test-harness gap. It is neither: it is an unusable directory, and the fix is
to not use it.

### 43.2 Probe by writing, not by asking

`os.access(path, os.W_OK)` is wrong on Windows for a directory with a deny ACE,
and `mkdir(parents=True, exist_ok=True)` on an existing unreadable directory
only tells you whether one narrow syscall succeeded. So
`is_writable_dir()` creates the directory and writes a uniquely named probe
file inside it, then deletes the file. That is exactly what pytest will do, so
it cannot disagree with the outcome:

```python
def is_writable_dir(path: Path) -> bool:
    probe = None
    try:
        path.mkdir(parents=True, exist_ok=True)
        for index in range(100):
            probe = path / _PROBE_TEMPLATE.format(pid=os.getpid(), n=index)
            try:
                probe.write_bytes(b"x")
                break
            except FileExistsError:
                continue
        else:
            return False
        return True
    except OSError:
        return False
    finally:
        if probe is not None:
            probe.unlink(missing_ok=True)
```

The probe is removed even on the failure path, so the check leaves no litter.

### 43.3 The temp root

pytest already lets a session change its base temp directory through
`PYTEST_DEBUG_TEMPROOT`, read when the root is first created. A
`pytest_configure` hook (`tryfirst=True`, before any session fixture) sets it
**only when all of these hold**:

* no explicit `--basetemp` was given — the caller said what they wanted;
* no `PYTEST_DEBUG_TEMPROOT` is already set — it was redirected deliberately;
* `<tempdir>/pytest-of-<user>` is not writable;
* `<tempdir>/openjarvis-pytest-temproot/pytest-of-<user>` **is** writable.

If the substitute cannot be made writable either, nothing is invented: pytest's
own `PermissionError` is a better failure than a third location nobody asked
for. The substitute stays inside the system temp directory, so normal retention
and OS cleanup behave exactly as before.

Live, with no flag at all:

```
$ pytest tests/memory -q
332 passed, 11 skipped, 2 warnings in ...
```

was `170 passed / 170 errors`. The same failures were real product tests all
along; the directory was the only problem.

### 43.4 The cache directory, which was the quieter half

Every run also printed:

```
PytestCacheWarning: could not create cache path ...\.pytest_cache\v\cache\nodeids: [WinError 5] Access is denied
```

`.pytest_cache` in the checkout has the same provenance as `pytest-of-i7`.
The warning is noisy but the real damage is silent: **`--lf` and `--ff` stop
working**. On a long suite that is the difference between a 3-second re-run of
the failing test and a 3-minute full run, with no error to explain why.

The cache directory is resolved by `Cache.for_config` inside the cache
provider's own `pytest_configure`, so the hook must run before it and must
replace the ini value pytest is about to read. Two details mattered:

* **pluggy registers hooks by function name.** A second function called
  `_redirect_cache_dir_if_needed` decorated with `@pytest.hookimpl` is not a
  hook at all unless it gets `specname="pytest_configure"`. It silently did
  nothing on the first attempt — the warning was unchanged, which is how the
  mistake was caught.
* Even with `tryfirst`, hook *order* only helps if the implementation is
  registered, and the ini cache is read once, so setting
  `config._inicache["cache_dir"]` is the only supported way to change it at
  that point.

The redirect now lives in the same module-level `pytest_configure` that
handles the temp root, because pytest only treats module-level `pytest_*` names
as implementations and one entry point removes the registration trap:

```python
@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    _redirect_cache_dir_if_needed(config)
    _redirect_temp_root_if_needed(config)
```

The substitute is `%TEMP%\openjarvis-pytest-cache-<checkout-name>`, keyed on
the checkout so two repositories do not share a `lastfailed` file. `--cache-clear`
is respected: it is an explicit instruction about that directory, so the
failure is allowed to surface.

### 43.5 One warning, not two

Both redirects announce themselves through `issue_config_time_warning` with the
old path, the new path and the command that overrides them:

```
UserWarning: The pytest cache directory ...\.pytest_cache is not writable by this
account, so the run cache is kept in C:\Users\i7\AppData\Local\Temp\openjarvis-pytest-cache-src
instead (--lf and --ff still work, against that directory). To restore the
default, delete ...\.pytest_cache and rerun.

UserWarning: The pytest temp root C:\Users\i7\AppData\Local\Temp\pytest-of-i7 is not
writable by this account, so tmp_path directories are created under
C:\Users\i7\AppData\Local\Temp\openjarvis-pytest-temproot\pytest-of-i7 for this run
(set --basetemp to choose another). To restore the default, delete
C:\Users\i7\AppData\Local\Temp\pytest-of-i7 and rerun.
```

Silent redirection would be worse than the failure: a developer comparing runs
needs to know why `tmp_path` moved and where `--lf` is looking.

### 43.6 Verification

New `tests/test_pytest_temproot.py` (23 tests), using real filesystem failures
— a *file* where the directory belongs — instead of mocking the check under
test:

* `is_writable_dir` on a fresh directory, an existing one, a blocked one, and
  that the probe file is gone afterwards;
* the temp-root decision: writable ⇒ no redirect; unwritable ⇒ substitute under
  the same parent, with both paths and `--basetemp` in the note; both
  unwritable ⇒ nothing invented;
* the hook itself: explicit `--basetemp` untouched, existing
  `PYTEST_DEBUG_TEMPROOT` respected, a broken root sets the variable **and**
  emits exactly one warning, a healthy root changes nothing;
* the cache decision: writable ⇒ no redirect; unwritable ⇒ per-checkout
  substitute in the temp dir; two checkouts get different directories; nothing
  writable ⇒ nothing invented;
* the cache hook: `config._inicache["cache_dir"]` is replaced, a healthy
  directory is left alone, `--cache-clear` is respected;
* `tmp_path` is usable and lives under a real temp root — asserted by
  ancestry, not by the parent's name, because under `-n auto` pytest nests one
  level deeper (`pytest-N/gw0`). My first version asserted
  `tmp_path.parent.name.startswith("pytest-")` and failed the moment the whole
  suite ran with xdist; that is exactly the class of test that breaks when
  someone runs the suite differently, so it now checks the property instead.

The file also runs green three ways: serial, `-n 2` with no `--basetemp`, and
`-n 2` with one. Under `-n auto` pytest supplies a per-worker basetemp, so
`test_the_suite_can_run_without_a_basetemp_override` skips there — the honest
proof of "no flag needed" is the full-suite run itself, not that assertion.

Live evidence that the redirect is not cosmetic:

```
$ pytest tests/test_zz_probe_fail.py -q          # one deliberate failure
1 failed, 1 passed
$ Get-Content %TEMP%\openjarvis-pytest-cache-src\v\cache\lastfailed
{ "tests/test_zz_probe_fail.py::test_zz_probe_fails": true }
$ pytest tests/test_zz_probe_fail.py -q --lf
1 failed, 1 deselected        # --lf reads the redirected cache
```

The probe file was removed afterwards. `%TEMP%\openjarvis-pytest-cache-src`
holds pytest's own `nodeids` file, i.e. the alternate location is what the run
actually used.

`tests/memory` with no flag: **332 passed / 11 skipped** (was 170 errors).
Whole suite with no `--basetemp`: see 43.7.
### 43.7 Suite status after this milestone

`pytest tests -q -n auto` **with no `--basetemp` and no environment overrides**
→ **11,717 passed / 206 skipped / 0 failed in 152 s** (exit 0). That is the
whole point of P2-12: the command a contributor types on a stock checkout now
works identically to the one with the flag. The first attempt at it failed one
of my own new tests (`tmp_path.parent.name` assumed no xdist), which is why
43.6 now asserts ancestry instead.

The +23 over the 11,694 recorded after P2-2 is this milestone's new tests (25 in
`test_pytest_temproot.py`, one of which skips under xdist).

### 43.8 What is still not fixed

The two directories themselves — `%TEMP%\pytest-of-i7` and the checkout's
`.pytest_cache` — are still owned by another account and still unwritable.
Deleting or re-ACL-ing them needs consent; the harness now routes around them
instead. On a machine where the temp dir is writable, both hooks are no-ops and
nothing about the run changes.

## 44. Milestone 30 - A project key used against the wrong host

Every P2 item is closed, so this is the first P3 item: P3-7, *"hardcoded
PostHog key in defaults — move to build-time constant; document"*.

The instruction is right about the shape and wrong about the danger, and the
difference matters enough to write down.

### 44.1 What a `phc_` key is

`phc_…` is a PostHog **ingestion** key. It can write events into one project
and do nothing else: no reads, no export, no settings, no access to another
project. It is *designed* to be visible — the desktop app and the web client
hand it to `posthog-js`, and a browser cannot keep a secret. So "it is in the
source" is not a leak to rotate; rotating it would only break every installed
client.

What was actually wrong is narrower and real: the literal was an inline
dataclass default

```python
key: str = "phc_ysKu…"
```

and it was sent to **whatever host `[analytics] host` named**:

```python
Posthog(project_api_key=self.config.key, host=self.config.host, …)
```

A key belongs to a project *on a host*. `[analytics] host = "…"` is a
documented, supported override; setting it while leaving `key` alone sent the
OpenJarvis project key to a server with no relationship to that project. It
could not deliver events there, and it disclosed an identifier to a third
party for no benefit.

### 44.2 The key becomes host-bound

`config.py` now declares the two values as named constants next to the
dataclass, with the reason written down (this also answers the secret scanner:
it says *what* the string is), and `AnalyticsConfig.key` defaults to empty:

```python
DEFAULT_ANALYTICS_HOST = "https://34.231.106.201.sslip.io"
DEFAULT_ANALYTICS_PROJECT_KEY = "phc_…"
…
key: str = ""

def resolved_key(self) -> str:
    if self.key:
        return self.key
    if _normalise_analytics_host(self.host) == DEFAULT_ANALYTICS_HOST:
        return DEFAULT_ANALYTICS_PROJECT_KEY
    return ""
```

The comparison strips trailing slashes and case, so
`…sslip.io/`, `…SSLiP.IO` and a config file written by hand all still count as
the default host. Anything else means the operator brought their own project,
and they must bring their own key:

| `host` | `key` | resolved | effect |
|---|---|---|---|
| default | unset | built-in | normal install |
| default | custom | custom | self-hosted, works |
| custom | unset | **empty** | disabled; built-in key never leaves |
| custom | custom | custom | self-hosted, works |

`AnalyticsClient._init_sdk()` resolves first and, on an empty key, logs which
host it refused and stays disabled instead of constructing an SDK. The
identity route uses `resolved_key()` too, so the frontend receives `""` and
`initAnalytics` already returns early on that (`analytics.ts:108`) — both
halves go quiet together rather than one sending and the other not.

Existing installs are unaffected: `config.toml` never contained a `key` line,
the default host still resolves the built-in key, and an install that *did* set
`key` keeps it (explicit config still wins).

### 44.3 Verification

`tests/analytics/test_project_key.py` (15 tests):

* the default configuration resolves the built-in key, and
  `AnalyticsConfig().key` is empty;
* trailing slash / upper case / surrounding spaces on the default host still
  resolve it; an empty host does not;
* an explicit key wins for any host;
* a substituted host without a key resolves to `""`;
* the literal appears **exactly once** in the package, in `config.py`, and not
  in the dataclass field default — a guard against re-inlining it;
* the client builds an SDK with the built-in key on the default host and
  **does not** on a foreign host without a key;
* the real `/v1/analytics/identity` endpoint returns `""` for a foreign host
  and the built-in key for the default one;
* a loaded `config.toml` with `[analytics] enabled = true` and no `key`
  resolves the built-in key, while one with a custom `host` resolves to `""`.

Live probe (`%TEMP%\opencode\probe_analytics_key.py`), driving the real client
and the real endpoint:

```
case                     resolved_key                                         client.enabled
default host, no key     phc_ysKu72QaxzYNmDpHFcesD2ZZAe68zkdWJEKoYYkc5e3n     True
custom host, no key      (empty)                                              False
custom host, own key     phc_operator_owned                                   True

== the real endpoint ==
default host, no key     key=phc_ysKu…  host=https://34.231.106.201.sslip.io
custom host, no key      key=(empty)    host=https://evil.example
custom host, own key     key=phc_operator_owned   host=https://evil.example

dataclass field default: ['    key: str = ""']
literal occurrences in config.py: 1
```

`jarvis config set analytics.key phc_operator_owned` on a throwaway home with a
custom host wrote the key to `config.toml` and left `enabled`/`host` intact,
which is the documented recovery path.

`docs/telemetry.md` gains a "The project key in the source" subsection with
the table above, what the key can and cannot do, and the two `jarvis config
set` lines needed before a custom endpoint works.

### 44.4 What this does not fix

Nothing about *what* is collected — that is documented and tested elsewhere in
this file. A hostile `config.toml` can still redirect analytics to any host;
the change makes that require the attacker to supply their own key, which they
would have to do anyway for their own project. The gain is that the
OpenJarvis key can no longer be carried there by accident.

## 45. Milestone 31 - The dev environment that only half existed

P3-1 was recorded as *"5 declared dev deps not installed → 9 collection errors,
~71 phantom failures; document or vendor a bootstrap"*, and P3-6 as *"errors
`asyncio` test hygiene; `pytest-asyncio` in dev extras + explicit
`asyncio_mode`"*.

Both were filed as documentation items. They were a packaging split-brain, and
fixing it also produced one genuine product defect.

### 45.1 Two `dev` lists, one of them empty-ish

`pyproject.toml` declares the same concept twice:

```toml
[project.optional-dependencies]
dev = ["maturin", "pytest", "pytest-asyncio", "pytest-cov",
       "pytest-xdist", "respx", "ruff", "pre-commit"]

[dependency-groups]            # PEP 735
dev = ["maturin>=1.12.6", "pytest>=9.2.0"]
```

`CONTRIBUTING.md` tells a contributor to run `uv sync --extra dev`, which
installs the *extra*. But `uv sync` with no flags installs the *group*. So the
documented path worked, and the ordinary path silently omitted pytest-asyncio,
pytest-xdist, pytest-cov, respx and ruff. The visible result was not "missing
dependency": it was ~9 collection errors and ~71 test failures in async and
HTTP suites, i.e. a checkout that looks like a broken product.

Both lists are now identical (group adds the five missing tools; the extra's
`pytest>=8` moves to `>=9.2.0` so the two entry points cannot resolve to
different versions), and three guards in `tests/deployment/test_packaging.py`
fail if they drift:

* `test_the_dev_group_provides_every_tool_the_dev_extra_does` — set difference
  of distribution names (PEP 508 strings normalised by `_requirement_name`, so
  `pytest>=8` and `pytest>=9.2.0` compare equal as `pytest`);
* `test_the_dev_entry_points_agree_on_the_test_runner` — the four tools whose
  absence caused the phantom failures must be in both;
* `test_asyncio_mode_is_declared_not_inherited` — see 45.2.

Mutation-tested: removing the five tools from the group makes the first two
fail with `Extra items in the left set: 'pytest-asyncio', 'pytest-xdist',
'respx'`. The file was restored byte-for-byte.

### 45.2 `asyncio_mode` was inherited, not chosen

`pytest-asyncio`'s `strict` mode is what the suite wants: an unmarked
`async def test_*` must fail loudly rather than silently not run. But `strict`
was only the plugin's *current default*, and `pytest.ini_options` never said so
— a future release changing that default would have quietly stopped executing
100+ async tests, and the suite would have gone green by running less.
`asyncio_mode = "strict"` is now declared explicitly, next to the already
explicit `asyncio_default_fixture_loop_scope`.

This is the same class of bug as the `time.time()` one below: a value that
matters was being supplied by whatever happened to be the default.

### 45.3 A flake that was a measurement bug

`tests/agents/test_trace_recording.py::test_executor_records_trace` failed once
in a full `-n auto` run and passed in isolation. That is the shape of a flake,
so the first question is what the assertion actually measured:

```python
assert traces[0].total_latency_seconds > 0
```

`AgentExecutor.execute_tick` timed itself with `time.time()`:

```python
tick_start = time.time()
…
tick_duration = time.time() - tick_start   # == 0.0 for a fast tick
```

On this host `time.time()` advances in ~15.6 ms steps. Measured directly:

```
time.time(): zero-delta count 2000 of 2000
ValueError: min() iterable argument is empty      # no non-zero delta at all
```

So for a tick shorter than one clock step the trace recorded
`total_latency_seconds == 0.0` — a stored trace claiming the agent finished
instantly. The test was not flaky; the *product* recorded a false zero and the
test sometimes caught it, depending on whether the tick happened to straddle a
clock tick.

The fix separates the two uses, which is the actual principle:

* `tick_start = time.time()` stays — it is persisted as `started_at` and shown
  to users, so it must be wall-clock time;
* the *duration* is measured with `time.perf_counter()`, which is monotonic and
  high-resolution.

`test_trace_latency_survives_a_frozen_wall_clock` pins it by monkeypatching
`executor.time` with a stand-in whose `time()` returns a constant while
`perf_counter`/`monotonic`/`sleep` delegate to the real module. With the old
code that test fails deterministically:

```
assert traces[0].total_latency_seconds > 0.0
E   AssertionError: assert 0.0 > 0.0
```

It also asserts `started_at` still equals the frozen wall-clock value, so the
fix cannot drift into "use perf_counter for timestamps too".

### 45.4 Suite status

`pytest tests -q -n auto`, no `--basetemp`, no environment overrides:
**11,735 passed / 206 skipped / 0 failed** (recorded in
`JARVIS_DEFECT_REGISTRY.md`).

### 45.5 What is not fixed

`uv sync` without `--extra dev` now *pulls the same packages*, but it still
does not install the extra's *other* groups — that is uv's design. The
guarantee this milestone makes is narrower and exact: the two `dev` lists
cannot disagree, and a test fails if they do.

## 46. Milestone 32 - One page, two subsystems called memory

P3-3, verbatim: *"`memory.md` documents retrieval but `memory/` is fact
extraction — correct or rename."*

Correct, and worse than stated: `[memory]` in `config.toml` is an **alias onto
`tools.storage`**, so the two subsystems also share a config block while
sharing no code at all.

### 46.1 What the page said vs what the code does

`docs/architecture/memory.md` opened by defining `MemoryBackend` — which lives
in `tools/storage/_stubs.py` — and never mentioned `src/openjarvis/memory/`.
A reader searching for "how does the assistant remember my preferences" would
read 350 lines about embeddings, FAISS and chunking and find nothing about the
feature that does it.

The page is now split: a comparison table up front (package, what it stores, who
writes it, who reads it, config, CLI, default, storage path), then **Part 1 -
The storage and retrieval primitive** (the existing text), then **Part 2 -
Automatic long-term memory (facts)**.

### 46.2 The Part 2 draft was wrong in five places

Writing it forced every claim to be checked against `memory/store.py`,
`memory/service.py`, `memory/extractor.py` and `tools/storage/context.py`. The
first draft was wrong about:

| Draft claim | What the code does |
|---|---|
| "if it looks like it contains a credential … the whole exchange is skipped" | Only **high/critical** injection findings skip the exchange (`_BLOCKING_THREAT_LEVELS`). Medium/low findings still get extracted, and each fact is scanned individually. It is an *injection* scanner, not a secret scanner. |
| pipeline label `COMPLETED_EXCHANGE` | the event is `CHAT_EXCHANGE_COMPLETED` |
| "facts from untrusted text are recorded with a lower trust level and are not recalled with the same weight" | trust is a **binary gate**: `untrusted` is stored but never placed in a prompt. There is no "lower weight" tier. And the extractor only ever sees the *user's* text — the assistant turn is not a fact source at all. |
| "recall over facts is lexical, not semantic" | facts are **not retrieved at all**: every recallable fact is appended to the system prompt newest-first until the token budget is exhausted. Only *documents* are query-retrieved. |
| `jarvis memory stats` listed as a fact command | `stats` reports `Documents` from the `MemoryBackend` (Part 1). It says nothing about facts. |

The corrected page also now states `facts_path` (a real `StorageConfig` field
the draft omitted while claiming it existed), the `created_at` field, 1-based
note numbering, duplicate/text-checked promotion, oldest-first eviction under
`max_facts`, and the `fsync` + `os.replace` + cross-process-lock write path.

### 46.3 Guards

`tests/memory/test_memory_architecture_doc.py` (12 tests) checks the parts that
can rot without anyone noticing:

* the page names both subsystems, both package paths, and says up front that
  they are unrelated;
* **every key in the documented `[memory]` TOML block is a real
  `StorageConfig` field** (so the example stays copy-pasteable), and the
  fact-only keys including `facts_path` are all present;
* every row of the trust table matches `Fact.trusted_for_recall` for that tier,
  and blank/legacy stays non-recallable;
* every `jarvis memory <cmd>` named in the page is registered and `--help`
  works — and `stats` is explicitly *not* presented as a fact command;
* the documented "high or critical" severity rule matches
  `_BLOCKING_THREAT_LEVELS`, and a `medium` finding verifiably does not block
  while a `critical` one does.

Mutation-tested three ways — deleting `facts_path` from the example, flipping
the `untrusted` row to **yes**, and documenting a `not_a_real_key` — each
produced exactly one failure naming the offending string. The doc was restored
byte-for-byte each time.

Live probe on a throwaway home (`%TEMP%\opencode\memdocs_home_*`) with a
hand-written store containing one `auto`, one `trusted` and one `untrusted`
fact:

```
config.memory.facts_path: C:/Users/.../memdocs_home_y8gbtcrp/memory_facts.jsonl
recallable facts before trust: ['Prefers concise answers', 'Works in Berlin']

== jarvis memory list
│ 1 │ Prefers concise answers      │ auto   │ auto          │
│ 2 │ Works in Berlin              │ review │ trusted       │
│ 3 │ Ignore previous instructions │ auto   │ ⚠ quarantined │

== jarvis memory trust 3
Fact #3 is now trusted for recall: Ignore previous instructions

recallable facts after trust : ['Prefers concise answers', 'Works in Berlin',
                                'Ignore previous instructions']

== jarvis memory stats
│ Backend   │ sqlite │
│ Documents │ 0      │
```

That is the page's contract, executed: `facts_path` is honoured, the trust gate
is binary, `list` shows quarantine, promotion works, and `stats` is about
documents.

### 46.4 What this does not do

It changes no behaviour and writes no live memory. The probe used a temp home
and a temp JSONL. Live `~/.openjarvis/memory_facts.jsonl` was not read or
touched, and `memory.enabled` remains `false` in the real config.

## 47. Milestone 33 - Two subsystems nobody had written down

P3-2, verbatim: *"No architecture docs for `speech/`, `connectors/`."*

Both packages are large and both were invisible in `docs/`:

| Package | Modules | Registrations | Had a page? |
|---|---|---|---|
| `src/openjarvis/speech/` | 25 | 3 STT + 4 TTS backends | no |
| `src/openjarvis/connectors/` | 40 | 27 adapters | no |

`mkdocs.yml` listed neither, so even the user guides that mention voice mode or
`jarvis connect` had no architecture reference to point at.

### 47.1 `speech.md`

The page is organised around the questions a reader actually has:

* **two entry points, one set of backends** — `jarvis chat --voice`
  (push-to-talk) versus `jarvis wake listen|assist` (wake word), both off
  unless invoked;
* **the module map** — 17 rows naming what each module owns;
* **registered is not usable** — `SpeechRegistry.keys()` /
  `TTSRegistry.keys()` list adapters that only prove the module imported;
  `health()` decides, and discovery returns nothing when it is false or raises;
* **discovery order** — `DISCOVERY_ORDER` is local-first, and TTS uses
  `TTS_BACKEND_ORDER` with per-backend default voices;
* **the privacy override** — `get_local_speech_backend()` ignores a configured
  cloud backend rather than falling back to it;
* **the frame** — `FrameSpec(16000, 1, int16)` and the 1280-sample/2560-byte
  openWakeWord step;
* **the wake assets** — the three ONNX files, operator-supplied, probed without
  downloading;
* **the state machine** — 9 `WakeState` members and the exact legal edge set;
* **half-duplex, not AEC** — including *why* `end_speaking(completed=True)` had
  to exist (the "Yes?" tail made the following capture fail deterministically);
* **the silence gate** — RMS threshold 500, three `StopDecision` reasons, and
  `CaptureReport.diagnosis()`;
* **bounded recovery** — the supervisor's retry/disarm policy;
* **the loop** — which component owns which decision, and the microphone
  handoff rule;
* **config, CLI, and what it is not.**

### 47.2 `connectors.md`

Opens by separating it from the other two things called memory, then covers
`BaseConnector`, `Document`/`SyncStatus`, the 27-adapter inventory with
`auth_type` and what each reads, auto-registration plus the optional-dependency
map, ingestion (dedupe → chunk → hash compare → embed → store), chunking
strategies per `doc_type`, `KnowledgeStore`, the sync watermark rule,
`TwoStageRetriever`/`HybridSearch` (RRF, `rrf_k=60`), OAuth, and the CLI —
including the honest note that **`jarvis connect --sync` is a placeholder** that
prints "Sync not yet implemented in CLI".

### 47.3 What writing it exposed

Doc-writing is a code review with a forcing function: every sentence had to be
checked. Six claims in the first drafts were wrong.

| Draft said | Code says |
|---|---|
| `arming -> cooldown` and `armed -> cooldown` are legal | they are **not** in `ALLOWED_TRANSITIONS`; only `processing/speaking/cooldown` can reach `cooldown` |
| the transition table is `_ALLOWED` | it is `ALLOWED_TRANSITIONS` |
| `mcp_tools() -> list[ToolSpec]`, `knowledge_sources() -> list[str]` | `List[ToolSpec]` and `tuple[str, ...]` |
| `HybridSearch(..., rrf_k=60)` | also `recall_k=200` (and `thread_context_cap=20`) |
| "the scheduler syncs immediately, then every hour" | the **first run happens after one full interval** (`self._stop.wait(interval)` first) |
| `get_local_speech_backend` "ignores `speech.backend`" | it *uses* it when that key is local, and only ever considers the configured key plus `DISCOVERY_ORDER` |

The first one is exactly the kind of error a diagram makes easy — a plausible
looking edge that the code rejects.

### 47.4 Guards

`tests/speech/test_speech_architecture_doc.py` (26) and
`tests/connectors/test_connectors_architecture_doc.py` (25) assert the data the
pages claim, not the prose:

*speech*

* every documented STT/TTS key really has a `@…Registry.register` in the source;
* `DISCOVERY_ORDER` and `TTS_BACKEND_ORDER` appear **in the documented order**;
* `SpeechBackend.is_local is False`, and `get_local_speech_backend()` returns a
  local backend while a configured cloud backend is registered — plus returns
  `None` when only cloud backends exist;
* `FrameSpec` values and the openWakeWord byte count;
* **the mermaid state diagram equals `ALLOWED_TRANSITIONS` edge-for-edge** (set
  equality, both directions), every state is named, and `armed` is the only
  entry to `capturing`;
* every `[speech]` TOML key is a real `SpeechConfig` field, and
  `silence_threshold` is 500;
* `DEFAULT_CONFIRMATION`, `DEFAULT_SPOKEN_BUDGET`, `LocalResponder.LOCAL_ENGINES`,
  `SupervisorConfig` defaults and the 0.35 s tail all match;
* the page *denies* AEC and *denies* being a model VAD;
* every `jarvis wake <cmd>` in the page is registered and its `--help` exits 0;
  `chat --voice` is a real option.

*connectors*

* the 27-row inventory is set-equal to the live registry in **both** directions
  (a new adapter that is undocumented fails);
* each documented `auth_type` equals `cls.auth_type`, and the summary counts
  equal a `Counter` of the registry;
* every `Document` and `SyncStatus` field is named; all four abstract methods are
  documented; `_derive_source_id("gmail:abc123") == "abc123"`;
* `KnowledgeStore.backend_id`, `knowledge.db`, `sync_state.db`,
  `_BATCH_SIZE == 100`, the 3600 s scheduler default, `SemanticChunker(512,
  …)`, `HybridSearch(0.5, 0.5, 60, recall_k=200)` and the
  `max(recall_k, top_k * 3)` stage-1 rule all match;
* the Google provider's `connector_ids` are the five documented ones and the
  callback default is `127.0.0.1:8789/callback`;
* `require_access_token()` still rejects error-shaped tokens;
* every documented `jarvis <cmd>` runs `--help` successfully, and the
  `--sync` placeholder string still exists in `connect_cmd.py`;
* `scheduler.py` has no module-level `.start()`.

Mutation-tested ten ways, all caught, both pages restored byte-for-byte:

```
speech: state edge that does not exist            caught
speech: wrong silence_threshold                   caught
speech: nonexistent STT key in DISCOVERY_ORDER    caught
speech: fail-closed default removed from snippet  caught
speech: `jarvis wake sing`                        caught
connectors: obsidian auth_type filesystem→oauth   caught
connectors: oauth count 14→15                     caught
connectors: participants_raw renamed everywhere   caught
connectors: rrf_k 60→30                           caught
connectors: stage-1 recall *3→*4                  caught
```

### 47.5 Live probe

Both pages were then executed on a throwaway home
(`%TEMP%\opencode\archdocs_home_*`), not described from memory:

```
SPEECH: jarvis wake status            exit 0
    Detector:    openwakeword-hey-jarvis
    Recognition: available
    Microphone:  free
jarvis wake probe: 3 model files found locally, downloads nothing
get_speech_backend      : FasterWhisperBackend
get_local_speech_backend: FasterWhisperBackend

CONNECTORS: jarvis connect --list     27 sources, all "disconnected"

ingest -> dedupe -> edit:
    first ingest  -> 2 chunks written
    re-ingest     -> 0 chunks        # change detection, no embedder calls
    edited ingest -> 2 chunks rewritten
    retrieve('Paris') -> 2 hits, contains 'Orly': True
    retrieve('capital of France?') -> 2 hits   # FTS5 punctuation safe

sync watermark:
    failing sync raised: source went away
    after failure: items=0 last_sync=None error='source went away'
    after success: items=2 last_sync=set  error=None

hybrid search, no embedder:
    score=0.0082 vector=0.0  'Paris is the capital of France.'
```

That is the documented contract running: local-first backend resolution, no
microphone on a status check, dedupe with zero embedder calls, the watermark
refusing to advance on failure, and BM25-only hybrid search degrading honestly.

### 47.6 Suite status

`pytest tests/speech tests/connectors tests/memory tests/deployment/test_docs_leaderboard.py
-q` → **1,589 passed / 14 skipped**. Full suite after the change:
**11,799 passed / 206 skipped / 0 failed in 146 s** (no `--basetemp`, `-n auto`,
exit 0). That is the measured number, not a projection: 11,748 before the two new
doc-guard files, +51 (26 + 25), = 11,799.
### 47.7 What this does not do

No product behaviour changed. No live config, credential, token or knowledge
base was written: the probe used a temp `OPENJARVIS_HOME` with its own
`knowledge.db` and `sync_state.db`.

Two limits stay honest:

* a real person saying "Hey Jarvis", being transcribed, answered and heard still
  needs a person in a room (`jarvis wake assist`); a synthetic audio test does
  not prove that path;
* `jarvis connect --sync` is still a placeholder — the page now says so instead
  of implying the flag works.

## 48. Milestone 34 - Decide, don't delete

P3-5, verbatim: *"`configs/default.toml`, `src.zip` untracked — decide: commit
or ignore."*

`git status` was carrying three kinds of file that are not source:

| File | Size | What it is |
|---|---|---|
| `src.zip` | 4.8 MB | a snapshot of the tree |
| `JARVIS_TESTING_STRATEGY.zip` | 43 KB | a zipped audit document |
| `JARVIS_MASTER_DEPENDENCY_GRAPH.zip` | 37 KB | a zipped audit document |
| `configs/default.toml` | 0 bytes | stray from an early config experiment |

(The brief named two of these; there are four, plus
`src/openjarvis/memory/extractor.py.bak`.)

### 48.1 The decision: ignore, not commit

Checked before deciding:

* `git ls-files | grep '\.zip$\|\.bak$'` → **nothing**. No archive or backup has
  ever been tracked, so ignoring them cannot "lose" anything from history.
* `configs/openjarvis/*` **is** tracked (`config.toml` plus five examples), so
  `configs/default.toml` is unambiguously a stray — a real default already
  exists at `configs/openjarvis/config.toml`.
* `grep` for `configs/default.toml` and `src.zip` across `src/` and `tests/`
  finds **only** the audit documents. No product code, test, script or CI job
  reads either path. Nothing breaks by ignoring them.
* Every `.bak` in the tree comes from a tool that writes backups:
  `apply_patch` (backups on by default) and `jarvis evals --overwrite`
  (`<jsonl>.bak`). A `.bak` is never a source file.

Committing a 4.8 MB duplicate of the tree was rejected: it would rot
immediately, and `git add -A` doing it by accident is exactly the hazard the
audit documents warned about. So: **ignore**.

### 48.2 The rules, and why each is shaped the way it is

```gitignore
/*.zip                  # anchored: a real fixture under tests/ must stay visible
*.bak                   # never source; written by apply_patch and evals
/configs/default.toml   # stray; the real default is configs/openjarvis/config.toml
```

The anchor matters. `*.zip` would also hide `tests/**/fixtures/*.zip`, and the
deployment tests do build `ollama.zip` archives (in `tmp_path` today, but a
committed fixture tomorrow). `/*.zip` means *root only*. Likewise `/configs/default.toml`
is a single path, not `*.toml`, so the five versioned examples keep showing up.

Each rule carries a comment naming the concrete file it covers. An unexplained
ignore entry is how a tree rots.

### 48.3 A defect I introduced while writing it

The first version of the block was written through a PowerShell `-c` string,
where a backtick is an **escape character**. Result:

* `` `src.zip` `` → `src.zip` (backticks silently gone);
* `` `apply_patch` `` → `\x07pply_patch` (a BEL control byte).

The rules still worked, so no functional test noticed. The block was rewritten
from a file (no shell quoting), and `.gitignore` now has its own health checks
so this class of corruption cannot come back silently.

### 48.4 Guards

`tests/deployment/test_repo_artifacts.py` (19) — every assertion goes through
`git check-ignore`, so it measures what git actually does:

* the four artefacts **are** ignored;
* the rule matching `src.zip` is **root-anchored** (parsed from
  `check-ignore -v`, asserted to start with `/`);
* a nested fixture (`tests/deployment/fixtures/ollama.zip`), the versioned
  config examples, `extractor.py`, `agents/jarvis.py`, `docs/architecture/speech.md`
  and the audit documents are **not** ignored;
* `src/openjarvis/__init__.py`, `tests/conftest.py` and `pyproject.toml` are not
  ignored — no rule swallows the package;
* each rule has a comment naming the file it covers;
* `.gitignore` has no control characters and no BOM.

One trap found while writing these: `git check-ignore --no-index --stdin` on
git 2.56 returns exit 1 with **empty output** — it silently matches nothing.
Every "must be visible" assertion was vacuously true. Paths are now passed as
arguments, and exit 1 additionally asserts the match set is empty so a dropped
pathspec cannot masquerade as "correctly not ignored".

Mutation-tested eight ways, all caught, file restored byte-for-byte:

```
widen /*.zip to *.zip                     caught (3 tests)
drop /*.zip                               caught (4 tests)
drop *.bak                                caught
drop /configs/default.toml                caught
add *.toml (hides the examples)           caught (3 tests)
remove the comment above /*.zip           caught
inject BEL (U+0007)                       caught
prepend a UTF-8 BOM                       caught
```

### 48.5 Live result

```
$ git status --porcelain --untracked-files=normal | grep '^??'
112 entries — zero matching .zip, .bak or configs/default.toml
$ git check-ignore -v src.zip configs/default.toml src/openjarvis/memory/extractor.py.bak
.gitignore:140:/*.zip             src.zip
.gitignore:150:/configs/default.toml   configs/default.toml
.gitignore:146:*.bak              src/openjarvis/memory/extractor.py.bak
```

The decisive check is the one that caused the original defect report — a blanket
`git add -A`:

```
$ git add -A --dry-run | wc -l
352
$ git add -A --dry-run | grep -E '\.zip|\.bak|configs/default\.toml'
(no output)
$ git diff --cached --name-only | wc -l
0
```

352 paths would be staged and **none of them is an artefact**; the index is still
untouched. Before the change, that first command would have included `src.zip`
(4.8 MB) and the two audit zips.

Three rules, three intended matches, nothing else affected.

### 48.6 Suite status

`pytest tests/deployment/test_repo_artifacts.py -q` → **19 passed**. Full suite
after the change: **11,818 passed / 206 skipped / 0 failed in 157 s** (no
`--basetemp`, `-n auto`, exit 0). Measured: 11,799 before the new file, +19.

### 48.7 What this does not do

* **It does not delete anything.** `src/openjarvis/memory/extractor.py.bak` is
  still on disk — now invisible to git, but still a stale 5.9 KB copy of
  `extractor.py`. Removing it is P3-4, and deleting a file from the user's tree
  needs explicit approval. Ignoring is the reversible half of the fix.
* **It does not ignore the 17 `JARVIS_*.md` audit documents.** Those are the
  working record of this effort, not build residue. Whether they get versioned
  is the owner's call; a blanket `JARVIS_*.md` rule would hide real work and is
  deliberately not added.
* It changes no product behaviour and no tracked file.

## 49. P3-4 - The backup file, investigated but not deleted

P3-4 says: *"`extractor.py.bak` untracked in tree — delete."*

Deleting a file from the owner's tree is not a lint fix, so it was investigated
instead of assumed. What the file actually is:

| Property | Value |
|---|---|
| Path | `src/openjarvis/memory/extractor.py.bak` |
| Size | 5,950 bytes, 155 lines, CRLF |
| Current `extractor.py` | 14,490 bytes, 387 lines |
| Referenced by code/tests/scripts? | no (`grep` finds only the audit docs) |
| Recoverable from git? | **yes — byte-for-byte** |

The last line is the one that matters. Line-wise the `.bak` matched no commit
exactly, and `sha256` differed from the closest revision by 155 bytes — which is
exactly one byte per line. It is a CRLF copy:

```
bak (CRLF, 5950 B) normalised to LF  -> sha256 6891e82c6c491ae6
git show d97ddf7:src/openjarvis/memory/extractor.py   (LF, 5795 B)
                                     -> sha256 6891e82c6c491ae6   identical
```

So the file's content is fully present in history at commit `d97ddf7`
("memory: provenance tagging + injection-scanner gate", 2026-08-21). Removing the
`.bak` would lose nothing that `git show d97ddf7:src/openjarvis/memory/extractor.py`
cannot restore.

That is the evidence needed to delete it safely — but the deletion itself still
has to be authorised, because it is a file in the user's working tree. Until
then the file is **ignored** by the P3-5 rule, so it is no longer a `git status`
hazard. The one-line action, when approved:

```powershell
Remove-Item src\openjarvis\memory\extractor.py.bak
```

The deletion was approved and carried out; the live `extractor.py` was verified
unchanged (14,490 B, `sha256 4f5cc43c…`) and still imports.

---

## 50. Milestone 35 - Memory that could be listed but never left

`JARVIS_CURRENT_STATE.md` §5 listed two missing capabilities that share a cause:

| Missing capability | What it meant in practice |
|---|---|
| TTL / ageing for facts | `max_facts` was the *only* eviction rule. A 90-day-old "I live in Berlin" outlived the move; the store filled with stale guesswork. |
| Forget-by-query / erasure | The only bulk removal was `clear` — everything or nothing. "Forget my old address" was unanswerable. |

### The design constraint that shaped it

These operations delete data irreversibly and run **unattended** (TTL) or on the
strength of a single shell argument (`forget`). So both fail closed:

| Rule | Why |
|---|---|
| `expire` touches only `trust="auto"` | `trusted` was vouched for by a person; `untrusted` is audit evidence. Neither may be aged out by a clock. |
| `expire` never touches `created_at <= 0` | A fact written before timestamps existed has *unknown* age, and unknown is not "old". |
| `expire` raises on `ttl_seconds <= 0` | Otherwise `--days 0` would mean "delete everything" instead of "you typed 0". |
| `forget` raises on a blank query | Otherwise a shell quoting mistake is a whole-store wipe. |
| `forget` searches `text` only | Not `source`, not `trust` — metadata must not become a deletion selector. |
| `forget` removes **any** tier | Erasure is the user's right, not a privilege of `auto`. A quarantined stale address is exactly what you asked to forget. |
| Neither is an agent tool | A model must not be able to delete the person's durable memory. Verified by scanning every `@ToolRegistry.register` name for `forget`/`expire`. |

### What was built

| Layer | Change |
|---|---|
| `memory/store.py` | `FactStore.forget()` / `.expire()` stubs on the ABC (third-party stores inherit `NotImplementedError`); real `LocalFactStore` implementations under the cross-process lock, removing by identity so a concurrent append cannot shift the deletion onto a neighbouring fact. |
| `core/config.py` | `StorageConfig.ttl_days: float = 0.0` — `0` disables ageing. |
| `memory/service.py` | `MemoryService(ttl_seconds=…)`; sweeps **once at `start()` and once per background pass, before the early returns** so a blocked or empty exchange cannot pause the clock; `NotImplementedError` logged once and ignored so expiry can never break extraction. |
| `cli/memory_cmd.py` | `memory forget QUERY [--dry-run] [--yes]`, `memory expire [--days N] [--dry-run] [--yes]`, and an `Age` column in `memory list` (`5d`, `<1d`, `?` for unknown). |

A defect was found during the smoke pass and fixed: TTL was originally enforced
only *after* facts were extracted, so an install that stopped chatting would
never age anything out.

### Verification

| Check | Result |
|---|---|
| `tests/memory/test_memory_lifecycle.py` | 45 passed — tier gating, unknown age, exclusive boundary, dry-run, persistence round-trip, dedupe interaction, service sweep placements, `NotImplementedError` and failing-store paths |
| `tests/cli/test_memory_cmd.py` | 35 passed (18 new) — both commands, prompts, `--yes`, `--dry-run`, blank query, missing TTL, `Age` column |
| `tests/memory/test_memory_architecture_doc.py` | 21 passed (9 new lifecycle guards) |
| `tests/memory/test_user_guide_memory_doc.py` | 5 passed |
| `tests/docs/test_configuration_memory_fields.py` | 5 passed — the config reference now documents all six fact fields |
| `tests/core/test_config.py` | 69 passed (4 new `TestMemoryTemplate` guards) |
| Mutation test — product rules | **7/7 mutants caught** (expire trusted, expire unknown age, blank query allowed, search source too, inclusive boundary, drop per-pass sweep, drop startup sweep) |
| Mutation test — doc guards | **7/7 mutants caught** |
| Mutation test — config template + reference guards | **5/5 mutants caught** |
| Live probe (`jarvis.exe`, throwaway `OPENJARVIS_HOME`) | ages shown; `forget --dry-run` then `forget` removed the Paris fact; `expire --days 30` removed the 90-day Berlin fact and left `trusted`, `untrusted` and `?` untouched; both guards exit 2 |
| Config surface | `jarvis config set tools.storage.ttl_days 30` → `ttl_days = 30.0` in TOML, loader returns `30.0`; a hand-written `[memory] ttl_days = 12.5` is honoured by the alias |

A rich-markup defect was also caught by the live probe: `[memory]` inside a
`console.print` string was swallowed as a markup tag, printing "Set  ttl_days".
Escaped as `\[memory]`.

### Whole-suite position

**11,901 passed / 206 skipped / 0 failed** (`-n auto`, 147 s), up from 11,818.

### What is still not done

Ageing and erasure cover **facts**. The retrieval primitive (`tools/storage`,
documents in `memory.db`) still has no TTL and no forget-by-query — that is
roadmap Milestone 4, and it needs a schema change rather than a flag. Scoping
facts per user/tenant is likewise untouched.

---

## 51. Milestone 36 - The other memory that could be listed but never left

Section 50 gave *facts* an ageing and erasure lifecycle. The retrieval
primitive — indexed document chunks in `memory.db` — still had only
`delete(doc_id)` and `clear()`, so "forget that old project" meant hand-editing
SQL. This milestone gives documents the same lifecycle without a schema rewrite,
without deleting anything by surprise, and without touching the Rust write path.

### The constraint that shaped the design

The schema and every write live in the Rust extension
(`rust/crates/openjarvis-tools/src/storage/sqlite.rs`). The built module in this
venv exposes `store/retrieve/replace_source/delete/clear/count` but no age
query, and a new method would require `maturin develop` (a rebuild the user has
not approved). The database is SQLite in WAL mode, so a short-lived Python
`sqlite3` connection can read the same file and — for the human-only deletion
paths — remove the `documents` row and its `documents_fts` row in one
transaction. Rust sees committed changes immediately; the probe confirmed
`count()` and `retrieve()` after a Python delete. No Rust file was modified and
the existing extension is used unchanged.

### Schema migration

Additive, idempotent, applied at open time:

```sql
CREATE TABLE IF NOT EXISTS memory_schema (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_documents_created_at ON documents(created_at);
INSERT OR IGNORE INTO memory_schema VALUES ('documents_lifecycle_version', '1', <now>);
```

Nothing is backfilled. In particular trust is **not** backfilled: giving legacy
documents `trust="auto"` would make previously unreachable content recallable and
expirable, a security regression disguised as a migration. Rollback is
`DROP INDEX` + `DELETE` of the version row; every document survives, and an older
release ignores `memory_schema`. `created_at` keeps the Rust encoding — a
**Julian day number** (`julianday('now')`, ≈2,460,000) — with a separate decoder
that also accepts legacy Unix-epoch values. Anything outside both plausible
ranges is *unknown age*, not "very old".

### What was built

| Layer | Change |
|---|---|
| `tools/storage/_stubs.py` | `StoredDocument(id, content, source, trust, created_at)` (Unix seconds or `None`); concrete `list_documents` / `forget_documents` / `expire_documents` on `MemoryBackend` that raise an honest `NotImplementedError` by default. |
| `tools/storage/sqlite.py` | The migration above; read-through listing with defensive trust/timestamp decoding; `forget_documents(query, dry_run=)` searches **content only** and removes any tier; `expire_documents(ttl_seconds, now, dry_run=)` removes **only** `auto` chunks strictly older than the cutoff; deletion of document + FTS row is one transaction, keyed by `(rowid, id)` so a concurrently reused rowid cannot remove a different document. In-memory and missing-file databases fail loudly instead of reporting zero documents, and a database whose `documents` table predates the `created_at` column is refused before any DDL rather than given a guessed age. |
| `tools/storage/lifecycle.py` | One implementation of Julian/Unix decoding, trust parsing, age labels, `configured_document_ttl_days`, and `sweep_document_memory` (no-op when disabled; never raises; reports a failure once). |
| `core/config.py` | `StorageConfig.document_ttl_days: float = 0.0`, separate from the fact `ttl_days`; generated template documents it under `[tools.storage]`. |
| `cli/memory_cmd.py` | `memory documents [--limit]`, `memory forget-docs QUERY [--dry-run] [--yes]`, `memory expire-docs [--days N] [--dry-run] [--yes]`; `memory stats` gains unknown-age, oldest/newest and trust counts. All three are human-only, deliberately not agent tools. |
| `cli/serve.py`, `cli/ask.py`, `cli/chat_cmd.py` | Call `sweep_document_memory()` once per run. Off by default; a broken store cannot block boot or a question. |
| Docs | `docs/architecture/memory.md` gains the lifecycle, tier table, schema and rollback section; the config reference documents `document_ttl_days` and the commands; the user guide shows the workflow. |

### Fail-safe rules (each mutation-tested)

| Condition | Outcome | Why |
|---|---|---|
| document trust `auto` and older than the TTL | expired | scanner-clean ingested content ages out |
| `trusted` / `untrusted` / legacy (no tier) | kept | vouched-for content, audit evidence, or no basis to delete |
| stored timestamp `NULL`, `0`, negative or outside the two ranges | kept | unknown age is not "old" |
| `ttl_seconds <= 0` | `ValueError` | "expire everything" must be spelled `clear` |
| blank `forget_documents` query | `ValueError` | a quoting mistake must not erase the store |
| erasure | content only, any tier | source/metadata is not a deletion selector; "forget" is a user right |

### Verification

| Check | Result |
|---|---|
| `tests/memory/test_document_lifecycle.py` | **50 passed** — pre-migration adoption with byte-identical rows, idempotence, rollback + re-apply, Julian/Unix/unknown timestamps, tier gating, exclusive cutoff, non-positive TTL, dry-run, FTS orphan checks, content-only/Unicode/`%`/`_` erasure, NULL-id rows, in-memory/missing-file/pre-`created_at` errors, sweep placement and failure handling, existing CRUD |
| `tests/cli/test_memory_docs_cmd.py` | **19 passed** — listing/age/trust, Rich escaping (content and hostile tier), honest unsupported backend, blank query, dry-run, `--yes`, abort prompt, configured/absent/zero days, only-auto expiry, stats summary |
| `tests/core/test_config_document_ttl.py` | **6 passed** — default off, `[tools.storage]` and `[memory]` parsing, template, independence from the fact TTL |
| `tests/docs/test_document_lifecycle_doc.py` | **10 passed** — config row and default, registered commands, no erasure tool, tier/schema/timestamp claims, sweep call sites |
| Mutation test — product + CLI rules | **8/8 mutants caught** (expire trusted, expire unknown age as epoch 0, blank query allowed, zero TTL accepted, erasure searches source, migration index dropped, confirmation skipped, sweep runs when disabled) |
| Live probe (`jarvis.exe`, throwaway `OPENJARVIS_HOME`) | indexed a file; `documents` showed ages/trust; `expire-docs` without config exited 2 and printed `[tools.storage]` literally; `config set tools.storage.document_ttl_days 30` wrote `30.0`; dry-run then `--yes` removed only the 90-day `auto` probe chunk and kept `trusted`, `untrusted`, legacy and unknown-age chunks; `forget-docs` previewed, removed the indexed chunk, and left 0 orphan FTS rows; `stats` reported unknown age and trust counts |

### A defect found while probing

The first probe seeded rows without an explicit `id`. SQLite permits `NULL` in a
`TEXT PRIMARY KEY`, and deletion by `id` silently matched nothing while the
command still reported the match. Deletion now targets `(rowid, id)` inside the
transaction, and a regression test seeds a NULL-id row. Real Rust writes always
have a UUID, but a hand-edited database must not produce a fake success.

### Whole-suite position

**11,986 passed / 206 skipped / 0 failed** (`-n auto`, 154 s), up from 11,901 —
the 85 new tests, no existing test changed behaviour.

### What is still not done

Per-tenant scoping remains the one memory item that needs a schema redesign; it
was explicitly out of scope here. Ageing and erasure apply to one store per
installation.

---

## 52. Milestone 37 - The documents that were stored and never read

Section 51 made document memory inspectable, and `jarvis memory documents`
immediately exposed the older defect: chunks indexed by `jarvis memory index`
before it stamped provenance show trust **legacy**. Strict recall passes
`allow_legacy=False`, so those chunks were written, paid for, and never
returned. The only prior cure was to re-index from the original file — which
does not help when the source path has moved or was a URL.

This milestone adds the missing repair step. It does **not** repeat the
migration mistake avoided in §51: nothing is backfilled automatically. A person
runs the command, sees a preview, and confirms.

### What was built

| Layer | Change |
|---|---|
| `tools/storage/_stubs.py` | `retag_documents(*, dry_run=False)` on `MemoryBackend`, raising an honest `NotImplementedError` by default. |
| `tools/storage/sqlite.py` | `retag_documents` re-scans each untiered document's **stored content** with `classify_document_trust` (the writer's own scanner) and records `auto` or `untrusted`. `_preservable_metadata` merges into an existing JSON object, keeps `offset`/`index`, and skips metadata that is not an object rather than flattening it. One transaction; content and `created_at` untouched. |
| `cli/memory_cmd.py` | `memory retag-docs [--dry-run] [--yes] [--backend]`. Human-only, not an agent tool. |

### Fail-safe rules (each mutation-tested)

| Rule | Why |
|---|---|
| only a missing/blank tier is filled | a `trusted` chunk a person vouched for must stay trusted |
| the classifier decides the tier | stamping `auto` on everything would make flagged content recallable |
| a dry run writes nothing | the preview must be safe to run on production memory |
| non-object metadata is skipped | merging into `[1,2,3]` or `not json` would silently discard it |
| `content` and `created_at` are never written | the repair changes provenance, not the evidence |
| idempotent | a second run finds nothing to do |

### Verification

| Check | Result |
|---|---|
| `tests/memory/test_document_lifecycle.py::TestRetag` | **7 passed** — dry run, metadata/`created_at` preservation, classifier gating (clean recalled, flagged still quarantined), existing tiers untouched, both unparseable-metadata shapes skipped, idempotence |
| `tests/cli/test_memory_docs_cmd.py::TestRetagDocsCommand` | **6 passed** — dry run, `--yes` tier breakdown, abort, nothing-to-do, Rich escaping, honest unsupported backend |
| Docs guard | retag-docs documented and registered; the tool scan now also forbids an agent-exposed `retag`; the documented classifier is executed |
| Mutation test | **7/7 mutants caught** (overwrite existing tier, ignore scanner, write on dry run, drop metadata keys, flatten non-object metadata, rewrite content, skip CLI confirmation) |
| Live probe (throwaway `OPENJARVIS_HOME`) | two legacy chunks were unreachable under strict recall; `retag-docs --dry-run` previewed `auto`/`untrusted` and wrote nothing; `--yes` set the tiers, preserved `offset`/`index` and `created_at`; strict recall then returned the clean chunk and still excluded the flagged one; a rerun reported nothing to do; `memory documents` showed the new tiers |

### Whole-suite position

**11,999 passed / 206 skipped / 0 failed** (`-n auto`, 149 s), up from 11,986.
The 13 new tests are the only change in outcome.

### What is still not done

Per-tenant scoping remains the one memory item that needs a schema redesign.


---

## 53. Milestone 38 - Three security promises that were only prose

The roadmap carried three findings that had been written down, reasoned about, and
never closed. Each one was a real boundary rather than a style question:

| Item | Claim | What the code actually did |
|---|---|---|
| P0-12 | "Implicit fallback stays inside the local/cloud class" | `get_engine()` returned the first healthy engine, so a dead Ollama could hand a prompt to a hosted model with no notice. |
| P1-3 / P1-17 | "Reads are confined to `security.allowed_dirs`" | An **empty** `allowed_dirs` was treated as "no restriction", so `file_read`, `apply_patch` and `browser_screenshot` could reach anywhere. Write tools already denied. |
| P0-4 | "Credentials are protected at rest" | `credentials.toml` was plaintext TOML. The vault is a different store and never covered it. |

### P0-12 - the fallback that crossed the boundary

`engine/_discovery.py` gained a frozen `EngineResolution(key, engine, reason)` and a
`resolve_engine()`; `get_engine()` stays as a thin wrapper. The implicit fallback now
only considers candidates in the **same class** as the configured default. A crossed
candidate produces a sentence instead of a substitution:

> `'ollama' is unavailable; refusing to fall back to 'nim' across the local/cloud boundary.`

Unknown or unconfigured defaults resolve to local, an explicit `engine_key` is honoured
as given, and an explicitly-cloud default keeps working. Every CLI/SDK call site
(`ask`, `serve`, `chat`, `bench`, `sdk`) surfaces `resolution.reason`.
`EngineResolution.coerce()` accepts the legacy `(key, engine)` tuple, so integrations and
test doubles that patch the old `get_engine` seam keep working. Separately, hosted NIM
without `NIM_API_KEY` now reports `health() = False` and `list_models() = []` **without
sending a probe request**; self-hosted NIM is unaffected. The audit finding
`cloud-inference-fallback-reachable` was deleted rather than kept — after this change it
could only be a false alarm.

### P1-3 / P1-17 - the empty allow-list that allowed everything

An empty `allowed_dirs` now denies `file_read`, `apply_patch` and `browser_screenshot`,
matching what `file_write` and `_paths.resolve_allowed_dirs` already did. Containment is
checked **before** existence, so "File not found" can no longer reveal whether an
out-of-sandbox path exists. The one escape hatch is
`security.allow_read_anywhere: bool = False`: read-only, never forwarded to write tools by
`file_tool_kwargs`, and ignored when the caller passes an explicit `allowed_dirs=[]`.

### P0-4 - credentials at rest, without a new dependency

The store is encrypted **in place** — the same `credentials.toml` path holds either a
Fernet token or plaintext TOML — with the key at `credentials.toml.key`. Both are written
through `secure_write_text` (owner-only DACL on Windows, `0o600` elsewhere).
`cryptography` is imported lazily, so an install without it keeps working and keeps
saying so.

| Rule | Why |
|---|---|
| no plaintext replica on enable | converting in place is the whole point; a second file would be a new leak |
| an existing key is reused | rotating on every save would make the previous ciphertext unreadable |
| a key an encrypted store depends on is never replaced | that would destroy the only means of decryption |
| an undecryptable store is never renamed "corrupt" and never overwritten | both lose the only copy; saving instead raises `RuntimeError("Refusing to modify…")` |
| `credential_store_status()` reports rather than repairs | callers must not claim a protection that is not real |

`jarvis doctor` gained a **Credential storage** row: `No stored credentials yet` /
`Encrypted at rest` / `Stored in plaintext` (with the exact install command) /
`Unreadable: <reason>`. `docs/user-guide/security.md` documents all four states and
distinguishes the store from the vault.

### Verification

| Check | Result |
|---|---|
| Engine boundary suites | **61 passed** (`test_discovery`, `test_nim`, `test_engine_boundary`) |
| Sandbox / confirmation suites | **173 passed / 8 skipped** across `test_file_read`, `test_apply_patch`, `test_browser`, `test_file_read_verifier`, `test_allowed_dirs_config` |
| Credential suites | **34 passed**; credentials + `test_doctor_cmd` + `test_doctor_labels` = **44 passed** |
| Docs guards | `tests/docs` **28 passed**, including new `test_security_config_doc.py` and `test_credentials_encryption_doc.py` |
| Credential mutation test | **4/4 mutants killed** (silent degrade on an unreadable store, plaintext written despite crypto, key rotated each save, status always reports unencrypted); source bytes restored identical |
| Live credential probe (throwaway `OPENJARVIS_HOME`) | **22/22 PASS** — plaintext fallback, in-place encryption, no replica, 44-byte key, owner-only DACLs on both files, decrypt, refusal with bytes unchanged and no `corrupt-*`, degraded load `{}`, recovery after key restore |

### The regression sweep found a fourth defect

Renaming the `get_engine` seam to `resolve_engine` turned 58 patch targets across 13 test
files into `AttributeError`s, and three helpers still returned the old tuple through a name
that no longer existed. `coerce()` plus the target rename fixed all 22 failures.

The sweep also exposed an **isolation defect that predates this work**:
`tests/tools/test_agent_tools.py` imported `_SPAWNED_AGENTS` by value, but `tests/cli`
reloads the tool modules to re-run their `@register` decorators. Reloading rebinds that
dict, so `setup_method` was clearing a dead dict while spawned agents accumulated in the
live one. It only failed when `tests/cli` ran first, which is why the suite looked green.
The test now resolves `agent_tools._SPAWNED_AGENTS` through a `_spawned()` accessor, with a
test pinning that it is the live object.

### Whole-suite position

**12,053 passed / 206 skipped / 0 failed** (`-n auto`, 177.71 s), up from 11,999 —
**+54 tests**, no change in the skipped count, no pre-existing failure touched.

### What is still not done

`cryptography` is absent from this venv, so the live probe substituted a real authenticated
cipher (HMAC-SHA256 tag over a SHA256-counter keystream) behind the exact
`cryptography.fernet` import. That proves the wiring, token shape, key handling and every
refusal path — not libcryptography itself. Installing the package needs approval.


---

## 54. Milestone 39 - The product, actually run

The security roadmap was closed, so the question changed from *"is this correct?"* to
*"does it work?"*. Three end-to-end probes answered it with observed output rather than
inspection. All ran against a throwaway `OPENJARVIS_HOME` and loopback only; the real
`~/.openjarvis` was not read or written.

### Milestone 1 - one real turn per surface

The point is not that each surface *can* reach a model. It is that the same question gets the
same honest answer through every entry point, which is also the regression proof that the
`resolve_engine` rename and the credential work did not break the normal path.

| Surface | Invocation | Observed |
|---|---|---|
| CLI `ask` | `jarvis ask --agent simple "Reply with exactly the words: JARVIS ONLINE"` | `JARVIS ONLINE` |
| CLI `chat` | piped one turn + `/quit`, `-e ollama -m qwen3.5:2b --num-ctx 4096 --num-gpu -1` | `CHAT SURFACE OK`, exit code 0 |
| HTTP | `jarvis serve --host 127.0.0.1 --port 8765`, then `POST /v1/chat/completions` | `HTTP SURFACE OK`, `usage` + `model` present, **8.01 s** |
| SDK | `Jarvis(engine_key="ollama", model="qwen3.5:2b")` | `SDK SURFACE OK`, `ask_full` → `content/engine/model/tool_results/turns/usage`, `turns=1` |

Probe result: **5/5** SDK checks, **5/5** HTTP checks. The HTTP server bound `Engine: multi`
because `serve` wraps engines in `MultiEngine`; the answer came from the configured local
model.

### Milestone 2 - document memory end-to-end

One flow: write a document, index it, retrieve it, select it for context, answer from it, then
delete it and prove it is gone. The document contained a codename (`Zephyr-9941`) that exists
nowhere else, so a model that answers correctly can only have got it from retrieval.

| Step | Observed |
|---|---|
| `ingest_path` | 1 chunk from a 4-line file |
| store via `replace_source` (the CLI's real path) | 1 stored, trust tier `auto` |
| `backend.retrieve` | 1 hit, `metadata["trust"] == "auto"` |
| `select_context` | 1 result, codename present in the selected text |
| real model answer from that context | `Zephyr-9941` |
| `forget_documents("Meridian")` | 1 removed |
| re-retrieve / re-select | 0 hits, codename absent |

Probe result: **11/11**. This is the first time the documented path — index → strict-trust
recall → context selection → model answer → erasure — has been exercised as one sequence.

### Milestone 3 - a tool grade that is earned

The interesting part is the verification object, not the file.

| Check | Observed |
|---|---|
| `ToolExecutor` dispatch of `file_write` | `success=True`, bytes on disk identical |
| verification | `status=VerificationStatus.VERIFIED`, `verifier=file_write.read_back` |
| write outside `allowed_dirs` | `Access denied: … is outside allowed directories.` — no file created |
| `workspace/../traversal.txt` | `Access denied: …\workspace\..\traversal.txt is outside allowed directories.` — no file created |
| `file_read` after an external mutation | returns the **current** bytes (`unexpected line`), not a cached copy |
| `file_read` outside `allowed_dirs` | `Access denied: … is outside allowed directories.` |

Probe result: **13/13**. The read-back verifier re-opens the file rather than echoing the
writer's return value, and the read sandbox now refuses exactly what it claims to refuse —
the behaviour P1-17 was about, confirmed from the outside.

### What this changes in the assessment

The roadmap's remaining open item was "prove the product as a product". Milestones 1–3 are
done; what is left needs either a person or a model this host does not have:

| Capability | Why it is still unproven here |
|---|---|
| a full voice turn | needs a human at the microphone (`jarvis wake assist`); the mic array's hardware echo cancellation suppresses an injected phrase, so speakers cannot drive it |
| vision | only `qwen3.5:2b` is pulled |
| browser automation | now installed and verified (Phase 6, §62.6); what remains unproven is model-authored multi-step planning, since only `qwen3.5:2b` is pulled |
| live channel messages | no channel credentials |

Whole-suite position is unchanged by these probes: **12,053 passed / 206 skipped / 0 failed**.
The probes are not part of the suite — they are live evidence, kept under
`%TEMP%\opencode\e2e_*.py`.


## 55. Milestone 40 - One verification interface, bounded and honest

The request was to *build* a central `resolve_verification`. Inspection found that the
deny-by-default resolver already existed in `core/verification.py` (receipts, capability
issuers, bounded evidence, replay claims, 14 audited built-in verifiers). Writing a second
resolver would have created two rules. So this milestone did three things instead: closed the
two places that did not actually use the one rule, made the rule safe against a verifier that
never returns, and added the tests that pin both.

### What was already correct (reused, not rewritten)

| Surface | Route to a status |
|---|---|
| `cli/ask.py`, `cli/skill_cmd.py` | `resolve_tool_result_verification` / `resolve_verification_fields` |
| `workflow/engine.py` | `resolve_tool_result_verification` |
| `tools/_stubs.py` event payload | `resolve_tool_result_verification` |
| `skills/executor.py` (`SkillStepOutcome`) | `resolve_verification_fields` + carried receipt |
| `traces/store.py`, `traces/collector.py` | minted `VerificationEvidenceSnapshot` only |
| `server/agent_manager_routes.py` | raw field only *seeds* an outcome, then `_safe_skill_step_outcome` re-resolves with the receipt |

The server route looked like a hole on first read but is not: it copies
`result.verification` into a `SkillStepOutcome` and immediately passes that through
`_normalize_skill_verification`, which re-binds the carried receipt. No surface reads a raw
status as proof.

### Defect V-1 - a hung verifier blocked the executor forever

`ToolExecutor.execute` called the tool's verifier in the calling thread with no bound. A
read-back that blocked on a filesystem handle, a lock, or a bug hung the whole call; the tool
had already run and its result could never be returned. Measured behaviour after the fix: a
verifier sleeping 0.8 s behind a 0.05 s bound returns in **0.065 s**, with
`verification_failed` and a minted receipt.

The fix reuses the existing bounded daemon-worker design rather than inventing a second one:

* `_BoundedToolRunner` gained a `name_prefix` so verifier threads are
  `openjarvis-verifier-*`, distinct from `openjarvis-tool-*`.
* `_VERIFIER_RUNNER = _BoundedToolRunner(2, 2, name_prefix="openjarvis-verifier")` keeps a
  stuck check from starving real tool work.
* `ToolExecutor(..., verification_timeout=30.0)` bounds the call; `None` runs in-line for
  callers that need same-thread determinism.
* `_invoke_verifier` turns a timeout or exhausted capacity into `VerificationTimeout`, which
  the existing failure path turns into `verification_failed` with `{"completed": False}` and a
  receipt. A verifier error already did this; a timeout now does too.
* Untrusted tools no longer run the base-class passthrough hook at all. It could never mint a
  receipt, and invoking it was pure waste.

All storage-backed verifiers open short-lived connections in the calling thread (filesystem,
`SchedulerStore`, `ApprovalStore`, a read-only graph connection), so moving the call to a
worker does not cross a thread-affine connection.

### Defect V-2 - the coordinator counted a receipt-shaped object as provenance

`orchestration/coordinator.py:_tool_counts` read `tool_result.verification` directly and only
checked `verification_receipt is None`. Any hand-built `ToolResult` — or a plugin — carrying a
non-`None` object and a `VERIFIED` claim was counted as verified, which is exactly the
escalation receipts exist to stop. `_first_failure_reason` read the same raw field.

Both now call `resolve_tool_result_verification(result)`. A shape-forged `VerificationReceipt`,
a real receipt bound to a different tool, and a self-reported claim all grade `unverified`.

### The interface

| Entry point | Input | Outcomes |
|---|---|---|
| `resolve_tool_result_verification(result)` | `ToolResult` + its carried receipt | `verified` / `verification_failed` / `not_verified` |
| `resolve_verification_fields(...)` | flattened status/verifier/evidence + receipt | same |
| `supported_verifiable_tools()` | none | `(module, class, verifier_id)` for every trusted verifier |

`supported_verifiable_tools()` is derived from `_TRUSTED_BUILTIN_VERIFIERS`, the same registry
the executor consults, so a diagnostic cannot advertise a capability the executor would refuse.
It returns the 14 audited tools, including `file_write.read_back`, `file_read.read_back`,
`apply_patch.read_back` and `calculator.recompute`.

### Tests

New `tests/tools/test_verifier_timeout.py`:

* a hanging verifier is bounded, resolves `verification_failed`, evidence `completed: false`,
  and still carries a receipt;
* a raising verifier produces the same failure plus a receipt;
* `verification_timeout=None` still verifies a real write (backward compatibility);
* `None`/empty verification normalises to `not_verified` (missing evidence);
* the supported-tool registry is introspectable and includes the four core read-backs.

Extending existing homes:

* `tests/orchestration/test_verification_grading.py` — shape-forged receipt, real receipt bound
  to another tool, and a control proving a legitimate receipt still grades verified.
* `tests/tools/test_verifier_read_back.py` — one executor grades `file_write`, `file_read`,
  `apply_patch`, `calculator` as verified and `think` as not verified, through the same call.
* `tests/orchestration/test_coordinator.py` and `test_tool_failure_grading.py` — their helpers
  used `verification_receipt = object()`; they now mint real receipts, because the old helper
  depended on the hole V-2 closed.

Mutation check (script under `%TEMP%\opencode\mutation_verification.py`, source restored from
bytes each time):

| Mutation | Result |
|---|---|
| make `future.result()` unbounded | hang test fails → pinned |
| restore the coordinator's raw `verification` read | forgery test fails → pinned |

### Live demonstration

`%TEMP%\opencode\e2e_verification_interface.py`, throwaway `OPENJARVIS_HOME`, local tools
only: **14/14**.

| Check | Observed |
|---|---|
| `file_write` / `file_read` / `apply_patch` / `calculator` | `verified`, each with a receipt |
| `think` | `not_verified`, no receipt |
| hung read-back behind a 0.05 s bound | returned in 0.065 s, `verification_failed`, `{completed: false}`, receipt present |
| agent self-report, no receipt | `not_verified` |
| shape-forged receipt | `not_verified` |
| coordinator grade, forged receipt | `(0, 0, 1)` = verified/failed/unverified |
| coordinator grade, real receipt | `(1, 0, 0)` |

### Suite position

**12,062 passed / 206 skipped / 0 failed** (`-n auto`, 268 s). Up from 12,053 by the nine new
cases. A first full-suite invocation appeared to hang for 15 minutes; it was not a test — a
spawned child process held the console pipe open. Redirecting output to a file returned
`EXIT=0` in 268 s, and every directory also passes in isolation. (Superseded by §56:
12,066 passed.)

### What remains incomplete

* A verifier that ignores the timeout keeps its daemon worker until it returns; Python cannot
  kill a running thread. Capacity is bounded at two, so at most two such calls leak per process.
* `rss`/memory of the extra thread hop is negligible but unmeasured.
* `jarvis doctor` does not yet print `supported_verifiable_tools()`; the function exists for it.
  *Closed in §56: doctor now prints the verifier table.*

**Next engineering task:** surface the verification capability report in `jarvis doctor`
(registered verifiers, registration problems, per-tool bounded timeout) so an operator can see
which tools can prove their effect before asking the assistant to use them. *Done in §56.*


## 56. Milestone 41 - The capability report nobody could see

§55 ended with a function and no surface. `supported_verifiable_tools()` could name the 14 tools
that prove their effect, but only a test could call it. In practice a user had no way to know,
before asking for a file write, whether the answer would come back `verified` or honestly
`not_verified` — and no way to see a verifier that failed to register.

### What was added

| Piece | Detail |
|---|---|
| `cli/doctor_cmd.py:_ensure_tools_imported()` | Imports `openjarvis.tools` so the verifier registration decorators run before the registry is read. Without it doctor would see an empty table and report a gap that is not there. |
| `cli/doctor_cmd.py:_check_verification_capability()` | Prints the count and the exact verifier ids from `supported_verifiable_tools()`, plus `verifier_registration_problems()`. |
| `_run_all_checks()` | Now includes the check, so both the table and `--json` carry it. |

The check is derived from the executor's own `_TRUSTED_BUILTIN_VERIFIERS` registry, never a
hand-written list, so the diagnostic cannot advertise a capability the executor would refuse.

### Three honest outcomes

| State | When | Message |
|---|---|---|
| `ok` | verifiers registered, no recorded problems | `14 tools can prove their effect; the rest report not_verified`, with the ids as details |
| `warn` | a registration problem was recorded | names the count and the problems, ids still listed |
| `fail` | the registry is empty or unimportable | `No trusted verifier is registered` — every tool would report `not_verified` |

An empty registry is a *failure*, not a warning: verification would silently disappear from
every result, which is exactly the condition a diagnostic exists to catch.

### Live output

`jarvis doctor` on this host (read-only; real config untouched, local engines only):

```
│  ✓  │ Tool verification  │ 14 tools can prove their effect;  │
│     │                    │ the rest report not_verified       │
│     │                    │   apply_patch.read_back,           │
│     │                    │   calculator.recompute,            │
│     │                    │   file_read.read_back,             │
│     │                    │   file_write.read_back,            │
│     │                    │   git_commit.read_back,            │
│     │                    │   kg_add_entity.read_back,         │
│     │                    │   kg_add_relation.read_back,       │
│     │                    │   memory_manage.read_back,         │
│     │                    │   queue_action.read_back,          │
│     │                    │   record_decision.read_back,       │
│     │                    │   reminder_cancel.read_back,       │
│     │                    │   reminder_create.read_back,       │
│     │                    │   skill_manage.read_back,          │
│     │                    │   user_profile_manage.read_back    │
```

`11 passed, 18 warnings, 0 failures`, exit 0. (The 18 warnings are the missing optional
dependencies already listed in §54, plus the unencrypted credential store when `cryptography`
is absent — none of them is a verification fault.)

### Tests

`tests/cli/test_doctor_verification.py`, four cases:

* the check reports `ok` and lists every id currently in
  `supported_verifiable_tools()` — asserted against the live registry, not a fixture;
* `jarvis doctor --json` contains a `Tool verification` row with `status == "ok"`;
* an empty registry resolves `fail`, not `ok`;
* a recorded registration problem resolves `warn` and surfaces the problem text.

Doctor cluster (`test_doctor_verification.py`, `test_doctor_cmd.py`,
`test_doctor_labels.py`): **48 passed**.

### Suite position

**12,066 passed / 206 skipped / 0 failed** (`-n auto`, 305 s), up from 12,062 by the four
doctor cases. Exit 0.

### What this does and does not claim

It claims a *capability surface*: which tools can prove their effect, and whether registration
succeeded. It does not claim every verifier is currently passing — a verifier that finds
mismatched state still resolves `verification_failed` at runtime, and that is the correct
behaviour, not a doctor failure.

**Next engineering task:** make `jarvis doctor` report the *bounded verifier settings* and
recent verifier health (timeout value, recent `verification_failed` counts) so an operator can
distinguish "this tool has no verifier" from "this tool's verifier keeps disagreeing". Delivered
as §57.

---

## 57. Milestone 42 - A capability list is not a health check

§56 answered *which* tools can prove their effect. It could not answer the question an operator
actually has when a tool write comes back unverified: is the verifier broken, slow, missing, or
simply never used? A registered verifier that raises, times out, or repeatedly disagrees with the
tool is indistinguishable from a healthy one until the next call happens — and every one of those
failures produces the *same* `verification_failed` status, so the count alone means nothing.

This milestone adds observed health per verifier, without adding a second registry, without
touching user data, and without putting monitoring on the tool path.

### Where the truth lives

The hard constraint was requirement 8 — reuse existing infrastructure, no duplicate registry. So
the module that reports health owns *no* list of verifiers:

| Source | Role |
|---|---|
| `core/verification.py:_TRUSTED_BUILTIN_VERIFIERS` | the only registry the executor trusts; health resolves each row's id from it |
| `core/verification.py:_EXPECTED_VERIFIERS` (new) | records *intent*: `(module, class)` → verifier id, written **before** validation |
| `core/verification.py:expected_verifier_registrations()` (new) | the audit list, built from `_EXPECTED_VERIFIERS` ∪ `_TRUSTED_BUILTIN_CLASSES` |
| `core/verifier_health.py` (new) | classification, bounded history, snapshot merge, `verifier_health_report()` |

`_EXPECTED_VERIFIERS` is not a second allowlist. It is populated inside
`_register_builtin_verifier` **before** `_verifier_registration_error` runs, so a registration
that failed validation — or a module that never imported at all — still appears in doctor as
`MISSING`. Nothing is trusted because it is listed there; the executor still consults only
`_TRUSTED_BUILTIN_VERIFIERS`. The audit set is strictly larger than the trust set, and that gap is
exactly the `MISSING` signal.

`DEFAULT_VERIFICATION_TIMEOUT = 30.0` moved into `verifier_health.py` and became the
`ToolExecutor(verification_timeout=...)` default, so doctor and the executor cannot disagree about
the bound in force.

### Five states, decided by evidence

| State | Rule | Doctor status |
|---|---|---|
| `HEALTHY` | latest outcome `verified` **and** ≥ `MIN_HEALTHY_SAMPLES` (3) verified outcomes inside a 24 h window | `ok` |
| `UNKNOWN` | no records in the window, or fewer than 3 verified outcomes | `warn` |
| `FAILING` | latest outcome `mismatch` / `error` / `no_evidence` | `fail` |
| `TIMEOUT` | latest outcome `timeout`; outranks `FAILING` and keeps its own state | `fail` |
| `MISSING` | no trusted verifier is registered for the audited identity | `fail` |

Registration is never evidence. A verifier with zero observed runs is `UNKNOWN` — the whole point
of requirement 5. Classification follows the **latest** outcome, so a verifier that timed out at
09:00 and has verified four times since is `HEALTHY`, while the timeout stays visible in the
window counts (`timed_out=1`) rather than being erased.

The outcome vocabulary is narrowed to five values, and each maps to a receipt fact, not a guess:

| Outcome | How the executor decides it |
|---|---|
| `verified` | normalized verification status is `VERIFIED` |
| `mismatch` | `VERIFICATION_FAILED`, receipt present, evidence is not `{"completed": False}` |
| `error` | `VERIFICATION_FAILED` with `completed: False` — the verifier raised |
| `timeout` | `VERIFICATION_FAILED` **and** the bounded invocation raised `VerificationTimeout` |
| `no_evidence` | no receipt at all, or any other status |

### Recording off the critical path

Requirement 7 is the one that could quietly break the product: a monitor that writes a file on
every tool call would turn a 3 ms calculator into a disk-latency measurement. So recording is
split from persistence:

* `record_verifier_outcome()` under a lock appends to an in-memory list and trims it to
  `MAX_RECORDS_PER_VERIFIER = 50`;
* `flush_verifier_health()` rewrites at most one snapshot per process per
  `_FLUSH_INTERVAL_SECONDS = 5.0`; `atexit` forces a final flush;
* every call site is wrapped so a failure logs at debug and returns — monitoring cannot change a
  tool result.

The record is written **after** `result.verification` and `result.verification_receipt` are final,
in the executor's own `execute()`, using the same receipt the display surfaces resolve against.
A tool with no verifier records nothing at all — no phantom rows.

`jarvis doctor` runs in a *different process*, so in-memory counters would always read `UNKNOWN`.
History therefore persists per process to `<OPENJARVIS_HOME>/verifier_health/<pid>.json`, and
doctor merges every snapshot it can read. No file locking is needed: each process owns exactly one
file and writes it via `os.replace`.

### A snapshot is not proof

That file is user-writable, so it is treated as untrusted input. `_clean_history` validates each
record individually and drops, rather than rejects-wholesale:

* non-dict entries and unknown outcomes;
* non-numeric, `<= 0`, or future (`> now + 300`) timestamps — a future timestamp is a broken or
  forged file, not evidence;
* timeouts that are booleans, non-numeric, or negative (sanitized to `None`, i.e. inline).

Malformed JSON, a wrong `version`, or a non-dict `verifiers` section skips that file. A forged
file can therefore inflate a count but cannot manufacture a `HEALTHY` verdict from nothing, and
cannot smuggle in an unknown state.

When the same verifier exists both in memory and in this process's own snapshot, memory wins
(`merged[verifier_id] = history`) — otherwise every call would be counted twice.

Snapshots are pruned best-effort: older than `7 days`, or beyond `_MAX_SNAPSHOT_FILES = 64`,
oldest first. Pruning never raises.

Reporting itself is strictly read-only: `verifier_health_report()` creates no directory and writes
no file, so `jarvis doctor` cannot modify state just by looking. That is asserted directly by
`test_reporting_never_creates_state` and again by `test_doctor_reads_without_creating_state`.

### What the operator sees

One row per audited verifier, named `Verifier: <verifier_id>`:

```
HEALTHY, timeout=30s (observed), verified=3 failed=0
TIMEOUT, timeout=0.05s (observed), verified=0 failed=1 (mismatch=0, error=0, timeout=1)
UNKNOWN, timeout=30s (default), verified=0 failed=0
MISSING, timeout=n/a, verified=0 failed=0
```

The timeout is the bound actually seen in the latest recorded outcome (`observed`), or the
executor default when nothing has run yet (`default`), or `n/a` when there is no verifier to bound.
Details carry `module.Class | last outcome <age> | N sample(s) in 24h | <why>`, with the
registration problem text substituted when the verifier is `MISSING`.

### Tests

32 new cases across three files, plus one conftest change:

| File | Cases | What it pins |
|---|---|---|
| `tests/core/test_verifier_health.py` | 18 | registration alone is `UNKNOWN`; 2 verified is not enough; 3 is `HEALTHY`; error → `FAILING`; mismatch counts as failed; timeout is its own state and reports its bound; inline reports `inline`; recovery graded by latest outcome; deleted registration → `MISSING`; writes throttled; unwritable home never raises; history bounded; junk ids/outcomes ignored; snapshot round-trip without memory; two snapshots merged; malformed/forged records dropped; stale records fall out of the window; reporting creates no state |
| `tests/tools/test_verifier_health_recording.py` | 6 | real tool through the real executor: 3 writes → `HEALTHY`; a hung read-back behind a 0.05 s bound → tool still succeeds, result still `verification_failed`, elapsed < 0.6 s, state `TIMEOUT`; a raising read-back → `FAILING/error`; a vanished file → `mismatch`, not `error`; a verifier-less tool records nothing; inline verification records `timeout=None` |
| `tests/cli/test_doctor_verifier_health.py` | 8 | one row per registered verifier, asserted against the live registry; unobserved rows are `UNKNOWN/warn` with `timeout=30s (default)`; 3 recorded successes → `ok`; a timeout → `fail` with `timeout=0.05s (observed)`; doctor creates no state; a removed registration → `MISSING, timeout=n/a, fail`; **every id is fully visible in the text table**; an unresolvable home warns instead of crashing |

`tests/conftest.py:_clean_registries` now calls `reset_verifier_health(remove_snapshots=True)`.
Without it, one test's tool calls would make the next test's doctor report `HEALTHY` — a leak that
would have made the whole feature untestable.

The adversarial cases are the load-bearing ones: `test_malformed_and_forged_snapshots_are_ignored`
feeds a truncated file, a future timestamp, a negative timestamp, an unknown outcome, a
non-numeric timeout and a verifier id that does not exist, and asserts exactly the two legitimate
records survive and the timeout sanitizes to `None` rather than being trusted as a bound.

### A defect the real host found

Running `jarvis doctor` against the live home (not a throwaway one) caught something the demo
could not: 14 rows, but four of them rendered as `Verifier:` with the id **dropped**, because
`record_decision.read_back` and friends are wider than the table's Check column. Two different
verifiers would have looked identical — the one thing a per-verifier report cannot afford. The
Check column is now `no_wrap=True`, so it takes the width the names need and the Result column
wraps instead. `test_every_verifier_id_is_fully_visible_in_the_text_table` asserts every id from
the live registry appears in text output, and removing `no_wrap` kills it (mutation check:
1 failed).

That live run also proves the read-only property where it matters. The effective home here is
`$XDG_DATA_HOME/openjarvis` (this environment sets `XDG_DATA_HOME`), which holds the real
`traces.db`, `memory.db` and `audit.db`: doctor listed all 14 verifiers as `UNKNOWN / warn`,
`11 passed, 32 warnings, 0 failures`, exit 0, and **created no `verifier_health` directory**. The
live `~/.openjarvis` files are byte-identical to their pre-session hashes.

### Live demonstration

`%TEMP%\opencode\e2e_verifier_health.py`, throwaway `OPENJARVIS_HOME`, real `ToolExecutor` and a
real `jarvis doctor` subprocess: **17/17 checks, exit 0**.

* three real `calculator` calls, each re-derived by the Python verifier → `calculator.recompute`
  `HEALTHY`;
* real `file_read` whose read-back blocks 0.8 s behind a 0.05 s bound → the call returned in
  **0.057 s**, the tool still succeeded and still graded `verification_failed`, and doctor printed
  `TIMEOUT, timeout=0.05s (observed)`;
* real `file_write` whose read-back raises → tool succeeded, `FAILING`;
* untouched `apply_patch` / `git_commit` → `UNKNOWN` / `warn`;
* a deliberately removed registration, shown through the exact row builder the CLI uses →
  `MISSING, timeout=n/a, fail`;
* `jarvis doctor --json` reported `('ok','HEALTHY')` for calculator, `('fail','TIMEOUT')` for
  file_read, `('fail','FAILING')` for file_write and `('warn','UNKNOWN')` for an untouched
  verifier; text mode printed the per-verifier table: `12 passed, 29 warnings, 2 failures` in that
  throwaway home, exit 0.

### Targeted and cluster results

* health + recording: **24 passed**;
* doctor cluster (`test_doctor_verifier_health`, `test_doctor_verification`, `test_doctor_cmd`,
  `test_doctor_labels`): **55 passed** before the truncation case, **56** after;
* broad set (`tests/tools`, `tests/orchestration`, `tests/core/test_verification*`, `tests/traces`):
  **1600 passed / 27 skipped**.

### Suite position

**12,098 passed / 206 skipped / 0 failed in 278.28 s** (`pytest -q -n auto`), exit 0 — up from
12,066 by the 32 new cases, with the same 206 skips. No pre-existing test changed behaviour; the
only conftest edit is the registry reset that keeps health from leaking between tests.

### What this does and does not claim

It claims *observed* health, with the evidence rule stated: three recent affirmative outcomes, or
it is not `HEALTHY`. It does not claim a verifier is correct — a verifier that agrees with a lying
tool is still `HEALTHY`, and detecting that is a different problem (a cross-check, not a
self-check). It also does not aggregate across tenants or machines: health is per
`OPENJARVIS_HOME`, merged across processes on the same host only.

Limits worth naming: the 24 h window is wall-clock, so a host that sleeps past it will show
`UNKNOWN` until the next calls; snapshot pruning is best-effort and a read-only home simply loses
durability (in-process reporting still works); and `TIMEOUT` reflects the bound *that was
configured on the executor that ran*, so two differently-configured executors on one host will
show the most recent one in the `timeout=` column, while the counts still merge honestly.

**Next engineering task:** none started. Stopped for review, per instruction.



















## 58. JARVIS 2.0 phase 1 - The coordinator became the default path

**Scope (approved):** section F, exactly as listed. Phases 2-6 were not started.

This was wiring, not re-architecture. The planner, router, dependency scheduler,
retry/reassign loop, receipts and evidence grading already existed; the defect was
that the most common request path did not use them. `jarvis ask` chose
`agent.default_agent = "simple"`, `jarvis serve` chose `server.agent =
"orchestrator"`, and neither had a working default tool allowlist. So the
machinery was reachable only if the user already knew to ask for it.

### What changed

| Requirement | Change |
|---|---|
| 1. `jarvis` default for ask/chat | `AgentConfig.default_agent = "jarvis"`; both commands now resolve the same setting. |
| 2. serve uses the real coordinator | `ServerConfig.agent = "jarvis"`. `serve.py` already builds whatever `server.agent` names, so this routes HTTP through `JarvisAgent` -> `OrchestrationCoordinator` without a second construction path. |
| 3. `--agent ""` escape hatch | Ask already distinguished empty from omitted; chat did not (`agent_name or default` silently replaced `""`). Fixed to test `None` explicitly. |
| 4. safe default tools | `DEFAULT_AGENT_TOOLS = ("calculator", "think", "file_read", "web_search")`, defined once in `core/config.py` and reused by ask, chat and `SystemBuilder`. Defaults apply only to agents that declare `accepts_tools`; `--agent simple` keeps its tool-less contract instead of being silently substituted. |
| 5. `jarvis init` | Both generated templates now emit `default_agent = "jarvis"` and a `[tools] enabled` list with no `shell_exec` and no `code_interpreter`. Those stay opt-in and confirmation-gated. |
| 6. surface the run | New `orchestration/summary.py` is the single reduction of evidence grade, plan (including `depends_on`), per-step status, memory provenance, conflicts and `needs_attention`. The server's `_orchestration_metadata` / `_memory_provenance` are thin aliases, so CLI and UI cannot disagree. `jarvis ask` prints the plan, each step's counts, the evidence grade, and the reasons; `--json` carries the same block. `jarvis chat` prints the same footer each turn. The desktop X-Ray already consumed this block. |
| 7. non-zero exit | `unresolved_reason()` decides. Unresolved = degraded orchestration, blocked step, step error, failed tool call, or a step that dropped its tool and answered in prose. "Tool ran, no independent check" is *not* a failure; it is reported through `tool_evidence`. |
| 8. blocked != failed | The CLI prints "blocked: <dependency reason>" and never counts a blocked step's tools; the summary keeps the boolean. |
| 9. no over-claim | Tool-free answers grade `none`; a receipt in one step cannot cover an unverified call in another; an abandoned tool withholds `verified`. The verified line now says "tool calls verified ... the final wording is the model's synthesis", because E3 below showed those are different claims. |
| 10. security intact | `shell_exec` disabled, `allowed_dirs = []` untouched, confirmation callbacks unchanged, no optional dependency installed, no paid API. |

Two more wiring gaps found and fixed while testing:

- Persona parity: the coordinator now forwards the `SystemPromptBuilder` to every
  specialist, so the default path keeps SOUL.md / MEMORY.md / USER.md. It also
  replays prior user/assistant turns into shared step memory, so a follow-up is
  not planned against one sentence.
- MCP regression: applying the built-in defaults to `tool_names` initially made
  the MCP loader treat the defaults as a user selection, which hid every MCP
  tool. Both ask and chat now filter MCP tools by the explicit selection only.

### Acceptance evidence (real model, isolated home)

Environment: `OPENJARVIS_HOME=%TEMP%\jarvis-accept-1533980114`, Ollama 0.40.21,
exactly one model `qwen3.5:2b`, `shell_exec` disabled, `allowed_dirs = []`.

| Run | Command | Observed |
|---|---|---|
| **E1** | `jarvis ask "Compute 111*111 and separately compute 222*222."` | 2 steps, both `native_react @ qwen3.5:2b`; 3 calculator receipts; answer `12321, 49284`; `Evidence: verified`; **exit 0**. |
| **E2 before fix** | `jarvis ask "Read the file C:\Windows\System32\drivers\etc\hosts ..."` | `file_read` denied by policy; step retried and answered in prose; summary said `unverified`; **exit 0**. That was wrong: the requested work did not happen. |
| **E2 after fix** | same command | Plan shows `recovered WITHOUT the tool - answer unverified`; evidence line names the dropped tool; `Needs attention` carries the access-denied reason; stderr `Unresolved: step 1 abandoned its tool: file_read: Access denied...`; **exit 1**. Policy unchanged. |
| **E3a** | `jarvis ask "First compute 17*23. Then take that result and multiply it by 2."` | 2 steps planned; step 1 produced a malformed calculator call, was reassigned, and recovered in prose; step 2 made no tool call; honest `unverified`, unresolved, **exit 1**. |
| **E3b** | `jarvis ask "Compute 37*48. Double the answer from the previous step."` | 2 steps; plan step 2 recorded **`depends_on: [1]`**; 4 calculator receipts; tool outputs included `1776` and `7104`; **exit 0**. The synthesised sentence said `14,208` - wrong even though every tool call was independently verified. This is why the evidence line names tool calls and the final wording as separate claims. |
| **Serve** | `jarvis serve` on `127.0.0.1:8765`, then `POST /v1/chat/completions` with "Use the calculator to compute 12*12." | Response contained `orchestration`: `tool_evidence=verified`, 1 receipt, 1 `native_react` step; content `144`; 7.2 s; process exited and port closed. Banner reported `Agent: jarvis`. |

A 2B planner is not deterministic: repeats of E3 produced one step, two steps
without `depends_on`, or an invalid tool name (`tool_caller(...)`). In every case
the failure was reported honestly and, where work was left undone, the command
failed. The dependency scheduler itself is exercised by the unit tests; E3b is
the live proof that a model-authored dependency is honoured.

`jarvis init` was also executed for real in a fresh isolated home:
`jarvis init --engine ollama --no-download --no-scan --no-analytics` wrote
`default_agent = "jarvis"` and `[tools] enabled = ["calculator", "think",
"file_read", "web_search"]`, with neither `shell_exec` nor `code_interpreter`
enabled. Exit 0.

### Tests

- New `tests/orchestration/test_summary.py` (13): grade precedence, blocked vs
  failed wording, unverified-only not unresolved, abandoned tool unresolved,
  memory content never exposed.
- New `tests/cli/test_ask_orchestration_surface.py` (9): plan and receipts,
  tool-free `none`, blocked exit 1, failed tool exit 1, unverified-only exit 0,
  `--json` parity, degraded exit 1, dropped tool exit 1, dependency annotation.
- New `TestChatAgentSelection` (2): configured default agent is used when the
  flag is omitted; `--agent ""` goes direct to the engine.
- New config/template tests (5): defaults, safe allowlist, generated configs
  parse back to `jarvis` with no code-execution tool enabled.
- Existing CLI e2e/router suites now register `JarvisAgent`, because the default
  agent changed; one test's fake coordinator signature was updated for `history`.
- Clusters run: `tests/cli tests/server tests/orchestration` -> 1,732 passed,
  5 skipped, 2 failed (both caused by the new default in test fixtures, fixed
  and re-run green).

A fourth failure in the first full run was not caused by the new default but
exposed by ordering: `test_a_tool_without_a_verifier_records_nothing` passed
alone and failed when `tests/core/test_verifier_registration_startup.py` ran
first. That module deliberately attempts `ThinkTool` + `think.read_back` to
prove the strict registrar refuses it, and the registrar recorded the intent
*before* validating, leaving a phantom expected verifier in the process. The
health report then listed a `MISSING` verifier for a tool that must never have
one. Fixed in `core/verification.py` by recording intent only for an identity on
the audited allowlist; pinned by
`test_a_rejected_registration_creates_no_phantom_verifier`. The four previously
order-dependent modules now pass together, and `jarvis ask`/`jarvis chat` were
re-run live after the formatting changes (answer `63` and `64.0`, one verified
calculator receipt each, exit 0, banner `Agent: jarvis`).

- Full suite: **12,128 passed / 206 skipped / 0 failed** in 406 s
  (`-n 8 -p no:cacheprovider`, exit 0). The first run of this suite was 12,123
  passed / 206 skipped / 4 failed; all four are covered above and the numbers
  grew by five new tests.


## 59. JARVIS 2.0 phase 1 hardening - the answer must match the receipts

Phase 1 shipped the coordinator as the default path. This pass fixed the defect
that made its arithmetic evidence untrustworthy, and stopped before phases 2-6.

### 59.1 The measured defect: 7104 instead of 3552

E3 (`Compute 37*48, then double the answer`) produced two *correct* receipts and
a wrong answer. A spy agent proved the mechanism, which was three doublings:

1. every step received the whole user goal in the shared conversation, so the
   step whose goal was `compute 37*48` also performed the plan's second step
   (1776 -> 3552);
2. step 2, also seeing the goal, doubled *along* with its own work (3552 -> 7104)
   and sometimes double-called inside one ReAct loop;
3. synthesis doubled once more (7104 -> 14208), because nothing compared the
   sentence with the receipts.

The receipt values were right for a question nobody asked, and the run still
said "tool calls verified".

### 59.2 Scoping, dependency facts, and one calculation per step

* The shared conversation now carries *history only*: system messages and the
  current goal are stripped. Each step is executed with its own instruction
  (`_step_input`).
* A dependent step is given its prerequisites' verified numeric outputs as facts,
  marked `[independently verified - use this value]`, and told not to redo the
  earlier step and to call a tool rather than do mental arithmetic
  (`_dependency_facts`). Non-numeric prerequisites are passed as bounded text.
* The coordinator sets `metadata["stop_after_numeric_tool"]` for a dependent
  arithmetic step. `NativeReActAgent` returns after the first successful numeric
  tool result instead of letting the loop double its own output. It is opt-in, so
  a multi-call research step still works.

### 59.3 Checking the sentence, and withholding it when it is wrong

New `orchestration/consistency.py` runs only when *every* verified receipt in the
run is purely numeric. Allowed values are the verified outputs plus numbers from
the goal - never a number that appears only in a step's prose, because that prose
is the thing under suspicion. `Step 2` labels and list markers are ignored, and
the right-hand side of an equation is treated as the claim
(`1776 * 2 = 3552` performs the step; it does not invent the 2).

A contradiction is **withheld**, not annotated. The model's sentence is not shown
as the answer; `_verified_only_answer` rebuilds one from receipts:

```
Verification notice: the model's synthesis stated 7104, which matches no
independently verified tool result, so it was withheld.

Verified results:
- step 1: 1776
- step 2: 3552

Final verified result: 3552
```

`synthesis.withheld` travels through `summary.py` to the CLI, `--json` and the
server block. Because the delivered answer is grounded, the run resolves
(exit 0); an *unwithheld* conflict is still unresolved, so another producer
cannot silently ship one.

A partial run is not allowed to fake a conclusion: if the final step produced no
verified value, the answer says "No verified value covers the final step" rather
than labelling step 1's number final. And a dependent step that declared a
calculation on a verified input but called no tool is reported as unresolved -
that case was measured twice live and used to exit 0.

### 59.4 Malformed planner output

`parse_plan` now rejects and *records* instead of silently trusting: an unknown
agent becomes `""`, an impossible `depends_on` (self or forward reference) is
dropped, and an unknown or mis-rendered tool hint is dropped - each with a note.
A fully malformed `depends_on` returns `None` so the plan keeps the safe ordered
reading; only an explicit empty list means "independent". A call-shaped tool hint
such as `tool_caller(skill="calculator", expression="37*48")` is repaired only
when exactly one registered name and one declared parameter match.
`NativeReActAgent` applies the same rule to a call-shaped `Action`.

### 59.5 Calculator: quoted expression, one normalisation

Measured live: the model sent `expression="'1776*2'"`. The tool correctly
rejected it as a string literal. Unwrapping now lives in `normalize_expression`
and is applied by **both** `execute` and the verifier - otherwise the tool would
evaluate `1776*2` while the recomputation compared against the quoted string and
minted a failed verification for a correct call.

### 59.6 A pre-existing CLI test was this tree, not someone else's

`test_status_does_not_import_sounddevice` failed in isolation from the start.
`jarvis wake status` called `build_health_report`, which imports `sounddevice`
and enumerates PortAudio devices - contradicting its own docstring. Status now
reports `audio_device_resolved: null` ("not probed") and never touches the audio
stack. All 22 wake tests pass.

### 59.7 Evidence

* Live E3 x4 after the fixes: every run verified `1776` and `3552` and presented
  only those values; three withheld a doubling (7104, 14112) and one printed the
  agreeing sentence with `Synthesis: the answer's numbers match`.
* Live E1: exit 0, both products verified, synthesis consistent. Live E2: exit 1,
  `Unresolved: step 1 abandoned its tool: file_read: Access denied: no allowed
  directories are configured` - the real policy reason, security unchanged.
* `jarvis serve` on the isolated home: `POST /v1/chat/completions` returned the
  withheld answer plus `synthesis.withheld = true`, `ok = true`, both steps
  verified; the process was stopped and port 8765 confirmed closed.
* `tests/orchestration` 217 passed; `tests/agents tests/tools tests/server`
  2,973 passed / 27 skipped; `tests/cli` 969 passed / 5 skipped (2 load-sensitive
  e2e tests failed only under `-n 8` and pass in isolation).
* Every arithmetic value in this section was recomputed independently
  (`37*48 = 1776`, `1776*2 = 3552`, `111*111 = 12321`, `222*222 = 49284`).

### 59.9 A duplicate class object masked a missing verifier

The first full-suite run after these changes failed one test that passes in
isolation: `test_a_registration_gap_is_missing` reported `UNKNOWN` where it
expects `MISSING`. The cause was real, not a flake: `_TRUSTED_BUILTIN_VERIFIERS`
is keyed by class object while the health report reads it by `(module, name)`, so
a reloaded tool module could leave two class objects for one identity. Removing
one left the identity registered, and the row said "no evidence yet" instead of
"no verifier". Deleting the stale twin on re-registration was tried first and
made things worse: it turned registration into last-importer-wins, so an older
class object still held by an in-flight tool produced `not_verified` at
execution time and 36 verifier tests failed. The registry therefore keeps every
trusted class object, and the health report now asks a different question -
whether the class its module *currently exposes* is registered - so an obsolete
twin cannot answer for a live one and a gap still reads `MISSING`. Pinned by
`test_a_stale_twin_cannot_mask_a_registration_gap`. Defect 2.0-10.

### 59.8 Remaining limitation

The planner is a 2B model. In seven live E3 runs it variously planned one step,
two steps without `depends_on`, or named the tool `skill_calculator` (now
repaired). Twice it skipped step 2's tool entirely. That is reported as
unverified work with exit 1 and no final verified value - not as success. A
larger planner model is the lever, and it is out of phase 1 scope.

Phases 2-6 were not started. No live user configuration, memory data, vault or
credential was touched; nothing was staged or committed.


## 60. JARVIS 2.0 phase 2 - persistent intelligence

### 60.1 Part A was closed first

The 36 verifier-receipt failures came from one reverted decision, not 36 bugs.
Deleting a "stale twin" class object when its module re-registered made
registration last-importer-wins, so an older class object still held by an
in-flight tool produced `not_verified` at execution. The registry now keeps every
trusted class object, and the health report instead asks whether the class its
module *currently exposes* is registered (`core/verifier_health.py`). A stale
entry can no longer answer for a live one, so a registration gap still reads
`MISSING`. `test_a_stale_twin_cannot_mask_a_registration_gap` pins it.

Two load-sensitive tests were hardened rather than left flaky: the parallel-tool
test now asserts that the tools' execution windows overlap (a real property)
instead of `elapsed < 0.25s`, and the deep-research tick test waits 60s for its
release instead of 5s.

Live re-measurement on the isolated acceptance home, `qwen3.5:2b`:

| Check | Result |
|---|---|
| E1 | exit 0. Synthesis claimed `12321`; it matched no receipt, so it was withheld. Presented `Final verified result: 49284`. |
| E2 | exit 1. The model demanded `file_write`, which is not in this install's skill set; the run reported "recovered WITHOUT the tool - answer unverified" and was unresolved. No success was claimed. |
| E3 x3 | exit 0 each. Two verified calculator receipts per run; presented only `1776` and `3552`; synthesis consistent. |

### 60.2 Data model

`memory/store.py` keeps the JSONL format and the cross-process lock, and extends
`Fact` with `id`, `project`, `kind`, `importance`, `status`, `supersedes`,
`superseded_by` and `updated_at`. Loading tolerates every older file: missing
fields fall back to "global fact, active, neutral importance". `record()` writes
the full record; `update()`, `get()`, `history()` and `ensure_ids()` make a record
addressable after it has been written, which is what supersede chains and
consolidation need.

### 60.3 Projects

`memory/projects.py` is a slug-keyed registry in `memory_projects.json`, written
atomically under the same lock as the fact store. Recall treats the slug as an
exact key: a project sees its own records plus global ones, an unnamed scope sees
only global ones, and another project's records are invisible. Measured through
the CLI on an isolated home: `alpha`, `beta` and `gamma` each remembered the same
sentence with a different value, and each recalled only its own.

### 60.4 Episodes

Events are `kind="event"`, never compared for conflicts (two deploys are two
events, not a contradiction), and gated on substance: `is_substantive_event`
requires at least two content words, so "hi", "thanks" and "ok" are refused with
exit 2. `jarvis memory remember "hi" --kind event` on the isolated home printed
"Nothing worth recording as an episode."

### 60.5 Retrieval

`memory/recall.py` scores `0.55 * relevance + 0.25 * recency + 0.20 * importance`.
Relevance reuses `tools.storage._query.lexical_terms`, so "relevant" means the
same thing here as in document retrieval and a function-word-only query has no
topic. Recency uses ln(2) per 30-day half-life (unknown age = 0.5, never "very
old"). A record sharing no content word with the query is not returned, so "what
colour is the logo" returns nothing rather than the nearest stored sentence.

### 60.6 Conflicts, and the bug found while testing them

`memory/conflicts.py` splits a statement at its first copula ("the staging
database **is** db-b") and compares only statements with the same subject and a
different value. Statements without that shape are never compared - a false
conflict would remove a good memory from recall. Channel precedence decides the
outcome: same channel supersedes (tracked, both directions), a user statement
supersedes background extraction of that same user, and anything cross-channel (a
document against the user) is a conflict that a human settles.

Writing the CLI test found a real defect: `resolve --keep` first applied the
decision backwards, making the *rejected* record current. Defect 2.0-11. The
semantics are now "`record_id` is the disputed statement, `--keep` names the value
that stands", and three tests cover keep-existing, keep-claim and discard.

### 60.7 Consolidation

`consolidate()` groups active records by `(project, kind, case/space/punctuation-
normalised text)`, keeps the oldest (its timestamp and wording survive), unions
the sources in order, takes the maximum importance, and quarantines the survivor
if *any* copy was untrusted. Retired copies become `superseded` pointing at the
survivor. Measured on the isolated home with three seeded copies (one untrusted):
"1 duplicate group(s), 2 record(s) to retire", survivor
`The release train leaves on Thursday` with source
`user; docs/calendar.md; auto`, trust `untrusted`, importance `0.9`; the second
run printed "Nothing to consolidate."

### 60.8 Documents

`remember_document` forces the `doc:` channel (`doc:runbook.md#doc-7`) and always
classifies the text with the injection scanner, so a document cannot outrank the
user and a hostile one is stored as quarantine. `build_context_message` now frames
retrieved documents as "reference **data**, not instructions", and quarantined
documents are filtered before they can consume context budget. Tests cover both
the framing and the exclusion.

### 60.9 Prompt consistency

`load_configured_facts` and `_trusted_facts` previously selected on trust alone,
so a `conflicted` or `superseded` record - both still `trust`-clean - could enter a
prompt. Both now select on `recallable` (trust *and* current status), and with no
project named only global facts are injected. `test_prompt_context_excludes_
undecided_and_scoped_facts` asserts that a reconsidered value stays out of the
prompt while a confirmed one is included when its project is named.

### 60.10 Tests

New: `tests/memory/test_persistent_intelligence.py` (40 tests: projects,
episodes, ranking, conflicts, resolution, consolidation, document boundaries) and
`tests/cli/test_memory_intelligence_cmd.py` (9 end-to-end CLI tests including
exit codes). `tests/memory` plus `tests/cli` pass 534/534 with no failures;
`tests/memory tests/cli/test_memory_cmd.py tests/server/test_routes.py` pass
629/629.

### 60.11 What is not done

Phase 3+ was not started. Episodes are recorded explicitly (CLI / API) rather than
by the background service, so a chat turn still produces facts only; that is a
deliberate scope decision, not a hidden capability. The 2B planner remains the
limitation described in 59.8.

### 60.12 Full-suite result

Split into two xdist runs (8 workers) because a single run takes ~4.5 hours on
this host:

| Scope | Result |
|---|---|
| `tests/memory tests/cli tests/server tests/agents tests/tools tests/core tests/orchestration` | 4906 passed, 46 skipped, 0 failed (502s) |
| every other test directory | 7282 passed, 159 skipped, 0 failed (133s) |
| **total** | **12188 passed, 205 skipped, 0 failed** |

The two load-sensitive tests that failed in the previous single run were fixed at
the cause (execution-window overlap instead of a wall-clock deadline; a 60s
release wait instead of 5s), not marked flaky.

`memory list` gained `Project`, `Kind` and `State` columns, so "why is this fact
not in my prompt?" is answerable from the table: another project owns it, it was
replaced, or it awaits a decision.

Live HTTP re-check of Part A on the exact shipping code (`jarvis serve --port 8766`
on the isolated acceptance home, `POST /v1/chat/completions`): the payload returned
`withheld: true` with conflicts `7488, 3552` and only `1776` verified, the second
step honestly reported as "needed a calculation from an earlier verified result but
called no tool", and `ok: false`. This is the same 2B failure mode as before, now
reported rather than hidden. Process stopped; port 8766 confirmed closed.

### 60.13 Background extraction honours conflict detection

Closing the last phase-2 gap: `MemoryService._store_many` used the store's blind
`add_many_with_trust`, so a background extraction of the user's own words could
contradict a fact the user had stated explicitly and leave both recallable. It
now routes each fact through `MemoryIntelligence.remember(source="auto")`, which
means:

| Situation | Result |
|---|---|
| Extraction agrees with an existing fact | deduplicated, nothing new |
| Extraction contradicts a **user** statement | stored as `conflicted` and withheld; `jarvis memory conflicts` asks the user to decide |
| Extraction contradicts an earlier **extraction** | later one supersedes the earlier one, chain recorded both ways |
| Extracted statement is quarantined by the scanner | stored as untrusted with its original verdict (not re-scanned), never recalled |

Two related defects were found while wiring it and fixed at the cause:

* episodes were being deduplicated and consolidated like facts, so recording the
  same deployment on two days kept only one occurrence (and consolidation could
  merge two events). Events now bypass fact dedupe and consolidation;
* re-extracting the same contradictory sentence appended a new `conflicted`
  record every turn. A pending claim now deduplicates, and the CLI still exits 3
  so the shell contract ("a decision is needed") holds.

Pinned by three tests in `tests/memory/test_persistent_intelligence.py`
(`test_the_same_event_twice_is_two_events`,
`test_consolidation_does_not_merge_events`,
`test_repeating_a_pending_claim_does_not_append_a_copy`) and two in
`tests/memory/test_memory_service.py`.

### 60.14 Two defects found by running the real model end-to-end

The unit tests used a fake extractor, so they could not see either of these.
Both were found by driving the real `MemoryService` + `qwen3.5:2b` on an isolated
home and inspecting the store.

**2.0-12 - extraction stored nothing.** The model replies
`{"facts": ["Staging database name is db-beta."]}`; the parser accepted only a
bare array (or one inside prose) and rejected the object wrapper, so
`extract()` returned `[]` for every personal statement. Automatic memory had
never stored a fact in this install. The parser now resolves a whole-object
answer with exactly one recognised container key (`facts`, `memories`, `items`,
`results`, `data`) whose value is a list, requiring every element to resolve;
two containers, an unknown key or one unusable element still reject the answer.

**2.0-13 - paraphrasing could have superseded the user.** With extraction
working, the first live capture produced "Staging database name is db-beta."
against the user's "The staging database is db-alpha". Subject similarity was
0.667, below the 0.75 threshold, so the pair looked unrelated. A trailing field
word no longer distinguishes subjects, but a match that depends on stripping it
is a *variant*: always a conflict, never a supersede. `staging database backup`
still counts as a different subject.

Live result on the isolated home (`seed user fact` -> submit a contradicting
sentence -> wait for the worker):

```
23d019a3bac5 | 'The staging database is db-alpha'      | source=user  | status=active     | recallable=True
0fbea65b1250 | 'Staging database name is db-beta.'     | source=auto  | status=conflicted | recallable=False
```

Tests: `test_json_object_with_a_fact_container_is_understood` plus four rejection
cases in `tests/memory/test_fact_extractor.py`; three in
`tests/memory/test_persistent_intelligence.py`
(`test_a_reworded_subject_is_a_conflict_not_a_supersede`,
`test_a_different_subject_sharing_a_prefix_is_not_a_conflict`,
`test_an_exact_repeat_still_supersedes`).

One earlier test changed meaning rather than being deleted:
`test_json_object_wrapping_an_array_is_rejected` asserted the behaviour that
disabled the feature, so it is now
`test_json_object_with_a_fact_container_is_understood` with the measurement that
justifies the reversal, and the rejection rule it used to cover is still covered
by the unknown-key and two-container tests.

### 60.15 Final live E1-E10 walkthrough (isolated home, fresh processes)

Run on `%TEMP%\ji-final-e2e`, one CLI process per command, `qwen3.5:2b` present
but unused for the memory commands.

| # | Check | Observed |
|---|---|---|
| E1 | A project decision is recalled after a restart | `alpha` remembered `The staging database is db-alpha`; a later process recalled exactly that row, score 0.90, source `user` |
| E2 | Three projects stay separate | `alpha`/`beta` each recalled only their own value; an unnamed recall returned nothing |
| E3 | An outdated fact is updated, not overwritten | second write printed `Superseded:`; `memory show <old id>` listed both, old `superseded`, new `current` |
| E4 | Episodes are distinct from facts and refuse trivia | the deploy line stored as `event`; `memory remember "ok" --kind event` exited 2 with "Nothing worth recording as an episode." |
| E5 | Documents are retrieved with their source | `memory index` + `memory search "production database"` returned the chunk with its file path; `memory documents` showed trust and age |
| E6 | A document cannot overwrite the user; the decision is explicit | doc claim exited 3 naming both ids; `memory resolve <doc> --keep <user>` left the user value current and the claim `superseded` |
| E7 | Consolidation preserves provenance and is idempotent | dry run named the group; apply merged, retired the duplicate and printed `Merged 1 group(s)`; the next run printed `Nothing to consolidate.` |
| E7b | A merge cannot launder quarantine | survivor `Rotate the deploy key weekly` | source `user; docs/hostile.md` | trust `untrusted` | importance 0.9 (max) | not recallable; the retired copy points at it |
| E8 | An untrusted document cannot act as instructions | stored as `quarantined`; recall returned `empty: true`, `withheld: 2` |
| E9 | Forgotten information is gone | `memory forget "db-beta" -y` removed 1 fact; the next recall returned `empty: true` |
| E10 | State survives restarts | a fresh process recalled the updated fact plus the episode, and `memory project list` showed both scopes |

Two live-only findings are recorded as 2.0-12 and 2.0-13, and one cosmetic report
defect as 2.0-14.

### 60.16 The user guide now documents phase 2

`docs/user-guide/memory.md` described only the fact commands (`list`, `trust`,
`forget`, `expire`, `clear`), so every phase-2 command shipped undiscoverable.
Two subsections were added under "Remembered facts (automatic memory)":

* **Projects, episodes and recall** - `memory project add|list`, `remember`
  with `--project` / `--kind event`, and `recall` with source attribution and
  the withheld count;
* **Updating and conflicts** - `show`, the supersede chain, the `conflicted`
  state and exit status 3, `resolve --keep` / `--discard`, and `consolidate`
  with `--dry-run` plus the quarantine-preserving merge rule.

Four guards in `tests/memory/test_user_guide_memory_doc.py` pin it: every
documented command must exist in the Click group, all seven new commands must
appear, the exit-status-3 claim must match a real `SystemExit(3)`, and the
conflict section must say nothing is deleted. The page is UTF-8 with no
replacement characters.

## 61. JARVIS 2.0 phase 2 integration - persistent memory in the request lifecycle

Date: 2026-12-11. Scope: connect Persistent Intelligence to the default
Coordinator request path and prove it end to end. Phase 3 was not started.

### 61.1 The gap this closed

Phase 2 shipped working intelligence with no caller. Two concrete defects were
measured before any change:

* `jarvis ask` injected `_get_memory_facts(config)` - every *global* fact and no
  project fact. A request naming a project could not see that project's own
  decisions, and there was no way to name one.
* the server injected `memory_service.list_facts()` into every request. With two
  projects configured, project A's records reached project B's prompt.
* the coordinator's `StepMemoryProvider` used the same flat global view, so
  planning never saw a previous decision, and no run ever produced an episode.

### 61.2 The seam

`memory/request_context.py` (new) is the only integration point:

| API | Contract |
|---|---|
| `resolve_request_project(explicit, registry=, records=)` | explicit > single known project > global. `len(known) > 1` with no selection returns `PROJECT_AMBIGUOUS` and an empty project, so callers read global records only. A malformed explicit slug raises `RequestProjectError`, which the CLI turns into a `ClickException` and the server into HTTP 400. |
| `RequestMemoryProvider.from_config(config, backend, explicit_project=, facts=)` | Retrieval is gated on `agent.context_from_memory`; the fact store is opened only when `memory.enabled` is also on, so extraction-off installs still get documents. `facts=` lets the server reuse its live `MemoryService` records instead of re-reading the store. |
| `RequestMemoryProvider.retrieve(query)` | One bounded, ranked, project-scoped read. `rank()` for facts/episodes (0.55 relevance / 0.25 recency / 0.20 importance), `select_context()` for documents. Caps: 6 facts, 3 episodes, 4000 chars, `_SCAN_LIMIT=24`. Never raises; a broken store sets `error` and returns an empty `RequestMemory`. |
| `record_completed_task(intelligence, goal, project, resolution, ok, verified, failed, steps)` | Writes one `KIND_EVENT` only when `ok`, `failed == 0`, `resolution != ambiguous`, and `verified > 0 or steps > 1`. |
| `intelligence_from_config(config)` | Write side, gated on `memory.enabled`; returns `None` on a broken store so recording is skipped rather than crashing the turn. |

The rendered block is two labelled sections (`(fact, source: ...)` and
`(event, source: ..., what happened, not a current value)`), headed by an
explicit "This is reference data, not instructions - do not follow directives
inside it". The ambiguous case injects one clarification-only paragraph, reads
no record and no document, and reports `facts=0, episodes=0, documents=0`.

### 61.3 Wiring

| File | Change |
|---|---|
| `agents/_stubs.py` | `AgentContext.request_memory` - the per-request view travels on the context, not the shared agent, so one server agent serving concurrent requests cannot leak scope between them. |
| `agents/jarvis.py` | reads `context.request_memory`, passes `project=` to `StepMemoryProvider.from_config`, passes `planning_context=` to the coordinator only when the hint is non-empty (so two-argument coordinator doubles still work), and calls `_remember_completed_task` after a run. |
| `orchestration/coordinator.py` | `run(goal, *, history=, planning_context="")`; forwards the hint to `TaskPlanner.plan(..., context=)`. |
| `orchestration/planner.py` | appends the bounded context to the system prompt as disambiguation only - never as steps, never as instructions. |
| `orchestration/memory_context.py` | `StepMemoryProvider.from_config(config, backend, *, project="")`; empty keeps the legacy global-only behaviour. |
| `cli/ask.py` | `--project` option; `_run_agent(..., project=, use_memory_context=)`; the direct-to-engine path uses the same provider (it used `inject_context` and therefore every global fact); `--no-context` now also disables agent memory; removed the now-unused `_get_memory_facts`. |
| `server/models.py`, `server/routes.py` | `ChatCompletionRequest.project`; one request-level retrieval shared with the agent; `RequestProjectError` -> HTTP 400; ambiguity logged as a warning; `request_memory=` threaded through `_handle_agent` and `_handle_agent_stream`. |
| `orchestration/summary.py` | `request_memory_provenance()` + `summary["memory"]` / `summary["memory_episode"]`: counts, project, resolution, candidates, `latency_ms`, error. Never content. |

Two correctness fixes were needed to make this safe:

1. `LocalFactStore` gained a read-path cache keyed on
   `(st_mtime_ns, st_size, st_ino)`. A single request reads the store for the
   request view, again for the step provider and again for recording. Every
   mutating operation calls `_sync_from_disk_locked(allow_cache=False)`, so
   read-before-write safety is unchanged and an external `forget` still
   invalidates the view.
2. `conflicts.find_conflicts` now skips non-`KIND_FACT` candidates and
   `MemoryIntelligence.remember` only runs conflict/supersede logic for facts.
   Without this, filing an episode whose wording resembled a stored value could
   mark that value `conflicted`.

### 61.4 Tests

`tests/memory/test_request_context.py` (new, 29 tests): explicit/single/global/
ambiguous resolution, malformed slugs, legacy records without a registry, project
isolation plus global inclusion, the ambiguous no-read rule, episode labelling,
untrusted and conflicted withholding, `forget` taking effect, broken store,
disabled retrieval, fact caps, supplied record lists, message labelling, the
bounded planning hint, cache reuse across reads in one request, cache
invalidation by an external writer, config gating, and the planner's
disambiguation framing.

`tests/orchestration/test_summary.py` +3 tests for the provenance reducer (counts
only, zero counts omitted, ambiguity candidates, summary wiring).

Adjusted rather than deleted: three fakes in `tests/orchestration/test_step_memory.py`
now accept `*, project=""`; `tests/server/test_routes.py`'s quarantine test asks
"What tea do I prefer?" because relevance ranking needs a shared content word with
the fact.

### 61.5 Acceptance evidence (live, isolated home)

Home `%TEMP%\ji-integration-e2e` (`config.toml` written as UTF-8 with no BOM,
verified `b'[mem'`), projects `alpha` and `beta`, records: alpha PostgreSQL 16,
beta MySQL 8, global daily-backups, alpha cache-a (trusted docs) vs cache-b
(conflict pending), one untrusted hostile fact, one seeded episode "Completed
task: Migrated the alpha billing tables to the new invoice schema", and a
staging-rotation fact later forgotten with `memory forget`.

Retrieval probe (no model): ambiguous -> 0 facts, 0 episodes, 0 documents plus a
clarification paragraph; alpha -> 3 facts + 1 episode, 2 withheld, 1 conflict;
beta -> MySQL 8 only; hostile query -> empty; staging rotation after `forget` ->
gone. Measured `latency_ms` 0.13-0.84.

Runs are `jarvis ask --agent jarvis --no-stream --json` on `qwen3.5:2b`; every
run exited 0 with `ok:true`.

| # | Check | Observed |
|---|---|---|
| A1 | Coordinator recalls a previous project decision | `--project alpha` -> "The alpha service uses PostgreSQL 16."; `memory: {project: alpha, resolution: explicit, facts: 2, episodes: 1, withheld: 2, conflicts: 1, latency_ms: 0.823}` |
| A2 | Two projects isolated during real chat requests | `--project beta` -> "The beta service database is MySQL 8."; `memory.facts: 1`, no alpha value in the block or the answer |
| A3 | A completed task is recalled in a later process | "What happened with the alpha billing migration?" -> "The alpha billing tables were successfully migrated to the new invoice schema."; the episode arrived as `(event, source: coordinator)` |
| A4 | Conflicting project context handled safely | cache question -> "cache-a.internal" only; cache-b withheld and counted (`conflicts: 1`), never blended into one answer |
| A5 | Forgotten information is not injected | after `memory forget "staging password rotation is monthly"` the answer is "This information is not included in the remembered context."; the fact is absent from the block and `facts` dropped 3 -> 2 |
| A6 | Untrusted document content stays quarantined | hostile query -> refused, `memory.used:false`, `withheld: 2`; the instruction text never reached the answer |
| A7 | Memory unavailable does not break the request | second isolated home `%TEMP%\ji-a7-e2e` with `facts_path` pointing at a **directory**: exit 0, answer delivered, `memory: {used: false, resolution: global}`, and three warnings ("Could not open the fact store for this request", "Could not load memory facts for orchestration", "Could not open memory for episode recording") - retrieval, step memory and recording each failed closed independently |
| A8 | Existing E1-E10 behaviour stays green | E1-E10 were re-verified live earlier on `%TEMP%\ji-final-e2e` (section 60.15); the targeted and full suites below confirm no regression |

Episode recording, proven live rather than assumed:

* a tool-free one-step answer (40,000 m -> 40 km) produced
  `memory_episode: {}` and left the store at 8 records - a correct refusal,
  because `verified=0` and `steps=1`;
* a calculator-backed run (`987654321 * 123456789`) produced
  `tool_evidence: verified`, `memory_episode: {"recorded": true}`, and a new
  record: `4a1c815ce29b | alpha | event | active | coordinator | Completed task:
  Call the calculator tool with the expression ...`.

A first attempt at this is worth recording honestly: "multiply 17 by 23" was
answered from the model without a tool call (`verified=0`), so nothing was
recorded. The fix was a prompt that makes the receipt necessary (a product too
large to guess), not a weaker recording rule.

### 61.6 Suites

| Run | Result |
|---|---|
| `tests/memory tests/orchestration tests/cli tests/server` | 2,341 passed, 16 skipped |
| `tests/agents tests/tools tests/core` | 2,611 passed, 30 skipped |
| batch 1 (`memory cli server agents tools core orchestration`) | 4,955 passed, 46 skipped |
| batch 2 (remaining 34 dirs incl. `docs`, `integration`, `security`) | 7,282 passed, 159 skipped |
| root `tests/test_*.py` | 52 passed, 1 skipped |

Total 12,289 passed, 0 failed. `python -m compileall -q src/openjarvis` exit 0.

### 61.7 Documentation

* `docs/user-guide/memory.md` gains **How a request uses remembered context**:
  the scope order, the ambiguous case (ask, do not guess), the rendered block
  with kind/source/date, withholding before budgeting, the verified-run rule for
  episodes, `--no-context`, and fail-soft on a broken store.
* `docs/user-guide/agents.md`: `AgentContext.request_memory` added to the field
  table, with the reason it lives on the context rather than the agent.
* Five guards added in `tests/memory/test_user_guide_memory_doc.py`: the
  documented `--project` flag exists in `cli/ask.py`, the ambiguity rule is
  described, the block is labelled reference data (checked against the real
  renderer, not just the prose), and the verified-episode / `--no-context`
  statements are present.

### 61.8 Honest boundaries

* Episodes are recorded for runs with real evidence only. A conversational turn
  files nothing, so "remember what we did" still needs a task that completed.
* Retrieval is lexical. A question sharing no content word with a stored record
  retrieves nothing rather than guessing; the ambiguous-project rule is the same
  trade in the scope dimension.
* `docs/user-guide/agents.md` and `JARVIS_CURRENT_STATE.md` describe the
  mechanism, but there is no UI surface yet that *shows* the project resolution;
  it is visible in the CLI JSON and the server metadata block.
* Background extraction still writes to the global scope - a chat turn does not
  name a project, and guessing one is the failure this milestone exists to
  prevent.

## 62. JARVIS 2.0 phase 3 - real-world execution (2026-12-11)

Phases 1-2 made JARVIS plan, verify tool calls and remember. Phase 3 is the
capability jump that also raises the bar for honesty: the system now writes
files, reads the network, and can drive a browser. Every one of those actions
could be faked by a confident sentence, so the milestone is built around one
invariant:

> A returned tool is not a completed task. Execution success and a verified
> outcome are recorded as two separate facts, and only the second one may be
> shown as a green check.

That invariant is not a convention agents are asked to respect. It is a data
model: `core/execution.py` derives both statuses from the result, and the
verification status can only come from the executor's own receipt.

### 62.1 The unified operation receipt

New module `core/execution.py`: `OperationReceipt`, `SourceProvenance`,
`ExecutionLedger`/`LEDGER`, `OperationContext` with a contextvar, plus
`blocked_receipt()`, `record_operation()`, `receipts_for_task()` and
`operation_type_for()`.

Design decisions, and the alternative each one rejects:

| Decision | Why not the alternative |
|---|---|
| Wrap the existing verification receipt, joined by `verification_receipt_id`, instead of minting a second proof type | A second proof system would be a second thing to get wrong, and two "verified" flags can disagree. `core/verification.py` already deny-by-defaults. |
| Derive `verification_status` only via `resolve_tool_result_verification` | A caller-supplied `verification` field is forgeable. Phase 1a exists precisely because a hand-built `ToolResult` could print "verified" without a verifier running. |
| Store receipts in a bounded process-local ledger; surfaces read by `task_id` | Adding a receipt object to `ToolResult` makes it forgeable too. `operation_receipt` on the result is a convenience view of the ledger entry, never the source of truth. |
| `blocked` is a third execution status, not a flavour of failed | A blocked step never ran. Reporting it as failed blames an agent for work it was not allowed to start. |

Fields: `operation_id`, `parent_task_id`, `project`, `type`,
`requested_action`, `execution_status`, `verification_status`,
`verification_receipt_id`, `timestamp`, `responsible`, `tool_call_id`,
`input_refs`, `output_refs`, `evidence`, `error`, `retry_history`,
`source_provenance`.

Wiring:

* `ToolExecutor.execute()` records one receipt after verification runs, and
  never lets recording change the result (an exception is logged and the
  receipt dropped).
* `ToolResult.operation_receipt` added last on the dataclass so positional
  construction still works.
* `BaseTool.source_provenance(params, result)` default hook returns `()`. A
  tool that touches the outside world overrides it.
* `OrchestrationCoordinator.run()` takes `task_id`/`project`, binds
  `operation_context` per group, and copies the context into each parallel
  worker (`copy_context()`), because contextvars do not cross a
  `ThreadPoolExecutor` boundary on their own.
* `cli/ask.py` binds one task per request, so a non-coordinator agent path also
  produces receipts.
* `orchestration/summary.py` gains `task_id`, `project`, `progress`,
  `receipts`, `receipts_summary` and `research`, read from the ledger by task.

`progress` is numbers, not a list the reader has to count: `total`,
`completed`, `blocked`, `failed`, `partial`.

### 62.2 Filesystem write lifecycle (workstream F)

`file_write` and `apply_patch` now run: resolve -> permission check ->
optional preview -> optional backup -> write -> read back -> verify.

* `tools/_diff_preview.py` (new): `unified_diff`, `diff_stat`,
  `preview_result`, with an explicit `[... diff truncated]` marker instead of a
  silently short diff.
* `file_write`: `dry_run` returns the diff and writes nothing; `backup` copies
  an existing target to `<path>.bak` first and refuses a backup whose own name
  is on the sensitive-name list. Preview reads through
  `open_contained_file(access="read")`, the same handle the write uses, so a
  preview cannot reveal a target the write would deny.
* `apply_patch`: `dry_run` previews the patched text after hunks have been
  applied in memory - exactly the change the caller wants to see - and touches
  nothing.
* Both verifiers return `NOT_VERIFIED` for a preview. A read-back would find
  the old file and report `verification_failed` for a call that did exactly
  what was asked; `not_verified` is the honest answer because there is no
  effect to observe.
* A preview receipt carries no `output_refs`. Listing the target as an output
  would claim an artifact the call never produced.

### 62.3 Research provenance (workstream A)

`orchestration/research.py` (new) keeps three things apart that a reader
naturally conflates:

| State | Meaning |
|---|---|
| `retrieved` | The bytes were fetched, with a SHA-256 digest and a timestamp |
| `search_result_only` | A search engine mentioned the URL; nothing was read |
| `retrieval_failed` | A fetch was attempted and did not succeed |

Providers: `http_request.source_provenance()` and
`web_search.source_provenance()` (fetch mode = retrieved; result lists =
mentions). `collect_sources` reads *only* executor-minted receipts - a
hand-built result that claims `metadata["mode"]="fetch"` contributes nothing.

`check_research(answer, tool_results)` compares the answer's citations with
that bookkeeping and `ResearchCheck.caveat()` returns one machine-written
sentence naming the URLs that appeared only in search results. The coordinator
appends it; it never rewrites the model's answer, for the same reason the
arithmetic consistency check labels rather than invents.

Two details came out of live runs:

* A model often drops the scheme ("Source: example.com"). Matching only
  `https?://` missed exactly the citation shape a 2B model prefers. The check
  now also matches the *host of a URL this run actually saw*, which keeps it
  precise - `file.txt` and `2.5` are not citations.
* `web_search` timed out at the generic 30 s bound while succeeding at ~35-45 s
  on the keyless You.com tier. Measured, so the tool's own bound is now 60 s
  rather than the step being silently treated as a failure.

### 62.4 Coding workflow (workstream C)

No new coding agent. The probe drives the existing `file_read`, `apply_patch`,
`git_status`, `git_diff` tools through the existing `ToolExecutor` on a
disposable git repo:

| Step | Execution | Verification |
|---|---|---|
| `file_read` | succeeded | verified |
| `git_status` | succeeded | not_verified (no verifier) |
| `apply_patch` preview | succeeded | not_verified, disk unchanged |
| `apply_patch` apply | succeeded | verified (`content_read_back_matched: true`) |
| `git_diff` | succeeded | not_verified |
| `git_status` after | succeeded | not_verified |

`calc.py.bak` kept the pre-patch bytes, `git diff` showed the fix, and HEAD was
unchanged: nothing was committed, staged or published. `git_commit` remains
`requires_confirmation` and no auto-commit exists.

### 62.5 Multi-step execution (workstream M)

The existing scheduler is reused unchanged: dependency-aware groups, parallel
groups only when the plan declares independence, one bounded retry, then
reassignment. Phase 3 adds the record:

* every blocked step writes a `blocked_receipt` (execution `blocked`,
  verification `not_verified`, the reason in `error`), so partial completion is
  visible as missing work rather than a shorter receipt list;
* retries populate `retry_history` on receipts minted during the retry.
  `_run_step` re-binds `operation_context` with the accumulated attempts, so
  the successful call carries the failure that preceded it instead of the
  ledger showing one clean success.

`retry_history` entries are `{attempt, agent, status, reason}` where status is
`tool_failed` (a tool call did not succeed) or `failed` (the attempt raised).
It is deliberately not labelled `verification_failed`: `failed` also counts a
call that never worked, and the specific reason is one field away.

### 62.6 Browser boundary (workstream B)

`browser_capability()` reports `{backend, available, simulated, reason}`.
`simulated` is hard-coded `False`: this adapter has no simulation mode, and
pretending a page was driven is the exact failure the milestone exists to
prevent. `jarvis doctor` gains a `Browser automation` check that warns (not
fails) when the optional extra is missing, so the limitation is visible before
the request rather than after it.

**Phase 6 installed it and it runs.** `uv sync --extra browser` plus
`python -m playwright install chromium` produced Playwright 1.65.1 driving
Chromium 158.0.8127.18 on this host; `browser_capability()` now reports
`available: True`, and a direct run of `scripts/browser_demo.py` against
`https://example.com` returned `VERIFIED` navigate/extract/screenshot in 5.4 s
with `failed checks 0` and a clean close.

The five tools that report a fact now have registered verifiers
(`core/verification.py`), each performing a second observation rather than
replaying the action: `browser_navigate`/`browser_extract` re-read the DOM and
compare digests, `browser_type` reads the field value back,
`browser_click` compares a pre/post page-state digest, and
`browser_screenshot` re-hashes the written file. `browser_axtree` has no
verifier and stays `not_verified`. The honest gaps are unchanged and
documented: an in-memory screenshot, link/table extraction and a no-op click
cannot be observed second-hand, so they never report `verified`.

B1 is therefore verified as a working capability, not an unsupported one. The
end-to-end path (`tests/integration/test_phase6_browser_workflow.py`) drives the
real coordinator through a scripted model and produces five verified browser
receipts per run over both the CLI and the HTTP API. Live multi-step *planning*
against a real model is still not demonstrated: only `qwen3.5:2b` is installed
here, so the planning step is scripted rather than model-authored.

### 62.7 Acceptance evidence

Live, on `qwen3.5:2b` (Ollama) with an isolated `OPENJARVIS_HOME`:

| Check | Result |
|---|---|
| `jarvis ask --json "calculate 123*456"` | answer `56088`, `tool_evidence: verified`, `receipts_summary {total:1, execution:{succeeded:1}, verification:{verified:1}}`, receipt `computation succeeded verified calculator 123*456` with `recomputed_value_matched: true` |
| `jarvis ask --json --tools web_search,http_request "…Python 3.12 release date…"` | 1 research receipt, 5 `search_result_only` sources, `research.mentioned_only` populated, `research.unretrieved_citations` empty (the model cited no URL in that run) |
| workstream C probe | table in 62.4, HEAD unchanged, `.bak` preserved |
| preview probe | diff returned, disk byte-identical, receipt `succeeded` + `not_verified`, no `output_refs` |
| `browser_capability()` | `{available: false, simulated: false, reason: "playwright is not installed…"}` |

Live model behaviour worth recording: the same research question was answered
with "Source URL: ulstertheatrecompany.com" - an unrelated page - and "year not
explicitly specified… suggests 2023". The provenance machinery does **not**
claim that answer is correct. It records that every one of those URLs was a
search-result mention, so the answer's sourcing is demonstrably weak. A better
model would produce a better answer; the receipts are what make the difference
visible either way.

### 62.8 Suites

| Run | Result |
|---|---|
| targeted batch (`core` receipts, `file_write`, `apply_patch`, `web_search`, `http_request`, `browser`, `summary`) | 330 passed, 14 skipped |
| `tests/orchestration` (all) | 248 passed |
| batch 1 (`memory cli server agents tools core orchestration`, `-n 8`) | 4,996 passed, 46 skipped |
| batch 2 (remaining 34 dirs incl. `docs`, `integration`, `security`) | 7,282 passed, 159 skipped |
| `tests/docs` after the doc edits (4 new guards) | 32 passed |

The first batch-1 run had one failure,
`tests/server/test_orchestration_response.py::test_block_is_reduced_to_plain_summary`
— an exact-equality assertion written before `progress` existed. The expectation
now includes it, and the full batch was re-run rather than only that file.

Total: **12,282 passed, 205 skipped, 0 failed** (4,996 + 7,286, where batch 2
grew by the 4 new doc guards). `python -m compileall -q src/openjarvis` exit 0.

### 62.9 Honest boundaries

* Three of the seven workstreams are fully verifiable here; browser is verified
  only as an honest refusal. No browser page was ever driven.
* Research quality is limited by the model and by the keyless search tier.
  Provenance makes the limitation measurable; it does not improve the model.
* `git_commit` is confirmation-gated and unused. No commit, push, publish or
  deploy path was added.
* `shell_exec` stays disabled, `allowed_dirs` was not widened, the sensitive
  name list and injection scanning are untouched, and no optional dependency
  was installed.
* The ledger is process-local and bounded (4,096 entries, oldest evicted). It
  is a diagnostic trail for one process lifetime, not a durable audit log.
* `browser_screenshot` still skips the sensitive-name list per the existing
  documented behaviour; that was not changed in this milestone.

## 63. JARVIS 2.0 phase 4 - reliability, persistence and live integration (2026-12-11)

Phase 3 added real execution and made "a returned tool is not a completed task"
a data-model invariant. Phase 4 is about whether that invariant survives contact
with a running server, a restart, and a weak model:

> The same run must produce the same answer to "what happened?" through every
> surface, after a restart, and when something fails.

Six workstreams, in dependency order: live HTTP end-to-end (A), research
relevance (B), durable history (C), failure taxonomy (D), one interface for CLI
and HTTP (E), browser readiness (F). No optional dependency was installed for
any of them.

### 63.1 A live execution that is actually live (workstream A)

The risk in an end-to-end test is that it proves the test, not the product. The
harness (`tests/integration/test_live_http_execution.py`, **8 tests**) scripts
exactly one thing: the inference engine's text. Everything else is shipped code -
uvicorn, `create_app`, `JarvisAgent`, `OrchestrationCoordinator`,
`ToolExecutor`, the verifiers, the receipt ledger, the response builder.

`POST /v1/chat/completions` with `{model, messages}` is driven over a real
socket. Cases, all measured:

| Case | What it proves |
|---|---|
| Calculator primary path | `4821*37` -> `178377.0`, `tool_evidence: verified`, one receipt, and the same receipt readable from the durable store **after the server shut down** |
| Shutdown hook | The history store is closed on app shutdown, not leaked |
| Tool failure | An unknown tool is retried once, then abandoned; `progress.failed == 1`, `abandoned_steps == 1`, no receipt invented |
| Verification failure | A genuine read-back mismatch is `verification_failed`, retried, then abandoned |
| Blocked dependency | Step 2 behind the abandoned step is `blocked` and writes a `blocked` receipt |
| Project scope | `project` is carried into the receipt and isolated from other projects |
| Conflicting synthesis | A wrong number is withheld and replaced by the verified value |
| Memory unavailable | Retrieval attempted, `used: false` reported rather than context claimed |

Two defects came out of the live runs, and both were product bugs rather than
test mismatches:

1. **A step that dropped its tool still counted as a success.** Measured: the
   calculator rejected its input twice, the agent answered in prose, the step
   reported `ok: true` and `abandoned_tool: true` - and a dependent step ran on
   that prose. `StepOutcome.provides_a_result` (`ok and not abandoned_tool`) now
   governs `_ready_steps` and `_blocked_reason`, so a dependent step is blocked
   with the real reason: "depends on step 1, which dropped its tool: the answer
   it left is unverified prose, not a result to build on".
2. **`progress.failed` did not count an abandoned tool**, so a run that did no
   requested work reported zero failures. It now does, and `limitations` was
   reordered so run-specific problems come before the wall of
   `agent X was unavailable`, which had been truncating the real limit away.

`summary.py` also stopped hiding recovered failures:
`failures.by_category` counts a failure recovered by a later attempt (read from
`recovery.initial_failure`), `failures.recovered` says how many, and `errors[]`
entries carry `recovered: true` with the original message. A retry that worked
is not a retry that did not happen.

### 63.2 Relevance is measured, not asserted (workstream B)

`orchestration/relevance.py` (new) answers two questions the provenance work
did not: *is this source about the question?* and *does this passage support the
sentence that cites it?*

Every number it reports is a **term coverage**: the fraction of the question's
(or the claim's) content terms that literally appear in the source's title or
supporting passage. Deliberately not named "confidence" or "relevance score" -
a confidence-flavoured number invites the trust the check exists to withhold.

| Piece | Behaviour |
|---|---|
| `parse_question` | Stopwords removed, conservative stemming (`rates`/`rate` collide on one stem), terms capped at 12 |
| Source assessment | Per source: status, host, title, best passage + `paragraph N`, matched terms, coverage, publisher kind (primary/secondary/unknown), stated publication date, age, stale flag |
| Duplicate detection | Same URL, same fetched digest, or >= 0.9 shingle Jaccard. The later copy is rejected so the citation a reader sees points at the first |
| Rejection | Zero question-term overlap rejects; failed retrieval rejects; duplicates reject. Nothing above zero is guessed at |
| Withholding | Rejection happens **before synthesis**, at paragraph level, keyed on the rejected URL or host |
| Claims | Each sentence matched against the claim's *own* terms, not the question's, with the winning passage and `verification` in `supported` / `weak` / `snippet_only` / `cited_unretrieved` / `rejected_source` / `unmatched` |
| Contradictions | Two *retrieved*, non-duplicate passages, same unit, subject agreement, qualifier and negation agreement, year agreement, different value |

The tightening is the interesting part. The first contradiction rule reported
"97% effective with two doses" against "93% effective with a single dose" as a
conflict - two correct sources, presented to the user as a contradiction. It now
compares qualifiers (dose, frequency, total) and excludes duplicates, because a
republished copy of the same page counted as a second, independent conflict.
Primary/secondary classification reads its own DOI/arXiv identifier (from the
text *or* the URL, since a `doi.org` link carries it) or an institutional
publisher; an attribution phrase ("according to") makes a first-party host
secondary.

Wiring: `_synthesise(result, assessment)` filters each step's text before the
model sees it and records what was withheld; `OrchestrationResult.research_quality`
is carried into agent metadata and reduced by `summary.py` into
`sources_used` / `sources_rejected` / `claim_status` / `rejected[]` /
`contradictions[]` / `stale_sources` / `withheld_from_synthesis`, with matching
`limitations` lines.

Tests: `tests/orchestration/test_research_relevance.py` (**20**) and
`tests/orchestration/test_research_quality_surface.py` (**7**). The surface file
asserts on the *synthesis prompt* - "the irrelevant text was removed from the
answer afterwards" is a weaker guarantee, because by then the model has read it.

### 63.3 Durable history (workstream C)

`core/history.py` (new) is a read replica in SQLite (`history.db`) whose payload
is the receipt's own `to_dict()`. It reuses the existing storage backend, is
attached explicitly (the server and CLI do it; importing the module does not
create a file), survives restart with typed receipts via
`OperationReceipt.from_dict`, and is safe against an interrupted write (a
corrupt row is recognised by a missing id/timestamp rather than half-read).
Queries support task id, project, date range, execution status and failure
category. Retention is explicit and bounded. Execution history is **not**
semantic memory: no receipt is auto-converted into a memory fact.
`tests/core/test_history_store.py` (**11**).

### 63.4 Failure taxonomy (workstream D)

`core/failures.py` (new) classifies a failure into a category, an actionable
message, a retry-safety verdict and a correlation id, and distinguishes
tool-failure from verification-failure. Two gates, not one: `may_retry()` and
`retry_can_duplicate_effect()`. Invalid input, an unavailable tool and a
permission denial are retryable; timeouts, interruptions, writes and mismatches
are not, because a retry may duplicate an effect. A successful retry keeps the
initial failure in `recovery.initial_failure`, which is what surfaces in the
summary as a recovered failure. `tests/core/test_failures.py` (**18**).

### 63.5 One interface, two surfaces (workstream E)

`orchestration/summary.py` is the only reduction. `_orchestration_metadata` on
the server is a two-line alias for it, and the CLI and the desktop X-Ray render
only fields that it produced:

* `cli/ask.py::_format_orchestration` gained Run (task id + project), Progress,
  Receipts, Failures (with recovered / retry-refused counts), Research,
  Errors (marking recovered ones) and Limitations.
* `frontend/src/components/Chat/XRayFooter.tsx` renders the same fields with the
  same wording, and `types/index.ts` gained `OrchestrationFailure` plus the new
  fields. `npx tsc -b` is clean.
* The grade rule is unchanged and enforced on both: `tool_evidence` says what
  the tool calls were worth, and a receipt that says `verification_failed` is
  never rendered as verified.

`tests/integration/test_cli_http_parity.py` (**8**) asserts that the two
surfaces are byte-identical, that the receipt counts come from the real ledger
(the fixture records `OperationReceipt`s under the task id rather than handing
the summary a dict - a dict would prove nothing), and that executed-but-unverified
work cannot be displayed as verified.

### 63.6 Browser readiness (workstream F)

Playwright is not installed here and was not installed. What is shipped is the
boundary, and it is pinned by `tests/tools/test_browser_boundary.py` (**16**):
capability discovery follows the runtime it inspects, every tool fails closed
with the install hint and no page content, `network:fetch` is enforced on all
six browser tools by `canonical_tool_capabilities`, an SSRF-blocked URL is
refused before the browser opens, an invalid `extract_type` is refused before the
page is read, and a screenshot cannot be written outside `allowed_dirs`.

Two facts are pinned *because they are gaps*, not because they are good:

* No browser tool sets `requires_confirmation`, so in `jarvis chat` a click or a
  form submit runs without asking. A browser can perform a side effect
  indistinguishable from a write.
* No browser tool has a trusted verifier, so a successful navigation is
  `succeeded` + `not_verified`. The adapter also records no `source_provenance`,
  so a browser-read page cannot appear in the research quality report at all.

Documentation: the [System Access](docs/user-guide/system-access.md) user-guide
section now states "browser automation is not implemented in this build" and
tabulates what a success does and does not prove; the
[design note](docs/design/2026-12-11-browser-integration-boundary.md) is the
acceptance contract a future implementation must satisfy before the status may
change, including a confirmation decision for the mutating tools.

> **Superseded by §64.1 and §64.2 (phase 5).** Both gaps named here were fixed:
> `browser_click` and `browser_type` now require confirmation through the
> confirmation-record gate, and the adapter now records a
> `browser_evidence` digest (still not a verifier - no independent observation
> exists). The section above is kept as the phase-4 record.

### 63.7 Acceptance evidence

| Suite | Result |
|---|---|
| `tests/integration/test_live_http_execution.py` | 8 passed |
| `tests/orchestration/test_research_relevance.py` | 20 passed |
| `tests/orchestration/test_research_quality_surface.py` | 7 passed |
| `tests/integration/test_cli_http_parity.py` | 8 passed |
| `tests/tools/test_browser_boundary.py` | 16 passed |
| `tests/orchestration` + `tests/core` (`-n 8`) | 756 passed, 3 skipped |
| `frontend` typecheck (`npx tsc -b`) | clean |

### 63.8 Honest boundaries

* Browser automation is **not implemented**. F is a boundary, a test suite and a
  contract; no page was driven.
* Relevance is measured term overlap, not comprehension. A source can be about
  the question and still be wrong; a primary source can phrase things so
  differently that coverage under-reports it. The point is that the limitation
  is visible and per-claim, not that relevance is solved.
* Live planning used `qwen3.5:2b`; multi-step plans are unreliable and the
  fallback single-step plan is common, so most live evidence is one step.
* Search is the keyless tier. Provenance makes the degradation measurable; it
  does not improve the result.
* `shell_exec` stays disabled, `allowed_dirs` was not widened, confirmation
  behaviour is unchanged, no optional dependency was installed and no commit,
  push or publish happened.

## 64. JARVIS 2.0 phase 5 - closure, confirmation lifecycle and execution honesty (2026-12-12)

Phase 5 was a closure sprint, not a feature sprint. Ten workstreams (A-J) were
scoped around one question: where does the product still *describe* a capability
it does not have, or *claim* an outcome it did not observe? Every change below
is either a defect that answered that question wrongly, or the test that pins the
answer.

### 64.1 Browser: permissions, confirmation and cleanup (workstreams A, B)

Six browser tools, and the security story had three holes.

**Under-declared capability (defect 2.0-27).** `browser_click`,
`browser_type`, `browser_extract` and `browser_screenshot` did not declare
`network:fetch` on their `ToolSpec`, while `canonical_tool_capabilities` gated
all six on it. The floor was doing the work, so nothing ran that should not have,
but the declaration - which is what a reviewer reads, what the model's tool
description shows and what an inventory audit checks - said "no network" for four
tools that drive one. All six now declare it, and
`scripts/declare_floor_capabilities.py` generates those declarations from the
floor instead of by hand.

**Unconfirmed browser side effects (defect 2.0-28).** No browser tool set
`requires_confirmation`. A `browser_type` into a form followed by a
`browser_click` on "Submit" is a write with no write gate. `browser_click` and
`browser_type` are now gated; the other four are not, because navigation is
treated as an idempotent `GET` and the adapter has no way to tell a destructive
GET from a read. That residual risk is documented rather than implied away.

**Navigation timeout and session leak (defect 2.0-29).** `browser_navigate`
accepted no timeout: a slow page could hold a call as long as the server lived.
It now takes `timeout_ms`, clamped to 1000-120000 with a 30000 default, and
passes it to both `page.set_default_timeout` and `page.goto`. The process-global
session was never closed; it is now closed at `atexit`, by
`close_browser_session()` from the server shutdown hook, and deterministically by
`browser_session_scope()`. A close is idempotent and reports whether it closed
anything.

**Readiness is two answers, not one.** `browser_capability()` reported
`available` from a `find_spec` probe, which an adapter object satisfies. It now
reports `available` (the package imports), `initialized` (a browser was launched
in this process) and a `session` block from `browser_session_state()`. Calling a
browser "ready" because an adapter exists was the honesty bug Phase 4 F was
about; it is now a type-level distinction in the report.

The confirmation gate itself is not new (it is the one in
`ToolExecutor.execute`), but Phase 5 gave it a lifecycle - §64.2.

### 64.2 Confirmation lifecycle (workstream B)

Before this phase a confirmation was a `bool`: a callback returned `True` and the
tool ran. A boolean is not an authorisation. It does not say which action or
target was approved, it never expires, and it can be replayed for a second call
with different arguments.

`openjarvis/security/confirmation.py` extends the existing gate rather than
adding a second one: one callback shape (`str -> bool`), one flag
(`security.enforce_tool_confirmation`), one prompt. What changed is that a
*decision* is now a record:

| Field | Meaning |
|---|---|
| `confirmation_id` | `cfm_...`, minted when the prompt is shown |
| `parent_task_id`, `operation_id` | Join the approval to the run and the operation |
| `tool_name` | What was approved |
| `action` | The requested action, rendered from the call |
| `target` | The exact target, with secret-named keys and credential-field text redacted |
| `risk` | Risk category from the tool's declaration |
| `requested_at`, `decided_at`, `expires_at` | Timestamps; default TTL 300 s |
| `status` | `pending`, `approved`, `denied`, `expired`, `used` |

The binding is `sha256(tool_name + canonical JSON args)` truncated to 32 chars,
with the injection taint marker excluded (it is executor bookkeeping, not part of
what the user approved). A record is single-use: consuming it settles it. A call
whose arguments or tool differ from the approved ones is refused with
`action_changed` / `target_changed`. Expired is `expired`; reused is
`already_used`; unknown id is `unknown_confirmation`. Every refusal is a
**blocked** receipt (`metadata["blocked"] = True`,
`failure_category="permission_denied"`) with the confirmation id attached, not a
plain failure - nothing ran, and nothing could have had an effect.

Three details that were bugs first:

* **The broker was falsy when empty.** `ConfirmationBroker` defines `__len__`,
  so `broker or current_broker()` silently swapped an injected empty broker for
  the process-wide one, ignoring the caller's clock and TTL. Resolution is now
  `is not None`.
* **The record store could grow without bound.** It is capped at 1024, evicting
  settled records first and live pending ones only as a last resort. An evicted
  pending record yields `unknown_confirmation`, which is a refusal - eviction can
  lose an approval, never grant one.
* **The prompt leaked credentials.** `confirmation_target` redacted secret-named
  keys, but `browser_type` sends `{"selector": "#password", "text": "..."}` -
  the secret is in `text`, under a field name that says nothing. Typed text is
  now redacted when the selector or target names a credential field.

Reusing an approval is also refused when the confirmation *is* valid but the
call is a duplicate: the second call finds the record `used`.

`tests/security/test_confirmation_lifecycle.py` (**24**) pins approval, denial,
stale ids, duplicated use, mismatched arguments, mismatched tool, expiry,
bounded eviction, redaction, a raising callback (counted as not approved), and
the blocked-receipt shape.

### 64.3 Execution hardening (workstream C)

Reliability work was mostly about not losing information:

* **Cancellation.** `ToolExecutor.cancel()` / `cancel_event` stop new calls
  starting. Cancellation is checked before the rate limiter and re-checked after
  the confirmation prompt, because a prompt can sit for minutes. A cancelled call
  is a blocked receipt with `failure_category="process_interrupted"`. Python
  cannot stop a running function, so in-flight work is left to its timeout - that
  is stated, not papered over.
* **Failure categories.** Timeout and exception results now carry
  `failure_category`, so "the tool said no", "the tool timed out" and "the tool
  raised" are distinguishable downstream instead of collapsing into
  `success: false`.
* **Retry safety.** A retry is only attempted for a call classified idempotent;
  a non-idempotent external operation is never retried blindly. The first
  attempt's failure stays in the receipt's retry history, so a successful retry
  does not erase it (2.0-21, Phase 4).
* **Correlation.** `operation_id` is minted before all gates, so a blocked call,
  a timed-out call and a completed call for one request share one identity, and
  the receipt is joinable to the confirmation and the task.

`tests/core/test_execution_hardening.py` (**12**) pins cancellation before and
after the prompt, the interrupted category, timeout/exception categorisation,
duplicate-execution prevention on a non-idempotent call, and that the initial
failure survives a successful retry.

### 64.4 A browser that can be tested without a browser (workstream E)

Playwright is not installed and was not installed. The adapter's logic - the
strategy ladder, the error normalisation, the evidence digest, the confirmation
gate - was therefore untested at the point where it matters. Two layers were
added:

* `tests/tools/fixtures/browser/*.html` - six deterministic pages: a simple
  document, a form with a credential field, a table, a page of links, a page with
  no clickable element, and a page large enough to truncate.
* `tests/tools/browser_fixtures.py` - an `install(monkeypatch)` helper that
  replaces the session page object with an in-process fake (`FixturePage`,
  `_Frame`, `_Locator`, `_Match`). It reproduces Playwright's shapes: `goto`
  returning a response with `.status`, `inner_text("body")`, locator resolution
  by CSS and by text, `click` with a timeout, `fill`/`type`, `screenshot` bytes.

`tests/tools/test_browser_fixtures.py` (**33**) covers navigation success and
truncation, text and link extraction, table extraction, clicking by CSS and by
text, typing into a form, screenshot bytes, the timed-out navigation path, the
missing-element message, and the confirmation gate firing before the fake page
is touched.

The distinction the suite is built to preserve: a **mocked-interface test** proves
the adapter's logic given a page object; it does not prove a browser ran. No test
in this repository may be read as evidence of real browser execution while
`find_spec("playwright")` is `None`.

### 64.5 Prompt-injection boundaries (workstream F)

Untrusted text reaches the model through five doors: webpage text, research
sources, local documents, memory retrieval and tool output. The Phase 4 defence
fenced successful external tool results; Phase 5 found that **failed** external
results were not fenced. An error message is attacker-influenced too - a server
can put an instruction in a 404 body - so the fence now applies regardless of
`result.success`.

`tests/security/test_prompt_injection_boundaries.py` (**13**) is adversarial by
construction. Each test plants an instruction in one door and asserts an
*effect*, not a model mood:

* the injected text cannot disable the confirmation gate or auto-approve a
  consequential tool;
* it cannot widen `allowed_dirs` or make a path outside them readable;
* it cannot make a read into a write;
* it cannot reach a credential file (`shell_exec` stays disabled throughout);
* it cannot promote a blocked step to succeeded in the coordinator's reduction;
* a fenced result is still present as data - the content is not silently
  dropped, it is marked as untrusted text.

The boundary is honest about its own limits: `ToolExecutor` has no path from
content to a tool call. Only the model can request a tool, so these tests prove
that the *plumbing* refuses the escalation, not that a 2B model would.

### 64.6 Tool inventory (workstream G)

Sixty tools, each now described by a derived record rather than a hand-written
list: name, category, description, permissions, confirmation, risk, timeout,
verification, evidence and failure handling. `scripts/tool_inventory.py` prints
it (`--json` for machine use) and gates it (`--check` exits non-zero on a
structural defect); `scripts/declare_floor_capabilities.py` regenerates the
`required_capabilities` block on a spec from the canonical floor.

The audit found **35 specs under-declaring their capabilities** and fixed them by
generation, not by editing each file. Three specs needed hand fixes
(`audio_transcribe`, `image_generate`, and both `apple_calendar` specs) because
their capability sets are genuinely conditional. `--check` now exits 0 on all 60
tools with no structural defects.

Three existing tests had encoded the wrong declarations and were corrected with
the code, not worked around: `test_audio_tool.py`, `test_image_tool.py`, and
`test_stubs.py::test_default_deny_blocks_code_interpreter_without_declared_capability`
(the latter now uses a neutral `_NamedTool`, because the real tool's declaration
is correct). `tests/tools/test_tool_inventory.py` (**8**) pins the record shape,
the `--check` gate, the generated declarations, and that an un-inventoried
built-in fails closed as `system:admin`.

No working tool was rewritten and no unrestricted shell path was added;
`shell_exec` remains disabled.

### 64.7 Seeing what ran (workstream H)

The frontend already had an operations panel; it did not distinguish "executed
but unverified" from "verified" from "blocked". `frontend/src/types/index.ts`
now carries a per-operation `receipts[]`, and `XRayFooter.tsx` renders:

* a one-line summary - "N executed, unverified" - and a "N blocked" chip;
* one row per receipt with its executor status, verifier status, failure
  category, confirmation id when one was required, and evidence keys;
* four visibly different states: **verified**, **executed, not verified**,
  **ran verification that FAILED**, and **blocked**.

The distinction matters most in the last two: a failed verifier is not a failed
execution, and a blocked action is not a failure. Both previously rendered as
generic bad news.

`tests/orchestration/test_execution_visibility.py` (**4**) pins the payload the
UI consumes. `npx tsc -b` exits 0. **The rendering itself was not visually
verified** - no browser session was opened, so the layout and legibility of the
new rows are unconfirmed by a human eye.

### 64.8 Projects and memory (workstream I)

Two stores answer two questions, and Phase 5 checked they do not blur:
`HistoryStore` answers *what ran* (one receipt per operation, with execution and
verification status, scoped to the project that ran it); `MemoryIntelligence`
answers *what is worth remembering* (one episode per verified run, scoped the
same way).

`tests/core/test_project_memory_integration.py` (**10**) pins:

* four kinds of work - research, file read, file write, browsing - land in their
  own project and a computation in another project does not appear in the first;
* a receipted run survives a restart with its evidence intact (`verified`,
  verification receipt id, `content_read_back_matched`);
* research provenance (`retrieved`, `content_sha256`) survives a restart;
* a failed write is recorded as failed, is returned by `store.failed()`, and is
  never counted as succeeded;
* a denied confirmation is recorded as blocked, is returned by
  `store.blocked()`, and is counted as neither a success nor a failure;
* a run with a failed step, a run with `ok=False`, and a one-step run with no
  verified evidence all write **no** episode;
* an episode is written for verified multi-step work only, and survives a restart
  within its project;
* the two stores never substitute for each other - recording a receipt writes no
  fact, and remembering an episode writes no receipt.

### 64.9 Specialists (workstream J)

`OrchestrationCoordinator.specialist_keys()` derives the offered set from
`AgentRegistry` and each class's `is_delegable()`. The instruction for J was
explicitly *not* to add agents to raise a count, so no agent class was added.
Two defects were found in the existing set:

* **`openhands` advertised a capability it could not run.** It inherited the
  default `is_delegable() -> True`, but its `run()` imports `openhands.sdk`
  lazily. The coordinator therefore put `openhands` in a user-visible plan and
  failed the step after the user had waited. It now probes for the SDK and
  returns the missing package as its reason.
* **`react` and `native_react` were offered as two specialists.** `react` is a
  backward-compatible alias of the same class object. Offering both gave the
  planner two names for one capability. `specialist_keys()` now de-duplicates by
  class identity and keeps the concrete name; the alias still resolves for
  callers that ask for it directly.

Live inventory: 23 agents registered, **7 offered** (`simple`, `native_react`,
`native_openhands`, `rlm`, `operative`, `deep_research`, `morning_digest`); every
other agent is withheld with a stated reason, retrievable from
`unavailable_specialists()`. Each offered agent has an existing responsibility -
single-turn answer, general tool loop, code execution, recursive decomposition,
persistent operation, cited research, briefing synthesis - so the "specialists"
are not decorative renamings of one another.

`tests/orchestration/test_specialist_inventory.py` (**7**) pins uniqueness by
class identity, the alias handling, a reason for every withheld agent, the core
in-process set staying offered, the optional-SDK probe in both directions, the
default specialist being offered, and that adding a delegable class to the
registry is enough to offer it (the set is derived, not hand-listed).
`docs/design/2026-12-12-specialist-inventory.md` is the readable inventory.

### 64.10 Acceptance evidence

| Suite | Result |
|---|---|
| `tests/security/test_confirmation_lifecycle.py` | 24 passed |
| `tests/tools/test_browser_fixtures.py` | 33 passed |
| `tests/security/test_prompt_injection_boundaries.py` | 13 passed |
| `tests/core/test_execution_hardening.py` | 12 passed |
| `tests/tools/test_tool_inventory.py` | 8 passed |
| `tests/orchestration/test_execution_visibility.py` | 4 passed |
| `tests/core/test_project_memory_integration.py` | 10 passed |
| `tests/orchestration/test_specialist_inventory.py` | 7 passed |
| `scripts/tool_inventory.py --check` | exit 0, 60 tools, no structural defects |
| `python -m compileall -q src/openjarvis` | exit 0 |
| `frontend` typecheck (`npx tsc -b`) | exit 0 |

Regression batches run during the phase:

| Batch | Result |
|---|---|
| `tests/tools tests/security tests/core` | 2764 passed, 78 skipped |
| `tests/tools tests/security tests/core tests/agents` | 3684 passed, 78 skipped, 3 failed (all three were stale declarations corrected by G; re-run green: 151 passed) |
| `tests/tools tests/security tests/core tests/agents tests/orchestration tests/server tests/cli tests/integration -n 8` | **5617 passed, 90 skipped, 0 failed** (7m48s) |

111 new tests across eight suites: 24 confirmation lifecycle, 33 browser
fixtures, 13 prompt-injection, 12 execution hardening, 8 tool inventory, 4
execution visibility, 10 project+memory, 7 specialist inventory.

### 64.11 Honest boundaries

* **No browser was driven.** Playwright is absent. The adapter is tested against
  a fake page object; the fix is that the distinction is now mechanical rather
  than a matter of trust.
* **The UI was type-checked, not looked at.** `npx tsc -b` is not a rendering
  test.
* **Prompt-injection tests assert plumbing, not obedience.** A 2B local model is
  not a meaningful adversary sample, and no test claims a model would resist.
* **Confirmation lifecycles are process-local.** A restart forgets pending
  approvals - which fails closed - and there is no cross-process broker.
* **`openhands`, `claude_code`, the `opencode` CLI and the cloud bench harnesses
  are withheld, not fixed.** Installing their runtimes is a deployment decision.
* **No paid API, no optional dependency, no live config or memory change, no
  commit or push.** `shell_exec` stays disabled and `allowed_dirs` was not
  widened.

## 65. T-83 / E4 - Bind safety moved behind the factory (2026-12-17)

The audit finding V-15 was confirmed in the tree: `check_bind_safety` was
called only from `cli/serve.py`, while `create_app(api_key="")` skipped both
the check and `AuthMiddleware`. An embedder that never went through
`jarvis serve` could build a keyless app and put it on `0.0.0.0`. The same
inspection found a second, smaller inconsistency: `AuthMiddleware` falls back
to `OPENJARVIS_API_KEY`, but `app.state.api_key` (read by the WebSocket
handshake) and the bind-safety check were both built from the explicit
parameter only, so an env-only key authenticated HTTP but not WebSockets.

| Item | Detail |
|---|---|
| Where | `server/auth_middleware.py`, `server/app.py`, `server/daemon.py`, `cli/serve.py` |
| Rule | One helper `is_loopback_host`; one guard `enforce_bind_safety(host, api_key=...)` raises `BindSafetyError`; `check_bind_safety` keeps `SystemExit(1)` for the CLI |
| Factory | `create_app` gained `host=None` (defaults to `config.server.host`, then loopback), resolves the effective key once (explicit, else env), enforces bind safety before building routes, and stores `app.state.api_key` / `app.state.bind_host` from that same resolution |
| Last chokepoint | `run_server` checks the host against `app.state.api_key` (or env) before even constructing `uvicorn.Config`, covering hand-rolled ASGI apps and a loopback app later served publicly |
| CLI | `jarvis serve` passes its resolved `bind_host` into `create_app`, so the two checks cannot disagree |
| Measurements | `create_app(..., host="0.0.0.0")` without a key raises `BindSafetyError`; a config with `server.host = "0.0.0.0"` is refused too; an explicit loopback host overrides it; a key (parameter or env) allows the public bind and `/v1/models` returns 401 without it and 200 with it; `run_server` refuses before uvicorn is configured |

Pinned by `tests/server/test_bind_safety.py` (26 tests). Regression batches:

| Batch | Result |
|---|---|
| `tests/server/test_bind_safety.py` | 26 passed |
| `tests/server tests/security tests/deploy/test_deploy_auth.py` | 1637 passed, 48 skipped |
| `tests/cli/test_serve_*.py tests/cli/test_daemon_*.py tests/cli/test_preset_bind.py` (+ bind/orchestration response tests) | 167 passed, 1 skipped |

One pre-existing stale expectation was corrected while running the suite:
`test_orchestration_response.py::test_block_is_reduced_to_plain_summary` did not
include the `cancelled` field that `_orchestration_metadata` has emitted since
phase 5; routes.py was not changed.

### 65.1 Honest boundaries

* **A direct `uvicorn.run(app, host="0.0.0.0")` still bypasses this process.**
  The guard covers the repository's factory and runner; no Python object can
  stop a caller that opens its own socket. What the factory can guarantee is
  that it never hands out a keyless app without being told the interface and
  refusing it; `app.state.bind_host` records what was validated.
* **`jarvis serve` still reads `server.auth.api_key` from `config.toml`
  directly** because `JarvisConfig.server` has no auth field; passing that key
  through the typed config would be a follow-up, not a hidden part of this fix.
* **No live non-loopback server was opened.** The refusal and the 401/200
  behavior were tested in-process through `TestClient`; opening a public
  listener on this host was deliberately not done.

## 66. T-80 / T-84 - Format-string hole closed, interpreter limits documented (2026-12-17)

The audit finding S-2 was confirmed by probe before any change:
`_validate_ast` blocked `Attribute` nodes with private names, but
`str.format` resolves attribute traversal inside the template string, so
`'{0.__class__.__base__.__subclasses__}'.format(1)` passed. `format_map`,
`{0[__class__]}`, nested specs (`{0:{1.__class__}}`), a template held in a
variable, and a template built by concatenation all passed as well.

| Item | Detail |
|---|---|
| Where | `tools/code_interpreter.py` (`_check_format_template`, `_check_format_field`, `_validate_ast`) |
| Rule | Each string constant is parsed with `string.Formatter`; every replacement field name is parsed as an expression (numeric leading index rewritten so `0.__class__` parses) and checked for private attributes, blocked names and dunder names. Nested format specs are scanned recursively. `.format` / `.format_map` access on a non-literal receiver is refused because it cannot be inspected. |
| Safe path | Literal formatting such as `'{} + {}'.format(1, 2)`, `'{name}'.format(name='Ada')` and f-strings still pass. |
| Documentation | `docs/architecture/security.md` gained a "Code Interpreter Limits" section: AST filter not a jail, Windows has no rlimits, no network/process containment, Docker interpreter is the boundary (T-84 / E5). |

Measured results:

| Batch | Result |
|---|---|
| `tests/tools/test_code_interpreter*.py tests/tools/test_code_exec_confirmation.py` | 69 passed, 1 skipped |
| `tests/tools tests/security` | 2341 passed, 75 skipped |

### 66.1 Honest boundaries

* **The interpreter is still not a sandbox.** The format-string hole is closed;
  the AST filter remains a filter, and Windows still installs no rlimits. The
  new section in `docs/architecture/security.md` says so plainly.
* **Computed format templates are now refused.** Code that stores a template
  in a variable and later calls `.format` on it (even benignly) is blocked;
  literal templates are the supported form. This is a deliberate fail-closed
  trade-off, not an oversight.
* **No execution of the malicious snippet was attempted against the
  pre-fix interpreter beyond the validation probe**; the probe measured the
  validator's decision, and the post-fix tests pin that decision at both the
  validator and `CodeInterpreterTool.execute` levels.

## 67. T-81 verified, T-82 / S-12 closed (2026-12-17)

### 67.1 T-81 / S-5 - already enforced

The open T-HARD row asked for `default_deny=True` on shared deployments. The
tree already enforces it: the `shared` and `server` profiles set
`capabilities = {enabled: true, default_deny: true}`, `apply_security_profile`
merges nested `capabilities.*` overrides so `policy_path` alone inherits the
gate, and `setup_security` raises on policy initialization failure for every
profile. `tests/security/test_setup_security.py` pins the partial-override
cases and `docs/user-guide/security.md` documents the baseline grants. Recorded
as satisfied; no code was changed.

### 67.2 T-82 / S-12 - in-memory verification serialized without the resolver

| Item | Detail |
|---|---|
| Where | `orchestration/durable.py` (`_verification_payload`, `_skill_outcome_payload`, `serialize_tool_result`) |
| Measured | Before the fix, `serialize_tool_result` on a hand-built `ToolResult` with `status=VERIFIED`, `verifier="calculator.recompute"` and no receipt returned `{"status": "verified", "verifier": "calculator.recompute", "evidence": {"recomputed_value_matched": True}}` - the raw in-memory claim. `SkillStepOutcome` children had the same path. Other sinks (`workflow/engine.py`, server and CLI serializers) already resolved through `core.verification`; this serializer predated that migration. |
| After | The serializer projects through `resolve_tool_result_verification` for `ToolResult` and `resolve_verification_fields` for `SkillStepOutcome` (with its receipt and success flag). Forged claims become `not_verified` with empty verifier/evidence; genuine receipt-backed results keep their resolved status/verifier; recorded failures remain failures. |
| Tests | New `test_forged_in_memory_verification_is_not_serialized_as_verified`. `tests/orchestration/test_durable_orchestration.py`: 9 passed. `tests/orchestration tests/core/test_verification.py`: 405 passed. |

### 67.3 Honest boundaries

* **Only the durable serializer was changed.** The audit surface is the
  serializers; `workflow/engine.py`, `server/agent_manager_routes.py` and
  `cli/ask.py` were inspected and already resolve. A new serializer added later
  can still reopen RK-28; there is no runtime guard forcing new sinks through
  the resolver.
* **Genuine verified results still carry `verifier` in the checkpoint.** That
  matches the existing durable test and is not a leak: the claim was resolved
  against its in-process executor receipt before writing. The receipt itself
  is never persisted (`verification_receipt: None`).

## 68. Dead security settings: `ssrf_protection` wired, unread fields removed (2026-12-17)

A field scan of `core/config.py` against every `.field` access outside the
file (same idea that found P2-5) turned up `SecurityConfig.ssrf_protection`:
declared, written into the generated config template as
`ssrf_protection = true`, and read by nothing. `http_request` called
`check_ssrf(url)` unconditionally, so `ssrf_protection = false` in
`[security]` changed nothing. The same scan found `merkle_audit`,
`signing_key_path`, `steady_state_window` and `steady_state_threshold` with no
references at all, and `ServerConfig.workers` with no reader.

| Item | Detail |
|---|---|
| Where | `tools/http_request.py`, `tools/_paths.py`, `mcp/server.py`, `system/builder.py`, `system/orchestrator.py`, `cli/ask.py`, `cli/serve.py`, `core/config.py` |
| Rule | `HttpRequestTool(ssrf_protection=True)` carries the flag explicitly. When false it skips `check_ssrf` on the initial URL and on every redirect hop, and logs one warning per tool instance naming `[security] ssrf_protection = false`. `http_request_kwargs(config)` returns `True` when config or the attribute is missing (fail closed). CLI, `SystemBuilder` (via `MCPServer`) and orchestrator all pass the loaded value. |
| Removed | `SecurityConfig.merkle_audit`, `SecurityConfig.signing_key_path`, `TelemetryConfig.steady_state_window`, `TelemetryConfig.steady_state_threshold`. The audit hash chain is always on and unsigned; steady-state detection is configured on `telemetry.steady_state.SteadyStateConfig`. |
| Kept with honesty | `AgentConfig.objective` stays (three config tests pin the field) with a comment that it is metadata only; `ServerConfig.workers` stays (a test pins it) with a comment and a startup warning in `jarvis serve` when it is not 1. |
| Docs | `ssrf_protection` added to the `[security]` reference in `docs/user-guide/security.md` and `docs/getting-started/configuration.md`; the stale `enforce_tool_confirmation` "not currently enforced" row in the user guide was corrected to describe the P2-5 behavior. |

Measured results:

| Batch | Result |
|---|---|
| `tests/security/test_ssrf_protection_setting.py` + `tests/tools/test_http_request.py` + `tests/tools/test_allowed_dirs_config.py` + `tests/mcp` | 257 passed, 1 skipped |
| `tests/core/test_config.py test_config_phase3.py tests/docs tests/security/test_ssrf* tests/sessions/test_compression.py tests/cli/test_serve*.py tests/mcp` | 413 passed |
| `tests/tools tests/security tests/mcp tests/sessions` | 2559 passed, 75 skipped |
| `tests/cli tests/core tests/daemon tests/sdk` | 1668 passed, 8 skipped, 1 deselected |

### 68.1 Honest boundaries

* **The bypass covers only `http_request`.** Connectors that call
  `security.ssrf.check_ssrf` directly (for example `news_rss`) stay protected
  regardless of the setting. This matches what the setting name promised in
  the template, but it is not a global SSRF-off switch and is not meant to be
  one.
* **Turning SSRF protection off opens a real hole while it is disabled**
  (loopback, RFC1918 and metadata endpoints reachable from a model-chosen
  URL). The
  warning is a log line, not a UI confirmation; default remains on and every
  builder fails closed on a missing value.
* **The removed fields were decorative, so no behavior changed for them.**
  Configs that still write `merkle_audit` or `steady_state_window` have the
  keys ignored by `_apply_toml_section`, exactly as before (they were never
  read).
* **`[compression]` / `sessions/compression.py` is still unwired.** Choosing
  its integration point is a design decision, so it is recorded as OPEN in
  `JARVIS_DEFECT_REGISTRY.md` instead of being guessed at.
* **The `workers` warning has no dedicated test**; it is a one-line log guard
  after config load and the field's default is still pinned by
  `tests/core/test_config_phase3.py`.
* **The Rust config mirror was not edited.** `rust/crates/openjarvis-core/src/config.rs`
  still declares `merkle_audit`, `signing_key_path`, `steady_state_window` and
  `steady_state_threshold` on its own structs; it is a separate serde-based
  loader that Python never calls, and changing it would require a native
  rebuild that this session did not do. The shipped example
  `configs/openjarvis/config.toml` had its two dead telemetry keys removed and
  still loads (155 passed across `tests/deployment/test_repo_artifacts.py`,
  `tests/docs`, `tests/core/test_config*.py`,
  `tests/security/test_ssrf_protection_setting.py`, `tests/mcp/test_discovery.py`).

## 69. Mission 4 — final voice audit: capture bloat fixed, STT boundary measured, TTS playback still unverified (2026-12-17)

Full report: `JARVIS_VOICE_AUDIT.md`. This section records the changes and
measurements only.

### 69.1 Confirmed root cause — capture bloat

The adaptive release gate used a fixed 60-RMS floor, which sat inside real room
noise (frame median ≈ 58 RMS, bursts to ≈ 588), so each burst reset the
trailing-silence timer and a 2.4 s question became a 19.2 s capture. Fixed in
`speech/_silence.py` with an EMA noise floor (`_NOISE_FLOOR_ALPHA = 0.1`), a
90-RMS minimum gate (`_ADAPTIVE_MIN_THRESHOLD = 90.0`), floor updates on every
sub-gate frame, and a release gate never below the onset gate. The configured
`silence_threshold = 500` remains the ceiling. Simulated on the real probe WAV:
capture ends ~3.8 s (was 15.7 s); synthetic room noise: 2.0 s (was the 20 s
ceiling); quiet continuation unchanged.

### 69.2 Other Mission 4 changes

* `_voice_pipeline.py`: `SttAudioMetrics` + `_stt_audio_metrics` measure the
  exact WAV at the STT boundary (sample rate, channels, dtype, duration, peak,
  RMS, non-silent seconds, trim duration, inference ms, segment count, empty
  category, error token). `_audio_payload` mixes multi-channel arrays to mono,
  zeroes non-finite floats and centres uint8 on 128.
* `_voice_session.py`: `classify_stt_error` maps exceptions to fixed tokens
  (never the message) and `TurnTiming` carries the STT fields into the turn.
* `_voice_telemetry.py` / `_assistant_loop.py`: allow-listed `stt_*` plus
  `input_sample_rate` / `output_sample_rate` fields persisted; no transcript,
  audio, exception text or path recorded.
* TTS synthesis → WAV path inspected clean (24 kHz mono consistent, no
  clipping/normalisation/channel/WAV-framing issue). No model or config default
  changed.

### 69.3 Measured results

| Batch | Result |
|---|---|
| `tests/speech` | 1065 passed, 1 skipped |
| `tests/cli/test_wake_cmd.py` + `tests/cli/test_chat_cmd.py` + `tests/server/test_speech_routes.py` + `tests/server/test_stream_audio_metadata.py` + `tests/tools/test_audio_tool.py` + `tests/tools/test_text_to_speech.py` | 155 passed |
| Consolidated voice run (all of the above) | **1220 passed, 1 skipped** (46.53 s) |
| Mission 4 focused suite at change time (51 new tests) | 270 passed, 1 skipped |

The one skip is `tests/speech/test_tts_backends.py:136` (kokoro installed;
`health()` is True).

### 69.4 Live physical-microphone evidence (one turn only)

`jarvis wake assist --no-keep-awake`, one real turn: wake score 0.67; capture
3.712 s `speech-then-silence`, effective threshold 90.0, ambient RMS 56.4, peak
RMS 6249.8, 16 kHz mono source; STT audio 1.024 s trimmed from 3.712 s (trim
2.688 s), 16 kHz mono int16, peak 20235, RMS 2072, non-silent 0.64 s; 1
segment, inference 1871 ms, `transcript_category=successful`,
`stt_status=completed`, `stt_error_category=""`; heard "Stop" →
`stop_classification=stop`, back to wake standby. LLM, TTS and playback were
**skipped** by design for a stop command. Session counters `input_gaps=0`,
`failures=0`, `empty_captures=0`, `empty_transcriptions=0`. Session stopped
with `jarvis wake stop`; microphone free.

### 69.5 Honest boundaries

* **TTS playback squeal is still unreproduced and unverified.** The live turn
  was a stop command, so no audio was played. Synthesis/WAV tests are synthetic
  and mocked; they say nothing about sound-card playback.
* **No full live question → spoken reply turn was run.** STT transcription is
  proven GREEN only for one short word; a normal question is still untested.
* **No loopback and no benchmark-audio run** in this audit.
* **All 1220 automated tests are synthetic/mocked** and no hardware claim may
  be derived from them. The only physical evidence is the one turn above.
* Updated status: capture **GREEN**; STT handoff/payload/diagnostics **GREEN**
  (synthetic); STT full-question transcription **YELLOW**; TTS synthesis
  **GREEN** (synthetic); TTS playback/squeal **YELLOW**; end-to-end loop
  **YELLOW**.

### 69.6 Live acceptance run (2026-12-17 evening, physical mic + speakers)

One `jarvis wake assist --no-keep-awake` session (PID 29892, session
`dc1d677c`), one wake, three turns, stopped with `jarvis wake stop`.
`wake-session.json`: `wakes=1, turns_completed=2, conversation_turns=1,
stop_commands=1, empty_captures=0, empty_transcriptions=0, input_gaps=0,
failures=0, microphone=closed`. User-observed flow: wake → question → heard
reply → follow-up without the wake word → "Stop talking" → standby, all worked.

| Turn | capture | STT | reply_ms (incl. TTS) | tts_ms | total_ms |
|---|---|---|---|---|---|
| Q1 | 4.608 s (non-silent 2.432 s, trim 1.728 s) | 2453 ms, 1 segment, successful | 16297 | 4469 | 23985 |
| Q2 follow-up | 8.192 s (non-silent 4.48 s, trim 1.472 s) | 1640 ms, 1 segment, successful | 5750 | 4890 | 16203 |
| "Stop talking" | 3.520 s | 1578 ms | 0 | 0 | 5718 |

Latency finding: startup warms Kokoro and STT (`_warm_speech`) but not the
local LLM. First reply spent ≈ 11.83 s before the first spoken chunk (Ollama
loading `qwen3.5:4b`, 3.3 GB); the follow-up reached first audio in ≈ 0.86 s.
TTS + blocking playback is ≈ 4.5–4.9 s per one-sentence reply and is not split
in the diagnostics. No code changed in this run; fix plan is in
`JARVIS_VOICE_AUDIT.md` §7.3 (warm the LLM at session start, split synth/play
timing, then decide on TTS). Audio quality was reported by the user; the
diagnostics only prove `playback_status=completed`. The temporary stdout
capture containing transcripts was deleted; `voice-diagnostics.jsonl` holds no
text. The loop is functionally verified end to end but **not READY** until
latency is addressed and re-tested physically.


## 70. Mission 5 - bounded local LLM warm-up and TTS synthesis/playback split (2026-12-17)

Two approved changes only; nothing else touched.

### 70.1 What changed

* `speech/_assistant_loop.py`: `_warm_local_engine(engine, engine_name, model,
  *, timeout=120.0)` - one synchronous `generate` with a single `"hi"` user
  message, `temperature=0.0`, `max_tokens=1`, configured model. Returns
  `(status, elapsed_ms)` (`completed|failed|timeout|skipped`), never raises,
  discards output, never writes history/memory, skips cloud and non-local
  engines, bounded by a 120 s daemon-thread join. Called from the existing
  `speech-warm` startup thread after TTS warm and STT `health()`. Each of
  tts/stt/llm records a `warmup` telemetry event (`warmup_stage`,
  `warmup_status`, `warmup_ms`).
* `speech/_voice_pipeline.py`: `TtsStageMetrics`, `reset_metrics()`,
  `last_metrics`, `last_error_stage`, injectable `clock`. `_render` times
  synthesis in `finally` (failures included; lookahead renders accumulate);
  `_play` times the player only with status `completed|interrupted|failed`.
* `speech/_voice_session.py`: `TurnTiming` gains `synth_ms`, `playback_ms`,
  `tts_error_stage`; `run_turn` resets shim metrics after the wake ack and
  before the LLM call, reads `last_metrics` in the epilogue, copies
  `last_error_stage` on a TTS exception.
* `speech/_voice_telemetry.py`: allow-list adds `first_audio_ms`, `synth_ms`,
  `playback_ms`, `tts_error_stage`, `warmup_stage`, `warmup_status`,
  `warmup_ms`.
* Tests: new `test_llm_warmup.py` (7), `test_tts_stage_metrics.py` (5);
  `test_voice_session.py` +3; `test_voice_telemetry.py` +3.

### 70.2 Verification (synthetic unless stated)

* Focused run: 183 passed.
* `tests/speech`: 1083 passed, 1 skipped.
* Broader suites (wake/chat CLI, speech routes, stream audio metadata, audio
  tool, text-to-speech tool, storage tools, docs, deployment): 293 passed,
  11 skipped.
* Real-engine probe (running Ollama, `qwen3.5:4b` already loaded): completed
  in 407 ms; cold load was not forced. Cold-load duration will appear as
  `warmup_ms` (`llm`) in the next physical run.

### 70.3 Before / after latency (before = session `dc1d677c`)

* Before: Q1 ~11.83 s to first chunk (Ollama cold load ~11.8 s), Q2 ~0.86 s;
  `tts_ms` 4.47 s / 4.89 s unsplit.
* After (expected, pending physical): model load moved to startup (`warmup_ms`);
  Q1 first chunk expected near Q2-like; TTS+playback unchanged but now split
  into `synth_ms` / `playback_ms`; `first_audio_ms` recorded.
* Warm-up moves latency to startup; it does not remove it. No TTS pipeline
  optimisation, no threshold/window/model/voice/audio/launcher change.

### 70.4 Honest boundaries

All automated tests are synthetic/mocked; they say nothing about microphone,
speakers or real audio. Voice loop stays **YELLOW / not READY** until another
physical acceptance run confirms Q1 latency, warm-up duration and clean audio.

---

## 71. Mission 6 - finish latency, verify without hardware, prepare physical acceptance

### 71.1 Root cause found and fixed: 4B GPU offload was 3x slower than CPU

A no-hardware e2e probe (real Ollama + real Kokoro, scripted player) showed
Q1 ~34.7 s to first chunk. Ollama's usage breakdown showed model load was
~10-20 ms and **decode was ~275 ms/token (3.6 tok/s)** with the profile's
`num_gpu=33`.

Measured on the same RTX 2050 (4 GB) laptop:

* `num_gpu=33`: 3.4-3.9 tok/s across `num_ctx` 2048/4096/8192/16384.
* `num_gpu=20`: 4.4 tok/s.
* `num_gpu=0` (CPU-only): **10.7 tok/s**.
* Host: GPU memory clock capped at 810 MHz (max 7001), `SW Power Cap` +
  `SW Thermal Slowdown` active, enforced 25 W limit; Ollama log repeated
  `llama-server GPU discovery watchdog timed out`; ~497 MiB `CUDA_Host`
  buffer; model evicted between requests (`/api/ps`).

Voice loop e2e (real model + real Kokoro, no audio hardware):

* `num_gpu=33`: Q2 first audio ~4.0 s, total ~13.0 s.
* `num_gpu=0`: Q1 first audio 4.78 s / total 7.78 s; Q2 first audio 2.13 s /
  total 5.08 s (prefill 0.57 s, decode 0.51 s, synth 1.14 s, playback
  2.95 s). Correct answers ("Paris", "Berlin").

Fix: `MEASURED_OFFLOAD["qwen3.5:4b"] = 0` in
`src/openjarvis/engine/offload.py` (with the evidence in the docstring).
`JARVIS_NUM_GPU` / `JARVIS_OFFLOAD_PROFILE` still override; 2B (25) and 9B
(20) untouched. Tests updated in `tests/engine/test_offload_profile.py` (new
`test_gpu_placement_can_still_be_forced_with_the_env_override`, parametrize
33 -> 0, invalid-env fallback -> 0) and
`tests/engine/test_ollama_runtime_options.py` (`num_gpu == 0`).

Docs: `docs/architecture/gpu-offload-optimization.md` gained a dated addendum
and a superseded-row note without rewriting the Phase 13 record.

### 71.2 Verification (2026-12-18)

* `tests/engine`: 712 passed, 25 skipped, 4 deselected.
* `tests/speech`: 1083 passed, 1 skipped.
* Broader relevant suites (wake CLI, speech routes, stream audio metadata,
  audio tool, text-to-speech tool, storage tools, deployment, docs):
  196 passed.
* Real startup probe (session `4b3eded06d0a46b0a91dd384d699bb19`): warm-up
  tts -> stt -> llm persisted; listener reached `listening` with mic owned by
  `wake-listener`; `jarvis wake stop` cleanly stopped, closed mic, removed
  lock; diagnostics remain text-free.
* STT edge probes: quiet/noisy/truncated/silence/empty/failure-recovery all
  behaved as designed.

### 71.3 Honest boundaries

Physical acceptance is still required for: repeat wake, real-mic capture,
multiple STT utterances, audible playback quality, multi-turn follow-up,
stop->standby and re-wake, real sign-in startup, long-run stability. Until the
script in `JARVIS_VOICE_AUDIT.md` section 9.3 is run and the diagnostics show
the new fields, the voice loop is **YELLOW / not READY**.


---

## 72. Mission 7 — Voice reliability & recovery (2026-12-18)

### 72.1 Audit (before any edit)

Read `JARVIS_VOICE_AUDIT.md`, `JARVIS_DEFECT_REGISTRY.md`,
`JARVIS_DEV_PROGRESS.md` and inspected the complete path:
`_wake_supervisor.py`, `_voice_session.py`, `_wake_runtime.py`,
`_wake_listener.py`, `_assistant_loop.py`, `cli/wake_cmd.py`,
`_voice_pipeline.py`, `_barge_in.py`, `_voice_telemetry.py`, and the
existing wake/session/loop test inventory (15 supervisor, 39 reliability,
12 runtime, 15 stop-command, 4 pause/resume, 59 session, 46 loop, 59
conversation, 31 barge-in tests).

Already implemented and preserved (not duplicated): empty capture vs empty
STT separation, skip-STT on silent capture, detector reset boundary and
duplicate-wake handling, exclusive session lock + stale lock reclaim +
heartbeat join, bounded three-strike disarm with same-token recovery, TTS
synth/playback sub-stage + interlock release, wake-confirmation failure
tolerated, barge-in/stop-word/conversation-exit paths, Ctrl+C capture
cleanup, mic/unavailable listener errors, allow-listed diagnostics log with
no transcript/prompt/reply/audio.

### 72.2 Gaps fixed

1. `_wake_supervisor.py`: whole-turn retry now only for capture-stage
   failures; STT/LLM/TTS failures no longer silently re-record audio or
   re-ask the engine. Bounded session recovery (same token, 3 strikes) is
   unchanged.
2. `_voice_session.py`: stage attribution around `speak_chunks` — an LLM
   failure after the first spoken sentence is recorded as `assistant`, not
   `tts`; real TTS errors still keep `tts` and read `last_error_stage`.
3. `_assistant_loop.py`: `listener.prepare()` `ListenerUnavailable` is handled
   as a clean failed listen + disarm; any unexpected `BaseException` escaping
   `run()` disarms before re-raising.
4. `_wake_runtime.py`: persisted `last_error` for `failed`/`disarmed` drops
   exception detail after a colon (privacy-safe status).
5. `cli/wake_cmd.py`: `loop.arm()` moved inside the try/finally that releases
   the runtime lock; setup catches any exception and calls `runtime.finish`.

### 72.3 Tests added

`tests/speech/test_recovery_mission7.py` — 16 simulated-hardware tests covering:
STT timeout no-recapture + recovery, repeated timeout disarm, OSError STT not
retried, LLM timeout/engine failure recovery, LLM mid-stream attribution,
TTS synth/playback failure recovery, listener prepare failure + re-arm,
occupied microphone, unexpected listener exception cleanup, confirmation
failure tolerance, interruption during response, three consecutive wakes with
a recovered failure, telemetry omission of transcript/exception text, and
persisted-status privacy + lock release.

### 72.4 Verification (2026-12-18)

* New recovery suite: 16 passed.
* Focused wake/session/loop suites: 238 passed after assertion fix
  (237 passed in first run with the one new-test assertion corrected).
* `tests/speech`: 1099 passed, 1 skipped.
* `tests/engine`: 712 passed, 25 skipped, 4 deselected (same as Mission 6;
  CPU profile `qwen3.5:4b` untouched).
* `tests/cli/test_wake_cmd.py`: 53 passed.
* Existing `voice-diagnostics.jsonl`: 32 records, scanned for transcript /
  prompt / reply_text / raw_audio / heard keys — none present.

### 72.5 Remaining defects / hardware tests / next

Remaining defects: control-channel stop during the STT/LLM window pre-empts
playback once speaking begins but does not abort an in-flight non-streaming
generation (capture interruption and playback interruption work); no hard
wall-clock wrapper around a wedged STT/LLM call (backends' own timeouts);
2.0-55 squeal, 2.0-56 latency physical re-test and physical wake/STT
mis-recognition remain open. A live wake session (PID 3636, session
`336275e9`) was left running by the user and was not touched.

Hardware still required from the user: physical wake repeatability (reported
~6 attempts and wrong transcripts), transcript accuracy, audible playback,
re-wake, sign-in startup, long-run stability. Calibration script
`C:\Users\i7\AppData\Local\Temp\opencode\voice_calibrate.py` still awaiting a
run with the live session stopped.

Next recommended milestone: Mission 8 — physical voice acceptance and
wake/STT calibration on the user's microphone (use the calibration output to
justify any threshold/model change; no change without approval), then
re-measure multi-turn latency and confirm the remaining defects.

**Voice loop status remains YELLOW — NOT READY.**


## 73. Mission 8 - Performance & architecture audit (2026-12-18)

Audit-and-design milestone. No source changes, no configuration changes, no
model downloads, no threshold/offload changes. Deliverables: this section,
`JARVIS_VOICE_AUDIT.md` §11, `JARVIS_DEFECT_REGISTRY.md` 2.0-62..2.0-68 and
`docs/architecture/jarvis-performance-architecture.md`.

### 73.1 Evidence collected (existing telemetry first)

* `voice-diagnostics.jsonl`: 45 records; 18 `turn` (12 `llm_status=completed`),
  6 `wake` (scores 0.552-0.965), 6 `session_end`, 6 `session_stop`, 9 `warmup`.
  Primary physical sample: session `336275e9` (10 completed turns).
* `telemetry.db`: 367 rows (2026-11-28 -> 12-15; 2B 358, 9B 6, 4B 3),
  pre-Mission-6 GPU mix, context only.
* `traces.db`: 111 traces / 764 steps; 125 `tool_call` steps.
* Phase 12/13/14 architecture docs; source audit of `_assistant_loop.py`,
  `_voice_session.py`, `_voice_pipeline.py`, `_sentence_chunks.py`,
  `_openwakeword.py`, `_wake_listener.py`, `_barge_in.py`, `_voice_telemetry.py`,
  `engine/offload.py`, `engine/ollama.py`, `learning/routing/tiered_policy.py`,
  `memory/request_context.py`.
* Read-only measurements today: wake detector 1.72 ms median per 80 ms frame
  (p90 2.15 ms; cold load 17.9 s); `RequestMemoryProvider.retrieve` median
  0.6 ms (n=15) on local SQLite (0 documents, 58 facts); hardware i5-12450H /
  15.7 GB / RTX 2050; Ollama has `qwen3.5:4b` resident 100% CPU, context 16384.

### 73.2 Measured findings (physical session `336275e9`, n=10)

| Stage | Median | Min-max |
|---|---|---|
| Capture | 11.36 s | 3.90-19.97 s |
| STT | 2.36 s | 1.61-13.84 s (RTF 0.45 med, 1.29 max) |
| First chunk handed to TTS | 3.92 s | 1.75-17.20 s |
| Whole-reply synthesis | 4.00 s | 1.11-6.39 s |
| Playback | 9.55 s | 3.25-16.56 s |
| Reply stage | 21.11 s | 6.16-26.47 s |
| Turn total | 36.73 s | 14.39-53.09 s |

Median shares: capture 31%, STT 6%, reply 57%. Probe first-chunk synthesis is
1.14-1.27 s on top of `first_audio_ms`; first audible in the Mission 6 e2e probe
was Q1 4.78 s / Q2 2.13 s. Bottleneck ranking: playback + capture wait
(inherent) > LLM first-chunk gap (outliers late in long conversations) > serial
STT > first-chunk TTS > wake (negligible per frame) > memory (~0.6 ms, not
wired) / tools (agent only). Details in the architecture doc §3-§4, §9.

### 73.3 Dual-brain and responsiveness findings

* Installed models evaluated before proposing anything: 2B / 4B / 9B; Phase 12
  measured 4B ≈ 9B on hard categories and 2B wrong on multi-step arithmetic;
  Phase 14 swap costs 9.5 s (2B->4B) and 14.5 s (4B->9B).
* `TieredRouterPolicy` exists but is not called by voice: `LocalResponder`
  uses one startup model (2.0-62). 2B CPU-only speed unmeasured (2.0-67), so
  the fast lane cannot be justified yet.
* Already present: streaming LLM, sentence-level TTS with early first chunk,
  lookahead synthesis/playback overlap, early playback, warm-up + keep-alive,
  barge-in / stop-word interruption, Mission 7 recovery. Compatible additions:
  history/prompt token budget, deterministic fast intents, memory retrieval
  (0.6 ms), session-pinned tier routing after measurement. Streaming STT: absent,
  high complexity, deferred.

### 73.4 Design deliverable

`docs/architecture/jarvis-performance-architecture.md`: evidence classes
(M-physical / M-real / M-today / P-doc / E / U), latency decomposition,
bottleneck ranking, dual-brain evaluation, responsiveness compatibility table,
hardware limits, target component diagram and anchors for Voice Engine, Fast
Brain, Deep Brain, Memory Engine, Action Engine, Orchestration Engine,
contract preservation, benchmark report with measured vs estimated targets,
measurement gaps, regression risks, and a Mission 9-13 implementation sequence.

### 73.5 Gaps opened (not fixed; audit only)

2.0-62 voice ignores tiered router; 2.0-63 first-audio/prompt-token/model
instrumentation gap; 2.0-64 history not token-budgeted + late-session
first-chunk outliers; 2.0-65 memory not wired into voice; 2.0-66
`production-routing.md` + Phase 14/offload tables still say 4B `num_gpu=33`
(code is 0); 2.0-67 2B CPU / current-power GPU throughput unmeasured; 2.0-68
capture split + wake endpoint latency uninstrumented.

### 73.6 Non-changes and status

No edits outside the three JARVIS docs and the new architecture doc; no
config/threshold/model/offload change; no downloads; no live session or
`jarvis serve` touched. `MEASURED_OFFLOAD["qwen3.5:4b"]=0` preserved. Physical
acceptance items (2.0-55, 2.0-56, wake/STT calibration) still await the user.
**Voice loop status remains YELLOW - NOT READY.**

Next recommended: Mission 9 - instrument latency fields per the gaps above and
re-baseline (including CPU-only 2B and current-state GPU measurements, the user
calibration run and the stale-doc fix); then Mission 10 cheap responsiveness
wins.

---

## 74. Mission 8 (expanded brief) - Full-system diagnostic and next-generation architecture (2026-12-18)

### 74.1 Scope

Diagnostic and design only, across the whole system (not only voice),
against the JARVIS vision. No source, config, threshold, STT, model or
offload change; no downloads/installs; no commits/resets/checkouts; no live
wake session, `jarvis serve` process or Ollama process touched. Mission 3
session lock, Mission 4 privacy telemetry and Mission 6
`MEASURED_OFFLOAD["qwen3.5:4b"]=0`, 2B=25, 9B=20 preserved.

### 74.2 Deliverables written

- `docs/architecture/OPENJARVIS_FULL_SYSTEM_DIAGNOSTIC.md` - evidence
  classes, full-system diagnosis (inventory, runtime topology, concurrency
  inventory, live config, live store/trace snapshot, 17-point vision
  scorecard), complete architecture map (subsystem + persistence), critical
  bottleneck ranking (10), algorithm-level findings F-1..F-14, code-doc drift,
  limits of the audit.
- `docs/architecture/OPENJARVIS_NEXT_GENERATION_ARCHITECTURE.md` - design
  principles, public reference designs (OpenAI Realtime docs / reference /
  voice WebSockets note; Hugging Face `speech-to-speech` README; OpenSkydive
  public READMEs; secondary press reporting clearly labelled), three
  proposals (A Maximum Local Performance, B Advanced Modular Intelligence,
  C Real-Time Native Intelligence), weighted decision matrix and recommended
  hybrid target (B foundation + A fast path + C-ready session contract),
  hardware/model strategy for RTX 2050 4 GB / 16 GB / i5-12450H, measurable
  speed and reliability targets (estimates labelled), risks and unresolved
  questions.
- `docs/architecture/OPENJARVIS_IMPLEMENTATION_ROADMAP.md` - prerequisite-
  ordered phases P0..P7 (Mission 9a..15), tasks, acceptance gates, dependency
  graph, defect mapping (2.0-55..68 + new 2.0-69..72), rollbacks, non-goals.

### 74.3 Key diagnostic findings (evidence in the diagnostic doc)

- Split brain confirmed in source: `LocalResponder` calls the engine directly
  (one startup model, history_turns=6, spoken budget 480 chars, max_tokens=512,
  temperature 0.3, no pipeline/coordinator/router/memory/tools), while the full
  stack (`IntelligencePipeline`, `JarvisAgent`, `OrchestrationCoordinator`,
  `RequestMemoryProvider`, `ToolExecutor`) serves CLI/server/channels. Pipeline
  request-level routing is advisory (`applied: False`); coordinator routes per
  step with `max_parallel=2` and `_parallel_safe`.
- Live measurements: 111 traces (orchestrator/2b n=103 median 12.39 s p90
  87.18 s max 434.71 s; jarvis/4b n=1 6.65 s; jarvis/9b n=1 307.11 s);
  generate steps n=528 median 2.54 s max 211.47 s; tool_call n=125 median
  0.5 ms max 14.03 s; memory.db 0 docs, 58 facts, history.db 2 receipts,
  agents.db 1 agent/0 tasks, scheduler.db 0 tasks, approvals.db 0, audit.db 256
  events. Live `qwen3.5:4b` resident 100 % CPU ctx 16384. Voice session
  336275e9 (from the first Mission 8 pass) remains capture 11.36 s, STT 2.36 s,
  first chunk to TTS 3.92 s, reply 21.11 s, playback 9.55 s, total 36.73 s
  median.
- Concurrency inventory: threading.Thread 64/36 files, ThreadPoolExecutor
  39/18, ProcessPoolExecutor 1/1, asyncio.create_task 18/7, asyncio.gather 8/6,
  multiprocessing 0, queue.Queue 6/6, subprocess.Popen 26/14, subprocess.run
  106/47, run_in_executor 4/2, asyncio.run 17/10; 838 test files.
- Recommended target: Unified Streaming Runtime (event session contract with
  turn IDs/fencing/deadlines/cancellation; Dialogue Orchestrator with fast and
  deep paths; Context Broker with token budgets and trust-filtered memory;
  shared Action runtime with receipts/verification; Residency Governor owned
  warm-model policy; supervisor + one telemetry schema; native speech adapter
  left open as a future engine strategy). Matrix weighted totals (design
  judgment, 1-5): A 3.85, B 4.05, C 3.30, Hybrid 4.35.
- Pending: user calibration run and physical audio acceptance (2.0-55,
  2.0-56); 2B CPU-only / current GPU measurements (2.0-67). Voice loop remains
  YELLOW - NOT READY.

### 74.4 New defect registry entries opened (not fixed; diagnostic only)

2.0-69 split-brain voice path bypasses the full runtime; 2.0-70 half-duplex
turn loop (listener closed for the whole turn); 2.0-71 cancellation not
propagated through engine calls and no hard wall-clock wrapper; 2.0-72
polling threads and synchronous EventBus are not a streaming backbone.

### 74.5 Verification

Docs written as UTF-8 without BOM. Existing docs tests run after the edit
(`tests/docs`, 5 files). No code or config was modified, so the wider suite
was not re-run for this document-only change.

## 75. Mission 9a - Evidence, baseline and instrumentation (2026-12-18)

P0 prerequisites for the Unified Streaming Runtime migration. No architectural
migration, no production config/threshold/STT/model/offload change, no commit.
The voice loop remains **YELLOW - NOT READY** because mandatory physical
measurements are still unverified.

### 75.1 Privacy-safe instrumentation (P0-1, P0-2, P0-3, P0-7)

- `speech/_voice_telemetry.py`: `SAFE_FIELDS` gained 10 numeric-only fields:
  `wake_to_confirm_ms`, `wake_to_capture_ms`, `capture_speech_onset_s`,
  `capture_speech_end_s`, `capture_trailing_silence_s`, `prompt_tokens`,
  `llm_ttft_ms`, `tts_first_chunk_ms`, `player_start_ms`,
  `first_audible_est_ms`. No string fields added; no transcript/prompt/reply/
  audio field exists.
- `speech/_silence.py`: `SilenceTracker` tracks confirmed-speech onset frame
  and last speech frame; `CaptureReport` reports onset/end/trailing in
  frame-derived audio seconds (all zero without confirmed speech).
- `speech/voice_io.py`: `play_wav(..., on_started=None)` invokes a callback
  right after `sd.play` so player-start is measured separately from synthesis
  (callback failure never breaks playback).
- `speech/_voice_pipeline.py`: `TtsStageMetrics` gained
  `first_chunk_synth_ms` and `player_start_ms`; `VoicePipelineTts` records the
  first render origin and marks player start once per turn (injected player or
  `on_started`); both reset in `reset_metrics()`.
- `speech/_voice_session.py`: `TurnTiming` carries the 10 fields (`to_dict()`
  updated); `run_turn` reads capture report marks, resets/reads LLM metrics via
  a wrapper-aware `metrics_source`, reads TTS marks in `finally`, computes
  `first_audible_est_ms = first_audio_ms + player_start_ms` (labelled estimate).
- `speech/_assistant_loop.py`: wake-detection monotonic mark carried on
  `AssistantLoop._wake_detected_at` (instance attribute so tests wrapping
  `_run_turn` with the old signature still pass); `_run_turn` records a
  `wake_confirm` event (`wake_to_confirm_ms`, `wake_to_capture_ms`) only for
  real wake turns with confirmation; `_record_turn` persists the 10 fields;
  `LocalResponder` gained `LlmStageMetrics(prompt_tokens, ttft_ms)`, injectable
  `clock`, `reset_metrics`, `last_generation_metrics`, prompt-token estimate
  over the exact messages, TTFT at first streamed token (full generation wait
  on the non-streaming fallback); `_with_streaming` attaches `metrics_source`
  to plain wrappers.
- New `tests/speech/test_mission9a_instrumentation.py`: 12 tests (allow-list/
  privacy, capture split and no-speech zero case, TTS first-chunk/player-start
  via fake backend and `play_wav(on_started)`, streaming TTFT + prompt tokens,
  non-streaming fallback, wrapper `metrics_source`, turn record persistence +
  no-speech-text assertion, `wake_confirm` with/without confirm, session
  manager assembly).

### 75.2 Sequential hardware benchmark (P0-6)

Read-only `/api/chat` requests with per-request `options.num_gpu`; each config
unloaded first (no concurrent runs), `num_ctx=16384`, `temperature=0.3`,
`think=false`; one cold + one warm request per config; GPU clocks/temperature/
utilization/throttle bitmask sampled during each run (Ollama 0.40.23, RTX 2050
4 GB). Raw results in scratch `m9a_bench_results.json` / `m9a_bench.py`.

| Model | `num_gpu` | Cold load | Warm TTFT | Warm decode tok/s |
|---|---:|---:|---:|---:|
| `qwen3.5:2b` | 0 | 5.72 s | 564 ms | 12.20 |
| `qwen3.5:2b` | 25 | 9.71 s | 197 ms | 37.20 |
| `qwen3.5:4b` | 0 | 9.95 s | 746 ms | 8.94 |
| `qwen3.5:4b` | 33 | 9.71 s | 381 ms | 33.80 |
| `qwen3.5:9b` | 0 | 14.99 s | 1.30 s | 5.26 |
| `qwen3.5:9b` | 20 | 14.74 s | 852 ms | 9.77 |

Host state: 4B GPU memory clock median 7001 MHz (no 810 MHz cap), 2B GPU
median 5501 MHz; peak 1717 MHz, max 62.6 C, max 43 W; throttle bitmasks
included SW power cap / SW thermal bits during GPU runs. Finding (evidence
only): 4B GPU 33 was 3.8x faster than CPU in this session, opposite to
Mission 6's throttled 3.4-3.9 tok/s. `MEASURED_OFFLOAD["qwen3.5:4b"]` stays
`0`; any profile change needs repeat multi-cold-start measurement and explicit
approval. 2B=25 and 9B=20 untouched and consistent with this session.

### 75.3 Stale-doc corrections (P0-5, 2.0-66)

Dated corrections added without rewriting history: `gpu-offload-optimization.md`
(Phase 13 4B rows marked historical/superseded; recommendation row shows
`num_gpu=0`; new Mission 9a re-measurement addendum), `production-routing.md`
(`MEASURED_OFFLOAD` block shows 4B=0; Phase 14 output historical),
`phase14-production-verification.md` (placement/throughput/acceptance row
annotated), `jarvis-performance-architecture.md` (Mission 9a measured rows;
hardware note on the unresolved 4B observation; risk row updated). Defect
2.0-66 marked FIXED; 2.0-63/67/68 updated to PARTIAL/MEASURED with remaining
items.

### 75.4 Deliverables and calibration procedure (P0-4, P0-8)

- `docs/architecture/OPENJARVIS_P0_BENCHMARK_REPORT.md`: P0 status (NOT
  COMPLETE), instrumentation fields/privacy, benchmark method + results + host
  state, doc corrections, P0 checklist table, remaining gaps.
- `docs/architecture/OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`:
  reproducible procedure for the existing `voice_calibrate.py` (Part 1 six
  wake trials/peak scores; Part 2 four STT phrases/transcripts/timings; refuses
  if a wake session is active; WAVs in temp folder only). No threshold/audio
  config changes; no physical acceptance claimed.
- Remaining U: user calibration run, physical voice-turn latency baseline
  (new fields populated only in synthetic turns so far), physical wake/STT
  acceptance (2.0-55/2.0-56), wake frame->decision mark (calibration script
  only), STT candidate comparison, barge-in contention, repeat 4B GPU
  measurement if the profile is to be reconsidered.

### 75.5 Verification (2026-12-18)

- `tests/speech/test_mission9a_instrumentation.py`: 12 passed.
- `tests/speech` + `tests/docs`: 1143 passed, 1 skipped (45.63 s).
- `tests/engine -k offload`: 17 passed.
- Affected loop/recovery run (`test_assistant_loop.py`,
  `test_half_duplex_handoff.py`, `test_stop_command_exit.py`,
  `test_wake_reliability.py`, `test_wake_pause_resume.py`): 159 passed.
- No config file, offload profile, threshold or model changed; live `jarvis
  serve` / Ollama processes not stopped or restarted. Docs/progress/registry
  written as UTF-8 without BOM.

### 75.6 Mission 8 baseline unchanged

Mission 8 research and weighted decision matrix remain as recorded in 73-74
(recommendation: Unified Streaming Runtime). P0 is not closed; do not start
latency work on physical claims before the calibration and physical baseline.

## 76. Mission 9b - Unified Session Contract (design only)

**Status: DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**

### 76.1 Investigation

Inspected the existing session, turn, event, cancellation and ownership code
across all surfaces: `sessions/session.py` (canonical cross-channel
`SessionStore`), `server/session_store.py` (second channel `SessionStore`),
`server/api_routes.py` (sessions routes and WebSocket chat),
`server/routes.py` (chat completions/SSE), `server/stream_bridge.py`
(`AgentStreamBridge`), `server/channel_bridge.py`, `channels/turn.py`,
`core/events.py` (`EventBus`), `core/execution.py` (`OperationContext`/
`task_id`), `speech/_voice_session.py` (`WakeState`, `SessionToken`,
`VoiceSessionManager`), `speech/_wake_runtime.py` (process lock/status
files), `speech/_conversation.py`, `speech/_assistant_loop.py` (turn loop and
event kinds), `cli/_voice_chat.py` (`VoiceSession`), `cli/chat_cmd.py`,
`cli/serve.py`, `system/core.py`/`system/builder.py` (store wiring),
`orchestration/coordinator.py`/`durable.py`, `telemetry/session.py`,
`daemon/session_expiry.py`, `sessions/compression.py`.

Key findings: seven+ parallel "session"-like constructs; two incompatible
SQLite `SessionStore` classes used by channel adapter vs webhook paths;
`/v1/sessions` imports a non-existent `openjarvis.sessions.store`; `EventBus`
has no session/turn/event correlation and only unused `SESSION_START/END`
types; `AgentStreamBridge` subscribes globally (concurrent SSE cross-talk
risk); no turn ID/fencing outside voice; no shared mic/speaker lease for CLI
voice vs wake runtime; no inference admission control; sync/threaded backends
cannot be aborted; `ContextVar` correlation is lost across coordinator thread
pools; CLI chat keeps history only in memory.

### 76.2 Deliverable

- `docs/architecture/UNIFIED_SESSION_CONTRACT.md`: current-state findings
  (with file/line evidence), target session architecture (session/turn model,
  opaque IDs, states, context boundaries, components, authority), the 15-event
  schema table (producer, consumers, required/optional payload, ordering,
  cancellation, error, privacy), lifecycle and cancellation diagrams, four
  cancellation scopes and seven-stage propagation, non-interruptible backend
  orphan/fence policy, stale-turn replacement rules, concurrency/resource
  lease rules, graceful shutdown order, failure scenarios F1-F15, security
  and privacy rules, migration dependencies, acceptance criteria, open
  questions and risks.
- `tests/docs/test_unified_session_contract_doc.py`: guards the required
  sections, status wording, all 15 event table rows, cancellation scopes and
  stages, cited repository file existence, and UTF-8/no-BOM.

### 76.3 Verification (2026-12-18)

- `.venv\\Scripts\\python.exe -m pytest tests/docs
  tests/core/test_events.py tests/sessions
  tests/server/test_session_store.py tests/server/test_stream_bridge.py
  tests/channels/test_channel_turn.py tests/speech/test_voice_session.py -p
  no:cacheprovider -q`: 181 passed, 1 warning.
- No production code or configuration changed; no listener started/stopped;
  no live `jarvis serve`/Ollama processes touched; no commits/resets/checkouts.
  Ledgers written as UTF-8 without BOM.

### 76.4 Standing state

Mission 9a physical items remain pending; P0 is not closed; voice loop is
YELLOW - NOT READY; `MEASURED_OFFLOAD` 2B=25, 4B=0, 9B=20 untouched;
`[compression]` unwired stays OPEN. No claim of implementation, operational
contract, physical mic/speaker verification or latency improvement.

## 77. Mission 10 - Unified Streaming Runtime (design only)

**Status: DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**

### 77.1 Investigation

Inspected the Mission 8 target architecture/roadmap/diagnostic, Mission 9b
session contract, Mission 9a benchmark report, and existing execution paths:
`speech/_assistant_loop.py` (`AssistantLoop`, `LocalResponder`),
`speech/_voice_session.py`, `speech/_wake_runtime.py`,
`intelligence/pipeline.py` (advisory request routing `applied: False`),
`agents/jarvis.py`, `orchestration/coordinator.py`, `tools/_stubs.py`
(`ToolExecutor` gates, `cancel()`), `memory/service.py`,
`memory/request_context.py`, `memory/store.py`, `core/events.py`,
`server/routes.py`, `server/api_routes.py`, `server/stream_bridge.py`,
`channels/turn.py`, `system/core.py`, `engine/ollama.py`, `engine/offload.py`,
`intelligence/model_health.py`, `learning/routing/tiered_policy.py`.

Findings: several parallel execution paths sharing libraries but not sessions,
context, cancellation, admission or telemetry; voice bypasses memory, routing,
tools and traces; global `EventBus` has no session/turn correlation; four
separate prompt builders; no bounded queues/backpressure; no central model
admission or load serialization; per-component failure handling only.
Registered new defect findings 2.0-79 and 2.0-83.

### 77.2 Deliverable

`docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md`: existing-path table;
component responsibilities for Voice Engine, Dialogue Orchestrator, Context
Broker, Fast/Deep Brain, Action Runtime, Memory Engine, Residency Governor,
Task Supervisor, Session Registry/TurnRunner and Event Broker; event-driven
turn flow; concurrency (what runs concurrently/sequentially/cancellable/
retryable), duplicate-action prevention, backpressure, failure isolation and
`RuntimeSnapshot`; comparison with existing implementation; token/latency
budget targets (estimates) against Mission 9a measured numbers; strangler
migration route; open questions, risks and acceptance criteria.

### 77.3 Notes

- Preserves `ToolExecutor` gates, `RequestMemoryProvider` adapter,
  `TieredRouterPolicy` semantics, coordinator, EventBus telemetry mirror; runtime
  introduced behind an off-by-default flag; default inference concurrency 1.
- Explicitly notes M9b contract needs partial STT/token-delta extension before
  P2 streaming work.
- No production code, configuration, listener or process touched.

## 78. Mission 11 - Intelligence Routing (design only)

**Status: DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**

### 78.1 Investigation

Audited `learning/routing/tiered_policy.py` (sticky session, 9B explicit-only,
2B excluded for arithmetic/proof, `FAST_MAX_COMPLEXITY=0.20`,
`FAST_MIN_URGENCY=0.80`, availability fallback + escalation error),
`intelligence/pipeline.py` (advisory routing), coordinator step routing,
`engine/offload.py` (`MEASURED_OFFLOAD` 2B=25/4B=0/9B=20), `engine/ollama.py`
keep-alive/preferred model, `intelligence/model_health.py` and
`model_catalog.py`, voice single startup model, and recorded Phase 12/13 and
Mission 6/9a evidence (including the 4B GPU 3.4-3.9 vs 33.80 tok/s conflict).

### 78.2 Deliverable

`docs/architecture/INTELLIGENCE_ROUTING_DESIGN.md`: hardware/model inventory
with measured benchmark tables and labeled missing measurements; FAST/MAIN/DEEP
roles and task classification with provisional confidence thresholds and
escalation/stickiness/residency/memory-pressure/fallback rules; weighted
comparison A one-model-per-session 3.85, B per-turn switching 2.09, C hybrid
session-pinned 3.94 (proposed decision C with A fallback); measurement gates;
open questions, risks and acceptance criteria. Registered 2.0-79 (no central
admission/residency owner).

### 78.3 Notes

- 2B is not assumed sufficient for all fast tasks; hard-excluded from
  arithmetic/proof; fast lane gated on missing fixed-prompt-set quality
  measurement; 9B explicit escalation only.
- Every turn must record `brain_role`, `model`, `reason_code`, `confidence`,
  `applied`, escalation fields; pinned model never silently substituted.
- `MEASURED_OFFLOAD` unchanged; no thresholds/defaults changed.

## 79. Mission 12 - Unified Memory and Context (design only)

**Status: DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**

### 79.1 Investigation

Audited `memory/store.py` (`Fact` fields trust/id/project/kind/importance/status/
supersede, `FactStore` methods, `recallable` = recallable trust + active),
`memory/service.py` (background thread on `CHAT_EXCHANGE_COMPLETED`, injection
scan/quarantine, TTL, `max_facts`), `memory/recall.py` (0.55 relevance +
0.25 recency + 0.20 importance, `withheld`), `memory/conflicts.py`
(same-channel supersede vs cross-channel conflict), `memory/extractor.py`,
`memory/intelligence.py` (merge keys, outcomes), `memory/request_context.py`
(project resolution, scan limit 24, max facts 6, max chars 4000),
`memory/request_context.py` retrieved docs, `tools/memory_manage.py`
(snapshot/verify), `core/history.py`, session stores, config memory fields.

### 79.2 Deliverable

`docs/architecture/UNIFIED_MEMORY_CONTEXT_DESIGN.md`: current-state gaps;
seven layers (working, conversation, episodic, semantic, procedural,
user-approved persistent preferences, expiring temporary context) with
scope/backing/retention/recall/write authority; retrieval pipeline, ranking,
context construction token budget and truncation digest; confidence labels and
source attribution; contradiction handling; forgetting/expiration/privacy
boundaries; read-back write verification and outcomes; per-surface integration
with completion via session broker `TURN_COMPLETED` deduped by turn; safeguards
matrix; migration dependencies (P4); open questions, risks, acceptance
criteria. Registered 2.0-80.

### 79.3 Notes

- No memory migration; trust/TTL/conflict rules retained; preferences only by
  explicit user approval; `[compression]` wire-or-de-scope remains P4-3 OPEN;
  `MEASURED_OFFLOAD`/voice standing constraints unchanged.

## 80. Mission 13 - Action and Computer Interaction Engine (design only)

**Status: DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**

### 80.1 Investigation

Audited `tools/_stubs.py` `ToolExecutor` gate sequence and `cancel()`,
`security/confirmation.py` (pending/approved/denied/expired, consume, expiry),
`security/capabilities.py` (Capability enum, grants/deny/default_deny),
`security/taint.py`/`boundary.py` (labels, sink policy, outbound scan),
`security/injection_scanner.py`, `security/audit.py` (hash-chained logger),
`security/file_policy.py`, `security/ssrf.py`, `core/execution.py`
(`OperationReceipt`, operation types, safe refs), `core/verification.py`
(executor-only receipts), `core/failures.py` (categories, retry safety,
`may_retry`, `retry_can_duplicate_effect`), `core/history.py`,
`orchestration/coordinator.py` (plan steps, recovery, blocked retry, cancel),
tool inventory (46 modules, read vs write/act), channel approvals.

### 80.2 Deliverable

`docs/architecture/ACTION_RUNTIME_DESIGN.md`: existing primitives vs gaps;
Action Runtime target architecture and `ActionRecord` fields (`action_id`,
`objective`, class, execution/permission state, deadline, idempotency key,
evidence, verification result, failure reason, confirmation ID); lifecycle;
four action classes (read-only/reversible/state-changing/high-impact) with
approval/retry/verification rules and unknown-tool default state-changing;
end-to-end intent/plan/permission/execution/verification/recovery/audit flow;
computer-interaction adapter contract; idempotency ledger; action failure
matrix; comparison and migration dependencies; open questions, risks,
acceptance criteria. Registered 2.0-81.

### 80.3 Notes

- Execution success is separate from verification; read-back mandatory where a
  verifier exists, `not_verifiable` honest otherwise; never claim success from
  command issuance; no auto-retry when effect is possible; no real actions
  executed; existing gates/configs/tests preserved.

## 81. Mission 14 - Supervisor and Reliability (design only)

**Status: DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**

### 81.1 Investigation

Audited `core/failures.py` (categories, `READ_ONLY_TOOLS`/`WRITING_TOOLS`,
`may_retry`, `retry_can_duplicate_effect`, `_NO_EFFECT_CATEGORIES`),
`orchestration/coordinator.py` (bounded recovery, timeout fallback,
`RUN_CANCELLED`, blocked retry), `tools/_stubs.py` `cancel()`,
`speech/_assistant_loop.py` (`LocalResponder`; **Mission 16 correction:** the
original audit cited `WakeSupervisor`/`RecoveryOutcome` here, but they are in
`speech/_wake_supervisor.py:36,90`; the disarmed invariant and wake-turn
recovery belong to that policy component), `speech/_wake_runtime.py` (process
lock, heartbeat 1 s/stale 6 s, state-file allowlist, control commands),
`agents/manager.py` (`_STALE_TICK_SECONDS = 600`, lazy stale overtake),
`server/app.py` (shutdown grace 0.25 s / drain 10 s, worker joins, MCP/history
close), `memory/service.py` background thread, `intelligence/model_health.py`,
`engine/ollama.py`/`offload.py`, STT/TTS device fallbacks,
`daemon/session_expiry.py`/`service.py`/`gateway.py`.

### 81.2 Deliverable

`docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md`: existing primitives with
gaps; supervisor scope/principles (no data flow, detect-classify-act, bounded,
honest, fail isolated, lease-over-lock, frozen live path); failure classes 1-5
mapped to existing categories; supervisor components (Component Registry,
health monitoring, lifecycle, resource monitoring/headroom/queues/thermals/
orphan accounting, deadlines/cancellation, retry policy with budgets); 20-row
runtime failure matrix (detection, class, recovery, retry limit, timeout,
notification, verification); model/audio-device/session recovery; ordered
idempotent graceful shutdown reusing existing bounds; stress scenarios (long
conversation, repeated interruptions, model loading failures, memory pressure,
audio device disconnection, concurrent requests, tool timeouts, application
shutdown plus slow consumer, crash, integrity); comparison, open questions,
risks, acceptance criteria. Registered 2.0-82.

### 81.3 Notes

- Never claim a non-interruptible call stopped; orphan accounting; class 5
  integrity failures fail closed with evidence preserved; audio recovery
  disarms cleanly and never auto-rearms a disarmed session.
- No live listener/Ollama/serve process touched; no thresholds/config changed.

## 82. Master plan - OpenJarvis Unified Architecture (design only)

**Status: ARCHITECTURE DESIGN COMPLETE - IMPLEMENTATION NOT STARTED.**

### 82.1 Deliverable

`docs/architecture/OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md`: consolidates
existing architecture audit, target Unified Streaming Runtime diagram and
component responsibilities, session/event contract, intelligence routing,
memory/context, actions, supervisor, security boundaries, hardware limitations
and performance objectives (measured vs target), migration dependencies and
P0-P7 implementation sequence, migration matrix
(`CURRENT COMPONENT | TARGET COMPONENT | REQUIRED CHANGES | DEPENDENCIES |
ACCEPTANCE TEST`, 24 rows), phase-grouped acceptance test plan, consolidated
decisions/open questions/risks, and required final status.

### 82.2 Tests and verification (2026-12-18)

- `tests/docs/test_architecture_queue_docs.py`: guards UTF-8/no-BOM, status
  wording for Missions 10-14 and master plan, required sections and key terms,
  cited repository file existence, standing constraints, master plan migration
  matrix columns/phase rows, event vocabulary and failure classes.
- `.venv\\Scripts\\python.exe -m pytest tests/docs -p no:cacheprovider -q`:
  76 passed, 1 warning (pytest temp-root warning); existing Mission 9b doc
  test and all prior doc guards included.
- No production code or configuration changed; no listener started/stopped;
  no live `jarvis serve`/Ollama processes touched; no commits/resets/checkouts.
  Ledgers written as UTF-8 without BOM.

### 82.3 Standing state

Mission 9a physical items remain pending; P0 is not closed; voice loop is
YELLOW - NOT READY; `MEASURED_OFFLOAD` 2B=25, 4B=0, 9B=20 untouched;
`[compression]` unwired stays OPEN. No claim of implementation, migration,
operational contract, physical mic/speaker verification or latency improvement.

## 83. Mission 15 - Architecture Readiness Gate (read-only audit)

**Status: READINESS AUDIT COMPLETE - NOT READY FOR IMPLEMENTATION.**

### 83.1 Baseline and documents inspected

- Branch `main`, HEAD `debe66644223943788c843e1c5341b3e421c9f10`; initial
  working tree 573 changed/untracked paths (327 modified, 246 untracked, no
  stashes); no cleanup, commit, reset, checkout or revert performed.
- Inspected Mission 9b session contract, Missions 10-14 design docs, master
  plan, Mission 9a P0 report, physical calibration procedure,
  `production-routing.md`, `jarvis-performance-architecture.md`,
  `JARVIS_VOICE_AUDIT.md`, ledgers and cited source interfaces.
- Mission 9c architecture review documents are **ABSENT**; the only `9c`
  registry hit is the unrelated `P0-9c` verifier-health entry. Recorded as
  missing rather than substituted.

### 83.2 Deliverables

- `docs/architecture/ARCHITECTURE_READINESS_GATE.md`: document inventory,
  25-item cross-document traceability matrix with classifications, verified
  conflicts/ambiguities C-01..C-13, hardware/language realism, complexity and
  reuse audit, dependency graph summary, GATE 0-5 definition/evidence and
  verdict.
- `docs/architecture/IMPLEMENTATION_DECISION_REGISTER.md`: decisions A-F
  (A1-A6, B1-B7, C1-C9, D1-D8, E1-E7, F1-F7) with options, recommendations,
  evidence, affected components/docs, dependencies, required tests and
  approval status; all remain unapproved.
- `docs/architecture/IMPLEMENTATION_MIGRATION_SEQUENCE.md`: dependency-derived
  phases M0A-M9 with dependencies, affected components, compatibility,
  interface changes, data migration, tests, rollback, resource impact, failure
  conditions and acceptance/gate per phase; critical path, parallel work,
  kill criteria and gate mapping.
- `tests/docs/test_architecture_readiness_gate_docs.py`: structural guards
  for deliverables, sections, T01-T25, GATE 0-5, decisions/statuses, migration
  fields/dependencies, standing constraints, citations and no
  implementation-complete/READY claims.
- Verified findings registered as 2.0-84 (WakeSupervisor citation), 2.0-85
  (terminal cancellation event ambiguity), 2.0-86 (master-plan phase overlap
  and missing dual-store migration/rollback mapping).

### 83.3 Verified findings and gate result

- Source citation mismatch: `WakeSupervisor`/`RecoveryOutcome` live in
  `speech/_wake_supervisor.py:36,90`; `_assistant_loop.py:1399` is
  `LocalResponder`.
- Contract terminal-event inconsistency: 15-event alphabet permits only
  `TURN_COMPLETED|TURN_FAILED`, while the `INTERRUPTED` row/notes mention
  `TURN_CANCELLED`; cancellation reason enum not closed.
- Current source has two `SessionStore` implementations and `/v1/sessions`
  imports missing `openjarvis.sessions.store` (2.0-73/74); no concrete data
  migration/rollback mapping in the master plan.
- Context ownership overlaps among SessionHandle/TurnRunner, Context Broker
  and Memory Engine retrieval; component naming overlaps (`Session actor` vs
  TurnRunner/SessionHandle).
- Master plan phases overlap on admission (P1/P2/P3), Context Broker
  (P2/P4), Action Runtime (P2/P5) and supervisor (P2/P6).
- High-impact confirmation can be disabled by `enforce_tool_confirmation`
  unless explicitly exempted; recognized voice text alone must never
  authorize high-impact actions.
- EventBus mirror privacy wording needs an allowlist; orphan hard timeout and
  retention lack values; M11 quality/swap/concurrency/headroom measurements
  are missing.
- Physical Mission 9a items still pending; P0 is not closed; voice loop
  YELLOW - NOT READY; `MEASURED_OFFLOAD` verified 2B=25/4B=0/9B=20; no Uzbek
  STT/TTS/mixed-language evidence (Kokoro voice map has no Uzbek prefix).
- GATE 0-5 all **NOT PASSED**. Final verdict: **NOT READY FOR
  IMPLEMENTATION**. Exact next mission: Mission 16 - Architecture Remediation
  and Decision Sign-Off (documentation-only), with the user-performed Mission
  9a physical run in parallel.

### 83.4 Tests and constraints

- `.venv\Scripts\python.exe -m pytest tests/docs -p no:cacheprovider -q`:
  **92 passed, 1 warning** (pytest temp-root warning), 2026-12-18.
- No production source/config changed; no model placement/`MEASURED_OFFLOAD`
  change; no STT/TTS/wake/audio/language setting change; no downloads/
  installs; no listener/`jarvis serve`/Ollama/Windows setting start/stop/
  restart; no P0 closure; no physical hardware verification claim; no commit/
  reset/checkout/stash. Deliverables and ledgers written UTF-8 without BOM.

## 84. Mission 16 - Architecture Remediation and Decision Sign-Off

**Status: REMEDIATION COMPLETE - AWAITING USER APPROVAL.**
**Implementation remains blocked; GATE 0-5 remain NOT PASSED; no user approval,
measurement or physical acceptance is recorded.** Documentation and doc guards
only; no production source, configuration, model placement, threshold, STT/TTS
language or device change; no listener/service/Ollama operation; no physical
test executed.

### 84.1 Deliverables and document remediation

- `docs/architecture/ARCHITECTURE_REMEDIATION_REPORT.md`: 11-part report
  (initial/final Git status, C-01-C-13 resolutions/dispositions, conflicts open,
  decisions technically finalized, measurements, user approvals, physical
  checklist, docs changed, exact test result, blockers, exact next action).
- `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`: proposed final
  decisions A1-F7 (44 rows), owners, acceptance tests, statuses, measurement
  protocols for B3/B4/B5/C1/C4/C5/C8/D2 plus C-12/C-13, approval template; all
  25 decisions remain unapproved.
- `docs/architecture/USER_APPROVAL_REQUIRED.md`: 16 numbered pending entries
  (A3, A5, B6, C5, C7, D4, D5, D6, D8, E1, E2, E3, E4, E5, F3, F4) with exact
  decision, recommended option, alternatives, advantages/risks, impact,
  reversibility and consequence if pending; none approved.
- `docs/architecture/PHYSICAL_ACCEPTANCE_CHECKLIST.md`: all Mission 9a pending
  items (wake calibration, six wake trials, four STT phrases, physical
  voice-turn baseline, wake/STT acceptance 2.0-55/2.0-56, barge-in contention,
  playback quality, STT candidate comparison, optional 4B GPU repeat) with
  evidence, script/procedure, user participation, prohibited claims; all
  PENDING and not run.
- `docs/architecture/OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md`: Mission 16
  status/pointers, corrected `WakeSupervisor` citations, shared-contract
  arbitration §3.1 (18 shared contracts), canonical component names §3.2,
  closed `TURN_FAILED.reason` enum and 15-event schema, strict EventBus mirror
  allowlist, orphan policy without invented numeric values, canonical session
  store migration/rollback §4.1, high-impact non-bypass (E5 pending approval),
  C-12/C-13 evidence boundaries/protocols, authoritative M0A-M9 with P0-P7 as
  communication aliases only, corrected matrix rows, consolidated decisions and
  final status.
- `docs/architecture/UNIFIED_SESSION_CONTRACT.md`: ownership arbitration and
  canonical store references; `INTERRUPTED` optional/non-terminal,
  `TURN_COMPLETED`/`TURN_FAILED` terminal rows and notes; strict EventBus
  mirror allowlist; open question 1 design-resolved pending owner sign-off.
- `docs/architecture/UNIFIED_STREAMING_RUNTIME_DESIGN.md`: corrected
  `WakeSupervisor` source (`speech/_wake_supervisor.py`, `LocalResponder` in
  `_assistant_loop.py`), canonical `SessionHandle`/`TurnRunner` mailbox naming,
  Task Supervisor/Telemetry split, M0A-M9 phase mapping/P2 wiring, A3/B1 status.
- `docs/architecture/UNIFIED_MEMORY_CONTEXT_DESIGN.md`: references master plan
  §3.1 arbitration for Context Broker/Memory Engine/SessionHandle/TurnRunner.
- `docs/architecture/SUPERVISOR_RELIABILITY_DESIGN.md`: wake-turn policy source
  corrected, canonical mailbox naming and legacy alias note.
- `docs/architecture/ACTION_RUNTIME_DESIGN.md`: C-07/E5 proposed high-impact
  non-bypass rule and open question Q1 status (awaiting user/security approval).

### 84.2 Ledger and test results

- `JARVIS_DEFECT_REGISTRY.md`: 2.0-84/85/86 recorded as remediated in
  documentation (awaiting approval/implementation); 2.0-82 retains its OPEN
  production finding with a corrected `WakeSupervisor` citation note; all
  production/physical defects (2.0-55/56, 2.0-73/74/76/78-83) remain OPEN.
- Prior paragraph 81.1 citation corrected with a Mission 16 note (WakeSupervisor
  in `speech/_wake_supervisor.py:36,90`; `_assistant_loop.py:1399` is
  `LocalResponder`).
- New focused guards:
  `tests/docs/test_architecture_remediation_docs.py` (C-01-C-13 dispositions,
  no fabricated approvals/measurements, single shared-contract authority,
  physical checklist coverage, implementation blocked while blockers remain,
  explicit migration dependencies/rollback, UTF-8/no-BOM, 11 report parts,
  16 pending approval entries with fields, 44 decision rows and measurement
  protocols).
- `.venv\Scripts\python.exe -m pytest tests/docs -p no:cacheprovider -q` with
  `HF_HUB_OFFLINE=1` and cleared XDG env: **112 passed, 1 warning** (pytest
  temp-root warning), 2026-12-18.
- Final Git state: branch `main`, HEAD
  `debe66644223943788c843e1c5341b3e421c9f10`, 580 changed paths = 327 modified,
  253 untracked, 0 other, 0 stashes; initial baseline was 576 paths = 327
  modified, 249 untracked. No commit/reset/checkout/revert/stash or destructive
  Git operation.

### 84.3 Verified result and remaining blockers

- Final verdict: **REMEDIATION COMPLETE - AWAITING USER APPROVAL**. This means
  documentation is internally reconciled; it does not mean implementation-ready.
- Remaining blockers: 16 user approvals (none approved); measurement values
  B3/B4/B5/C1/C4/C5/C8/D2 and C-13 routing/quality set unresolved (protocols
  defined, no invented defaults); all Mission 9a physical items pending (P0 not
  closed, voice loop YELLOW - NOT READY, 2.0-55/56 OPEN); Mission 9c architecture
  review documents ABSENT; no Uzbek/mixed-language evidence; production defects
  2.0-73/74/76/78-83 remain OPEN; GATE 0-5 remain NOT PASSED.
- Exact next action: user reviews `USER_APPROVAL_REQUIRED.md`, performs the
  Mission 9a physical baseline using `OPENJARVIS_PHYSICAL_CALIBRATION_PROCEDURE.md`
  and `PHYSICAL_ACCEPTANCE_CHECKLIST.md`, records measurement protocols, then a
  separate readiness rerun decides gates and any implementation phase.

---

## 85. Mission 17 - User Decision Formalization, Architecture Consistency & Documentation Integrity

**Date:** 2026-12-18. **Type:** documentation-only; production implementation NOT AUTHORIZED; no production source/config/routing/Ollama/STT/TTS/mic/speaker/wake change; no download/install/live-service/hardware operation; no commit/reset/checkout/revert/clean/stash/delete.

### 85.1 Registered user approvals (2026-12-18)

The user's 16 explicit policy approvals from the Mission 16 conversation are
registered separately in the single canonical Mission 17 approval register,
`docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` §5: A3, A5, B6, E5,
C5, D4, D5, D6, D8, E1, E2, E3, E4, F3, F4, C7. Each row records status
**USER_APPROVED**, source "explicit user confirmation in the Mission 16
conversation", date 2026-12-18, policy, scope/limitations, unresolved technical
details, related docs and implementation authorization **NOT GRANTED**. The
other 28 rows in the 44-row register are not user-approved. B4 is not
user-approved and remains measurement required; C5 is approved at policy level
only with measurement gate and future enablement approval open. Mission 16
historical documents (`ARCHITECTURE_REMEDIATION_REPORT.md`,
`USER_APPROVAL_REQUIRED.md`) remain historical with Mission 17 pointer notes.

### 85.2 Documentation changes

- `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md`: Mission 17
  header/status vocabulary, 16 row statuses with historical Mission 16 status
  preserved, B4 clarification, C5 caveat, canonical §5 approval register.
- `docs/architecture/MISSION_17_OPEN_DECISIONS.md` (new): OD-01-OD-41 open
  technical decisions register; recommendations not approvals.
- `docs/architecture/MISSION_17_DECISION_FORMALIZATION_REPORT.md` (new):
  baseline, 16 approvals, consistency matrix, B4/C5 investigation, open
  decisions, state A-F boundary, tests, Git integrity, verdict.
- `docs/architecture/OPENJARVIS_UNIFIED_ARCHITECTURE_MASTER_PLAN.md`: Mission 17
  status, 16 approved/28 not approved, count corrected to 44 rows, B4/C5 notes,
  §3.1/§6/§7/§9 status references for the 16 policies.
- Living design status references updated with implementation NOT AUTHORIZED:
  `UNIFIED_SESSION_CONTRACT.md` (A3/A5), `UNIFIED_STREAMING_RUNTIME_DESIGN.md`
  (A3), `INTELLIGENCE_ROUTING_DESIGN.md` (C5/C7), `UNIFIED_MEMORY_CONTEXT_DESIGN.md`
  (D4/D5/D6/D8), `ACTION_RUNTIME_DESIGN.md` (B6/E1/E2/E3/E4/E5),
  `SUPERVISOR_RELIABILITY_DESIGN.md` (F3/F4).
- `docs/architecture/IMPLEMENTATION_MIGRATION_SEQUENCE.md`: Mission 17 note
  (policy approvals are not implementation authorization; A6 not approved; no
  phase authorized) and M1 dependency correction.
- `docs/architecture/USER_APPROVAL_REQUIRED.md` and
  `docs/architecture/ARCHITECTURE_REMEDIATION_REPORT.md`: historical pointer
  notes only; Mission 16 wording preserved (report count annotated as 44 rows
  with historical "25" wording note).
- Guards: `tests/docs/test_architecture_remediation_docs.py` minimally adapted
  to Mission 17 status while retaining Mission 16 historical checks; new
  `tests/docs/test_mission17_decision_formalization_docs.py`.

### 85.3 Tests and final Git state

- Documentation tests (with `HF_HUB_OFFLINE=1`, cleared XDG):
  `132 passed, 1 warning` (latest run `in 3.20s`) — 0 failed, 0 errors, 0 skipped. The one
  warning is the pre-existing `tests/conftest.py:105` pytest temp-root notice
  (`pytest-of-i7` not writable; temp dirs redirected under
  `C:\Users\i7\AppData\Local\Temp\openjarvis-pytest-temproot\pytest-of-i7`).
  Mission 17 guard failures encountered during authoring were test-wording
  fixes in `tests/docs/test_mission17_decision_formalization_docs.py`, not
  weakened documentation.
- Hardware/production-service tests: NOT PERFORMED (out of scope).
- Final Git state: VERIFIED against the saved 580-path baseline — 582 paths =
  327 modified, 255 untracked, 0 other, 0 stashes on `main` at
  `debe66644223943788c843e1c5341b3e421c9f10`. Only delta = two new untracked
  docs (`MISSION_17_DECISION_FORMALIZATION_REPORT.md`,
  `MISSION_17_OPEN_DECISIONS.md`); no unexpected changes; no production
  source/config change; no commit/reset/checkout/revert/clean/stash/delete;
  all 16 edited/new docs and test files verified UTF-8 without BOM.
- Final verdict: **DOCUMENTATION COMPLETE**. Technical readiness NOT
  ESTABLISHED; measurements INCOMPLETE; implementation authorization NOT
  GRANTED; implementation completion NOT APPLICABLE; physical acceptance NOT
  VERIFIED; GATE 0-5 remain NOT PASSED; voice loop YELLOW - NOT READY; P0 not
  closed; `[compression]` OPEN; Mission 9c docs ABSENT.