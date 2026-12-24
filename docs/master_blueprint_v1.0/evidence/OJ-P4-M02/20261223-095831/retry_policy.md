# OJ-P4-M02 — Desktop UIA grounding retry policy

## Scope

Interactive desktop plans that reference a UIA element by positional
`element_id` (for example `hwnd:101:e2`) can become stale when the control
list changes between the observation that produced the id and the action.
This policy adds bounded re-observation/retry around grounding and around
safe pre-action tool refusals. It does not add a new UIA library, does not
add blind-coordinate clicks, does not relax approval or safety limits and
does not run against a real user desktop in tests.

## Defaults and rollback flag

| Setting | Default | Bounds | Meaning |
|---|---|---|---|
| `grounding_retry_enabled` | `true` | boolean | Master switch. `false` restores single-attempt behavior. |
| `grounding_max_attempts` | `3` | clamped to `1..5` | Total attempts (initial attempt + re-observe retries) per action. |

The flag can be supplied through desktop config keys `tools.desktop.grounding_retry_enabled`
and `tools.desktop.grounding_max_attempts` or directly to `DesktopObserver(...)`.
Disabling the flag or setting `max_attempts=1` performs exactly one observation
and never calls `refresh`.

## Retry contract

1. A grounding result for a missing `element_id` (or an id whose observed
   identity no longer matches the supplied `target`) returns
   `code = "stale_element_id"` with `stale_element_id = true`. A target-only
   miss keeps `code = "not_found"` and remains a terminal `FAILED` grounding,
   preserving existing behavior.
2. Identity check: when both `element_id` and `target` are supplied, the
   element at that id must exactly match the target name or automation id
   (case-insensitive). Fuzzy matching is never used.
3. Unique exact-target recovery: if the stale id points at a different
   identity and exactly one element inside the narrowed `window_id` (and
   optional `role`) exactly matches `target`, grounding may recover that
   element and records `matched_by = "exact_target_recovered_from_stale_id"`
   plus `recovered_from_element_id`. Ambiguous or absent matches never guess:
   they return `stale_element_id` / `ambiguous_target`.
4. Before every retry the observation cache is invalidated
   (`DesktopObserver.invalidate_observation_cache()`, bumping `cache_epoch`)
   and a fresh observation is taken. Grounding results are cached per full
   observation content and cleared whenever a fresh observation is taken.
5. The retry budget is a single bounded counter per action across
   observation -> grounding -> tool invocation. The engine does not nest a
   second independent retry loop. On exhaustion the action stops.

## Engine behavior and status

- **Grounding retry**: `stale_element_id` triggers a re-observe/reground while
  `attempts < max_attempts`.
- **Tool pre-action stale refusal**: after grounding, the click/type tool
  re-observes on its own. The engine passes the grounded identity (`target`)
  together with `element_id`; `_find_element_matches` rejects an id that now
  points at a different identity and the tool returns `failure_category =
  "not_found"` with `"No action was taken."`. Only this safe pre-action
  refusal is retried. Backend/tool errors after any possible input are never
  retried.
- **Exhausted stale grounding**: the action ends `BLOCKED` with
  `result.executed = false`; its postconditions are `not_verified`. Nothing
  is clicked or typed. Existing missing-target and ambiguous-target plans keep
  returning `FAILED` as before.
- **Focused type precheck**: before typing without an explicit target the
  engine verifies a focused element exists, its role is typeable
  (`Edit`, `Document`, `ComboBox`, `Spinner`) and it is not a password field.
  A transient missing focus is retried (`code = "focus_lost"`, stage
  `focus_precheck`); exhaustion or an unsafe focused field ends `BLOCKED`
  without sending text.
- **Plan integrity**: retry never edits plan steps, parameters or plan hash;
  approvals stay bound to the unchanged hash.

## Receipt / trace metadata

Successful and failed action groundings carry:

- `attempts`, `retries` (`attempts - 1`), `max_attempts`
- `retry_enabled`, `retry_policy = "bounded_reobserve"`
- `reobserved` (true when a retry observation happened)
- `cache_epoch`
- `retry_reasons`: list of `{attempt, code, stage, reason, action,
  cache_epoch, observation_sha256}` entries, where `stage` is one of
  `grounding`, `tool_action`, `focus_precheck`

The reason text is length-limited and redacted by the existing receipt
redaction path; typed text, OCR text and screenshots remain excluded.

## Verification mapping

- Unit/observer tests: `tests/computer/test_observer.py`
  (`test_ground_element_stale_id_is_distinct_from_missing_target`,
  `test_ground_element_never_acts_on_reindexed_wrong_identity`,
  `test_ground_element_with_retry_recovers_and_is_bounded`).
- Engine tests: `tests/computer/test_engine.py`
  (`test_stale_element_id_reobserves_and_recovers_without_changing_plan_hash`,
  `test_reindexed_identity_is_never_clicked_and_retry_recovers`,
  `test_exhausted_stale_grounding_is_blocked_not_verified_and_bounded`,
  `test_focused_type_precheck_retries_transient_focus_loss`,
  `test_focus_precheck_exhaustion_is_blocked_without_typing`).
- Isolated probe (simulated fixture only): `probe_fail_recover.py` and
  `isolated_probe.log` in this evidence directory.
