import time, sys, os, json
# isolated warm timing: stage by stage
t0 = time.perf_counter()
def mark(name):
    global t0
    now = time.perf_counter()
    print(f'{name}: {now - t0:.2f}s', flush=True)
    t0 = now
import torch; mark('import torch ' + torch.__version__ + ' cuda=' + str(torch.cuda.is_available()))
import kokoro; mark('import kokoro')
from kokoro import KModel, KPipeline; mark('import KModel/KPipeline')
model = KModel(repo_id='hexgrad/Kokoro-82M').to('cpu').eval(); mark('KModel load')
pipe = KPipeline(lang_code='b', repo_id='hexgrad/Kokoro-82M', model=model); mark('KPipeline b')
n = 0
for r in pipe('.', voice='bm_george', speed=1.0): n += 1
mark(f'first synth (results={n})')
n = 0
for r in pipe('Hello. Jarvis is ready. Say Hey Jarvis when you need me.', voice='bm_george', speed=1.0): n += 1
mark(f'greeting synth (results={n})')
from openjarvis.speech.kokoro_tts import KokoroTTSBackend
b = KokoroTTSBackend()
t = time.perf_counter(); ok = b.warm('bm_george'); print('backend warm second instance:', ok, f'{time.perf_counter()-t:.2f}s')
t = time.perf_counter(); res = b.synthesize('Hello there.', voice_id='bm_george'); print('backend synth:', res.duration_seconds, f'{time.perf_counter()-t:.2f}s')
