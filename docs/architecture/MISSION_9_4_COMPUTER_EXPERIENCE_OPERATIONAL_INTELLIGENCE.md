# Mission 9.4 - Jarvis Computer Experience and Operational Intelligence

Date: 2026-12-20
Repository: `C:\Users\i7\AppData\Local\OpenJarvis\src` (branch `main`, HEAD
`debe66644223943788c843e1c5341b3e421c9f10`, unchanged; nothing staged or
committed)
Verdict: **ACCEPTED for the audit and user-facing CLI presentation scope**, with
the residual gaps listed in section 8.

This mission made the existing computer intelligence understandable and
observable. It added a read-only presentation layer and CLI surface derived from
actual orchestration data, receipts, tool specs and configuration. It did not
create a new runtime status transport, invent telemetry or progress, expose
OCR/page/file content or credentials, or change model routing, GPU offload or
streaming behaviour.

## 1. Constraints respected

| Constraint | How it was preserved |
|---|---|
| All displayed task states come from actual orchestration data | `computer_experience.py` accepts only the nine real `ComputerTaskState` values. Missing, lowercase/unrecognized or corrupt values become `UNKNOWN` with an explanation; `verified` requires task state `VERIFIED` **and** `completion.verified is True`. |
| Mission 7H per-component atomic JSON status snapshots | No status file is written and no second transport exists. `status_transport` reports the approved direction and `implemented: false`; the command reads live config and static backend capability probes only. |
| No invented telemetry, progress or verification | The presentation module contains no progress estimate, percentage or synthetic health. Receipt state `verified` requires both `execution_status=succeeded` and `verification_status=verified`. |
| Do not expose OCR content, credentials, sensitive text or internal secrets | Step `content_preview` is never rendered; only `external_output_withheld` and its character count are shown. Observations show only a count. Provenance/confirmation use an allowlist of keys. Free text goes through `redact_text`, plus a local `--token value` style redaction; secrets are never included. |
| Do not modify integration-owned files without Agent 1 coordination | None of the Mission 9.1 integration-owned files were touched: `MISSION_9_1_*.md`, `tests/orchestration/test_mission91_integration.py`, `tools/__init__.py`, `orchestration/__init__.py`. `computer_tasks.py` and `test_computer_tasks.py` (Mission 9.0/9.3 owner) were also not edited. |
| Preserve streaming performance and existing model routing | No engine, agent, router, streaming or frontend code was modified. |

## 2. Audit findings (tasks 1-10)

| # | Area | Finding |
|---|---|---|
| 1 | Task-status presentation | `ComputerTaskState` and `ComputerTaskResult.to_dict()` hold all nine states, transitions, step execution/verification statuses and receipts, but there was **no user-facing surface** to render them: no CLI command existed for computer tasks, and the chat frontend had no computer-task state model. |
| 2 | Confirmation prompts | CLI asks with `click.confirm(..., default=False)` (`cli/ask.py`) or `[y/N]` (`cli/chat_cmd.py`); `ToolExecutor` (`tools/_stubs.py`) + `security/confirmation.py` enforce single-use, digest-bound approvals with default deny and refusal messages. Prompt text existed, but capability/confirmation metadata was not visible when inspecting a tool. |
| 3 | Operation receipts | `core/execution.py` mints receipts (`succeeded/failed/blocked`, `verified/verification_failed/not_verified`, confirmation id, provenance); `core/history.py` persists them. The chat `XRayFooter` already separates verified / executed-not-verified / verification-failed / blocked / failed and truncates confirmation ids. CLI had summary counts in `_format_orchestration` but no readable per-receipt presentation and no failure-category explanations. |
| 4 | Desktop/browser configuration | `[tools.desktop]` and `[tools.browser]` are opt-in, deny-by-default; fields exist in `core/config.py`, but no command showed both the configured values and their effective gate together. |
| 5 | Backend availability reporting | `desktop_status` / `browser_status` tools and `desktop.capability()` / `browser_capability()` report real availability (including explicit `simulated`), but a user had to know to run those tools; `jarvis tool inspect` showed only name/description/category/parameters. |
| 6 | Misleading or simulated progress | `cli/ask.py` `console.status("Generating...")` is a real in-flight status, not synthetic progress. `cli/gui_cmd.py` sleeps are real polling waits for port/process readiness. `cli/dashboard.py` "checking..." placeholders are replaced immediately by real config values. `XRayFooter` `~N thinking` is an explicitly marked token *estimate* inferred from usage, not measured telemetry; left unchanged. No fabricated progress indicator was added. |
| 7 | Lifecycle reporting | Implemented `summarize_task` / `format_task_summary` and `jarvis computer task <result.json>` rendering state, explanation, verified gate, completion summary, steps (execution/verification/confirmation/stale/withheld output), transitions, receipts and UNKNOWN reasons from real `ComputerTaskResult.to_dict()` data. |
| 8 | Receipt presentation | Implemented `summarize_receipt` / `format_receipts` and `jarvis computer receipts` (strictly read-only over existing `history.db`, redacted) with derived presentation state, confirmation id prefix, verification receipt id, provenance allowlist and failure explanations. |
| 9 | Capability and permission visibility | `jarvis computer status` lists every browser/desktop tool with required capabilities, confirmation requirement and effective `[tools.*].enabled` gate; `jarvis tool inspect` now shows `Required capabilities`, `Confirmation` and `Configuration gate` for computer tools. |
| 10 | Failure and UNKNOWN explanations | Every one of the nine states has a plain-language explanation; failure categories (`timeout`, `invalid_input`, `permission_denied`, `tool_unavailable`, `verification_mismatch`, `dependency_failed`, `process_interrupted`, `tool_error`, `unknown`) are explained; UNKNOWN payloads/steps/stale observations/incomplete receipts produce explicit `UNKNOWN / unresolved explanations`. |

## 3. Files

New files (untracked, not staged):

- `src/openjarvis/observability/computer_experience.py` - pure presentation and
  read-only collectors (task states, failure/UNKNOWN explanations, receipt
  presentation, redaction allowlists, tool capability rows, computer status,
  read-only recent receipts).
- `src/openjarvis/cli/computer_cmd.py` - `jarvis computer` group (`status`,
  `task`, `receipts`), all read-only.
- `tests/observability/test_mission94_computer_experience.py` - 24 deterministic
  offline tests.
- `docs/architecture/MISSION_9_4_COMPUTER_EXPERIENCE_OPERATIONAL_INTELLIGENCE.md`
  - this report.

Modified files (only the Mission 9.4 hunks; pre-existing dirty-tree changes were
left untouched):

- `src/openjarvis/cli/__init__.py` - imports and registers `computer`.
- `src/openjarvis/cli/tool_cmd.py` - `tool inspect` shows required capabilities,
  confirmation requirement/policy and browser/desktop configuration gate.

No integration-owned files, orchestration files, engine/agent files or frontend
files were modified.

## 4. Task state contract

| State | User-visible explanation |
|---|---|
| `PLANNED` | A plan exists. Nothing has been authorized, executed or verified yet. |
| `AUTHORIZATION_REQUIRED` | Waiting for explicit user approval for the gated action; nothing changed yet. |
| `AUTHORIZED` | Approval was recorded for this specific action. Execution has not started and the effect is not yet known. |
| `RUNNING` | A step is executing now. No outcome or verification exists yet. |
| `VERIFYING` | Execution returned a result; independent verification has not finished. |
| `VERIFIED` | Every planned step executed and was independently verified. This is the only state that means the task succeeded. |
| `BLOCKED` | Stopped safely by a capability, permission, ambiguity, dependency or policy guard. The guarded action was not completed; no unverified retry was made. |
| `FAILED` | An executed action reported failure or failed verification. |
| `UNKNOWN` | The outcome could not be determined or independently verified. Jarvis does not auto-resume an UNKNOWN task. |

Consistency check: `REQUIRED_TASK_STATES` equals the values of
`ComputerTaskState` (order of declaration differs for `BLOCKED`/`FAILED`; the
set is identical, asserted in tests).

## 5. Usage

```text
jarvis computer status [--json]        # config, backend availability, gates, tools, states
jarvis computer task <result.json>     # render ComputerTaskResult.to_dict() lifecycle
jarvis computer receipts [--limit N] [--json]   # read-only redacted history.db receipts
jarvis tool inspect <tool>             # now includes capabilities/confirmation/config gate
```

## 6. Terminal evidence (captured 2026-12-20, isolated `OPENJARVIS_HOME`)

`jarvis computer status` (abridged):

```text
Computer intelligence status (read-only)
Desktop access: disabled ([tools.desktop].enabled = false)
Desktop backend: windows-powershell; available: yes; OCR available: yes; mode: real backend
Desktop limits: 1920x1080; OCR configured: enabled; timeout: 15.0s
Browser access: disabled ([tools.browser].enabled = false)
Browser backend: playwright; available: yes; initialized: no; mode: real backend
Browser settings: headless=yes; timeout=30000ms; viewport=1280x720; search template configured=no
Confirmation: enforced=yes; default answer=deny; single-use=yes
  Consequential tools require explicit approval; a missing, denied or expired answer refuses the call.
Computer tools:
  - browser_click [browser]: capabilities network:fetch; requires_confirmation=yes; config gate=disabled
  ...
  - desktop_activate [desktop]: capabilities system:admin; requires_confirmation=yes; config gate=disabled
  ...
Task states: PLANNED, AUTHORIZATION_REQUIRED, AUTHORIZED, RUNNING, VERIFYING, VERIFIED, BLOCKED, FAILED, UNKNOWN
Status transport: per-component atomic JSON status snapshots (Mission 7H Option A); implemented=no
  No runtime status publisher exists yet. This view is derived from live configuration and read-only backend capability probes; it writes no status file and is not a competing transport.
```

`jarvis computer task` with an UNKNOWN payload containing `content_preview`
`OCR-PRIVATE-TEXT` and `--token secret-value` (abridged; neither secret appears):

```text
Task demo-1
Goal: Open report
State: UNKNOWN - The outcome could not be determined or independently verified. Jarvis does not auto-resume an UNKNOWN task.
Verified: no
Steps: 1 total, 1 completed, 0 verified, 0 blocked, 0 failed, 1 unknown
Steps:
  1. [UNKNOWN] document.open via desktop_activate (execution succeeded, verification not_verified)
     Meaning: The outcome could not be determined or independently verified. Jarvis does not auto-resume an UNKNOWN task.
     Failure: No reliable classification was available for the failure. Detail: read-back could not be confirmed
     Confirmation: abcdef123456 (approved)
     Observation: stale (may not match current screen)
     Output: external content withheld (16 chars)
Operation receipts:
  Op op-demo- [executed_not_verified] desktop_activate --token [REDACTED]
    Meaning: Executed and returned success, but no independent check confirmed the effect.
    Confirmation: abcdef123456
UNKNOWN / unresolved explanations:
  - Task outcome is unknown: a step's effect could not be independently verified.
  - Step 1 outcome is UNKNOWN: read-back could not be confirmed
  - At least one step used a stale observation; its evidence may not describe the current screen.
```

`jarvis computer receipts` against an absent `history.db`:

```text
Operation receipts (read-only)
Source: not_present
Detail: database file does not exist
No operation receipts recorded yet.
```

`jarvis tool inspect desktop_status` (excerpt):

```text
desktop_status
  Name: desktop_status
  Category: desktop
  Required capabilities: system:admin
  Configuration gate: [tools.desktop].enabled = false (disabled)
  Confirmation: not required
```

No screenshots were produced because no frontend/UI files were changed.

## 7. Tests and verification

Commands run with
`.\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider --basetemp <temp> -q <targets>`:

| Run | Targets | Result |
|---|---|---|
| New + adjacent | `tests/observability/test_mission94_computer_experience.py`, `tests/cli/test_tool_cmd.py`, `tests/cli/test_observability_cmd.py` | 48 passed |
| Focused regressions | `tests/observability`, `tests/cli/test_ask_orchestration_surface.py`, `tests/cli/test_workspace_cmd.py`, `tests/orchestration/test_mission91_integration.py`, `tests/orchestration/test_computer_tasks.py` | 175 passed |
| Broad CLI + security | `tests/cli`, `tests/security/test_capabilities.py` | 1168 passed, 5 skipped |

The Mission 9.4 tests cover: nine-state equality with `ComputerTaskState`;
per-state explanations; missing/unrecognized state converted to UNKNOWN;
verified-gate disagreement detection; OCR/external content withholding and
credential redaction (`sk-...`, `password=`, `--token value`); confirmation id
truncation and argument stripping; provenance allowlist; receipt presentation
states and failure explanations; status JSON/human output including simulated
backend labelling and unknown-backend failure; task CLI valid/invalid input;
read-only receipts (`history.db` byte-for-byte unchanged, missing home not
created); `tool inspect` capability/confirmation/gate output; command
registration.

Git state at completion: HEAD unchanged (`debe6664...`), nothing staged, no
integration-owned or orchestration files edited.

## 8. Residual gaps and risks

1. **Chat frontend** - `XRayFooter` already presents receipt states honestly
   (verified / executed-not-verified / verification-failed / blocked / failed,
   confirmation id prefix, provenance), but the frontend has no computer-task
   lifecycle payload/type, so the nine-state task view is CLI-only. Wiring it
   into chat needs a server/agent metadata contract, which is outside this
   mission's file scope and was not invented.
2. **No persisted computer-task history** - `jarvis computer task` renders a
   `ComputerTaskResult.to_dict()` JSON file (or stdin-equivalent saved payload)
   because orchestration results are not persisted anywhere yet. UNKNOWN tasks
   are still never auto-resumed.
3. **Mission 7H publisher** - per-component atomic JSON snapshots remain the
   approved direction only (`MISSION_7H1_STATUS_SPECIFICATION.md`); no publisher
   exists and none was added. `computer status` reports this explicitly.
4. **`load_config()` side effect** - resolved in Mission 9.4.1 (see
   `MISSION_9_4_1_READONLY_STATUS_HARDENING.md`): `computer status` now uses
   `load_config(create_dir=False)`, reads tool specs without constructing tool
   objects, and creates no home directory, config file or other artifact.
   `computer receipts` itself creates nothing (asserted in tests).
5. **`XRayFooter` `~N thinking`** - an explicitly approximate token estimate
   derived from usage, not measured telemetry; left unchanged to avoid frontend
   behaviour changes.
6. **Desktop backend availability on non-Windows/no-PowerShell** - reported as
   `unavailable` via the existing `UnavailableDesktopBackend`; `computer status`
   passes that through rather than guessing.
