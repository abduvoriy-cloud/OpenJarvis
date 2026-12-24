# OPENJARVIS — KUNLIK HISOBOT — 2026-12-23

| Maydon | Qiymat |
|---|---|
| Sana | 2026-12-23 (mahalliy vaqt +05:00; hisobot 22:50 da yakuniy release holati bilan yangilandi) |
| Repository | `C:/Users/i7/AppData/Local/OpenJarvis/src` |
| Branch / HEAD | `main` / `debe666` |
| Master blueprint holati | 29 mission: **DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0**; weighted progress **100.00%** |
| Release qarori | **RELEASE ACCEPTED** — `OJ-P13-M02` DONE (egasi yozma ruxsati; FA-12 owner accepted-risk note bilan PASS; 0 open blocker) |

## 1. Bugun yakunlangan master blueprint missionlari

| Mission | Natija | Asosiy natija |
|---|---|---|
| `OJ-P2-M02` | DONE | 91 advertised tool contract matritsasi (61 consequential / 30 read; 59 valid schema); targeted 308 passed, broader 3088 passed / 82 skipped |
| `OJ-P4-M02` | DONE | UIA stale-ID recovery, bounded retry (max 3, clamp 1..5), identity guard; targeted 13 passed, computer 277 passed / 2 skipped |
| `OJ-P6-M02` | DONE | Atomic write, traversal/junction/ADS guard, approval plan-hash binding, failed read-back `not_verified`; targeted 191 passed / 53 skipped |
| `OJ-P7-M02` | DONE | Verification-claim qoidasi, coordinator caveat, research `unknown_citations`, relevance `cited_unretrieved`, trace `evidence`; targeted 19 passed, broad 618 passed |
| `OJ-P8-M02` | DONE (software + tarixiy real-mic) | Tarixiy owner-run: 22 session / 36 wake trial / 104 turn; false-wake proxy 3 = 8.33%; DEGRADED/silent capture/stop-over-reply simulated; 2026-12-23 owner written attestation + post-fix barge diagnostics 3/3 (accepted-risk: post-fix 10+ wake/silent/mic-busy alohida qayta o'lchanmadi) |
| `OJ-P11-M01` | DONE (read-only) | 30 kanal, 27 connector, 6 MCP modul, 20 bundled skill; suite 1948 passed / 6 skipped / 10 deselected; real credential integratsiyalar NOT VERIFIED |
| `OJ-P11-M02` | DONE | Plugin/MCP manifest contract, untrusted default, schema validation, approval/allowlist, crash/timeout isolation; targeted 45 passed, broad 2604 passed / 33 skipped; simulated pilot probe 10/10 |
| `OJ-P5-M02` | DONE | Region crop, OCR confidence, OCR-first fallback, bounded timeout/retry, trace timings; targeted 39 passed, vision regression 136 passed; VLM live QA NOT VERIFIED |
| `OJ-P13-M01` | DONE | A–G final integration: 7/7 PASS, 65/65 check; targeted 141 passed / 1 deselected; warm SSE 5606.6 ms; restart 31.59 s; `/api/ps` `size_vram=0` |
| `OJ-P13-M02` | **DONE — RELEASE ACCEPTED** | Final checklist **20/20 PASS**, gate **6/6 PASS**, 0 open blocker; 22/22 traceability (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); bayroq: barge-in fix + owner accepted-risk; fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0); speech suite **1315 passed / 1 skipped** (rc 0); `BLK-P13M02-01`/`-02`/`-03` resolved |

Barcha evidence yo'llari `docs/master_blueprint_v1.0/evidence/<MISSION_ID>/<timestamp>/` ostida saqlangan.

## 2. Voice barge-in tuzatish va egasi real-mic tasdig'i

### Dastlabki software tuzatishlar (kod + test)

- Reply-level barge oynasi butun streamed javob davomida ochiq; nested batch scope qo'llab-quvvatlanadi; `recent_text` tarixi yuritiladi.
- Barge-in epoch/generation guard: eskirgan STT natijalari tashlab yuboriladi; capture-end spoken snapshot va echo-overlap diagnostikasi qo'shildi.
- Wake detector resetdan keyin zero-frame priming (`DEFAULT_WAKE_PRIME_FRAMES = 16`), `wake_miss` + `wake_peak_score` telemetriyasi.
- Suhbat paytida faqat wake-word eshitilsa cheklangan qayta so'rov (`_MAX_WAKE_REPROMPTS = 2`), so'ng wake standby'ga qaytish.
- Telemetriya allow-list: `barge_transcript_hint`, `barge_transcript_tokens`, `barge_echo_overlap`, `barge_stop_applied`, `wake_peak_score`.
- Threshold/confirm va barge-in STT config o'zgartirilmadi.

### 22:15–22:23 barge-in tuzatish va real-mic tasdig'i

- Real-mic sababi: JARVIS ovozi ustidagi "stop" Whisper'da echo bilan qo'shilib buzilardi ("Starbot" kabi); tez aytilgan stoplar `too_short` (0.18 s) gate'da qolardi; "to'xta" matcherda yo'q edi.
- Tuzatish: `src/openjarvis/speech/_conversation.py`, `_barge_in.py`, `_voice_pipeline.py`, `_assistant_loop.py` — barge STT'ga `"Stop, toxta"` hotword bias; echo orasidagi ichki stop span ajratiladi; `min_speech_seconds` 0.18 -> 0.09 s (2-frame click baribir rad etiladi); "to'xta"/"toxta"/"to'xtang"/"to'xtating"/"Stop, Jarvis"/"stopped" matcherga qo'shildi; barge STT shim hotwords'ni faqat qo'llab-quvvatlaydigan backend'ga uzatadi; testlar `tests/speech/test_conversation.py`, `test_barge_in.py`, `test_voice_pipeline.py`.
- Offline probe (Kokoro + faster-whisper `small.en`, mikrofonsiz): echo ostidagi stop hotword bilan tiklandi.
- Real-mic post-fix sessiya `e8767a1b` (22:18–22:23, `--no-keep-awake`): **3 wake / 3 stop**; 3/3 `barge_status="stop"`, `barge_match_reason="whole"`, `stop_classification="stop"`, `playback_status="interrupted"`, `failures=0`, `keep_awake=false`, `degraded=false`, holat `listening`; config SHA-256 o'zgarmagan.
- Egasi yozma tasdig'i: avvalgi real-mic protokol urinishlari (10+ wake, jim capture, mic-busy/DEGRADED) bundan oldin bajarilgan, faqat barge-in muammosi qolgan edi; barge-in 5 marta sinovdan o'tkazilib, hammasi ishladi; release ruxsat etildi.
- **Halol accepted-risk:** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o'lchanmadi — egasi ular avval bajarilganini yozma qayd etdi (`real_mic_acceptance.json`, `accepted_risk_closeout`).

### Tekshiruv natijalari

| Tekshiruv | Natija |
|---|---|
| Speech suite (yangilangan testlar bilan) | **1315 passed, 1 skipped, 0 failed** (43.41 s pytest / 46.66 s driver; rc 0) |
| Fresh full suite (`pytest tests -n auto`, barge fix'dan keyin) | **0 failed, 15,650 passed, 219 skipped, 0 error** (15,869 total; 864.58 s pytest / 868.44 s driver; rc 0) |
| Former failing 7 nodeid standalone rerun | **7 passed, 0 failed** |
| Final checklist / gate | **20/20 PASS** / **6/6 PASS**; qaror **RELEASE ACCEPTED**; 0 open blocker |

Tarixiy kontekst (release evidence sifatida ishlatilmaydi): 20:07 dagi xdist'siz `pytest tests` runi `15,631 passed / 218 skipped / 40 deselected` ko'rsatgan edi; u fresh full suite (15,650 passed / 219 skipped / 15,869 total) bilan superseded. Avvalgi 15,575 / 15,794 full-suite raqamlari ham superseded.

### Invariantlar va chegaralar

- Live config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 B) o'zgarmagan; live DB'lar o'zgarmagan.
- Agent mikrofonni ochmadi, live wake listener'ni to'xtatmadi/restart qilmadi; egasi yangi kodni yuklash uchun listener'ni o'zi qayta ishga tushirdi (post-state wake PIDs `[9160, 19044]`).
- Model routing invariantlari (4B CPU-only, 2B default-off, 9B explicit-only) o'zgarmagan; `/api/ps` `qwen3.5:4b` `size_vram=0`.
- Dirty working tree saqlangan (718 porcelain: 343 modified, 375 untracked, 0 staged); destructive Git buyruqlari ishlatilmagan.
- Real-mic transcripts/audio saqlanmadi; evidence faqat raqam/enum.

## 3. Yakuniy holat va ochiq ishlar

1. **`OJ-P13-M02` — DONE, RELEASE ACCEPTED:** final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker; `BLK-P13M02-01` (FA-12) owner written accepted-risk + barge fix bilan resolved; `BLK-P13M02-02` (Critical, full suite) va `BLK-P13M02-03` (High, matrix doc sync) resolved; 22-bo'lim traceability 22/22 (13 PASS, 9 PASS_WITH_NOTES, 0 BLOCKED); docs consistency PASS; PDF render/validation PASS; manifest fixed-point `True`.
2. **Halol cheklov (accepted-risk):** post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o'lchanmadi; egasi ular avval bajarilganligini va barge 5/5 ishlaganini yozma tasdiqladi. Boshqa `NOT VERIFIED` bandlar (VLM live QA, credential-based integratsiyalar, Tauri packaged smoke) o'z holida qayd etilgan.
3. Barcha 29 mission DONE; dependency-ready keyingi mission yo'q (Operating Protocol 1-qoidasiga ko'ra mission ID'siz yangi ish boshlanmadi).
4. Blueprint §18 dagi ochiq texnik qarzlar (masalan, TD-07 SSE oqimi, TD-13 approval TTL/replay/audit retention, TD-15 Tauri smoke, TD-18 optional tool availability) kelajakdagi alohida topshiriq/mission qaroriga qoldirilgan.

## 4. Xulosa

Master blueprint v1.0 bo'yicha rejalashtirilgan 29 missionning barchasi DONE; weighted progress **100.00%**, release qarori **RELEASE ACCEPTED** (egasi yozma ruxsati). `OJ-P13-M02` DONE — final checklist 20/20 PASS, gate 6/6 PASS, 0 open blocker. Barge-in root cause tuzatildi va post-fix real-mic diagnostikada 3/3 tasdiqlandi (`stop`/`interrupted`, `failures=0`, `keep_awake=false`); egasi barge 5/5 ishlaganini tasdiqladi. Post-fix 10+ wake / silent-capture / mic-busy-DEGRADED urinishlari alohida qayta o'lchanmadi (owner accepted-risk — halol qayd etilgan). Fresh full suite **0 failed / 15,650 passed / 219 skipped / 0 error** (15,869 total, rc 0); speech suite **1315 passed / 1 skipped**. Live config/DB o'zgarmadi; evidence `docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-161200/`.
