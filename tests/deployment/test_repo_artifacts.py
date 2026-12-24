"""Guards for the repository's untracked-artefact policy (P3-5).

Two classes of file were showing up in `git status` but should never be
committed: root-level archive snapshots of the tree (`src.zip` and the
`JARVIS_*.zip` audit bundles) and stale copies of real modules
(`extractor.py.bak`). The decision recorded in `.gitignore` is **ignore, do not
delete** — ignoring is reversible and touches no user data.

The danger in that decision is a rule that is wider than intended. `*.zip` would
hide a legitimate zip fixture under `tests/`; a `*.toml` rule would hide the
versioned configuration examples. These tests pin both halves:

* the artefacts really are ignored, and
* neighbouring real files really are not.

Every query goes through `git check-ignore`, so the test measures what git
actually does rather than re-implementing gitignore matching and hoping.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GITIGNORE = REPO / ".gitignore"

#: `.gitignore` exists in a source checkout but need not ship in an sdist or a
#: wheel. Tests are normally run from the checkout; if they are ever run against
#: an installed copy, these should skip rather than error.
requires_checkout = pytest.mark.skipif(
    not GITIGNORE.exists(),
    reason="not a source checkout (.gitignore absent)",
)

#: Paths that must be ignored, relative to the repository root.
IGNORED = [
    "src.zip",
    "JARVIS_TESTING_STRATEGY.zip",
    "JARVIS_MASTER_DEPENDENCY_GRAPH.zip",
    "src/openjarvis/memory/extractor.py.bak",
    "configs/default.toml",
]

#: Paths that must stay visible. Each one is a rule that would be a bug if it
#: were swallowed by an over-broad ignore entry.
VISIBLE = [
    # A nested zip is a plausible test fixture; the rule is root-anchored.
    "tests/deployment/fixtures/ollama.zip",
    # The versioned configuration examples live under configs/openjarvis/.
    "configs/openjarvis/config.toml",
    "configs/openjarvis/examples/chat-simple.toml",
    # Product code and tests that sit beside the ignored files.
    "src/openjarvis/memory/extractor.py",
    "src/openjarvis/agents/jarvis.py",
    "docs/architecture/speech.md",
    "tests/speech/test_speech_architecture_doc.py",
    # The audit documents are an owner decision, not an ignore rule.
    "JARVIS_DEV_PROGRESS.md",
    "JARVIS_GAP_ANALYSIS.md",
]


def _git() -> str:
    exe = shutil.which("git")
    if exe is None:
        pytest.skip("git is not installed")
    probe = subprocess.run(
        [exe, "rev-parse", "--is-inside-work-tree"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if probe.returncode != 0:
        pytest.skip("not a git checkout")
    return exe


def _ignored(paths: list[str]) -> set[str]:
    """Return the subset of *paths* that git says are ignored.

    ``--no-index`` is what makes this usable for paths that do not exist (the
    fixture zip above) without creating them.

    Paths are passed as **arguments**, not on stdin: on git 2.56
    ``check-ignore --no-index --stdin`` returns exit 1 with empty output and
    silently matches nothing, which would make every "must be visible"
    assertion below vacuously true.
    """
    exe = _git()
    proc = subprocess.run(
        [exe, "check-ignore", "--no-index", "--", *paths],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    # Exit code 0 = at least one path matched, 1 = none matched. Anything else
    # is a real failure and should surface as one.
    assert proc.returncode in (0, 1), (proc.returncode, proc.stderr)
    matched = {
        line.strip().replace("\\", "/")
        for line in proc.stdout.splitlines()
        if line.strip()
    }
    # Exit 1 must mean "nothing matched"; a silent drop of a pathspec would
    # otherwise look identical to "correctly not ignored".
    if proc.returncode == 1:
        assert not matched
    return matched


class TestIgnoredArtefacts:
    @pytest.mark.parametrize("path", IGNORED)
    def test_artefact_is_ignored(self, path: str) -> None:
        assert path in _ignored([path]), (
            f"{path} is not ignored, so it can be committed by accident"
        )

    def test_the_rule_that_matches_a_root_zip_is_root_anchored(self) -> None:
        """`/*.zip`, not `*.zip`.

        A bare `*.zip` would also hide a fixture under tests/. The distinction
        is the whole reason this file exists.
        """
        exe = _git()
        proc = subprocess.run(
            [exe, "check-ignore", "--no-index", "-v", "src.zip"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.returncode == 0, proc.stderr
        pattern = proc.stdout.split("\t")[0].split(":")[-1]
        assert pattern.startswith("/"), (
            f"the zip rule is {pattern!r}; it must be anchored with a leading "
            "'/' so it cannot hide a nested fixture"
        )


class TestNarrowness:
    @pytest.mark.parametrize("path", VISIBLE)
    def test_neighbouring_file_stays_visible(self, path: str) -> None:
        assert path not in _ignored([path]), (
            f"{path} is ignored by an over-broad rule and would disappear from "
            "git status"
        )

    def test_the_gitignore_does_not_ignore_source_trees(self) -> None:
        """.gitignore must not carry a rule that swallows the package."""
        ignored = _ignored(
            ["src/openjarvis/__init__.py", "tests/conftest.py", "pyproject.toml"]
        )
        assert not ignored, f"core project files are ignored: {sorted(ignored)}"


@requires_checkout
class TestPolicyDocumented:
    def test_each_new_rule_says_why(self) -> None:
        """An unexplained ignore entry is how trees rot. Every rule we added
        must sit next to a comment that names the file it covers."""
        text = (REPO / ".gitignore").read_text(encoding="utf-8")
        for rule, subject in (
            ("/*.zip", "src.zip"),
            ("*.bak", "extractor.py.bak"),
            ("/configs/default.toml", "configs/openjarvis/"),
        ):
            index = text.find(rule)
            assert index != -1, f"{rule} missing from .gitignore"
            # The comment block immediately above the rule must mention the
            # concrete artefact, so a reader knows what it is for.
            preceding = text[:index].rstrip("\r\n").splitlines()[-6:]
            assert any(subject in line for line in preceding), (
                f"{rule} has no comment naming {subject!r}"
            )


@requires_checkout
class TestFileHealth:
    def test_no_control_characters(self) -> None:
        """A `.gitignore` written through a shell can pick up control bytes.

        This is not hypothetical: an earlier edit of this file wrote it from a
        PowerShell string, where a backtick is an escape character. `` `a ``
        became BEL (0x07) and `` `src.zip` `` silently lost its backticks. The
        rules still worked, but the comments were corrupted — so the file itself
        is now checked.
        """
        text = (REPO / ".gitignore").read_text(encoding="utf-8")
        bad = sorted({ch for ch in text if ord(ch) < 32 and ch not in "\r\n\t"})
        assert not bad, (
            "control characters in .gitignore: "
            + ", ".join(f"U+{ord(ch):04X}" for ch in bad)
        )

    def test_is_plain_utf8_without_a_bom(self) -> None:
        """A BOM on .gitignore makes git ignore the first rule's meaning."""
        raw = (REPO / ".gitignore").read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), ".gitignore starts with a BOM"
        raw.decode("utf-8")  # must not raise
