"""``jarvis wake`` — inspect and control the wake-word listener.

Default is OFF. ``status`` is read-only and never opens a microphone; it reports
what the system *would* do and what is missing. ``enable``/``disable`` are
explicit user actions.

The commands here deliberately do not start a listener unless asked. ``status``,
``probe``, ``enable`` and ``disable`` never open a device. ``listen`` is the one
explicit opt-in: a bounded, supervised capture that scores frames with the real
detector, reports a detection, and returns. It never executes a command, never
persists audio, and never runs unless invoked directly.

Every ``openjarvis.speech`` import is **inside** the command bodies. Importing
``openjarvis.speech`` executes the package ``__init__``, which eagerly loads all
STT/TTS backends -- including ``faster_whisper``, which imports numpy. Doing
that at module level would drag numpy into every ``jarvis`` invocation and break
the startup guarantee that a broken numpy cannot crash unrelated commands.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import click

#: Spoken phrase that switches an open HUD from the minimal wake view to the
#: full-system control deck (also recognised by the HUD's own microphone).
_FULL_SYSTEM_RE = re.compile(
    r"\b(?:run|start|launch|open|show|activate|enter)\s+(?:the\s+)?"
    r"(?:full\s+system|full\s+hud|full\s+interface|system\s+control)\b"
    r"|\bfull\s+system\b"
    r"|\btizimni\s+to[‘’'`ʻ]?liq\b"
    r"|\bto[‘’'`ʻ]?liq\s+tizim\b",
    re.IGNORECASE,
)

#: Spoken phrase that opens the dedicated HACKLESS workspace.
_HACKLESS_RE = re.compile(
    r"\b(?:run|start|launch|open|show|activate|enter|go\s+to)\s+(?:the\s+)?"
    r"(?:hackless|hack\s+less)(?:\s+(?:ui|hud|workspace|interface|mode))?\b"
    r"|\b(?:hackless|hack\s+less)\s+(?:ui|hud|workspace|interface|mode)\b"
    r"|\b(?:hackless|hack\s+less)\b",
    re.IGNORECASE,
)


def _status_payload() -> dict[str, object]:
    """Gather status without opening a device or importing sounddevice.

    Device resolution is deliberately **not** probed here. ``describe()`` imports
    ``sounddevice`` and enumerates PortAudio devices, which is exactly why
    ``status`` must not call it: status is the cheap, always-safe inspection, and
    the import cost belongs to an actual capture. ``audio_device_resolved`` is
    therefore ``None`` ("not probed"), not a claim that no device exists.
    """
    # Imported here, not at module scope: see the module docstring.
    from openjarvis.speech._audio_device import microphone_guard
    from openjarvis.speech._openwakeword import (
        OpenWakeWordDetector,
        probe_openwakeword,
    )
    from openjarvis.speech._wake_runtime import get_live_session, read_session_state

    probe = probe_openwakeword()
    live = get_live_session()
    payload: dict[str, Any] = {
        "enabled": False,  # shipped default; no persisted opt-in yet
        "armed": False,
        "state": "disabled",
        "runtime_state": "DISABLED",
        "paused": False,
        "keep_awake": False,
        "session": None,
        "detector": {
            "id": OpenWakeWordDetector.detector_id,
            "available": probe.available,
            "package_present": probe.package_present,
            "reason": probe.reason,
            "model_paths": list(probe.model_paths),
        },
        "audio_device_resolved": None,
        "audio_device_detail": "",
        "microphone_owned": microphone_guard.is_held,
        "microphone_owner": microphone_guard.owner,
        "tts_active": False,
        "recognition_available": probe.available,
    }
    if live is not None:
        session_mic = str(live.get("microphone") or "closed")
        payload.update(
            {
                "enabled": True,
                "armed": True,
                "state": str(live.get("state") or "listening"),
                "runtime_state": str(
                    live.get("runtime_state") or "INITIALIZING"
                ),
                "paused": bool(live.get("paused")),
                "keep_awake": bool(live.get("keep_awake")),
                "session": live,
                "microphone_owned": microphone_guard.is_held
                or session_mic == "open",
                "microphone_owner": microphone_guard.owner
                or str(live.get("microphone_owner") or ""),
            }
        )
    # A listener that could not use its microphone (busy, missing, denied) or
    # load its detector ends the session cleanly with a persisted degraded
    # flag. Surface it here too, so "why did wake not listen" has an answer
    # even after the process exited.
    degraded_record = live if live is not None else read_session_state()
    degraded = bool(
        isinstance(degraded_record, dict)
        and (
            degraded_record.get("degraded") is True
            or str(degraded_record.get("runtime_state") or "").upper()
            == "DEGRADED"
        )
    )
    payload["degraded"] = degraded
    reason = ""
    if degraded and isinstance(degraded_record, dict):
        raw_reason = degraded_record.get("last_error")
        if isinstance(raw_reason, str):
            reason = "".join(ch for ch in raw_reason if ch.isprintable())[:120]
    payload["degraded_reason"] = reason
    return payload


@click.group()
def wake() -> None:
    """Inspect or control the local wake-word listener (default: off)."""


@wake.command("status")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def status(as_json: bool) -> None:
    """Show wake-word status. Never opens the microphone."""
    payload = _status_payload()

    if as_json:
        click.echo(json.dumps(payload, indent=2, sort_keys=True))
        return

    detector = payload["detector"]
    session = payload.get("session")
    if session:
        click.echo(
            f"Wake word:   active (PID {session.get('pid')}, "
            f"session {str(session.get('session_id') or '')[:8]})"
        )
    else:
        click.echo("Wake word:   disabled (default)")
    click.echo(f"State:       {payload['state']}")
    click.echo(f"Runtime:     {payload['runtime_state']}")
    if payload.get("degraded"):
        reason = payload.get("degraded_reason") or "wake listener cannot listen"
        click.echo(f"Degraded:    {reason}")
    if session:
        startup_ms = session.get("startup_ms")
        if startup_ms is not None:
            details = [f"startup {float(startup_ms):.0f} ms"]
            if session.get("warmup_ms") is not None:
                details.append(f"warm-up {float(session['warmup_ms']):.0f} ms")
            if session.get("tts_init_ms") is not None:
                details.append(f"Kokoro {float(session['tts_init_ms']):.0f} ms")
            if session.get("model_init_ms") is not None:
                details.append(f"model {float(session['model_init_ms']):.0f} ms")
            if session.get("usable_wake_ms") is not None:
                details.append(
                    f"usable wake {float(session['usable_wake_ms']):.0f} ms"
                )
            if session.get("model_ready_ms") is not None:
                details.append(
                    f"model ready {float(session['model_ready_ms']):.0f} ms"
                )
            click.echo("Startup:     " + ", ".join(details))
        if payload.get("paused"):
            click.echo(
                "Paused:      yes (microphone closed; "
                "run `jarvis wake resume` to continue)"
            )
        click.echo(
            "Last event:  "
            + str(session.get("last_event") or "none")
            + (
                f" — keep-awake: {session.get('keep_awake_note')}"
                if session.get("keep_awake_note")
                else ""
            )
        )
    click.echo(f"Detector:    {detector['id']}")
    click.echo(
        "Recognition: "
        + ("available" if payload["recognition_available"] else "unavailable")
    )
    if detector["reason"]:
        click.echo(f"  Reason:    {detector['reason']}")
    click.echo(
        "Microphone:  "
        + (
            "IN USE by " + str(payload["microphone_owner"])
            if payload["microphone_owned"]
            else "free"
        )
    )
    resolved = payload["audio_device_resolved"]
    click.echo(
        "Device:      "
        + (
            "not probed (status never opens audio)"
            if resolved is None
            else "resolved"
            if resolved
            else "unavailable"
        )
    )
    if payload["audio_device_detail"]:
        click.echo(f"  Detail:    {payload['audio_device_detail']}")
    click.echo("TTS active:  " + ("yes" if payload["tts_active"] else "no"))


@wake.command("probe")
def probe() -> None:
    """Report detector availability without downloading anything."""
    from openjarvis.speech._openwakeword import probe_openwakeword
    from openjarvis.speech._voice_diagnostics import (
        check_capabilities,
        install_command,
        model_install_hint,
        pip_bootstrap_hint,
    )

    availability = probe_openwakeword()
    click.echo(
        f"openwakeword package: "
        f"{'present' if availability.package_present else 'missing'}"
    )
    if availability.model_paths:
        click.echo("model files:")
        for path in availability.model_paths:
            click.echo(f"  {path}")
    else:
        click.echo("model files: none found locally")
    if availability.available:
        click.echo("recognition: available")
    else:
        click.echo(f"recognition: unavailable — {availability.reason}")

    # A wake session needs four independent stages, not just the detector. Two
    # of them (capture, STT) used to be invisible here, which is how a host could
    # report "recognition: available" and still fail at the first wake.
    click.echo("")
    click.echo("voice pipeline:")
    reports = check_capabilities()
    for report in reports:
        click.echo(f"  {report.line()}")
    blocked = [report for report in reports if not report.ready]
    if blocked:
        click.echo("")
        if any(report.missing_packages for report in blocked):
            click.echo(f"Install with: {install_command()}")
            bootstrap = pip_bootstrap_hint()
            if bootstrap:
                click.echo(bootstrap)
        if any(report.missing_models for report in blocked):
            click.echo(model_install_hint())


@wake.command("enable")
def enable() -> None:
    """Acknowledge the wake feature. Does not start listening."""
    click.echo(
        "Wake word marked enabled for this session only. Nothing is listening: "
        "run `jarvis wake listen` for a bounded, explicit capture session."
    )


def _busy_microphone_message(guard: Any) -> str:
    """The "another component is capturing" message, or ``""`` when free.

    Reads the current owner without taking it: an ownership *check* must never
    be what blocks the real acquisition that follows.
    """
    if not getattr(guard, "is_held", False):
        return ""
    owner = getattr(guard, "owner", None)
    return f"cannot listen: microphone is in use by {owner!r}"


def _listen_once(
    *,
    seconds: float,
    threshold: float,
    device,
    echo=click.echo,
) -> int:
    """Claim the microphone, score frames, return 0 on wake else 1.

    Bounded by *seconds*. Captured audio is scored frame-by-frame and never
    written anywhere; only the current 80 ms block exists in memory. A
    detection reports and returns -- it never executes a command, and the
    microphone is released before this function returns so an immediately
    following capture is not blocked by a stale owner.
    """
    # Who owns the microphone is independent of whether recognition is
    # installed. Check it first: reporting "package missing" while another
    # component is capturing tells the user to install something that would not
    # help, and hides that the device is busy. The listener still re-checks when
    # it takes the guard, so this is a better message, not a weaker check.
    from openjarvis.speech._audio_device import microphone_guard
    from openjarvis.speech._openwakeword import (
        OpenWakeWordDetector,
        probe_openwakeword,
    )
    from openjarvis.speech._wake_listener import ListenerUnavailable, WakeListener

    busy = _busy_microphone_message(microphone_guard)
    if busy:
        echo(busy, err=True)
        return 1

    availability = probe_openwakeword()
    if not availability.available:
        echo(f"cannot listen: {availability.reason}", err=True)
        return 1

    detector = OpenWakeWordDetector(threshold=threshold)
    listener = WakeListener(detector, device=device)

    echo(
        f"listening for 'Hey Jarvis' or 'Jarvis' for {seconds:g}s "
        f"(threshold {threshold:g}, Ctrl+C to stop)..."
    )
    # Deadline starts after the one-time model load, so the advertised window
    # is actual listening time.
    deadline: list[float] = []
    try:
        listener.prepare()
        deadline.append(time.monotonic() + seconds)

        def should_continue() -> bool:
            return time.monotonic() < deadline[0]

        started = time.monotonic()
        result = listener.listen_until_detection(should_continue=should_continue)
    except KeyboardInterrupt:
        echo("stopped.")
        return 1
    except ListenerUnavailable as exc:
        echo(f"cannot listen: {exc.reason}", err=True)
        return 1
    finally:
        listener.close()

    elapsed = max(0.0, time.monotonic() - started)
    # Frames scored is *audio* consumed, not wall time: a host that drops input
    # makes the two diverge, and reporting only the frame count as seconds is
    # how a dropped phrase gets read as "the user spoke late".
    gaps = listener.audio_gaps

    if result is not None:
        frames = listener.frames_scored
        echo(
            f"WAKE 'Hey Jarvis' or 'Jarvis' at frame {frames} "
            f"({frames * 0.08:.2f}s of audio scored, {elapsed:.2f}s elapsed, "
            f"score {result.score:.4f})"
        )
        if gaps:
            echo(_gap_report(listener))
        return 0

    echo(
        f"no wake word in {seconds:g}s "
        f"({listener.frames_scored} frames scored, {elapsed:.2f}s elapsed, "
        f"highest score {listener.peak_score:.4f}; threshold {threshold:g})."
    )
    if gaps:
        echo(_gap_report(listener))
    return 1


def _gap_report(listener: Any) -> str:
    """One line naming input that was never scored, with the reason."""
    return (
        f"  input gaps: {listener.audio_gaps} "
        f"({listener.overflows} device overflow, {listener.short_reads} short read); "
        "that audio was dropped before it could be scored"
    )


def _safe_text(value: object) -> str:
    """Strip terminal controls from transcript/reply text before echoing."""
    return "".join(
        ch for ch in str(value) if ch in ("\n", "\t") or ch.isprintable()
    )


def _input_device_label(device: Any) -> str:
    """Name the input device a session will use, read-only.

    ``wake listen --device 1`` and ``wake assist`` without ``--device`` can pick
    *different* microphones, and a quiet array versus the device that was
    validated by hand looks exactly like "it does not hear me". Naming the
    resolved device turns that into a fact the user can check. Queries PortAudio
    only; opens no stream.
    """
    try:
        import sounddevice as sd

        info = (
            sd.query_devices(device, "input")
            if device is not None
            else sd.query_devices(kind="input")
        )
        name = str(info.get("name") or "").strip()
        index = device
        if index is None:
            try:
                index = sd.default.device[0]
            except (TypeError, IndexError, AttributeError):
                index = "default"
        label = f"device {index}" if index != "default" else "default input"
        return f"{label} ({name})" if name else label
    except Exception:  # noqa: BLE001 - a label must never block listening
        return "default input" if device is None else f"device {device}"


@wake.command("listen")
@click.option(
    "--seconds",
    type=float,
    default=20.0,
    show_default=True,
    help="How long to listen before giving up.",
)
@click.option(
    "--threshold",
    type=float,
    default=0.55,
    show_default=True,
    help="Detection score in (0, 1] (default accepts both 'Jarvis' and 'Hey Jarvis').",
)
@click.option("--device", type=int, default=None, help="Input device index.")
def listen(seconds: float, threshold: float, device) -> None:
    """Listen once for "Hey Jarvis" or "Jarvis". Explicit opt-in."""
    if seconds <= 0:
        raise click.BadParameter("must be positive", param_hint="--seconds")
    if not (0.0 < threshold <= 1.0):
        raise click.BadParameter("must be in (0, 1]", param_hint="--threshold")

    raise SystemExit(
        _listen_once(seconds=seconds, threshold=threshold, device=device)
    )


def _send_control(command: str, *, echo=click.echo) -> int:
    """Write a pause/resume/stop request for the live wake session."""
    from openjarvis.speech._wake_runtime import (
        get_live_session,
        write_control_request,
    )

    live = get_live_session()
    if live is None:
        echo("no running wake session", err=True)
        return 1
    try:
        write_control_request(
            command,
            session_id=str(live.get("session_id") or ""),
            pid=int(live.get("pid") or 0),
        )
    except (OSError, ValueError) as exc:
        echo(f"could not send {command}: {exc}", err=True)
        return 1
    echo(f"asked wake session (PID {live.get('pid')}) to {command}.")
    return 0


def _publish_stats(runtime: Any, stats: Any) -> None:
    """Copy privacy-safe loop counters into the status file."""
    if stats is None:
        return
    try:
        runtime.update(
            wakes=int(getattr(stats, "wakes", 0) or 0),
            turns_completed=int(getattr(stats, "turns_completed", 0) or 0),
            conversation_turns=int(getattr(stats, "conversation_turns", 0) or 0),
            stop_commands=int(getattr(stats, "stop_commands", 0) or 0),
            exit_commands=int(getattr(stats, "exit_commands", 0) or 0),
            failures=int(getattr(stats, "failures", 0) or 0),
            empty_captures=int(getattr(stats, "empty_captures", 0) or 0),
            empty_transcriptions=int(
                getattr(stats, "empty_transcriptions", 0) or 0
            ),
            input_gaps=int(getattr(stats, "input_gaps", 0) or 0),
        )
    except Exception:  # noqa: BLE001 - status persistence must not break exit
        pass


@wake.command("assist")
@click.option(
    "--threshold",
    type=float,
    default=0.55,
    show_default=True,
    help="Detection score in (0, 1] (default accepts both 'Jarvis' and 'Hey Jarvis').",
)
@click.option("--device", type=int, default=None, help="Input device index.")
@click.option(
    "--model",
    "model_name",
    default="",
    help="Model to answer with (default: configured model).",
)
@click.option(
    "--output-device",
    "output_device",
    default="",
    help=(
        "Output device index or name for spoken replies "
        "(default: configured output device / host default)."
    ),
)
@click.option(
    "--keep-awake/--no-keep-awake",
    default=True,
    show_default=True,
    help=(
        "Prevent system sleep while voice mode runs (the display may turn "
        "off). Session-scoped: restored on exit, no power setting changed."
    ),
)
@click.option(
    "--max-follow-ups",
    type=int,
    default=20,
    show_default=True,
    help=(
        "How many consecutive follow-up turns to answer before returning to "
        "wake standby (voice mode stays on). Must be at least 1."
    ),
)
def assist(
    threshold: float,
    device,
    model_name: str,
    output_device: str,
    keep_awake: bool,
    max_follow_ups: int,
) -> None:
    """Continuous voice assistant: "Hey Jarvis" or "Jarvis", ask, hear the answer.

    Explicit opt-in only; nothing listens unless this command is run. One wake
    opens a conversation: follow-up questions need no wake word. Say "stop",
    "goodbye", "that's all" or "stand by" to end the current conversation and
    return to wake standby; voice mode stays on and listening for "Hey Jarvis"
    or "Jarvis". Press Ctrl+C (or run `jarvis wake stop` from another terminal) to
    leave voice mode. After --max-follow-ups consecutive follow-up turns the
    conversation returns to wake standby. Capture is bounded and never
    persisted.
    """
    if not (0.0 < threshold <= 1.0):
        raise click.BadParameter("must be in (0, 1]", param_hint="--threshold")
    if max_follow_ups < 1:
        raise click.BadParameter("must be at least 1", param_hint="--max-follow-ups")

    # Local-first voice mode uses cached model assets. huggingface_hub otherwise
    # tries metadata requests on startup, which can stall for a minute or more
    # on a slow/blocked network before the first wake. The Startup launcher
    # already sets this; direct `jarvis wake assist` needs the same default.
    # setdefault keeps an explicit HF_HUB_OFFLINE=0 override for first-time
    # model downloads.
    import os

    os.environ.setdefault("HF_HUB_OFFLINE", "1")

    from openjarvis.speech._always_ready import AlwaysReadyRuntime
    from openjarvis.speech._assistant_loop import build_assistant_loop
    from openjarvis.speech._conversation import ConversationLimits, ConversationWindow
    from openjarvis.speech._openwakeword import probe_openwakeword
    from openjarvis.speech._voice_telemetry import VoiceDiagnosticsLog
    from openjarvis.speech._wake_keep_awake import keep_system_awake
    from openjarvis.speech._wake_runtime import (
        WakeSessionExists,
        WakeSessionRuntime,
    )

    # Fail before any device is touched: a missing model would otherwise look
    # like the microphone silently ignoring the user.
    availability = probe_openwakeword()
    if not availability.available:
        click.echo(f"cannot listen: {availability.reason}", err=True)
        raise SystemExit(1)

    stop = {"requested": False}
    runtime = WakeSessionRuntime()
    try:
        runtime.start()
    except WakeSessionExists as exc:
        pid = exc.existing.get("pid", "unknown")
        click.echo(
            f"another wake session is already running (PID {pid}); "
            "run `jarvis wake stop` from that session first",
            err=True,
        )
        raise SystemExit(1) from exc
    telemetry = VoiceDiagnosticsLog(session_id=runtime.session_id)
    show_transcripts = True
    try:
        from openjarvis.core.config import load_config

        loaded = load_config()
        show_transcripts = bool(
            getattr(getattr(loaded, "speech", None), "show_transcripts", True)
        )
    except Exception:  # noqa: BLE001 - diagnostics default to the safe display
        show_transcripts = True

    def _stop_requested() -> bool:
        return bool(stop["requested"] or runtime.stop_requested())

    # The runtime controller is created below; events can fire only after it
    # exists, but the observer closure needs a stable bridge to it.
    assistant_box: dict[str, Any] = {"runtime": None}
    last_state = {"value": ""}

    def _on_runtime_state(state, detail: str = "") -> None:
        assistant = assistant_box.get("runtime")
        fields: dict[str, Any] = {"runtime_state": state.value}
        if assistant is not None:
            try:
                fields.update(assistant.metrics)
            except Exception:  # noqa: BLE001 - metrics never break status
                pass
        try:
            runtime.update(**fields)
        except Exception:  # noqa: BLE001 - status must never break voice mode
            pass
        if state.value != last_state["value"]:
            last_state["value"] = state.value
            click.echo(f"  state: {state.value}")

    def on_event(kind: str, message: str) -> None:
        # Publish the generic stage state first, then let AlwaysReadyRuntime
        # refine it. observe_event("listening_ready") can emit MODEL_READY
        # immediately (when warm-up already finished); applying the raw event
        # afterwards used to overwrite that with LISTENING_READY, leaving the
        # persisted status stuck below the model's real state.
        try:
            runtime.apply_event(kind, message)
        except Exception:  # noqa: BLE001 - status must never break voice mode
            pass
        assistant = assistant_box.get("runtime")
        if assistant is not None:
            try:
                assistant.observe_event(kind, message)
            except Exception:  # noqa: BLE001 - state tracking is best effort
                pass
        # Publish the authoritative loop counters on every event too. The
        # shutdown copy below is not enough: while the session is live,
        # `wake status` otherwise showed response_count > 0 with
        # turns_completed = 0 (and missed empty/failure counts) until exit.
        # These are absolute counters, so repeated writes cannot double-count.
        loop = getattr(assistant, "loop", None) if assistant is not None else None
        _publish_stats(runtime, getattr(loop, "stats", None))
        if kind == "greeting":
            click.echo(f"  JARVIS: {_safe_text(message)}")
        elif kind == "detector_ready":
            click.echo("  wake detector ready; opening microphone...")
        elif kind in ("ready", "listening_ready"):
            click.echo(
                f"Listening for 'Hey Jarvis' or 'Jarvis' on "
                f"{_input_device_label(device)} (Ctrl+C to stop)..."
            )
        elif kind == "diagnostics":
            click.echo(f"  diagnostics: {_safe_text(message)}")
        elif kind == "listening":
            # The microphone is closed for the whole turn, so this is the only
            # way to know it is open again. Without it, a wake word spoken over
            # the reply looks like it was ignored.
            if message == "conversation":
                click.echo("  listening for your next message...")
            else:
                click.echo("  listening again...")
        elif kind == "wake":
            click.echo(f"  wake detected ({message})")
            # Bring the JARVIS HUD to the front the moment the wake word is
            # heard. Launching happens on a daemon thread and is best effort:
            # a missing browser or server must never break voice mode.
            try:
                from openjarvis.cli.hud_cmd import open_hud_on_wake

                open_hud_on_wake()
            except Exception:  # noqa: BLE001 - HUD launch is optional
                pass
        elif kind == "mic_closed":
            # Mic ownership is part of the visible state: "it did not hear me"
            # is otherwise indistinguishable from "it was not listening".
            click.echo("  microphone closed; answering")
        elif kind == "conversation":
            click.echo(f"  conversation open: {message}")
        elif kind in ("audio", "speech", "llm", "tts"):
            # Stage status only: no audio and no transcript text here.
            click.echo(f"  {_safe_text(message)}")
        elif kind == "stt":
            click.echo(f"  {_safe_text(message)}")
        elif kind == "heard":
            if _FULL_SYSTEM_RE.search(message or ""):
                # Switch any open HUD to the full-system control deck. The HUD
                # polls the mode file, so this works even across processes;
                # open_hud_on_wake is a no-op when the window is already up.
                try:
                    from openjarvis.cli.hud_cmd import (
                        notify_hud_mode,
                        open_hud_on_wake,
                    )

                    notify_hud_mode("full")
                    open_hud_on_wake()
                except Exception:  # noqa: BLE001 - HUD switching is optional
                    pass
            elif _HACKLESS_RE.search(message or ""):
                # Open the dedicated HACKLESS workspace window when the
                # spoken command "run hackless" is heard.
                try:
                    from openjarvis.cli.hud_cmd import open_hackless

                    open_hackless()
                except Exception:  # noqa: BLE001 - workspace launch is optional
                    pass
            if show_transcripts:
                click.echo(f"  JARVIS heard: {_safe_text(message)}")
        elif kind == "response":
            click.echo("  response generated")
        elif kind == "reply":
            if show_transcripts:
                click.echo(f"  JARVIS: {_safe_text(message)}")
        elif kind == "playback":
            click.echo(f"  Voice output: {_safe_text(message)}")
        elif kind == "capture_failed":
            click.echo(f"  capture failed: {_safe_text(message)}")
        elif kind == "stt_failed":
            click.echo(f"  transcription failed: {_safe_text(message)}")
        elif kind == "empty":
            click.echo(f"  {_safe_text(message)}; listening again")
        elif kind == "failed":
            click.echo(f"  turn failed: {_safe_text(message)}")
        elif kind == "disarmed":
            click.echo(f"  stopped after repeated failure: {_safe_text(message)}")
        elif kind == "exit":
            click.echo("  conversation ended; returning to wake standby")
        elif kind == "standby":
            # The exit case already printed the finer-grained line above.
            if message == "turn limit":
                click.echo(
                    "  back to wake standby (turn limit) — voice mode is still "
                    "on; say 'Hey Jarvis' or 'Jarvis' to continue"
                )
            elif message == "silence":
                click.echo(
                    "  back to wake standby (silence) — voice mode is still on; "
                    "say 'Hey Jarvis' or 'Jarvis' to continue"
                )
            elif message == "wake phrase":
                click.echo(
                    "  back to wake standby — voice mode is still on; say "
                    "'Hey Jarvis' or 'Jarvis' to continue"
                )
            elif message != "exit":
                click.echo(f"  back to wake standby ({_safe_text(message)})")
        elif kind == "stop":
            # In always-ready mode a spoken stop returns to wake standby; the
            # process leaves voice mode only on Ctrl+C / `jarvis wake stop`.
            if "returning to wake standby" in message:
                click.echo(
                    "  stop command recognised; returning to wake standby — "
                    "voice mode stays on"
                )
            else:
                click.echo("  stop command recognised; leaving voice mode")
        elif kind == "paused":
            click.echo(
                "  paused: microphone closed; run `jarvis wake resume` to continue"
            )
        elif kind == "resumed":
            click.echo("  resumed; listening")
        elif kind == "warning":
            click.echo(f"  warning: {_safe_text(message)}", err=True)
        elif kind == "stopped":
            click.echo("Voice mode off.")

    def _build_loop():
        return build_assistant_loop(
            device=device,
            threshold=threshold,
            model=model_name or None,
            stop_requested=_stop_requested,
            pause_requested=lambda: runtime.pause_requested(),
            on_event=on_event,
            output_device=output_device or None,
            conversation=ConversationWindow(
                ConversationLimits(max_turns=max_follow_ups)
            ),
            # Always-ready: a spoken "stop" ends the conversation and returns
            # to wake standby instead of killing wake listening.
            stop_ends_session=False,
            telemetry=telemetry,
            # Fast startup: build once, return immediately, preload the wake
            # detector in the background, and let the model warm-up finish
            # after the microphone is already listening for "Hey Jarvis".
            defer_warmup=True,
        )

    assistant = AlwaysReadyRuntime(
        factory=_build_loop,
        on_state=_on_runtime_state,
    )
    assistant_box["runtime"] = assistant
    try:
        # Build once, await the one-time warm-up, speak the startup greeting
        # and enter wake standby. Nothing opens the microphone until arm().
        loop = assistant.start()
    except KeyboardInterrupt:
        assistant.shutdown(reason="user stop")
        runtime.finish(reason="user stop")
        click.echo("\nstopped during startup.")
        return
    except Exception as exc:  # noqa: BLE001 - release the lock on any setup failure
        assistant.shutdown(reason="start failed")
        runtime.finish(reason="start failed")
        click.echo(f"cannot start voice mode: {exc}", err=True)
        raise SystemExit(1) from exc

    def _interrupt_playback(command: str) -> None:
        if command not in ("pause", "stop"):
            return
        method = getattr(loop, "request_stop_playback", None)
        if callable(method):
            method(reason=command)

    runtime.set_control_callback(_interrupt_playback)

    stats = None
    try:
        # Explicit user activation; nothing listens before this. Inside the
        # try so a failure here still runs the finally that releases the
        # session lock and status file.
        assistant.arm()
        with keep_system_awake(keep_awake) as keep_note:
            runtime.update(
                device=_input_device_label(device),
                model=model_name or "",
                keep_awake=bool(keep_awake and "sleep prevented" in keep_note),
                keep_awake_note=keep_note,
            )
            try:
                stats = assistant.run()
            except KeyboardInterrupt:
                click.echo("\nstopping...")
                stop["requested"] = True
                stats = loop.stats
            except Exception as exc:  # noqa: BLE001 - summarize instead of a traceback
                click.echo(
                    f"  voice session stopped after an unexpected error: "
                    f"{_safe_text(exc)}",
                    err=True,
                )
                stats = loop.stats
    finally:
        assistant.shutdown(
            reason=(
                "control stop"
                if runtime.stop_is_requested
                else "user stop"
                if stop["requested"]
                else "session ended"
            )
        )
        _publish_stats(runtime, stats)
        telemetry.record(
            "session_stop",
            wakes=int(getattr(stats, "wakes", 0) or 0) if stats else 0,
            turns_completed=int(getattr(stats, "turns_completed", 0) or 0)
            if stats
            else 0,
            failures=int(getattr(stats, "failures", 0) or 0) if stats else 0,
        )
        runtime.finish(
            reason=(
                "control stop"
                if runtime.stop_is_requested
                else "user stop"
                if stop["requested"]
                else "session ended"
            )
        )

    if stats.turns_completed or stats.wakes:
        # A stop-word turn completes with no answer and no failure, so it must
        # be named here -- otherwise "1 wake(s), 0 answer(s), 0 failure(s)"
        # reads like something went wrong when the user simply asked to stop.
        # Conversation exits are named separately from session stops because
        # they are different intentions: one returns to standby, one ends voice
        # mode.
        parts = [f"{stats.wakes} wake(s)", f"{stats.turns_completed} answer(s)"]
        if stats.stop_commands:
            parts.append(f"{stats.stop_commands} stop command(s)")
        if stats.exit_commands:
            parts.append(f"{stats.exit_commands} conversation exit(s)")
        if stats.conversation_turns:
            parts.append(f"{stats.conversation_turns} follow-up(s)")
        if getattr(stats, "empty_captures", 0):
            parts.append(f"{stats.empty_captures} empty capture(s)")
        if getattr(stats, "empty_transcriptions", 0):
            parts.append(f"{stats.empty_transcriptions} empty transcription(s)")
        for attr, label in (
            ("capture_failures", "capture failure(s)"),
            ("stt_failures", "STT failure(s)"),
            ("tts_failures", "TTS failure(s)"),
        ):
            count = getattr(stats, attr, 0)
            if count:
                parts.append(f"{count} {label}")
        click.echo(
            f"Session: {', '.join(parts)}, {stats.failures} failure(s)."
        )
        # Where the last turn's time went. Printed because "voice feels slow"
        # is otherwise unattributable: STT, the wait before JARVIS speaks, and
        # TTS have very different fixes.
        def _timing_line(label: str, timing: dict) -> str:
            return (
                f"{label}: "
                f"capture {float(timing.get('capture_ms', 0)):.0f} ms, "
                f"stt {float(timing.get('stt_ms', 0)):.0f} ms, "
                f"first audio {float(timing.get('first_audio_ms', 0)):.0f} ms, "
                f"tts {float(timing.get('tts_ms', 0)):.0f} ms, "
                f"total {float(timing.get('total_ms', 0)):.0f} ms"
                + (
                    f" (failed in {timing['error_stage']})"
                    if timing.get("error_stage")
                    else ""
                )
                + (
                    f" (empty: {timing['empty_reason']})"
                    if timing.get("empty_reason")
                    else ""
                )
                + (
                    " (nothing spoken)"
                    if timing.get("playback_status") == "skipped"
                    else ""
                )
                + (
                    f" (playback: {timing['playback_status']})"
                    if timing.get("playback_status")
                    in ("completed", "interrupted", "failed")
                    else ""
                )
                + "."
            )

        timing = stats.last_timing
        if timing:
            click.echo(_timing_line("Last turn", timing))
            # A stop command or empty capture is a turn, but it has no reply,
            # so its 0 ms first-audio/TTS is truthful rather than a broken
            # stopwatch. Keep the last answered turn visible too.
            last_answer = getattr(stats, "last_answer_timing", None) or {}
            if last_answer and last_answer != timing:
                click.echo(_timing_line("Last answer", last_answer))

    # Never inside the wake-count guard: a session that never woke is exactly
    # the case where "the host dropped the phrase" must not be silent.
    gaps = getattr(stats, "input_gaps", 0)
    if gaps:
        click.echo(
            f"Input gaps: {gaps} read(s) were dropped before scoring; "
            "the host did not deliver all captured audio."
        )


@wake.command("pause")
def pause() -> None:
    """Pause the running wake session and release the microphone."""
    raise SystemExit(_send_control("pause"))


@wake.command("resume")
def resume() -> None:
    """Resume a paused wake session."""
    raise SystemExit(_send_control("resume"))


@wake.command("stop")
def stop() -> None:
    """Stop the running wake session and return to the off state."""
    raise SystemExit(_send_control("stop"))


@wake.command("install-startup")
@click.option(
    "--confirm-hardware-accepted",
    is_flag=True,
    help=(
        "Required: confirms real laptop microphone/speaker acceptance was "
        "completed before enabling launch at sign-in."
    ),
)
def install_startup(confirm_hardware_accepted: bool) -> None:
    """Add an opt-in Startup launcher for `jarvis wake assist`."""
    if not confirm_hardware_accepted:
        click.echo(
            "refusing to install startup launcher: real hardware acceptance "
            "must be confirmed first; re-run with --confirm-hardware-accepted",
            err=True,
        )
        raise SystemExit(1)
    from openjarvis.speech._wake_startup import install_startup as _install

    try:
        path = _install()
    except OSError as exc:
        click.echo(f"could not write startup launcher: {exc}", err=True)
        raise SystemExit(1) from exc
    click.echo(f"Installed startup launcher: {path}")


@wake.command("uninstall-startup")
def uninstall_startup() -> None:
    """Remove the OpenJarvis Startup launcher if it is present."""
    from openjarvis.speech._wake_startup import uninstall_startup as _uninstall

    removed = _uninstall()
    if removed:
        click.echo("Removed the OpenJarvis startup launcher.")
    else:
        click.echo("No OpenJarvis startup launcher was installed.")


@wake.command("disable")
def disable() -> None:
    """Return to the default off state."""
    # Imported here so the guard is resolved at call time, and so this command
    # stays importable without the speech package.
    from openjarvis.speech._audio_device import microphone_guard
    from openjarvis.speech._wake_runtime import (
        get_live_session,
        write_control_request,
    )

    # Read-only: disabling wake must never release another component's claim.
    if microphone_guard.is_held:
        click.echo(
            f"warning: microphone is held by {microphone_guard.owner!r}; "
            "disable does not override another component's ownership"
        )
    live = get_live_session()
    if live is not None:
        try:
            write_control_request(
                "stop",
                session_id=str(live.get("session_id") or ""),
                pid=int(live.get("pid") or 0),
            )
            click.echo(
                f"Asked running wake session (PID {live.get('pid')}) to stop."
            )
        except (OSError, ValueError):
            pass
    click.echo("Wake word disabled.")


__all__ = ["wake"]
