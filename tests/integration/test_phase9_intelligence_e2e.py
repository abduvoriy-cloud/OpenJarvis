"""Phase 9 acceptance: five end-to-end scenarios through the real pipeline.

Only inference is scripted here. Everything else is the shipped code: the
``IntelligencePipeline``, ``OrchestrationCoordinator``, the agent/tool
registries, the tool executor, the trusted verifier registry, the execution
ledger, the real memory store, a real HTTP socket, and a real Chromium session
for the browser scenario.

That distinction is deliberate, and the evidence record says so: every engine
used here sets ``scripted = True``, so ``evidence["engine"]["scripted"]`` is
``True`` and none of this is reported as autonomous reasoning. A separate,
opt-in test drives the same pipeline with the real local model.

Scenarios
---------
E1 research   fetch a real page over a real socket, verify the fetch, cite it
E2 browser    drive Chromium against a loopback page, verify each observation
E3 coding     create a file in a disposable tree, read it back, verify bytes
E4 memory     file a verified episode, reuse it on the next request, refuse an
              unverified one
E5 workflow   a dependent plan with a calculation chain and per-stage timings
E6 recovery   a failed fetch is recovered without a blind retry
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
from openjarvis.intelligence.model_health import ModelHealthRegistry  # noqa: E402
from openjarvis.orchestration import coordinator as coordinator_module  # noqa: E402
from openjarvis.orchestration.capabilities import ModelCapabilities  # noqa: E402

_MODEL = "scripted-model"
_FINDING = "The reactor output at the test site is 42 megawatts."
_SECOND = "The coolant loop is rated 42 megawatts."

#: Collected evidence for the Phase 9 report. Written to disk at the end of
#: each scenario so the numbers in the report are the numbers the run produced.
_EVIDENCE: List[Dict[str, Any]] = []


def _evidence_path() -> Path:
    override = os.environ.get("PHASE9_EVIDENCE", "")
    if override:
        return Path(override)
    return Path(os.environ.get("TEMP", ".")) / "opencode" / "phase9_e2e_evidence.json"


def _record(scenario: str, result: Any, **extra: Any) -> Dict[str, Any]:
    evidence = dict(result.evidence or {})
    entry = {
        "scenario": scenario,
        "ok": result.ok,
        "plan_source": result.plan_source,
        "answer": result.answer[:400],
        "engine": evidence.get("engine", {}),
        "stages": evidence.get("stages", {}),
        "provenance": evidence.get("provenance", {}),
        "verification": evidence.get("verification", {}),
        "memory": evidence.get("memory", {}),
        "routing": (evidence.get("routing") or {}).get("decision", {}),
        **extra,
    }
    # Replace this scenario's entry, keep the others: the evidence file is a
    # report input, so a later run must not erase an earlier scenario.
    existing: List[Dict[str, Any]] = []
    target = _evidence_path()
    try:
        if target.exists():
            existing = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existing = []
    merged = [item for item in existing if item.get("scenario") != scenario]
    merged.append(entry)
    merged.sort(key=lambda item: str(item.get("scenario")))
    _EVIDENCE.clear()
    _EVIDENCE.extend(merged)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(_EVIDENCE, indent=2), encoding="utf-8")
    except OSError:  # pragma: no cover - evidence collection must not fail a test
        pass
    return entry


# ---------------------------------------------------------------------------
# A real loopback site
# ---------------------------------------------------------------------------

_PAGES = {
    "/findings": (
        "<!doctype html><html><head><title>Finding</title></head><body>"
        f'<h1>Reactor report</h1><p id="finding">{_FINDING}</p>'
        '<a id="details" href="/details">details</a>'
        "</body></html>"
    ),
    "/details": (
        "<!doctype html><html><head><title>Details</title></head><body>"
        f"<p>{_SECOND}</p></body></html>"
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
# Scripted inference (labelled as such)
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
    from openjarvis.tools.browser import (
        BrowserExtractTool,
        BrowserNavigateTool,
        BrowserScreenshotTool,
    )
    from openjarvis.tools.calculator import CalculatorTool
    from openjarvis.tools.file_read import FileReadTool
    from openjarvis.tools.file_write import FileWriteTool
    from openjarvis.tools.http_request import HttpRequestTool

    for name, cls in (
        ("browser_navigate", BrowserNavigateTool),
        ("browser_extract", BrowserExtractTool),
        ("browser_screenshot", BrowserScreenshotTool),
        ("calculator", CalculatorTool),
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
    """Permit the loopback fixture; every other host keeps the real SSRF guard.

    ``http_request`` binds ``check_ssrf`` at import time, so patching the module
    attribute alone would leave the already-bound name in place. Both are
    patched: the module for callers that look it up, and the tool module for the
    imported reference.
    """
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
    # The output PII scanner rewrites the loopback IP literal inside the model's
    # tool-call JSON before the tool sees it. These scenarios drive a loopback
    # fixture, so it is switched off here rather than the guard being weakened.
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
        if name in {"file_read", "file_write", "browser_screenshot"}:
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
        max_parallel=2,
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


def _counts(result: Any) -> Dict[str, int]:
    verified = sum(int(getattr(step, "verified", 0) or 0) for step in result.steps)
    failed = sum(int(getattr(step, "failed", 0) or 0) for step in result.steps)
    unverified = sum(int(getattr(step, "unverified", 0) or 0) for step in result.steps)
    return {"verified": verified, "failed": failed, "unverified": unverified}


# ---------------------------------------------------------------------------
# E1 - research: a real fetch, independently verified, cited
# ---------------------------------------------------------------------------


def test_e1_research_grounds_the_answer_in_a_verified_fetch(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)

    with _site() as base:
        url = f"{base}/findings"
        engine = ScriptedEngine(
            [
                _plan(
                    {
                        "goal": f"Fetch {url} and report the finding.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                        "acceptance": "the page text is retrieved",
                    }
                ),
                _act("http_request", {"url": url}),
                _answer(f"The page says: {_FINDING}"),
                f"{_FINDING} Source: {url}",
            ]
        )
        result = _run(
            engine,
            f"Search for the reactor finding at {url} and cite the source",
            tmp_path=tmp_path,
            tool_names=["http_request"],
            config=config,
        )

    assert result.orchestration is not None
    counts = _counts(result.orchestration)
    assert counts["verified"] >= 1, "the fetch earned no independently checked receipt"
    assert counts["failed"] == 0
    # The page really was served; the tool did not invent a body.
    assert "/findings" in _Handler.hits
    assert _FINDING in result.answer
    # Research honesty: a cited URL that was fetched is not reported as unread.
    research = result.orchestration.research
    assert research.get("cited_unretrieved", []) == []
    entry = _record(
        "E1-research", result, tool_calls=engine.calls, urls_read=len(_Handler.hits)
    )
    assert entry["engine"]["scripted"] is True
    assert entry["verification"]["verified_tools"] >= 1


# ---------------------------------------------------------------------------
# E2 - browser: a real Chromium session, verified observations
# ---------------------------------------------------------------------------


def test_e2_browser_observes_a_real_page(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)
    shot = tmp_path / "shots" / "finding.png"

    with _site() as base:
        engine = ScriptedEngine(
            [
                _plan(
                    {
                        "goal": (
                            f"Open {base}/findings, read the finding, "
                            "save a screenshot."
                        ),
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                    }
                ),
                _act("browser_navigate", {"url": f"{base}/findings"}),
                _act("browser_extract", {"selector": "#finding"}),
                _act("browser_screenshot", {"path": str(shot)}),
                _answer(f"The page reports: {_FINDING}"),
                f"{_FINDING} (page: {base}/findings)",
            ]
        )
        result = _run(
            engine,
            f"Open {base}/findings in the browser and record what it says",
            tmp_path=tmp_path,
            tool_names=["browser_navigate", "browser_extract", "browser_screenshot"],
            config=config,
        )

    assert result.orchestration is not None
    counts = _counts(result.orchestration)
    assert counts["verified"] >= 2, (
        "browser observations were not independently re-read"
    )
    # The screenshot is a real file written by a real browser.
    assert shot.exists() and shot.stat().st_size > 0
    assert "/findings" in _Handler.hits
    entry = _record("E2-browser", result, screenshot_bytes=shot.stat().st_size)
    assert entry["engine"]["scripted"] is True


# ---------------------------------------------------------------------------
# E3 - coding: write a file, read it back, verify the bytes on disk
# ---------------------------------------------------------------------------


def test_e3_coding_writes_a_file_and_verifies_it_on_disk(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "greeting.py"
    body = 'def greet(name: str) -> str:\n    return f"hello {name}"\n'

    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": f"Create {target} containing a greet function.",
                    "agent": "native_react",
                    "kind": "code",
                    "depends_on": [],
                    "acceptance": "the file exists with a greet function",
                }
            ),
            _act("file_write", {"path": str(target), "content": body}),
            _answer(f"Wrote {target} with a greet function."),
            f"Created {target} with a greet function.",
        ]
    )
    result = _run(
        engine,
        f"Create {target} with a greet function",
        tmp_path=tmp_path,
        tool_names=["file_write", "file_read"],
        config=config,
    )

    assert result.orchestration is not None
    counts = _counts(result.orchestration)
    assert counts["verified"] >= 1, "the write had no independent read-back"
    # Independent of the tool: read the bytes from the filesystem ourselves.
    assert target.exists()
    assert target.read_text(encoding="utf-8") == body

    entry = _record("E3-coding", result, file_bytes=len(target.read_bytes()))
    assert entry["engine"]["scripted"] is True
    assert entry["verification"]["verified_tools"] >= 1


# ---------------------------------------------------------------------------
# E4 - memory: file a verified episode, reuse it, refuse an unverified one
# ---------------------------------------------------------------------------


def test_e4_memory_files_a_verified_episode_and_reuses_it(tmp_path):
    from openjarvis.memory.request_context import RequestMemoryProvider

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

    # 1. A verified multi-step run. Two steps so the policy treats it as work,
    #    and a real calculator receipt so "verified" is not prose.
    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "Compute 37*48 with the calculator.",
                    "agent": "native_react",
                    "kind": "code",
                    "depends_on": [],
                }
            ),
            _act("calculator", {"expression": "37*48"}),
            _answer("37*48 = 1776"),
            "37*48 = 1776",
        ]
    )
    provider = RequestMemoryProvider.from_config(config, facts_store=None)
    first_memory = provider.retrieve("Compute 37*48")
    first = _run(
        engine,
        "Compute 37*48 with the calculator",
        tmp_path=tmp_path,
        tool_names=["calculator"],
        config=config,
        request_memory=first_memory,
    )
    assert first.orchestration is not None
    assert first.evidence["memory"]["write"]["written"] is True
    assert facts.exists() and facts.stat().st_size > 0

    # 2. A later request retrieves it. The episode reaches the planner prompt.
    provider = RequestMemoryProvider.from_config(config)
    second_memory = provider.retrieve("What did we compute earlier?")
    assert second_memory.episodes >= 1
    assert second_memory.planning_hint

    echo = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "Report the earlier result.",
                    "agent": "native_react",
                    "kind": "general",
                    "depends_on": [],
                }
            ),
            _answer("Earlier you computed 37*48 = 1776."),
            "Earlier you computed 37*48 = 1776.",
        ]
    )
    second = _run(
        echo,
        "What did we compute earlier?",
        tmp_path=tmp_path,
        tool_names=["calculator"],
        config=config,
        request_memory=second_memory,
    )
    # The planner was actually shown the rememberd episode, not just a count.
    planning_prompts = [
        " ".join(str(getattr(m, "content", "")) for m in call) for call in echo.messages
    ]
    assert any("Completed task" in prompt for prompt in planning_prompts)
    assert second.evidence["memory"]["retrieval"]["counts"]["episodes"] >= 1

    # 3. An unverified run writes nothing, and says why.
    from openjarvis.agents._stubs import BaseAgent

    @AgentRegistry.register("phase9_broken")
    class _Broken(BaseAgent):
        agent_id = "phase9_broken"

        def run(self, input, context=None, **kwargs):
            raise RuntimeError("cannot comply with that request")

    broken = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "do the work",
                    "agent": "phase9_broken",
                    "kind": "general",
                    "depends_on": [],
                }
            )
        ]
    )
    before = facts.read_text(encoding="utf-8")
    third_memory = RequestMemoryProvider.from_config(config).retrieve("Do the work")
    third = _run(
        broken,
        "Do the work",
        tmp_path=tmp_path,
        tool_names=["calculator"],
        config=config,
        request_memory=third_memory,
    )
    assert third.evidence["memory"]["write"]["written"] is False
    assert "not fully verified" in third.evidence["memory"]["write"]["reason"]
    assert facts.read_text(encoding="utf-8") == before

    entry = _record(
        "E4-memory",
        second,
        first_written=first.evidence["memory"]["write"]["written"],
        third_written=third.evidence["memory"]["write"]["written"],
        facts_bytes=len(facts.read_bytes()),
    )
    assert entry["engine"]["scripted"] is True


# ---------------------------------------------------------------------------
# E5 - complex workflow: dependent steps and a measured stage breakdown
# ---------------------------------------------------------------------------


def test_e5_dependent_workflow_runs_in_order_with_stage_timings(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)

    engine = ScriptedEngine(
        [
            _plan(
                {
                    "goal": "Compute 37*48 with the calculator.",
                    "agent": "native_react",
                    "kind": "code",
                    "depends_on": [],
                },
                {
                    "goal": "Double the previous result with the calculator.",
                    "agent": "native_react",
                    "kind": "code",
                    "depends_on": [1],
                },
            ),
            _act("calculator", {"expression": "37*48"}),
            _answer("37*48 = 1776"),
            _act("calculator", {"expression": "3552*2"}),
            _answer("The doubled result is 7104"),
            "37*48 = 1776, doubled is 7104.",
        ]
    )
    result = _run(
        engine,
        "Compute 37*48, then double that result",
        tmp_path=tmp_path,
        tool_names=["calculator"],
        config=config,
    )

    assert result.orchestration is not None
    steps = result.orchestration.steps
    # Steps are 1-indexed, matching the planner's ``depends_on`` references.
    assert [s.step.index for s in steps] == [1, 2]
    assert steps[0].verified == 1 and steps[1].verified == 1
    # A dependency chain must not be reported as parallel work.
    assert result.orchestration.parallel_groups == []
    # Both calculator receipts are independently recomputed.
    verified_values = [value for step in steps for value in step.verified_values]
    assert 1776.0 in verified_values and 7104.0 in verified_values

    stages = result.evidence["stages"]
    for stage in (
        "understand_ms",
        "route_ms",
        "execute_ms",
        "verify_ms",
        "remember_ms",
    ):
        assert stage in stages
        assert stages[stage] >= 0
    assert stages["total_ms"] >= stages["execute_ms"]

    entry = _record("E5-workflow", result, steps=len(steps))
    assert entry["engine"]["scripted"] is True


# ---------------------------------------------------------------------------
# E6 - adaptive recovery: a failed fetch is recovered, the failure is kept
# ---------------------------------------------------------------------------


def test_e6_a_failed_fetch_is_recovered_and_the_failure_is_recorded(tmp_path):
    _register_agents()
    _register_tools()
    config = _config(tmp_path)

    with _site() as base:
        # A closed loopback port fails at connect, which is a genuine tool
        # failure. A 404 is a delivered HTTP response and would not exercise
        # recovery.
        bad = "http://127.0.0.1:1/unreachable"
        good = f"{base}/findings"
        engine = ScriptedEngine(
            [
                _plan(
                    {
                        "goal": f"Fetch {bad}, then {good}.",
                        "agent": "native_react",
                        "kind": "research",
                        "depends_on": [],
                    }
                ),
                _act("http_request", {"url": bad}),
                _act("http_request", {"url": good}),
                _answer(f"The missing page was 404; {good} says: {_FINDING}"),
                f"{_FINDING} ({good})",
            ]
        )
        result = _run(
            engine,
            f"Read {bad} and {good} and report what is available",
            tmp_path=tmp_path,
            tool_names=["http_request"],
            config=config,
        )

    assert result.orchestration is not None
    outcomes = result.orchestration.steps[0].tool_results
    assert any(not getattr(t, "success", True) for t in outcomes), (
        "the failure was not recorded"
    )
    assert any(getattr(t, "success", False) for t in outcomes), (
        "the recovery did not run"
    )
    assert _counts(result.orchestration)["verified"] >= 1
    assert "/findings" in _Handler.hits

    # Grading is deliberate: a tool call that never worked is a real failure
    # even though the step later recovered. The run must still tell the user
    # one of the two requested resources was unreachable, so ``ok`` is False
    # and ``needs_attention`` names the failed fetch. Marking this run ``ok``
    # would hide a failed request behind a successful one.
    assert result.ok is False
    attention = " ".join(result.orchestration.needs_attention)
    assert "failed" in attention and "http_request" in attention
    # Recovery did not replace the answer: the retrieved finding is still there.
    assert _FINDING in result.answer

    # The agent itself recovered inside its ReAct loop (failed call, then a
    # working one). The coordinator's step-level ``recovered`` flag stays False
    # because it never had to retry the step - recording it as True would
    # overstate what happened.
    flags = [bool(getattr(item, "success", True)) for item in outcomes]
    assert flags[0] is False and any(flags[1:])
    agent_level_recovery = flags[0] is False and any(flags[1:])
    assert result.orchestration.steps[0].recovered is False

    entry = _record(
        "E6-recovery",
        result,
        tool_results=len(outcomes),
        failed_tools=sum(1 for flag in flags if not flag),
        failed_request_reported=result.ok is False,
        agent_level_recovery=agent_level_recovery,
        step_level_retry=bool(result.orchestration.steps[0].recovered),
    )
    assert entry["engine"]["scripted"] is True
    assert entry["agent_level_recovery"] is True


# ---------------------------------------------------------------------------
# Opt-in: the same pipeline with the real local model
# ---------------------------------------------------------------------------


def _ollama_models() -> List[str]:
    try:
        import httpx

        response = httpx.get("http://127.0.0.1:11434/api/tags", timeout=3.0)
        response.raise_for_status()
        return [m.get("name", "") for m in response.json().get("models", [])]
    except Exception:  # noqa: BLE001 - absence of a model is a skip, not a failure
        return []


@pytest.mark.live
def test_live_local_model_authors_a_plan_when_available(tmp_path, monkeypatch):
    """Real inference through the same pipeline. Records what the model did."""
    models = _ollama_models()
    if not models:
        pytest.skip("no local Ollama model is reachable")
    model = "qwen3.5:2b" if "qwen3.5:2b" in models else models[0]

    from openjarvis.engine.ollama import OllamaEngine
    from openjarvis.orchestration import capabilities as caps_module

    # The scripted-routing fixture is lifted here so routing is decided from the
    # engine's real capabilities, not a test stand-in.
    monkeypatch.setattr(
        coordinator_module, "available_models", caps_module.available_models
    )
    monkeypatch.setattr(
        pipeline_module, "available_models", caps_module.available_models
    )

    _register_agents()
    _register_tools()
    config = _config(tmp_path)
    target = tmp_path / "live.txt"
    engine = OllamaEngine("http://127.0.0.1:11434")

    result = _run(
        engine,
        (
            f"Write the text 'phase nine' to {target} using the file_write "
            "tool, then confirm it exists."
        ),
        tmp_path=tmp_path,
        tool_names=["file_write", "file_read"],
        config=config,
        model=model,
    )
    entry = _record(
        "E7-live-model",
        result,
        model=model,
        plan_source=result.plan_source,
        file_exists=target.exists(),
    )
    assert entry["engine"]["scripted"] is False
    assert entry["engine"]["id"] == "ollama"
    assert entry["engine"]["model"] == model
    assert result.orchestration is not None
    # The plan must be the model's own for this scenario to count as model
    # planning; if the 2B model cannot produce strict JSON, the run falls back
    # and that limitation is recorded rather than hidden.
    assert entry["plan_source"] in {"model", "fallback"}
