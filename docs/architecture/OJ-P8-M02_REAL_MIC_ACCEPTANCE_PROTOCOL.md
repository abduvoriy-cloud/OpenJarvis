# OJ-P8-M02 — Real-microphone acceptance, wake tuning & barge-in protocol

- **Mission:** OJ-P8-M02 (Phase 8)
- **Prepared:** 2026-12-23
- **Status:** protocol prepared; software half verified with simulated hardware
  (fake mic/listener). **Yangi 10+ real-mic urinishlari NOT VERIFIED** — ular
  faqat egasi ishtirokida, quyidagi qoidalar bo‘yicha o‘tkaziladi.
- **Owner:** foydalanuvchi (real mikrofon va karnay egasi).

Bu hujjat `docs/architecture/MISSION_18_PHYSICAL_ACCEPTANCE_PROTOCOL.md`
qoidalarini meros qilib oladi va OJ-P8-M02 acceptance mezonlarini bitta
takrorlanadigan protokolga bog‘laydi. U qurilmani ochmaydi, mikrofonni
egallamaydi va hech qanday config/threshold/model/device qiymatini
o‘zgartirmaydi.

## 1. Tarixiy diagnostika va yangi urinishlar farqi

- **Tarixiy (historical) raqamlar** — `C:\Users\i7\.openjarvis\run\
  voice-diagnostics.jsonl` fayling oxirgi 2026-12-23 holatiga ko‘ra o‘qilgan
  yozuvlar (22 session, 2026-12-17 → 2026-12-23). Ular oldingi sessiyalarning
  daqiqali kuzatuvidir; ushbu mission acceptanceri hisoblanmaydi va threshold
  qarori uchun yagona asos emas.
- **Yangi (owner-run) urinishlar** — ushbu protokol bo‘yicha 2026-12-23 va
  keyin bajarilgan kamida 10 ta real-mic urinish. Ular alohida sessiya
  timestamp’i bilan qayd etiladi va bridge’da tarixiy sonlar bilan
  aralashtirilmaydi.

`_wake_acceptance` moduli faylni faqat o‘qish (read-only) rejimida yuklaydi;
u audio, matn, prompt yoki javob yozmaydi va qaytarmaydi.

## 2. O‘zgarmas qoidalar (invariantlar)

1. **Config, threshold, model, device o‘zgartirilmaydi.** Shipped wake
   threshold `0.5`, confirmation `"Yes?"`, STT backend/model (`faster-whisper`,
   `small.en`, CPU), TTS voice `bm_george`, wake model `hey_jarvis` va audio
   qurilmalari acceptance paytida tegilmaydi. Config snapshot SHA-256
   (`C:\Users\i7\.openjarvis\config.toml`) oldin/keyin bir xil bo‘lishi kerak.
2. **`--no-keep-awake` saqlanadi.** Wake assist faqat
   `jarvis wake assist --no-keep-awake` bilan ishlaydi; `keep_awake=false`
   bo‘lishi shart (`wake-session.json` va `jarvis wake status --json` da).
3. **Bitta listener.** Urinishdan oldin boshqa `jarvis wake assist` /
   voice loop / `jarvis serve` jarayonlarini **egasi o‘zi** to‘xtatadi;
   agent oqimni to‘xtatmaydi va mikrofonni egallamaydi.
4. **Faqat raqamlar va enumeratsiyalar.** Transcript, audio, prompt, javob
   matni, shaxsiy fayl yo‘li tracked evidence’ga yozilmaydi. Yoziladigan
   maydonlar: timestamp, score (float), ms (float), count, boolean va
   enumeratsiya (`speech_detected`, `empty_reason`, `capture_reason`,
   `stop_classification`, `playback_status`, `stt_status`, `llm_status`,
   `tts_status`, `error_stage`, `runtime_state`).
5. **Bir vaqtda bitta listener.** Ikkinchi `wake assist` `WakeSessionExists`
   bilan rad etiladi; bu acceptance natijasi emas, oldingi sessiya hali
   yopilmaganini bildiradi.
6. **Xatolikda to‘xtash.** Mic busy, permission denied, timeout yoki kutilmagan
   xato — o‘zgartirish bilan “tuzatilmaydi”; `error_stage` /
   `runtime_state=DEGRADED` qayd etiladi va egasi qaroriga qoldiriladi.

## 3. Mission acceptance mezonlari va software qamrovi

| Mezon | Software qamrovi (simulated, test bilan) | Real-mic nima bilan tasdiqlanadi |
|---|---|---|
| ≥10 real-mic urinish | — | §5 jadval, har biri timestamp bilan |
| False wake foizi hujjatlashtiriladi | `_wake_acceptance.summarize_wake_diagnostics` proxy hisoblaydi | §5/§6 formulalar, `speech_detected=false` + `empty_reason="capture"` |
| Stop/barge-in ishonchli | `StoppingTts` + `interrupt_source="stop"` → `stop_commands=1`, `stop_classification="stop"`, `failures=0` | Real gapirib “stop” aytish (ovoz ustida) |
| Mic unavailable `DEGRADED` | `ListenerUnavailable` → `failed`+`degraded`, `failures=0`, `probe_wake=DEGRADED`, `wake status` `Degraded:` | Busy/held mic urinishi yoki jim capture |
| `failures=0` barqaror | Loop testlari va `session_end.failures` | Har yangi sessiya `session_end.failures == 0` |
| `keep_awake=false` | `keep_system_awake(False)` → `"disabled"`, hech qanday request yo‘q | `wake-session.json` / `wake status --json` |

Software implementatsiya (2026-12-23):

- `speech/_wake_runtime.py`: `degraded` persisted flag; `degraded` event →
  `state="degraded"`, `runtime_state="DEGRADED"`, mic closed; `ready` /
  `listening_ready` flag’ni tozalaydi; `stopped`/`finish()` flag’ni saqlaydi.
- `speech/_assistant_loop.py`: `ListenerUnavailable` (`prepare()` yoki
  `listen_until_detection()`) → `failed` yonida `degraded` emit, `failures`
  o‘zgarmaydi.
- `observability/status_registry.py::probe_wake`: persisted `degraded` (yoki
  `runtime_state/state=DEGRADED`) pid liveness’dan oldin `DEGRADED` qaytaradi;
  sabab `last_error`dan sanitizatsiya qilinadi (≤120 belgi).
- `cli/wake_cmd.py`: `wake status --json` `degraded` / `degraded_reason`;
  matnda `Degraded:` qatori.
- `speech/_wake_acceptance.py`: privacy-safe `load_wake_diagnostics`,
  `threshold_sensitivity`, `summarize_wake_diagnostics`.
- `tests/speech/test_wake_live.py`: yuqoridagi barcha chekkalar fake
  qurilmalar bilan; real mikrofon ochilmaydi.

## 4. Egasi uchun ishga tushirish (owner-operated run)

Preconditions (egasi):

1. Boshqa wake/voice/server jarayonlari to‘xtatilgan; `jarvis wake status`
   `disabled` yoki `standby` ko‘rsatadi.
2. Config SHA-256 snapshot olingan (o‘zgartirish yo‘q).
3. `jarvis wake assist --no-keep-awake` ishga tushirilgan (mikrofon faqat shu
   jarayonda ochiladi); ekranda wake standby (`STANDBY`) ko‘rinadi.
4. Shaxsiy (private) papkada audio/log saqlanmaydi; faqat quyidagi raqamli
   jadval to‘ldiriladi.

Urinish ketma-ketligi (kamida 10 wake urinishi):

1. **Wake urinishlari (≥10):** tinch muhitda “Hey Jarvis” / “Jarvis” ayting
   (kamida 2 tasi ataylab baland/tez yoki xil parda bilan). Har biri uchun
   `wake_score`, `wake_to_confirm_ms`, `wake_to_capture_ms`, keyingi capture
   natijasi (`speech_detected`, `empty_reason`, `capture_reason`) yoziladi.
2. **Jim capture / false-wake proxy:** 1-2 marta wake’dan keyin gapirmang.
   Natija `speech_detected=false`, `empty_reason="capture"`,
   `capture_reason="startup-timeout"` bo‘lishi kutiladi; bu proxy false wake
   sifatida hisoblanadi (inson jim turgani ham bo‘lishi mumkin — shuning uchun
   “proxy”).
3. **Stop/barge-in:** JARVIS javob aytayotganda “stop” deb ayting (yoki
   “to‘xta”/stop ro‘yxatidagi ibora). Natija: playback interrupted,
   `stop_classification="stop"`, sessiya yopiladi (`jarvis wake status`
   `disabled`/`stopped`), `failures=0`.
4. **Mic busy:** egasi mikrofondan foydalanadigan boshqa ilovani ochib
   (masalan, yaqinlashib turgan sessiya davomida) wake flight’ni qayta ishga
   tushirsin yoki capture paytida mikrofonni band qilsin. Kutilgan: listener
   clean tarzda `DEGRADED` holatiga o‘tadi (`failed`+`degraded`),
   `failures=0`, `jarvis wake status` `Degraded:` ko‘rsatadi. Hech qanday
   config/threshold tuzatilmaydi.

Qayd etish: `jarvis wake status --json` (`keep_awake`, `runtime_state`,
`degraded`, `state`) va sessiya oxirida `voice-diagnostics.jsonl` dan
`session_end` yozuvi (faqat raqamlar).

## 5. Acceptance jadvali (timestamped, tracked evidence uchun)

| Trial | Timestamp (UTC) | Wake score | Threshold (o‘zgarmagan 0.5) | wake→confirm ms | wake→capture ms | Speech detected | Empty reason | Capture reason | Task outcome (enumerated) |
|---:|---|---:|---:|---:|---:|---|---|---|---|
| 1 | (owner) | | 0.5 | | | true/false | | | answered / stop / exit / empty / error |
| … | | | | | | | | | |
| 10 | | | | | | | | | |

Jadval faqat raqam va tokenlarni saqlaydi; transcript/audio/private path
yozilmaydi.

## 6. False-wake va threshold/confirm siyosati

**False-wake proxy formulasi** (`_wake_acceptance.FALSE_WAKE_DEFINITION`):

```
false_wake_proxy = count(turn: speech_detected is False and empty_reason == "capture")
rate_of_wake_trials = false_wake_proxy / wake_trials
rate_of_turns       = false_wake_proxy / turns_total
```

Bu proxy ekani halol qayd etiladi: u qo‘ng‘iroq paytida odam jim turganini
haqiqiy false trigger’dan ajrata olmaydi; shuning uchun u “proxy” deb
nomlanadi va foiz shu nom ostida hisoblanadi.

**Tuning qarori (2026-12-23):**

- Shipped default **`0.5`** va confirmation **`"Yes?"`** o‘zgartirilmaydi.
- Tarixiy 36 wake score bo‘yicha sezgirlik (yangi threshold taklifi emas,
  faqat xarakteristika):

  | Threshold | Observed wakes | Would miss | Would miss % |
  |---:|---:|---:|---:|
  | 0.50 | 36 | 0 | 0.00% |
  | 0.55 | 36 | 4 | 11.11% |
  | 0.60 | 36 | 6 | 16.67% |
  | 0.65 | 36 | 8 | 22.22% |
  | 0.70 | 36 | 12 | 33.33% |

  Threshold’ni ko‘tarish tarixiy ma’lumotda foydali wake’larning 11–33% ini
  yo‘qotadi; shu sababli default 0.5 saqlanadi.
- Har bir sessiya uchun `--threshold` **explicit per-session override** bo‘lib
  qoladi (persist qilinmaydi, config yozilmaydi). Owner-run paytida override
  ishlatilsa, u jadvalda alohida ustunda qayd etiladi va yakunda default
  `0.5`ga qaytariladi.
- Confirmation (`"Yes?"`) o‘zgartirilmaydi: u wake→capture oralig‘ini
  (`wake_to_confirm_ms`, `wake_to_capture_ms`) o‘lchash va foydalanuvchiga
  “eshityapman” signalini berish uchun saqlanadi.

## 7. Natijalarni hisoblash (privacy-safe)

`voice-diagnostics.jsonl` dan faqat raqamli/enumeratsiya maydonlari bilan:

```python
from pathlib import Path
from openjarvis.speech._wake_acceptance import (
    load_wake_diagnostics,
    summarize_wake_diagnostics,
)

records, malformed = load_wake_diagnostics(
    Path(r"C:\Users\i7\.openjarvis\run\voice-diagnostics.jsonl")
)
summary = summarize_wake_diagnostics(records)
# summary: wake_trials, wake_scores, false_wake_proxy,
# threshold_sensitivity, turns (enum counts), session_end, wake_confirm
```

Modul `session_id`larni faqat son sifatida qaytaradi; transcript, reply,
prompt yoki audio maydonlari o‘qilmaydi. `malformed` — buzilgan JSONL
qatorlari soni (yozuvlar tashlab ketiladi).

Tarixiy baseline (2026-12-23 gacha, yangi acceptance emas):
22 session, 36 wake trial (score min 0.522 / median 0.765 / max 0.996,
0 tasi < 0.5), 104 turn, proxy false-wake 3 (8.33% wake trial, 2.88% turn),
`wake_confirm` n=30 (confirm median 3258 ms, capture median 3258 ms),
`stop_classification`: none 90 / stop 6 / exit 8, `session_end`: 15 yozuv,
2 tasida failures>0 (jami 5). Bu raqamlar faqat kontekst; ular yangi 10+
trial jadvalini almashtirmaydi.

## 8. Rollback / recovery

- Threshold/confirm uchun hech qanday persisted o‘zgarish yo‘q; rollback
  talab qilinmaydi. Agar kelajakda config’da o‘zgartirish qilingan bo‘lsa,
  backup nusxadan qaytariladi (bu protokol doirasida emas).
- Listener `DEGRADED` bo‘lsa: sabab `jarvis wake status` / `wake-session.json`
  `last_error` ichida ko‘rinadi; mikrofonni bo‘shatib, `jarvis wake assist
  --no-keep-awake` egasi tomonidan qayta ishga tushiriladi.
- Simulyatsiya qilingan verified loop (`tests/speech`, `test_wake_live.py`)
  saqlanadi va real-mic run muvaffaqiyatsiz bo‘lsa ham regressiya asosi
  bo‘lib qoladi.

## 9. Hozirgi holat (halol qayd)

- Software: DEGRADED mapping, silent capture hisobi, stop-over-reply, keep-awake
  opt-in, privacy-safe aggregation — testlar bilan PASS (fake chekkalar).
- Owner-run **10+ real-mic urinishlari: NOT VERIFIED** (egasi ishtiroki talab
  qilinadi; agent mikrofonni ochmaydi/to‘xtatmaydi).
- `keep_awake=false` invariant: live listener snapshot’da tasdiqlangan (eski
  sessiya), yangi owner-run paytida qayta tekshiriladi.
