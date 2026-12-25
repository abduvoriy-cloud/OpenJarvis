# Speech: audio in, spoken answer out

OpenJarvis has two independent ways to use a voice:

| Path | Entry point | What it does |
|---|---|---|
| **Push-to-talk** | `jarvis chat --voice` | You press Enter, speak, silence ends the capture, the reply is spoken |
| **Wake word** | `jarvis wake listen` / `jarvis wake assist` | The machine listens for "Jarvis" or "Hey Jarvis" and runs a full turn by itself |

Both share the same two building blocks — a speech-to-text backend and a
text-to-speech backend — and both are **off unless you invoke them**. No command
in this page opens a microphone as a side effect of something else.

Everything here lives in `src/openjarvis/speech/`.

## The package at a glance

| Module | Responsibility |
|---|---|
| `_stubs.py` | `SpeechBackend` ABC, `TranscriptionResult`, `Segment` |
| `tts.py` | `TTSBackend` ABC, `TTSResult` |
| `_discovery.py` | resolve an STT backend from config; `get_local_speech_backend` |
| `_tts_discovery.py` | resolve a TTS backend; preferred order and default voices |
| `faster_whisper.py`, `openai_whisper.py`, `deepgram.py` | STT adapters |
| `kokoro_tts.py`, `piper_tts.py`, `openai_tts.py`, `cartesia_tts.py`, `elevenlabs_tts.py` | TTS adapters |
| `_wake_word.py` | detector protocol, `FrameSpec`, `DetectionResult` |
| `_openwakeword.py` | the real ONNX detector and the availability probe |
| `_wake_listener.py` | owns the microphone, feeds 80 ms frames to a detector |
| `_silence.py` | RMS energy gate, `SilenceTracker`, `CaptureReport` |
| `voice_io.py` | capture helpers and playback helpers |
| `_voice_pipeline.py` | `HalfDuplexController`, guarded capture, health report |
| `_voice_session.py` | `WakeState` machine, `VoiceSessionManager`, one turn |
| `_wake_supervisor.py` | bounded retry, disarm-after-failures policy |
| `_assistant_loop.py` | the continuous cycle, `LocalResponder`, spoken budget |
| `_sentence_chunks.py` | split a reply into speakable sentences |
| `_audio_device.py` | device resolution and the single-owner microphone guard |
| `_reminder_intent.py`, `_web_lookup.py` | deterministic fast paths for voice questions |

## Backends: registered is not the same as usable

`openjarvis.speech.__init__` imports each adapter inside `try/except
ImportError`, so a missing optional package (or system library) drops that
adapter without breaking `import openjarvis.speech`. Adapters register
themselves with `@SpeechRegistry.register(...)` / `@TTSRegistry.register(...)`
at import time.

That means the registries can list a backend that **cannot run on this machine**.
`SpeechRegistry.keys()` currently returns:

```
('faster-whisper', 'openai', 'deepgram')
```

and `TTSRegistry.keys()`:

```
('cartesia', 'elevenlabs', 'kokoro', 'openai_tts')
```

Registration only proves the module imported. Whether a backend can actually
transcribe or speak is decided by its `health()` method, and discovery never
returns a backend whose `health()` is false or raises.

`SpeechBackend` is the STT contract:

```python
class SpeechBackend(ABC):
    backend_id: str = ""
    supports_hotwords: bool = False
    is_local: bool = False          # fail-closed default

    def transcribe(self, audio: bytes, *, format="wav",
                   language=None, hotwords=None) -> TranscriptionResult: ...

    def health(self) -> bool: ...
    def supported_formats(self) -> list[str]: ...
```

`is_local` defaults to **`False`** on purpose. A new adapter that forgets to
declare itself local is treated as a cloud backend, so a caller that asked for
on-device transcription can never be routed to it by accident.

`TTSBackend` is the mirror image:

```python
class TTSBackend(ABC):
    backend_id: str = ""

    def synthesize(self, text, *, voice_id="", speed=1.0,
                   output_format="mp3") -> TTSResult: ...

    def health(self) -> bool: ...
```

`TTSResult` carries the audio bytes, its format, duration, voice id and sample
rate (24 kHz default).

### How a backend is chosen

```mermaid
graph TD
    CFG["config.speech.backend"] -->|"= 'auto'"| DISCOVER["try DISCOVERY_ORDER"]
    CFG -->|"= 'faster-whisper' | 'openai' | 'deepgram'"| ONE["create that one"]
    DISCOVER --> H1{"health()?"}
    ONE --> H2{"health()?"}
    H1 -->|yes| USE["return backend"]
    H1 -->|no| NEXT["next in order"]
    H2 -->|no| NONE["return None"]
    H2 -->|yes| USE
    NEXT --> H1
```

`DISCOVERY_ORDER` is local-first:

```python
DISCOVERY_ORDER = ["faster-whisper", "openai", "deepgram"]
```

so `speech.backend = "auto"` prefers the on-device Whisper implementation and
only falls through to a network backend when the local one is not healthy.

For TTS the order is `TTS_BACKEND_ORDER = ('kokoro', 'piper', 'openai_tts', 'cartesia',
'elevenlabs')`, with per-backend default voices (`kokoro` → `bm_george`,
`piper` → `uz_UZ-cv30fd02-medium`, `openai_tts` → `onyx`, `elevenlabs` → its
default voice id, `cartesia` → none). Piper voice models live in
`<config_dir>/models/piper/` (override with `OPENJARVIS_PIPER_DIR`).
`get_tts_backend()` takes an optional `attempted` set that it mutates, so a
long-running loop can avoid retrying a backend it already saw fail this session.

### A privacy decision overrides the config

`get_local_speech_backend(config)` is deliberately **not**
`get_speech_backend(config)`. It considers only the configured key (when that
key is itself local) and then `DISCOVERY_ORDER`, and skips every class whose
`is_local` is not true. A configured **cloud** backend is therefore not a
candidate at all: the call either finds a local backend or returns `None`. It
never falls back to remote to "make it work". A caller that asked to keep audio
on-device gets an honest failure.

## The audio frame

Everything downstream — the detector, the silence gate, the capture path —
agrees on one format:

```python
FrameSpec(sample_rate=16000, channels=1, dtype="int16")
```

16 kHz mono 16-bit. openWakeWord consumes exactly 80 ms per inference step,
which is 1280 samples = 2560 bytes (`OPENWAKEWORD_FRAME_SAMPLES` /
`OPENWAKEWORD_FRAME_BYTES`). RMS is computed over the same int16 payloads by
one implementation in `_silence.py`; other names are aliases of it.

## Wake word: real inference, no downloads

`_openwakeword.py` drives the actual `openwakeword` package and the official
`hey_jarvis` model. Three files are required and none of them ship with this
repository:

```
~/.openjarvis/models/openwakeword/
    hey_jarvis_v0.1.onnx
    melspectrogram.onnx
    embedding_model.onnx
```

`probe_openwakeword()` answers "could recognition run right now?" without
opening a device and **without downloading anything**. It is strict about the
triple: a wake model alone cannot score a frame, so a missing feature model
also reports unavailable. `DetectorAvailability` carries `available`,
`package_present`, `model_paths`, `reason` and the specific `missing_assets`, so
`jarvis wake probe` can say exactly which file is absent instead of "it doesn't
work".

`jarvis wake status` uses the same probe. It never opens a microphone and never
imports numpy at CLI startup — every `openjarvis.speech` import is inside a
command body, so a broken audio stack cannot break unrelated `jarvis` commands.

`WakeListener` is the only thing that owns the microphone during detection. It
asks `_audio_device.microphone_guard` for the device under the owner name
`"wake-listener"`, feeds frames to the detector, and releases the guard when it
closes. `frames_scored`, `resets` and `peak_score` are exposed so a caller can
report what actually happened rather than guessing.

Before scoring a new utterance the listener resets the detector and then calls
`OpenWakeWordDetector.prime()`: 16 zero frames fill openWakeWord's ~16-frame
rolling feature buffer with silence embeddings. Without this, upstream's reset
re-seeds the buffer with random embeddings, so the first ~1.28 s after every
return to standby was scored against noise and a short bare "Jarvis" could be
missed. Priming does not advance `frames_seen`, the sustain streak or the
decision path. A listening call that scored frames but did not fire logs a
privacy-safe `wake_miss` record with `wake_peak_score` (number only), so a
near-miss is diagnosable without lowering the threshold or logging speech.

## The session state machine

A wake is not "the detector fired". It is a token-validated session:

```mermaid
stateDiagram-v2
    direction LR
    disabled --> arming
    disabled --> disarmed
    disarmed --> arming
    arming --> armed
    arming --> disarmed
    arming --> error

    armed --> capturing
    armed --> disarmed
    armed --> error

    capturing --> processing
    capturing --> disarmed
    capturing --> error

    processing --> speaking
    processing --> cooldown
    processing --> disarmed
    processing --> error

    speaking --> cooldown
    speaking --> disarmed
    speaking --> error

    cooldown --> armed
    cooldown --> disarmed
    cooldown --> error

    error --> arming
    error --> disarmed
```

`WakeState` has nine members: `disabled`, `disarmed`, `arming`, `armed`,
`capturing`, `processing`, `speaking`, `cooldown`, `error`. `ALLOWED_TRANSITIONS`
in `_voice_session.py` is exactly this table; `_transition()` raises
`InvalidTransition` for anything it does not contain.

Note the asymmetries, because they are the state machine's actual policy:

- `processing` may go straight to `cooldown` — an empty transcript is a normal
  no-speech turn and must not synthesize anything;
- no state goes to `capturing` except `armed`, so a wake cannot fire mid-turn;
- only an explicit `arm()` leaves `error`.

Three consequences worth knowing:

- **A turn is bound to a token.** `arm()` returns a `SessionToken`, and every
  later call takes it. `disarm()` invalidates the token, so a capture that was
  in flight when the user said "stop" cannot still produce a spoken answer — it
  raises `StaleSessionError` instead. This is checked *during* a turn, not only
  at its start.
- **There is a per-session wake budget.** `VoiceSessionConfig.max_wakes_per_session`
  (0 = unlimited) makes `run_turn` raise `NotArmedError` once exhausted, rather
  than letting a stuck loop burn the machine forever.
- **Failure is a state, not an exception you can ignore.** `run_turn` records
  the failing **stage** (`audio`, `stt`, `assistant`, `tts`) and moves to
  `ERROR`. A bare `RuntimeError` from Whisper and from the speaker are
  indistinguishable by class, so the stage is the only reliable label.

`recover_after_transient()` only works from `ERROR`, only when a token still
exists, and **keeps the same token** — no new session, no resurrected stale
result.

## Half-duplex, not echo cancellation

`HalfDuplexController` is an interlock, and the code says so plainly:

| State | Capture allowed? |
|---|---|
| `idle` | yes |
| `speaking` | no — playback owns the audio path |
| `tail` | not until `tail_seconds` (default 0.35 s) elapse |

`begin_speaking()` sets a latch and cancels any capture in progress.
`end_speaking(completed=...)` releases it:

- `completed=False` starts the reverberation tail now (asynchronous player);
- `completed=True` records the tail as already satisfied, because a synchronous
  player (`play_wav` blocks on `sd.wait()`) has by definition outlasted its own
  reverb.

That second case is not cosmetic. Without it, the confirmation phrase ("Yes?")
ended and immediately armed a fresh 0.35 s tail, so the command capture that
followed was refused **every single time** with `PlaybackInProgress` — a
deterministic failure, not a race.

`wait_until_capturable(timeout=...)` blocks on the interlock's own state instead
of sleeping for a guessed duration, and returns `False` when the bound expires,
so the caller can report a truthful failure rather than capture over JARVIS's
own voice.

None of this is AEC. It prevents self-triggering by refusing to listen. It does
not subtract the speaker's output from the microphone signal.

## Capture and the silence gate

Push-to-talk and the wake turn both stop recording the same way: an **energy
gate**.

```
frame → rms_int16(payload) → loud? → SilenceTracker
                                     ├── speech then quiet for N frames → SPEECH_THEN_SILENCE
                                     ├── never loud within startup window → STARTUP_TIMEOUT
                                     └── max duration reached → MAX_DURATION
```

`speech.silence_threshold` (default **500**, int16 RMS units) is the single
knob. `StopDecision` reports which of the three reasons ended the capture, and
`CaptureReport` carries the frame count, duration, peak level and the speech
flag.

`CaptureReport.diagnosis()` exists because "it recorded nothing" has three very
different causes, and a silent failure is not actionable:

- a startup timeout means the device never produced audio (wrong device, muted,
  or held by another process);
- a max-duration stop with no speech means the threshold is above the room's
  noise floor;
- brief non-continuous audio means the user did speak, but not for long enough
  to satisfy the continuity rule.

This is an energy gate, **not** a model VAD. `onset_frames` substitutes for a
real voice-activity detector. Saying otherwise would overstate what the code
does.

Two details keep the audio handed to STT clean:

- **Downsampling is anti-aliased.** When a device only runs at 44.1/48 kHz the
  capture is opened natively and converted to 16 kHz mono. Downsampling uses
  `scipy.signal.resample_poly` (low-pass before decimation) so energy above
  the new 8 kHz Nyquist is not folded into the speech band; without scipy it
  falls back to linear interpolation.
- **Leading and trailing silence is trimmed.** The WAV handed to Whisper keeps
  a short preroll before confirmed speech onset (0.25 s) and a short tail
  after the last speech (0.3 s), instead of the whole wait-for-speech window
  and the full trailing-silence window. `CaptureReport` still measures the
  complete capture, and a capture with no confirmed speech is not trimmed.

The capture report's measured `speech_detected` flag is authoritative for
emptiness: any capture with `speech_detected=False` skips STT, regardless of
the stop reason (including reasons outside the tracker's enum). This avoids
spending recognition time on a buffer the energy gate already judged silent
and avoids inviting hallucinated text; no transcript is fabricated. The
reason is recorded in privacy-safe turn diagnostics as `empty_reason`
(`capture` when no speech was captured, `stt` when speech was captured but
the recognizer returned no text), so the two cases remain distinguishable in
`voice-diagnostics.jsonl`.

Playback integrity is measured by synthetic WAV/device tests, not by ear:
`VoicePipelineTts` speaks sentence chunks for latency, and per-chunk playback
boundaries can only be judged for crackling/noise on a physical speaker.

## Bounded recovery

`WakeSupervisor` is the policy layer around one turn:

```python
SupervisorConfig(
    max_attempts_per_turn=2,
    base_backoff_seconds=0.25,
    max_backoff_seconds=2.0,
    max_consecutive_failures=3,
)
```

- `TRANSIENT` failures (a device hiccup) get one bounded retry with exponential
  backoff.
- `PERMANENT` failures (detector unavailable, bad config) are not retried.
- Three consecutive failed turns disarm the session.
- It **never re-arms by itself**. Recovery from `ERROR` keeps the same token.
- When the detector is unavailable the supervisor refuses to run turns and
  reports the reason, instead of capturing audio for a detector that cannot
  fire.

`SupervisorStatus.as_dict()` is what `jarvis wake status --json` is built from.

## The continuous loop

`build_assistant_loop()` wires four things that already have owners:

| Concern | Owner |
|---|---|
| when a wake counts, what a turn is | `VoiceSessionManager` |
| what to do when a stage fails | `WakeSupervisor` |
| microphone ownership and capture format | `GuardedMicrophoneCapture`, `WakeListener` |
| never transcribe our own voice | `HalfDuplexController` |

`AssistantLoop` owns only the cycle:

```mermaid
graph LR
    L["listen for wake<br/>(listener owns mic)"] --> W{"detected?"}
    W -->|no| L
    W -->|yes| R["release mic"]
    R --> C["confirm: 'Yes?'"]
    C --> CAP["capture command<br/>(capture owns mic)"]
    CAP --> STT["transcribe"]
    STT --> ANS["answer"]
    ANS --> TTS["speak<br/>(half-duplex window)"]
    TTS --> COOL["cooldown"]
    COOL --> L
```

The one hard rule is the microphone handoff: the listener releases the guard
before the turn captures, and the turn's capture releases it before the listener
resumes. Both are structural (context managers), not conventions, so a crash
mid-turn cannot leave the device owned by a dead session.

`LocalResponder` is the default answer source, and it is **local-only**: it
accepts engine names in `{"ollama", "llamacpp", "llama.cpp", "mlx", "vllm"}` and
refuses anything else. A voice loop that silently called a cloud model would be
a privacy surprise, so it is not allowed to.

Other loop details that are easy to get wrong:

- replies are spoken in sentence chunks while the model is still generating;
- `ReplyBudget` (default `DEFAULT_SPOKEN_BUDGET = 480` characters) trims a long
  answer to something a person can listen to, and reports what it dropped;
- `is_stop_command()` recognises "stop", "stop talking", "be quiet", "that's
  enough", "shut up" and similar whole-clause stop phrases after the wake word;
  it ends the turn and, in `wake assist`, returns to wake standby (see
  "Always-ready session control");
- the confirmation phrase is `DEFAULT_CONFIRMATION = "Yes?"`;
- `strip_wake_prefix()` removes a leading "Hey Jarvis", "Jarvis" (or an STT
  mishearing such as "friend"/"Charis") from the transcription so the model is
  not asked to answer its own name; wake-prefixed stops like "Jarvis, stop" are
  recognised too. The installed model triggers on both "Jarvis" and
  "Hey Jarvis"; the runtime default threshold is **0.4** so bare "Jarvis" is
  not rejected at a razor-thin margin. A soft wake phrase that never reaches
  0.4 on any single frame is still accepted when two consecutive 80 ms frames
  score at least **0.3** (`DEFAULT_WAKE_CONFIRM_THRESHOLD`,
  `DEFAULT_WAKE_CONFIRM_FRAMES`), which catches the ramp-up of a quiet bare
  "Jarvis" without reacting to a lone noise spike.

## Always-ready session control

`jarvis wake assist` is the continuous, always-ready mode: it listens for "Hey
Jarvis", answers, keeps a bounded follow-up conversation open, and returns to
wake standby on an exit phrase, a spoken stop phrase, silence or
`--max-follow-ups` (default 20 consecutive follow-up turns). Only Ctrl+C or
`jarvis wake stop` ends the process; a spoken "stop" (including "stop
talking", "be quiet", "that's enough", "shut up" or a "stop" barged over the
reply) is a **soft stop** in this mode: it closes the conversation and returns
to wake standby while voice mode stays on and listening for "Hey Jarvis".
Standalone one-shot loops keep the historical behaviour where a spoken stop
ends the session (`AssistantLoop(..., stop_ends_session=True)` is the default;
`wake assist` passes `False`).

Stop words are matched against the whole clause, not as substrings, so "stop
talking about the budget" or "be quiet for a moment while I think" are
ordinary sentences and are answered normally.

While a conversation window is open, a transcript containing only the wake
phrase ("Jarvis" or "Hey Jarvis") is not treated as a failed follow-up or as a
silent exit: the assistant acknowledges again ("Yes?") and keeps listening
without spending the silence budget. This is bounded to two re-prompts per
conversation; after that the window returns to wake standby ("wake phrase").
A wake-only capture on the initial command still opens no conversation at all.

While a reply plays without echo cancellation the microphone hears both JARVIS
and the user, so Whisper may return the reply and the user's "stop" in one
transcript — sometimes with punctuation, sometimes without. Barge-in interrupts
when a stop phrase at the start or end of the transcript (or a punctuation-
separated stop clause) is surrounded only by tokens traceable to what was being
spoken, and passes the extracted stop phrase to the loop's stop/exit
classifiers. Pure or partial speaker echo stays non-interrupting, and ordinary
commands such as "stop the music" are not treated as stop phrases. The echo
comparison uses the spoken text snapshotted when the user's utterance ended
(plus a short rolling history of recent chunks), not whichever chunk is current
after the slow STT call finishes, so a streamed reply that has moved on cannot
hide an echo-mixed "stop".

One interruption window spans the whole streamed reply
(`VoicePipelineTts.reply_window()`), not each sentence batch: the monitor and
half-duplex interlock stay open while the next batch is generated, and a stop
recognised between batches is applied instead of being dropped by a closing
batch window. Each listening worker carries a generation (`epoch`) that
`stop()` and a new `start()` advance; a transcription that finishes after its
window closed or a newer window opened is discarded (`barge_stage="stale"`,
`barge_status="discarded"`) and can never mark a completed reply as
interrupted. Barge-in uses the same adaptive capture gate as command capture
(configured `silence_threshold` as ceiling, ambient-calibrated floor), and
records privacy-safe `barge_stage`/`barge_status` diagnostics (RMS, effective
threshold, speech duration, STT time, token count, echo overlap fraction, a
coarse transcript hint/category, match reason and whether the stop callback was
applied — never transcript text).

Returning to wake standby does **not** exit voice mode: the process stays on,
the session stays armed and the wake listener resumes immediately. While the
process runs it publishes small status files under `<openjarvis-home>/run/`:

- `wake-session.json` — stage, paused flag, microphone state, device/model
  labels, heartbeat and privacy-safe counters;
- `wake-control.json` — a targeted pause/resume/stop request for the live
  session.

No audio, transcript text, session token or credentials are written to either
file. `jarvis wake status` reads the live session when one is running and still
never imports `sounddevice` or opens a device; without a live session it keeps
the default `disabled` report. `_wake_runtime.py` owns the heartbeat thread,
which is joined when the session ends, and a stale heartbeat or dead PID is
treated as no live session.

Loop counters are published on every event, not only at shutdown, using the
authoritative absolute `LoopStats` values. A live `wake status` therefore shows
`turns_completed`, `empty_captures`, `empty_transcriptions`, `failures` and
the other counters while the session is still running; repeated events cannot
double-count them.

The persisted `first_response_ms` / `subsequent_response_ms` values measure a
complete reply from `heard` to playback completion — capture, STT, LLM, TTS and
playback all included. They are not time-to-first-audio; per-turn diagnostics
retain the stage split (`stt_ms`, `llm_ttft_ms`, `first_audio_ms`, `synth_ms`,
`playback_ms`) for attribution.

`jarvis wake pause` releases the microphone and parks the loop; the session
stays armed with the same token and resumes with `jarvis wake resume`. A pause
that cancels an in-flight capture is a deliberate user action, not a failed turn
or an empty capture: it does not spend the three-strike failure budget. `jarvis
wake stop` ends the session; `jarvis wake disable` also asks any live session to
stop but never releases another component's microphone ownership.

`--keep-awake` (default on) uses the Windows execution-state API
(`SetThreadExecutionState` with `ES_CONTINUOUS | ES_SYSTEM_REQUIRED`) plus a
Windows power request (`PowerCreateRequest` / `PowerSetRequest` with
`PowerRequestSystemRequired` and `PowerRequestExecutionRequired`) for the
duration of the session. On Modern Standby (S0 Low Power Idle) laptops, screen
off otherwise enters Modern Standby and suspends desktop processes; the power
request keeps the process running without requesting the display, so the
display may switch off while the machine stays awake. It is session-scoped,
restored on exit and does not edit Windows power settings; `--no-keep-awake`
disables it.

Listening and capture never block in a device read when the host exposes
`read_available`: they poll it, so pause/stop stay responsive and a stream that
stops delivering frames is detected and reopened (listener) or reported as a
stalled capture instead of hanging voice mode.

### Startup readiness and warm-up

`jarvis wake assist` uses the deferred startup path (`defer_warmup=True`): it
builds the loop once and returns as soon as the components exist instead of
waiting for TTS/STT/LLM warm-up or playing a greeting. The wake detector is
preloaded in a background thread, and the first real microphone stream open
emits `listening_ready`. The runtime publishes two separate, truthful states:

- `LISTENING_READY` — the wake listener owns an open microphone stream and is
  scoring frames; the user can say "Hey Jarvis" now.
- `MODEL_READY` — the one-time TTS/STT/LLM warm-up has finished, so the first
  answer should not pay a cold model load.

There is no aggregate fake `READY` for this path. Direct loop construction and
test doubles keep the historical synchronous lifecycle.

TTS discovery uses a lightweight backend `available()` probe (`find_spec`)
instead of the loading `health()` check, so selecting Kokoro does not import
torch/spaCy or load the model synchronously. After the loop is built, TTS, STT
and LLM warm-ups run concurrently; a coordinator thread joins them before
recording warm-up completion. The lazy Kokoro (`torch`) and openWakeWord
(scikit-learn/SciPy) imports share a process-wide guard because SciPy inspects
torch during import and concurrent first-time imports would otherwise observe
a partially initialized torch module and abort detector loading.

Status persists split timings (`wake_detector_ready_ms`,
`microphone_ready_ms`, `listening_ready_ms`, `usable_wake_ms`,
`model_ready_ms`) alongside `init_ms`, `startup_ms`, `warmup_ms` and the
per-stage `tts_init_ms`/`stt_init_ms`/`model_init_ms`. `usable_wake_ms` is
measured from runtime start to the listener's first real microphone stream;
`model_ready_ms` is measured from the same origin to warm-up completion.

Startup launch is opt-in and gated on hardware acceptance: `jarvis wake`
`install-startup --confirm-hardware-accepted` writes a per-user Startup
launcher for `jarvis wake assist --keep-awake`; without the flag it refuses and
writes nothing. On Windows the launcher is `OpenJarvis Wake.vbs`, which runs
`pythonw.exe` hidden through `WScript.Shell.Run(..., 0, False)` and sets
`HF_HUB_OFFLINE=1` only for its child process. It is a one-shot start at
sign-in, not a restart supervisor, so a crashed session is not restarted in a
loop. Duplicate runtime processes are prevented by `WakeSessionRuntime`'s
exclusive session lock. Re-running install is idempotent and removes a legacy
`OpenJarvis Wake.cmd` entry; `jarvis wake` `uninstall-startup` removes both.
No registry or power-setting change is made.

## Configuration

```toml
[speech]
backend = "auto"           # auto | faster-whisper | openai | deepgram
model = "base"             # Whisper model size for faster-whisper
language = ""              # "" = auto-detect
device = "auto"            # auto | cpu | cuda
compute_type = "float16"
beam_size = 1
tts_backend = "kokoro"     # kokoro | piper | openai_tts | cartesia | elevenlabs
voice_id = "bm_george"
voice_speed = 1.0
web_search = false         # allow the voice fast-path to look things up
silence_threshold = 500    # int16 RMS; raise in a noisy room
hotwords = ""              # optional faster-whisper hotword hints (local only)
vad_filter = false         # faster-whisper internal VAD filter
show_transcripts = true    # echo transcripts/replies to the local terminal only
output_device = ""         # "" = host default; PortAudio output index or name
```

For English-only desktop use, `model = "small.en"` with `beam_size = 5`,
A VAD-filtered decode that returns zero segments is retried once with plain
decoding (no VAD, no hotwords) so a short or soft command dropped by the VAD
filter is not silently lost; successful transcripts keep the exact existing
single-call decoding path.

`vad_filter = true` and `hotwords = "Jarvis"` trades roughly half a second
more transcription time per command for noticeably better recognition of
accented speech and short commands. `silence_threshold` is in raw int16 RMS
units; raise it above the measured idle microphone level in a noisy room.

`hotwords` is a decoding hint, not a vocabulary guarantee. The backend forwards
the configured hint to faster-whisper and forces `vad_filter=true` when hotwords
are set, but proper nouns (for example "Andijan") are only biased if they are
actually included in the configured string (for example
`hotwords = "Jarvis, Andijan"`). Leaving the default `"Jarvis"` means such
names rely on the model's base vocabulary.

There is no `enabled` flag: **nothing listens unless a command asks it to.**

## CLI surface

```bash
jarvis wake status          # read-only; never opens the microphone
jarvis wake status --json   # same data as SupervisorStatus.as_dict()
jarvis wake probe           # package + model files; downloads nothing
jarvis wake enable          # acknowledge for this session only
jarvis wake listen --seconds 20 --threshold 0.4
jarvis wake assist          # continuous: wake, ask, hear the answer
jarvis wake assist --max-follow-ups 40   # longer conversation before standby
jarvis wake pause           # release microphone, keep session parked
jarvis wake resume          # resume a paused session
jarvis wake stop            # stop the running session
jarvis wake disable
# opt-in startup launcher (see the always-ready section): install-startup,
# uninstall-startup
jarvis chat --voice         # push-to-talk inside the chat REPL
```

`listen` is the single explicit opt-in for a bounded capture: it scores frames,
reports the detection (frame number, seconds, score), and returns. It never
executes a command and never persists audio. `assist` is the continuous loop and
is likewise opt-in only.

## What this is not

- **Not always listening by default.** `status`, `probe`, `enable`, `disable`,
  `pause`, `resume`, `stop` and the startup helpers never open a device. Only
  `listen`, `assist` and `chat --voice` do. While `assist` runs it stays
  continuously ready until stopped or paused.
- **Not echo cancellation.** Half-duplex refuses to listen over its own voice;
  it does not subtract it.
- **Not a model VAD.** Silence detection is an RMS threshold with continuity
  rules, and `CaptureReport.diagnosis()` describes the three ways it can stop.
- **Not cloud by default.** `auto` tries the local backend first, and
  `get_local_speech_backend()` refuses to fall back to a cloud backend at all.
- **Not wake-word models bundled.** The three ONNX files are operator-supplied
  and hash-checked by tests; `probe` reports what is missing.
- **Not provable by a synthetic test.** Automated tests exercise the state
  machine, the interlock, the silence gate and the detector plumbing. Whether a
  real person's voice wakes this machine and comes out of the speaker is only
  knowable by running `jarvis wake assist` in a room. This project does not
  claim that a test proves it.
