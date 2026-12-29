"""OJ-P32-M04 isolated backend for Control Center browser acceptance.

Runs the real FastAPI app factory (create_app) against an isolated
OPENJARVIS_HOME and a stub inference engine. No live Ollama, wake, Gmail,
backup or EXE is touched. Serves the rebuilt desktop bundle from
src/openjarvis/server/static.

Usage: python p4_server.py <isolated_home> <port>
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path


def main() -> int:
    home = Path(sys.argv[1]).resolve()
    port = int(sys.argv[2])
    home.mkdir(parents=True, exist_ok=True)
    os.environ["OPENJARVIS_HOME"] = str(home)
    os.environ["OPENJARVIS_API_KEY"] = ""
    os.environ.setdefault("PYTHONUTF8", "1")

    from openjarvis.agents.manager import AgentManager
    from openjarvis.core.config import load_config
    from openjarvis.core.types import StepType, Trace, TraceStep
    from openjarvis.server.app import create_app
    import uvicorn

    config = load_config()
    mgr = AgentManager(str(home / "agents.db"), clear_stale_running=True)
    if not mgr.list_agents():
        idle_agent = mgr.create_agent(
            "Probe Idle Agent", "monitor_operative", {"schedule_type": "manual"}
        )
        error_agent = mgr.create_agent(
            "Probe Failing Agent", "monitor_operative", {"schedule_type": "manual"}
        )
        mgr.update_agent(error_agent["id"], status="error")
        print(f"seeded agents: {idle_agent['id']} idle, {error_agent['id']} error", flush=True)

    class IsolatedProbeEngine:
        engine_id = "probe"
        is_cloud = False

        def health(self) -> bool:
            return True

        def list_models(self):
            return ["isolated-probe-model"]

        def can_serve(self, model: str) -> bool:
            return True

        def generate(self, messages, *, model: str = "", **kwargs):
            return {"content": "isolated probe engine", "usage": {}}

    app = create_app(
        IsolatedProbeEngine(),
        "isolated-probe-model",
        config=config,
        engine_name="probe",
        agent_manager=mgr,
        host="127.0.0.1",
    )

    # Seed two real traces through the app's own TraceStore so Research and
    # Activity History render genuine backend rows instead of static mocks.
    store = getattr(app.state, "trace_store", None)
    if store is not None and not store.list_traces(limit=5):
        now = time.time()
        browser_trace = Trace(
            trace_id="probe-browser-trace",
            query="browser research probe",
            agent="browser",
            model="isolated-probe-model",
            engine="probe",
            started_at=now,
            ended_at=now + 1.23,
            total_latency_seconds=1.23,
            outcome="success",
            steps=[
                TraceStep(
                    step_type=StepType.TOOL_CALL,
                    timestamp=now,
                    duration_seconds=1.2,
                    input={"tool": "browser_navigate", "url": "https://example.invalid"},
                    output={"ok": True},
                ),
                TraceStep(
                    step_type=StepType.RESPOND,
                    timestamp=now + 1.2,
                    duration_seconds=0.03,
                    input={"summary": "probe page title"},
                    output={"ok": True},
                ),
            ],
        )
        generate_trace = Trace(
            trace_id="probe-generate-trace",
            query="generate probe answer",
            agent="simple",
            model="isolated-probe-model",
            engine="probe",
            started_at=now + 5,
            ended_at=now + 5.05,
            total_latency_seconds=0.05,
            outcome="success",
            steps=[
                TraceStep(
                    step_type=StepType.GENERATE,
                    timestamp=now + 5,
                    duration_seconds=0.05,
                    input={"prompt": "probe"},
                    output={"tokens": 3},
                )
            ],
        )
        store.save(browser_trace)
        store.save(generate_trace)
        print(
            "seeded traces: " + ", ".join(t.trace_id for t in store.list_traces(limit=10)),
            flush=True,
        )

    print(f"LISTENING http://127.0.0.1:{port} home={home}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())