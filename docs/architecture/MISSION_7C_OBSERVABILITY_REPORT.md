# Mission 7C — Observability & Diagnostics Report

**Final verdict: PARTIALLY COMPLETE**

The read-only observability and diagnostics layer is implemented, tested, and
verified in isolation. It reuses existing stores and `EventBus` via
subscription only. Live integration points into Supervisor Core and Recovery
Engine remain optional providers because those runtime surfaces are being
developed by concurrent agents; this report does **not** claim full Mission 7
integration.

## 1. Scope and repository safety

- Baseline captured before work:
  - branch `main`, HEAD `debe66644223943788c843e1c5341b3e421c9f10`
  - `git status --porcelain=v1`: 587 paths (328 modified, 259 untracked,
    0 staged, 0 stashes)
  - saved at `C:\Users\i7\AppData\Local\Temp\opencode\mission7c_baseline_status.txt`
- Concurrent-agent files identified and left untouched: `src/openjarvis/core/verification.py`,
  `src/openjarvis/cli/doctor_cmd.py`, `src/openjarvis/tools/code_interpreter.py`,
  `src/openjarvis/tools/docker_shell_exec.py`, `src/openjarvis/tools/shell_exec.py`,
  and recent tests/speech/recovery/design files.
- No existing file was edited or overwritten. No reset/clean/stash/revert/commit/push
  was performed. No downloads or installs were performed.
- Strict exclusions respected: Supervisor Core, Recovery Engine, ActionRecord
  schema, idempotency implementation, EventBus shared contracts, model config,
  STT/TTS, wake thresholds, GPU settings, and Windows settings were not modified.

### Git state before and after

| State | Paths in `git status --porcelain=v1` | Notes |
| --- | --- | --- |
| Before | 587 (328 modified, 259 untracked) | baseline file listed above |
| After | 590 (328 modified, 262 untracked) | delta is exactly 3 untracked entries: new `src/openjarvis/observability/`, new `tests/observability/`, and this report |

Removed paths versus baseline: none. Tracked diff in the new observability paths:
none (all files are new and untracked). No commits were created.

## 2. Files added (exact)

Source package `src/openjarvis/observability/`:

1. `src/openjarvis/observability/__init__.py` — public exports.
2. `src/openjarvis/observability/redaction.py` — structured redaction, bounded
   JSON-safe conversion, inline credential stripping.
3. `src/openjarvis/observability/events.py` — diagnostic event schema,
   bounded thread-safe in-memory log, subscription-only `EventBus` adapter.
4. `src/openjarvis/observability/readonly.py` — SQLite URI `mode=ro` query
   helper that never creates files/directories or changes schema/WAL mode.
5. `src/openjarvis/observability/performance.py` — bounded read-only
   performance and resource summary over existing telemetry.
6. `src/openjarvis/observability/snapshot.py` — unified read-only health
   snapshot and optional probe adapters.
7. `src/openjarvis/observability/diagnostics.py` — user-visible plain-language
   diagnostics and event line formatting.

Tests `tests/observability/`:

1. `tests/observability/test_redaction.py`
2. `tests/observability/test_events.py`
3. `tests/observability/test_snapshot.py`
4. `tests/observability/test_diagnostics.py`
5. `tests/observability/test_performance.py`

Report:

- `docs/architecture/MISSION_7C_OBSERVABILITY_REPORT.md` (this file)

## 3. Implemented features

### 3.1 Structured diagnostic events

`DiagnosticEventType` covers every required category:

- component startup / shutdown (`component_startup`, `component_shutdown`)
- health changes (`health_changed`)
- task lifecycle transitions (`task_state_changed`)
- action execution (`action_started`, `action_completed`, `action_failed`,
  `action_cancelled`)
- verification outcomes (`verification_outcome`)
- recovery attempts and outcomes (`recovery_attempt`, `recovery_outcome`)
- retry exhaustion (`retry_exhausted`)
- cancellation requests (`cancellation_requested`)
- orphan operations (`orphan_operation`)
- unknown outcomes (`unknown_outcome`)
- resource availability (`resource_availability`)
- model availability (`model_availability`)
- runtime errors (`runtime_error`)
- security events (`security_event`, for existing security bus events)

`DiagnosticEvent` schema:

| Field | Type | Notes |
| --- | --- | --- |
| `event_type` | `DiagnosticEventType` (serialized string) | required |
| `timestamp` | float | finite fallback to current time only for timestamp, never an identifier |
| `severity` | `info` / `warning` / `error` / `critical` | default `info` |
| `message` | string | redacted and bounded (300 chars) |
| `session_id` | string | included only when supplied |
| `turn_id` | string | included only when supplied |
| `action_id` | string | included only when supplied |
| `event_id` | string | included only when supplied; never generated |
| `component_id` | string | included only when supplied |
| `details` | JSON-safe mapping | recursively redacted/bounded at construction |
| `source` | string | optional origin label |

- `to_dict()` omits missing identifiers rather than emitting empty or invented
  values; `to_json()` uses `allow_nan=False`.
- `DiagnosticEventLog` is a bounded, lock-protected in-memory window
  (default max 1000 events), with isolated observer callbacks, filtering by
  type/severity, `errors()`, and total-recorded counter.
- `EventBusDiagnosticAdapter` subscribes to a mapped subset of existing
  `EventType` values on any supplied `EventBus`; it never publishes, mutates,
  or replaces bus contracts. `TOOL_CALL_END`/`INFERENCE_END` with
  `success=False` or an error map to `action_failed` / `error`. Conversion
  failures are swallowed so the publisher is never broken.

### 3.2 Unified read-only health snapshot

`HealthSnapshot` and `HealthSnapshotBuilder` aggregate:

- supervisor status and recovery status from optional read-only providers
  (value, mapping, object with common status attributes/`to_dict()`, or
  zero-argument callable); absent providers yield `unknown` with a detail
  explaining status is not verified;
- active/failed/degraded components from the built-in `supervisor`,
  `recovery`, `model_runtime`, plus optional extra components;
- active tasks derived from recent non-terminal history receipts or optional
  `active_tasks` provider;
- pending approvals counted/listed from existing `approvals.db`
  (`pending_actions`, safe columns only; no description/payload/permission
  key);
- unknown outcomes from receipts where execution succeeded but verification is
  neither `verified` nor `verification_failed`, plus optional
  `unknown_outcomes` provider;
- orphan operations from non-terminal receipts older than
  `orphan_age_seconds` (default 300s), plus optional `orphan_operations`
  provider;
- recent errors from failed history receipts, blocking/alerting audit events
  (safe columns only), optional `recent_errors` provider, and recent
  `DiagnosticEventLog` error/critical events;
- model availability from the existing `ModelHealthRegistry.snapshot()`
  tri-state (`available` / `degraded` / `unavailable` / `unknown`);
- resource availability from the bounded telemetry read or optional
  `resource_probe`;
- performance summary from existing telemetry;
- source status entries exposing `ok` / `not_present` / `error` /
  `not_configured` for each store/probe.

Health snapshot fields (`to_dict()` keys):

`timestamp`, `overall_status` (`healthy` / `degraded` / `failed` /
`unverified` / `unknown`), `jarvis_running` (`yes` / `no` / `unknown`),
`supervisor`, `recovery` (component status + details), `components`,
`active_components`, `failed_components`, `degraded_components`,
`active_tasks`, `pending_approvals` + `pending_approval_count`,
`unknown_outcomes` + `unknown_outcome_count`, `orphan_operations` +
`orphan_operation_count`, `recent_errors`, `model_availability`,
`resource_availability`, `sources`, `performance`, `intervention_needed`,
`intervention_reasons`, `readonly: true`, `schema_version`.

Truthfulness rules:

- No provider/observation means `unknown`/`unverified`, never healthy.
- `overall_status == "healthy"` requires supervisor and recovery verified
  operational and no component unknown/unverified/degraded/failed, with no
  diagnostic source error.
- `jarvis_running == "yes"` only when supervisor status is positively
  operational/degraded; unknown stays `unknown`.
- History database errors or probe errors produce at least `degraded` or
  `unverified`, never a green result.

### 3.3 User-visible diagnostics

`format_health_snapshot()` answers the seven required questions explicitly:

1. Is Jarvis running?
2. Which components are operational?
3. Which task is active?
4. What failed?
5. Was recovery attempted/succeeded?
6. Is an action still uncertain?
7. Is intervention needed?

Unknown/unverified states are rendered as `UNKNOWN` / `UNVERIFIED` with
"not verified" wording; unknown outcomes, pending approvals, orphan operations,
and failed components appear in intervention reasons. `format_diagnostic_event()`
renders one redacted line per event with only available identifiers.

### 3.4 Performance telemetry

`build_performance_summary()` performs a single bounded `SELECT * FROM telemetry
ORDER BY timestamp DESC LIMIT ?` using `mode=ro` (cap 1000, default 200); it
excludes warmup rows, applies optional time window filtering, and computes
avg/min/p50/p95/max for:

- request latency (`latency_seconds`)
- time to first response (`ttft`)
- execution duration, verification duration, recovery duration, and queue wait
  from explicitly allowlisted optional metadata keys (e.g.
  `execution_duration_ms` / `execution_duration_seconds`, `queue_wait_ms`)
- model availability from `ModelHealthRegistry` snapshot
- resource pressure from peak GPU utilization/temperature columns or optional
  `resource_probe` (`low` / `moderate` / `high` / `unknown`)

No new telemetry database or schema is introduced. No polling thread or
request-path instrumentation is installed; callers decide when to build a
summary. Missing metrics are reported as unavailable instead of inferred.

### 3.5 Privacy and security protections

- Sensitive keys are redacted wholesale: passwords, secrets, tokens,
  API/access/private keys, authorization/credentials/cookies, and private
  content keys (`content`, `text`, `payload`, `transcript`, `prompt`, `reply`,
  `audio`, `memory`, `command`, `arguments`, `file_content`, etc.).
- Token metric keys (`prompt_tokens`, `completion_tokens`, `total_tokens`,
  `*_tokens_evaluated`, `tokens_per_*`) are intentionally preserved as
  numeric telemetry, not mistaken for credentials.
- Inline credentials (OpenAI-style keys, `sk-`/`pk-`/`rk-` keys, AWS keys,
  GitHub tokens, Slack tokens, bearer tokens, private key blocks, and
  `password=`/`api_key=` assignments) are stripped from text and messages.
- Arbitrary objects and bytes are represented only by type/size, never
  `repr`/content; depths, item counts, and string lengths are bounded.
- Snapshot SQL queries select only safe columns; approvals omit
  description/payload/permission key; audit omits findings/content preview;
  history omits requested-action command text; telemetry copies only
  allowlisted duration keys, not arbitrary metadata.
- Events are redacted at construction, so the in-memory log does not retain
  raw secrets/private content.
- Diagnostics are read-only and formatted from existing snapshots/events; they
  provide no execution channel and do not weaken access controls.
- No diagnostic history is deleted or pruned; durable history remains in
  existing stores with existing retention policy. The in-memory event log is
  bounded by design and is not a persistent history store.

## 4. Integration interfaces

```python
from openjarvis.observability import (
    DiagnosticEventLog,
    DiagnosticEventType,
    EventBusDiagnosticAdapter,
    HealthSnapshotBuilder,
    build_performance_summary,
    format_health_snapshot,
    collect_health_snapshot,
    redact_text,
    redact_value,
    json_safe,
)

log = DiagnosticEventLog(max_events=1000)
adapter = EventBusDiagnosticAdapter(log, bus=existing_event_bus)
# adapter.detach(existing_event_bus) when shutting down

log.emit(
    DiagnosticEventType.RECOVERY_ATTEMPT,
    message="restarting worker",
    component_id="recovery",
    action_id=operation_id_if_available,
    details={"attempt": 1},
)

snapshot = HealthSnapshotBuilder(
    supervisor_status=supervisor_status_provider,   # callable/value, optional
    recovery_status=recovery_status_provider,       # callable/value, optional
    components=component_provider,                  # optional
    active_tasks=active_task_provider,              # optional
    unknown_outcomes=unknown_outcome_provider,      # optional
    orphan_operations=orphan_provider,              # optional
    resource_probe=resource_probe,                  # optional, read-only
    model_health_registry=registry,                 # optional; defaults read-only snapshot of default registry
    event_log=log,
).snapshot()

print(format_health_snapshot(snapshot))
summary = build_performance_summary(telemetry_db=None, sample_limit=200)
```

Provider expectations are permissive: a mapping/object with `status`/`state`/
`health`/`availability`/`running` is normalized; recovery mappings may include
`attempted`/`attempts` and `succeeded`/`successes` in details for question 5.
No provider is invented when absent.

## 5. Tests, commands, and results

Commands run (`.venv\Scripts\python.exe`, repo root):

```powershell
.\.venv\Scripts\python.exe -m ruff check src/openjarvis/observability tests/observability
.\.venv\Scripts\python.exe -m pytest tests/observability tests/core/test_events.py tests/core/test_verifier_health.py tests/intelligence/test_model_health.py -q
```

Results:

- Ruff: `All checks passed!`
- Pytest: **83 passed** in 3.31s (33 new observability tests + 50 focused
  existing regression tests).
- Two pytest environment warnings only (pytest cache/temp root redirected to a
  writable temp path); no test failures.

Coverage of required test areas in `tests/observability/`:

- event correlation and missing-identifier non-invention
- health snapshot correctness, truthful unknown/unverified state
- failure visibility, unknown outcome visibility, recovery event/detail
  reporting
- secret/private-content redaction, JSON serialization safety
- concurrent event handling across 8 threads
- read-only behavior (missing directories/files not created; existing DB bytes,
  mtimes, and directory listings unchanged)
- bounded query/work limits and low-overhead checks
- performance metrics, warmup exclusion, resource probe/error handling
- EventBus adapter subscription-only behavior and subscriber failure isolation

### Measured overhead (same machine, final run)

- 1000 `DiagnosticEventLog.emit()` calls: 47.36 ms total (~47 µs/event)
- 1000 events serialized with both `to_dict()` and `to_json()`: 257.13 ms total
  (~0.26 ms/event)
- `collect_health_snapshot(config_dir=<empty temp dir>, include_performance=True)`
  average over 50 runs: 0.93 ms/snapshot (no DB files present; missing files
  return `not_present` without creating anything)
- Bounded reads: telemetry/history query limits are enforced and tested; 10
  performance summaries over a 300-row telemetry DB with `sample_limit=50`
  complete under the test's 2s bound.

These numbers are indicative on this Windows host and not a cross-machine
benchmark.

## 6. Remaining blockers / limitations

- No live Supervisor Core or Recovery Engine integration exists in the tree
  for this work to bind to without touching concurrent-agent files. The
  snapshot exposes optional provider interfaces and reports `unknown` /
  `unverified` until those providers are supplied; it does not claim to know
  live supervisor/recovery state.
- Runtime components do not yet emit all structured diagnostic events from
  their own code paths. The module provides the schema, log, manual `emit()`
  API, and a subscription-only `EventBus` adapter, but wiring new emissions
  into Supervisor Core/Recovery Engine/runtime requires coordination with the
  owning agents and was intentionally not done.
- No CLI/UI command was modified to render diagnostics, because
  `cli/doctor_cmd.py` is owned/modified by a concurrent agent; the formatting
  API is ready for integration.
- Active tasks / orphan operations / unknown outcomes are derived from the
  existing operation-receipt history window and optional providers; there is no
  separate task registry in this layer (by design, no competing registry).
- No physical/audio/service/runtime operations were performed, and full
  Mission 7 integration is not claimed.
