# OJ-MISSION-15 — PROJECT SIGHT GREEN FINAL REPORT

Date: 2026-12-21 (verification pass executed 2026-12-21)
Working tree: uncommitted (no stage, commit, push, reset, clean, checkout,
restore or destructive delete was performed)
Overall status: **YELLOW** — all code, automated tests, fixture E2E, live
read-only desktop acceptance, live Chromium browser acceptance and safety gate
verification are GREEN; the only remaining YELLOW item is the environment-blocked
interactive live desktop input acceptance (locked/non-interactive Windows input
desktop) plus explicit user authorization before enabling real desktop/browser
gates in the user's own configuration. No code gap remains known.

| Area | Status | Evidence |
| --- | --- | --- |
| Desktop observation, grounding, control engine (`openjarvis.computer`) | **GREEN** | 211 tests passed; live read-only pytest + CLI VERIFIED |
| Desktop safety, approvals, receipts, redaction | **GREEN** | safety/engine/CLI/security suites passed |
| Browser backend and browser intelligence | **GREEN** | 430 passed, 1 skipped (symlink); 54 real Chromium live tests passed |
| Configuration gates (desktop/browser opt-in) | **GREEN** | deny-by-default verified; `config set` warning + path tests passed |
| Mission 11 / 12 / 13 / 16 integration and regressions | **GREEN** | 386 + 125 + 1084 tests passed |
| Desktop/browser loopback/local operations | **GREEN** | all tests use isolated temp homes/stores; real user config untouched |
| Live interactive desktop input E2E (Notepad type/menu/Save) | **YELLOW** | skipped by environment: window activation could not take foreground (foreground=590350); needs unlocked interactive desktop |
| Real user configuration enablement | **YELLOW (authorization, not code)** | gates correctly disabled by default; user must explicitly authorize and enable |

---

## 1. Initial condition (before this GREEN pass)

- Repository: `C:\Users\i7\AppData\Local\OpenJarvis\src`, Windows 11,
  Python 3.12.10 (`.venv`), uncommitted working tree.
- Pre-flight `git status --porcelain`: **680 entries** (saved to
  `C:\Users\i7\AppData\Local\Temp\oj_m15_initial_git_status.txt`). These are
  uncommitted/untracked changes from earlier missions and the browser/config
  work; all were preserved.
- Mission 15 implementation already present in the working tree:
  `src/openjarvis/computer/` (`models.py`, `safety.py`, `observer.py`,
  `planner.py`, `engine.py`, `store.py`, `integrations.py`, `__init__.py`),
  extended `src/openjarvis/cli/computer_cmd.py`, extended
  `src/openjarvis/tools/desktop.py`, and `tests/computer/` (204 tests passing,
  2 opt-in live tests skipped).
- Browser implementation already present in the working tree:
  `src/openjarvis/tools/browser.py`, `browser_intelligence.py`,
  `browser_axtree.py`, `browser_safety.py`, browser/config test additions, and
  `docs/design/2026-12-11-browser-integration-boundary.md`.
- Real configuration observation (read-only `jarvis computer status --json`):
  active config path resolved in this environment to
  `C:\Users\i7\.freecode\native\data\openjarvis\config.toml` (`present: false`,
  built-in defaults, nothing created);
  `tools.desktop.enabled = false` (gate disabled),
  `tools.browser.enabled = false` (gate disabled),
  desktop backend `windows-powershell` available with OCR, `simulated: false`,
  browser backend `playwright` available / initialized false, `simulated: false`,
  confirmation enforced.
- Legacy `C:\Users\i7\.openjarvis\config.toml` exists (590 bytes, last modified
  2026-12-17) and was not modified.
- Known pre-existing unrelated test baseline failures from the prior report
  (not introduced by this pass, not re-run in the focused GREEN pass):
  `tests/cli/test_chat_cmd.py::TestVoiceInput::test_tts_backend_is_cached_for_the_chat_session`
  and
  `tests/observability/test_runtime_status.py::test_untrusted_fields_are_not_executed_or_followed`.
- Windows session limitation observed before and during this pass:
  the production backend's `activate_window` could not take the foreground for
  interactive input (prior pass `foreground=0`; this pass `foreground=590350`
  with `activated: false`), so the opt-in interactive Notepad E2E cannot be
  completed in this session.

## 2. Architecture findings

1. **No parallel desktop subsystem.** `openjarvis.computer` is an additive
   orchestration/intelligence package wrapping the existing Mission 8.7
   `DesktopBackend`/`WindowsDesktopBackend`, `AppIntelEngine`, safe-interaction
   checks, verifiers, Mission 11 task service, Mission 12 context engine,
   Mission 13 evidence conventions and Mission 16 trust/confirmation rules.
2. **Observed vs inferred is explicit.** `DesktopObserver.observe()` emits
   `observed` items with `source` (`uia`/`ocr`) and `confidence`, and separate
   `inferred` classifications with basis; observation digests are computed from
   the real backend read. No fabricated elements, success or state.
3. **Deny-by-default gates are enforced in the real surfaces.** Desktop gate
   `tools.desktop.enabled` is checked by `desktop_tools_enabled` /
   `ComputerEngine`/`DesktopObserver` (fail-closed `ComputerAccessDisabled`)
   and by tool resolution (`cli/ask.py`, `cli/chat_cmd.py`, `cli/serve.py`,
   `agents/tool_resolver.py`, `tools/computer_routing.py`, `tools/builder.py`).
   Browser gate `tools.browser.enabled` is checked by `browser_tools_enabled`
   in the same resolution paths. `jarvis computer status` reports both gates as
   read-only.
4. **Safe interaction and approval remain intact.** Safety levels 0–3,
   allowlisted apps/shortcuts, canonicalized modifier order, blocked
   security/destructive/payment/credential operations, plan-hash-bound
   approvals, tamper detection, no auto-approve flags, stop-on-non-verified and
   no auto-resume of interrupted `EXECUTING` runs are implemented and tested.
5. **Browser backend is a real Playwright/Chromium backend with fail-closed
   boundaries.** Navigation validates SSRF before opening the browser and after
   arrival; click/type/fill are confirmation-gated and single-use bound;
   browser tools require `network:fetch` capability floor; screenshots respect
   allowed directories; evidence metadata carries contract id, timestamp,
   `text_length` and `text_sha256`, while `simulated` is constantly `False`.
   Live tests drive Chromium against hostile loopback fixtures (private-address
   redirect/link, no-op click, hanging endpoint) and passed.
6. **Mission 11/12/13/16 seams verified.** Mission 11 adaptation only accepts
   `APPROVED` tasks with no decided/executed/rejected actions, verifies
   `confirmation_binding`, maps only `desktop_*` and only inherits approval when
   every level-2 step is covered by approved actions. Mission 12 records
   verified completion once and idempotently with
   `provenance="verified_system"` and redacted text. Mission 13 evidence ref is
   audit-safe. Mission 16 confirmation is never bypassed and no typed text, OCR
   text or screenshots are persisted in receipts/history/context.
7. **Model/performance architecture untouched.** 4B default, 2B fast lane
   disabled by default, 9B explicit-only, no routing/quantization/offload/
   scheduler changes; Mission 15 adds no model latency. Mission 7H and Mission
   14 ownership areas were not modified.
8. **Safe configuration gap found and fixed.** `jarvis config set` resolved its
   target path from the import-time `DEFAULT_CONFIG_DIR` constant and gave no
   notice when enabling consequential computer-access gates. Both are now
   addressed (section 4).

## 3. Implemented changes in this GREEN pass

1. `src/openjarvis/cli/config_cmd.py`
   - `jarvis config set` now resolves the config path at call time via
     `OPENJARVIS_CONFIG` or `get_config_path()`, so it always writes the file
     the loader reads even when `OPENJARVIS_HOME`/`XDG_DATA_HOME` changed after
     import (this also fixed test isolation that previously could write to the
     wrong config file).
   - When a user explicitly sets `tools.desktop.enabled = true` or
     `tools.browser.enabled = true`, the CLI prints a warning naming the real
     surface and the exact config file path, and states that confirmation gates,
     capability floors and safety rules still apply. Disabling (`false`) and
     invalid values produce no enable warning; invalid booleans are still
     rejected without changing the file.
   - No enable/auto-approve command or flag was added; nothing changes the user's
     real configuration silently or automatically.
2. `tests/computer/test_config_gates.py` (new, 7 tests)
   - Defaults are disabled and read-only status does not create the home or
     config file.
   - Enabling desktop/browser via `config set` writes only the isolated temp
     file, warns, preserves existing keys and leaves confirmation enforced.
   - Disabling has no enable warning; invalid values leave the file unchanged.
   - Isolated CLI status JSON reports disabled gates and no created config.
   - Gate helpers require an exact boolean `True` (`"true"`, `"1"`, `1`,
     `[True]` are rejected).
3. `docs/architecture/OJ_MISSION_15_GREEN_FINAL_REPORT.md` (this report).
4. Verification harness hardening (scratch artifacts under
   `C:\Users\i7\AppData\Local\Temp\opencode\`, not repository files):
   `oj_m15_e2e.py` and `oj_m15_perf.py` now prefer ordinary titled windows
   (excluding volatile overlay windows) and try another candidate if a window
   vanishes before inspection. This was needed after the first live E2E run hit
   a transient `Project Llama Overlay` window (`hwnd:69984`) that disappeared
   before `inspect`; the harness change did not alter product code or fabricate
   any result.

## 4. Changed files (Mission 15 GREEN scope)

New in this pass:
- `tests/computer/test_config_gates.py`
- `docs/architecture/OJ_MISSION_15_GREEN_FINAL_REPORT.md`

Modified in this pass:
- `src/openjarvis/cli/config_cmd.py`

Mission 15 GREEN verified working-tree files (pre-existing from prior
implementation, preserved/extended as noted):
- `src/openjarvis/computer/__init__.py`, `models.py`, `safety.py`, `observer.py`,
  `planner.py`, `engine.py`, `store.py`, `integrations.py`
- `src/openjarvis/cli/computer_cmd.py`
- `src/openjarvis/tools/desktop.py`, `src/openjarvis/tools/desktop_safety.py`
- `src/openjarvis/tools/browser.py`, `browser_intelligence.py`,
  `browser_axtree.py`, `browser_safety.py`
- `src/openjarvis/core/config.py` (BrowserConfig/DesktopConfig deny-by-default
  fields; working-tree changes pre-existing)
- `tests/computer/*` (including `test_live_e2e.py`)
- `tests/cli/test_computer_run.py`
- `tests/tools/test_browser*.py`, `tests/tools/test_desktop*.py`,
  `tests/tools/desktop_fixtures.py`
- `tests/integration/test_phase6_browser_workflow.py`,
  `tests/integration/test_browser_intelligence_workflow.py`,
  `tests/integration/test_desktop_workflow.py`
- `docs/design/2026-12-11-browser-integration-boundary.md`
- `docs/architecture/OJ_MISSION_15_FINAL_REPORT.md`,
  `docs/architecture/OJ_MISSION_15_IMPLEMENTATION_STATUS.json`

Not modified: Mission 7H/Mission 14 ownership areas, voice code, model
routing/quantization/offload/scheduler policy, real user config files.

## 5. Desktop verification evidence (real backend + fixtures)

- **Real live backend capability** (read-only status): backend
  `windows-powershell`, available true, `ocr_available: true`,
  `simulated: false`, display observed 1536×864 in live observation.
- **Live read-only pytest** (`OPENJARVIS_RUN_LIVE_COMPUTER_E2E=1`):
  - `test_live_observation_windows_inspect_plans_verify_with_audit_safe_receipt`
    **passed** against the real desktop (live observe/windows/inspect plan,
    `simulated: false`, live OCR plan run, receipt reload and audit-safe checks).
  - `test_live_isolated_notepad_tab_e2e` **skipped** with reason:
    `live interactive input desktop is unavailable: window activation did not
    take the foreground (foreground=590350); this happens in locked or
    non-interactive Windows sessions`.
- **Live read-only CLI E2E through real `jarvis.exe`** (isolated temp home with
  `[tools.desktop] enabled = true`, `timeout_seconds = 10.0`; no input commands):
  - status: desktop enabled, backend `windows-powershell`, `simulated: false`.
  - observe: 7 visible windows, observed + inferred sections, real backend.
  - windows/inspect: inspected stable window `hwnd:68416` (`Grammarly`,
    `Superhuman.WebUI`) with structured observed fields/controls.
  - stored read-only plan (`observe` -> `windows` -> `inspect hwnd:68416`) ->
    `PLANNED`, level 0; run **VERIFIED** for all 3 actions
    (`simulated: false`, verifiers `mission15.observation_digest`,
    `mission15.windows_digest`, `mission15.inspect_digest`); CLI wall
    14,596.0 ms; receipt persisted and addressable by plan id; history listed
    plan and receipt; raw receipt audit-safe (no `elements`, `ocr_lines`, `png`).
- **Fixture verification**: 211 tests in `tests/computer` passed (2 opt-in live
  skipped by default), covering observed/inferred schema, grounding/ambiguity,
  wait-for-change, approval binding/tamper, level-3 blocking, cancellation,
  interrupt -> UNVERIFIED no-auto-resume, click/double-click/scroll/type/menu/
  shortcut/open-app verification, redaction, history/receipt lookup and CLI
  behavior. Fixture observations are explicitly `simulated: true` and are not
  claimed as real-hardware acceptance.

## 6. Browser verification evidence (real Chromium + fixtures)

- `jarvis computer status --json` (real env, read-only): browser backend
  `playwright`, available true, initialized false, `simulated: false`; gate
  `tools.browser.enabled = false` (opt-in, disabled by default).
- **Real Chromium live tests**: `tests/tools/test_browser_live.py` and
  `tests/tools/test_browser_intelligence_live.py` collected 54 tests and all
  **54 passed** (real Chromium against loopback hostile fixtures: private-address
  link/redirect refusal, no-op click honesty, timeout/never-answering endpoint,
  navigation/extract/screenshot/accessibility tree/search/form fill/click/type
  and post-action verification). No opt-in env gate was needed; Playwright and
  its Chromium are installed on this host.
- **Full browser/config baseline**:
  `tests/tools/test_browser.py`, `test_browser_axtree.py`,
  `test_browser_boundary.py`, `test_browser_fixtures.py`,
  `test_browser_intelligence.py`, `test_browser_intelligence_live.py`,
  `test_browser_live.py`, `tests/integration/test_phase6_browser_workflow.py`,
  `tests/integration/test_browser_intelligence_workflow.py`,
  `tests/core/test_config.py` -> **430 passed, 1 skipped, 7 warnings**
  (skip: filesystem does not permit creating symlinks).
- **Security boundaries verified**: browser tools require explicit
  `[tools.browser].enabled`; capability floor `network:fetch` is still enforced;
  confirmation is still required for click/type/fill (single-use, argument
  binding); SSRF pre/post checks remain; screenshot path confined to
  `allowed_dirs` + sensitive-name guard; browser evidence contains digests not
  page content in receipts; `browser_capability()` never reports simulated.
- **No changes to browser behavior were needed** in this pass; browser tests
  were executed fresh after the config CLI change.

## 7. Configuration gate and safe configuration behavior

Verified behavior:
- Defaults: `tools.desktop.enabled = false`, `tools.browser.enabled = false`.
- `jarvis computer status [--json]` is read-only: reports configuration path,
  present/missing, gates, backend capability and confirmation status; creates no
  directory or file; real user config was not changed.
- Agent/CLI tool resolution drops desktop and browser tools until the exact
  boolean gate is explicitly true (`tests/tools/test_desktop_intelligence.py`
  and `test_browser_intelligence.py` cover this).
- Direct Mission 15 engine/CLI use fails closed with `ComputerAccessDisabled`
  when desktop access is disabled.
- `jarvis config set tools.desktop.enabled true` / `tools.browser.enabled true`:
  writes only the resolved config file (isolated in tests), preserves existing
  keys, rejects invalid booleans without modifying the file, prints a clear
  warning naming the real surface and written path, and leaves confirmation
  enforcement on. No auto-approve or silent enable path exists.
- Isolated config tests run: `tests/computer/test_config_gates.py`,
  `tests/cli/test_config_set.py`, `tests/cli/test_config_cmd.py`,
  `tests/core/test_config.py` -> **114 passed**.

Exact remaining authorization is user-owned and intentionally NOT performed:
the real user config still has both gates disabled in the active config observed
in this session. Nothing in Mission 15 changed it.

## 8. Mission 11 / 12 / 13 / 16 integration verification

- Mission 11 adapter tests and Mission 11 task/service suites passed; only
  approved, not-yet-executed task plans adapt; bindings verified; approval
  inherited only when fully covered; `source_task_id` preserved.
- Mission 12 verified-progress recording is idempotent and uses
  `verified_system` provenance; no typed text in context facts.
- Mission 13 `receipt_evidence_ref` audit-safe reference verified in E2E and
  `tests/computer/test_integrations.py`.
- Mission 16 confirmation/safety suites passed (`tests/security`: 1084 passed,
  52 skipped).
- Regression results: `tests/tasks tests/context tests/ops tests/goals` ->
  **386 passed**; Mission 9.4/9.4.1 computer experience + Mission 9.1/computer
  tasks integration -> **125 passed**.

## 9. Exact tests and results (executed this pass)

Shared env: `PYTHONPATH` includes repo root and `src`;
`PYTHONDONTWRITEBYTECODE=1`; `HF_HUB_OFFLINE=1`; pytest flags
`-q --no-header -p no:cacheprovider --tb=short`; `tests/conftest.py` redirects
`OPENJARVIS_HOME` to a session temp directory. All tests used isolated temp
stores/homes/fixtures; no real desktop input or user config modification.

| Command / suite | Result |
| --- | --- |
| `tests\computer\test_config_gates.py tests\cli\test_config_set.py tests\cli\test_config_cmd.py tests\core\test_config.py` | **114 passed** (1 warning) |
| `tests\computer` (default) | **211 passed, 2 skipped** (opt-in live tests skipped) |
| `tests\computer\test_live_e2e.py` with `OPENJARVIS_RUN_LIVE_COMPUTER_E2E=1` | **1 passed, 1 skipped** (skip reason: activation did not take foreground, `foreground=590350`) |
| `tests\cli\test_computer_run.py tests\tools\test_desktop_backend_scripts.py tests\tools\test_desktop_intelligence.py tests\tools\test_desktop_live.py tests\integration\test_desktop_workflow.py` | **248 passed** |
| Browser/config baseline (10 files listed in section 6) | **430 passed, 1 skipped** (7 warnings; symlink skip) |
| `tests\tools\test_browser_live.py tests\tools\test_browser_intelligence_live.py` (live Chromium) | **54 passed** |
| `tests\tasks tests\context tests\ops tests\goals` | **386 passed** |
| `tests\security` | **1084 passed, 52 skipped** |
| `tests\observability\test_mission94_computer_experience.py tests\observability\test_mission941_readonly_status.py tests\orchestration\test_computer_tasks.py tests\orchestration\test_mission91_integration.py` | **125 passed** |

All executed tests above passed with zero failures.

## 10. E2E evidence

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_e2e.py`
Transcripts: `...\m15_e2e_transcript.txt` and `...\m15_e2e_transcript.json`
Final run output: **`CHECKS PASSED: 50`**, **`E2E_OK duration=49.66s checks=50`**.

- **Part A — deterministic fixture CLI E2E** (isolated temp home +
  `FixtureDesktopBackend`, all observations/actions marked fixture/simulated):
  status/observe/windows/inspect read-only; open Notepad plan -> run VERIFIED;
  inspect new Notepad field; structured type plan -> run VERIFIED with
  `desktop_type.field_readback` (`content_read_back_matched: true`) and public
  JSON omitting typed text; File menu navigate -> run VERIFIED with
  `desktop_click.state_digest`; consequential `click Save` plan ->
  `AWAITING_APPROVAL` and run refused with zero executed actions; cancel ->
  `CANCELLED` and run refused; separate explicit `approve` then Save run ->
  VERIFIED; history/receipt lookup and redaction checks; stored receipt contains
  no `ocr_lines`, `elements` or `png`; Mission 12 verified completion recorded
  once as `verified_system` without typed text; Mission 13 evidence ref
  audit-safe.
- **Part B — real live Windows desktop via real `jarvis.exe` (read-only)**:
  status enabled backend `windows-powershell`; observe real backend
  `simulated=False`, 7 windows, observed/inferred split; selected stable
  `hwnd:68416` (`Grammarly`) after skipping transient overlay windows; inspect
  returned structured fields/controls; read-only plan stored `PLANNED` level 0;
  plan run **VERIFIED** (`['VERIFIED', 'VERIFIED', 'VERIFIED']`, wall
  14,596.0 ms); receipt persisted/lookup by plan id; history lists plan and
  receipt; raw receipt audit-safe.
- **Opt-in live pytest**: read-only test passed; interactive Notepad test skipped
  with concrete activation failure evidence (see section 5).
- A first live E2E attempt failed only because the harness picked a transient
  overlay window that vanished before inspect; the harness was corrected to
  prefer ordinary titled windows and retry candidates, then rerun to the
  50/50 `E2E_OK` result above. No product behavior was changed to hide that
  failure.

## 11. Performance results (latest harness run)

Harness: `C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_perf.py`
Result: `...\perf_result.json`, generated 2026-12-21T12:54Z, Python 3.12.10,
Windows 11 10.0.26300. Fixture iterations 30; live iterations 3. No model/LLM
latency included.

Fixture (milliseconds):

| Operation | median | p95 | max |
| --- | ---: | ---: | ---: |
| observe (UIA) | 0.852 | 1.160 | 1.209 |
| observe + OCR | 0.946 | 1.329 | 1.348 |
| windows | 0.450 | 0.750 | 0.776 |
| inspect | 0.444 | 0.889 | 1.008 |
| plan (NL) | 3.906 | 6.806 | 25.484 |
| plan (structured) | 4.119 | 4.815 | 4.870 |

Fixture plan -> run -> verify receipts (median ms):

| Run | observe | grounding | action | verification | total | wall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| observe | 0.295 | 0.000 | 0.000 | 0.180 | 4.355 | 23.926 |
| open_app (notepad) | 0.340 | 0.000 | 0.010 | 0.190 | 4.285 | 24.368 |
| click Save (approved) | 0.200 | 0.020 | 0.395 | 0.160 | 4.265 | 24.673 |
| type_text | 0.205 | 0.020 | 0.435 | 0.010 | 4.150 | 22.890 |

Live Windows desktop, read-only (`windows-powershell`, 3 iterations):

| Operation | median | p95 | max |
| --- | ---: | ---: | ---: |
| observe (UIA) | 1388.194 | 1500.020 | 1500.020 |
| observe + local OCR | 3131.428 | 3293.471 | 3293.471 |
| windows | 1291.952 | 1514.349 | 1514.349 |
| inspect | 2021.123 | 2353.287 | 2353.287 |

Live read-only plan run in this harness run: status **UNVERIFIED**, wall
6538.296 ms (observe 6483.34 ms, verification 2127.01 ms, total 6506.03 ms).
This is honest behavior, not a hidden failure: the single-shot plan's `observe`
step re-observes and requires an exact observation digest match; while the live
desktop changed between the read and verification re-read, the engine correctly
reported UNVERIFIED and cancelled later steps instead of claiming success. The
read-only plan verified in the CLI E2E run above (14,596.0 ms) when the desktop
state matched, and the prior perf run also produced an UNVERIFIED result when
the desktop changed. Fixture performance numbers isolate the Mission 15 layer;
live numbers are dominated by per-call PowerShell/UIA startup. No model latency
was measured or changed.

## 12. Security verification summary

- Desktop/browser access deny-by-default at config and tool-resolution layers;
  read-only status never creates files; engine/CLI fail closed when disabled.
- Explicit plan approval bound to plan hash and step bindings; tampered plans ->
  BLOCKED; level-3 sensitive/destructive/credential/payment/security operations
  blocked; no auto-approve/confirmation bypass; unknown/interrupted runs never
  auto-resumed.
- Receipts/history/public plans/context omit typed text, OCR text and
  screenshots; executable plans redact in public output; Mission 13 evidence
  reference audit-safe; Mission 12 context creation only for fully verified
  plans, idempotent, redacted.
- Browser: capability floor `network:fetch`, pre/post SSRF checks, confirmation
  on side-effecting click/type/fill, screenshot path guard, real-Chromium
  fail-closed tests against hostile loopback fixtures.
- Failures remain honest: `UNVERIFIED` is reported when live state changes
  between observation and verification; fixture/real/simulated flags are
  preserved; no fabricated success or elements.
- Working-tree isolation preserved: no git history mutation; no staged/
  committed/pushed changes; no destructive operations; real user profile and
  config untouched.

## 13. Known limitations and remaining acceptance items

1. **Interactive live desktop input E2E remains unverified in this session.**
   Window activation did not take the foreground (`foreground=590350`,
   `activated=false`), consistent with a locked/non-interactive Windows session.
   The test is opt-in (`OPENJARVIS_RUN_LIVE_COMPUTER_E2E=1`) and skips with that
   exact reason; all fixture and live read-only/observation/planning/verification
   paths passed. Run it on an unlocked interactive desktop to complete this item.
2. **Real user authorization for gates.** Real desktop/browser gates are
   correctly disabled by default. Enabling them in the user's own config is an
   explicit user action; Mission 15 did not and must not silently enable them.
3. **Strict live observation digest verification.** `observe`/`windows`/`inspect`
   plan verification requires an exact fresh re-observation digest match. On a
   changing live desktop (animations, transient overlays) this can honestly
   produce `UNVERIFIED` (as seen in the perf harness run) even though the read
   itself succeeded; this is conservative behavior, documented rather than
   loosened.
4. **Fixture results are simulated**, not real-hardware acceptance; OCR/UIA
   quality depends on host exposure and local OCR; screenshots alone are never
   proof.
5. **Pre-existing unrelated baseline failures** from before this pass remain
   (chat TTS cache test and runtime-status untrusted-field test); not touched or
   hidden.
6. **Interactive/product scope** remains harmless allowlisted apps/actions;
   typed text is single-line; arbitrary apps, paths, shells, credentials,
   payments, destructive/security operations are blocked by design.
7. **Live interactive Notepad content safety:** prior mission's early probe
   briefly launched Notepad with restored user tabs but delivered no input and
   modified no user data; no interactive input was attempted in this pass.

## 14. Exact user acceptance steps

Run from `C:\Users\i7\AppData\Local\OpenJarvis\src` in Windows PowerShell, on an
unlocked interactive desktop.

```powershell
# Shared test environment (isolated temp home is provided by tests/conftest.py)
$env:PYTHONPATH='C:\Users\i7\AppData\Local\OpenJarvis\src;C:\Users\i7\AppData\Local\OpenJarvis\src\src'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:HF_HUB_OFFLINE='1'

# 1. Re-run Mission 15 suite (expect: 211 passed, 2 skipped)
.venv\Scripts\python.exe -m pytest tests\computer -q --no-header -p no:cacheprovider --tb=short

# 2. Complete the interactive live-notepad acceptance on an unlocked desktop
#    (expect: 2 passed; on a locked session: 1 passed, 1 skipped with reason)
$env:OPENJARVIS_RUN_LIVE_COMPUTER_E2E='1'
.venv\Scripts\python.exe -m pytest tests\computer\test_live_e2e.py -q --no-header -p no:cacheprovider --tb=short -rs
Remove-Item Env:OPENJARVIS_RUN_LIVE_COMPUTER_E2E

# 3. Re-run browser baseline and real Chromium live tests (expect green)
.venv\Scripts\python.exe -m pytest tests\tools\test_browser.py tests\tools\test_browser_axtree.py tests\tools\test_browser_boundary.py tests\tools\test_browser_fixtures.py tests\tools\test_browser_intelligence.py tests\tools\test_browser_intelligence_live.py tests\tools\test_browser_live.py tests\integration\test_phase6_browser_workflow.py tests\integration\test_browser_intelligence_workflow.py tests\core\test_config.py -q --no-header -p no:cacheprovider --tb=short

# 4. Re-run safety/config/CLI and integration suites
.venv\Scripts\python.exe -m pytest tests\computer\test_config_gates.py tests\cli\test_config_set.py tests\cli\test_config_cmd.py tests\cli\test_computer_run.py tests\security -q --no-header -p no:cacheprovider --tb=short

# 5. Re-run E2E and performance harnesses
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_e2e.py
.venv\Scripts\python.exe C:\Users\i7\AppData\Local\Temp\opencode\oj_m15_perf.py

# 6. Inspect read-only computer status (shows active config path and gates)
.venv\Scripts\jarvis.exe computer status --json
```

Explicit, opt-in real-user authorization (only when you want real tools enabled;
choose the exact config file printed by your own `jarvis computer status` —
in this session the active path was
`C:\Users\i7\.freecode\native\data\openjarvis\config.toml`, currently missing;
the legacy file `C:\Users\i7\.openjarvis\config.toml` was not modified):

```powershell
# Preferred explicit CLI path; it warns and prints the exact file written:
.venv\Scripts\jarvis.exe config set tools.desktop.enabled true
# Or only browser automation:
.venv\Scripts\jarvis.exe config set tools.browser.enabled true
# Before trusting these gates, review:
.venv\Scripts\jarvis.exe computer status --json
# To disable again:
.venv\Scripts\jarvis.exe config set tools.desktop.enabled false
.venv\Scripts\jarvis.exe config set tools.browser.enabled false
```

Manual smoke on a disposable isolated temp home (never the real profile):

```powershell
$tmp = Join-Path $env:TEMP ("oj-m15-green-smoke-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
[System.IO.File]::WriteAllText((Join-Path $tmp 'config.toml'), "[tools.desktop]`nenabled = true`ntimeout_seconds = 10.0`n")
$env:OPENJARVIS_HOME = $tmp
.venv\Scripts\jarvis.exe computer status --json
.venv\Scripts\jarvis.exe computer observe --json
.venv\Scripts\jarvis.exe computer windows --json
```

## 15. Git status and preservation

- Pre-flight status snapshot (680 entries):
  `C:\Users\i7\AppData\Local\Temp\oj_m15_initial_git_status.txt`.
- End-of-test status snapshot before this report:
  `C:\Users\i7\AppData\Local\Temp\oj_m15_green_final_git_status.txt`, also
  **680 entries** and identical to the initial snapshot (the new test file is
  inside the already-untracked `tests/computer/` directory; `config_cmd.py`
  was already a modified working-tree file). After adding this report the
  snapshot
  `C:\Users\i7\AppData\Local\Temp\oj_m15_green_final_git_status_after_report.txt`
  has **681 entries** (the new untracked report); the working tree remains
  uncommitted.
- No reset/clean/checkout/restore/destructive delete/stage/commit/push was run.
- All user/prior-mission changes were preserved; real user configuration
  (`C:\Users\i7\.openjarvis\config.toml`, active missing config path) was not
  modified; tests and harnesses used disposable temp homes/stores.
- Scratch artifacts remain under
  `C:\Users\i7\AppData\Local\Temp\opencode\` (`oj_m15_e2e.py`, transcripts,
  `oj_m15_perf.py`, `perf_result.json`).

## 16. Truthful status determination

- **GREEN** for: Mission 15 core implementation and architecture; desktop
  observe/ground/plan/approve/run/verify/receipt behavior on fixtures and live
  read-only desktop; browser backend with real Chromium live tests; safety,
  approvals, redaction, configuration deny-by-default gates and safe
  configuration behavior; Mission 11/12/13/16 integration and security
  regressions; all executed tests (zero failures); E2E 50/50 checks and
  performance harness executed.
- **YELLOW** only for: interactive live desktop input acceptance (blocked by
  locked/non-interactive Windows input desktop; opt-in test skipped with exact
  evidence) and user authorization to enable real desktop/browser gates in the
  user's own config (intentionally not performed). These are environment/user
  acceptance items, not known code gaps.

Machine-readable summary:

```json
{
  "mission": "OJ-MISSION-15",
  "report": "OJ_MISSION_15_GREEN_FINAL_REPORT",
  "date": "2026-12-21",
  "overall_status": "YELLOW",
  "component_status": {
    "desktop_core": "GREEN",
    "desktop_live_readonly": "GREEN",
    "desktop_live_interactive_input": "YELLOW_BLOCKED_ENVIRONMENT",
    "browser_backend_live_chromium": "GREEN",
    "configuration_gates_and_safe_config": "GREEN",
    "mission11_12_13_16_integrations": "GREEN",
    "security": "GREEN"
  },
  "tests": {
    "config_gates_config": {"passed": 114},
    "mission15_default": {"passed": 211, "skipped": 2, "failed": 0},
    "live_opt_in": {"passed": 1, "skipped": 1, "skip_reason": "activation did not take foreground (foreground=590350)"},
    "desktop_focused": {"passed": 248},
    "browser_baseline": {"passed": 430, "skipped": 1},
    "browser_live_chromium": {"passed": 54},
    "tasks_context_ops_goals": {"passed": 386},
    "security": {"passed": 1084, "skipped": 52},
    "mission94_91_integration": {"passed": 125}
  },
  "e2e": {
    "checks_passed": 50,
    "status": "E2E_OK",
    "duration_seconds": 49.66,
    "fixture_cli": "passed (simulated fixture backend)",
    "live_readonly_cli": "passed VERIFIED (hwnd:68416, wall 14596.0 ms)",
    "live_interactive_pytest": "skipped environment-blocked"
  },
  "performance": {
    "fixture_observe_uia_median_ms": 0.852,
    "fixture_plan_nl_median_ms": 3.906,
    "live_observe_uia_median_ms": 1388.194,
    "live_observe_ocr_median_ms": 3131.428,
    "live_readonly_plan_run_status": "UNVERIFIED due to changed live observation digest",
    "live_readonly_plan_run_wall_ms": 6538.296,
    "model_latency_included": false
  },
  "remaining_user_steps": [
    "unlock an interactive Windows desktop and run OPENJARVIS_RUN_LIVE_COMPUTER_E2E=1 pytest tests/computer/test_live_e2e.py",
    "explicitly authorize enabling tools.desktop.enabled / tools.browser.enabled in the user's own config if real tools are wanted"
  ],
  "working_tree": {
    "uncommitted": true,
    "preflight_entries": 680,
    "changes_this_pass": ["src/openjarvis/cli/config_cmd.py", "tests/computer/test_config_gates.py", "docs/architecture/OJ_MISSION_15_GREEN_FINAL_REPORT.md"],
    "staged_committed_pushed": false,
    "user_config_modified": false
  }
}
```
