# OJ-MISSION-10 — FINAL VOICE EXPERIENCE & INSTANT STARTUP — Final Report

## 1. Mission objective and result

OJ-MISSION-10 asked for a truthful, fast-starting always-ready voice runtime on
top of the completed Mission 08/09 work: usable wake listening early, model
warm-up off the wake critical path, no fake `READY`, a windowless per-user
Windows autostart option, regression protection, and an honest split between
automated, simulated, and physical validation.

Implemented result:

- `jarvis wake assist` now builds components once, opens the wake listener and
  microphone immediately, and lets the one-time TTS/STT/LLM warm-up finish in
  the background.
- The runtime publishes two truthful states, `LISTENING_READY` (microphone
  open and wake scoring live) and `MODEL_READY` (warm-up complete), instead of
  a single misleading ready state.
- Expensive TTS discovery (`health()` loading Kokoro/torch/spaCy) is removed
  from synchronous backend selection; TTS, STT and LLM warm-ups run
  concurrently, with a shared import guard for the concrete
  Kokoro/torch vs. openWakeWord/SciPy race found during real measurement.
- The Windows Startup launcher is now a hidden per-user `.vbs` using
  `pythonw.exe` and `WScript.Shell.Run(..., 0, False)`, removes the legacy
  visible `.cmd` on install, is idempotent, and remains a one-shot start (no
  crash-restart loop).
- Default model `qwen3.5:4b`, disabled-by-default 2B fast lane, explicit-only
  9B, approved routing, memory/safety behaviour, quantization, and TTS audio
  synthesis path were not changed.
- Two fresh isolated real-process runs reached usable wake in **11.1 s and
  11.8 s from process launch** (5.8 s and 6.2 s after runtime start), versus
  the old session's aggregate full-ready `startup_ms` of **98.25 s**.

## 2. Implemented changes

### 2.1 Deferred fast startup and truthful states

- `src/openjarvis/speech/_assistant_loop.py`
  - Added `AssistantLoop(..., deferred_startup=False)` and
    `build_assistant_loop(..., defer_warmup=False)`.
  - Only real `jarvis wake assist` passes `defer_warmup=True`; direct callers
    and test/fake loops keep the historical synchronous lifecycle.
  - In deferred mode the wake detector and listener are created before
    STT/TTS resolution, and the detector is preloaded on a background
    `wake-detector-warm` thread.
  - `run()` emits `detector_ready` in deferred mode instead of the aggregate
    `ready` event. `listening_ready` is emitted only from the listener's
    `on_stream_open` callback after the first real microphone stream opens.
  - TTS, STT and LLM warm-up stages now run in separate worker threads joined
    by the `speech-warm` coordinator before `mark_complete()`; telemetry
    recording is serialized with a lock.
- `src/openjarvis/speech/_always_ready.py`
  - Added `RuntimeState.LISTENING_READY` and `RuntimeState.MODEL_READY`.
  - Added split metrics `wake_detector_ready_ms`, `microphone_ready_ms`,
    `listening_ready_ms`, `usable_wake_ms` and `model_ready_ms`.
  - Deferred `start()` returns after component build without waiting for
    warm-up and without speaking the startup greeting. A
    `runtime-warmup-watch` thread observes warm-up completion and promotes the
    runtime to `MODEL_READY` only after warm-up actually completes.
  - `shutdown()` stops and joins the watcher.
- `src/openjarvis/cli/wake_cmd.py`
  - `wake assist` passes `defer_warmup=True`.
  - Console output is truthful: `INITIALIZING` → diagnostics →
    `wake detector ready; opening microphone...` → `LISTENING_READY` →
    `MODEL_READY` → `SHUTTING_DOWN` → `Voice mode off.`
  - `wake status` displays `usable wake` and `model ready` timings when
    present.

### 2.2 Discovery, parallel warm-up and import coordination

- `src/openjarvis/speech/kokoro_tts.py`
  - Added lightweight `KokoroTTSBackend.available()` using
    `importlib.util.find_spec("kokoro")`, with an explicit
    `sys.modules["kokoro"] is None` absence check, without importing/loading
    Kokoro, torch or spaCy. This removes the previously dominant ~80 s cold
    synchronous discovery/model load.
  - Guarded the lazy Kokoro import with the shared heavy-import lock.
- `src/openjarvis/speech/_tts_discovery.py`
  - Backend selection prefers `candidate.available()` when present, falling
    back to `health()` for backends without the cheap probe.
- `src/openjarvis/speech/_import_guard.py` (new)
  - Process-wide re-entrant `HEAVY_IMPORT_LOCK`.
- `src/openjarvis/speech/_openwakeword.py`
  - openWakeWord's lazy import now runs under the same lock. During real
    parallel measurement, openWakeWord imported scikit-learn/SciPy while the
    TTS thread imported torch; SciPy's array-api helper inspected a partially
    initialized torch (`torch` had no `Tensor`) and aborted detector loading.
    The lock serializes only the first-time third-party imports; model loading
    remains concurrent.
- `src/openjarvis/speech/_wake_listener.py`
  - `prepare()` is idempotent and thread-safe using `_prepare_lock`, so the
    preload thread and `AssistantLoop.run()` can both call it.
  - Added once-only `on_stream_open` callback fired after the first real
    microphone stream opens. `close()` resets prepared state.

### 2.3 Persisted status and metrics

- `src/openjarvis/speech/_wake_runtime.py`
  - Persists the split timing fields in the privacy-safe allowlist.
  - Maps `detector_ready` → `INITIALIZING` (microphone closed, no owner),
    `listening_ready` → `LISTENING_READY` (microphone open, owner
    `wake-listener`, last event `listening_ready`).
  - No audio, transcript or credentials are added to status files.

### 2.4 Windowless Windows autostart

- `src/openjarvis/speech/_wake_startup.py`
  - Windows launcher is `OpenJarvis Wake.vbs` in the current user's Startup
    folder; non-Windows retains an XDG autostart `.cmd`.
  - Windows launcher uses `pythonw.exe` (derived from `python.exe`), sets
    `HF_HUB_OFFLINE=1` only in the launcher's `PROCESS` environment, and runs
    `"…\pythonw.exe" -m openjarvis.cli wake assist --keep-awake` with
    `shell.Run ..., 0, False` (hidden window, do not wait).
  - `install_startup()` is idempotent, writes the new launcher, and removes
    legacy `OpenJarvis Wake.cmd` so sign-in cannot launch both.
  - `uninstall_startup()` removes both current and legacy launchers.
  - The launcher is a one-shot sign-in start, not a restart supervisor.
    Duplicate runtime prevention remains `WakeSessionRuntime`'s exclusive
    session lock; there is no silent crash-restart loop.

### 2.5 Intentionally unchanged

- Default model `qwen3.5:4b`, 2B fast lane disabled by default, 9B
  explicit-only, CPU/GPU/RAM/VRAM-aware scheduling, residency/offloading,
  approved routing, quantization, auto-escalation, preloading policy and
  model-swap rules were not modified.
- Mission 16 memory/safety invariants were not modified.
- TTS synthesis/playback path was not rewritten; Mission 09's crackling
  assessment remains unconfirmed and requires physical speaker validation.
- STT `hotwords` decoding/config behaviour was not changed; proper-noun
  vocabulary remains a configured hint (for example
  `hotwords = "Jarvis, Andijan"`), not a code guarantee.
- The user's real `config.toml` was not edited.

## 3. Exact files changed for OJ-MISSION-10

Product code:

- `src/openjarvis/speech/_always_ready.py`
- `src/openjarvis/speech/_assistant_loop.py`
- `src/openjarvis/speech/_wake_listener.py`
- `src/openjarvis/speech/kokoro_tts.py`
- `src/openjarvis/speech/_tts_discovery.py`
- `src/openjarvis/speech/_import_guard.py` (new)
- `src/openjarvis/speech/_openwakeword.py`
- `src/openjarvis/speech/_wake_runtime.py`
- `src/openjarvis/speech/_wake_startup.py`
- `src/openjarvis/cli/wake_cmd.py`

Tests and documentation:

- `tests/speech/test_final_startup.py` (new; 8 tests)
- `tests/speech/test_wake_runtime.py` (launcher expectations updated;
  idempotent-install/legacy-cleanup test added)
- `docs/architecture/speech.md` (startup readiness, warm-up, import guard,
  windowless launcher documented)
- `docs/architecture/OJ_MISSION_10_FINAL_REPORT.md` (this report)

All changes remain uncommitted and unstaged; the pre-existing dirty/untracked
tree was preserved.

## 4. Exact autostart mechanism and current machine state

Mechanism (Windows):

1. Location: current user's Startup folder
   `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenJarvis Wake.vbs`
   (per-user, no registry write, no admin rights, no power-setting change).
2. Launcher content shape:

   ```vbscript
   ' OpenJarvis Wake - hidden per-user startup launcher.
   Option Explicit
   Dim shell, env
   Set shell = CreateObject("WScript.Shell")
   Set env = shell.Environment("PROCESS")
   env("HF_HUB_OFFLINE") = "1"
   shell.Run """<venv>\Scripts\pythonw.exe"" -m openjarvis.cli wake assist --keep-awake", 0, False
   ```

3. `WScript.Shell.Run` window style `0` hides the child window; `False` means
   the launcher does not wait and is one-shot.
4. `install-startup` is gated by `--confirm-hardware-accepted`. Re-running is
   an idempotent overwrite and deletes legacy `OpenJarvis Wake.cmd`.
   `uninstall-startup` removes current and legacy launchers.
5. No duplicate runtime: `WakeSessionRuntime`'s exclusive lock still owns
   `wake-session.lock`; a second launch fails cleanly as "already running".
6. No restart loop: the launcher is not a supervisor and does not relaunch a
   crashed/exited session.

Current real machine state (inspected, not modified):

- The user's real Startup folder still contains the legacy visible
  `OpenJarvis Wake.cmd` (old command using `python.exe`, setting
  `HF_HUB_OFFLINE=1` and running `wake assist --keep-awake`).
- `OpenJarvis Wake.vbs` is **not** installed yet, because the
  `--confirm-hardware-accepted` human hardware-confirmation gate was not
  supplied by the user to this session.
- The pre-existing live runtime PID `26208` owning the real
  `~/.openjarvis/run/wake-session.json` / lock was left untouched.
- Exact upgrade after user hardware acceptance:

  ```powershell
  jarvis wake install-startup --confirm-hardware-accepted
  ```

  This writes `OpenJarvis Wake.vbs` and removes the legacy
  `OpenJarvis Wake.cmd`.

## 5. Startup measurements before/after

### 5.1 Methodology and caveat

- Baseline: the existing pre-Mission-10 live session's persisted
  `wake-session.json` values (PID `26208`), read only. It has no split
  `usable_wake_ms`; its `startup_ms` was the old aggregate full-ready value
  and included synchronous TTS discovery/model load and warm-up before
  standby.
- New runs: two fresh real `python -B -m openjarvis.cli wake assist
  --keep-awake` subprocesses using the `.venv` Python 3.12 stack, each with an
  isolated `OPENJARVIS_HOME` containing a copy of the user's `config.toml` and
  `HF_HUB_OFFLINE=1`. This avoided the pre-existing live PID `26208` status
  lock. Each run was stopped through the normal isolated `wake stop` control
  path after listening and model readiness were observed.
- Both new runs are **fresh processes with warm machine caches** (no OS
  file-cache purge; the existing live Ollama/runtime may also have kept model
  state warm). They are not controlled cold-disk measurements. The baseline
  old session was the prior real session with a cold model load, so the
  before/after is directionally clear but not a perfectly controlled
  cold-cold experiment.
- No spoken wake word or conversation turn was performed; all counters
  remained 0. Latency-to-answer/TTS playback was not re-measured here.

### 5.2 Results

Runtime-relative timings (ms from `AlwaysReadyRuntime.start()`, persisted
`wake-session.json`):

| Metric | Old baseline session | New Run 1 | New Run 2 |
|---|---:|---:|---:|
| `init_ms` (component build) | 71,703 | 5,140 | 5,422 |
| `startup_ms` (old aggregate / new build return) | 98,250 | 5,140 | 5,422 |
| `warmup_ms` | 18,469 | 11,609 | 11,922 |
| `tts_init_ms` | 4,516 | 11,609 | 11,922 |
| `stt_init_ms` | 0 | 0 | 0 |
| `model_init_ms` | 14,359 | 204 | 172 |
| `wake_detector_ready_ms` | n/a | 5,531 | 5,922 |
| `microphone_ready_ms` / `listening_ready_ms` | n/a | 5,796 | 6,203 |
| `usable_wake_ms` | n/a | **5,796** | **6,203** |
| `model_ready_ms` | n/a (old full ready 98,250) | 16,515 | 17,125 |
| `greeting_spoken` | true | false | false |
| `warmup_completed` | true | true | true |
| `last_error` | empty | empty | empty |
| `end_reason` | live | control stop | control stop |

Process wall-clock from subprocess launch (includes Python/CLI startup before
`AlwaysReadyRuntime.start()`):

| Observed event | New Run 1 | New Run 2 |
|---|---:|---:|
| `INITIALIZING` printed | 5,266 ms | 5,531 ms |
| diagnostics printed | 10,797 ms | 11,453 ms |
| detector ready line | 10,812 ms | 11,484 ms |
| `LISTENING_READY` printed / usable wake wall time | **11,078 ms** | **11,750 ms** |
| `Listening for 'Hey Jarvis'...` printed | 11,109 ms | 11,781 ms |
| `MODEL_READY` printed | 21,797 ms | 22,656 ms |
| `SHUTTING_DOWN` / `Voice mode off.` | 27,984 / 28,016 ms | 27,828 / 27,843 ms |

Both clean runs exited 0 after normal control stop. The target of **< 20 s
usable wake** was met in both measured fresh-process runs (11.1–11.8 s wall;
5.8–6.2 s after runtime start). `MODEL_READY` wall time was ~21.8–22.7 s,
which is useful to know but is not the usable-wake number: the listener and
microphone were already usable at `LISTENING_READY`.

### 5.3 Bottleneck attribution

- Old dominant cost: synchronous `get_tts_backend()` → `health()` loading
  Kokoro/torch/spaCy during init (component profiling showed ~80 s cold /
  `import_kokoro` ~12.8 s), plus detector ONNX load (~6.7 s), engine (~4.1 s)
  and speech import (~2.3 s).
- New `init_ms` (5.1–5.4 s) now excludes Kokoro model loading; discovery uses
  the cheap `find_spec` probe. Detector preload overlaps component build, so
  detector readiness lands close to build completion and the first real
  microphone stream opens ~0.3 s later.
- `warmup_ms` is dominated by the TTS/Kokoro stage (11.6–11.9 s in these
  runs). TTS, STT and LLM stages are concurrent; total warm-up is roughly the
  longest stage plus coordinator overhead, not the sum.
- STT stage reported 0 ms (same as baseline); this mission did not change
  Whisper loading/quality behaviour. `model_init_ms` was very small here
  (~0.2 s) because the local engine/model was already warm in the running
  machine/Ollama state, so this is not a cold engine-load claim.
- The first real `wake assist` smoke run initially exposed the parallel-import
  race (detector thread's SciPy/array-api import seeing a partially initialized
  torch from the TTS thread). After adding `HEAVY_IMPORT_LOCK`, repeated
  isolated runs completed with no detector failure.

## 6. Verification

### 6.1 Automated tests (synthetic, no physical hardware)

- Focused Mission 08/09/10 suite (9 test files, including
  `tests/speech/test_final_startup.py`):

  ```text
  217 passed, 2 warnings in 29.29s
  ```

  `tests/speech/test_final_startup.py` contains 8 tests covering:
  Kokoro `available()` probe without model/import, shared heavy-import lock,
  TTS discovery preferring `available`, windowless launcher content/legacy
  cleanup, deferred runtime `LISTENING_READY`/`MODEL_READY` separation and
  no greeting/blocking, concurrent-safe listener `prepare()` and once-only
  stream-open callback, persisted fast-start event mapping/privacy boundary,
  and concurrent TTS/STT/LLM warm-up overlap.

- Full speech + wake CLI suite:

  ```text
  1219 passed, 1 skipped, 2 warnings in 61.09s
  ```

- Memory, confirmation, routing and runtime-status invariant sweep (15 test
  files):

  ```text
  294 passed, 1 failed
  ```

  The single failure is the pre-existing, unrelated
  `tests/observability/test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed`
  (`reason='string_too_long'` in runtime-status record validation), not
  touched by Mission 10.

- `tests/memory/test_memory_contracts.py`:

  ```text
  9 passed in 5.96s
  ```

  (The earlier Mission 08/09 environment block from a missing compiled
  `openjarvis_rust` extension was not present in this run.)

### 6.2 Concurrency/simulated audio tests

- Synthetic fake-loop tests verify deferred `start()` returns in under 0.5 s
  with no greeting, does not mark model ready until the warm-up event, and
  reports listening and model readiness separately.
- Synthetic fake-detector/fake-stream tests verify concurrent `prepare()` loads
  once and `on_stream_open` fires once across multiple listens; close resets
  prepared state.
- Synthetic builder test verifies TTS/STT/LLM warm-up stages actually overlap
  (`max concurrent >= 2`) and all three warm-up records are written.
- Existing fake-device conversation/reactivation, microphone release, counters,
  wake reliability and duplicate-wake suites pass inside the 1219-test run.
- These are simulated audio/lifecycle tests; they do not prove physical
  microphone capture, speaker output or wake accuracy.

### 6.3 Real subprocess runs (not physical acceptance)

- Two isolated-home real `wake assist` subprocess runs used the real speech
  stack and `.venv` Python: both reached `INITIALIZING`, diagnostics, detector
  ready, `LISTENING_READY`, `MODEL_READY`, clean control stop and exit 0.
- The app did open the configured real microphone stream in these runs
  (`microphone_ready_ms` recorded from the first actual stream open), but no
  spoken wake word, speech capture, STT transcription or TTS playback was
  performed or judged. Physical microphone/speaker quality remains unverified.
- Existing real runtime PID `26208` and real user config/status were not
  modified. Isolated homes were temporary test data and were not the user's
  `~/.openjarvis`.

### 6.4 Launcher syntax/harness check

- Generated `OpenJarvis Wake.vbs` content for the `.venv` was checked with a
  temporary `cscript //nologo` harness using the same VBS structure, PROCESS
  environment assignment and `shell.Run ..., 0, ...` form, replacing only the
  child command with a harmless marker writer.
- Result: `pythonw.exe` path exists; `cscript` exited 0; the child observed
  `HF_HUB_OFFLINE=1` (`marker: [1]`). This validates VBS syntax and PROCESS
  environment propagation, not an actual sign-in/reboot launch or visual
  window check.

### 6.5 Not performed (physical/login acceptance)

The following were **not** performed and are not claimed:

- Actual Windows sign-out/sign-in or reboot autostart validation.
- Visual confirmation that the `.vbs` produces no terminal window at login.
- Physical microphone wake-word detection after the fast-start changes.
- Physical speaker playback / TTS crackling audit.
- Physical STT quality/proper-noun verification (for example "Andijan").
- Real duplicate-runtime launch at login on the actual Startup entry (lock
  prevention is covered by existing automated tests; real Startup still has
  the legacy `.cmd`).
- Any conversation turn / first-response latency measurement in the new runs.

## 7. Limitations and remaining risks

- **Real Startup not yet upgraded**: the legacy visible `.cmd` remains in the
  user's Startup folder until the user runs the new hardware-gated install
  command. Until then, real login still uses the old launcher.
- **Warm-cache timings**: new measurements are fresh processes on a warm
  machine, not controlled cold-disk runs; absolute numbers will vary with
  disk/CPU/Ollama and can regress on a cold cache, though the old synchronous
  ~80 s discovery/model-load path has been removed from wake readiness.
- **Model readiness is later than listening**: usable wake is early, but the
  first answer immediately after launch may still overlap the TTS/STT/LLM
  warm-up. The runtime does not fake `MODEL_READY`; it is published only after
  warm-up completes.
- **Import serialization trade-off**: the first openWakeWord and Kokoro
  imports are serialized to avoid the SciPy/torch race. On a cold package
  import, whichever import runs first can delay the other; model loads still
  run concurrently after imports.
- **No TTS/STT quality changes**: crackling remains unconfirmed and physical
  speaker validation is still required. Proper nouns still need an explicit
  `hotwords` hint if desired; the default config was not changed.
- **Existing live session**: PID `26208` still owns the real session/status
  file. The user should stop it through the normal control path before
  installing/testing the new Startup launcher or measuring the real user
  home.
- **Known unrelated test failure**: the observability runtime-status
  `string_too_long` test failure predates and is outside Mission 10.

## 8. Exact user acceptance steps

Run these only after the user has confirmed microphone/speaker acceptance for
their machine.

1. **Stop the existing live voice runtime** (if still running) so the real
   status/lock are free:

   ```powershell
   jarvis wake stop
   jarvis wake status
   ```

   Wait until status reports no live session. Do not kill PID `26208` if a
   normal `wake stop` works.

2. **Install the windowless per-user Startup launcher** (this is the human
   hardware-acceptance gate):

   ```powershell
   jarvis wake install-startup --confirm-hardware-accepted
   ```

   Then verify:

   ```powershell
   Get-ChildItem "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup"
   ```

   Expected: `OpenJarvis Wake.vbs` exists and `OpenJarvis Wake.cmd` is gone.
   Run `install-startup --confirm-hardware-accepted` a second time and confirm
   there is still exactly one OpenJarvis launcher file (idempotent).

3. **Interactive fast-start check** from a terminal:

   ```powershell
   jarvis wake status
   jarvis wake assist --keep-awake
   ```

   Expected console progression: `INITIALIZING`, diagnostics,
   `wake detector ready; opening microphone...`, `LISTENING_READY`,
   `Listening for 'Hey Jarvis' or 'Jarvis'...`, then later `MODEL_READY`
   (no startup greeting). In another terminal run `jarvis wake status` and
   record `usable wake` / `model ready`; say "Hey Jarvis" (or "Jarvis") after
   `LISTENING_READY` and ask a normal question. Stop with:

   ```powershell
   jarvis wake stop
   ```

4. **Login autostart acceptance**: sign out and sign back in (or reboot).
   Confirm:
   - no console window appears;
   - `jarvis wake status` shows a live session with `LISTENING_READY` (or
     `MODEL_READY`) and expected timings;
   - running `jarvis wake assist --keep-awake` manually while the login
     session is live reports "already running" rather than spawning a duplicate;
   - after `jarvis wake stop`, the process stays stopped (no restart loop);
   - OS microphone permission/indicator behaves per Windows settings and the
     app does not bypass a denied microphone permission.

5. **Uninstall/reversibility check**:

   ```powershell
   jarvis wake uninstall-startup
   Get-ChildItem "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup"
   ```

   Expected: no `OpenJarvis Wake.vbs` / legacy `.cmd`. Sign in again and
   confirm voice mode does not auto-start. Re-run step 2 if autostart should
   remain enabled.

6. **Physical quality checks** (still required separately):
   - wake-word detection accuracy from the normal speaking position;
   - STT on normal commands and an optional proper-noun test with
     `hotwords = "Jarvis, Andijan"` if that name matters;
   - speaker playback for crackling/clipping and barge-in/mic release;
   - one real conversation turn and follow-up to confirm clean shutdown and
     accurate status counters.
