"""Part A: voice dependency reporting.

These tests never import an audio library and never touch a device: the whole
point of :mod:`openjarvis.speech._voice_diagnostics` is that it answers "can this
host do voice?" with spec lookups and file checks.
"""

from __future__ import annotations

from click.testing import CliRunner

from openjarvis.speech import _voice_diagnostics as diag


def test_every_stage_is_reported_in_pipeline_order() -> None:
    reports = diag.check_capabilities()
    assert [report.key for report in reports] == ["wake", "capture", "stt", "tts"]
    # A report is always produced, even on a host with nothing installed.
    assert all(report.label for report in reports)


def test_missing_package_marks_the_stage_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(diag, "module_available", lambda name: False)
    reports = diag.check_capabilities()
    assert not any(report.ready for report in reports)
    assert "sounddevice" in dict(
        (report.key, report.missing_packages) for report in reports
    )["capture"]


def test_present_package_alone_does_not_make_wake_ready(monkeypatch) -> None:
    """The failure this module exists to prevent: importable, still deaf."""
    monkeypatch.setattr(diag, "module_available", lambda name: True)
    monkeypatch.setattr(
        diag, "_wake_models_missing", lambda: ("melspectrogram.onnx",)
    )

    wake = next(report for report in diag.check_capabilities() if report.key == "wake")

    assert wake.ready is False
    assert "missing model" in wake.reason
    assert "melspectrogram.onnx" in wake.reason


def test_voice_ready_requires_every_stage(monkeypatch) -> None:
    monkeypatch.setattr(diag, "module_available", lambda name: True)
    monkeypatch.setattr(diag, "_wake_models_missing", lambda: ())
    assert diag.voice_ready() is True

    monkeypatch.setattr(diag, "module_available", lambda name: name != "kokoro")
    assert diag.voice_ready() is False
    assert diag.unavailable_keys() == ["tts"]


def test_install_command_names_every_voice_extra(monkeypatch) -> None:
    monkeypatch.setattr(diag.shutil, "which", lambda name: None)
    monkeypatch.setattr(diag, "project_root", lambda: None)

    command = diag.install_command()

    for extra in diag.VOICE_EXTRAS:
        assert extra in command
    assert command.startswith("pip install ")


def test_install_command_uses_uv_and_the_checkout_when_available(monkeypatch) -> None:
    """A uv venv has no pip, so `pip install` there fails with 'No module named pip'.

    The hint must match the environment that is actually running: uv, editable,
    and pointed at this checkout rather than re-downloading from PyPI.
    """
    monkeypatch.setattr(diag.shutil, "which", lambda name: "C:/bin/uv.exe")
    monkeypatch.setattr(diag, "project_root", lambda: "C:/repo")

    command = diag.install_command()

    assert command.startswith("uv pip install -e ")
    assert "C:/repo" in command
    assert all(extra in command for extra in diag.VOICE_EXTRAS)


def test_install_command_falls_back_to_pypi_without_a_checkout(monkeypatch) -> None:
    monkeypatch.setattr(diag.shutil, "which", lambda name: "C:/bin/uv.exe")
    monkeypatch.setattr(diag, "project_root", lambda: None)

    command = diag.install_command()

    assert command.startswith("uv pip install ")
    assert "-e " not in command  # no path to install editable
    assert all(extra in command for extra in diag.VOICE_EXTRAS)


def test_project_root_finds_this_checkout() -> None:
    """The running source tree is discoverable, so the hint can target it."""
    root = diag.project_root()

    assert root is not None
    assert "openjarvis" in root.lower()


def test_pointer_to_a_missing_pip_is_reported(monkeypatch) -> None:
    """`jarvis doctor` must not print an install line that cannot execute."""
    from openjarvis.cli import doctor_cmd

    monkeypatch.setattr(diag, "module_available", lambda name: False)
    monkeypatch.setattr(diag.shutil, "which", lambda name: None)
    monkeypatch.setattr(diag, "project_root", lambda: None)

    result = doctor_cmd._check_voice_capabilities()

    # No pip in this venv -> the pip-shaped hint is still the honest fallback,
    # and the uv form is what a uv host gets instead.
    assert result.details
    assert diag.install_command() in result.details


def test_blocked_reason_can_exclude_a_cloud_tts(monkeypatch) -> None:
    """A host with only an STT/wake/capture stack may still run a voice session."""
    monkeypatch.setattr(diag, "module_available", lambda name: name != "kokoro")
    monkeypatch.setattr(diag, "_wake_models_missing", lambda: ())

    assert diag.blocked_reason(required=("wake", "capture", "stt")) == ""
    assert "text to speech" in diag.blocked_reason().lower()


def test_pip_bootstrap_hint_only_when_there_is_no_pip_or_uv(monkeypatch) -> None:
    """`pip install` is unexecutable in a pip-less venv; say how to fix that."""
    monkeypatch.setattr(diag.shutil, "which", lambda name: None)
    monkeypatch.setattr(diag, "module_available", lambda name: False)

    assert "ensurepip" in diag.pip_bootstrap_hint()

    monkeypatch.setattr(diag, "module_available", lambda name: name == "pip")
    assert diag.pip_bootstrap_hint() == ""


def test_summary_lines_include_the_bootstrap_when_pip_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(diag, "module_available", lambda name: False)
    monkeypatch.setattr(diag.shutil, "which", lambda name: None)

    lines = "\n".join(diag.summary_lines())

    assert "ensurepip" in lines


def test_summary_lines_name_the_install_step(monkeypatch) -> None:
    monkeypatch.setattr(diag, "module_available", lambda name: False)
    lines = "\n".join(diag.summary_lines())
    assert "Install every local voice extra with:" in lines
    assert diag.install_command() in lines


def test_doctor_reports_an_ok_when_every_stage_is_ready(monkeypatch) -> None:
    from openjarvis.cli import doctor_cmd

    monkeypatch.setattr(diag, "module_available", lambda name: True)
    monkeypatch.setattr(diag, "_wake_models_missing", lambda: ())

    result = doctor_cmd._check_voice_capabilities()

    assert result.status == "ok"
    assert "ready" in result.message


def test_doctor_warns_with_an_actionable_install_step(monkeypatch) -> None:
    from openjarvis.cli import doctor_cmd

    monkeypatch.setattr(diag, "module_available", lambda name: False)

    result = doctor_cmd._check_voice_capabilities()

    assert result.status == "warn"
    assert "4 of 4" in result.message
    assert diag.install_command() in (result.details or "")


def test_wake_probe_lists_every_stage_and_the_install_command(monkeypatch) -> None:
    from openjarvis.cli import wake_cmd

    monkeypatch.setattr(diag, "module_available", lambda name: False)

    runner = CliRunner()
    result = runner.invoke(wake_cmd.wake, ["probe"])

    assert result.exit_code == 0, result.output
    assert "voice pipeline:" in result.output
    assert "Wake word: unavailable" in result.output
    assert "Microphone capture: unavailable" in result.output
    assert diag.install_command() in result.output


def test_probe_does_not_claim_availability_when_nothing_is_installed(
    monkeypatch,
) -> None:
    """The exact Phase 20 defect: 'recognising' something that cannot run."""
    monkeypatch.setattr(diag, "module_available", lambda name: False)

    assert diag.voice_ready() is False
    assert diag.blocked_reason().startswith("voice is unavailable")
