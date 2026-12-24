"""Tests for the file_read tool."""

from __future__ import annotations

import pytest

from openjarvis.tools.file_read import FileReadTool


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    """Give the no-argument constructor a real allow-list.

    ``FileReadTool()`` reads ``[security] allowed_dirs`` from the ambient
    config. Leaving that empty now correctly denies every read (P1-17), so the
    size/encoding/sensitive-file tests below need an explicit sandbox rather
    than relying on the old "empty means everywhere" defect.
    """
    from openjarvis.core.config import JarvisConfig

    cfg = JarvisConfig()
    cfg.security.allowed_dirs = [str(tmp_path)]
    monkeypatch.setattr("openjarvis.core.config.load_config", lambda *a, **k: cfg)


class TestFileReadTool:
    def test_spec(self):
        tool = FileReadTool()
        assert tool.spec.name == "file_read"
        assert tool.spec.category == "filesystem"

    def test_no_path(self):
        tool = FileReadTool()
        result = tool.execute(path="")
        assert result.success is False

    def test_file_not_found(self, tmp_path):
        tool = FileReadTool()
        result = tool.execute(path=str(tmp_path / "nonexistent" / "file.txt"))
        assert result.success is False
        assert "File not found" in result.content

    def test_read_file(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("hello world\nsecond line\n", encoding="utf-8")
        tool = FileReadTool()
        result = tool.execute(path=str(f))
        assert result.success is True
        assert "hello world" in result.content
        assert result.metadata["size_bytes"] > 0

    def test_max_lines(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("line1\nline2\nline3\nline4\n", encoding="utf-8")
        tool = FileReadTool()
        result = tool.execute(path=str(f), max_lines=2)
        assert result.success is True
        assert "line1" in result.content
        assert "line2" in result.content
        assert "line3" not in result.content

    def test_allowed_dirs_blocks(self, tmp_path):
        f = tmp_path / "secret.txt"
        f.write_text("secret data", encoding="utf-8")
        tool = FileReadTool(allowed_dirs=["/some/other/dir"])
        result = tool.execute(path=str(f))
        assert result.success is False
        assert "Access denied" in result.content

    def test_allowed_dirs_permits(self, tmp_path):
        f = tmp_path / "ok.txt"
        f.write_text("ok data", encoding="utf-8")
        tool = FileReadTool(allowed_dirs=[str(tmp_path)])
        result = tool.execute(path=str(f))
        assert result.success is True
        assert "ok data" in result.content

    def test_directory_not_file(self, tmp_path):
        tool = FileReadTool()
        result = tool.execute(path=str(tmp_path))
        assert result.success is False
        assert "Not a file" in result.content

    def test_blocks_env_file(self, tmp_path):
        f = tmp_path / ".env"
        f.write_text("SECRET=foo", encoding="utf-8")
        tool = FileReadTool()
        result = tool.execute(path=str(f))
        assert result.success is False
        assert "sensitive" in result.content.lower()

    def test_blocks_pem_file(self, tmp_path):
        f = tmp_path / "server.pem"
        f.write_text("-----BEGIN CERTIFICATE-----", encoding="utf-8")
        tool = FileReadTool()
        result = tool.execute(path=str(f))
        assert result.success is False
        assert "sensitive" in result.content.lower()

    def test_blocks_credentials_json(self, tmp_path):
        f = tmp_path / "credentials.json"
        f.write_text('{"token": "abc"}', encoding="utf-8")
        tool = FileReadTool()
        result = tool.execute(path=str(f))
        assert result.success is False
        assert "sensitive" in result.content.lower()

    @pytest.mark.parametrize(
        "alias_name,target_name", [("notes.txt", ".env"), (".env", "notes.txt")]
    )
    def test_blocks_symlink_alias_to_sensitive_file(
        self, tmp_path, alias_name, target_name
    ):
        sensitive = tmp_path / target_name
        sensitive.write_text("SECRET=foo", encoding="utf-8")
        alias = tmp_path / alias_name
        try:
            alias.symlink_to(sensitive)
        except OSError:
            pytest.skip("filesystem does not permit creating symlinks")

        result = FileReadTool().execute(path=str(alias))

        assert result.success is False
        assert "sensitive" in result.content.lower()
        assert "SECRET=foo" not in result.content

    def test_allows_normal_py_files(self, tmp_path):
        f = tmp_path / "main.py"
        f.write_text("print('hello')", encoding="utf-8")
        tool = FileReadTool()
        result = tool.execute(path=str(f))
        assert result.success is True


class TestEmptyAllowListDenies:
    """P1-17: an empty ``allowed_dirs`` is a deny, never "anywhere on disk"."""

    def test_explicit_empty_list_denies_a_readable_file(self, tmp_path):
        f = tmp_path / "plain.txt"
        f.write_text("should not be readable", encoding="utf-8")

        result = FileReadTool(allowed_dirs=[]).execute(path=str(f))

        assert result.success is False
        assert "no allowed directories" in result.content.lower()

    def test_ambient_empty_policy_denies_rather_than_unrestricting(
        self, tmp_path, monkeypatch
    ):
        from openjarvis.core.config import JarvisConfig

        cfg = JarvisConfig()  # allowed_dirs defaults to []
        monkeypatch.setattr("openjarvis.core.config.load_config", lambda *a, **k: cfg)
        f = tmp_path / "plain.txt"
        f.write_text("should not be readable", encoding="utf-8")

        result = FileReadTool().execute(path=str(f))

        assert result.success is False
        assert "no allowed directories" in result.content.lower()

    def test_missing_path_does_not_leak_existence(self, tmp_path):
        missing = tmp_path / "definitely-missing.txt"

        result = FileReadTool(allowed_dirs=[]).execute(path=str(missing))

        assert result.success is False
        assert "no allowed directories" in result.content.lower()
        assert "not found" not in result.content.lower()

    def test_outside_path_is_denied_before_existence_is_checked(self, tmp_path):
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        missing_outside = tmp_path / "missing-outside.txt"

        result = FileReadTool(allowed_dirs=[str(allowed)]).execute(
            path=str(missing_outside)
        )

        assert result.success is False
        assert "outside allowed directories" in result.content
        assert "not found" not in result.content.lower()

    def test_directory_inside_sandbox_still_reports_not_a_file(self, tmp_path):
        result = FileReadTool(allowed_dirs=[str(tmp_path)]).execute(path=str(tmp_path))

        assert result.success is False
        assert "Not a file" in result.content


class TestReadAnywhereOptIn:
    """``security.allow_read_anywhere`` is the only escape from the deny."""

    def test_explicit_opt_in_permits_a_path_outside_the_list(self, tmp_path):
        box = tmp_path / "box"
        box.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_text("outside content", encoding="utf-8")

        tool = FileReadTool(allowed_dirs=[], allow_read_anywhere=True)
        result = tool.execute(path=str(outside))

        assert result.success is True
        assert result.content == "outside content"

    def test_opt_in_still_blocks_sensitive_files(self, tmp_path):
        secret = tmp_path / ".env"
        secret.write_text("SECRET=foo", encoding="utf-8")

        result = FileReadTool(allowed_dirs=[], allow_read_anywhere=True).execute(
            path=str(secret)
        )

        assert result.success is False
        assert "sensitive" in result.content.lower()
        assert "SECRET=foo" not in result.content

    def test_opt_in_comes_from_config_when_no_explicit_policy(
        self, tmp_path, monkeypatch
    ):
        from openjarvis.core.config import JarvisConfig

        cfg = JarvisConfig()
        cfg.security.allowed_dirs = []
        cfg.security.allow_read_anywhere = True
        monkeypatch.setattr("openjarvis.core.config.load_config", lambda *a, **k: cfg)
        target = tmp_path / "note.txt"
        target.write_text("from config opt-in", encoding="utf-8")

        assert FileReadTool().execute(path=str(target)).success is True

    def test_explicit_empty_policy_ignores_the_config_opt_in(
        self, tmp_path, monkeypatch
    ):
        from openjarvis.core.config import JarvisConfig

        cfg = JarvisConfig()
        cfg.security.allow_read_anywhere = True
        monkeypatch.setattr("openjarvis.core.config.load_config", lambda *a, **k: cfg)
        target = tmp_path / "note.txt"
        target.write_text("must stay denied", encoding="utf-8")

        result = FileReadTool(allowed_dirs=[]).execute(path=str(target))

        assert result.success is False
        assert "no allowed directories" in result.content.lower()

    def test_opt_in_does_not_widen_file_write(self, tmp_path):
        from openjarvis.tools.file_write import FileWriteTool

        target = tmp_path / "written.txt"
        write = FileWriteTool(allowed_dirs=[])
        result = write.execute(path=str(target), content="nope")

        assert result.success is False
        assert not target.exists()
