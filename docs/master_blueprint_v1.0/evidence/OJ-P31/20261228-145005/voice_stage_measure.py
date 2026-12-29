import json, time, io, wave, math, struct, urllib.request, sys
stage = sys.argv[1]
out = {"stage": stage}
def t(): return time.perf_counter()
def ms(a, b): return round((b-a)*1000, 1)

if stage == "wake":
    a=t()
    from openjarvis.speech._openwakeword import OpenWakeWordDetector
    out["import_ms"]=ms(a,t()); a=t()
    d=OpenWakeWordDetector(threshold=0.4); d.load(); out["load_ms"]=ms(a,t()); out["ok"]=True
elif stage == "stt":
    buf=io.BytesIO()
    with wave.open(buf,"wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(1200*math.sin(2*math.pi*220*i/16000))) for i in range(16000)))
    wav=buf.getvalue(); a=t()
    from openjarvis.speech.faster_whisper import FasterWhisperBackend
    out["import_ms"]=ms(a,t()); a=t()
    b=FasterWhisperBackend(model_size="small", device="cpu", compute_type="int8", beam_size=5, hotwords="Jarvis", vad_filter=True)
    b.health(); out["health_load_ms"]=ms(a,t()); a=t()
    r=b.transcribe(wav, format="wav", language="uz"); out["transcribe_1s_sine_ms"]=ms(a,t()); out["chars"]=len(r.text or ""); out["ok"]=True
elif stage == "llm":
    a=t()
    body=json.dumps({"model":"qwen3.5:2b","prompt":"Reply with one token.","stream":False,"options":{"num_predict":1,"temperature":0}}).encode()
    req=urllib.request.Request("http://127.0.0.1:11434/api/generate",data=body,headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=90) as resp: d=json.loads(resp.read().decode())
    out["one_token_generate_ms"]=ms(a,t()); out["ok"]=True
elif stage == "tts":
    a=t()
    from openjarvis.speech.kokoro_tts import KokoroTTSBackend
    out["import_ms"]=ms(a,t()); a=t()
    b=KokoroTTSBackend(); b.warm("bm_george"); out["warm_ms"]=ms(a,t()); a=t()
    r=b.synthesize("Salom, men Jarvis.", voice_id="bm_george"); out["synth_ms"]=ms(a,t()); out["audio_bytes"]=len(r.audio); out["ok"]=True
print("OJP31_JSON " + json.dumps(out))
