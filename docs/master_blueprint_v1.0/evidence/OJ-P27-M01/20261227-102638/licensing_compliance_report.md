# OJ-P27-M01 — Licensing compliance report (inspection only)

- **Date (UTC):** 2026-12-27
- **Method:** read-only inspection of local repository files, lockfiles, installed package metadata and local Cargo registry cache. No network calls, no code or config changes, no legal advice.
- **Status:** findings only. Nothing in this report is a legal conclusion; every item marked **LEGAL REVIEW** must be reviewed by qualified counsel before public distribution.
- **Evidence root:** `docs/master_blueprint_v1.0/evidence/OJ-P27-M01/20261227-102638/`

## 1. Project license metadata (as found)

| Item | Location | Observed value | Finding |
|---|---|---|---|
| Root license text | `LICENSE` | Apache License 2.0 full text; line 178 `Copyright 2025 The OpenJarvis Authors` | Project root declares Apache-2.0. |
| Python package license | `pyproject.toml:15` | `license = {text = "Apache-2.0"}` | Consistent with root `LICENSE`. |
| Desktop Tauri crate | `frontend/src-tauri/Cargo.toml:6` | `license = "MIT"` | **Contradicts root Apache-2.0.** Redistributable desktop binaries are built from this crate. Needs owner decision (align to Apache-2.0 or document intentional dual/separate licensing) and **LEGAL REVIEW**. |
| Rust workspace crates | 17 × `rust/crates/*/Cargo.toml` | No `license` field found | SPDX metadata missing for 17 first-party crates (e.g. `openjarvis-core`, `openjarvis-engine`, `openjarvis-python`). Installed Python metadata for `openjarvis-rust` reports `UNKNOWN`. |
| Frontend npm package | `frontend/package.json` | `"private": true`, no `license` field | Internal app package; no license declared. |
| Tauri bundle config | `frontend/src-tauri/tauri.conf.json` | No `license` / `licenseFile` bundle field found | Desktop installer bundle does not declare/embed project license metadata. |
| NOTICE / third-party notices | repo root | Only `LICENSE` exists; no `NOTICE`, `THIRD_PARTY*`, `COPYING` | Apache-2.0 §4(d) obligations depend on whether upstream/third-party notices exist; none bundled. **LEGAL REVIEW** on required NOTICE/attribution bundle contents. |
| Sidecar / model license texts | desktop bundle / installers | None found bundled | Ollama binary and pulled models (`qwen3.5:2b`) ship without license text in the installer/bundle. **LEGAL REVIEW**. |
| Frontend lockfile license field | `frontend/package-lock.json` | Root package entry has no license; dependencies have licenses | Dependency licenses are recorded in the inventory. |

## 2. Repository lineage / upstream obligations (observed, not concluded)

- Git remotes:
  - `origin`: `https://github.com/abduvoriy-cloud/OpenJarvis.git` (fork)
  - `upstream`: `https://github.com/open-jarvis/OpenJarvis.git`
- README.md links the upstream project site (`openjarvis.stanford.edu`), upstream docs
  (`open-jarvis.github.io/OpenJarvis/`) and carries the upstream project badge; `LICENSE`
  copyright line is `The OpenJarvis Authors`.
- Install scripts and the Tauri updater still target the **upstream** repository:
  - `deploy/windows/install.ps1:284–287` default clone URL `https://github.com/open-jarvis/OpenJarvis.git`
  - `scripts/install/install.sh:16,233` default `OPENJARVIS_REPO_URL` upstream URL; line 66 links upstream releases
  - `frontend/src-tauri/tauri.conf.json:62–64` updater endpoint `https://github.com/open-jarvis/OpenJarvis/releases/download/desktop-latest/latest.json`
- **LEGAL REVIEW:** whether this fork is a permitted derivative under the upstream Apache-2.0
  license, whether upstream publishes a `NOTICE` file, whether modified-file notices are required
  (Apache-2.0 §4(b)), and whether the fork is presented as the official upstream product.
- **Not verified:** upstream repository contents (e.g. upstream `NOTICE`, `TRADEMARK` or brand
  policy) were not fetched in this local-only inspection. Checking upstream was not possible from
  local evidence alone; verify before distribution.
- **Trademark / branding:** brand assets present locally include `assets/OpenJarvis_*.png`,
  `frontend/public/favicon.ico`, PWA icons, Tauri icons; app product name `OpenJarvis`
  (`tauri.conf.json:3`), identifier `com.openjarvis.desktop` (`tauri.conf.json:5`). No trademark
  or brand-usage policy file was found in the repository. Apache-2.0 §6 does not grant trademark
  rights. **LEGAL REVIEW** on permission to use the OpenJarvis name/logo in redistributed builds.

## 3. Bundled third-party software and model downloads

| Component | Acquisition path | Integrity verification | License handling | Finding |
|---|---|---|---|---|
| Ollama sidecar (desktop) | `frontend/src-tauri/scripts/download-ollama.sh:76` `https://github.com/ollama/ollama/releases/latest/download/<asset>`; wired in `.github/workflows/desktop.yml:194–198` and added to bundle via `externalBin: ['binaries/ollama']` (`.github/workflows/desktop.yml:228`) | None (no pin/version, no checksum, no signature check) | No Ollama license text bundled in installer/sidecar directory | **Supply-chain and redistribution gap.** Needs pinned release + SHA-256 verification + license/attribution bundle. **LEGAL REVIEW** on Ollama redistribution terms. |
| Ollama (Windows installer) | `deploy/windows/install.ps1:418–441` downloads `https://ollama.com/download/OllamaSetup.exe`, runs `/S` | No checksum, no Authenticode signature verification found | No license text shown before install | Same gap as above. |
| Ollama (Bash installer) | `scripts/install/install.sh:642` `curl -fsSL https://ollama.com/install.sh \| sh` | None (pipe-to-shell) | License not shown | Same gap; pipe-to-shell execution of remote script. |
| Starter model `qwen3.5:2b` | `deploy/windows/install.ps1:479–485` `ollama pull 'qwen3.5:2b'` (~1.5 GB, auto-pulled) | None beyond Ollama registry transport | Model weights license not documented/bundled in repo | **LEGAL REVIEW** on model license/notice at download time; also note model auto-download is a distribution default. |

## 4. Third-party dependency license inventory (summary)

Full package-level data: `dependency_inventory.json` (generated from local lockfiles + installed
metadata + local Cargo registry cache) and `dependency_attribution_inventory.md`.

| Ecosystem | Source | Entries | License metadata coverage | License flags needing review |
|---|---|---|---|---|
| Python | `uv.lock` + installed venv metadata | 326 | 171 with metadata; 152 not installed in audit env (**unknown**); 3 installed with `UNKNOWN` (`addict`, `espeakng-loader`, `openjarvis-rust`) | `python-telegram-bot` LGPL-3.0-only is a **core dependency**; `certifi` MPL-2.0; `tqdm` MPL-2.0 AND MIT; `num2words` LGPL; `phonemizer-fork` GPL-3.0 (metadata); `piper-tts` GPL-3.0-or-later (optional `voice` extra) |
| JavaScript/TypeScript | `frontend/package-lock.json` | 666 | 0 missing licenses in lockfile | `lightningcss*` MPL-2.0 (12 entries); `dompurify` MPL-2.0 OR Apache-2.0. No GPL/AGPL/LGPL found. |
| Rust | `rust/Cargo.lock` + `frontend/src-tauri/Cargo.lock` + local Cargo registry cache | 907 rows (758 unique name+version+license) | 81 unique registry crates not in local cargo cache (**unknown offline**); 17 first-party workspace crates have no `license` field | `r-efi` MIT OR Apache-2.0 OR LGPL-2.1-or-later; `cssparser-macros`, `dtoa-short`, `option-ext` MPL-2.0. Actual shipped crate set depends on build target (platform-specific crates present in lockfiles). |

### Legal review flags (not conclusions)

1. **Root Apache-2.0 vs `openjarvis-desktop` MIT** in `frontend/src-tauri/Cargo.toml:6` —
   conflicting license declarations for redistributed artifacts.
2. **Missing NOTICE / third-party license bundle** for desktop installer, code-signing release
   artifacts and Python wheels; Apache-2.0 redistribution conditions require retaining notices and
   including applicable third-party license texts. Exact obligations require counsel review.
3. **GPL/LGPL/MPL dependencies:** `python-telegram-bot` (LGPL-3.0-only, core install),
   `piper-tts` (GPL-3.0-or-later, `voice` extra), `phonemizer-fork` (GPL-3.0 metadata),
   `num2words` (LGPL), `certifi`/`tqdm` (MPL-2.0), Rust `r-efi` (tri-license), MPL-2.0 crates,
   and `lightningcss`/`dompurify` (MPL-2.0) — redistribution/linking obligations and whether any
   GPL components are shipped in the desktop bundle require legal review.
4. **Ollama sidecar redistribution and model weights** — redistribution terms, attribution, and
   pinned version/checksum expectations require legal review.
5. **Upstream fork obligations and branding** — upstream NOTICE/copyright retention, modification
   notices, and permission to use the OpenJarvis trademark/logo require legal review.
6. **Unknown dependency licenses** — 155 Python packages without verified license metadata and 81
   Rust registry crates not present in the local cache; must be resolved (e.g. fetch via
   package manifests/licenses into an attribution tool) before making a compliance claim.

## 5. What is verified vs not verified

- Verified locally: file contents and line references above; root license text; absence of
  NOTICE/THIRD_PARTY/COPYING; package metadata from lockfiles/installed env/local cargo cache;
  sidecar download paths and absence of checksums.
- Not verified: upstream repository license/NOTICE/trademark policy; license texts for packages
  not installed / not cached; actual bundled file list of built installers; whether any CI step
  injects a NOTICE file; legal compatibility of any dependency.
- No compliance claim is made: OpenJarvis must **not** be described as license-compliant or
  legally cleared on the basis of this inspection.