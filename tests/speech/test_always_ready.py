"""OJ-MISSION-08: always-ready lifecycle, reuse, truthful states, metrics.

Everything here is synthetic: fake loops, fake TTS, fake listener and a fake
engine. No microphone, no PortAudio output, no Kokoro model and no network.
The integration tests drive the real ``AssistantLoop``,
``VoiceSessionManager`` and ``AlwaysReadyRuntime`` with fake audio/STT/TTS so
the lifecycle and component-reuse guarantees are exercised without hardware.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from openjarvis.speech._always_ready import (
    DEFAULT_STARTUP_GREETING,
    AlwaysReadyRuntime,
    RuntimeAlreadyStarted,
    RuntimeState,
)
from openjarvis.speech._assistant_loop import (
    AssistantLoop,
    StartupWarmupTracker,
    wrap_with_conversation_control,
)
from openjarvis.speech._conversation import ConversationLimits, ConversationWindow
from openjarvis.speech._voice_session import VoiceSessionConfig, VoiceSessionManager
from openjarvis.speech._wake_runtime import (
    WakeSessionRuntime,
    runtime_state_for_event,
)
from openjarvis.speech._wake_supervisor import SupervisorConfig, WakeSupervisor


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeLoop:
    """Minimal loop surface used by ``AlwaysReadyRuntime``."""

    def __init__(
        self,
        *,
        clock: FakeClock | None = None,
        init_s: float = 0.0,
        warmup_s: float = 0.0,
        greet_s: float = 0.0,
        warmup_done: bool = True,
        stages: dict | None = None,
        greet_result: bool = True,
        wait_error: Exception | None = None,
        run_error: Exception | None = None,
    ) -> None:
        self.clock = clock
        self.init_s = init_s
        self.warmup_s = warmup_s
        self.greet_s = greet_s
        self.warmup_done = warmup_done
        self.stages = stages or {}
        self.greet_result = greet_result
        self.wait_error = wait_error
        self.run_error = run_error
        self.calls: list[tuple] = []
        self.disarmed: list[str] = []
        self.greetings: list[str] = []
        self.armed = 0

    def _tick(self, seconds: float) -> None:
        if self.clock is not None and seconds:
            self.clock.advance(seconds)

    def wait_for_warmup(self, timeout=None):
        self.calls.append(("wait_for_warmup", timeout))
        self._tick(self.warmup_s)
        if self.wait_error is not None:
            raise self.wait_error
        return self.warmup_done

    def warmup_snapshot(self):
        return {"done": self.warmup_done, "stages": self.stages}

    def greet(self, text):
        self.calls.append(("greet", text))
        self.greetings.append(text)
        self._tick(self.greet_s)
        return self.greet_result

    def arm(self):
        self.armed += 1
        self.calls.append(("arm",))
        return "token"

    def run(self):
        self.calls.append(("run",))
        if self.run_error is not None:
            raise self.run_error
        return SimpleNamespace(wakes=0)

    def disarm(self, *, reason="user"):
        self.disarmed.append(reason)
        self.calls.append(("disarm", reason))


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def test_start_orders_warmup_greeting_and_standby_with_metrics():
    clock = FakeClock(100.0)
    stages = {
        "tts": {"status": "completed", "elapsed_ms": 120.0},
        "stt": {"status": "completed", "elapsed_ms": 40.0},
        "llm": {"status": "completed", "elapsed_ms": 500.0},
    }
    loop = FakeLoop(
        clock=clock, warmup_s=0.4, greet_s=0.1, stages=stages
    )
    states: list[tuple[RuntimeState, str]] = []

    def factory():
        loop.calls.append(("factory",))
        clock.advance(0.25)
        return loop

    runtime = AlwaysReadyRuntime(
        factory=factory,
        on_state=lambda state, detail: states.append((state, detail)),
        greeting="Hello from Jarvis.",
        clock=clock,
    )

    built = runtime.start()

    assert built is loop
    assert [state for state, _ in states] == [
        RuntimeState.INITIALIZING,
        RuntimeState.READY,
        RuntimeState.STANDBY,
    ]
    # Factory once, then awaited warm-up, then exactly one greeting on the
    # built TTS, then standby. No microphone is armed by start().
    assert [c[0] for c in loop.calls] == [
        "factory",
        "wait_for_warmup",
        "greet",
    ]
    assert loop.greetings == ["Hello from Jarvis."]
    assert loop.armed == 0
    assert runtime.state is RuntimeState.STANDBY
    assert runtime.started is True
    metrics = runtime.metrics
    assert metrics["init_ms"] == pytest.approx(250.0)
    assert metrics["warmup_ms"] == pytest.approx(400.0)
    assert metrics["tts_init_ms"] == pytest.approx(120.0)
    assert metrics["stt_init_ms"] == pytest.approx(40.0)
    assert metrics["model_init_ms"] == pytest.approx(500.0)
    assert metrics["startup_ms"] == pytest.approx(750.0)
    assert metrics["greeting_spoken"] is True
    assert metrics["warmup_completed"] is True


def test_default_greeting_is_natural_and_nonempty():
    assert "Hey Jarvis" in DEFAULT_STARTUP_GREETING
    assert DEFAULT_STARTUP_GREETING.strip() == DEFAULT_STARTUP_GREETING


def test_second_start_is_rejected_and_factory_runs_once():
    built = {"count": 0}

    def factory():
        built["count"] += 1
        return FakeLoop()

    runtime = AlwaysReadyRuntime(factory=factory)
    runtime.start()

    with pytest.raises(RuntimeAlreadyStarted):
        runtime.start()
    assert built["count"] == 1


def test_factory_failure_records_error_metrics_and_reraises():
    clock = FakeClock(0.0)
    seen: list[RuntimeState] = []

    def factory():
        clock.advance(0.05)
        raise RuntimeError("kokoro missing")

    runtime = AlwaysReadyRuntime(
        factory=factory,
        on_state=lambda state, detail: seen.append(state),
        clock=clock,
    )

    with pytest.raises(RuntimeError, match="kokoro missing"):
        runtime.start()

    assert seen == [RuntimeState.INITIALIZING, RuntimeState.ERROR]
    assert runtime.state is RuntimeState.ERROR
    assert runtime.detail == "RuntimeError"
    assert runtime.metrics["init_ms"] == pytest.approx(50.0)
    assert runtime.metrics["startup_ms"] == pytest.approx(50.0)
    assert runtime.metrics["greeting_spoken"] is None


def test_warmup_failure_or_timeout_is_not_fatal():
    loop = FakeLoop(
        warmup_done=False,
        wait_error=RuntimeError("tracker exploded"),
        stages={"llm": {"status": "timeout", "elapsed_ms": 12.5}},
    )
    seen: list[RuntimeState] = []
    runtime = AlwaysReadyRuntime(
        factory=lambda: loop,
        on_state=lambda state, detail: seen.append(state),
        warmup_timeout=0.01,
    )

    runtime.start()

    assert seen == [
        RuntimeState.INITIALIZING,
        RuntimeState.READY,
        RuntimeState.STANDBY,
    ]
    assert runtime.state is RuntimeState.STANDBY
    assert runtime.metrics["warmup_completed"] is False
    assert runtime.metrics["model_init_ms"] == pytest.approx(12.5)
    # The greeting still runs after a best-effort warm-up.
    assert loop.greetings == [DEFAULT_STARTUP_GREETING]


def test_greeting_failure_is_non_fatal_and_still_enters_standby():
    loop = FakeLoop(greet_result=False)
    runtime = AlwaysReadyRuntime(factory=lambda: loop)

    runtime.start()

    assert runtime.state is RuntimeState.STANDBY
    assert runtime.metrics["greeting_spoken"] is False


def test_greeting_exception_is_non_fatal():
    class ExplodingGreet(FakeLoop):
        def greet(self, text):
            raise RuntimeError("speaker unplugged")

    runtime = AlwaysReadyRuntime(factory=lambda: ExplodingGreet())

    runtime.start()

    assert runtime.state is RuntimeState.STANDBY
    assert runtime.metrics["greeting_spoken"] is False


def test_arm_before_start_is_rejected():
    runtime = AlwaysReadyRuntime(factory=lambda: FakeLoop())
    with pytest.raises(RuntimeError, match="not been started"):
        runtime.arm()


def test_run_propagates_failure_as_error_state():
    loop = FakeLoop(run_error=ValueError("listener died"))
    runtime = AlwaysReadyRuntime(factory=lambda: loop)
    runtime.start()

    with pytest.raises(ValueError, match="listener died"):
        runtime.run()

    assert runtime.state is RuntimeState.ERROR
    assert runtime.detail == "ValueError"


def test_shutdown_is_idempotent_disarms_once_and_reports_shutting_down():
    loop = FakeLoop()
    states: list[RuntimeState] = []
    runtime = AlwaysReadyRuntime(
        factory=lambda: loop,
        on_state=lambda state, detail: states.append(state),
    )
    runtime.start()

    assert runtime.shutdown(reason="user stop") is True
    assert runtime.shutdown(reason="again") is False
    assert runtime.state is RuntimeState.SHUTTING_DOWN
    assert loop.disarmed == ["user"]
    assert states.count(RuntimeState.SHUTTING_DOWN) == 1
    assert runtime.shutdown_requested is True


def test_state_callback_failure_never_breaks_lifecycle():
    def boom(state, detail):
        raise RuntimeError("status writer unavailable")

    runtime = AlwaysReadyRuntime(factory=lambda: FakeLoop(), on_state=boom)
    runtime.start()
    runtime.shutdown()
    assert runtime.state is RuntimeState.SHUTTING_DOWN


def test_slow_state_callback_cannot_reorder_persisted_states():
    entered = threading.Event()
    release = threading.Event()
    seen: list[str] = []

    def on_state(state, detail):
        if state is RuntimeState.LISTENING:
            entered.set()
            assert release.wait(2.0)
        seen.append(state.value)

    runtime = AlwaysReadyRuntime(factory=lambda: FakeLoop(), on_state=on_state)
    runtime.start()  # STANDBY
    first = threading.Thread(
        target=lambda: runtime.observe_event("wake", "score 0.9")
    )
    first.start()
    assert entered.wait(2.0)
    baseline = list(seen)
    assert baseline[-1] == "STANDBY"
    second = threading.Thread(
        target=lambda: runtime.observe_event("audio", "audio captured")
    )
    second.start()
    # The newer transition must wait for the older callback instead of
    # overtaking it and letting the older write land last.
    time.sleep(0.1)
    assert seen == baseline
    release.set()
    first.join(timeout=2.0)
    second.join(timeout=2.0)
    assert seen == baseline + ["LISTENING", "TRANSCRIBING"]


# ---------------------------------------------------------------------------
# Truthful event -> state bridge and latency metrics
# ---------------------------------------------------------------------------


def test_event_stream_maps_to_truthful_states_and_metrics():
    clock = FakeClock(0.0)
    runtime = AlwaysReadyRuntime(factory=lambda: FakeLoop(), clock=clock)
    runtime.start()  # standby at t=0
    observed: list[tuple[str, str]] = []
    original = runtime._on_state

    def spy(state, detail):
        observed.append((state.value, detail))
        original(state, detail)

    runtime._on_state = spy

    runtime.observe_event("unknown-kind", "ignored")
    expect_state = runtime.state
    assert expect_state is RuntimeState.STANDBY

    # The greeting is not a conversation response.
    runtime.observe_event("greeting", "hello")
    runtime.observe_event("tts", "startup greeting")
    runtime.observe_event("playback", "completed")
    assert runtime.metrics["response_count"] == 0
    assert runtime.metrics["first_response_ms"] is None

    # First wake from standby, after 1.2 s of waiting.
    clock.advance(1.2)
    runtime.observe_event("wake", "score 0.950")
    assert runtime.state is RuntimeState.LISTENING
    assert runtime.metrics["standby_reactivation_ms"] == pytest.approx(1200.0)

    runtime.observe_event("audio", "audio captured")
    assert runtime.state is RuntimeState.TRANSCRIBING
    runtime.observe_event("stt", "transcription completed")
    assert runtime.state is RuntimeState.TRANSCRIBING

    runtime.observe_event("heard", "first question")
    assert runtime.state is RuntimeState.THINKING
    clock.advance(0.5)
    runtime.observe_event("llm", "text passed to LLM")
    assert runtime.state is RuntimeState.THINKING
    runtime.observe_event("response", "response generated")
    assert runtime.state is RuntimeState.SPEAKING
    runtime.observe_event("tts", "TTS started")
    assert runtime.state is RuntimeState.SPEAKING
    runtime.observe_event("playback", "completed")
    assert runtime.state is RuntimeState.SPEAKING
    assert runtime.metrics["response_count"] == 1
    assert runtime.metrics["first_response_ms"] == pytest.approx(500.0)

    runtime.observe_event("standby", "closed")
    assert runtime.state is RuntimeState.STANDBY

    # Second wake from standby; second response is recorded separately.
    clock.advance(0.8)
    runtime.observe_event("wake", "score 0.990")
    assert runtime.state is RuntimeState.LISTENING
    runtime.observe_event("heard", "second question")
    clock.advance(0.3)
    runtime.observe_event("playback", "completed")
    assert runtime.metrics["response_count"] == 2
    assert runtime.metrics["first_response_ms"] == pytest.approx(500.0)
    assert runtime.metrics["subsequent_response_ms"] == pytest.approx(300.0)
    metrics = runtime.metrics
    assert metrics["response_latencies_ms"] == pytest.approx([500.0, 300.0])
    assert metrics["reactivation_latencies_ms"] == pytest.approx([1200.0, 800.0])
    assert expect_state is RuntimeState.STANDBY
    assert ("LISTENING", "wake") in observed


def test_control_and_error_events_map_to_states():
    runtime = AlwaysReadyRuntime(factory=lambda: FakeLoop())
    runtime.start()

    runtime.observe_event("listening", "microphone open; speak whenever ready")
    assert runtime.state is RuntimeState.LISTENING
    runtime.observe_event("listening", "listening again")
    assert runtime.state is RuntimeState.STANDBY

    runtime.observe_event("conversation", "up to 2 turns")
    assert runtime.state is RuntimeState.LISTENING

    runtime.observe_event("stop", "stop word recognised; returning to wake standby")
    assert runtime.state is RuntimeState.STANDBY

    runtime.observe_event("paused", "microphone closed")
    assert runtime.state is RuntimeState.STANDBY
    runtime.observe_event("resumed", "listening")
    assert runtime.state is RuntimeState.STANDBY

    runtime.observe_event("failed", "detector missing")
    assert runtime.state is RuntimeState.ERROR

    runtime.observe_event("stop", "stop word recognised")
    assert runtime.state is RuntimeState.SHUTTING_DOWN


def test_runtime_state_mapping_is_shared_with_persisted_status(tmp_path):
    assert runtime_state_for_event("ready", "listening") == "STANDBY"
    assert runtime_state_for_event("wake", "score") == "LISTENING"
    assert runtime_state_for_event("audio", "") == "TRANSCRIBING"
    assert runtime_state_for_event("heard", "secret words") == "THINKING"
    assert runtime_state_for_event("tts", "") == "SPEAKING"
    assert runtime_state_for_event("stopped", "listener closed") == "SHUTTING_DOWN"
    assert runtime_state_for_event("failed", "") == "ERROR"
    assert runtime_state_for_event("unknown", "") is None

    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="sess-m08",
        pid=4242,
    )
    runtime.start()
    runtime.apply_event("wake", "score 0.910")
    state = runtime.snapshot()
    assert state["runtime_state"] == "LISTENING"
    runtime.apply_event("heard", "my private question")
    state = runtime.snapshot()
    assert state["runtime_state"] == "THINKING"
    assert "my private question" not in repr(state)
    runtime.finish(reason="test")
    final = runtime.snapshot()
    assert final["state"] == "stopped"
    assert final["runtime_state"] == "SHUTTING_DOWN"


def test_persisted_status_accepts_only_lifecycle_and_timing_fields(tmp_path):
    runtime = WakeSessionRuntime(
        directory=tmp_path,
        start_heartbeat=False,
        session_id="sess-m08-fields",
        pid=4242,
    )
    runtime.start()
    runtime.update(
        runtime_state="STANDBY",
        init_ms=10.0,
        warmup_ms=20.0,
        tts_init_ms=30.0,
        stt_init_ms=40.0,
        model_init_ms=50.0,
        startup_ms=60.0,
        greeting_spoken=True,
        warmup_completed=True,
        first_response_ms=70.0,
        subsequent_response_ms=80.0,
        response_count=2,
        standby_reactivation_ms=90.0,
        transcript="must not persist",
    )
    state = runtime.snapshot()
    assert state["runtime_state"] == "STANDBY"
    assert state["model_init_ms"] == pytest.approx(50.0)
    assert state["response_count"] == 2
    assert "must not persist" not in repr(state)
    runtime.finish(reason="test")


# ---------------------------------------------------------------------------
# Warm-up tracker
# ---------------------------------------------------------------------------


def test_startup_warmup_tracker_waits_and_snapshots_stages():
    clock = FakeClock(10.0)
    tracker = StartupWarmupTracker(clock=clock)
    assert tracker.wait(timeout=0.0) is False
    clock.advance(0.25)
    tracker.record("tts", "completed", 100.0)
    tracker.record("stt", "completed", 25.0)
    tracker.record("llm", "completed", 400.0)
    tracker.mark_complete()

    assert tracker.wait(timeout=0.5) is True
    snapshot = tracker.snapshot()
    assert snapshot["done"] is True
    assert snapshot["total_ms"] == pytest.approx(250.0)
    assert snapshot["stages"]["tts"] == {
        "status": "completed",
        "elapsed_ms": 100.0,
    }
    assert snapshot["stages"]["llm"]["elapsed_ms"] == 400.0


def test_startup_warmup_tracker_wait_blocks_until_marked_complete():
    tracker = StartupWarmupTracker()
    finished = threading.Event()

    def waiter():
        finished.set() if tracker.wait(timeout=2.0) else None

    thread = threading.Thread(target=waiter)
    thread.start()
    time.sleep(0.02)
    assert not finished.is_set()
    tracker.mark_complete()
    thread.join(timeout=1.0)
    assert finished.is_set()


# ---------------------------------------------------------------------------
# Real AssistantLoop integration with fake components
# ---------------------------------------------------------------------------


class SharedTts:
    """One TTS instance shared by greeting and conversation replies."""

    def __init__(self) -> None:
        self.greeting_spoken: list[str] = []
        self.spoken: list[str] = []
        self.waits = 0

    def speak_fixed(self, text: str) -> None:
        self.greeting_spoken.append(text)

    def speak(self, text: str) -> None:
        self.spoken.append(text)

    def wait_until_capturable(self, timeout=None) -> bool:
        self.waits += 1
        return True


class FakeAudio:
    last_report = None

    def capture(self, *, max_seconds: float) -> bytes:
        return b"RIFFcaptured"


class QueueStt:
    def __init__(self, texts: list[str]) -> None:
        self.texts = list(texts)

    def transcribe(self, audio, *, format: str = "wav"):
        return SimpleNamespace(text=self.texts.pop(0) if self.texts else "")


class CountingListener:
    """Fake wake listener that records how often it is prepared and served."""

    audio_gaps = 0

    def __init__(self, detections: int) -> None:
        self.remaining = detections
        self.prepare_calls = 0
        self.listen_calls = 0
        self.served = 0
        self.close_calls = 0

    def prepare(self) -> None:
        self.prepare_calls += 1

    def listen_until_detection(self, *, should_continue):
        self.listen_calls += 1
        if not should_continue() or self.remaining <= 0:
            return None
        self.remaining -= 1
        self.served += 1
        return SimpleNamespace(score=0.95)

    def close(self) -> None:
        self.close_calls += 1


def _integration_runtime(*, transcripts, limits, tts=None, listener=None):
    """Wire a real AssistantLoop + VoiceSessionManager behind the runtime."""
    tts = tts or SharedTts()
    listener = listener or CountingListener(detections=len(transcripts))
    events: list[tuple[str, str]] = []
    runtime_box: dict[str, AlwaysReadyRuntime] = {}

    def emit(kind: str, message: str) -> None:
        events.append((kind, message))
        if "runtime" in runtime_box:
            runtime_box["runtime"].observe_event(kind, message)

    stop_report: list[bool] = []
    exit_report: list[bool] = []

    def base_respond(text: str) -> str:
        return f"answer to {text}"

    wrapped = wrap_with_conversation_control(
        base_respond,
        on_stop=lambda: stop_report.append(True),
        on_exit=lambda: exit_report.append(True),
    )
    manager = VoiceSessionManager(
        detector=None,
        audio_input=FakeAudio(),
        stt=QueueStt(transcripts),
        tts=tts,
        respond=wrapped,
        config=VoiceSessionConfig(cooldown_seconds=0.0, max_capture_seconds=1.0),
        sleeper=lambda seconds: None,
        on_event=emit,
    )
    supervisor = WakeSupervisor(
        manager=manager,
        config=SupervisorConfig(max_attempts_per_turn=1),
        sleeper=lambda seconds: None,
    )
    loop = AssistantLoop(
        manager=manager,
        listener=listener,
        supervisor=supervisor,
        confirm="",
        stop_requested=lambda: False,
        on_event=emit,
        stop_word_source=stop_report,
        conversation=ConversationWindow(limits),
        exit_word_source=exit_report,
        stop_ends_session=False,
    )
    states: list[RuntimeState] = []
    built = {"factory_calls": 0}

    def factory():
        built["factory_calls"] += 1
        return loop

    runtime = AlwaysReadyRuntime(
        factory=factory,
        on_state=lambda state, detail: states.append(state),
        greeting="Hello from Jarvis.",
        warmup_timeout=1.0,
    )
    runtime_box["runtime"] = runtime
    return SimpleNamespace(
        runtime=runtime,
        loop=loop,
        manager=manager,
        tts=tts,
        listener=listener,
        events=events,
        states=states,
        built=built,
    )


def test_real_loop_never_started_before_start_and_greets_then_standby():
    rig = _integration_runtime(
        transcripts=["first question"],
        limits=ConversationLimits(max_turns=0, max_silent_turns=0),
    )
    assert rig.manager.state.name == "DISABLED"
    assert rig.listener.prepare_calls == 0

    rig.runtime.start()

    assert rig.runtime.state is RuntimeState.STANDBY
    assert rig.tts.greeting_spoken == ["Hello from Jarvis."]
    assert rig.tts.spoken == []
    assert rig.tts.waits == 1  # half-duplex tail after greeting
    assert rig.listener.prepare_calls == 0  # no microphone before arm()
    assert rig.manager.state.name == "DISABLED"
    assert rig.runtime.metrics["greeting_spoken"] is True
    assert rig.runtime.metrics["response_count"] == 0
    assert rig.runtime.metrics["first_response_ms"] is None


def test_multi_turn_conversation_reuses_one_tts_and_listener():
    listener = CountingListener(detections=1)
    rig = _integration_runtime(
        transcripts=["first question", "follow-up question"],
        limits=ConversationLimits(max_turns=1, max_silent_turns=2),
        listener=listener,
    )
    rig.runtime.start()
    rig.runtime.arm()
    stats = rig.runtime.run()

    assert stats.wakes == 1
    assert stats.turns_completed == 2
    assert stats.conversation_turns == 1
    # The greeting used one TTS instance; both replies used that same instance.
    assert rig.tts.greeting_spoken == ["Hello from Jarvis."]
    assert rig.tts.spoken == [
        "answer to first question",
        "answer to follow-up question",
    ]
    assert rig.built["factory_calls"] == 1
    assert rig.listener.prepare_calls == 1
    # One wake served; the follow-up turn never called the wake listener, and
    # the final listen only polled for the next wake before returning None.
    assert listener.served == 1
    assert listener.remaining == 0
    assert listener.listen_calls == 2

    metrics = rig.runtime.metrics
    assert metrics["response_count"] == 2
    assert metrics["first_response_ms"] is not None
    assert metrics["subsequent_response_ms"] is not None
    assert metrics["first_response_ms"] >= 0.0
    assert metrics["subsequent_response_ms"] >= 0.0
    assert len(metrics["reactivation_latencies_ms"]) == 1
    assert metrics["standby_reactivation_ms"] is not None

    # Truthful state sequence includes the greeting, wake, turn stages and
    # return to wake standby.
    assert rig.states[0] is RuntimeState.INITIALIZING
    assert rig.states[1] is RuntimeState.READY
    assert RuntimeState.SPEAKING in rig.states
    assert RuntimeState.LISTENING in rig.states
    assert RuntimeState.TRANSCRIBING in rig.states
    assert RuntimeState.THINKING in rig.states
    assert RuntimeState.STANDBY in rig.states
    assert any(kind == "standby" for kind, _ in rig.events)
    # Only the session rollover, not the greeting, is reported as shutdown.
    assert rig.runtime.state is RuntimeState.SHUTTING_DOWN


def test_repeated_wake_conversation_standby_cycles_reuse_runtime():
    listener = CountingListener(detections=2)
    rig = _integration_runtime(
        transcripts=["first question", "second question"],
        limits=ConversationLimits(max_turns=0, max_silent_turns=0),
        listener=listener,
    )
    rig.runtime.start()
    rig.runtime.arm()
    stats = rig.runtime.run()

    assert stats.wakes == 2
    assert stats.turns_completed == 2
    assert rig.built["factory_calls"] == 1
    assert rig.listener.prepare_calls == 1
    assert listener.served == 2
    assert listener.listen_calls == 3  # two wakes plus the final poll
    assert rig.tts.greeting_spoken == ["Hello from Jarvis."]
    assert rig.tts.spoken == ["answer to first question", "answer to second question"]

    metrics = rig.runtime.metrics
    assert metrics["response_count"] == 2
    # One reactivation for each wake: startup standby -> wake 1, turn-1
    # standby -> wake 2.
    assert len(metrics["reactivation_latencies_ms"]) == 2
    assert all(value >= 0.0 for value in metrics["reactivation_latencies_ms"])
    assert rig.states.count(RuntimeState.STANDBY) >= 2
    # The listener was closed cleanly once, with no second microphone owner.
    assert listener.close_calls == 1
    # The loop keeps the armed session across standby cycles; the one graceful
    # shutdown at the end releases it.
    assert rig.manager.state.name == "ARMED"
    assert rig.runtime.shutdown(reason="user stop") is True
    assert rig.manager.state.name != "ARMED"
    assert rig.runtime.state is RuntimeState.SHUTTING_DOWN


def test_shutdown_after_run_disarms_and_is_idempotent_after_start():
    rig = _integration_runtime(
        transcripts=["question"],
        limits=ConversationLimits(max_turns=0, max_silent_turns=0),
    )
    rig.runtime.start()
    rig.runtime.arm()
    rig.runtime.run()
    assert rig.runtime.state is RuntimeState.SHUTTING_DOWN

    # shutdown() is still a clean, single transition and never raises.
    first = rig.runtime.shutdown(reason="user stop")
    second = rig.runtime.shutdown(reason="again")
    assert first is True
    assert second is False
    assert rig.runtime.state is RuntimeState.SHUTTING_DOWN
