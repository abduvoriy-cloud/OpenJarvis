# OJ-P19-M01 - Owner runbook: real microphone busy/unavailable acceptance

- **Mission:** `OJ-P19-M01` (closes the last owner-dependent band deferred by `OJ-P17-M01`)
- **Owner:** foydalanuvchi (mikrofon egasi). Agent mikrofonni ochmaydi, listener'ni
  boshlamaydi/to'xtatmaydi.
- **Baseline:** `mic_baseline.json` (shu papkada) - 724 diagnostics yozuvi,
  25 wake trial, 8 false-wake proxy, 6 sessiya, `failures_total=0`,
  `state=disabled`, `microphone_owned=false`.

## Nega "boshqa ilova mikrofonni ushlab turishi" yetarli emas

Jarvis stream'ni Windows'ning **shared** (WASAPI shared) rejimida ochadi. Shared
rejimda boshqa dastur yozib turishi odatda bloklamaydi. Shuning uchun haqiqiy
`busy/unavailable` yo'lini quyidagi uchta usuldan biri bilan keltirib chiqarish
kerak:

| Usul | Qanday | Qaysi kod yo'li |
|---|---|---|
| **A. Qurilma unavailable** (eng oson, admin kerak emas) | USB mikrofon/karnaychni chiqarib olish yoki Windows Sozlamalar > Tizim > Ovoz > Kirish qurilmasini o'chirish | `REASON_UNAVAILABLE` |
| **B. Exclusive hold** | Ovoz sozlamalari > Yozib olish > Qurilma > Xususiyatlar > Qo'shimcha > "Allow applications to take exclusive control" yoqish, so'ng exclusive rejimda yozadigan dastur (masalan Audacity WASAPI exclusive) | `REASON_HELD` / PortAudio "busy" |
| **C. Privacy block** | Windows Sozlamalar > Maxfiylik > Mikrofon > ilova ruxsatini o'chirish | `REASON_UNAVAILABLE` |

## Test A - startup'da unavailable (asosiy, tavsiya etiladi)

1. `jarvis wake status` -> `state=disabled`, `microphone_owned=false`.
2. **Mikrofonni o'chiring/chiqarib oling** (A yoki C usuli).
3. Boshqa terminalda: `jarvis wake assist --no-keep-awake`
   Kutilgan: listener `failed` + `degraded` bilan yopiladi, `failures` oshmaydi,
   jarayon osilib qolmaydi (clean exit yoki aniq xato xabari).
4. `jarvis wake status --json`
   Kutilgan: `degraded: true`, `runtime_state: "DEGRADED"`, `degraded_reason`
   bo'sh emas, `microphone_owned: false`.
5. **Mikrofonni qayta yoqing.** `jarvis wake assist --no-keep-awake` ni qayta
   ishga tushiring -> `STANDBY`, `runtime_state: "STANDBY"`/`"LISTENING"`,
   `degraded: false`. Bu tiklanishni isbotlaydi.
6. `Ctrl+C` bilan chiqing.

## Test B - sessiya o'rtasida unavailable (ixtiyoriy, kuchliroq)

1. `jarvis wake assist --no-keep-awake` -> `STANDBY` kutish.
2. Sessiya davomida mikrofonni o'chiring/chiqarib oling.
3. Kutilgan: `failed` + `degraded`, mikrofon yopiladi (`microphone: "closed"`),
   `failures=0`, `wake status` -> `Degraded:`.
4. Mikrofonni qayta yoqing; `jarvis wake resume` yoki qayta ishga tushirish.

## Test C - 10 real wake urinishi (OJ-P8-M02 protokoli, ixtiyoriy)

Protokol: `docs/architecture/OJ-P8-M02_REAL_MIC_ACCEPTANCE_PROTOCOL.md`.
Har urinishda faqat raqamlar yoziladi (transcript/audio emas).

## Qayd etiladigan natijalar

- `jarvis wake status --json` (har qadamdan keyin).
- `~/.openjarvis/run/voice-diagnostics.jsonl` (read-only; agent faqat
  raqamlar/enumeratsiyalarni jamlaydi).
- `~/.openjarvis/run/wake-session.json` (faqat sonlar/enumeratsiyalar).

## Yig'ish (owner tugatgandan keyin, agent bajaradi)

```
python <temp>\oj-p19-probes\collect_mic_acceptance.py collect <bu papka>
```

Natija: `mic_acceptance.json` - delta statistikasi, `wake_status`,
`config_sha_unchanged`, `microphone_opened_by_agent=false`.

## Pass mezonlari

| Mezon | Kutilgan |
|---|---|
| Listener unavailable'ni to'g'ri klassifikatsiya qiladi | `failed` + `degraded`, mic closed |
| `failures` hisoblagichi | `0` (busy/unavailable - xato emas, holat) |
| `wake status` | `degraded: true`, `runtime_state: "DEGRADED"`, `degraded_reason` mavjud |
| Config o'zgarmagan | `config_sha256` baseline bilan bir xil |
| Tiklanish | qayta ishga tushirilganda `degraded: false`, `STANDBY` |
| Wake listener boshqa jarayon tomonidan to'xtatilmagan | agent tomonidan 0 aralashuv |
