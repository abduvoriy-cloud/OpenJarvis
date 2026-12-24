# Mission 18 — Open-Decision Measurement Matrix (OD-01 to OD-41)

- **Date:** 2026-12-18
- **Scope:** Mapping of every Mission 17 open decision to its measurement
  requirement, the Mission 18 read-only baseline evidence that touches it, and
  the remaining unmeasured/unapproved work.
- **Status:** **INSPECTION/BASELINE ONLY — NO OPEN DECISION MEASURED, CLOSED OR
  APPROVED. IMPLEMENTATION AUTHORIZATION REMAINS NOT GRANTED.**
- Source of the open decisions: `MISSION_17_OPEN_DECISIONS.md` and
  `FINAL_ARCHITECTURE_DECISION_REGISTER.md`. Mission 17 facts remain: 16
  user-approved policies out of 44 rows (A3, A5, B6, C5, C7, D4, D5, D6, D8,
  E1, E2, E3, E4, E5, F3, F4); 28 rows not approved; technical readiness NOT
  ESTABLISHED; measurements INCOMPLETE; physical acceptance NOT VERIFIED;
  GATE 0–5 NOT PASSED; `[compression]` OPEN; Mission 9c docs ABSENT; voice loop
  YELLOW — NOT READY; P0 not closed.

## 1. Matrix legend and Mission 18 result

Evidence classes:

- **M-readonly** — directly measured read-only on this host in Mission 18
  (OS/hardware/process/Ollama API GET, read-only state counts, Git status).
- **I** — source/test/document/production-data inspection, not runtime
  measurement.
- **H** — historical evidence (Mission 9a/three-model/source docstrings/
  pre-existing diagnostics); not current.
- **P** — user-operated protocol prepared in
  `MISSION_18_PHYSICAL_ACCEPTANCE_PROTOCOL.md`; not executed.
- **U** — unmeasured / unavailable / blocked by the read-only and
  no-physical-test boundary.

Mission 18 does **not** change any Mission 17 measurement status. It adds
idle-host capacity and installed-model inventory (M-readonly), implementation/
data/telemetry inspection (I), and physical protocols (P). Live inference,
model residency changes, fake-tool fault injection, STT/TTS synthesis and
microphone/speaker runs were not performed, so all measurement-required rows
remain unmeasured.

Counts from the Mission 17 requirement column: **19 explicit measurement-
required rows** (OD-07, 08, 09, 11, 12, 16, 19, 20, 21, 22, 27, 29, 30, 31, 33,
34, 35, 36, 37); **4 partial-measurement rows** (OD-03, 13, 25, 39); **18
structural/policy rows** with no numeric measurement requirement (OD-01, 02,
04, 05, 06, 10, 14, 15, 17, 18, 23, 24, 26, 28, 32, 38, 40, 41). None is
measurement-verified.

## 2. Full matrix

| ID | Open-decision area | M17 measurement requirement | Mission 18 evidence and coverage | Matrix status / remaining action |
|---|---|---|---|---|
| **OD-01** | Cancellation terminal vocabulary (A1/A2) | NO (schema consistency only) | I: Mission 17 register; no `TURN_CANCELLED` implementation or schema freeze located. | Not measured; owner/schema decision pending; implementation not authorized. |
| **OD-02** | Exact terminal/envelope schema and privacy classes | NO (structural tests later) | I: no schema freeze located; voice telemetry allowlist inspected only (OD-23), not this schema. | Not measured; owner decision pending; not authorized. |
| **OD-03** | Partial STT and token-stream events | PARTIAL (latency UX may need measurement) | I: `TurnTiming`/telemetry stage fields inspected; no partial STT/token-stream event schema located; no streaming UX run. | Partial; still unmeasured and unapproved. |
| **OD-04** | `SessionStore` migration/rollback and supplied-session rules (A6 open; A3/A5 policies approved only) | NO (temp-store migration tests) | I: no migration/dry-run/rollback run; A3/A5 implementation not authorized. No migration test executed in Mission 18. | Structural; pending owner A6 decision and separate authorization. |
| **OD-05** | Legacy `EventBus` mirror identity/allowlist/dedup | NO (fake-mirror tests later) | I: no mirror implementation or allowlist audit completed in Mission 18. | Pending inspection/owner decision; not authorized. |
| **OD-06** | Context Broker vs Memory/Session/TurnRunner ownership (D1) | NO (D2 budget measurement separate) | I: Mission 17 register only; no ownership freeze or competing-builder audit completed in Mission 18. | Structural; owner sign-off pending. |
| **OD-07** | Safe default inference concurrency on RTX 2050/16 GB host (C1) | **YES:** two-turn concurrency under admission limit 1 vs 2; tail latency and reload counts | M-readonly: idle host only (CPU sample avg 27.9%, 4.36/15.71 GB free RAM, RTX 2050 4096 MiB with 0 MiB used, no resident model). No two-turn experiment, no model load. | **U — unmeasured.** Do not claim limit 1 or 2 safe; default remains 1; requires separately permitted model-run window. |
| **OD-08** | Residency Governor residency, warm set, admission permits, health probes (C2/C4/C8; F3 policy approved only) | **YES:** RAM/VRAM headroom, swap cost, queue thresholds with STT+TTS resident | M-readonly: idle GPU/RAM snapshot only; no STT/TTS/LLM resident. I: `engine/offload.py` profile read (2B=25, 4B=0, 9B=20); no Governor implementation located/authorized. | **U** for swap/headroom/queue; idle snapshot is not valid resident headroom evidence; no implementation. |
| **OD-09** | Tokenizer and context-budget allocation (D2) | **YES:** model tokenizer availability and context-budget measurements | I: `IntelligenceConfig` and memory context settings inspected (active shell defaults `max_tokens=1024`, context `top_k=5`/`max_tokens=2048`); no tokenizer load or budget run. | **U — unmeasured.** No allocation value frozen; needs model/tokenizer measurement permission. |
| **OD-10** | Whether `[compression]` is wired or retired | NO (functional/config decision; later measurement possible) | I: config defaults `enabled=True`, `threshold=0.5`, `strategy=session_consolidation`; user file unset; feature remains OPEN/unwired per M17; no wiring change made. | OPEN; product/config decision pending; not implemented. |
| **OD-11** | Episodic memory as `Fact(kind=event)` vs dedicated table (D3) | **YES if query-need measurement is used** | M-readonly/I: production facts = 58 records (57 `fact`, 1 `event`), all active, 0 documents in `memory.db`; no time-range query benchmark. | Query-need **U**; schema decision pending; no migration. |
| **OD-12** | Local vector embeddings acceptable/available alongside LLM/STT/TTS | **YES:** RAM/CPU/latency cost with models/voice resident | M-readonly: idle host snapshot; no embedding dependency measured or installed; 0 memory documents; no benchmark. | **U — unmeasured**; no embedding approval/install; separate proposal required. |
| **OD-13** | Memory extraction/promotion trigger, approval UX, dedup/revocation (D4 policy approved only) | PARTIAL (extraction contention/timing if batching chosen) | I: `memory/service.py` uses a background worker thread; production fact file has 58 active records, 57 `auto`-source and all 58 `auto`-trust (existing data, no text printed). No approval/promotion schema located or verified; no D4 implementation authorized. | Partial inspection only; approval UX/schema still open; **do not auto-promote**; reconcile existing auto facts only in a later authorized audit, never by silent deletion. |
| **OD-14** | `ActionRecord` retention/pruning and storage placement (E1 policy approved only) | NO (retention choice; storage sizing later) | I: `core/history.py` has `operation_receipts` with `prune`/integrity methods; production `history.db` has 2 rows under `~/.openjarvis` and 7 under active XDG home. No write-ahead ActionRecord schema located. | Retention decision pending; no ActionRecord implementation/pruning done. |
| **OD-15** | Idempotency ledger schema, lifecycle and retention (E2 policy approved only) | NO (retention choice; crash tests later) | I: no persistent idempotency ledger / target-level lock implementation located in inspected paths; `history.db` operation receipts are not that ledger. | Retention/schema pending; no ledger implementation; crash tests not run. |
| **OD-16** | External-provider idempotency capability/evidence mapping (E3 policy approved only) | **YES** for provider capability/evidence runs when available | No external calls made; provider capability inventory not executed in Mission 18. | **U — unmeasured**; provider mechanics/UX open; no external call authorized. |
| **OD-17** | Shell allowlist contents and classifier implementation (E4 policy approved only) | NO (security test suite later) | I: no allowlist/classifier implementation or security review completed in Mission 18. | Pending security review/owner sign-off; not authorized. |
| **OD-18** | Action approval interface, exact action/target/argument binding and TTL (E5 policy approved only) | NO (integration/security tests later) | I: `security/confirmation.py`, confirmation tests and `tools/approval_store.py` (`pending_actions`) exist; no exact-action/target/argument binding or TTL verification run in Mission 18. | Integration/TTL still open; no confirmation-broker change/implementation authorized. |
| **OD-19** | Supervisor retry limits and failure-class budgets (F1/F2/F4/F5–F7) | **YES:** fault-injection trial for retry budgets and device reopen timings | No fault-injection trial run; no defaults changed. | **U — unmeasured**; no retry budget frozen; not authorized. |
| **OD-20** | Recovery timeouts and grace/drain values (B5/F6/F7) | **YES:** fake-component shutdown/recovery timing trials | No shutdown/recovery timing trial run; existing constants not validated in Mission 18. | **U — unmeasured**; no timeout/grace frozen; not authorized. |
| **OD-21** | Shutdown ordering and completeness/survivor reporting (F6) | **YES:** shutdown/drain timing and survivor measurement with fake components | No fake-component shutdown run; no ordering implementation located/authorized. | **U — unmeasured**; owner sign-off pending. |
| **OD-22** | Orphan execution representation/accounting and hard timeout (B4 not approved; B6 policy approved only) | **YES:** fake blocking backend outlives cancel; permit charging, hard-timeout release, orphan lifetime/snapshot size | No fake blocking backend run; no orphan accounting/watchdog implementation located in inspected source. | **U — unmeasured**; B4 not user-approved; no timeout/retention value; not authorized. |
| **OD-23** | Privacy-safe telemetry schema and snapshot field list | NO (schema/test work; inventory existing telemetry) | I: `speech/_voice_telemetry.py` `SAFE_FIELDS` and 45 pre-existing diagnostics events inspected; fields are numeric/enumerated (wake score, capture/STT/TTS/playback stages, statuses, IDs); no transcript/prompt/reply/audio field present. Existing data is historical, not Mission 18 output. | Inventory only; snapshot schema/approval still open; no new telemetry fields approved. |
| **OD-24** | Document trust-tier schema and source-deletion propagation (D5 policy approved only) | NO (security/behavior tests later) | M-readonly/I: `memory.db` `documents` table has 0 rows in both state homes; no trust-tier schema or deletion-propagation report implementation located. | Security schema/review pending; no document change/implementation authorized. |
| **OD-25** | Memory write receipt schema and `saved`/`not_saved`/`write_failed` read-back UX (D8 policy approved only) | PARTIAL (read-back latency/cost in later tests) | I: `OperationReceipt`/`verification_receipt_id` and `operation_receipts` SQLite store inspected; no unified memory write read-back receipt/schema located or verified. | Partial inspection; unified receipt schema/UX open; no implementation authorized. |
| **OD-26** | Ephemeral-session expiry/cleanup and supplied-session authorization (A3 policy approved only) | NO (fake-adapter tests later) | No session-contract authorization test run in Mission 18; existing `sessions.db` has 2 channel sessions (count only). | Mechanics/tests pending; no implementation authorized. |
| **OD-27** | Per-tool interruption/unknown/uncertain outcome and read-back verification before retry (B6 policy approved only) | **YES** for per-tool cancellation behavior tests with fake tools | No fake-tool cancel/unknown trial run; no unified cancellation/unknown result vocabulary located in inspected paths. | **U — unmeasured**; vocabulary/tests open; not authorized. |
| **OD-28** | F3 model-service failure-class-4 reporting and health/probe behavior (F3 policy approved only) | NO (fake Ollama tests later; no real service control) | I: Ollama service is running untouched with 0 resident models; no fake-service failure test or class-4 message audit run in Mission 18. | Pending fake-service tests/owner wording; no process control implemented/approved. |
| **OD-29** | F4 audio reopen retry counts/backoff/timeouts and explicit re-arm (F4 policy approved only) | **YES:** fake-device reopen trials, then physical validation | P: Stage 6 prepared and not executed. I: `tests/speech/test_recovery_mission7.py` exists by filename; not executed; no implementation/values verified in Mission 18. | **U — unmeasured**; protocol prepared (P); no timeout/retry value frozen; physical not verified. |
| **OD-30** | C5 2B quality threshold and physical voice baseline before enablement (C5 policy approved only) | **YES:** fixed prompt-set 2B vs 4B/9B quality/format/latency and physical voice baseline | M-readonly: `qwen3.5:2b` installed (2,683,396,812 bytes); `MEASURED_OFFLOAD` 2B=25; 4B/9B inventories recorded. P: physical Stages 1–5 prepared. No prompt-set quality or physical run performed. | **U — unmeasured**; 2B remains disabled by default and excluded; future enablement/default needs separate explicit approval. |
| **OD-31** | Interactive 9B use, escalation notice/fallback UX and swap/headroom measurements (C7 policy approved only) | **YES:** swap/headroom measurements and fallback fault injection | M-readonly: `qwen3.5:9b` installed (6,550,825,550 bytes); source docstring says it cannot fit fully and profile uses 20 layers; idle GPU snapshot only. No swap/headroom/fault trial run. | **U — unmeasured**; interactive 9B remains blocked; explicit-only escalation policy not an enablement approval. |
| **OD-32** | Per-layer memory retention/TTL values and ephemeral defaults (D6 policy approved only) | NO (policy choice; storage estimate later) | I: config defaults `ttl_days=0.0`, `document_ttl_days=0.0`; user file unset; 58 facts all `active`; no expiry/deletion run or change. | Policy decision pending; preserve `ttl_days=0` behavior; no TTL change authorized. |
| **OD-33** | B4 `orphan_hard_timeout` value and orphan-record retention | **YES:** fake backend outlives cancel; measure accounting release, orphan growth/retention/crash restart | No fake backend run; no numeric timeout/retention value exists; no orphan record store located. | **U — unmeasured**; B4 not approved; no value invented; implementation blocked. |
| **OD-34** | B3 fence-latency target and side-effect boundary verification | **YES:** fault-injection across LLM/STT/TTS/tool/memory/channel boundaries with latency records | No boundary fault-injection run; no fence numeric target or implementation verified in Mission 18. | **U — unmeasured**; not authorized; no target invented. |
| **OD-35** | B5 deadline budgets and cleanup-grace values | **YES:** stage latency/deadline and cleanup-grace measurements on target conditions | No stage-budget/cleanup measurement run; provisional values not validated. | **U — unmeasured**; no deadline/grace frozen; not authorized. |
| **OD-36** | C4 RAM/VRAM headroom and swap thresholds | **YES:** RAM/VRAM headroom and swap timing while STT+TTS resident | M-readonly: idle snapshot only (4.36 GB free RAM, 3962 MiB free VRAM, no model/STT/TTS resident). No resident/swap measurement. | **U — unmeasured**; idle values do not close this row; no thresholds approved. |
| **OD-37** | C8 overload queue thresholds and typed `BUSY` behavior | **YES:** queue-depth/latency measurements under concurrent load | No concurrent-load/queue measurement run; no queue implementation located/authorized. | **U — unmeasured**; remains after C1 trials; not authorized. |
| **OD-38** | Remaining 28 unapproved structural/technical rows (A1/A2/A4/A6, B1/B2/B7, C2/C3/C6/C9, D1/D2/D3/D7, E6/E7, F1/F2/F5/F6/F7 and measurement-required rows) | Per-row protocols where marked measurement-required | I: Mission 17 register/44-row canonical register unchanged; Mission 18 matrix records evidence without approving any row. Host baseline measured only as context. | **No approvals granted.** Owner must review and record decisions individually; implementation not authorized. |
| **OD-39** | A5 bounded channel-delivery retry counts/backoff and failure UX (A5 policy approved only) | PARTIAL (adapter retry behavior tests with fakes) | No channel adapter retry/backoff audit or fake test run in Mission 18; existing `sessions.db` has 2 channel sessions (count only). | Partial; still unmeasured; concrete bounds/UX open; implementation not authorized. |
| **OD-40** | E6 per-step success criteria authorship and `not_verifiable` surfacing | NO (verification tests later; model-grading fault injection) | I: `orchestration/coordinator.py` recovery/verification metadata and `OperationReceipt` verification join field inspected; no verifier registry or `not_verifiable` policy implementation located. | Structural; pending owner/security sign-off; no verifier registry authorized. |
| **OD-41** | E7 centralized gate ordering/no bypass and untrusted-content classes | NO (security test suite later) | I: `security/confirmation.py` and `security/capabilities.py` presence inspected only; full gate-order/taint audit not completed in Mission 18. | Pending security review; no gate refactor/implementation authorized. |

## 3. What Mission 18 did and did not do

- **Did:** measure read-only idle host/OS/GPU/process/Ollama/model inventory
  and Git baseline; inspect config, production stores, telemetry allowlist,
  STT/TTS and action/recovery source; prepare physical user protocols; label
  all historical benchmark/diagnostic evidence separately.
- **Did not:** load/unload models, run inference benchmark, run STT/TTS,
  touch mic/speaker, run fault injection, execute calibration script, change
  config/thresholds/models/routes/devices/service/OS/GPU/power, or approve/
  close any OD row.
- **Next:** use the prepared physical protocol (user-operated) and a later
  explicitly authorized safe measurement window for the measurement-required
  rows; then owner decisions on the structural/policy rows. No implementation
  is authorized by this matrix.
