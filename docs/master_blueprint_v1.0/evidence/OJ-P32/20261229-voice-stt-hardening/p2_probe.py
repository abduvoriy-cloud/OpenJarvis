import io, json, math, os, struct, time, wave
from pathlib import Path

out = {}

# --- STT retry gate probe ---
from openjarvis.speech.faster_whisper import FasterWhisperBackend
buf = io.BytesIO()
with wave.open(buf, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b"".join(struct.pack("<h", int(1200*math.sin(2*math.pi*220*i/16000))) for i in range(16000)))
sine = buf.getvalue()
b = FasterWhisperBackend(model_size="small", device="cpu", compute_type="int8", beam_size=5, hotwords="Jarvis", vad_filter=True)
t = time.perf_counter(); b.health(); out["stt_health_ms"] = round((time.perf_counter()-t)*1000, 1)
t = time.perf_counter(); r = b.transcribe(sine, format="wav", language="uz"); sine_ms = round((time.perf_counter()-t)*1000, 1)
out["stt_sine_transcribe_ms"] = sine_ms
out["stt_sine_chars"] = len(r.text or "")
out["stt_sine_text"] = (r.text or "")[:40]

sp_path = Path(r"C:\Users\i7\AppData\Local\Temp\opencode\ojp32_piper_uz.wav")
if sp_path.is_file():
    sp = sp_path.read_bytes()
    t = time.perf_counter(); r2 = b.transcribe(sp, format="wav", language="uz"); speech_ms = round((time.perf_counter()-t)*1000, 1)
    out["stt_piper_speech_transcribe_ms"] = speech_ms
    out["stt_piper_speech_chars"] = len(r2.text or "")
    out["stt_piper_speech_text"] = (r2.text or "")[:120]

# --- isolated TTS language fallback probe ---
home = Path(r"C:\Users\i7\AppData\Local\Temp\opencode\ojp32-voice\home")
home.mkdir(parents=True, exist_ok=True)
(home / "config.toml").write_text('[speech]\nlanguage = "uz"\ntts_backend = "kokoro"\nvoice_id = "bm_george"\n', encoding="utf-8")
os.environ["OPENJARVIS_HOME"] = str(home)
os.environ["OPENJARVIS_PIPER_DIR"] = r"C:\Users\i7\.openjarvis\models\piper"
from openjarvis.core.config import load_config
from openjarvis.speech._tts_discovery import voice_preferences, get_tts_backend
cfg = load_config()
preferred, voice_id, speed = voice_preferences(cfg)
out["tts_resolved"] = {"backend": preferred, "voice_id": voice_id, "speed": speed, "configured_tts_backend": cfg.speech.tts_backend, "configured_voice_id": cfg.speech.voice_id, "language": cfg.speech.language}
t = time.perf_counter(); backend = get_tts_backend(preferred, attempted=set()); out["tts_discovery_ms"] = round((time.perf_counter()-t)*1000, 1)
out["tts_active_backend"] = getattr(backend, "backend_id", None)
t = time.perf_counter(); res = backend.synthesize("Salom, men Jarvis. Bugun sizga qanday yordam bera olaman?", voice_id=voice_id, speed=speed, output_format="wav"); out["tts_synth_ms"] = round((time.perf_counter()-t)*1000, 1)
out["tts_audio_bytes"] = len(res.audio)
out["tts_sample_rate"] = res.sample_rate
out["tts_voice_returned"] = res.voice_id
Path(r"C:\Users\i7\AppData\Local\Temp\opencode\ojp32_tts_fallback.wav").write_bytes(res.audio)
print(json.dumps(out, ensure_ascii=False, indent=2))
Path(r"C:\Users\i7\AppData\Local\Temp\opencode\ojp32_p2_probe.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
