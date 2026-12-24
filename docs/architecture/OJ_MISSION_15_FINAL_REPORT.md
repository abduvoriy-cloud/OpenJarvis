# OJ-MISSION-15 - PROJECT SIGHT (Desktop Observation, Grounded Control & Verified Computer Actions) - Final Report

Date: 2026-12-21
Status: implemented and verified in the working tree (uncommitted; no staging,
commit, push, reset, checkout, restore or user-config change was performed;
all prior uncommitted work and `docs/architecture/OJ_MISSION_14_FINAL_REPORT.md`
were preserved). Automated fixture, live read-only CLI and live read-only
pytest verification passed. The full interactive live desktop E2E is opt-in and
was **skipped on this machine** because the session has no interactive input
desktop (`GetForegroundWindow() == 0`); see section 16.

## 1. Executive summary

OJ-MISSION-15 asked for an end-to-end local "Project Sight" capability above
the existing desktop tools: structured desktop observation, UI understanding,
grounded control, visual/action planning, permission and safety enforcement,
independent verification receipts, CLI coverage, Mission 11/12/13/16
integration, tests, an isolated desktop E2E and measured performance.

Implemented result:

- A new additive `openjarvis.computer` package wrapping the existing Mission
  8.7 `DesktopBackend`/`WindowsDesktopBackend`, `AppIntelEngine`, safe
  interaction checks, existing verifiers, Mission 11 task service, Mission 12
  context engine, Mission 13 receipts/evidence and Mission 16 trust rules.
  No parallel desktop subsystem, no paid cloud vision, no large model downloads.
- Observation separates `observed` facts (UI Automation / local OCR, each with
  source and confidence) from `inferred` classification with basis/confidence.
- Deterministic/structured planning with explicit safety levels 0-3,
  plan-level approval bound to a plan hash and step bindings, tamper detection,
  cancellation before/during execution, no auto-resume of interrupted runs and
  stop-on-non-verified execution.
- Every executed action records id, target, type, grounding, preconditions,
  result, postconditions, independent verification, timestamps and failure
  reason. Receipts omit typed input text, OCR text and screenshots.
- CLI extension of `jarvis computer` with `observe`, `windows`, `inspect`,
  `plan`, `approve` (and `--reject`), `cancel`, `history`, `receipt`, and a
  plan-aware `run`, while preserving Mission 9 `status`/`task`/`receipts` and
  `run --plan-only/--non-interactive/--json` and adding no auto-approve flag.
- Integration seams: approved Mission 11 task-plan adaptation (no re-planning,
  no double execution), Mission 12 verified-progress recording once with
  `provenance="verified_system"`, Mission 13 audit-safe receipt evidence
  reference, Mission 16 never bypassing confirmation or storing typed text.
- Tests: 204 passed (+2 opt-in live tests skipped) in `tests/computer`;
  Mission 15 integration/CLI suites 50 passed; Mission 9 CLI compatibility 8
  passed; desktop/tools/vision 1914 passed, 30 skipped; broader regressions
  passed except two pre-existing unrelated baseline failures (section 15).
- E2E: deterministic fixture CLI E2E and real live read-only CLI E2E passed
  (50 checks, `E2E_OK`); live read-only pytest passed and interactive live test
  skipped with concrete evidence; performance harness produced
  `perf_result.json`.

## 2. Architecture

```
jarvis computer ... (click CLI, src/openjarvis/cli/computer_cmd.py)
        |
        v
openjarvis.computer.ComputerEngine  (engine.py)
  |-- ComputerPlanner / normalize_step / assign_plan_status  (planner.py)
  |-- classify_step / allowlists / normalize_shortcut / normalize_open_app (safety.py)
  |-- DesktopObserver / resolve_window / receipt_summary     (observer.py)
  |-- ComputerStore / format_* / summarize_receipt           (store.py)
  |-- PlanStep/Approval/ComputerPlan/ActionRecord/Receipt/statuses/redaction (models.py)
  |-- Mission 11/12/13 adapters                              (integrations.py)
        |
        v
Existing Mission 8.7/8.8 desktop stack (src/openjarvis/tools/desktop.py,
desktop_safety.py, app_intel.py) and Windows PowerShell/UIA/OCR helpers
        |
        v
Mission 11 TaskService, Mission 12 ContextEngine, Mission 13 operations
evidence, Mission 16 trust/confirmation (reused unchanged)
```

Execution flow for one plan:

1. `plan` normalizes each step, classifies it (level, requires_approval,
   blocked), assigns `PLANNED` / `AWAITING_APPROVAL` / `BLOCKED`, computes the
   plan hash and step bindings, attaches optional Mission 12 context references
   and persists the plan under `<OPENJARVIS_HOME>/computer/plans/`.
2. `approve` only moves a stored plan from `AWAITING_APPROVAL` to `APPROVED`,
   records approver/reason/timestamps and binds the approval to the plan hash.
   `--reject` records a terminal `CANCELLED` outcome without approval.
   Level-3 plans remain `BLOCKED` and cannot be approved or run.
3. `run` verifies plan integrity (hash and step bindings), approval validity
   and safety again, then executes only `PLANNED`/`APPROVED` plans. Level-3 or
   tampered plans become `BLOCKED`; invalid approval resets to
   `AWAITING_APPROVAL`. A plan left in `EXECUTING` by an interruption is marked
   `UNVERIFIED` and never auto-resumed.
4. Each action is freshly observed and grounded at execution time, executed
   through the existing desktop tools/backend, then independently verified by
   re-reading state or field value (state digest / readback / post-observe);
   a non-verified action stops execution and later steps are recorded
   `CANCELLED` as not executed.
5. The receipt, final observation digest and timings are persisted atomically
   and returned in both public (redacted) and stored forms.

## 3. Reused and new components

Reused (unchanged interfaces):

- `src/openjarvis/tools/desktop.py` / `desktop_safety.py`: `DesktopBackend`,
  `WindowsDesktopBackend` (PowerShell/UIA/local OCR), existing desktop tools
  and verifiers (`desktop_click`, `desktop_type`, `desktop_activate`,
  `desktop_screen`, etc.), safe-interaction target checks, capture bounds.
- `src/openjarvis/tools/app_intel.py`: `AppIntelEngine` for inferred
  application/dialog/error classification fed by a single observation snapshot.
- `src/openjarvis/tasks/*`: Mission 11 approved task plan/action shapes and
  `confirmation_binding` (via `openjarvis.security.confirmation`).
- `src/openjarvis/context/*`: Mission 12 `ContextEngine.remember(...)`.
- Mission 13 operations/evidence conventions; Mission 16 trust rules and
  confirmation policy; existing runtime/model routing/performance architecture
  (Qwen 4B default, 2B fast lane disabled, 9B explicit-only) untouched.

New in `src/openjarvis/computer/`:

- `__init__.py`: package exports.
- `models.py` (604 lines): `PlanStatus` (`PLANNED`, `AWAITING_APPROVAL`,
  `APPROVED`, `EXECUTING`, `VERIFIED`, `UNVERIFIED`, `FAILED`, `CANCELLED`,
  `BLOCKED`), `ActionStatus`, `SafetyLevel`, error types
  (`ComputerAccessDisabled`, `ComputerPlanError`, `ComputerStateError`),
  `PlanStep`, `Approval`, `ComputerPlan`, `ActionRecord`, `Receipt`,
  `redact_params`/`redact_step_params` (public plans expose typed text only as
  `text_length` + `text_sha256`), `typed_text_values`,
  `redact_text_occurrences`, ids/timestamps/digests.
- `safety.py` (514 lines): `SafetyDecision`, `classify_step`,
  `normalize_open_app`, `normalize_shortcut`, forbidden/consequential label
  patterns, shortcut/app allowlists.
- `observer.py` (942 lines): `DesktopObserver` (`observe`, `windows`,
  `inspect`, `ground_element`, `wait_for_change`), `resolve_window`,
  `WindowNotFoundError`, `ElementGroundingError`, audit-safe `receipt_summary`,
  `OBSERVATION_SCHEMA = "openjarvis.computer.observation.v1"`.
- `planner.py` (759 lines): `ComputerPlanner`, `parse_goal`, `normalize_step`,
  `assign_plan_status`, bindings/hash/status assignment, pre/postconditions.
- `engine.py` (1916 lines): `ComputerEngine` with `observe`, `windows`,
  `inspect`, `plan`, `get_plan`, `list_plans`, `list_receipts`, `get_receipt`,
  `find_receipt`, `history`, `approve`, `reject`, `cancel`, `run`; per-action
  handlers `_do_observe/_do_windows/_do_inspect/_do_focus/_do_click/_do_menu/
  _do_scroll/_do_type/_do_shortcut/_do_open_app/_do_wait`; per-stage timings
  (`observe`, `grounding`, `action`, `verification`, `wait`, `total`).
- `store.py` (346 lines): `ComputerStore` (atomic plan/receipt files, cancel
  markers, read-only lookups that do not create directories), `summarize_receipt`,
  `format_plan`, `format_receipt`.
- `integrations.py` (425 lines): `MISSION11_DESKTOP_TOOL_MAP`,
  `mission11_task_to_plan`, `adapt_task_service_plan`,
  `record_verified_completion`, `receipt_evidence_ref`.

Extensions to existing files:

- `src/openjarvis/tools/desktop.py`: canonical non-abstract
  `DesktopBackend.keyboard_shortcut(shortcut, *, timeout)` (alias
  `send_shortcut`) and `open_app(app_id, *, timeout)` that fail closed by
  default; real Windows implementations (allowlisted `shell=False` launch,
  allowlisted SendInput shortcuts, `activate_window` foreground logic,
  type/readback and state verification helpers) reusing existing `_PS_*`
  scripts.
- `src/openjarvis/cli/computer_cmd.py`: Mission 9 commands preserved;
  Mission 15 commands added; `run` disambiguates stored Mission 15 plan ids /
  `--plan-id` / `--plan-file` from the Mission 9 goal runner; helper
  `_mission15_engine`, `_readonly_config` (no directory creation for read-only
  commands).
- `tests/tools/desktop_fixtures.py`: deterministic `FixtureDesktopBackend`
  extended with `keyboard_shortcut`, `open_app`, shortcut/app recording and
  state change hooks.

## 4. Changed files

New files:

- `src/openjarvis/computer/__init__.py`
- `src/openjarvis/computer/models.py`
- `src/openjarvis/computer/safety.py`
- `src/openjarvis/computer/observer.py`
- `src/openjarvis/computer/planner.py`
- `src/openjarvis/computer/engine.py`
- `src/openjarvis/computer/store.py`
- `src/openjarvis/computer/integrations.py`
- `tests/computer/__init__.py`
- `tests/computer/_helpers.py`
- `tests/computer/test_models_store.py`
- `tests/computer/test_safety.py`
- `tests/computer/test_planner.py`
- `tests/computer/test_observer.py`
- `tests/computer/test_engine.py`
- `tests/computer/test_integrations.py`
- `tests/computer/test_cli.py`
- `tests/computer/test_live_e2e.py`
- `docs/architecture/OJ_MISSION_15_FINAL_REPORT.md`
- `docs/architecture/OJ_MISSION_15_IMPLEMENTATION_STATUS.json`

Extended files (already present as working-tree changes from earlier missions;
preserved and only additively changed for Mission 15):

- `src/openjarvis/cli/computer_cmd.py`
- `src/openjarvis/tools/desktop.py`
- `tests/tools/desktop_fixtures.py`

Mission 11/12/13/16 service modules, configuration defaults, model routing and
performance architecture files were **not** modified. No model, data or
routing setting was changed.

## 5. CLI reference

`jarvis computer --help` lists: `approve`, `cancel`, `history`, `inspect`,
`observe`, `plan`, `receipt`, `receipts`, `run`, `status`, `task`, `windows`.

- `jarvis computer status [--json]` - read-only desktop/browser config,
  capability, confirmation and task states (Mission 9; never creates home).
- `jarvis computer observe [--ocr] [--json]` - fresh structured observation
  (`observed` vs `inferred`); read-only.
- `jarvis computer windows [--ocr] [--json]` - fresh visible window inventory;
  read-only.
- `jarvis computer inspect [TARGET] [--window-id TEXT] [--ocr] [--json]` -
  inspect one window's controls, fields and inferred classification; read-only.
- `jarvis computer plan [GOAL] [--plan-file TEXT] [--project TEXT]
  [--plan-id TEXT] [--json]` - build and persist one deterministic/structured
  plan; never executes. `--plan-file` accepts a path or inline JSON.
- `jarvis computer approve PLAN_ID [--reject] [--reason TEXT]
  [--approver TEXT] [--json]` - explicit plan-level approval/rejection
  (default approver `local_user`); no auto-approve flag exists.
- `jarvis computer cancel PLAN_ID [--reason TEXT] [--json]` - cancel a pending
  or in-flight plan; cancellation is honoured before the next action and while
  waiting.
- `jarvis computer run [GOAL] [--max-steps N] [--plan-only]
  [--non-interactive] [--plan-id TEXT] [--plan-file TEXT] [--project TEXT]
  [--json]` - Mission 9 goal runner unchanged, or Mission 15 plan runner when
  given a stored plan id/`--plan-id`/`--plan-file`. `--plan-only` shows without
  executing; `--non-interactive` denies confirmation-gated steps and never
  auto-approves; no `--yes`/`--auto-approve`/`--approve`/`--force`.
- `jarvis computer history [--limit N] [--json]` - stored plans and receipts
  (read-only, public/redacted).
- `jarvis computer receipt [REFERENCE] [--json]` - one stored receipt by
  receipt/run/plan id (latest when omitted); read-only.
- `jarvis computer receipts` / `task` - preserved Mission 9 commands.

Exit behavior: observation inspection errors, disabled desktop access, invalid
plan states, refused/unverified runs and missing references exit non-zero with
a typed error; JSON modes emit machine-readable payloads without exposing typed
input text.

## 6. Safety and security model

- Desktop access stays deny-by-default via `[tools.desktop].enabled`. CLI and
  configured engines enforce this opt-in (fail closed with
  `ComputerAccessDisabled`); direct engine use with an injected test backend
  and `config=None` is the only exception used by isolated tests.
- Levels:
  - 0 - observation only: `observe`, `windows`, `inspect`, `wait_for_change`.
  - 1 - low-risk: ordinary focus, click, double-click, scroll, type, menu
    navigation, allowlisted shortcuts, opening an allowlisted app.
  - 2 - confirmation required: consequential labels/shortcuts (`Save`,
    `Submit`, `Send`, `Confirm`, `OK`, `Apply`, `Close`, `Exit`, `Install`,
    `Update`, `ctrl+s`, `ctrl+w`, `ctrl+q`, `ctrl+p`, `alt+f4`, `enter`,
    `Close Tab`). Requires explicit plan approval; without it the plan is
    `AWAITING_APPROVAL` and `run` refuses.
  - 3 - blocked: sensitive/payment/credential/security-bypass/destructive/
    privileged operations, password fields, `Delete`, `Pay now`,
    `Reveal password`, `Windows Security`, `win+r`, `ctrl+alt+delete`,
    `ctrl+shift+escape`, `delete`, `printscreen`, `cmd`, `powershell`,
    `regedit`, path-like or unknown apps, unsupported primitives. Plans are
    `BLOCKED` and can never be approved or run.
- Open-app allowlist: `notepad`, `calc`/`calculator` (`calc.exe`),
  `mspaint`/`paint`, `explorer`, `charmap`, `write`/`wordpad` (`write.exe`),
  launched with `shell=False` and no arguments. Shells, paths and unknown apps
  are blocked.
- Keyboard allowlist: ctrl/alt/shift combinations with letters, digits,
  f1-f12, enter, escape, tab, space, backspace, home, end, pageup, pagedown
  and arrows; Windows/Meta/Delete/Insert/PrintScreen and security shortcuts
  are rejected; modifier order is canonicalized.
- Approval integrity: approval is bound to the plan hash and step bindings.
  Tampering with the stored plan hash or bindings -> `BLOCKED`; invalid or
  stale approval binding -> resets to `AWAITING_APPROVAL`. Level-3 stays
  `BLOCKED`; confirmations are never bypassed or fabricated; unknown outcomes
  are never auto-resumed.
- Grounding: every target is uniquely grounded from a fresh observation; an
  ambiguous or missing target fails without guessing. Input requires the target
  window to be foreground on the real backend; the engine records the grounding
  source/element/bounds/confidence.
- Verification: screenshots are never treated as proof; verification relies on
  independent re-read state digests and field readback (UI Automation). The
  receipt stores `state_read_back_matched` / `content_read_back_matched` and
  digests, never OCR text, screenshots or typed text.
- Redaction: receipts, history, public plan JSON and CLI output omit typed
  input text (public plan: `text_length` + `text_sha256`; receipts/history:
  `[redacted-text]` / omitted). The stored executable plan retains ordinary
  input text internally so it can run; raw receipt files contain no
  `ocr_lines`, `elements` or `png` data.
- State isolation: store root defaults to `<OPENJARVIS_HOME>/computer`;
  read-only operations never create directories; writes are atomic; standard
  Mission 16 trust rules are respected.

## 7. Integrations

- Mission 11 (`integrations.py`): only an `APPROVED` task with no
  decided/executed/rejected actions is adapted; only `desktop_*` tools are
  mapped (screen/understand/capture/status/context -> observe/inspect;
  click -> click/double_click; type -> type_text; scroll -> scroll; activate ->
  focus_app). Each action's immutable `confirmation_binding` is verified;
  non-desktop tools, tampered bindings, pending/rejected approvals and
  non-approved states are refused. Level-2 steps inherit task approval only
  when every such step is covered by an approved Mission 11 action; otherwise a
  fresh explicit plan approval is required. `source_task_id` is preserved;
  adapted plans execute once through the Mission 15 engine without
  re-planning or double execution.
- Mission 12: context references are attached via the existing
  `context_evidence_for_plan` during planning; a fully `VERIFIED` plan is
  recorded once, idempotently, through
  `ContextEngine.remember(..., provenance="verified_system",
  category="ongoing_work")` with metadata `computer_plan_completion`,
  `computer_receipt_id`, `computer_run_id`, `status`, `verified_actions` and
  `plan_hash`; typed text is redacted and write failures are swallowed without
  changing the receipt.
- Mission 13: `receipt_evidence_ref(plan, receipt)` returns an audit-safe
  reference (kind `computer_receipt`, ids, plan hash, status, counts, timings,
  observation digest, timestamps, optional `source_task_id`) with no elements,
  OCR text or typed text.
- Mission 16: confirmation is never bypassed, approval is never invented and
  receipts/context never persist typed text, OCR text or screenshots.
- Model/runtime policy: Qwen 4B default, 2B fast lane disabled, 9B explicit
  only, residency/routing/offload/streaming/performance architecture untouched;
  Mission 15 adds no model latency (it is deterministic local observation and
  execution).

## 8. Performance measurements

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_perf.py`
(result `perf_result.json`, generated 2026-12-21T09:04:43Z, Python 3.12.10,
Windows 11 10.0.26300; no model latency). Fixture iterations = 30.

Fixture (milliseconds, median / p95 / max):

| Operation | median | p95 | max |
| --- | ---: | ---: | ---: |
| observe (UIA) | 0.850 | 1.086 | 1.270 |
| observe + OCR | 0.500 | 0.587 | 0.834 |
| windows | 0.705 | 0.824 | 0.853 |
| inspect | 0.419 | 0.740 | 0.890 |
| plan (NL) | 4.018 | 8.070 | 17.300 |
| plan (structured) | 3.963 | 6.780 | 7.771 |

Fixture plan -> run -> verify receipts (median ms; wall includes plan/receipt
persistence):

| Run | observe | grounding | action | verification | wait | total | wall median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| observe | 0.460 | 0.000 | 0.000 | 0.270 | 0.000 | 5.390 | 26.483 |
| open_app (notepad) | 0.450 | 0.000 | 0.010 | 0.240 | 0.395 | 5.235 | 26.385 |
| click Save (approved) | 0.295 | 0.030 | 0.610 | 0.260 | 0.000 | 5.475 | 27.443 |
| type_text | 0.225 | 0.030 | 0.510 | 0.010 | 0.000 | 4.890 | 26.981 |

Live Windows desktop, read-only (production `windows-powershell` backend,
3 iterations, milliseconds median / p95 / max):

| Operation | median | p95 | max |
| --- | ---: | ---: | ---: |
| observe (UIA) | 1583.482 | 1653.342 | 1653.342 |
| observe + local OCR | 2645.362 | 2706.411 | 2706.411 |
| windows | 1559.075 | 1735.805 | 1735.805 |
| inspect | 1578.883 | 1722.206 | 1722.206 |

Live read-only plan run (`observe` -> `windows` -> `inspect`): status VERIFIED,
engine total 10693.98 ms (observe 10665.27, verification 4564.1, no action/wait
time), wall 10720.621 ms. Live single CLI subprocess run in the E2E transcript
took 15789.8 ms CLI wall (11644.95 ms engine total) including process startup.
These live numbers are dominated by Windows PowerShell/UIA startup per
observation; the fixture numbers isolate the Mission 15 layer itself. No
model/LLM inference time is included or claimed.

## 9. Automated test results

Shared environment: `PYTHONPATH` includes repo root and `src`;
`PYTHONDONTWRITEBYTECODE=1`; `HF_HUB_OFFLINE=1`; pytest flags
`-q --no-header -p no:cacheprovider --tb=short`; `tests/conftest.py` redirects
`OPENJARVIS_HOME` to a session temp directory. All tests use isolated temp
stores/fixture backends; no real user profile/desktop state was modified by
tests.

| Suite | Result |
| --- | --- |
| `tests\computer` (default) | **204 passed, 2 skipped, 1 warning** (2 opt-in live tests skipped) |
| `tests\computer\test_integrations.py` + `test_cli.py` | **50 passed** |
| `tests\cli\test_computer_run.py` (Mission 9 compat) | **8 passed** |
| `tests\cli\test_computer_run.py` + `test_cli.py` + `test_integrations.py` + `test_planner.py` (final re-run) | **72 passed** |
| `tests\computer\test_live_e2e.py` with `OPENJARVIS_RUN_LIVE_COMPUTER_E2E=1` | **1 passed, 1 skipped** (read-only live plan VERIFIED; interactive test skipped with concrete activation evidence) |
| `tests\computer` + desktop tool/intelligence/live tests + `tests\cli` + `tests\tasks` + `tests\context` + `tests\ops` + `tests\goals` | **1 failed, 1915 passed, 7 skipped** (failure is pre-existing `tests\cli\test_chat_cmd.py::TestVoiceInput::test_tts_backend_is_cached_for_the_chat_session`) |
| `tests\security` + `tests\observability` + `tests\intelligence` + `tests\agents` + `tests\orchestration` + `tests\core` + `tests\sessions` + `tests\integration` + `tests\memory` + `tests\scheduler` | **1 failed, 4028 passed, 73 skipped, 7 deselected** (failure is pre-existing `tests\observability\test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed`) |
| `tests\tools` + `tests\vision` | **1914 passed, 30 skipped** |

Coverage in `tests/computer`: safety classification (levels 0-3, allowlists,
blocked labels/shortcuts/apps), models/store (serialization, redaction, atomic
stores, no-dir creation for read-only), planner (NL/structured, statuses,
bindings, hashes, `focus_app` window-id target), observer (observed/inferred
schema, windows/inspect/grounding, ambiguity, wait-for-change), engine
(approval binding/tamper, level-3 blocked, stop-on-failure, unverified no
resume, cancel before/during, interrupt -> UNVERIFIED, click/type/scroll/menu/
shortcut/open_app/wait verification, redaction, history/receipts), integrations
(Mission 11 adapt/inherit/refuse cases, Mission 12 verified completion once and
redacted, Mission 13 evidence ref) and CLI (help surface, no auto-approve,
read-only no-create, disabled fail-closed, plan/approve/reject/cancel/run/
receipt/history, plan-file, Mission 9 goal-runner disambiguation, redaction).

Pre-existing failures are unrelated to Mission 15 and were already present in
the Mission 14 baseline report; no attempt was made to hide or fix them.

## 10. Real end-to-end acceptance demonstration

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_e2e.py`
(transcripts `m15_e2e_transcript.txt` and `m15_e2e_transcript.json`; final run
printed `CHECKS PASSED: 50`, `E2E_OK`, duration 52.46 s).

### 10.1 Part A - deterministic fixture CLI E2E (isolated temp home + fixture backend)

Executed through the real `click` CLI in-process (`CliRunner`) with
`OPENJARVIS_HOME` pointing at a disposable temp home and
`FixtureDesktopBackend` installed; every observation/action is labelled
`simulated: true` (fixture). Sequence and key evidence:

1. Read-only `status --json` (`readonly: true`, desktop enabled), `observe
   --ocr --json` (backend `fixture`, 3 windows, 3 OCR lines, observed +
   inferred), `windows --json`, `inspect Calculator --json` (window `hwnd:202`,
   field `Display`), `inspect --window-id hwnd:101` (Name edit), `history
   --json` (`{"plans": [], "receipts": []}`) - confirmed the isolated home
   directory was not created by any read-only command.
2. `plan "open notepad" --plan-id e2e_open --json` -> `PLANNED`, level 1;
   `run --plan-id e2e_open --json` -> **VERIFIED**, receipt
   `rcpt_1274f7bed56241deb298fa73f1c0fec4`, verifier
   `mission15.open_app_state_change`, fixture recorded exactly one
   `open_app("notepad")`.
3. `windows` identified new window `hwnd:501` ("Untitled - Notepad"); `inspect
   --window-id hwnd:501` located the `Document` field `Text editor` (source
   `uia`) and the `File` menu item.
4. Structured plan file (focus + type into `Text editor` + observe) planned
   as `PLANNED` level 1; public output exposed only `text_length`/`text_sha256`
   (no typed text); stored executable plan retained ordinary text internally;
   run **VERIFIED** with `desktop_type.field_readback`
   (`content_read_back_matched: true`) and receipt
   `rcpt_6bac6f91fa3345e7af143eda3e79675e`; typed text absent from public
   receipt JSON and from the stored receipt file.
5. Structured plan navigate `File` menu + observe -> **VERIFIED**;
   `navigate_menu` grounded `hwnd:501:e1` (`MenuItem` `File`, source `uia`,
   window `hwnd:501`) and verified with `desktop_click.state_digest`
   (`state_read_back_matched: true`), receipt
   `rcpt_9fcfd610f90f4a18a3f9e0575926983d`; post-action observation showed
   "Untitled - Notepad" foreground, observation digest
   `f49b228e1ceb0fe8ac465b83710d4082a685f04d2b4349c6415aa71641e66b03`.
6. Consequential `plan "click Save"` -> `AWAITING_APPROVAL`, level 2;
   `run --plan-id` refused exit 1 without executing any backend action;
   `cancel e2e_save_pending --reason "operator cancelled in E2E"` ->
   `CANCELLED`; subsequent `run` refused with zero executed actions.
7. Separate `plan "click Save"` -> `approve e2e_save_approved --reason "E2E
   explicit approval"` -> `APPROVED` (approver `local_user`) -> run
   **VERIFIED**, receipt `rcpt_8b0fd3e257c148a3995a28017b0db18e`.
8. `history --json`: plans `e2e_open`/`e2e_type`/`e2e_menu`/
   `e2e_save_approved` = `VERIFIED`, `e2e_save_pending` = `CANCELLED`;
   4 receipts persisted; history omitted typed text. `receipt e2e_type --json`
   and `receipt --json` resolved correctly; stored receipt contained no
   `ocr_lines`, `elements` or `png`.
9. Mission 12/13 seams: `record_verified_completion` returned True then False
   (idempotent, `provenance: verified_system`, typed text absent from
   `facts.jsonl`); `receipt_evidence_ref` returned an audit-safe reference
   with keys `action_count, completed_at, kind, observation_sha256, plan_hash,
   plan_id, receipt_id, run_id, source_task_id, started_at, status,
   timings_ms, verified_actions`.

### 10.2 Part B - real live Windows desktop via the real `jarvis` executable (read-only)

Isolated temp `OPENJARVIS_HOME` with config `[tools.desktop] enabled = true,
timeout_seconds = 10.0`; the real `jarvis.exe` ran as a subprocess; no input
command was issued:

- `jarvis computer status --json`: desktop enabled, backend
  `windows-powershell`, `simulated: false`, `ocr_available: true`.
- `jarvis computer observe --json`: schema
  `openjarvis.computer.observation.v1`, `simulated: false`, backend
  `windows-powershell`, 8 visible windows, 1 display (1536x864), observed +
  inferred sections present, observation digest
  `7b5113f0175c66b2b7befc2b64437f45af59b9c55d7f966af0e9c8a3f8280545`.
- `jarvis computer windows --json` -> picked `hwnd:68416` ("Grammarly",
  app `Superhuman.WebUI`); `inspect --window-id hwnd:68416 --json` returned
  structured observed fields/controls.
- Stored plan file (`observe`, `windows`, `inspect hwnd:68416`) ->
  `computer plan ... --plan-id live_ro_e2e` -> `PLANNED`, level 0.
  `computer run --plan-id live_ro_e2e --json` -> **VERIFIED** for all three
  actions (`simulated: false`, verifiers `mission15.observation_digest`,
  `mission15.windows_digest`, `mission15.inspect_digest`), receipt
  `rcpt_0d68f50350094e3fa029518eb2e1e37a`, run
  `run_8c384a2dd28c46c998bacad6c6e9c820`, CLI wall 15789.8 ms (engine total
  11644.95 ms). Receipt persisted and addressable by plan id; history listed
  the plan and receipt; stored receipt file audit-safe.

### 10.3 Opt-in live pytest (`tests\computer\test_live_e2e.py`)

With `OPENJARVIS_RUN_LIVE_COMPUTER_E2E=1`:

- `test_live_observation_windows_inspect_plans_verify_with_audit_safe_receipt`
  **passed** against the real desktop: live observe/windows/inspect plan
  VERIFIED, `simulated: false`, all actions `simulated: False`, receipt
  re-loadable, audit-safe, plus a live OCR plan run (VERIFIED/UNVERIFIED
  accepted since OCR text may be absent; receipt never stores OCR text).
- `test_live_isolated_notepad_tab_e2e` **skipped** with reason: "live
  interactive input desktop is unavailable: window activation did not take the
  foreground (foreground=0); this happens in locked or non-interactive Windows
  sessions".

## 11. Limitations, live input block and environment notes

- **Live interactive input E2E could not be completed in this session.** The
  Windows session reports `GetForegroundWindow() == 0`; the production backend
  `activate_window` returned `{'window_id': 'hwnd:1380150', 'activated': False,
  'foreground': 0}`; the focused UIA element was a background `CodeMeterCC`
  Pane (1920x1080); `_PS_TYPE` SendInput reported incomplete delivery
  (`sent != 2*len`) because no input desktop is available. This is a session
  environment limitation, not a silent pass: the opt-in live test skips with
  the concrete reason and fixture + live read-only paths verify the rest. To
  complete interactive acceptance, run the opt-in test on an unlocked,
  interactive Windows desktop.
- **Side effect to disclose:** during early live probing (before the input
  desktop was confirmed unavailable), the allowlisted `open_app("notepad")`
  briefly launched Notepad (window `hwnd:1380150`, process restored previous
  user tabs, including `session9.log. Modified.`). No tab was created, closed,
  typed into, saved or modified by Mission 15 code (the type attempt was
  rejected with no input delivered; file status remained Unmodified). The
  Notepad window was later confirmed no longer running; user data was not
  altered. Real user profile `C:\Users\i7\.openjarvis` was never modified.
- Observation/OCR/UIA accuracy depends on Windows UI Automation exposure and
  local OCR quality; inferred items are explicitly labelled inferred with
  confidence/basis. Fixture tests are `simulated: true` and are not real
  hardware acceptance. Screenshots alone are never verification proof.
- Live performance includes per-call PowerShell startup (~1.5-2.6 s per
  observation; read-only 3-step plan ~10-16 s); fixture numbers isolate the
  Mission 15 layer but are simulated. No model/LLM latency is measured or
  changed; runtime/model architecture decisions require separate approval for
  any future change.
- Only harmless allowlisted apps and actions are supported; arbitrary apps,
  paths, shell commands, credentials, payments, destructive and security
  operations are blocked by design. Typed text is single-line only.
- Interactive desktop E2E and real-hardware acceptance on an unlocked desktop
  remain the only unverified acceptance item; everything else was executed and
  is reported above with exact counts/transcripts.

## 12. Rollback and preservation

- Mission 15 is additive: remove/disable the `openjarvis.computer` package, the
  Mission 15 CLI commands/plan-aware branch in `computer_cmd.py`, and the
  `keyboard_shortcut`/`open_app` extensions in `tools/desktop.py` (or simply
  leave `[tools.desktop].enabled = false`, the default) to return to prior
  behavior. Existing Mission 9 `jarvis computer` commands and Mission 11/12/13/
  14/16 subsystems are unchanged.
- No git reset/clean/checkout/destructive delete/stage/commit/push was run.
  All pre-existing working-tree modifications/untracked files (Missions 08-14
  work) were preserved. Real user configuration, memory, goals and apps were
  not modified; tests and harnesses used disposable `OPENJARVIS_HOME`/temp
  directories. Scratch deliverables live under
  `C:\Users\i7\AppData\Local\Temp\opencode\` (`oj_m15_perf.py`,
  `perf_result.json`, `oj_m15_e2e.py`, `m15_e2e_transcript.txt`,
  `m15_e2e_transcript.json`).

## 13. Exact PowerShell validation commands

Run from `C:\Users\i7\AppData\Local\OpenJarvis\src` in Windows PowerShell.

```powershell
# Shared test environment
$env:PYTHONPATH='C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:HF_HUB_OFFLINE='1'

# 1. Mission 15 suite (expect: 204 passed, 2 skipped, 1 warning)
.venv\Scripts\python.exe -m pytest tests\computer -q --no-header -p no:cacheprovider --tb=short

# 2. Mission 15 integration + CLI + planner + Mission 9 compat (expect: 72 passed)
.venv\Scripts\python.exe -m pytest tests\cli\test_computer_run.py tests\computer\test_cli.py tests\computer\test_integrations.py tests\computer\test_planner.py -q --no-header -p no:cacheprovider --tb=short

# 3. Opt-in live desktop tests (expect on unlocked desktop: 2 passed;
#    on a locked/non-interactive session: 1 passed, 1 skipped with reason)
$env:OPENJARVIS_RUN_LIVE_COMPUTER_E2E='1'
.venv\Scripts\python.exe -m pytest tests\computer\test_live_e2e.py -q --no-header -p no:cacheprovider --tb=short -rs
Remove-Item Env:OPENJARVIS_RUN_LIVE_COMPUTER_E2E

# 4. Desktop tools + vision regressions (expect: 1914 passed, 30 skipped)
.venv\Scripts\python.exe -m pytest tests\tools tests\vision -q --no-header -p no:cacheprovider --tb=short

# 5. Mission 11/12/13/14 + CLI regressions (expect: 1915 passed, 7 skipped,
#    1 pre-existing unrelated failure in tests\cli\test_chat_cmd.py)
.venv\Scripts\python.exe -m pytest tests\computer tests\tools\test_desktop_backend_scripts.py tests\tools\test_desktop_intelligence.py tests\tools\test_desktop_live.py tests\cli tests\tasks tests\context tests\ops tests\goals -q --no-header -p no:cacheprovider --tb=short

# 6. Broader security/runtime/observability regressions (expect: 4028 passed,
#    73 skipped, 7 deselected, 1 pre-existing unrelated failure in
#    tests\observability\test_runtime_status.py)
.venv\Scripts\python.exe -m pytest tests\security tests\observability tests\intelligence tests\agents tests\orchestration tests\core tests\sessions tests\integration tests\memory tests\scheduler -q --no-header -p no:cacheprovider --tb=short

# 7. Re-run the isolated E2E transcript (fixture CLI + live read-only CLI;
#    expect "CHECKS PASSED: 50" and "E2E_OK")
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_e2e.py

# 8. Re-run the performance harness (expect written perf_result.json)
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_perf.py

# 9. Verify deliverable files exist
Test-Path docs\architecture\OJ_MISSION_14_FINAL_REPORT.md
Test-Path docs\architecture\OJ_MISSION_15_FINAL_REPORT.md
Test-Path docs\architecture\OJ_MISSION_15_IMPLEMENTATION_STATUS.json
```

Manual isolated live smoke (optional; always use a fresh temp home, never the
real profile):

```powershell
$tmp = Join-Path $env:TEMP ("oj-m15-smoke-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
[System.IO.File]::WriteAllText((Join-Path $tmp 'config.toml'), "[tools.desktop]`nenabled = true`ntimeout_seconds = 10.0`n")
$env:OPENJARVIS_HOME = $tmp
.venv\Scripts\jarvis.exe computer status --json
.venv\Scripts\jarvis.exe computer observe --json
.venv\Scripts\jarvis.exe computer windows --json
```

Note: automated tests/harnesses ran with isolated temp homes and temp stores;
no claim is made for any command not actually run during this mission. The
live interactive desktop test requires an unlocked interactive Windows session.

## 14. Machine-readable implementation status

Also written as `docs/architecture/OJ_MISSION_15_IMPLEMENTATION_STATUS.json`:

```json
{
  "mission": "OJ-MISSION-15",
  "name": "Project Sight",
  "status": "implemented_verified_with_live_interactive_environment_block",
  "date": "2026-12-21",
  "working_tree_uncommitted": true,
  "package": "openjarvis.computer",
  "modules": ["models.py", "safety.py", "observer.py", "planner.py", "engine.py", "store.py", "integrations.py"],
  "plan_statuses": ["PLANNED", "AWAITING_APPROVAL", "APPROVED", "EXECUTING", "VERIFIED", "UNVERIFIED", "FAILED", "CANCELLED", "BLOCKED"],
  "safety_levels": {"0": "observation", "1": "low_risk", "2": "explicit_plan_approval", "3": "blocked"},
  "cli_commands": ["observe", "windows", "inspect", "plan", "approve", "cancel", "run", "history", "receipt"],
  "preserved_cli_commands": ["status", "task", "receipts", "run --plan-only", "run --non-interactive", "run --json"],
  "auto_approve_flags": false,
  "desktop_access": "deny_by_default ([tools.desktop].enabled)",
  "integrations": {
    "mission11": "approved task-plan adapter with binding verification and explicit approval inheritance only when covered",
    "mission12": "idempotent verified_system progress record with redacted text",
    "mission13": "audit-safe receipt_evidence_ref",
    "mission16": "no confirmation bypass; no persisted typed/OCR text or screenshots"
  },
  "tests": {
    "mission15_default": {"passed": 204, "skipped": 2, "failed": 0},
    "mission15_integration_cli": {"passed": 50},
    "mission9_compat": {"passed": 8},
    "final_focused_rerun": {"passed": 72},
    "live_opt_in": {"passed": 1, "skipped": 1, "skip_reason": "interactive input desktop unavailable (GetForegroundWindow=0, activate_window activated=false)"},
    "desktop_tools_vision": {"passed": 1914, "skipped": 30, "failed": 0},
    "batch1_cli_tasks_context_ops_goals_computer": {"passed": 1915, "skipped": 7, "failed": 1, "pre_existing_failures": ["tests/cli/test_chat_cmd.py::TestVoiceInput::test_tts_backend_is_cached_for_the_chat_session"]},
    "batch2_security_observability_runtime_integration": {"passed": 4028, "skipped": 73, "deselected": 7, "failed": 1, "pre_existing_failures": ["tests/observability/test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed"]}
  },
  "e2e": {
    "transcript_checks_passed": 50,
    "fixture_cli_e2e": "passed (simulated=true fixture backend, isolated home)",
    "live_readonly_cli_e2e": "passed (VERIFIED observe/windows/inspect receipt rcpt_0d68f50350094e3fa029518eb2e1e37a)",
    "live_interactive_e2e": "skipped_blocked_environment",
    "transcript_artifacts": [
      "C:/Users/i7/AppData/Local/Temp/opencode/m15_e2e_transcript.txt",
      "C:/Users/i7/AppData/Local/Temp/opencode/m15_e2e_transcript.json"
    ]
  },
  "performance": {
    "artifact": "C:/Users/i7/AppData/Local/Temp/opencode/perf_result.json",
    "harness": "C:/Users/i7/AppData/Local/Temp/opencode/oj_m15_perf.py",
    "fixture_iterations": 30,
    "live_iterations": 3,
    "fixture_observe_uia_median_ms": 0.85,
    "fixture_plan_nl_median_ms": 4.018,
    "live_observe_uia_median_ms": 1583.482,
    "live_observe_ocr_median_ms": 2645.362,
    "live_readonly_plan_run_ms": 10720.621,
    "model_latency_included": false
  },
  "limitations": [
    "interactive live desktop input E2E requires an unlocked interactive session",
    "fixture results are simulated and not real-hardware acceptance",
    "OCR/UIA accuracy depends on host UI Automation exposure and local OCR",
    "early live probe briefly opened Notepad with restored user tabs but delivered no input and modified no user data; Notepad no longer running"
  ],
  "rollback": "remove/disable openjarvis.computer + Mission 15 CLI branches and desktop.py extensions, or keep [tools.desktop].enabled=false (default); no git history mutation",
  "preserved_prior_missions": "all working-tree modifications/untracked files preserved; real user profile untouched"
}
```
