import json, time, io, wave, math, struct, urllib.request
from pathlib import Path

out = {}
def timed(name, fn):
    t = time.perf_counter()
    try:
        val = fn()
        out[name] = {"ok": True, "ms": round((time.perf_counter()-t)*1000, 1)}
        return val
    except Exception as e:
        out[name] = {"ok": False, "ms": round((time.perf_counter()-t)*1000, 1), "error": type(e).__name__ + ": " + str(e)[:200]}
        return None

def wake():
    from openjarvis.speech._openwakeword import OpenWakeWordDetector
    d = OpenWakeWordDetector(threshold=0.4)
    d.prepare()
    return d
det = timed("wake_prepare", wake)

# 1s 16 kHz mono 16-bit sine WAV
buf = io.BytesIO()
with wave.open(buf, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b"".join(struct.pack("<h", int(1200*math.sin(2*math.pi*220*i/16000))) for i in range(16000)))
wav = buf.getvalue()

def stt():
    from openjarvis.speech.faster_whisper import FasterWhisperBackend
    b = FasterWhisperBackend(model_size="small", device="cpu", compute_type="int8", beam_size=5, hotwords="Jarvis", vad_filter=True)
    ok = b.health()
    out["stt_health_ms"] = None
    t = time.perf_counter()
    res = b.transcribe(wav, format="wav", language="uz")
    out["stt_transcribe_1s_ms"] = round((time.perf_counter()-t)*1000, 1)
    out["stt_transcribe_chars"] = len(res.text or "")
    return b
timed("stt_model_load", stt)

def llm():
    body = json.dumps({"model": "qwen3.5:2b", "prompt": "Reply with one token.", "stream": False, "options": {"num_predict": 1, "temperature": 0}}).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        d = json.loads(resp.read().decode())
    out["llm_response_has_text"] = bool(d.get("response"))
timed("llm_one_token_warm", llm)

def tts():
    t0 = time.perf_counter()
    from openjarvis.speech.kokoro_tts import KokoroTTSBackend
    out["tts_import_ms"] = round((time.perf_counter()-t0)*1000, 1)
    b = KokoroTTSBackend()
    ok = b.warm("bm_george")
    out["tts_warm_ms"] = round((time.perf_counter()-t0)*1000, 1)
    t = time.perf_counter()
    r = b.synthesize("Salom, men Jarvis.", voice_id="bm_george")
    out["tts_synth_after_warm_ms"] = round((time.perf_counter()-t)*1000, 1)
    out["tts_audio_bytes"] = len(r.audio)
    return b
timed("tts_cold_import_plus_warm", tts)

dest = Path(r"C:\Users\i7\AppData\Local\Temp\opencode\ojp31_voice_measure.json")
dest.write_text(json.dumps(out, indent=2), encoding="utf-8")
print(json.dumps(out, indent=2))
