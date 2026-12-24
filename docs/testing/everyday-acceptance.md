# Everyday acceptance test

This page has two parts: an automated test that runs in CI, and a short manual
checklist for the one thing a machine cannot prove on its own — a human voice.

## Automated

`tests/integration/test_everyday_acceptance.py` walks a realistic day through
the real `ToolExecutor`:

- remember a preference (`user_profile_manage`);
- save a note (`file_write`) and edit it (`apply_patch`);
- set a reminder (`reminder_create`);
- queue and record an approval decision (`queue_action`, `record_decision`);
- add a knowledge entity and relation (`kg_add_entity`, `kg_add_relation`);
- do arithmetic (`calculator`).

It asserts the contract a user cares about:

| Expectation | Asserted |
| --- | --- |
| Every user-visible write is provably verified | `VERIFIED` with a receipt |
| A read-only / self-reported action never claims success | `NOT_VERIFIED` |
| A write changed afterwards is caught | `VERIFICATION_FAILED` |
| One tool's receipt cannot be replayed as another's | `NOT_VERIFIED` |
| A confirmed `git commit` is verified | `VERIFIED` |

Run it with:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/integration/test_everyday_acceptance.py -q
```

## Manual (voice)

The microphone, wake detector, transcription, synthesis and playback are each
verified on real audio. The full spoken turn needs a person:

1. Start the assistant listening:

   ```powershell
   .\.venv\Scripts\python.exe -X utf8 -m openjarvis.cli wake assist
   ```

2. Say **“Hey Jarvis”**. You should see a wake line with a score.
3. Ask a short question, e.g. **“What time is it?”** or **“Set a reminder to
   stretch in 5 minutes.”**
4. Confirm you hear a spoken reply and that the reply is relevant.

Expected: wake fires, your words are transcribed, an answer is spoken back. If
the wake line appears but the question is missed, the microphone is the place to
look — try the AirPods input device (index 2) instead of the built-in array.

What this proves that the automated test cannot: that *this person’s* voice, in
*this room*, is captured and recognised. Until someone runs it, the live turn is
reported as **not verified**, never as working.
