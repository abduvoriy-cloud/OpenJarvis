# OJ-P27-M01 — Dependency attribution inventory

- **Date (UTC):** 2026-12-27
- **Method:** local-only extraction from `uv.lock` + installed Python distribution metadata,
  `frontend/package-lock.json`, `rust/Cargo.lock`, `frontend/src-tauri/Cargo.lock`, and the local
  Cargo registry source cache (`%USERPROFILE%\.cargo\registry\src`). No network access, no license
  scanner tool installed/run.
- **Machine-readable full inventory:** `dependency_inventory.json` (every package row, with
  version, license text/metadata, installed/cached flags, and copyleft/unknown flags).
- **Status:** attribution data only; not a legal compliance determination. See
  `licensing_compliance_report.md` for the legal-review flags.

## Summary

| Ecosystem | Source files | Total rows | License known | Unknown / unverified | Copyleft-flagged |
|---|---|---|---|---|---|
| Python | `uv.lock` (326 packages) | 326 | 171 (installed metadata) | 152 not installed + 3 installed `UNKNOWN` = 155 | 6 packages (see below) |
| Frontend | `frontend/package-lock.json` | 666 | 666 | 0 | 13 rows (12 `lightningcss*` + `dompurify`) |
| Rust | both `Cargo.lock` files | 907 rows (758 unique) | 809 rows | 98 unique rows (81 registry crates not in local cache + 17 workspace crates with no license field) | 4 unique crates |

Notes:
- Python license strings come from `importlib.metadata` (`License-Expression`, `License`,
  `Classifier: License ::`), so formats vary (SPDX expressions, full license text, generic
  "MIT"/"BSD"). 152 packages in `uv.lock` (optional extras/platform-specific deps) were not
  installed in the audit environment, so their license remains **unknown here** — this does not
  mean they are unlicensed.
- 3 installed Python packages report no usable license metadata: `addict`, `espeakng-loader`,
  and the local workspace package `openjarvis-rust`.
- Frontend lockfile includes platform-specific optional packages (e.g. all `lightningcss-*`
  binaries); actual bundle uses only the target platform subset.
- Rust lockfiles span the whole workspace + Tauri app and include platform-specific crates; the
  actual shipped set depends on the build target. 81 registry crates are not present in the local
  Cargo cache, so their license was not verifiable offline.

## Python — direct core dependencies (`pyproject.toml` `[project].dependencies`)

All 23 direct core dependencies were installed in the audit env and carry local license metadata:

| Package | License (local metadata) |
|---|---|
| aiohttp | Apache-2.0 AND MIT |
| click | BSD-3-Clause |
| croniter | MIT |
| datasets | Apache 2.0 |
| pyarrow | Apache-2.0 |
| ddgs | MIT |
| httpx | BSD-3-Clause |
| filelock | MIT |
| fsspec | BSD-3-Clause |
| lxml | BSD-3-Clause |
| multidict | Apache License 2.0 |
| openai | Apache-2.0 |
| nvidia-ml-py | BSD |
| posthog | MIT |
| psutil | BSD-3-Clause |
| **python-telegram-bot** | **LGPL-3.0-only** |
| rich | MIT |
| pygments | BSD-2-Clause |
| requests | Apache-2.0 |
| urllib3 | MIT |
| tomlkit | MIT |
| tzdata | Apache-2.0 |
| websockets | BSD-3-Clause |

`cryptography` (Apache-2.0 OR BSD-3-Clause per project metadata) is an optional extra
(`security-signing`), not a core dependency.

## Python — copyleft-flagged packages (need legal review)

| Package | Version (uv.lock) | License (local metadata) | Reachability |
|---|---|---|---|
| `python-telegram-bot` | 22.8 | LGPL-3.0-only | **Core dependency** in `[project].dependencies` |
| `certifi` | 2026.10.23 | MPL-2.0 | Transitive |
| `tqdm` | 4.67.3 | MPL-2.0 AND MIT | Transitive |
| `num2words` | 0.5.14 | LGPL (version not stated in local metadata) | Voice/optional graph |
| `phonemizer-fork` | 3.3.2 | GPL-3.0 (metadata carries full GPLv3 text; exact SPDX not recorded) | Voice/optional graph |
| `piper-tts` | 1.9.2 | GPL-3.0-or-later | Optional `voice` extra |

## Python — optional extras declared in `pyproject.toml`

Extras (package count in parentheses): `dev` (8), `inference-mlx` (1), `inference-cloud` (2),
`inference-google` (1), `inference-litellm` (1), `inference-gemma` (1), `tools-search` (2),
`memory-faiss` (4), `memory-colbert` (3), `memory-pdf` (1), `memory-bm25` (1), `server` (6),
`desktop` (13), `voice` (6), `afm` (2), `gpu-metrics` (1), `energy-amd` (1), `energy-apple` (1),
`energy-all` (3), `orchestrator-training` (3), `learning-gepa` (1), `channel-telegram` (1),
`channel-discord` (1), `channel-slack` (1), `channel-line` (1), `channel-viber` (1),
`channel-messenger` (1), `channel-reddit` (1), `channel-mastodon` (1), `channel-xmpp` (1),
`channel-rocketchat` (1), `channel-zulip` (1), `channel-twitter` (1), `channel-twitch` (1),
`channel-nostr` (1), `channel-twilio` (1), `channel-gmail` (3), `browser` (1), `media` (1),
`mining-pearl-vllm` (2), `pdf` (1), `scheduler` (1), `security-signing` (1), `sandbox-wasm` (1),
`sandbox-docker` (1), `dashboard` (1), `speech` (7), `speech-deepgram` (1), `wakeword` (1),
`eval-wandb` (1), `eval-sheets` (2), `mining-pearl-cpu` (0), `framework-comparison` (1),
`docs` (5).
Each extra's package names and license status are recorded in `dependency_inventory.json`
(`python.extras`, `python.rows`).

## Frontend — npm dependencies

- 666 entries in `frontend/package-lock.json`; **0 entries missing a `license` field**.
- Most common: MIT 553, Apache-2.0 31, ISC 24, Apache-2.0 OR MIT 13, MPL-2.0 12,
  MIT OR Apache-2.0 7.
- Copyleft flags: `dompurify` (`MPL-2.0 OR Apache-2.0`); `lightningcss` and its 11 platform
  binaries (`MPL-2.0`; transitive via Tailwind/Vite tooling).
- Direct dependencies (39) include `react`, `react-dom`, `vite`, `vitest`, `typescript`,
  `tailwindcss`, `posthog-js`, `@tauri-apps/*` plugins, `react-markdown`, `katex`, `recharts`,
  `zustand`, `lucide-react`, `motion`, `sonner`.

## Rust — Cargo lockfiles

- 907 rows across `rust/Cargo.lock` and `frontend/src-tauri/Cargo.lock`; 758 unique
  (name, version, license) combinations.
- First-party workspace crates (path crates):
  - `openjarvis-desktop` (Tauri app): `license = "MIT"` (`frontend/src-tauri/Cargo.toml:6`).
  - 17 `openjarvis-*` workspace crates under `rust/crates/*`: **no `license` field** → `UNKNOWN`.
- Registry crates: 81 unique crates are **not in the local Cargo registry cache** → license
  `NOT IN LOCAL CARGO REGISTRY` (unknown offline), e.g. `atk`, `atk-sys`, `bit-set`, `bit-vec`,
  `block-buffer`, `cairo-rs`, `cairo-sys-rs`, `cargo-platform`.
- Copyleft flags: `r-efi` (`MIT OR Apache-2.0 OR LGPL-2.1-or-later`), `cssparser-macros`
  (`MPL-2.0`), `dtoa-short` (`MPL-2.0`), `option-ext` (`MPL-2.0`).

## Attribution gaps to close before distribution

1. Resolve unknown licenses for the 152 Python packages not installed in the audit env, the 3
   installed `UNKNOWN` packages, and the 81 Rust registry crates missing from the local cache
   (e.g. run a pinned license attribution tool in CI against the lockfiles).
2. Align first-party license metadata: root Apache-2.0 vs Tauri crate MIT; add SPDX `license`
   fields to the 17 Rust workspace crates.
3. Produce a bundled third-party notices file (e.g. `NOTICE`/`THIRD_PARTY_NOTICES`) covering
   Python, JS, Rust, the Ollama sidecar, and model weights — exact content requires legal review.
4. Record attribution for Ollama (sidecar/installer downloads) and any bundled fonts/icons/assets.