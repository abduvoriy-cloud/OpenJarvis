# OJ-P32-M03 - Agent Center 10-role team presets + parallel cross-check

- **Date:** 2026-12-29
- **Verdict:** **PASS** (isolated scope; fake engine / injected executors; real local-LLM multi-role latency NOT VERIFIED)
- **Scope:** uncommitted changes on HEAD `ac90c996`, branch `main`. Live config, EXE, credentials, wake and Ollama untouched.

## 1. What changed

**New core module:** `src/openjarvis/agents/team_presets.py`
- **10 specialist roles** (`main`, `research`, `coding`, `browser`, `computer`, `memory`, `planning`, `security`, `monitoring`, `knowledge`) map all **16 built-in agent templates** from `templates/data/*.toml` (every template is a primary or supporting template of at least one role; probe confirms `unmapped_templates = []`).
- **5 team presets**: `full-ecosystem` (all 10 roles), `research-squad`, `engineering-squad`, `operations-squad`, `personal-assistant`.
- `run_team()` executes roles through a `ThreadPoolExecutor` (default `max_parallel=2` to be conservative for a single-resident local model, clamped 1-8), isolates per-role exceptions, and records `wall_ms`, `sum_role_ms`, `parallel_groups` and `overlap_observed`.
- Verification: structural cross-check when no independent verifier is supplied; optional independent verifier executor with strict JSON verdict parsing (`status`, `summary`, `issues`). Receipt `status` is `passed` only when every role completed and verification passed, `partial` when at least one role finished / verification failed, `failed` when no role produced output.
- `instantiate_team_preset()` validates preset/templates before creating managed agents, stores `team` metadata/config, and archives partially created agents on mid-create failure.

**HTTP API (existing `global_router`, no router tuple change):** `src/openjarvis/server/agent_manager_routes.py`
- `GET /v1/agents/team/catalog`, `/roles`, `/presets`, `/presets/{preset_id}`
- `POST /v1/agents/team/presets/{preset_id}/plan`, `/instantiate`, `/run`
- `/run` uses `app.state.engine`/`model`, runs each role in parallel and then an independent verifier LLM call; returns 503 when no engine/model is attached; role/verifier engine errors yield failed role receipts / `partial` status instead of HTTP 500.

**Agent Center UI:** `frontend/src/lib/api.ts`, `frontend/src/pages/AgentsPage.tsx`
- New "Agent Teams" panel: preset selector, role chips (verifier marked), team task input, **Run check** and **Create agents** buttons, created-team notice, latest receipt with verification summary, issues and per-role outputs/timings.
- Types/helpers: `TeamCatalog`, `TeamRole`, `TeamPreset`, `TeamRunReceipt`, `InstantiatedTeam`, `fetchAgentTeamCatalog`, `instantiateAgentTeam`, `runAgentTeam`.

## 2. Tests

New tests:
- `tests/agents/test_team_presets.py` (15) - role/template mapping, 5 presets, parameter clamping, parallel execution overlap, exception isolation, structural + independent verifier receipts, partial/failed statuses, instantiate/cleanup.
- `tests/server/test_agent_team_routes.py` (8) - catalog/roles/presets/detail, plan validation, instantiate via AgentManager, 503 without engine, verified run with fake engine (3 role calls + 1 verifier call), partial receipt on role failure, 404 on unknown role.

Combined run (`p3_tests.txt`):
`pytest tests/agents/test_team_presets.py tests/server/test_agent_team_routes.py tests/server/test_agent_manager_routes.py tests/agents/test_manager.py tests/templates/test_agent_templates.py -q`
-> **130 passed, 3 warnings in 30.28 s**.

Frontend:
- `npx tsc --noEmit` -> exit 0
- `npm run build` -> exit 0 in 4.70 s (only pre-existing chunk-size / ineffective-dynamic-import warnings), log in `p3_frontend_build.txt`.
- Built desktop bundle `src/openjarvis/server/static/assets/index-qzTh_Fg_.js` contains `Agent Teams`, `Run check`, `Create agents`, `/v1/agents/team/catalog`, `Latest team receipt`.

## 3. Isolated probe (`p3_probe.py`, `p3_probe.json`)

Temp `OPENJARVIS_HOME` = `C:\Users\i7\AppData\Local\Temp\opencode\ojp32-p3-home`, fake engine, no live services.
- 10 roles, 5 presets, all 16 builtin templates mapped (`all_builtin_templates_mapped = true`).
- Parallel receipt: `wall_ms=82.91` vs `sum_role_ms=244.23`, 3 worker threads, `overlap_observed=true`, structural verification `passed`.
- Independent verifier receipt: `verification.kind=executor`, `independent=true`, `status=passed`, verifier saw task and role outputs.
- API: catalog 200 (10 roles), plan 200 (2 roles), instantiate 200 (3 managed agents), run 200 `passed` with independent verifier, 4 fake-engine calls.
- Frontend bundle flags: `Agent Teams`, `Run check`/`Create agents`, team API path all present.

## 4. Guard checks

- Live `C:\Users\i7\.openjarvis\config.toml`: 3,358 B SHA-256 `7c60d21cd6304fbc9974a38ada88e449a98e921613ef4d19100cc747e2bd5fee` (unchanged).
- No live EXE replacement, no live wake/Ollama/Gmail/iPhone session, no live config/credentials edits; isolated temp home only.
- No staging/commit/push/reset/clean.

## 5. Remaining / honest limits

- Tests and probe use a fake engine / injected executors. Real multi-role local-LLM latency, throughput and residency on `qwen3.5:2b`/`4b` are **NOT VERIFIED**; default `max_parallel=2` is intentionally conservative.
- Verifier quality depends on the model following the strict JSON prompt; malformed verdicts degrade to `partial`.
- Browser/native visual verification of the new panel (click-through with real WebView) not performed in this milestone; verified via type-check, production build and bundle-content probe.
