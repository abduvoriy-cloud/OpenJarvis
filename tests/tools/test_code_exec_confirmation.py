"""Code-execution tools must ask before running.

`code_interpreter` runs an interpreter on this machine and `docker_shell_exec`
runs shell commands; neither was gated, while `shell_exec` and `git_commit`
were. These tests pin the gate and, for `code_interpreter`, the fact that the
Windows path says out loud that it has no OS resource limits.
"""

from __future__ import annotations

import logging
import os

import pytest

import openjarvis.tools.code_interpreter as code_mod
from openjarvis.core.types import ToolCall
from openjarvis.tools._stubs import ToolExecutor
from openjarvis.tools.code_interpreter import CodeInterpreterTool
from openjarvis.tools.docker_shell_exec import (
    DockerShellExecTool,
    set_active_container,
)


def _call(name: str, **arguments) -> ToolCall:
    import json

    return ToolCall(id="1", name=name, arguments=json.dumps(arguments))


class TestCodeInterpreterConfirmation:
    def test_the_spec_requires_confirmation(self):
        assert CodeInterpreterTool().spec.requires_confirmation is True

    def test_no_callback_blocks_the_code(self):
        executor = ToolExecutor([CodeInterpreterTool()])

        result = executor.execute(_call("code_interpreter", code="print(42)"))

        assert result.success is False
        assert "requires confirmation" in result.content
        # If it had run, the output would be "42" - the confirmation message
        # must replace the result, not accompany it.
        assert "42" not in result.content

    def test_approval_runs_the_code(self):
        executor = ToolExecutor(
            [CodeInterpreterTool()],
            interactive=True,
            confirm_callback=lambda _prompt: True,
        )

        result = executor.execute(_call("code_interpreter", code="print(42)"))

        assert result.success is True
        assert result.content.strip() == "42"

    def test_refusal_denies_the_code(self):
        asked: list[str] = []
        executor = ToolExecutor(
            [CodeInterpreterTool()],
            interactive=True,
            confirm_callback=lambda prompt: asked.append(prompt) or False,
        )

        result = executor.execute(_call("code_interpreter", code="print(42)"))

        assert result.success is False
        assert "denied by user" in result.content
        assert len(asked) == 1
        assert "code_interpreter" in asked[0]

    def test_the_reduced_windows_isolation_is_stated_once(self, caplog, monkeypatch):
        monkeypatch.setattr(code_mod, "_warned_about_limits", False)
        tool = CodeInterpreterTool()

        with caplog.at_level(logging.WARNING, logger=code_mod.__name__):
            tool.execute(code="print(1)")
            tool.execute(code="print(2)")

        warnings = [
            r.getMessage()
            for r in caplog.records
            if r.levelno >= logging.WARNING and "resource limits" in r.getMessage()
        ]
        if os.name == "posix":
            # POSIX really does install them, so there is nothing to warn about.
            assert warnings == []
            assert code_mod._warned_about_limits is False
        else:
            assert len(warnings) == 1, warnings
            # The message has to say what is missing and what still applies.
            assert "RLIMIT_AS" in warnings[0]
            assert "wall-clock timeout" in warnings[0]
            assert "code_interpreter_docker" in warnings[0]


class TestDockerShellExecConfirmation:
    def test_without_a_container_confirmation_is_required(self):
        tool = DockerShellExecTool()

        assert tool.spec.requires_confirmation is True

    def test_a_bound_container_is_the_unattended_opt_in(self):
        tool = DockerShellExecTool()
        set_active_container("tbv21-test-container")
        try:
            assert tool.spec.requires_confirmation is False
        finally:
            set_active_container(None)

        assert tool.spec.requires_confirmation is True

    def test_confirmation_is_not_the_only_guard(self):
        """Even with enforcement off, there is no container to run in."""
        executor = ToolExecutor([DockerShellExecTool()], enforce_confirmation=False)

        result = executor.execute(_call("docker_shell_exec", command="ls"))

        assert result.success is False
        assert "No active task container" in result.content


@pytest.fixture(autouse=True)
def _clear_container():
    set_active_container(None)
    yield
    set_active_container(None)
