# Mission 9.4.1 - Read-Only Computer Status Hardening

## 1. Objective

Make `jarvis computer status` genuinely read-only: it must never create the
OpenJarvis home directory, a config file, logs, caches, snapshots or temporary
files, including when the home/config directory does not exist. Missing
configuration must be represented safely and clearly, and existing valid
configuration must still be interpreted correctly.

No new configuration system, no duplicate parsing and no Mission 7H status
publisher were introduced.

## 2. Root cause

Two independent write paths were reachable from `computer status`:

1. `load_config()` in `src/openjarvis/core/config.py` unconditionally called
   `_ensure_config_dir()` -> `secure_mkdir(get_config_dir())`. The status CLI
   called `load_config()` with the default behavior, creating an empty home
   directory on a fresh install.
2. `collect_tool_capability_rows()` in
   `src/openjarvis/observability/computer_experience.py` instantiated every
   registered tool class just to read its `spec` property. With the full CLI
   registry loaded, `ApplyPatchTool.__init__()` called `resolve_allowed_dirs()`
   -> `load_config()` -> `_ensure_config_dir()`, creating the home directory
   again even after the status CLI switched to `load_config(create_dir=False)`.
   The original Mission 9.4 tests did not catch this because their registries
   contained only stubbed desktop/browser tools.

## 3. Changes

### `src/openjarvis/core/config.py`
- Added keyword-only `create_dir: bool = True` to the cached `load_config()`.
- `_ensure_config_dir()` now runs only when `create_dir` is true. All existing
  callers keep the previous default behavior; read-only callers pass `False`.
- Missing config files are still never created in either mode.

### `src/openjarvis/cli/computer_cmd.py`
- `status_cmd` calls `load_config(create_dir=False)`.
- Clears `load_config`'s LRU cache in a `finally` block (guarded with
  `getattr(..., "cache_clear", None)`) so a read-only call cannot suppress the
  directory setup normal callers rely on and cannot keep stale config state.
- Configuration load errors (malformed TOML, unreadable path) are reported as
  `Error: Could not load configuration: <Type>: <detail>` with exit code 1 and
  no traceback.

### `src/openjarvis/observability/computer_experience.py`
- Added a `configuration` block to `collect_computer_status()` with `path`,
  `present`, `status` (`loaded` / `missing` / `unknown`) and `detail`, derived
  from the loaded config's `_config_path` (falling back to `get_config_path()`).
- `format_computer_status()` prints a `Configuration:` line stating whether the
  file was loaded or is missing with defaults in use and nothing created.
- `collect_tool_capability_rows()` now reads `spec` from an uninitialized
  instance (`entry.__new__(entry)`) instead of invoking arbitrary tool
  constructors, so declarative capability metadata cannot trigger config or
  runtime side effects.

### Tests
- Updated two `load_config` monkeypatch lambdas in
  `tests/observability/test_mission94_computer_experience.py` to accept
  keyword arguments (`lambda **_kwargs: config`).
- Added `tests/observability/test_mission941_readonly_status.py` with eight
  regression tests using temporary `OPENJARVIS_HOME` directories and stubbed
  desktop/browser probes:
  1. nonexistent home is not created and `_ensure_config_dir` is never called
     (JSON and human output);
  2. the read-only call does not poison `load_config`'s cache (a later normal
     `load_config()` still creates the directory);
  3. missing `config.toml` is not created and the home snapshot is unchanged;
  4. missing explicit `OPENJARVIS_CONFIG` path creates nothing;
  5. valid existing configuration is parsed correctly (desktop/browser/security
     values) and the home snapshot is unchanged;
  6. malformed config fails cleanly with no traceback and no artifact changes;
  7. a `config.toml` path that is a directory fails cleanly with no traceback
     and no artifact changes;
  8. a registered tool with a config-loading constructor is never constructed
     and its capability row is still presented.

## 4. Behavior before and after

| Scenario | Before | After |
|---|---|---|
| Fresh `OPENJARVIS_HOME`, `computer status` | Empty home directory created | Exit 0, home remains absent, config reported missing |
| Missing `config.toml` in existing home | Defaults loaded, nothing created | Exit 0, defaults loaded, missing configuration clearly labelled, nothing created |
| Valid `config.toml` | Read correctly | Read correctly, `Configuration: loaded from ...`, snapshot unchanged |
| Malformed config | Depending on path; status could create home | Clean error exit 1, no traceback, no files created/modified |
| Tool capability rows | Every registered tool instantiated | Specs read without constructors; desktop/browser rows preserved |

Example fresh-home JSON excerpt after the fix (live subprocess):

```json
{
  "readonly": true,
  "configuration": {
    "path": ".../p941_live_home2/config.toml",
    "present": false,
    "status": "missing",
    "detail": "No config file exists at this path; built-in defaults are in effect and nothing was created."
  }
}
```

Exit code was 0, `HOME_EXISTS=False`, and 21 desktop/browser tool rows were
present.

## 5. Tests executed

Commands run with
`.\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider --basetemp <temp> -q <targets>`:

| Run | Targets | Result |
|---|---|---|
| New + adjacent | `tests/observability/test_mission941_readonly_status.py`, `tests/observability/test_mission94_computer_experience.py`, `tests/cli/test_config_cmd.py`, `tests/cli/test_config_set.py` | 67 passed |
| Broad CLI + observability + capabilities | `tests/observability`, `tests/cli`, `tests/security/test_capabilities.py` | 1233 passed, 5 skipped |
| Live subprocess | `OPENJARVIS_HOME=<fresh temp dir> python -m openjarvis.cli computer status --json` | Exit 0, home not created, 21 tool rows |

The earlier broad run before the constructor fix was 1232 passed, 5 skipped;
the added regression test accounts for the +1.

## 6. Limitations

- Malformed or unreadable configuration is a clean error (exit 1), not a
  successful status with defaults. This is intentional: guessing a fallback
  could misreport security gates.
- `collect_tool_capability_rows()` skips tools whose `spec` property requires
  constructor-initialized attributes (currently `web_search`, `get_weather`,
  `fx_macro_data`, none in the desktop/browser categories). Reading their specs
  would require running constructors, which a read-only status view must not
  do.
- Mission 7H per-component atomic JSON status snapshots remain unimplemented
  and unchanged; no competing transport or status file was added.
- CLI-wide startup effects outside `computer status` (for example logging with
  `--verbose`, update checks for other commands, analytics consent) were not
  changed and are outside this mission's scope.

## 7. Git state

HEAD unchanged (`debe66644223943788c843e1c5341b3e421c9f10`), branch `main`,
nothing staged. No pre-existing modifications were reverted or removed; the
working tree was never reset, cleaned, restored, or deleted from. The final
dirty/untracked count is 647, including the new untracked Mission 9.4.1 files;
all pre-existing entries remain untouched. No integration-owned,
orchestration, frontend or engine files were edited. Mission 7H was not
implemented.
