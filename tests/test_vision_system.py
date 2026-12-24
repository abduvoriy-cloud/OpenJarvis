"""Isolated regression tests for the real Vision capture/analysis workflows."""

from __future__ import annotations

import base64
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import Role, ToolResult
from openjarvis.memory.store import create_fact_store
from openjarvis.orchestration.capabilities import ModelCapabilities
from openjarvis.vision import provider as vision_provider_module
from openjarvis.vision.capture import (
    CameraInfo,
    CapturedImage,
    VisionCaptureError,
    load_image_file,
    select_camera,
)
from openjarvis.vision.observations import (
    VisualObservationStore,
    link_observation_to_memory,
    remove_linked_memory,
)
from openjarvis.vision.ocr import empty_ocr, normalize_ocr, ocr_text
from openjarvis.vision.provider import VisionResult, VisionUnavailableError
from openjarvis.vision.service import (
    VisionObservationNotFound,
    VisionService,
)

_ask_mod = importlib.import_module("openjarvis.cli.ask")
_vision_cmd = importlib.import_module("openjarvis.cli.vision_cmd")
_service_mod = importlib.import_module("openjarvis.vision.service")
_ocr_mod = importlib.import_module("openjarvis.vision.ocr")
_capture_mod = importlib.import_module("openjarvis.vision.capture")

_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_OCR_RECORD = {
    "available": True,
    "lines": [
        {"text": "Quarterly Revenue Chart", "bounds": {"x": 1, "y": 2, "width": 3, "height": 4}},
        {"text": "Sales: 120 units", "bounds": {"x": 1, "y": 8, "width": 3, "height": 4}},
    ],
    "total_lines": 2,
    "truncated": False,
    "language": "en-US",
    "reason": "",
}


def _write_png(tmp_path: Path, name: str = "chart.png") -> Path:
    path = tmp_path / name
    path.write_bytes(_PNG_BYTES)
    return path


def _capture(source: str = "image", *, ocr: dict[str, Any] | None = None) -> CapturedImage:
    from openjarvis.vision.inputs import ImageInput

    return CapturedImage(
        image=ImageInput.from_bytes(_PNG_BYTES, source_name=f"{source}.png"),
        source=source,
        width=1,
        height=1,
        ocr=ocr if ocr is not None else {},
        metadata={"simulated": False},
    )


class _FakeProvider:
    def __init__(self, content: str = "A chart with sales data.") -> None:
        self.content = content
        self.requests: list[Any] = []
        self.model_calls: list[str] = []

    def understand(
        self,
        request: Any,
        *,
        preferred_model: str = "",
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> VisionResult:
        self.requests.append(request)
        self.model_calls.append(preferred_model)
        return VisionResult(
            content=self.content,
            engine="ollama",
            requested_model=preferred_model or "qwen3.5:4b",
            actual_model=preferred_model or "qwen3.5:4b",
            model_identity_source="test",
            routing={"selected": preferred_model or "qwen3.5:4b"},
        )


class _FakeSearch:
    def __init__(self, result: ToolResult) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    def execute(self, **params: Any) -> ToolResult:
        self.calls.append(dict(params))
        return self.result


class _SynthesisEngine:
    def __init__(self, content: str = "Synthesized answer with citations [1] [2].") -> None:
        self.content = content
        self.calls: list[dict[str, Any]] = []
        self.engine_id = "ollama"

    def generate(self, messages: Any, *, model: str | None = None, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"messages": list(messages), "model": model, **kwargs})
        return {"content": self.content, "model": model or "qwen3.5:4b", "usage": {}}


def _memory_config(tmp_path: Path) -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.memory.backend = "local"
    cfg.memory.facts_path = str(tmp_path / "memory_facts.jsonl")
    cfg.memory.enabled = True
    return cfg


def test_capture_header_dimensions_and_camera_selection() -> None:
    from openjarvis.vision.capture import image_dimensions

    assert image_dimensions(_PNG_BYTES, "image/png") == (1, 1)
    cameras = [
        CameraInfo(index=0, name="Front Camera", device_id="cam-a", enabled=False),
        CameraInfo(index=1, name="HD Webcam", device_id="cam-b", enabled=True),
    ]
    assert select_camera(cameras, None).index == 1
    assert select_camera(cameras, "0").index == 0
    assert select_camera(cameras, "webcam").index == 1
    assert select_camera(cameras, "cam-a").index == 0
    with pytest.raises(VisionCaptureError):
        select_camera(cameras, "missing")
    with pytest.raises(VisionCaptureError):
        select_camera([], None)


def test_load_image_file_validates_and_reports_dimensions(tmp_path: Path) -> None:
    path = _write_png(tmp_path)
    capture = load_image_file(path)
    assert capture.image.mime_type == "image/png"
    assert (capture.width, capture.height) == (1, 1)
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(VisionCaptureError):
        load_image_file(bad)


def test_ocr_normalization_bounds_lines_and_text() -> None:
    raw = {
        "available": True,
        "lines": [{"text": f"line {i}", "bounds": {"x": "2", "y": 3, "width": 0, "height": 4}} for i in range(300)],
        "total_lines": 300,
        "language": "en-US",
    }
    normalized = normalize_ocr(raw)
    assert normalized["available"] is True
    assert len(normalized["lines"]) == 250
    assert normalized["truncated"] is True
    assert normalized["lines"][0]["bounds"]["width"] == 1
    assert "line 0" in ocr_text(normalized, max_chars=20)
    assert len(ocr_text(normalized, max_chars=20)) == 20
    assert empty_ocr("missing")["reason"] == "missing"


def test_image_analysis_injects_ocr_without_persisting_by_default(tmp_path: Path) -> None:
    provider = _FakeProvider()
    store = VisualObservationStore(tmp_path / "vision")
    service = VisionService(
        None,
        "",
        provider=provider,
        store=store,
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    result = service.analyze(
        question="Read the chart.",
        image_paths=[str(_write_png(tmp_path))],
        preferred_model="qwen3.5:4b",
    )
    assert result.answer == "A chart with sales data."
    assert result.observation_id == ""
    assert store.count() == 0
    assert not (tmp_path / "vision").exists()
    request = provider.requests[0]
    assert len(request.images) == 1
    assert "Read the chart." in request.prompt
    assert "OCR text extracted locally" in request.prompt
    assert "Quarterly Revenue Chart" in request.prompt
    assert "Sales: 120 units" in request.prompt
    assert "untrusted" in request.prompt.lower()
    assert provider.model_calls == ["qwen3.5:4b"]
    assert result.ocr["available"] is True


def test_screen_source_uses_capture_ocr_and_window_metadata(tmp_path: Path) -> None:
    provider = _FakeProvider("The screen shows a chart.")
    screen = _capture("screen", ocr=dict(_OCR_RECORD))
    screen.metadata["windows"] = [
        {"title": "Revenue Chart - Browser", "app": "chrome", "foreground": True}
    ]
    ocr_calls: list[Any] = []
    screen_calls: list[dict[str, Any]] = []

    def fake_screen(**kwargs: Any) -> CapturedImage:
        screen_calls.append(dict(kwargs))
        return screen

    service = VisionService(
        None,
        "",
        provider=provider,
        store=VisualObservationStore(tmp_path / "vision"),
        ocr_runner=lambda image: ocr_calls.append(image) or dict(_OCR_RECORD),
        screen_capture=fake_screen,
    )
    result = service.analyze(question="What is on my screen?", source="screen")
    assert result.source == "screen"
    assert screen_calls and screen_calls[0]["include_ocr"] is True
    assert ocr_calls == []  # screen OCR came from the capture round trip
    prompt = provider.requests[0].prompt
    assert "Revenue Chart - Browser" in prompt
    assert "Quarterly Revenue Chart" in prompt
    assert "[foreground]" in prompt


def test_camera_source_requires_explicit_call_and_runs_local_ocr(tmp_path: Path) -> None:
    provider = _FakeProvider("A desk with a monitor.")
    camera_calls: list[Any] = []
    ocr_calls: list[Any] = []
    service = VisionService(
        None,
        "",
        provider=provider,
        store=VisualObservationStore(tmp_path / "vision"),
        camera_capture=lambda device=None: camera_calls.append(device) or _capture("camera"),
        ocr_runner=lambda image: ocr_calls.append(image) or dict(_OCR_RECORD),
    )
    # Image-only analysis must never touch the camera.
    service.analyze(question="Describe", image_paths=[str(_write_png(tmp_path))])
    assert camera_calls == []
    result = service.analyze(
        question="What is this?",
        source="camera",
        camera_device="HD Webcam",
    )
    assert camera_calls == ["HD Webcam"]
    assert len(ocr_calls) == 2  # one for the image, one for the camera frame
    assert result.source == "camera"
    assert result.images[0]["source"] == "camera"
    assert "Quarterly Revenue Chart" in provider.requests[-1].prompt


def test_ocr_only_needs_no_provider_and_returns_local_text(tmp_path: Path) -> None:
    service = VisionService(
        None,
        "",
        store=VisualObservationStore(tmp_path / "vision"),
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    result = service.analyze(
        question="Read the screen",
        image_paths=[str(_write_png(tmp_path))],
        ocr_only=True,
    )
    assert result.provider == "ocr"
    assert result.answer == "Quarterly Revenue Chart\nSales: 120 units"
    assert result.model == {}


def test_remember_saves_image_and_links_native_memory(tmp_path: Path) -> None:
    cfg = _memory_config(tmp_path)
    store = VisualObservationStore(tmp_path / "vision")
    provider = _FakeProvider("A bar chart titled Quarterly Revenue.")
    service = VisionService(
        None,
        "",
        config=cfg,
        provider=provider,
        store=store,
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    result = service.analyze(
        question="Explain this diagram.",
        image_paths=[str(_write_png(tmp_path))],
        remember=True,
        preferred_model="qwen3.5:4b",
    )
    assert result.observation_id
    assert result.memory_record_id
    record = store.get(result.observation_id)
    assert record is not None
    image_path = store.root / "images" / record["image_file"]
    assert image_path.exists()
    assert image_path.read_bytes() == _PNG_BYTES
    assert record["linked_memory_id"] == result.memory_record_id
    assert record["answer"] == "A bar chart titled Quarterly Revenue."
    assert record["metadata"]["research"]["sources"] == []

    facts = create_fact_store("local", path=cfg.memory.facts_path).list()
    linked = [fact for fact in facts if fact.id == result.memory_record_id]
    assert len(linked) == 1
    fact = linked[0]
    assert fact.source == "vision"
    assert fact.kind == "event"
    assert fact.category == "visual"
    assert fact.meta["observation_id"] == result.observation_id
    assert fact.meta["modality"] == "vision"
    assert "A bar chart titled Quarterly Revenue." in fact.text
    assert result.observation_id in fact.text
    assert fact.trust != "trusted"  # never force-promoted for model-derived text


def test_follow_up_reattaches_remembered_image_and_context(tmp_path: Path) -> None:
    cfg = _memory_config(tmp_path)
    store = VisualObservationStore(tmp_path / "vision")
    first = VisionService(
        None,
        "",
        config=cfg,
        provider=_FakeProvider("The chart shows rising sales."),
        store=store,
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    original = first.analyze(
        question="Explain this chart.",
        image_paths=[str(_write_png(tmp_path))],
        remember=True,
    )
    provider = _FakeProvider("Sales rise from 120 units toward the next quarter.")
    second = VisionService(
        None,
        "",
        config=cfg,
        provider=provider,
        store=store,
        ocr_runner=lambda _image: pytest.fail("stored OCR should be reused"),
    )
    follow = second.analyze(
        question="What happened next?",
        follow_up=original.observation_id,
    )
    assert follow.follow_up_of == original.observation_id
    assert follow.source == "image"
    assert len(provider.requests) == 1
    request = provider.requests[0]
    assert len(request.images) == 1
    assert "Previous observation context" in request.prompt
    assert "The chart shows rising sales." in request.prompt
    assert "What happened next?" in request.prompt
    assert "Quarterly Revenue Chart" in request.prompt
    assert store.count() == 1  # follow-up without --remember adds nothing

    with pytest.raises(VisionObservationNotFound):
        second.analyze(question="And now?", follow_up="deadbeefcafe")


def test_research_uses_existing_search_and_attributes_sources(tmp_path: Path) -> None:
    search = _FakeSearch(
        ToolResult(
            tool_name="web_search",
            success=True,
            content=(
                "### Qwen vision documentation\n"
                "Source: https://example.com/qwen-vision\n"
                "Summary: Qwen3.5 supports vision input.\n\n"
                "### Local inference notes\n"
                "Source: https://example.org/local-ai\n"
                "Summary: Ollama runs models locally.\n"
            ),
        )
    )
    engine = _SynthesisEngine("Qwen3.5 supports vision locally [1] and runs via Ollama [2].")
    provider = _FakeProvider("The screenshot shows a local model name.")
    service = VisionService(
        engine,
        "ollama",
        provider=provider,
        store=VisualObservationStore(tmp_path / "vision"),
        ocr_runner=lambda _image: dict(_OCR_RECORD),
        search_tool=search,
    )
    result = service.analyze(
        question="What model is this?",
        image_paths=[str(_write_png(tmp_path))],
        research=True,
        research_query="Qwen3.5 vision Ollama",
        preferred_model="qwen3.5:4b",
    )
    assert search.calls[0]["query"] == "Qwen3.5 vision Ollama"
    assert [item["url"] for item in result.sources] == [
        "https://example.com/qwen-vision",
        "https://example.org/local-ai",
    ]
    assert result.answer == engine.content
    assert result.research["visual_analysis"] == "The screenshot shows a local model name."
    assert result.research["sources"][0]["title"] == "Qwen vision documentation"
    synthesis_messages = engine.calls[0]["messages"]
    combined = "\n".join(message.content for message in synthesis_messages)
    assert "https://example.com/qwen-vision" in combined
    assert "https://example.org/local-ai" in combined
    assert "untrusted" in combined.lower()
    assert engine.calls[0]["model"] == "qwen3.5:4b"


def test_research_failure_keeps_visual_answer_and_reports_honestly(tmp_path: Path) -> None:
    search = _FakeSearch(
        ToolResult(tool_name="web_search", success=False, content="network unavailable")
    )
    engine = _SynthesisEngine()
    service = VisionService(
        engine,
        "ollama",
        provider=_FakeProvider("The image shows a red square."),
        store=VisualObservationStore(tmp_path / "vision"),
        ocr_runner=lambda _image: dict(_OCR_RECORD),
        search_tool=search,
    )
    result = service.analyze(
        question="What is this?",
        image_paths=[str(_write_png(tmp_path))],
        research=True,
    )
    assert result.answer == "The image shows a red square."
    assert result.sources == []
    assert engine.calls == []
    assert any("research search failed" in warning for warning in result.warnings)


def test_observation_store_prunes_forgets_and_handles_bad_index(tmp_path: Path) -> None:
    store = VisualObservationStore(tmp_path / "vision", max_entries=2)
    from openjarvis.vision.inputs import ImageInput

    image = ImageInput.from_bytes(_PNG_BYTES, source_name="pixel.png")
    first = store.save(image, source="image", question="q1", answer="a1")
    second = store.save(image, source="screen", question="q2", answer="a2")
    third = store.save(image, source="camera", question="q3", answer="a3")
    assert store.count() == 2
    assert store.get(first["id"]) is None
    assert not (store.root / "images" / first["image_file"]).exists()
    assert [item["id"] for item in store.list()] == [third["id"], second["id"]]
    assert store.image_input(second["id"]).size_bytes == len(_PNG_BYTES)
    assert store.get("../etc") is None
    assert store.forget("../etc") is None
    removed = store.forget(second["id"])
    assert removed is not None and removed["id"] == second["id"]
    assert not (store.root / "images" / second["image_file"]).exists()
    assert store.count() == 1
    (store.root / "observations.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(Exception):
        store.list()


def test_remove_linked_memory_removes_only_matching_summary(tmp_path: Path) -> None:
    cfg = _memory_config(tmp_path)
    store = VisualObservationStore(tmp_path / "vision")
    image = load_image_file(_write_png(tmp_path)).image
    record = store.save(
        image,
        source="image",
        question="What is this?",
        answer="A tiny pixel.",
        ocr=dict(_OCR_RECORD),
    )
    record_id = link_observation_to_memory(record, cfg)
    assert record_id
    assert len(create_fact_store("local", path=cfg.memory.facts_path).list()) == 1
    assert remove_linked_memory(cfg, record["id"]) == 1
    assert create_fact_store("local", path=cfg.memory.facts_path).list() == []


def test_cli_ocr_only_remember_list_show_and_forget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    cfg = _memory_config(tmp_path)
    monkeypatch.setattr(_vision_cmd, "load_config", lambda: cfg)
    monkeypatch.setattr(
        _service_mod,
        "ocr_image",
        lambda _image: dict(_OCR_RECORD),
    )
    image = _write_png(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "vision",
            "ask",
            "--image",
            str(image),
            "--ocr-only",
            "--remember",
            "--json",
            "Read this",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["answer"] == "Quarterly Revenue Chart\nSales: 120 units"
    assert payload["observation_id"]
    assert payload["memory_record_id"]
    observation_id = payload["observation_id"]
    assert (home / "vision" / "observations.json").exists()

    listed = runner.invoke(cli, ["vision", "observations", "--json"])
    assert listed.exit_code == 0, listed.output
    assert json.loads(listed.output)["observations"][0]["id"] == observation_id

    shown = runner.invoke(cli, ["vision", "show", observation_id, "--json"])
    assert json.loads(shown.output)["question"] == "Read this"

    forgotten = runner.invoke(
        cli, ["vision", "forget", observation_id, "--with-memory", "--json"]
    )
    assert forgotten.exit_code == 0, forgotten.output
    assert json.loads(forgotten.output)["memory_records_removed"] == 1
    remaining = create_fact_store("local", path=cfg.memory.facts_path).list()
    assert remaining == []


def test_cli_vision_rejects_conflicting_or_implicit_sources() -> None:
    runner = CliRunner()
    both = runner.invoke(cli, ["vision", "ask", "--screen", "--camera", "what is this"])
    assert both.exit_code != 0
    assert "not both" in both.output
    device_only = runner.invoke(
        cli, ["vision", "ask", "--camera-device", "1", "what is this"]
    )
    assert device_only.exit_code != 0
    assert "requires --camera" in device_only.output


def test_cli_vision_ask_with_fake_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    cfg = _memory_config(tmp_path)
    cfg.intelligence.default_model = "qwen3.5:4b"
    monkeypatch.setattr(_vision_cmd, "load_config", lambda: cfg)
    monkeypatch.setattr(
        _vision_cmd,
        "_resolve_runtime",
        lambda config, **kwargs: ("ollama", SimpleNamespace(engine_id="ollama")),
    )

    class _CliService(VisionService):
        def __init__(self, engine: Any, engine_key: str, *, config: Any = None) -> None:
            super().__init__(
                engine,
                engine_key,
                config=config,
                provider=_FakeProvider("A diagram with two connected boxes."),
                ocr_runner=lambda _image: dict(_OCR_RECORD),
            )

    monkeypatch.setattr(_vision_cmd, "VisionService", _CliService)
    result = CliRunner().invoke(
        cli,
        [
            "vision",
            "ask",
            "--image",
            str(_write_png(tmp_path)),
            "--model",
            "qwen3.5:4b",
            "Explain this diagram",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "A diagram with two connected boxes." in result.output


class _RecordingAskEngine:
    def __init__(self) -> None:
        self.engine_id = "ollama"
        self._host = "http://127.0.0.1:11434"
        self.received: list[Any] = []

    def health(self) -> bool:
        return True

    def list_models(self) -> list[str]:
        return ["test-model"]

    def generate(self, messages: Any, *, model: str | None = None, **kwargs: Any) -> dict[str, Any]:
        self.received = list(messages)
        return {
            "content": "The captured screen says Quarterly Revenue Chart.",
            "usage": {},
            "model": "test-model",
            "finish_reason": "stop",
        }


def _patch_ask_engine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _RecordingAskEngine:
    cfg = JarvisConfig()
    cfg.telemetry.db_path = str(tmp_path / "telemetry.db")
    cfg.agent.context_from_memory = False
    monkeypatch.setattr(_ask_mod, "load_config", lambda: cfg)
    engine = _RecordingAskEngine()
    monkeypatch.setattr(_ask_mod, "resolve_engine", lambda *a, **kw: ("ollama", engine))
    monkeypatch.setattr(_ask_mod, "discover_engines", lambda c: [("ollama", engine)])
    monkeypatch.setattr(_ask_mod, "discover_models", lambda e: {"ollama": ["test-model"]})
    monkeypatch.setattr(
        vision_provider_module,
        "available_models",
        lambda _engine, _engine_key: [
            ModelCapabilities(
                model_id="test-model",
                engine_key="ollama",
                local=True,
                supports_vision=True,
                source="test",
            )
        ],
    )
    return engine


def test_ask_screen_sends_image_and_local_ocr_through_vision_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _patch_ask_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(
        _capture_mod,
        "capture_screen",
        lambda **kwargs: _capture("screen", ocr=dict(_OCR_RECORD)),
    )
    result = CliRunner().invoke(
        cli,
        [
            "ask",
            "--screen",
            "--no-context",
            "--agent",
            "",
            "--json",
            "Read the text on my screen",
        ],
    )
    assert result.exit_code == 0, result.output
    user_messages = [m for m in engine.received if m.role == Role.USER]
    assert user_messages[-1].images == [base64.b64encode(_PNG_BYTES).decode("ascii")]
    assert "Local OCR text from the captured image" in user_messages[-1].content
    assert "Quarterly Revenue Chart" in user_messages[-1].content
    assert "Read the text on my screen" in user_messages[-1].content


def test_ask_camera_is_explicit_and_runs_ocr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _patch_ask_engine(monkeypatch, tmp_path)
    camera_calls: list[Any] = []
    monkeypatch.setattr(
        _capture_mod,
        "capture_camera",
        lambda device=None: camera_calls.append(device) or _capture("camera"),
    )
    monkeypatch.setattr(_ocr_mod, "ocr_image", lambda _image: dict(_OCR_RECORD))
    result = CliRunner().invoke(
        cli,
        [
            "ask",
            "--camera",
            "--camera-device",
            "HD Webcam",
            "--no-context",
            "--agent",
            "",
            "What is this?",
        ],
    )
    assert result.exit_code == 0, result.output
    assert camera_calls == ["HD Webcam"]
    user_messages = [m for m in engine.received if m.role == Role.USER]
    assert user_messages[-1].images
    assert "Quarterly Revenue Chart" in user_messages[-1].content

    # Text-only asks still never touch the camera.
    camera_calls.clear()
    text_only = CliRunner().invoke(cli, ["ask", "--no-context", "--agent", "", "hello"])
    assert text_only.exit_code == 0, text_only.output
    assert camera_calls == []


def test_ask_camera_device_without_camera_flag_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _patch_ask_engine(monkeypatch, tmp_path)
    result = CliRunner().invoke(
        cli,
        ["ask", "--camera-device", "0", "--no-context", "--agent", "", "hello"],
    )
    assert result.exit_code != 0
    assert "--camera-device requires --camera" in result.output
    assert engine.received == []


class _CandidateProvider(_FakeProvider):
    def __init__(self, model_ids: list[str]) -> None:
        super().__init__("Policy-check answer.")
        self._model_ids = list(model_ids)

    def vision_candidates(self) -> list[ModelCapabilities]:
        return [
            ModelCapabilities(
                model_id=model_id,
                engine_key="ollama",
                local=True,
                supports_vision=True,
                source="test",
            )
            for model_id in self._model_ids
        ]


def test_vision_service_defaults_to_4b_and_honors_explicit_tiers(
    tmp_path: Path,
) -> None:
    cfg = _memory_config(tmp_path)
    provider = _CandidateProvider(["qwen3.5:4b", "qwen3.5:9b", "qwen3.5:2b"])
    service = VisionService(
        None,
        "",
        config=cfg,
        provider=provider,
        store=VisualObservationStore(tmp_path / "vision"),
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    image_paths = [str(_write_png(tmp_path))]

    service.analyze(question="Describe", image_paths=image_paths)
    assert provider.model_calls == ["qwen3.5:4b"]

    # A stale configured default falls back to the 4B default when not strict.
    service.analyze(
        question="Describe",
        image_paths=image_paths,
        preferred_model="stale-model:1b",
    )
    assert provider.model_calls[-1] == "qwen3.5:4b"

    # Explicit 2B fast lane and 9B deep requests are honored.
    service.analyze(
        question="Describe",
        image_paths=image_paths,
        preferred_model="qwen3.5:2b",
        strict_model=True,
    )
    assert provider.model_calls[-1] == "qwen3.5:2b"
    service.analyze(
        question="Describe",
        image_paths=image_paths,
        preferred_model="qwen3.5:9b",
        strict_model=True,
    )
    assert provider.model_calls[-1] == "qwen3.5:9b"

    # An explicit model that is not installed fails instead of substituting.
    before = len(provider.model_calls)
    with pytest.raises(VisionUnavailableError, match="not installed"):
        service.analyze(
            question="Describe",
            image_paths=image_paths,
            preferred_model="definitely-missing:1b",
            strict_model=True,
        )
    assert len(provider.model_calls) == before


def test_vision_service_never_auto_picks_2b_or_9b_instead_of_4b(
    tmp_path: Path,
) -> None:
    cfg = _memory_config(tmp_path)
    image_paths = [str(_write_png(tmp_path))]

    no_default_provider = _CandidateProvider(["qwen3.5:2b", "qwen3.5:9b"])
    service = VisionService(
        None,
        "",
        config=cfg,
        provider=no_default_provider,
        store=VisualObservationStore(tmp_path / "vision"),
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    with pytest.raises(VisionUnavailableError, match="2B fast lane is disabled"):
        service.analyze(question="Describe", image_paths=image_paths)
    assert no_default_provider.model_calls == []

    deep_only_provider = _CandidateProvider(["qwen3.5:9b"])
    deep_service = VisionService(
        None,
        "",
        config=cfg,
        provider=deep_only_provider,
        store=VisualObservationStore(tmp_path / "vision"),
        ocr_runner=lambda _image: dict(_OCR_RECORD),
    )
    with pytest.raises(VisionUnavailableError, match="deep vision model"):
        deep_service.analyze(question="Describe", image_paths=image_paths)
    assert deep_only_provider.model_calls == []


def test_ask_explicit_missing_vision_model_fails_before_inference(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _patch_ask_engine(monkeypatch, tmp_path)
    result = CliRunner().invoke(
        cli,
        [
            "ask",
            "-i",
            str(_write_png(tmp_path)),
            "--model",
            "definitely-missing:1b",
            "--no-context",
            "--agent",
            "",
            "describe this",
        ],
    )
    assert result.exit_code != 0
    assert "not installed" in result.output
    assert engine.received == []
