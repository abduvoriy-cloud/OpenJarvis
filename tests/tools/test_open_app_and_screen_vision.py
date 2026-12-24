"""Focused tests for desktop_open_app and vision_screen tools."""

from __future__ import annotations

from types import SimpleNamespace

from openjarvis.core.config import JarvisConfig
from openjarvis.tools.desktop import DesktopOpenAppTool
from openjarvis.tools.desktop_safety import DESKTOP_TOOL_NAMES, is_desktop_tool_name


class _FakeBackend:
    name = "fake"

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def open_app(self, app_id: str, *, timeout: float):
        self.calls.append((app_id, str(timeout)))
        if app_id == "explorer":
            return {"launched": False}
        return {"launched": True, "app_id": app_id, "pid": 4242, "window_id": "hwnd:7"}


def test_open_app_is_registered_as_desktop_tool():
    assert "desktop_open_app" in DESKTOP_TOOL_NAMES
    assert is_desktop_tool_name("desktop_open_app")
    tool = DesktopOpenAppTool(backend=_FakeBackend())
    spec = tool.spec
    assert spec.name == "desktop_open_app"
    assert spec.category == "desktop"
    assert spec.required_capabilities == ["system:admin"]
    assert spec.requires_confirmation is False


def test_open_app_accepts_allowlisted_aliases_and_reports_pid():
    backend = _FakeBackend()
    result = DesktopOpenAppTool(backend=backend).execute(app_id="Calculator")
    assert result.success is True
    assert backend.calls == [("calc", "15.0")]
    assert "Calculator" in result.content
    assert "4242" in result.content
    assert result.metadata["app_id"] == "calc"
    assert result.metadata["launched"] is True


def test_open_app_blocks_arbitrary_executables_and_paths():
    backend = _FakeBackend()
    tool = DesktopOpenAppTool(backend=backend)
    for bad in ("powershell", "C:\\Windows\\System32\\cmd.exe", "cmd /c calc", "../evil"):
        result = tool.execute(app_id=bad)
        assert result.success is False
        assert result.metadata["failure_category"] == "permission_denied"
    assert backend.calls == []


def test_open_app_reports_unconfirmed_launch_as_failure():
    result = DesktopOpenAppTool(backend=_FakeBackend()).execute(app_id="explorer")
    assert result.success is False
    assert result.metadata["failure_category"] == "tool_error"


def _vision_config(enabled: bool = True) -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.tools.desktop.enabled = enabled
    return cfg


def test_vision_screen_is_blocked_when_desktop_access_disabled():
    from openjarvis.tools.vision_tools import VisionScreenTool

    tool = VisionScreenTool(engine=object(), config=_vision_config(False))
    result = tool.execute(question="what is open?")
    assert result.success is False
    assert result.metadata["failure_category"] == "permission_denied"
    assert result.metadata["blocked"] is True


def test_vision_screen_runs_local_vision_service(monkeypatch):
    from openjarvis.tools import vision_tools
    from openjarvis.vision import service as vision_service_mod

    captured: dict = {}

    class FakeVisionService:
        def __init__(self, engine, engine_key, config=None):
            captured["engine_key"] = engine_key
            captured["config"] = config

        def analyze(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                answer="Notepad is open showing hello.txt.",
                provider="model",
                ocr={"lines": ["hello.txt", "Hello"]},
                model={"model": "qwen3.5:4b", "engine": "ollama"},
                images=[{"index": 0, "width": 1280}],
                warnings=[],
            )

    monkeypatch.setattr(vision_service_mod, "VisionService", FakeVisionService)
    cfg = _vision_config(True)
    engine = SimpleNamespace(engine_id="ollama")
    tool = vision_tools.VisionScreenTool(engine=engine, model="", config=cfg)
    result = tool.execute(question="what is open?", max_width=99999)

    assert result.success is True
    assert "Notepad is open" in result.content
    assert captured["engine_key"] == "ollama"
    assert captured["source"] == "screen"
    assert captured["question"] == "what is open?"
    assert captured["remember"] is False
    assert captured["max_width"] == 1920
    assert captured["max_height"] == 720
    assert result.metadata["ocr_line_count"] == 2
    assert result.metadata["model"]["model"] == "qwen3.5:4b"


def test_vision_screen_reports_failure_cleanly(monkeypatch):
    from openjarvis.tools import vision_tools
    from openjarvis.vision import service as vision_service_mod

    class BrokenVisionService:
        def __init__(self, engine, engine_key, config=None):
            pass

        def analyze(self, **kwargs):
            raise RuntimeError("no vision model installed")

    monkeypatch.setattr(vision_service_mod, "VisionService", BrokenVisionService)
    tool = vision_tools.VisionScreenTool(
        engine=SimpleNamespace(engine_id="ollama"), config=_vision_config(True)
    )
    result = tool.execute()

    assert result.success is False
    assert "Screen vision failed" in result.content
    assert result.metadata["failure_category"] == "tool_error"
