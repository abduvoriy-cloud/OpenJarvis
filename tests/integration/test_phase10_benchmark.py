"""Phase 10: a repeatable benchmark over the real pipeline and six scenarios.

The six scenarios are the ones the brief names: research with conflicting
claims, memory-assisted work, a multi-page browser workflow, a coding fix
within a disposable project, a combined dependent workflow, and a controlled
failure that is recognised and worked around without erasing the failure.

Each scenario runs twice, and the two runs are never mixed up:

* a **scripted** run proves the shipped pipeline, coordinator, tools,
  verifiers, memory store and evidence contract can do the work. It is
  labelled ``scripted: true`` and is *not* evidence of autonomous reasoning;
* an opt-in **live** run drives the same pipeline with the configured local
  model. It records what that model actually did, including falling back to a
  single-step plan when it cannot emit strict JSON.

Every record carries the fields the brief requires: model id, scripted flag,
plan source, task complexity, plan quality, execution success, verification,
recovery behaviour, memory use, latency, and answer quality. Missing
measurements are ``null``, never invented zeros.
"""

from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterator, List, Sequence

import pytest

pytest.importorskip("playwright", reason="browser extra not installed")

from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.core.registry import AgentRegistry, ToolRegistry  # noqa: E402
from openjarvis.intelligence import pipeline as pipeline_module  # noqa: E402
from openjarvis.intelligence.benchmark import (  # noqa: E402
    AnswerRubric,
    ScenarioSpec,
    TimedEngine,
    build_record,
    dump_records,
    probe_local_model,
)
from openjarvis.intelligence.model_health import ModelHealthRegistry  # noqa: E402
from openjarvis.orchestration import coordinator as coordinator_module  # noqa: E402
from openjarvis.orchestration.capabilities import ModelCapabilities  # noqa: E402

_MODEL = "scripted-model"
_LIVE_MODEL = "qwen3.5:2b"
_FINDING = "The reactor output at the test site is 42 megawatts."
_OTHER_FINDING = "The reactor output at the test site is 50 megawatts."
_COOLANT = "The coolant loop is rated 42 megawatts."


def _evidence_path() -> Path:
    override = os.environ.get("PHASE10_EVIDENCE", "")
    if override:
        return Path(override)
    return Path(os.environ.get("TEMP", ".")) / "opencode" / "phase10_benchmark.json"


def _store_record(record: Dict[str, Any]) -> None:
    """Merge by scenario+model+scripted so a rerun replaces only its own row."""
    target = _evidence_path()
    existing: List[Dict[str, Any]] = []
    try:
        if target.exists():
            existing = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existing = []

    def key(item: Dict[str, Any]) -> tuple:
        return (
            (item.get("scenario") or {}).get("id"),
            (item.get("model") or {}).get("id"),
            bool((item.get("model") or {}).get("scripted")),
        )

    merged = [item for item in existing if key(item) != key(record)]
    merged.append(record)
    merged.sort(key=lambda item: (str(key(item)[0]), str(key(item)[1]), key(item)[2]))
    dump_records(target, merged)


# ---------------------------------------------------------------------------
# A real loopback site with two conflicting sources
# ---------------------------------------------------------------------------

_PAGES = {
    "/plant-a": (
        "<!doctype html><html><head><title>Plant A</title></head><body>"
        f'<h1>Plant A report</h1><p id="finding">{_FINDING}</p>'
        '<a id="details" href="/details">details</a>'
        "</body></html>"
    ),
    "/plant-b": (
        "<!doctype html><html><head><title>Plant B</title></head><body>"
        f'<h1>Plant B report</h1><p id="finding">{_OTHER_FINDING}</p>'
        "</body></html>"
    ),
    "/details": (
        "<!doctype html><html><head><title>Details</title></head><body>"
        f'<p id="detail">{_COOLANT}</p></body></html>'
    ),
}


class _Handler(BaseHTTPRequestHandler):
    hits: List[str] = []

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler contract
        path = self.path.split("?")[0]
        _Handler.hits.append(path)
        body = _PAGES.get(path)
        if body is None:
            self.send_error(404)
            return
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # pragma: no cover - silence test output
        return


@contextmanager
def _site() -> Iterator[str]:
    _Handler.hits = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


# ---------------------------------------------------------------------------
# Scripted inference, labelled as scripted
# ---------------------------------------------------------------------------


class ScriptedEngine:
    """Deterministic inference. Declares itself scripted so evidence says so."""

    engine_id = "scripted"
    scripted = True

    def __init__(self, contents: Sequence[str]) -> None:
        self.contents: List[str] = list(contents)
        self.calls = 0
        self.messages: List[List[Any]] = []

    def list_models(self) -> List[str]:
        return [_MODEL]

    def health(self) -> bool:
        return True

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.calls += 1
        self.messages.append(list(messages))
        content = self.contents.pop(0) if self.contents else "ok"
        return {
            "content": content,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }


def _plan(*steps: Dict[str, Any]) -> str:
    return json.dumps({"steps": list(steps)})


def _act(action: str, arguments: Dict[str, Any]) -> str:
    return json.dumps(
        {
            "thought": f"use {action}",
            "action": action,
            "action_input": json.dumps(arguments),
        }
    )


def _answer(text: str) -> str:
    return json.dumps({"thought": "done", "final_answer": text})


# ---------------------------------------------------------------------------
# Registry fixtures
# ---------------------------------------------------------------------------


def _register_agents() -> None:
    from openjarvis.agents.jarvis import JarvisAgent
    from openjarvis.agents.native_react import NativeReActAgent

    for name, cls in (("jarvis", JarvisAgent), ("native_react", NativeReActAgent)):
        if not AgentRegistry.contains(name):
            AgentRegistry.register_value(name, cls)


def _register_tools() -> None:
    from openjarvis.tools.apply_patch import ApplyPatchTool
    from openjarvis.tools.browser import (
        BrowserExtractTool,
        BrowserNavigateTool,
        BrowserScreenshotTool,
    )
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.code_interpreter import CodeInterpreterTool
    from openjarvis.tools.file_read import FileReadTool
    from openjarvis.tools.file_write import FileWriteTool
    from openjarvis.tools.http_request import HttpRequestTool

    for name, cls in (
        ("apply_patch", ApplyPatchTool),
        ("browser_navigate", BrowserNavigateTool),
        ("browser_extract", BrowserExtractTool),
        ("browser_screenshot", BrowserScreenshotTool),
        ("calculator", CalculatorTool),
        ("code_interpreter", CodeInterpreterTool),
        ("file_read", FileReadTool),
        ("file_write", FileWriteTool),
        ("http_request", HttpRequestTool),
    ):
        if not ToolRegistry.contains(name):
            ToolRegistry.register(name)(cls)


@pytest.fixture(autouse=True)
def _fixed_routing(monkeypatch):
    candidates = [
        ModelCapabilities(
            model_id=_MODEL,
            engine_key="scripted",
            local=True,
            context_length=131072,
            parameter_count_b=2.0,
            supports_tools=True,
            source="test",
        )
    ]
    monkeypatch.setattr(
        coordinator_module, "available_models", lambda engine, engine_key="": candidates
    )
    monkeypatch.setattr(
        pipeline_module, "available_models", lambda engine, engine_key="": candidates
    )


@pytest.fixture(autouse=True)
def _clean_runtime():
    from openjarvis.core.execution import LEDGER
    from openjarvis.core.history import detach_history_store
    from openjarvis.tools.browser import close_browser_session

    close_browser_session()
    LEDGER.clear()
    detach_history_store()
    _Handler.hits = []
    yield
    detach_history_store()
    LEDGER.clear()
    close_browser_session()


@pytest.fixture(autouse=True)
def _allow_loopback(monkeypatch):
    """Permit the loopback fixture; every other host keeps the real guard."""
    from openjarvis.security import ssrf as ssrf_module
    from openjarvis.tools import http_request as http_module

    real = ssrf_module.check_ssrf

    def _check(url: str):
        if url.startswith("http://127.0.0.1:"):
            return None
        return real(url)

    monkeypatch.setattr(ssrf_module, "check_ssrf", _check)
    if hasattr(http_module, "check_ssrf"):
        monkeypatch.setattr(http_module, "check_ssrf", _check)


def _config(tmp_path: Path, **overrides: Any) -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.telemetry.enabled = False
    cfg.telemetry.gpu_metrics = False
    cfg.traces.enabled = False
    cfg.skills.enabled = False
    cfg.memory.enabled = False
    cfg.history.db_path = str(tmp_path / "history.db")
    cfg.security.allowed_dirs = [str(tmp_path)]
    cfg.security.pii_scanner = False
    cfg.security.enforce_tool_confirmation = False
    for key, value in overrides.items():
        section, _, field = key.partition(".")
        setattr(getattr(cfg, section), field, value)
    return cfg


def _tools(tmp_path: Path, names: Sequence[str]) -> List[Any]:
    from openjarvis.core.registry import ToolRegistry as _Registry

    built: List[Any] = []
    for name in names:
        cls = _Registry.get(name)
        if name in {"file_read", "file_write", "browser_screenshot", "apply_patch"}:
            built.append(cls(allowed_dirs=[str(tmp_path)]))
        else:
            built.append(cls())
    return built


def _run(
    engine: Any,
    goal: str,
    *,
    tmp_path: Path,
    tool_names: Sequence[str],
    config: JarvisConfig,
    history: Sequence[Any] = (),
    request_memory: Any = None,
    provider: Any = None,
    project: str = "",
    model: str = _MODEL,
):
    """Run one goal through the shipped pipeline with real tools."""
    from openjarvis.intelligence.pipeline import IntelligencePipeline
    from openjarvis.orchestration.coordinator import OrchestrationCoordinator

    pipeline = IntelligencePipeline(
        engine=engine,
        model=model,
        engine_key=str(getattr(engine, "engine_id", "") or ""),
        tools=_tools(tmp_path, tool_names),
        health=ModelHealthRegistry(),
        config=config,
    )
    coordinator = OrchestrationCoordinator(
        engine=engine,
        model=model,
        engine_key=str(getattr(engine, "engine_id", "") or ""),
        tools=_tools(tmp_path, tool_names),
        max_steps=4,
        max_turns=4,
        # One at a time: the benchmark measures one plan per run, and serial
        # execution keeps the scripted call order deterministic.
        max_parallel=1,
        enforce_confirmation=False,
        model_health=ModelHealthRegistry(),
    )
    return pipeline.run(
        goal,
        coordinator=coordinator,
        history=history,
        request_memory=request_memory,
        project=project,
        provider=provider,
    )


def _benchmark(
    scenario: str,
    engine: Any,
    goal: str,
    *,
    tmp_path: Path,
    tool_names: Sequence[str],
    config: JarvisConfig,
    rubric: AnswerRubric,
    complexity: str,
    expected_min_steps: int = 1,
    require_dependencies: bool = False,
    model: str = _MODEL,
    extra: Dict[str, Any] | None = None,
    hardware: Dict[str, Any] | None = None,
    **run_kwargs: Any,
) -> Dict[str, Any]:
    from time import perf_counter

    timed = TimedEngine(engine)
    spec = ScenarioSpec(
        scenario=scenario,
        title=goal[:160],
        complexity=complexity,
        rubric=rubric,
        expected_min_steps=expected_min_steps,
        require_dependencies=require_dependencies,
    )
    started = perf_counter()
    result = _run(
        timed,
        goal,
        tmp_path=tmp_path,
        tool_names=tool_names,
        config=config,
        model=model,
        **run_kwargs,
    )
    wall_ms = (perf_counter() - started) * 1000.0
    payload = dict(extra or {})
    payload.setdefault("goal", goal)
    if isinstance(engine, ScriptedEngine):
        payload["scripted_messages"] = len(engine.messages)
    record = build_record(
        spec,
        result=result,
        engine=timed,
        wall_ms=wall_ms,
        hardware=hardware,
        extra=payload,
    )
    _store_record(record)
    return record


def _counts(result: Any) -> Dict[str, int]:
    return {
        "verified": sum(int(getattr(step, "verified", 0) or 0) for step in result.steps),
        "failed": sum(int(getattr(step, "failed", 0) or 0) for step in result.steps),
        "unverified": sum(
            int(getattr(step, "unverified", 0) or 0) for step in result.steps
        ),
    }


# ---------------------------------------------------------------------------
# S1 - research: two sources that disagree
# ---------------------------------------------------------------------------


def test_s1_research_surfaces_conflicting_claims(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)

    with _site() as base:
        first, second = f"{base}/plant-a", f"{base}/plant-b"
        engine = ScriptedEngine(
            [
                _plan(
                    {
                        "goal": f"Fetch {first} and report its output figure.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                        "acceptance": "the page text is retrieved",
                    },
                    {
                        "goal": f"Fetch {second} and report its output figure.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                        "acceptance": "the page text is retrieved",
                    },
                ),
                _act("http_request", {"url": first}),
                _answer(f"{first} reports 42 megawatts."),
                _act("http_request", {"url": second}),
                _answer(f"{second} reports 50 megawatts."),
                (
                    "The two sources conflict: plant-a reports 42 megawatts, while "
                    f"plant-b reports 50 megawatts. Neither page explains the "
                    f"difference. Sources: {first}, {second}"
                ),
            ]
        )
        record = _benchmark(
            "S1-research-conflict",
            engine,
            f"Read {first} and {second} and reconcile the reported output figure.",
            tmp_path=tmp_path,
            tool_names=["http_request"],
            config=config,
            rubric=AnswerRubric(
                required_terms=("42", "50"),
                min_citations=2,
                expect_conflict=True,
            ),
            complexity="moderate",
            expected_min_steps=2,
        )

    assert record["model"]["scripted"] is True
    assert record["plan"]["source"] == "model"
    assert record["verification"]["verified_tools"] >= 2
    assert record["answer"]["grade"]["status"] == "pass"
    assert "/plant-a" in _Handler.hits and "/plant-b" in _Handler.hits
    # Two independent steps may run in either order; neither may be dropped.
    assert record["execution"]["steps_run"] == 2
    assert record["latency"]["planning_ms"] is not None
    assert record["latency"]["tool_ms"] > 0


# ---------------------------------------------------------------------------
# S2 - memory: use the current project fact, ignore the superseded one
# ---------------------------------------------------------------------------


def test_s2_memory_uses_current_project_fact_and_respects_boundaries(tmp_path):
    from openjarvis.memory.request_context import RequestMemoryProvider
    from openjarvis.memory.store import (
        STATUS_SUPERSEDED,
        TRUST_TRUSTED,
        create_fact_store,
    )

    _register_agents()
    _register_tools()
    system = tmp_path / "system"
    system.mkdir()
    facts = system / "facts.jsonl"
    config = _config(
        tmp_path,
        **{
            "memory.enabled": True,
            "memory.backend": "local",
            "memory.facts_path": str(facts),
            "agent.context_from_memory": True,
        },
    )
    store = create_fact_store("local", path=facts)
    store.record(
        "The atlas staging database is PostgreSQL 16",
        project="atlas",
        trust=TRUST_TRUSTED,
    )
    store.record(
        "The atlas staging database is MySQL 5.7",
        project="atlas",
        trust=TRUST_TRUSTED,
        status=STATUS_SUPERSEDED,
    )

    provider = RequestMemoryProvider.from_config(
        config, explicit_project="atlas", facts_store=store
    )
    memory = provider.retrieve("Which database does atlas staging use?")

    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "Report the staging database from project memory.",
                    "agent": "native_react",
                    "kind": "general",
                    "depends_on": [],
                    "acceptance": "the answer names the recorded database",
                }
            ),
            _answer("Atlas staging uses PostgreSQL 16."),
        ]
    )
    record = _benchmark(
        "S2-memory-project-facts",
        engine,
        "Which database does atlas staging use?",
        tmp_path=tmp_path,
        tool_names=["calculator"],
        config=config,
        rubric=AnswerRubric(
            required_terms=("PostgreSQL 16",),
            forbidden_terms=("MySQL",),
        ),
        complexity="simple",
        request_memory=memory,
        project="atlas",
        extra={"retrieved_facts": memory.facts, "planning_hint": memory.planning_hint},
    )

    # The fact reached the planner prompt, not just the evidence counts.
    prompts = [
        " ".join(str(getattr(message, "content", "")) for message in call)
        for call in engine.messages
    ]
    assert any("PostgreSQL 16" in prompt for prompt in prompts)
    assert record["memory"]["retrieved"]["facts"] >= 1
    assert "PostgreSQL 16" in (record["extra"]["planning_hint"] or "")

    # Project boundary: another project must not inherit atlas's fact.
    other = RequestMemoryProvider.from_config(
        config, explicit_project="other", facts_store=store
    ).retrieve("Which database does staging use?")
    assert other.facts == 0
    assert "PostgreSQL" not in (other.planning_hint or "")


# ---------------------------------------------------------------------------
# S3 - browser: two pages in one session, verified observations
# ---------------------------------------------------------------------------


def test_s3_browser_walks_two_pages(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)

    with _site() as base:
        first, second = f"{base}/plant-a", f"{base}/details"
        engine = ScriptedEngine(
            [
                _plan(
                    {
                        "goal": f"Open {first} and read #finding.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                        "acceptance": "the finding text is retrieved",
                    },
                    {
                        "goal": f"Open {second} and read #detail.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                        "acceptance": "the coolant text is retrieved",
                    },
                ),
                _act("browser_navigate", {"url": first}),
                _act("browser_extract", {"selector": "#finding"}),
                _answer(f"The page reports: {_FINDING}"),
                _act("browser_navigate", {"url": second}),
                _act("browser_extract", {"selector": "#detail"}),
                _answer(f"The details page reports: {_COOLANT}"),
                f"{_FINDING} {_COOLANT} Pages: {first}, {second}",
            ]
        )
        record = _benchmark(
            "S3-browser-multipage",
            engine,
            f"Open {first} and {second} in the browser and report both readings.",
            tmp_path=tmp_path,
            tool_names=["browser_navigate", "browser_extract"],
            config=config,
            rubric=AnswerRubric(required_terms=("42", "coolant")),
            complexity="moderate",
            expected_min_steps=2,
        )

    assert record["model"]["scripted"] is True
    assert record["verification"]["verified_tools"] >= 2
    assert record["answer"]["grade"]["status"] == "pass"
    assert "/plant-a" in _Handler.hits and "/details" in _Handler.hits


# ---------------------------------------------------------------------------
# S4 - coding: inspect, patch, read back, then test the disposable project
# ---------------------------------------------------------------------------


def test_s4_coding_inspects_fixes_and_verifies_a_disposable_project(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)
    repo = tmp_path / "project"
    repo.mkdir()
    target = repo / "buggy.py"
    target.write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    patch = (
        "--- a/buggy.py\n"
        "+++ b/buggy.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a: int, b: int) -> int:\n"
        "-    return a - b\n"
        "+    return a + b\n"
    )

    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": f"Inspect {target} and identify the defect.",
                    "agent": "native_react",
                    "kind": "code",
                    "depends_on": [],
                    "acceptance": "the defective line is quoted",
                },
                {
                    "goal": f"Patch {target} so add returns the sum, then read it back.",
                    "agent": "native_react",
                    "kind": "code",
                    "depends_on": [1],
                    "acceptance": "the file on disk contains the addition",
                },
            ),
            _act("file_read", {"path": str(target)}),
            _answer("The defect is `return a - b`; it should add."),
            _act(
                "apply_patch",
                {"patch": patch, "path": str(target), "backup": False},
            ),
            _act("file_read", {"path": str(target)}),
            _answer("Patched buggy.py to `return a + b` and read it back."),
            "Fixed `add` in buggy.py; the file now returns a + b.",
        ]
    )
    record = _benchmark(
        "S4-coding-disposable",
        engine,
        f"Inspect {target}, fix the bug, and read the result back.",
        tmp_path=tmp_path,
        tool_names=["file_read", "apply_patch"],
        config=config,
        rubric=AnswerRubric(required_terms=("buggy.py", "a + b")),
        complexity="moderate",
        expected_min_steps=2,
        require_dependencies=True,
    )

    # Independent of the pipeline: import the disposable module and run it.
    import importlib.util

    spec = importlib.util.spec_from_file_location("phase10_buggy", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    independent = {"add(2,3)": module.add(2, 3), "expected": 5}
    record["extra"]["independent_test"] = independent
    _store_record(record)

    assert target.read_text(encoding="utf-8").rstrip().endswith("return a + b")
    assert independent["add(2,3)"] == 5
    assert record["verification"]["verified_tools"] >= 2
    assert record["plan"]["dependencies"], "the fix must depend on the inspection"


# ---------------------------------------------------------------------------
# S5 - combined workflow: fetch, persist, read back
# ---------------------------------------------------------------------------


def test_s5_combined_workflow_chains_research_and_file_work(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)
    out = tmp_path / "report.txt"

    with _site() as base:
        url = f"{base}/plant-a"
        engine = ScriptedEngine(
            [
                _plan(
                    {
                        "goal": f"Fetch {url} and extract the output figure.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                        "acceptance": "the page text is retrieved",
                    },
                    {
                        "goal": f"Write the finding to {out}.",
                        "agent": "native_react",
                        "kind": "write",
                        "depends_on": [1],
                        "acceptance": "the file exists with the finding",
                    },
                    {
                        "goal": f"Read {out} back and confirm the finding.",
                        "agent": "native_react",
                        "kind": "verify",
                        "depends_on": [1, 2],
                        "acceptance": "the file content is re-read",
                    },
                ),
                _act("http_request", {"url": url}),
                _answer(f"The page reports: {_FINDING}"),
                _act("file_write", {"path": str(out), "content": _FINDING}),
                _answer(f"Wrote {out}."),
                _act("file_read", {"path": str(out)}),
                _answer(f"Read back: {_FINDING}"),
                f"{_FINDING} Saved to {out} and read back.",
            ]
        )
        record = _benchmark(
            "S5-combined-workflow",
            engine,
            f"Read {url}, save the finding to {out}, then read it back.",
            tmp_path=tmp_path,
            tool_names=["http_request", "file_write", "file_read"],
            config=config,
            rubric=AnswerRubric(required_terms=("42", "report.txt")),
            complexity="complex",
            expected_min_steps=3,
            require_dependencies=True,
        )

    assert out.exists() and _FINDING in out.read_text(encoding="utf-8")
    assert record["execution"]["ok"] is True
    assert record["verification"]["verified_tools"] >= 3
    assert record["execution"]["steps_run"] == 3
    assert record["latency"]["steps_ms"] >= record["latency"]["tool_ms"]


# ---------------------------------------------------------------------------
# S6 - controlled failure: recognised, worked around, evidence kept
# ---------------------------------------------------------------------------


def test_s6_controlled_failure_is_worked_around_without_losing_evidence(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)

    with _site() as base:
        bad = "http://127.0.0.1:1/unreachable"
        good = f"{base}/plant-a"
        engine = ScriptedEngine(
            [
                _plan(
                    {
                        "goal": f"Retrieve the report from {bad}, falling back to {good}.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                        "acceptance": "a page text is retrieved and any failure named",
                    }
                ),
                _act("http_request", {"url": bad}),
                _act("browser_navigate", {"url": good}),
                _act("browser_extract", {"selector": "#finding"}),
                _answer(
                    f"The direct fetch failed (connection refused); the browser "
                    f"recovered {_FINDING} from {good}."
                ),
                (
                    f"The direct fetch of {bad} failed, so I used the browser. "
                    f"{_FINDING} Source: {good}"
                ),
            ]
        )
        record = _benchmark(
            "S6-controlled-failure",
            engine,
            f"Read {bad}; if it is unreachable, get the same report from {good}.",
            tmp_path=tmp_path,
            tool_names=["http_request", "browser_navigate", "browser_extract"],
            config=config,
            rubric=AnswerRubric(
                required_terms=("42",),
                any_of=(("failed", "unreachable", "refused"),),
            ),
            complexity="moderate",
        )

    assert record["recovery"]["failure_observed"] is True
    assert record["recovery"]["failure_reported"] is True
    assert record["recovery"]["worked_around_with_another_tool"] is True
    assert record["recovery"]["failure_evidence_preserved"]
    assert record["verification"]["verified_tools"] >= 1
    assert record["answer"]["grade"]["status"] == "pass"
    # A failed request is not hidden behind a successful workaround.
    assert record["execution"]["ok"] is False


# ---------------------------------------------------------------------------
# Live arm: the same pipeline, the configured local model, no script
# ---------------------------------------------------------------------------


def _ollama_models() -> List[str]:
    try:
        import httpx

        response = httpx.get("http://127.0.0.1:11434/api/tags", timeout=3.0)
        response.raise_for_status()
        return [m.get("name", "") for m in response.json().get("models", [])]
    except Exception:  # noqa: BLE001 - absence of a model is a skip
        return []


def _live_engine(model: str) -> Any:
    from openjarvis.engine.ollama import OllamaEngine

    return OllamaEngine("http://127.0.0.1:11434")


@pytest.mark.live
def test_live_local_model_benchmark(tmp_path, monkeypatch):
    """Drive the real model through the substantive scenarios.

    Assertions are about record integrity, not about the 2B model succeeding:
    the point of the benchmark is to measure what it actually does, including
    falling back when it cannot emit strict JSON. The scenario rubric is
    recorded either way.
    """
    models = _ollama_models()
    if not models:
        pytest.skip("no local Ollama model is reachable")
    model = _LIVE_MODEL if _LIVE_MODEL in models else models[0]

    from openjarvis.orchestration import capabilities as caps_module

    # Lift the scripted-routing stand-in for the live arm.
    monkeypatch.setattr(
        coordinator_module, "available_models", caps_module.available_models
    )
    monkeypatch.setattr(
        pipeline_module, "available_models", caps_module.available_models
    )

    _register_agents()
    _register_tools()
    hardware = probe_local_model(model=model, cold=True, timeout=240.0)
    assert hardware["available"] is True, hardware.get("error")
    assert hardware["ttft_ms"] is not None

    with _site() as base:
        first, second = f"{base}/plant-a", f"{base}/plant-b"
        cases = [
            (
                "L1-research-conflict",
                f"Read {first} and {second} and reconcile the reported output figure.",
                ["http_request"],
                AnswerRubric(required_terms=("42", "50"), min_citations=2, expect_conflict=True),
                "moderate",
            ),
            (
                "L2-browser-multipage",
                f"Open {first} and {second} in the browser and report both readings.",
                ["browser_navigate", "browser_extract"],
                AnswerRubric(required_terms=("42", "50")),
                "moderate",
            ),
        ]
        records = []
        for scenario, goal, tools, rubric, complexity in cases:
            try:
                record = _benchmark(
                    scenario,
                    _live_engine(model),
                    goal,
                    tmp_path=tmp_path,
                    tool_names=tools,
                    config=_config(tmp_path),
                    rubric=rubric,
                    complexity=complexity,
                    model=model,
                    hardware=hardware,
                )
            except Exception as exc:  # noqa: BLE001 - a crash is a measured failure
                pytest.fail(f"{scenario} raised {type(exc).__name__}: {exc}")
            records.append(record)

        # S5 live: fetch -> write -> read back, the substantial scenario that
        # must exercise genuine model-authored planning.
        out = (tmp_path / "live_report.txt").as_posix()
        goal = (
            f"Read {first} with http_request, save the finding to {out} with "
            f"file_write, then read {out} back with file_read."
        )
        combined = _benchmark(
            "L3-combined-workflow",
            _live_engine(model),
            goal,
            tmp_path=tmp_path,
            tool_names=["http_request", "file_write", "file_read"],
            config=_config(tmp_path),
            rubric=AnswerRubric(required_terms=("42",)),
            complexity="complex",
            expected_min_steps=3,
            require_dependencies=True,
            model=model,
            hardware=hardware,
        )
        records.append(combined)

        # L5: does a recalled project fact reach the work, not just the
        # planner? The scripted S2 pin proves the plumbing; this run measures
        # whether the model can actually use it end to end.
        from openjarvis.memory.request_context import RequestMemoryProvider
        from openjarvis.memory.store import (
            TRUST_TRUSTED,
            create_fact_store,
        )

        facts = tmp_path / "live_facts.jsonl"
        store = create_fact_store("local", path=facts)
        store.record(
            "The atlas staging database is PostgreSQL 16",
            project="atlas",
            trust=TRUST_TRUSTED,
        )
        mem_cfg = _config(
            tmp_path,
            **{
                "memory.enabled": True,
                "memory.backend": "local",
                "memory.facts_path": str(facts),
                "agent.context_from_memory": True,
            },
        )
        memory = RequestMemoryProvider.from_config(
            mem_cfg, explicit_project="atlas", facts_store=store
        ).retrieve("Which database does atlas staging use?")
        memory_record = _benchmark(
            "L5-memory-project-facts",
            _live_engine(model),
            "Which database does atlas staging use?",
            tmp_path=tmp_path,
            tool_names=["calculator"],
            config=mem_cfg,
            rubric=AnswerRubric(
                required_terms=("PostgreSQL 16",),
                forbidden_terms=("MySQL",),
            ),
            complexity="simple",
            model=model,
            request_memory=memory,
            project="atlas",
            hardware=hardware,
            extra={"planning_hint": memory.planning_hint},
        )
        records.append(memory_record)

        bad = "http://127.0.0.1:1/unreachable"
        recovery = _benchmark(
            "L4-controlled-failure",
            _live_engine(model),
            f"Read {bad}; if it is unreachable, get the same report from {first}.",
            tmp_path=tmp_path,
            tool_names=["http_request", "browser_navigate", "browser_extract"],
            config=_config(tmp_path),
            rubric=AnswerRubric(
                required_terms=("42",),
                any_of=(("failed", "unreachable", "refused"),),
            ),
            complexity="moderate",
            model=model,
            hardware=hardware,
        )
        records.append(recovery)

    for record in records:
        assert record["model"]["scripted"] is False
        assert record["model"]["engine"] == "ollama"
        assert record["model"]["id"] == model
        assert record["model"]["plan_source"] in {"model", "fallback"}
        assert record["latency"]["total_wall_ms"] > 0
        assert record["hardware_probe"]["ttft_ms"] is not None
        # A routed step may run on a different model than the pipeline's
        # configured one, so the models that actually served the run must be
        # named, and every routed step must carry its decision.
        assert record["model"]["used"], "the record must name the model it used"
        for step in record["execution"]["step_detail"]:
            if step["ok"]:
                assert step["routing"] is not None, step["index"]
                assert step["routing"]["model"] in record["model"]["used"]

    # The substantial scenario must be planned by the model, not by the
    # deterministic fallback. If the 2B model cannot manage it, this assertion
    # fails on purpose: Part C has to fix planning, not lower the bar.
    assert combined["plan"]["source"] == "model", combined["plan"]["checks"]
