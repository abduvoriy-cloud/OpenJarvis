"""OJ-P32-M06 probe: lazy speech backend loading + synthetic VAD retry-gate corpus.

Isolated and read-only: spawns fresh Python interpreters for import timing,
uses temp audio in memory, reads live config hash only to confirm no change.
No network calls, no live services, no writes outside the output JSON path.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import statistics
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
LIVE_CONFIG = Path(os.path.expanduser("~")) / ".openjarvis" / "config.toml"
HEAVY = [
    "httpx",
    "numpy",
    "faster_whisper",
    "onnxruntime",
    "openai",
    "PIL",
    "sounddevice",
    "soundfile",
    "requests",
]
STT_BACKEND_MODULES = [
    "openjarvis.speech.faster_whisper",
    "openjarvis.speech.openai_whisper",
    "openjarvis.speech.deepgram",
]
TTS_BACKEND_MODULES = [
    "openjarvis.speech.kokoro_tts",
    "openjarvis.speech.piper_tts",
    "openjarvis.speech.openai_tts",
    "openjarvis.speech.cartesia_tts",
    "openjarvis.speech.elevenlabs_tts",
]
PIPER_SPEECH = (
    ROOT
    / "docs"
    / "master_blueprint_v1.0"
    / "evidence"
    / "OJ-P32"
    / "20261229-voice-stt-hardening"
    / "stt_input_piper_uz.wav"
)
REPEATS = 3


def config_fingerprint() -> dict:
    if not LIVE_CONFIG.exists():
        return {"exists": False, "size": 0, "sha256": ""}
    raw = LIVE_CONFIG.read_bytes()
    return {
        "exists": True,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _child_code(scenario: str) -> str:
    common = f"""
import json, sys, time
HEAVY = {HEAVY!r}
BACKENDS = {STT_BACKEND_MODULES!r} + {TTS_BACKEND_MODULES!r}
t0 = time.perf_counter()
"""
    bodies = {
        "eager_all": """
import importlib
for name in BACKENDS:
    importlib.import_module(name)
""",
        "lazy_package": """
import openjarvis.speech
""",
        "lazy_tts_discovery": """
import openjarvis.speech._tts_discovery
""",
        "lazy_stt_discovery": """
import openjarvis.speech._discovery
""",
        "lazy_ensure_piper": """
from openjarvis.speech import ensure_tts_backend
assert ensure_tts_backend('piper') is True
""",
        "lazy_ensure_faster_whisper": """
from openjarvis.speech import ensure_stt_backend
assert ensure_stt_backend('faster-whisper') is True
""",
    }
    tail = """
elapsed_ms = (time.perf_counter() - t0) * 1000.0
loaded = set(sys.modules)
print(json.dumps({
    'elapsed_ms': round(elapsed_ms, 2),
    'heavy_loaded': sorted(m for m in HEAVY if m in loaded),
    'backends_loaded': sorted(m for m in BACKENDS if m in loaded),
}))
"""
    return common + bodies[scenario] + tail


def run_scenario(scenario: str) -> dict:
    runs = []
    for _ in range(REPEATS):
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", _child_code(scenario)],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            return {"error": proc.stderr[-2000:], "runs": runs}
        runs.append(json.loads(proc.stdout.strip().splitlines()[-1]))
    med = statistics.median(r["elapsed_ms"] for r in runs)
    return {
        "runs_ms": [r["elapsed_ms"] for r in runs],
        "median_ms": round(med, 2),
        "heavy_loaded": runs[-1]["heavy_loaded"],
        "backends_loaded": runs[-1]["backends_loaded"],
    }


def _wav_bytes(np, samples, sr: int = 16000) -> bytes:
    pcm16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _vad_stats(np, audio_bytes: bytes, fw) -> tuple[object, float, float]:
    import io as _io

    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import get_vad_model

    decoded = decode_audio(_io.BytesIO(audio_bytes), sampling_rate=16000)
    pad = (512 - len(decoded) % 512) % 512
    padded = np.pad(decoded, (0, pad)) if pad else decoded
    probs = np.asarray(get_vad_model()(padded)).reshape(-1)
    return (
        fw._speech_activity_evidence(audio_bytes, "wav"),
        round(float(probs.max()), 4),
        round(float((probs >= fw._VAD_RETRY_PROB_FLOOR).mean()), 4),
    )


def run_vad_corpus() -> dict:
    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import numpy as np

    from openjarvis.speech import faster_whisper as fw
    from faster_whisper.audio import decode_audio

    rng = np.random.default_rng(20261229)
    sr = 16000
    cases: list[tuple[str, str, object, bytes]] = []

    def add(name: str, kind: str, expected: bool, samples) -> None:
        cases.append((name, kind, expected, _wav_bytes(np, samples)))

    add("silence_1s", "silence", False, np.zeros(sr))
    add("silence_3s", "silence", False, np.zeros(3 * sr))
    t = np.arange(sr) / sr
    add("tone_440hz_1s", "tone", False, 0.3 * np.sin(2 * np.pi * 440 * t))
    t3 = np.arange(3 * sr) / sr
    add("tone_440hz_3s", "tone", False, 0.3 * np.sin(2 * np.pi * 440 * t3))
    click = np.zeros(sr)
    click[sr // 2 : sr // 2 + 80] = 0.9
    add("impulse_click_1s", "impulse", False, click)
    for amp in (0.02, 0.1, 0.3):
        for dur in (0.5, 1.0, 2.0, 4.0):
            noise = rng.normal(0, amp, int(dur * sr)).astype(np.float32)
            add(f"white_noise_amp{amp}_{dur}s", "noise", False, noise)

    speech_raw = PIPER_SPEECH.read_bytes()
    speech = decode_audio(io.BytesIO(speech_raw), sampling_rate=16000)
    cases.append(("piper_speech_uz", "speech", True, speech_raw))
    for pad_s in (0.2, 0.5, 1.0, 2.0):
        pad = np.zeros(int(pad_s * sr), dtype=np.float32)
        x = np.concatenate([pad, speech, pad]).astype(np.float32)
        cases.append(
            (f"piper_speech_pad{pad_s}s", "speech", True, _wav_bytes(np, x))
        )
    for amp in (0.01, 0.05, 0.15):
        x = (speech + rng.normal(0, amp, len(speech))).astype(np.float32)
        cases.append(
            (f"piper_speech_noise{amp}", "speech", True, _wav_bytes(np, x))
        )
    for dur in (0.5, 1.0, 2.0):
        x = speech[: int(dur * sr)].astype(np.float32)
        cases.append(
            (f"piper_speech_lead{dur}s", "speech", True, _wav_bytes(np, x))
        )

    results = []
    for name, kind, expected, audio in cases:
        actual, max_prob, active = _vad_stats(np, audio, fw)
        results.append(
            {
                "name": name,
                "kind": kind,
                "expected": expected,
                "actual": actual,
                "passed": actual is expected,
                "max_prob": max_prob,
                "active_fraction": active,
            }
        )

    undecodable_actual = fw._speech_activity_evidence(b"not-real-audio", "wav")

    # Boundary arithmetic with a deterministic fake VAD (in-process, restored).
    import faster_whisper.audio as fw_audio
    import faster_whisper.vad as fw_vad

    orig_decode = fw_audio.decode_audio
    orig_vad = fw_vad.get_vad_model
    boundary_profiles = [
        ("all_below_floor_0.24", [0.24] * 30, False),
        ("exact_floor_0.25_all", [0.25] * 30, True),
        ("active_2_of_20_below", [0.25] * 2 + [0.05] * 18, False),
        ("active_3_of_20_boundary", [0.25] * 3 + [0.05] * 17, True),
        ("brief_spike", [0.0] * 28 + [0.44, 0.30], False),
        ("burst_14_of_100", [0.9] * 14 + [0.0] * 86, False),
        ("burst_15_of_100_boundary", [0.9] * 15 + [0.0] * 85, True),
        ("sustained_speech", [0.4] * 20, True),
    ]
    boundary_results = []
    try:
        for name, probs, expected in boundary_profiles:
            arr = np.array(probs, dtype=np.float32)

            class _Model:
                def __call__(self, audio):
                    return arr

            fw_audio.decode_audio = lambda buf, sampling_rate=16000: np.zeros(
                16000, dtype=np.float32
            )
            fw_vad.get_vad_model = lambda: _Model()
            actual = fw._speech_activity_evidence(b"fake", "wav")
            boundary_results.append(
                {
                    "name": name,
                    "expected": expected,
                    "actual": actual,
                    "passed": actual is expected,
                }
            )
    finally:
        fw_audio.decode_audio = orig_decode
        fw_vad.get_vad_model = orig_vad

    return {
        "thresholds": {
            "probability_floor": fw._VAD_RETRY_PROB_FLOOR,
            "active_fraction": fw._VAD_RETRY_ACTIVE_FRACTION,
        },
        "corpus_total": len(results),
        "corpus_passed": sum(1 for r in results if r["passed"]),
        "corpus": results,
        "undecodable_returns": undecodable_actual,
        "undecodable_keeps_retry": undecodable_actual is None,
        "boundary_passed": sum(1 for r in boundary_results if r["passed"]),
        "boundary_total": len(boundary_results),
        "boundary": boundary_results,
    }


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    before = config_fingerprint()
    errors: list[str] = []

    scenarios = [
        "eager_all",
        "lazy_package",
        "lazy_tts_discovery",
        "lazy_stt_discovery",
        "lazy_ensure_piper",
        "lazy_ensure_faster_whisper",
    ]
    cold: dict = {}
    for s in scenarios:
        try:
            cold[s] = run_scenario(s)
        except Exception as exc:  # noqa: BLE001
            cold[s] = {"error": repr(exc)}
            errors.append(f"cold_start {s}: {exc}")

    try:
        vad = run_vad_corpus()
    except Exception as exc:  # noqa: BLE001
        vad = {"error": repr(exc)}
        errors.append(f"vad: {exc}")

    after = config_fingerprint()

    def ok(scenario: str, field: str, expected) -> bool:
        return cold.get(scenario, {}).get(field) == expected

    checks = {
        "eager_simulation_loads_heavy": bool(
            cold.get("eager_all", {}).get("heavy_loaded")
        ),
        "eager_simulation_loads_all_backends": len(
            cold.get("eager_all", {}).get("backends_loaded", [])
        )
        == len(STT_BACKEND_MODULES) + len(TTS_BACKEND_MODULES),
        "lazy_package_no_heavy": ok("lazy_package", "heavy_loaded", []),
        "lazy_package_no_backends": ok("lazy_package", "backends_loaded", []),
        "lazy_tts_discovery_no_heavy": ok("lazy_tts_discovery", "heavy_loaded", []),
        "lazy_tts_discovery_no_backends": ok(
            "lazy_tts_discovery", "backends_loaded", []
        ),
        "lazy_stt_discovery_no_heavy": ok("lazy_stt_discovery", "heavy_loaded", []),
        "lazy_stt_discovery_no_backends": ok(
            "lazy_stt_discovery", "backends_loaded", []
        ),
        "lazy_ensure_piper_only_piper": ok(
            "lazy_ensure_piper",
            "backends_loaded",
            ["openjarvis.speech.piper_tts"],
        ),
        "lazy_ensure_piper_no_heavy": ok("lazy_ensure_piper", "heavy_loaded", []),
        "lazy_ensure_faster_whisper_only_fw": ok(
            "lazy_ensure_faster_whisper",
            "backends_loaded",
            ["openjarvis.speech.faster_whisper"],
        ),
        "lazy_ensure_faster_whisper_no_heavy": ok(
            "lazy_ensure_faster_whisper", "heavy_loaded", []
        ),
        "lazy_package_faster_than_eager": (
            "median_ms" in cold.get("lazy_package", {})
            and "median_ms" in cold.get("eager_all", {})
            and cold["lazy_package"]["median_ms"] < cold["eager_all"]["median_ms"]
        ),
        "vad_available": "error" not in vad,
        "vad_thresholds_unchanged": (
            vad.get("thresholds", {}).get("probability_floor") == 0.25
            and vad.get("thresholds", {}).get("active_fraction") == 0.15
        ),
        "vad_corpus_all_passed": vad.get("corpus_passed") == vad.get("corpus_total")
        and vad.get("corpus_total", 0) > 0,
        "vad_speech_cases_accepted": all(
            r["actual"] is True
            for r in vad.get("corpus", [])
            if r["kind"] == "speech"
        ),
        "vad_non_speech_cases_rejected": all(
            r["actual"] is False
            for r in vad.get("corpus", [])
            if r["kind"] != "speech"
        ),
        "vad_undecodable_keeps_retry": vad.get("undecodable_keeps_retry") is True,
        "vad_boundary_all_passed": vad.get("boundary_passed")
        == vad.get("boundary_total")
        and vad.get("boundary_total", 0) > 0,
        "live_config_unchanged": before == after,
        "no_errors": not errors,
    }
    verdict = "PASS" if all(checks.values()) else "FAIL"
    result = {
        "verdict": verdict,
        "error": errors or None,
        "checks": checks,
        "cold_start": cold,
        "vad": vad,
        "live_config_before": before,
        "live_config_after": after,
        "live_config_unchanged": before == after,
    }
    text = json.dumps(result, indent=2)
    if out_path is not None:
        out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
