"""T-83 / E4: bind safety is enforced by the factory, not only the CLI.

The audit finding (V-15) was that ``check_bind_safety`` ran only in
``jarvis serve``; an embedder calling ``create_app(api_key="")`` could build a
keyless app and serve it on ``0.0.0.0``. These tests pin the rule at every
entry point that knows the interface: ``create_app``, ``run_server`` and the
CLI wrapper ``check_bind_safety``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.server.app import create_app  # noqa: E402
from openjarvis.server.auth_middleware import (  # noqa: E402
    BindSafetyError,
    check_bind_safety,
    enforce_bind_safety,
    is_loopback_host,
)


def _engine() -> MagicMock:
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    return engine


def _config(host: str = "127.0.0.1") -> JarvisConfig:
    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False
    cfg.server.host = host
    return cfg


@pytest.fixture(autouse=True)
def _no_env_key(monkeypatch):
    monkeypatch.delenv("OPENJARVIS_API_KEY", raising=False)


# ---------------------------------------------------------------------------
# The single loopback rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("127.0.0.2", True),
        ("::1", True),
        ("localhost", True),
        ("", True),
        ("0.0.0.0", False),
        ("::", False),
        ("192.168.1.50", False),
        ("203.0.113.5", False),
        ("example.com", False),
        (None, False),
        (MagicMock(), False),
    ],
)
def test_is_loopback_host(host, expected) -> None:
    assert is_loopback_host(host) is expected


def test_enforce_bind_safety_raises_and_check_bind_safety_exits() -> None:
    with pytest.raises(BindSafetyError, match="0.0.0.0"):
        enforce_bind_safety("0.0.0.0", api_key="")

    with pytest.raises(SystemExit) as excinfo:
        check_bind_safety("0.0.0.0", api_key="")
    assert excinfo.value.code == 1

    # Loopback keyless and non-loopback with a key are both allowed.
    enforce_bind_safety("127.0.0.1", api_key="")
    enforce_bind_safety("0.0.0.0", api_key="oj_sk_test")
    check_bind_safety("0.0.0.0", api_key="oj_sk_test")


# ---------------------------------------------------------------------------
# create_app
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.50"])
def test_create_app_refuses_non_loopback_without_key(host: str) -> None:
    with pytest.raises(BindSafetyError, match="OPENJARVIS_API_KEY"):
        create_app(_engine(), "test-model", config=_config(), host=host)


def test_create_app_refuses_non_loopback_configured_host() -> None:
    """The configured bind host is checked when no explicit host is given."""
    with pytest.raises(BindSafetyError):
        create_app(_engine(), "test-model", config=_config("0.0.0.0"))


def test_explicit_loopback_host_overrides_config_host() -> None:
    """Serving on loopback is safe even if the config mentions a public host."""
    app = create_app(
        _engine(), "test-model", config=_config("0.0.0.0"), host="127.0.0.1"
    )
    assert app.state.bind_host == "127.0.0.1"
    assert app.state.api_key == ""


def test_create_app_allows_non_loopback_with_explicit_key_and_enforces_auth() -> None:
    app = create_app(
        _engine(),
        "test-model",
        config=_config(),
        api_key="oj_sk_test123",
        host="0.0.0.0",
    )
    assert app.state.bind_host == "0.0.0.0"
    assert app.state.api_key == "oj_sk_test123"

    client = TestClient(app)
    assert client.get("/v1/models").status_code == 401
    ok = client.get("/v1/models", headers={"Authorization": "Bearer oj_sk_test123"})
    assert ok.status_code == 200


def test_env_api_key_satisfies_bind_safety_and_reaches_app_state(monkeypatch) -> None:
    """The env fallback AuthMiddleware used is the same key bind safety and WS see."""
    monkeypatch.setenv("OPENJARVIS_API_KEY", "oj_sk_env")
    app = create_app(_engine(), "test-model", config=_config(), host="0.0.0.0")

    assert app.state.api_key == "oj_sk_env"
    client = TestClient(app)
    assert client.get("/v1/models").status_code == 401
    ok = client.get("/v1/models", headers={"Authorization": "Bearer oj_sk_env"})
    assert ok.status_code == 200


def test_env_api_key_reaches_app_state_on_loopback(monkeypatch) -> None:
    """Previously app.state.api_key ignored the env fallback (WS auth gap)."""
    monkeypatch.setenv("OPENJARVIS_API_KEY", "oj_sk_env")
    app = create_app(_engine(), "test-model", config=_config())
    assert app.state.api_key == "oj_sk_env"


def test_explicit_key_wins_over_env(monkeypatch) -> None:
    monkeypatch.setenv("OPENJARVIS_API_KEY", "oj_sk_env")
    app = create_app(
        _engine(),
        "test-model",
        config=_config(),
        api_key="oj_sk_explicit",
        host="0.0.0.0",
    )
    assert app.state.api_key == "oj_sk_explicit"


def test_create_app_without_config_stays_keyless_on_loopback() -> None:
    app = create_app(_engine(), "test-model")
    assert app.state.bind_host == "127.0.0.1"
    assert app.state.api_key == ""


# ---------------------------------------------------------------------------
# run_server defense in depth
# ---------------------------------------------------------------------------


def test_run_server_refuses_public_host_for_keyless_app(monkeypatch) -> None:
    from openjarvis.server import daemon

    built = []
    monkeypatch.setattr(
        daemon, "DaemonServer", lambda *a, **k: built.append((a, k)) or object()
    )
    monkeypatch.setattr(
        daemon.uvicorn, "Config", lambda *a, **k: built.append((a, k)) or object()
    )
    app = SimpleNamespace(state=SimpleNamespace(api_key=""))

    with pytest.raises(BindSafetyError):
        daemon.run_server(app, host="0.0.0.0", port=8000)

    assert built == [], "uvicorn must not even be configured for a refused bind"


def test_run_server_refuses_bare_asgi_app_without_state_on_public_host(
    monkeypatch,
) -> None:
    from openjarvis.server import daemon

    monkeypatch.setattr(
        daemon.uvicorn, "Config", lambda *a, **k: pytest.fail("uvicorn configured")
    )
    with pytest.raises(BindSafetyError):
        daemon.run_server(object(), host="0.0.0.0", port=8000)


def test_run_server_allows_loopback_and_keyed_public_app(monkeypatch) -> None:
    from openjarvis.server import daemon

    class _FakeServer:
        def __init__(self, config):
            self.config = config
            self.ran = False

        def run(self):
            self.ran = True

    created = []

    def _fake_server(config):
        server = _FakeServer(config)
        created.append(server)
        return server

    monkeypatch.setattr(daemon, "DaemonServer", _fake_server)
    monkeypatch.setattr(daemon.uvicorn, "Config", lambda app, **kwargs: kwargs)
    monkeypatch.setattr(
        "openjarvis.server.daemon.clear_server_state", lambda pid: None
    )

    daemon.run_server(
        SimpleNamespace(state=SimpleNamespace(api_key="")), host="127.0.0.1", port=0
    )
    assert created[-1].ran is True

    monkeypatch.setenv("OPENJARVIS_API_KEY", "")
    daemon.run_server(
        SimpleNamespace(state=SimpleNamespace(api_key="oj_sk_test")),
        host="0.0.0.0",
        port=0,
    )
    assert created[-1].ran is True
