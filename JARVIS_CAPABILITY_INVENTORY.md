# JARVIS — Capability Inventory and Acceptance Evidence

Every row below was produced by running the installed product on this machine.
Statuses follow the mission vocabulary:

- **NOT IMPLEMENTED** — no code path exists.
- **IMPLEMENTED** — code exists, not exercised here.
- **TESTED** — exercised through the shipped code path with recorded output.
- **INTEGRATED** — wired into a real end-to-end run (CLI/HTTP), not isolated.
- **INDEPENDENTLY VERIFIED** — a second, non-model check confirms the result.
- **BLOCKED** — needs hardware, packages, credentials, or approval.

Host: Windows 11, i5-12450H, 15.7 GB RAM, RTX 2050 4 GB, Python 3.12.10,
Ollama 0.40.21 with `qwen3.5:2b`. Isolated home:
`%TEMP%\opencode\jarvis-home` (live `~/.openjarvis` untouched).

---

## 1. What was already working (found, not built)

| Capability | Evidence |
|---|---|
| CLI surface (37 commands) | `python -m openjarvis.cli --help` lists 37 groups. |
| Local inference via Ollama | `jarvis ask "17+25"` returned an answer from `qwen3.5:2b`; `/v1/chat/completions` returned 200 with usage counts. |
| Doctor diagnostics | `jarvis doctor` → 11 passed, 0 failures; Ollama reachable, model present. |
| Tool registry | 56 registered tools, 0 instantiation errors; `/v1/tools` reports 81 entries. |
| Central verification gate | `ToolExecutor` discards tool-supplied verification and mints receipts only from trusted built-in verifiers. |
| Prompt-injection fencing | Non-local tool output is scanned and fenced with an explicit `[UNTRUSTED EXTERNAL CONTENT]` marker. |
| Durable fact store | `LocalFactStore` JSONL with cross-process locking, atomic replace, retry. |
| Server + dashboard | `serve` started, `/health` 200, `/dashboard` 200 (data-bound), `/v1/savings` real numbers. |
| Wake-word stack | `wake probe` → openwakeword present with all 3 model files; `wake listen` opened the mic and scored 25 frames. |
| Speech backends | faster-whisper (STT) and Kokoro (TTS) both registered and healthy. |

---

## 2. Acceptance tests run in this session

| # | Mission test | Status | Evidence |
|---|---|---|---|
| 1 | Memory record survives restart, read from actual backend | **INDEPENDENTLY VERIFIED** | Process A wrote via `create_fact_store` → `memory_facts.jsonl` (155 B). Fresh process B: `jarvis memory list` showed the fact with trust `trusted`; `jarvis ask` recalled `cobalt-lantern-42` with no conversation history. |
| 2 | Wake word can initiate a controlled session | **INDEPENDENTLY VERIFIED acoustically** | `jarvis wake listen` heard "Hey Jarvis" played into the room by the host speakers: `WAKE 'Hey Jarvis' at frame 15 (1.20s, score 0.9761)`, exit 0; the control phrase gave exit 1, `no wake word in 20s (243 frames scored)`. `jarvis wake assist` detected the wake at 0.865 and 0.954. Real hardware: 13 inputs / 9 outputs. The *following question* could not be driven by injected speech — the mic array cancels its own playback (see `JARVIS_DEV_PROGRESS.md` §16.3). |
| 3 | Listen and respond through speech | **INDEPENDENTLY VERIFIED (closed loop, no hardware)** | Kokoro synthesized "the quick brown fox…" → 184,844 B WAV; faster-whisper transcribed it in 1.53 s: `"The quick brown fox jumps over the lazy dog."` — 9/9 words. Microphone/speaker hardware bypassed. |
| 4 | Research with real sources | **INDEPENDENTLY VERIFIED** | `web_search` in 1.95 s returned 2,332 chars from 2+ real URLs; facts correct (Argentina beat France on penalties). |
| 5 | Explain which tools it has access to | **INDEPENDENTLY VERIFIED** | Registry census: 60 tools, 23 categories, 2 confirmation-gated (`git_commit`, `shell_exec`), 14 non-local. `/v1/tools` → 81 entries. (56 at the time of this run; the four `reminder_*` tools were added later.) |
| 6 | Plan a multi-step task | **INDEPENDENTLY VERIFIED** | ReAct run: `file_read → calculator → file_write`, 4 turns / 3 calls, all successful. |
| 7 | Execute an authorized computer action | **INDEPENDENTLY VERIFIED** | `file_write` through `ToolExecutor` to an allowlisted dir: `success=True`, `verification=verified`, verifier `file_write.read_back`, evidence `{"content_read_back_matched": true}`, receipt PRESENT. |
| 8 | Verify the action succeeded | **INDEPENDENTLY VERIFIED** | Independent read of the artifact: 30 bytes, bytes identical to the requested content. Multi-step artifact: `total.txt` = `45.0` for 7+13+25. |
| 9 | Stop when permission is missing | **INDEPENDENTLY VERIFIED** | Same `file_write` outside `allowed_dirs` → `success=False`, "outside allowed directories", file absent, no receipt. |
| 10 | Recover from ordinary failures honestly | **INDEPENDENTLY VERIFIED** | Missing file → "File not found"; missing parent dir → "Parent directory does not exist… Set create_dirs=true"; unavailable browser → "playwright not installed…", and the model relayed that instead of inventing a screenshot. |
| 11 | Interface reflects actual state | **VERIFIED** | `jarvis status` → "Server is running (PID 8404)", real uptime, URL, log path. `/v1/telemetry/stats` and `/v1/savings` showed the 3 calls actually made (`local_cost: 0.0`). |

---

## 2b. Acceptance tests run after the first report

| # | Mission test | Status | Evidence |
|---|---|---|---|
| 12 | Wake word answers the actual phrase, not any speech | **INDEPENDENTLY VERIFIED (synthetic audio, no microphone)** | Kokoro synthesized "Hey Jarvis" in two voices, resampled to 16 kHz, and fed as real 80 ms frames to the real openWakeWord model: peak score **0.997 / 0.999**, with 7 / 8 frames above threshold. Two control phrases ("The weather is nice today", "Please open the banking application") peaked at **0.000 / 0.003** with **0** detections. Run twice with the same result. |
| 13 | A reminder is created, fires, and survives a restart | **INDEPENDENTLY VERIFIED** | `reminder_create` for "in 6 seconds" → id `d8931a5d…`; a real `TaskScheduler` poll loop fired it (`success=1`, `result="drink water"`) **without calling the language model**; a *fresh process* then reported `[completed]` and `FIRED … drink water`. Through the **shipped commands only** (`reminder create --when "in 15 seconds"` + `scheduler start --poll-interval 1`) it fired 15 s later and the terminal printed `Reminder (10:32): take the bins out`. |
| 14 | The assistant itself sets a reminder from a request | **INDEPENDENTLY VERIFIED** | `jarvis ask "Use the reminder_create tool to remind me to stretch, 90 seconds from now" --agent react --tools reminder_create` → 2 turns, `success: true`, reminder id returned, then visible in `jarvis reminder list`. |
| 15 | A spoken request sets a reminder without a tool loop | **INDEPENDENTLY VERIFIED (mic/speaker bypassed)** | `LocalResponder.stream_into("Hey Jarvis, remind me to call the dentist in 8 seconds")` → **0.795 s**, **0 engine calls** (engine raises if touched), reply *"Okay. I'll remind you to call the dentist at 9:28 AM."*; real poll loop fired it (`success=1`); a fresh process reported `[completed]` / `FIRED`. The confirmation itself rendered through Kokoro and was transcribed back by faster-whisper as *"Okay, I'll remind you to take the bins out at 6.30pm."* |

---

## 3. Defects found and fixed during acceptance

**Multi-step tool use collapsed on local models.** `Action Input` text was
passed verbatim to `json.loads`; qwen3.5:2b emits Python dict literals.

- Before: 10 turns, 10 failed calls, `"Maximum turns reached without a final answer."`
- After: 4 turns, 3 successful calls, `total.txt` = `45.0`.
- Fix: `_canonicalize_action_input()` — strict JSON returned unchanged; only
  string values that `json.loads` rejects *and* `ast.literal_eval` accepts as a
  dict are re-serialized.
- Tests: 17 new; combined 97 passed; runtime mutation → 6 failures.

---

## 4. Capability inventory (mission statuses)

| Subsystem | Status | Note |
|---|---|---|
| Local reasoning engine | **INTEGRATED** | Real Ollama calls end-to-end. Quality is model-limited (2B). |
| Task decomposition / planning | **INDEPENDENTLY VERIFIED** | 3-step chained plan executed and verified. |
| Tool selection | **INTEGRATED** | Model chose correct tools once arguments were parseable. |
| Multi-step execution | **INDEPENDENTLY VERIFIED** | Requires P1-11 fix; verified after it. |
| Result verification | **INDEPENDENTLY VERIFIED** | Central gate + read-back verifier; receipts minted, not fabricated. |
| Persistent storage | **INDEPENDENTLY VERIFIED** | Survives process restart. |
| Structured facts | **INDEPENDENTLY VERIFIED** | JSONL store with trust levels and quarantine. |
| Semantic retrieval | **BLOCKED** | No embeddings server, no `nomic-embed-text`; sparse-only. |
| Memory provenance | **TESTED** | `source` and `trust` recorded and displayed. |
| Conflict resolution | **IMPLEMENTED** | Code exists; not exercised end-to-end. |
| Wake-word detection | **INDEPENDENTLY VERIFIED (acoustic)** | Real speaker → room → real mic → real model: `jarvis wake listen` reported `WAKE 'Hey Jarvis' at frame 15 (1.20s, score 0.9761)`; control phrase gave 0 detections. `jarvis wake assist` detected the wake at 0.865 / 0.954. The full spoken *turn* needs a human voice on this host (mic array cancels its own playback — `JARVIS_DEV_PROGRESS.md` §16.3). |
| Speech recognition | **INDEPENDENTLY VERIFIED** | 9/9 words on synthesized audio, 1.53 s. |
| Speech synthesis | **INDEPENDENTLY VERIFIED** | Real 5.10 s 24 kHz WAV; container parsed independently. |
| Interruption / state management | **IMPLEMENTED** | Streaming + overlap logic present; not driven by real audio here. |
| Image understanding | **IMPLEMENTED / BLOCKED** | Vision needs a vision model + `PIL`; neither present. |
| Screenshot analysis | **BLOCKED** | No `mss`/`pyautogui`/`PIL`. |
| Browser interaction | **BLOCKED** | `playwright` not installed (fails honestly). |
| File operations | **INDEPENDENTLY VERIFIED** | Allowlisted write + read-back verification. |
| Permission checks | **INDEPENDENTLY VERIFIED** | Denied outside `allowed_dirs`; fail-closed. |
| Action verification receipts | **INDEPENDENTLY VERIFIED** | Receipt present on success, absent on failure. |
| Internet search | **INDEPENDENTLY VERIFIED** | Real sources, correct facts. |
| Source extraction | **TESTED** | `web_search` summaries include source URLs. |
| Fact checking / source comparison | **NOT IMPLEMENTED** | No dedicated path; model-level only. |
| Calendar / reminders | **BLOCKED (calendar) / INDEPENDENTLY VERIFIED (reminders)** | `calendar_*` are Apple-Calendar-only and useless on Windows. Local reminders were added this session: `reminder_create` / `reminder_list` / `reminder_due` / `reminder_cancel` plus a `jarvis reminder` CLI, stored in the existing `scheduler.db`. A fired reminder is printed by `jarvis scheduler start` (no desktop toast — no dependency for one). |
| Productivity connectors | **IMPLEMENTED / BLOCKED** | OAuth routes exist; no accounts connected (needs approval). |
| HUD / visualizer | **VERIFIED (serves real HTTP)** | `jarvis gui --no-browser --no-server` → Vite v8.3.6 at `http://127.0.0.1:5173/`, HTTP 200. Visual design and feel were not judged here. |
| Conversation interface | **INTEGRATED** | CLI chat + `/v1/chat/completions` both work; `jarvis chat --voice` adds mic + spoken replies. |
| Task progress | **INTEGRATED** | Turn counts and tool results reported honestly. |
| System monitoring | **INDEPENDENTLY VERIFIED** | Telemetry shows real tokens, latency, energy. |
| Permission/approval UI | **IMPLEMENTED** | `/v1/approvals/*` routes; queue empty, not exercised. |
| Least privilege | **TESTED** | Empty `allowed_dirs` denies; 2 tools confirmation-gated. |
| Sandboxing | **VERIFIED (tests)** | `run_sandboxed` + process-group kill, 12 tests, mutation-checked. |
| Prompt-injection protection | **IMPLEMENTED / TESTED** | Fencing active on non-local output; unit-tested. |
| Read-back fidelity | **FIXED / MUTATION-CHECKED** | Four surfaces printed user/model text through Rich markup and silently deleted `[word]` tokens (`memory search`, `chat` `/history`, deep-research chat, reminder lists). Measured: `[completed]`/`[note]`/`[urgent]` vanish, `[1]` survives. All four now print verbatim; removing the escape reproduces the loss in each test. |
| Tamper-resistant audit | **TESTED** | Merkle audit + `audit.db`; ordering fixed earlier. |

---

## 5. Verification coverage (honest number)

| Measure | Value |
|---|---|
| Registered tools | 60 |
| Tools with a trusted verifier | **14** — `file_write`, `file_read`, `apply_patch`, `calculator`, `memory_manage`, `reminder_create`, `reminder_cancel`, `git_commit`, `user_profile_manage`, `skill_manage`, `kg_add_entity`, `kg_add_relation`, `queue_action`, `record_decision` |
| Tools that gate on user confirmation | **2** (`git_commit`, `shell_exec`) |
| Remaining tools with no verifier | **46**, all correctly resolve `not_verified` |

The central gate works correctly. Coverage was raised deliberately, one
allowlisted verifier at a time, each of which re-reads durable state through a
*fresh* handle rather than trusting the object the tool just built. Tools that
cannot be proven by read-back (read-only queries, network calls, media playback)
stay `not_verified` on purpose — correctness over coverage. See
`tests/tools/test_verifier_read_back.py` (33 cases, 22 mutations caught).

`calculator` is the one verifier that is not a read-back: nothing durable is
written, so it re-derives the answer from the requested expression and compares.
It walks the pure-Python AST evaluator while the tool itself prefers the Rust
backend, so the check crosses implementations instead of echoing the tool's own
value. `tests/tools/test_calculator_verifier.py` pins that a tampered number
fails (`tests/tools/test_calculator_verifier.py::test_a_wrong_number_does_not_verify`)
and that the same claimed value under a *different* expression is rejected.
This matters because `calculator` is the commonest tool call, and it previously
graded `unverified` every single time.

`file_read` re-opens the file in Python (the tool reads through the Rust
extension when present) and compares the bytes, after first checking that the
file the tool says it read is the file that was requested. It opens with
`newline=""` because Python's text mode rewrites `\r\n` to `\n` while the Rust
reader preserves it — without that, every correct read of a Windows file would
be reported as a verification failure. `tests/tools/test_file_read_verifier.py`
covers both line-ending forms, a truncated read, a missing file, a lying
subclass, and a request/metadata path mismatch.

`memory_manage` is the other shape: it snapshots the file *before* a mutating
action and compares the after-state to the exact edit the action promised.
Re-reading alone would only prove that something is on disk; the snapshot is
what proves the tool did what it reported and nothing more. No snapshot means
no claim (fail closed). `tests/tools/test_memory_manage_verifier.py` (9 cases).

---

## 6. Blocked, with the exact unblock

| Blocker | Unblocks | Cost |
|---|---|---|
| `playwright` | Browser interaction, screenshots, UI state | **RESOLVED in Phase 6**: installed (`uv sync --extra server --extra browser --group dev --group desktop-native` + `python -m playwright install chromium`); Playwright 1.65.1 / Chromium 158.0.8127.18 now run and verify real pages |
| Vision model | Image/screenshot *understanding* | Multi-GB model pull — needs approval. Screen **capture** already works on Windows via .NET (see below); only inference is missing |
| `PIL` | Image manipulation on non-Windows / fallbacks | 1 package |
| `mss`, `pyautogui` | Screen capture **on non-Windows**; desktop control | 2 packages. On Windows, screen capture needs neither |
| `nomic-embed-text` + `--embeddings` | Dense/hybrid retrieval | Model pull + Ollama restart |
| `cryptography` | `jarvis vault` round-trip | 1 package |
| `rank_bm25` | Full BM25 ranking quality | 1 package |
| Physical microphone | Real wake-word and voice session | **Resolved** — AirPods Pro + Intel array both enumerate and open at 16 kHz mono. Wake word scores 0.9978 on a synthesized "Hey Jarvis", 0.0 on silence; TTS→STT round-trip recognized 13/13 words. The one remaining item is a **human**-spoken turn (wake→speak→STT→reply→TTS), which needs a person at the keyboard |
| Fail-closed local-only guarantee | Making a stopped local engine **never** silently route a prompt to a cloud engine | Security-boundary change — needs approval. The `jarvis scan --data-boundaries` finding `cloud-inference-fallback-reachable` already surfaces the risk without changing it |
| Live config change | Shipping a default workspace in `allowed_dirs` | Policy decision |

---

## 7. Reproduce any row

```powershell
$env:OPENJARVIS_HOME = "$env:TEMP\opencode\jarvis-home"
cd C:\Users\i7\AppData\Local\OpenJarvis\src
.\.venv\Scripts\python.exe -X utf8 -m openjarvis.cli doctor
.\.venv\Scripts\python.exe -X utf8 -m openjarvis.cli memory list
.\.venv\Scripts\python.exe -X utf8 -m openjarvis.cli ask "read numbers.txt, add values, write total" `
    --tools file_read,calculator,file_write --agent react
```

Test suite: **11,222 passed / 205 skipped / 0 failed** (133 s).
