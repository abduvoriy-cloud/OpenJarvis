# Mission 7H.3 — Security Threat Model (Persistent Runtime Status, Option A)

**Final document status: DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED.
NO USER APPROVAL HAS BEEN ASSUMED.**

**Package status: CONDITIONALLY READY**

**Scope:** threat model for the proposed per-component atomic JSON runtime-status
transport (Option A) under the user's profile. Documentation and read-only
investigation only; no security control, validator, reader, publisher, ACL
change, permission change, security-policy change, code, test, or configuration
was implemented or modified. All proposed controls require approval and future
authorized implementation.

**Evidence labels:** **VERIFIED IMPLEMENTED** = observed in the primary
repository `C:\Users\i7\AppData\Local\OpenJarvis\src`, branch `main`, HEAD
`debe66644223943788c843e1c5341b3e421c9f10`; **PROPOSED** = design recommendation
not implemented; **REQUIRES RUNTIME VERIFICATION** = needs an authorized
experiment; **NOT PRESENT** = absent.

Cross-references:
[`MISSION_7H3_DECISION_REGISTER.md`](MISSION_7H3_DECISION_REGISTER.md) (U-1..U-8),
[`MISSION_7H3_TRANSPORT_DESIGN.md`](MISSION_7H3_TRANSPORT_DESIGN.md),
[`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md),
[`MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md`](MISSION_7H3_RUNTIME_OWNERSHIP_MAP.md),
[`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md),
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md),
[`MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md`](MISSION_7H3_IMPLEMENTATION_DEPENDENCY_GRAPH.md).
Prior unchanged docs:
[`MISSION_7H1_STATUS_SPECIFICATION.md`](MISSION_7H1_STATUS_SPECIFICATION.md) §5/§6,
[`MISSION_7H2_FAILURE_MODE_ANALYSIS.md`](MISSION_7H2_FAILURE_MODE_ANALYSIS.md) §4,
[`MISSION_7H2_INTEGRATION_BLUEPRINT.md`](MISSION_7H2_INTEGRATION_BLUEPRINT.md) §4.
Also `docs/architecture/FINAL_ARCHITECTURE_DECISION_REGISTER.md` D6 (USER_APPROVED
`ttl_days=0`, no automatic expiry) and `MISSION_7C_OBSERVABILITY_REPORT.md`
(no live Supervisor/Recovery integration).

---

## 1. System, assets, and security objectives

### 1.1 What the transport is

A local, per-user, read-only-observable set of JSON status snapshots owned and
written by an approved long-lived runtime process, read on demand by CLI
diagnostics (`jarvis health` / `diagnostics` and future approved provider
adapters). In v1 only `model_runtime` has an approval-required owner candidate
(`jarvis serve`, U-3); `supervisor` and `recovery` have no publisher and remain
`UNKNOWN`/`NOT_PRESENT` (U-4). Files live under
`<get_config_dir()>/runtime_status/v1/<component>/<instance_id>.json` with
temp files `.tmp-<component>-<instance_id>-<pid>-<random>.json` (PROPOSED, U-5).

**The transport is observational only.** It is not an authenticated control
plane, not an IPC command bus, not a recovery trigger, and not an authorization
source.

### 1.2 Assets to protect

| Asset | Why it matters | Impact if compromised |
| --- | --- | --- |
| Integrity/truthfulness of status reports | Diagnostics, health snapshot, operator decisions | False `operational`/healthy misleading user; hiding failure; trust loss |
| Local filesystem outside status tree | User files, config, memory/session DBs, credentials, security policy, application data | Unauthorized read/overwrite/deletion if symlink/path traversal or wildcard delete occurs |
| Status tree availability/integrity | Reliable diagnostics without interfering with runtime | Spoofed/ambiguous/oversized files cause `UNKNOWN` DoS; unbounded parse consumes resources; orphan accumulation hits caps |
| Runtime availability/performance | Interactive requests, model inference, streaming, GPU/memory residency | Publisher/reader blocking request path, triggering inference/load/GPU init, causing latency/swap/eviction |
| User memory and session data | Mission 16: `ttl_days=0`, no automatic expiry/deletion | Status freshness or cleanup incorrectly expiring/deleting memory/session/user data |
| Security decisions/policy | Confirmation/approval/capability/audit controls and safety boundaries | Status data bypassing confirmations, escalating privilege, changing policy, authorizing recovery/resume/re-arm |
| Credentials, tokens, prompts, outputs, transcripts, raw errors | Sensitive local data | Disclosure via status file/logs/diagnostics/redaction failure |
| Existing safety guarantees | Mission 16 invariants, wake disarmed state, unknown-outcome handling | Automatic re-arm/recovery/resume, unknown outcome resumed, security downgrade |

### 1.3 Security properties required (PROPOSED)

1. **Confidentiality/data minimization:** status contains only allowlisted,
   bounded, redacted operational fields; no prompts/outputs/transcripts/audio/
   credentials/tokens/raw exception bodies/free-form metadata.
2. **Integrity/authenticity (bounded):** strict schema/limits/provenance/
   component/filename/identity checks and fail-closed validation detect
   malformed, mismatched, ambiguous, and many tampered records; same-user
   forgery cannot be cryptographically prevented without a separate key/trust
   model that is not in scope.
3. **Availability/isolation:** reader is one-shot read-only, bounded in
   directory entries/candidates/size/depth/strings/lists; writer failures are
   non-fatal; neither path blocks interactive requests/inference nor executes
   recovery/cleanup outside bounded owner policy.
4. **Least privilege:** no elevation, no privilege/ACL/permission changes to
   unrelated paths, no security-software changes, no process probing/killing,
   no repair/take-ownership, no network; per-user storage only.
5. **Path safety:** reject symlinks/junctions/mount reparse points/path escapes
   and suspicious names; never follow status fields as filesystem paths or
   imports; never write final paths directly; cleanup confined to approved
   component directory and own/approved stale status files only.
6. **Fail closed:** missing/denied/unreadable/oversized/malformed/schema/
   provenance/identity/stale/future/ambiguous/over-limit all map to `UNKNOWN`
   (or `UNVERIFIED` for an explicit fresh empty model snapshot), never
   `OPERATIONAL`/healthy.
7. **Observational-only safety:** status reads/writes never execute recovery,
   resume unknown outcomes, re-arm, change memory/session TTL, delete user data,
   change security policy/confirmations/capabilities, mutate model routing, or
   load/infer/init GPU/probe endpoints.
8. **No hidden side effects:** reader creates/modifies/deletes nothing (no dirs,
   temps, locks, WAL/SHM, ACLs); CLI diagnostics local-only; U-8 narrow
   update-check skip prevents unnecessary network/cache/thread behavior.

---

## 2. Actors, trust boundaries, and assumptions

### 2.1 Actors

| Actor | Capability | Trust level | Notes |
| --- | --- | --- | --- |
| Approved owner process (e.g., `jarvis serve` for `model_runtime`, future global Supervisor/Recovery owner) | In-process real source; writes own status files; holds real runtime state | Trusted to publish truthfully per design, but implementation bugs possible | Must be explicitly approved (U-3); no daemon; CLI processes (`ask`, `health`) do not publish |
| Administrative/SYSTEM process | Can modify user profile files depending on ACL/privileges | Out of threat-prevention scope (OS-level) | Inherited profile ACLs may include SYSTEM/Administrators; design must not elevate or weaken policy |
| Malicious/compromised same-user process | Can write/delete/replace files the user can access; can create valid-shaped records; read status files | Untrusted for integrity despite same user | Cannot be fully prevented by file permissions; strict validation/fail-closed/resource bounds/observational-only reduce impact |
| Accidental same-user/local process (buggy script, backup/sync tool, AV/indexer) | Creates malformed/oversized/unexpected files or holds handles; clock changes | Untrusted input / environmental fault | Must fail closed and remain bounded; writer replace/read failures non-fatal |
| Crashed/killed owner process | Leaves temp/final/stale records, orphan lock | Distrusted state | Freshness/identity/ambiguity rules; no PID-liveness inference; owner-only cleanup |
| Local remote/network attacker | No local file access unless profile redirected/compromised | Out of direct file-write scope but path/ACL/override affects boundary | Do not add network/IPC; local per-user only; redirect/cloud paths require verification |
| Reader/CLI process | Reads status on demand; displays redacted diagnostics | Trusted code but must treat files as untrusted input | Separate process, read-only, no creation/repair/polling |
| Downstream consumer (HealthSnapshotBuilder, diagnostics display) | Maps provider status into snapshot and output | Must not widen trust | Must preserve existing fail-closed overall rules and redaction |

### 2.2 Trust boundaries

```text
[OS/user profile boundary: per-user ACLs; other users/SYSTEM/Admin OS-level]
        │
        │  untrusted-input boundary: every file byte under runtime_status is untrusted
        ▼
[Status storage: <get_config_dir()>/runtime_status/v1/<component>/]
        │  symlink/junction/reparse/size/name/ACL checks; read-only capped open
        ▼
[Reader/validator: strict parse, schema/allowlist/provenance/identity/freshness,
  resource bounds, redacted errors, no code/path execution]
        │  only validated truthful provider value or UNKNOWN/UNVERIFIED
        ▼
[HealthSnapshotBuilder: existing provider isolation and overall rules]
        │  redacted display only
        ▼
[CLI/diagnostics output and operator]
```

Additional boundaries: owner in-process source ↔ export adapter (must not
export disallowed fields or trigger inference); owner ↔ writer lock/temp/final
path (bounded non-fatal writes; no direct final write); status ↔ security/
memory/session/model-routing systems (strictly non-interacting: no read of
status by those systems for authorization/expiry/routing/recovery).

### 2.3 Explicit non-goals / trust limitations

- Same-user malware can compute a structurally valid record and write it to the
  user-owned directory. No cryptographic authenticity is proposed or claimed
  (no signing keys, PKI, IPC auth, or privileged service). This is a documented
  residual risk; consumers must not treat `operational` as authorization.
- Do not build on `operation_receipts`, workflow rows, or diagnostic events to
  fabricate Recovery status; they are normal execution/history data (U-4).
- Do not persist secrets in status to enable verification.
- OS administrators/SYSTEM and kernel-level compromise are outside prevention
  scope; the design only avoids making them easier and fails closed on ACL/path
  anomalies it can detect.

### 2.4 Existing security machinery that must remain untouched

Verified existing components that runtime status must not modify/bypass:
`security/confirmation.py::ConfirmationBroker` (234), `current_broker` (468);
`security/audit.py::AuditLogger` (34); `security/capabilities.py::CapabilityPolicy`
(65); existing `observability/redaction.py` (`redact_text`, `redact_value`,
`json_safe`, `_is_sensitive_key`); existing read-only helpers
`observability/readonly.py`. No status field may authorize or skip confirmation,
change capability policy, write audit events as recovery evidence, or alter
credentials.

---

## 3. Threat analysis and mitigations

Each threat lists actors, path, proposed mitigation, residual risk, and linked
test category IDs from
[`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md).

| ID | Threat / abuse case | Actor / path | Proposed mitigation (PROPOSED; not implemented) | Residual risk | Tests |
| --- | --- | --- | --- | --- | --- |
| S-01 | Status spoofing: malicious same-user process forges a structurally valid `operational` record (valid schema, fresh timestamp, own instance ID) | Same-user local process → final `.json` | Strict schema/filename/identity/freshness/ambiguity validation, provenance allowlist; health is observational and never authorizes actions; no PID trust | Cannot prevent; false diagnostics possible until detected/cleaned. Document as non-authentication. | S01, S02, F01, F02 |
| S-02 | Stale/replayed snapshot passes as current after owner crash/restart | Old final file remains; clock rollback or replayed bytes with old timestamp | Required wall freshness + future skew rejection; optional approved monotonic/boot anchor (U-1); new identity/nonce per start; stale → `UNKNOWN`; never refresh timestamps on read | Wall-only fallback has clock rollback gap; same-user can forge fresh timestamp. Fail closed only on detectable inconsistency. | H01–H08, F03, F04 |
| S-03 | PID reuse makes old record look live; reader trusts PID/process existence | Old record PID now belongs to unrelated process | PID informational only; random nonce/instance + freshness/ambiguity govern; reader never probes PIDs/process table | None beyond generic spoofing; reader must never be coded to probe PID. | F05, F06 |
| S-04 | Multiple fresh records or invalid record hidden among good ones; reader picks newest/mtime | Two instances, stale overlapping owner, malicious extra file | Any invalid/unreadable final candidate → `UNKNOWN`; multiple fresh valid → `UNKNOWN`; directory/candidate caps; never mtime/newest/sequence winner | Availability degradation to `UNKNOWN`; intentional | M01–M07, A07 |
| S-05 | Symlink/junction/mount/reparse redirection: status root/component/final/temp points to user file/other directory; writer overwrites or reader reads elsewhere; cleanup deletes target | Same-user or accidental junction/cloud placeholder | Check each path component before access; verify containment under approved per-user root; refuse reparse/symlink/junction/mount; open without following where possible; fail closed otherwise; cleanup confined/no follow; never repair | OS/cloud placeholder edge cases require Windows verification; path checks can have TOCTOU if attacker races (same-user context). | S06–S09, W13–W16 |
| S-06 | Path traversal/absolute path/file URI/UNC via filename, status field, provenance, or component name | Malformed file/filename/status content | Fixed component enum; canonical lowercase UUID filename matching `instance_id`; non-matching/temp names not parsed as records; no field used as path/module/command/URL; reject duplicate keys/unknown keys; never follow values | Directory listing/symlink race (same-user). | A08, A09, S10 |
| S-07 | Arbitrary code execution/import via JSON fields or unsafe deserialization | Malicious file content | Strict JSON only via `json` with duplicate-key hook; never `pickle`, `eval`, `exec`, YAML object tags, dynamic imports, or custom object hooks; only enum/allowlist strings; no command/path interpretation | Python JSON parser bugs outside scope; bounds reduce exposure. | A01–A06, S11 |
| S-08 | Resource exhaustion/DoS via giant file, deep nesting, huge strings/lists, many directory entries/temp/candidates, slow/blocking special file | Accidental/malicious local file | Reject size >64 KiB before parse; capped read (limit+1 sentinel); depth ≤4; string/list caps (256/160/80, 50 models); dir entries ≤128; candidates ≤16; temp ≤64; over-limit → `UNKNOWN` without unbounded work; no retry/poll | Repeated creation can still cause `UNKNOWN` (availability DoS) under same-user control; bounded CPU/mem. Limits require approval. | L01–L08, S12, S13 |
| S-09 | Information disclosure via status details/errors/logs: tokens, raw `last_error`, transcripts, paths, user prompts/outputs, exception bodies | Owner bug, over-broad export, raw malformed logging | Allowlist-only details; `supervisor` excludes `token`/raw `last_error`; model/engine/error redacted bounded (160/80/160); no free-form metadata; strict reject unknown keys; diagnostics use existing redaction helpers; malformed content not logged raw | Same-user can read any status file; data minimization reduces but does not protect sensitive data accidentally written; review required. | S14–S18, R04–R06 |
| S-10 | Writer modifies/overwrites unrelated user files or clobbers another instance's record; cleanup wildcard deletion; reader deletes/repairs | Buggy/malicious writer/cleanup/reader | Same-dir temp + atomic replace only own `<instance_id>.json`; owner-only bounded cleanup of own temp prefix and approved very old stale valid finals (24 h proposal, cap 64); never follow reparse; never delete fresh/ambiguous/invalid/other component/user data; reader never mutates; no ACL repair/elevation | Same-user malicious code can delete directly (OS-level); cleanup races require Windows tests and approval. | C07–C10, F07, P05, M08 |
| S-11 | Unauthorized write to component by wrong process/tool (e.g., short-lived CLI, second server, unrelated command) | Miswired integration or malicious local process | U-3/U-6: only approved long-lived owner writes; CLI reads only; writer lock/guard; fresh instance filename and ambiguity detection; no dynamic component registration | Lock cannot stop a malicious same-user writer; reader sees ambiguity/malformed → `UNKNOWN`. | M09, C11, S19 |
| S-12 | ACL weakness: broad write access (`Everyone`/`Authenticated Users`), misinherited permissions, `os.chmod` mistaken for Windows ACL, writer modifies unrelated ACLs or reader repairs | Default dir creation/umask confusion, env override, buggy implementation, local attacker | Create per-user dirs with restrictive permissions; verify ownership/ACL; reject broad write; never modify unrelated ACLs; reader verifies/fails closed; never repair/chown/elevate; exact Windows ACL APIs verified in experiments | Exact ACL implementation and `os.replace` ACE behavior require verification; inherited profile ACL may include SYSTEM/Administrators. | S20–S23, W09–W12 |
| S-13 | Privilege escalation/security policy tampering induced by status path (elevation prompts, admin writes, changing confirmations/capabilities/audit) | Feature creep, path in protected dir, status fields consumed by policy code | Per-user root only; no elevation; no security-policy/capability/confirmation/audit changes; status not read by security subsystem; no admin/service install | OS-level attacker/admin out of scope; review must keep status observational. | N01–N05, S24 |
| S-14 | False health/overall `healthy`: file existence or stale/invalid/unknown/unverified mapped to operational; Recovery fabricated from receipts/workflow/events | Logic shortcut/misintegration | No health from existence; required validation+freshness; stale/unknown/over-limit/error → `UNKNOWN`; fresh empty model snapshot → `UNVERIFIED`; Recovery stays absent/`NOT_PRESENT`; overall `healthy` unchanged requires supervisor+recovery operational and no unknown/unverified | Custom future provider could map wrong; tests/gates must enforce mapping. | S25–S29, M10, F08 |
| S-15 | Recovery execution / auto re-arm / resume unknown outcome / task replay triggered by status | Status consumed as control input or recovery source | Observational-only contract; no recovery publisher/source/trigger; no command/action fields; no automatic re-arm; unknown outcomes never resumed; re-arm only existing explicit policy/confirmation paths untouched | Human/operator could misuse diagnostics; documentation/UI must state observational. | N06–N10, S30 |
| S-16 | Memory/session expiration or automatic user-data deletion tied to status freshness/cleanup | Conflating status freshness with TTL, cleanup wildcard into memory/session dirs | Status freshness only decides status `UNKNOWN`; cleanup confined to status component dirs and approved stale status files; never touch memory/session stores; `ttl_days=0.0` unchanged; explicit deletion only existing user flows | Future changes must not add TTL coupling; tests enforce separation. | N11–N14, P05 |
| S-17 | Model/routing/performance degradation or unauthorized escalation via status path (loading/inference/GPU init, changing router, evictions/swaps) | Publisher/reader calling engine/registry/GPU, status influencing routing | Owner export read-only copy only; reader reads file only; no engine/model/GPU/network/probe calls; routing stays 4B default, 2B fast lane off by default, 9B explicit-only; `MEASURED_OFFLOAD` unchanged; publication off request/streaming path; non-fatal | Snapshot copy briefly contends registry lock; cadence/off-hot-path must be verified in performance phase. | P01–P09, N15–N18 |
| S-18 | CLI/network side effect: diagnostics trigger update-check PyPI/cache activity or other network calls | CLI update-check thread/import; future integration mistake | Verified health names absent from `_CHECK_COMMANDS`; U-8 recommends narrow `_should_skip_update_check` exemption for exact names; diagnostics stay local; no other network calls in transport | Not implemented; update-check behavior change could regress if names added; tests required. | S31–S33 |
| S-19 | Malformed/invalid file logged raw or error crashes CLI/prints stack/leaks content | Reader error handling/logging | All failures caught/bounded; redacted error categories only; never dump raw malformed bytes/tracebacks containing data; provider exception isolation via existing `_call_provider`; CLI returns truthful `UNKNOWN` | Logging configs elsewhere could still log paths; review needed. | S34, A06, R06 |
| S-20 | TOCTOU races during validation/open/replace/cleanup (file changed between list/check/open; symlink swapped) | Same-user local process timing | One-shot bounded read; validate bytes read; do not trust pre-open stat for ACL/safety without safe open where possible; writer atomic replace; avoid multi-step delete/open following links; fail closed on any inconsistency; reader no repair | Same-user attacker can race checks; cannot fully eliminate without stricter OS handles/privileges; bounded impact (same-user files, no execution). | C01–C12, W02–W03 |
| S-21 | Writer failure/denial blocks runtime: publication/lock I/O stalls requests, heartbeat prevents shutdown, retry spins/disk churn | Slow/denied/AV/disk-full, buggy heartbeat | Publication off interactive/model-call paths; bounded lock timeout (250 ms proposal); failure skip/non-fatal; no spin/retry loop; heartbeat optional/off by default/joined within grace; prior final retained/ages stale | Unmeasured overhead and OS stalls need Phase 9/W41 tests; ensure no shared lock in hot request path. | P10–P14, E05–E06, W40–W41 |
| S-22 | Status file/JSON parser ambiguity: duplicate keys, NaN/Infinity, BOM/invalid UTF-8, trailing garbage, wrong types, null/defaulting, depth bypass | Malformed/malicious input | Strict parser: strict UTF-8 without BOM; duplicate-key rejection; finite numbers only; exact keys/types/no default/null rejection; JSON top-level object; depth check before processing; reject trailing/non-whitespace; size cap before parse | Parser implementation must prove hooks/flags actually enforce all cases via tests; Python behavior verified. | A01–A12, S35–S37 |
| S-23 | Supply-chain/implants via dynamic component/source names or arbitrary imports | Future extensibility abuse | No dynamic imports/plugins; closed v1 component/source enums; adding component requires schema/code approval and tests | Future schema changes must preserve closed allowlists. | A13, S38 |
| S-24 | Repudiation/audit misuse: status records treated as audit/recovery evidence or operation receipts relabeled | Misinterpretation/downstream integration | Status is not security audit or Recovery evidence; separate existing `AuditLogger` and `HistoryStore`; Recovery stays `NOT_PRESENT`; documentation/labels truthful | Operator interpretation risk addressed by clear diagnostics wording. | N19–N21 |

---

## 4. Control requirements and verification mapping (future implementation)

### 4.1 Required controls (all PROPOSED, not implemented)

1. **Strict parsing/validation** per 7H.1 §1/§5.4 and transport doc §7:
   max 64 KiB pre-parse; strict UTF-8 no BOM; duplicate keys rejected; depth ≤4;
   finite numbers only; exact top-level keys; schema v1 exact; enums; details
   allowlist/limits; provenance/component/filename/session identity; reject
   unknown keys/missing required/null/defaulting; avoid pickle/eval/import.
2. **Freshness/ambiguity fail-closed** per U-1/U-6: wall age/skew; optional
   approved mono/boot anchor; stale/future/anchor mismatch → `UNKNOWN`; zero/
   multiple-fresh/any-invalid final candidate → `UNKNOWN`; over caps → `UNKNOWN`;
   never mtime/newest/PID/PID probe; no health from existence; empty model
   snapshot → `UNVERIFIED`.
3. **Reader isolation**: one-shot read-only open, no directory/file creation,
   lock, temp, WAL/SHM, cleanup, ACL repair, polling/retry/watch, or engine/
   model/GPU/network/PID calls. Confirm directory caps before content reads;
   cap temp/candidate counts; redacted errors; no raw malformed logs.
4. **Writer isolation**: approved owner only; export read-only copy; off hot/
   streaming path; atomic same-dir temp+replace; restrictive temp/dir
   permissions; bounded lock timeout; non-fatal failures preserve prior final;
   no retry/spin; no ACL modification of unrelated dirs; no elevation; optional
   heartbeat off by default joined at shutdown; no inference/loading/GPU calls.
5. **Path/ACL/reparse safety** per Windows doc: containment under approved
   per-user root; reject symlink/junction/mount reparse/path escape; canonical
   UUID filenames; current-user ACLs with fail-closed verification; no
   README/broad write; tests with injected junctions/permission denials/AV
   interference; exact Windows API behavior verified before claims.
6. **Retention/cleanup safety** per U-7: reader never mutates; owner-only
   bounded cleanup of own temp prefix and approved stale valid final horizon
   (24 h proposal, cap 64); never delete fresh/ambiguous/invalid/other component
   or user data; never follow reparse; never link to memory/session TTL.
7. **Observational-only isolation**: no security-policy/confirmation/capability/
   audit mutation, no recovery/re-arm/resume/commit/approve/execute, no memory/
   session expiry/deletion, no model routing/offload/residency changes, no
   network/IPC/daemon/service, no user-data deletion.
8. **CLI local-only**: U-8 narrow `_should_skip_update_check` exemption; no
   network/cache for health/diagnostics/reliability commands; no writes; output
   redacted and truthful about missing/stale/ambiguous/unverified/not_present.
9. **Documentation/UI warnings**: status is observational and unauthenticated
   against same-user spoofing; unknown/not_present explicit; overall healthy
   semantics unchanged; no actions derived.

### 4.2 Verification links

- Test categories S (security), A (schema/serialization), L (limits), W
  (Windows), C (concurrency/crash), H (freshness/clock), F (identity/restart),
  M (multiple instances), N (Mission 16/no-action), P (performance), R
  (read-only/ACL) in
  [`MISSION_7H3_TEST_ENGINEERING_PLAN.md`](MISSION_7H3_TEST_ENGINEERING_PLAN.md).
- Windows experiments FI-W01..FI-W18 in
  [`MISSION_7H3_WINDOWS_RELIABILITY.md`](MISSION_7H3_WINDOWS_RELIABILITY.md) §4.
- Performance/benchmark requirements in
  [`MISSION_7H3_PERFORMANCE_ENGINEERING.md`](MISSION_7H3_PERFORMANCE_ENGINEERING.md).

---

## 5. Residual risk register (after proposed controls, future implementation)

| Residual risk | Likelihood/impact | Why residual | Required acceptance/owner action |
| --- | --- | --- | --- |
| Same-user process forges valid operational record | Medium / medium (misleading diagnostics only; no authorization effect) | No authentication keys/trusted service; file perms cannot stop same user | Explicitly accept as documented non-goal; status never authorizes actions; user reviews diagnostics |
| Stale record appears fresh after wall-clock rollback (if optional anchor rejected) | Low-medium / medium | Wall-only fallback limited; clock manipulation under same-user control | Approve optional monotonic/boot anchor or explicitly accept fallback risk (U-1) |
| Availability degradation/`UNKNOWN` due to malformed/oversized/multiple/denied/AV/reparse files | Medium / low-medium | Fail-closed by design; malicious same-user can litter files; AV can interfere | Accept fail-closed diagnostics; bounded cleanup owner-only (U-7); no auto-repair by reader |
| TOCTOU/path-check races with same-user attacker | Low / medium (same-user files only; no execution/elevation) | Pure path checks can race; stronger guarantee needs OS-level handle/privilege model out of scope | Document limitation; verify safe-open/check where possible; no elevation; no field-path following |
| Data minimization mistakes in future component/schema additions | Low-medium / high if secrets leaked to user profile | Allowlist depends on careful review/tests | Approval gate for schema revisions; tests; redaction review |
| Windows ACL/replace/reparse behavior differs from assumptions | Medium / medium | Unverified until experiments | Phase 8 FI-W experiments; fail closed on unverifiable cases; no claims before results |
| Publisher/status overhead affects runtime/registry lock contention | Low / medium | Cadence/off-path design unmeasured | Phase 9 benchmark gates; off request path; optional heartbeat off by default (U-2) |
| Operator misunderstands diagnostics as authorization/health guarantee | Low-medium / medium | Observational data can be over-trusted | UI/docs clarity; no auto-actions; explicit `UNKNOWN`/`unverified`/`not_present` wording; Mission 16 separation |
| Cleanup mistakenly overlaps another live instance or encounters reparse/handle lock | Low / medium | Cleanup is inherently filesystem mutation; races possible | U-7 approval, bounded owner-only rules, Windows failure tests, non-fatal failures, never delete fresh/ambiguous/invalid |

---

## 6. Mission 16 and safety invariants (non-negotiable)

- **No automatic re-arm.**
- **No recovery execution** from status; no status-triggered actions.
- **No resume of unknown outcomes**; unknown outcomes remain unknown.
- **No memory expiration changes**; status freshness is not memory/session TTL;
  `ttl_days = 0.0` preserved (`core/config.py:990/2544`; `FINAL_ARCHITECTURE_DECISION_REGISTER.md`
  D6 USER_APPROVED). Cleanup never touches memory/session/user data.
- **No privilege escalation**, **no security-policy changes**, **no automatic
  deletion of user data**.
- **No fabricated Recovery**: `recovery` stays `UNKNOWN`/`NOT_PRESENT`; never
  use `operation_receipts`/workflow/events as recovery attempts (U-4).
- **No health from existence/unknown/unverified/stale**; overall `healthy`
  semantics unchanged and currently unreachable without real Supervisor and
  Recovery sources.
- **Model routing/performance preserved**: 4B default/main; 2B gated fast lane
  off by default; 9B explicit-only; `MEASURED_OFFLOAD` `qwen3.5:2b=25`,
  `qwen3.5:4b=0`, `qwen3.5:9b=20`; CPU/GPU/RAM/VRAM scheduling, streaming
  responsiveness, residency/swap behavior unchanged; no status-path inference/
  loading/GPU init/auto escalation.

---

## 7. Approval requirements and completion statement

Approvals required before any implementation or experiment: overall Mission 7H
implementation authorization; U-1 freshness/skew/anchor; U-2 heartbeat; U-3
owner (`jarvis serve` candidate; no Supervisor publisher; CLI reads only); U-4
Recovery absence; U-5 path/limits/ACL/lock timeout; U-6 single-owner/ambiguity/
lock policy; U-7 cleanup horizon/caps; U-8 CLI exemption. No approval has been
assumed.

No security implementation, permission/ACL change, security-policy change,
validator/reader/publisher, test, or configuration change was made.
`jarvis-phase16` was untouched.

**DOCUMENTATION COMPLETE. RUNTIME IMPLEMENTATION NOT AUTHORIZED. NO USER
APPROVAL HAS BEEN ASSUMED.**
