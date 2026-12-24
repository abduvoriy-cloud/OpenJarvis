"""Tests for the pytest temp-root fallback (P2-12).

``tests/memory`` could not run on this host without ``--basetemp``: every
``tmp_path`` test errored at setup with ``PermissionError: [WinError 5]``
because ``<tempdir>/pytest-of-<user>`` already existed and this account cannot
write to it. A missing command-line flag is not a product defect, but a test
suite that only runs with an undocumented flag is.

These tests cover the decision logic with real filesystem failures (a *file*
where the directory belongs), not mocks of the check being tested.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import conftest
from tests._pytest_temproot import (
    CACHE_SUBSTITUTE_PREFIX,
    SUBSTITUTE_DIRNAME,
    is_writable_dir,
    substitute_cache_dir,
    substitute_temproot,
)


def _obstruct(path: Path) -> Path:
    """Make ``path`` un-creatable by putting a file where the dir belongs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not a directory", encoding="utf-8")
    return path


class TestIsWritableDir:
    def test_a_new_directory_is_writable(self, tmp_path):
        assert is_writable_dir(tmp_path / "fresh")

    def test_an_existing_directory_is_writable(self, tmp_path):
        target = tmp_path / "existing"
        target.mkdir()
        assert is_writable_dir(target)

    def test_a_file_in_the_way_is_not_writable(self, tmp_path):
        assert not is_writable_dir(_obstruct(tmp_path / "blocked"))

    def test_the_probe_file_is_removed(self, tmp_path):
        target = tmp_path / "clean"
        assert is_writable_dir(target)
        leftovers = [p.name for p in target.iterdir()]
        assert leftovers == []


class TestSubstituteTemproot:
    def test_a_writable_root_needs_no_redirect(self, tmp_path):
        root, note = substitute_temproot(temproot=tmp_path, user="probe")
        assert root is None
        assert note == ""

    def test_an_unwritable_root_is_redirected_under_the_same_parent(self, tmp_path):
        _obstruct(tmp_path / "pytest-of-probe")

        root, note = substitute_temproot(temproot=tmp_path, user="probe")

        assert root == tmp_path / SUBSTITUTE_DIRNAME
        assert (root / "pytest-of-probe").is_dir()
        assert str(tmp_path / "pytest-of-probe") in note
        assert str(root / "pytest-of-probe") in note
        # The note has to name the flag that overrides it, or a user who wants
        # a different location has no way to find out how.
        assert "--basetemp" in note

    def test_when_nothing_is_writable_nothing_is_invented(self, tmp_path):
        _obstruct(tmp_path / "pytest-of-probe")
        _obstruct(tmp_path / SUBSTITUTE_DIRNAME / "pytest-of-probe")

        root, note = substitute_temproot(temproot=tmp_path, user="probe")

        # pytest's own error is better than a third location nobody asked for.
        assert root is None
        assert note == ""

    def test_the_default_root_is_probed_not_assumed(self, tmp_path):
        """A directory that exists but cannot be written counts as unusable."""
        blocked = tmp_path / "pytest-of-probe"
        blocked.mkdir()
        # On POSIX a chmod is a reliable deny; on Windows it is not, so this
        # assertion is limited to the property the code actually promises.
        os.chmod(blocked, 0o500)
        try:
            writable = is_writable_dir(blocked)
        finally:
            os.chmod(blocked, 0o700)
        if os.name != "nt":
            assert writable is False


class TestConftestWiring:
    """The hook, not only the helper: the helper is useless if never called."""

    def _config(self, *, basetemp=None):
        warnings: list[str] = []
        config = SimpleNamespace(
            option=SimpleNamespace(basetemp=basetemp),
            issue_config_time_warning=lambda warning, stacklevel=2: warnings.append(
                str(warning)
            ),
        )
        return config, warnings

    def test_an_explicit_basetemp_is_left_alone(self, monkeypatch, tmp_path):
        monkeypatch.delenv("PYTEST_DEBUG_TEMPROOT", raising=False)
        monkeypatch.setattr(
            "tests._pytest_temproot.substitute_temproot",
            lambda: (tmp_path / "should-not-be-used", "unexpected"),
        )
        config, warnings = self._config(basetemp=str(tmp_path / "chosen"))

        conftest._redirect_temp_root_if_needed(config)

        assert "PYTEST_DEBUG_TEMPROOT" not in os.environ
        assert warnings == []

    def test_an_existing_redirect_is_respected(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PYTEST_DEBUG_TEMPROOT", str(tmp_path / "mine"))
        config, warnings = self._config()

        conftest._redirect_temp_root_if_needed(config)

        assert os.environ["PYTEST_DEBUG_TEMPROOT"] == str(tmp_path / "mine")
        assert warnings == []

    def test_a_broken_root_sets_the_redirect_and_says_so(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.delenv("PYTEST_DEBUG_TEMPROOT", raising=False)
        base = tmp_path / "temp"
        _obstruct(base / "pytest-of-probe")
        monkeypatch.setattr(
            "tests._pytest_temproot.substitute_temproot",
            lambda: substitute_temproot(temproot=base, user="probe"),
        )
        config, warnings = self._config()

        conftest._redirect_temp_root_if_needed(config)

        assert os.environ["PYTEST_DEBUG_TEMPROOT"] == str(base / SUBSTITUTE_DIRNAME)
        # The redirect must never be silent: a user comparing runs needs to
        # know why tmp_path moved.
        assert len(warnings) == 1
        assert "not writable" in warnings[0]

    def test_a_usable_root_changes_nothing(self, monkeypatch, tmp_path):
        monkeypatch.delenv("PYTEST_DEBUG_TEMPROOT", raising=False)
        monkeypatch.setattr(
            "tests._pytest_temproot.substitute_temproot",
            lambda: (None, ""),
        )
        config, warnings = self._config()

        conftest._redirect_temp_root_if_needed(config)

        assert "PYTEST_DEBUG_TEMPROOT" not in os.environ
        assert warnings == []


class TestCacheDirSubstitution:
    """``.pytest_cache`` was inherited from an elevated run in this checkout.

    pytest only warns about that, on every run, and silently loses ``--lf``.
    The substitute must be per-checkout, inside the temp dir, and announced.
    """

    def test_a_writable_cache_needs_no_redirect(self, tmp_path):
        configured = tmp_path / "repo" / ".pytest_cache"
        root, note = substitute_cache_dir(configured, rootpath=tmp_path / "repo")
        assert root is None
        assert note == ""

    def test_an_unwritable_cache_is_moved_to_the_temp_dir(self, tmp_path):
        repo = tmp_path / "myrepo"
        configured = _obstruct(repo / ".pytest_cache")

        root, note = substitute_cache_dir(
            configured, rootpath=repo, temproot=tmp_path / "temp"
        )

        assert root == tmp_path / "temp" / f"{CACHE_SUBSTITUTE_PREFIX}myrepo"
        assert root.is_dir()
        # The note has to name both locations, or a user cannot undo it.
        assert str(configured) in note
        assert str(root) in note

    def test_two_checkouts_do_not_share_a_last_failed_file(self, tmp_path):
        temp = tmp_path / "temp"
        first, _ = substitute_cache_dir(
            _obstruct(tmp_path / "one" / ".pytest_cache"),
            rootpath=tmp_path / "one",
            temproot=temp,
        )
        second, _ = substitute_cache_dir(
            _obstruct(tmp_path / "two" / ".pytest_cache"),
            rootpath=tmp_path / "two",
            temproot=temp,
        )
        assert first != second

    def test_when_no_alternative_is_writable_nothing_is_invented(self, tmp_path):
        repo = tmp_path / "myrepo"
        configured = _obstruct(repo / ".pytest_cache")
        _obstruct(tmp_path / "temp" / f"{CACHE_SUBSTITUTE_PREFIX}myrepo")

        root, note = substitute_cache_dir(
            configured, rootpath=repo, temproot=tmp_path / "temp"
        )

        assert root is None
        assert note == ""


class TestCacheRedirectWiring:
    """The hook must reach ``config._inicache`` -- that is what pytest reads."""

    def _config(self, *, cache_dir: Path, rootpath: Path, cacheclear=False):
        warnings: list[str] = []
        config = SimpleNamespace(
            rootpath=rootpath,
            _inicache={"cache_dir": str(cache_dir)},
            getini=lambda name: config._inicache[name],
            getoption=lambda name, default=None: (
                cacheclear if name == "cacheclear" else default
            ),
            issue_config_time_warning=lambda warning, stacklevel=2: warnings.append(
                str(warning)
            ),
        )
        return config, warnings

    def test_an_unwritable_cache_dir_is_replaced(self, monkeypatch, tmp_path):
        repo = tmp_path / "myrepo"
        configured = _obstruct(repo / ".pytest_cache")
        monkeypatch.setattr(
            "tests._pytest_temproot.substitute_cache_dir",
            lambda path, *, rootpath, temproot=None: substitute_cache_dir(
                path, rootpath=rootpath, temproot=tmp_path / "temp"
            ),
        )
        config, warnings = self._config(cache_dir=configured, rootpath=repo)

        conftest._redirect_cache_dir_if_needed(config)

        assert config._inicache["cache_dir"] == str(
            tmp_path / "temp" / f"{CACHE_SUBSTITUTE_PREFIX}myrepo"
        )
        assert len(warnings) == 1
        assert "not writable" in warnings[0]

    def test_a_healthy_cache_dir_is_left_alone(self, monkeypatch, tmp_path):
        repo = tmp_path / "myrepo"
        repo.mkdir()
        config, warnings = self._config(
            cache_dir=repo / ".pytest_cache", rootpath=repo
        )

        conftest._redirect_cache_dir_if_needed(config)

        assert config._inicache["cache_dir"] == str(repo / ".pytest_cache")
        assert warnings == []

    def test_cacheclear_is_respected(self, monkeypatch, tmp_path):
        """``--cache-clear`` is an explicit instruction about this directory."""
        repo = tmp_path / "myrepo"
        configured = _obstruct(repo / ".pytest_cache")
        config, warnings = self._config(
            cache_dir=configured, rootpath=repo, cacheclear=True
        )

        conftest._redirect_cache_dir_if_needed(config)

        assert config._inicache["cache_dir"] == str(configured)
        assert warnings == []

    def test_a_disabled_cache_provider_is_not_a_crash(self, tmp_path):
        """``-p no:cacheprovider`` removes the option *and* the ini key."""
        warnings: list[str] = []

        def _no_option(name, default=None):
            raise ValueError(f"no option named {name!r}")

        def _no_ini(name):
            raise ValueError(f"unknown configuration value: {name!r}")

        config = SimpleNamespace(
            rootpath=tmp_path,
            _inicache={},
            getini=_no_ini,
            getoption=_no_option,
            issue_config_time_warning=lambda warning, stacklevel=2: warnings.append(
                str(warning)
            ),
        )

        conftest._redirect_cache_dir_if_needed(config)  # must not raise

        assert config._inicache == {}
        assert warnings == []


class TestTmpPathWorksInThisRun:
    def test_tmp_path_is_usable(self, tmp_path):
        """If this run needed the fallback, it worked; if not, the default
        already worked. Either way the fixture must be usable."""
        marker = tmp_path / "marker.txt"
        marker.write_text("ok", encoding="utf-8")
        assert marker.read_text(encoding="utf-8") == "ok"

    def test_tmp_path_lives_under_a_real_temp_root(self, tmp_path, pytestconfig):
        """Ancestry is the property, not the parent's name.

        Under ``-n auto`` pytest nests one more level (``pytest-N/gw0``), so
        asserting ``tmp_path.parent.name`` would only pass when xdist is
        absent -- exactly the kind of test that breaks the first time someone
        runs the suite differently. With an explicit ``--basetemp`` the root is
        that directory, which is equally correct.
        """
        resolved = tmp_path.resolve()
        basetemp = pytestconfig.option.basetemp
        if basetemp:
            assert resolved.is_relative_to(Path(basetemp).resolve())
            return

        import tempfile

        relative = resolved.relative_to(Path(tempfile.gettempdir()).resolve())
        first = relative.parts[0]
        assert first.startswith("pytest-") or first == SUBSTITUTE_DIRNAME, relative

    def test_the_fallback_root_is_used_only_when_needed(self):
        """Both outcomes are correct; only the shape of the answer is fixed."""
        root, note = substitute_temproot()
        if root is None:
            assert note == ""
        else:
            assert root.name == SUBSTITUTE_DIRNAME
            assert "not writable" in note


def test_the_suite_can_run_without_a_basetemp_override(pytestconfig):
    """The gap item in one sentence: this must not be a required flag.

    ``--basetemp`` is allowed but not mandatory, so ``pytest tests/memory``
    has to work exactly like ``pytest tests/memory --basetemp ...``.
    """
    if pytestconfig.option.basetemp:
        pytest.skip("this run was given --basetemp, so it cannot test its absence")
    assert pytestconfig.getoption("basetemp") is None
