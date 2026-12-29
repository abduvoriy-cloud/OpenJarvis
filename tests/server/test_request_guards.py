"""Regression tests for HTTP ingress guards and sanitized validation errors."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from openjarvis.server import app as app_module  # noqa: E402
from openjarvis.server.models import ChatCompletionRequest, ChatMessage  # noqa: E402
from openjarvis.server.request_guards import (  # noqa: E402
    DEFAULT_HTTP_RATE_LIMIT_BURST,
    DEFAULT_HTTP_RATE_LIMIT_RPM,
    DEFAULT_MAX_REQUEST_BODY_BYTES,
    HttpRateLimitMiddleware,
    RequestSizeLimitMiddleware,
    load_request_guard_settings,
)

_RATE_ENV_VARS = (
    "OPENJARVIS_MAX_REQUEST_BODY_BYTES",
    "OPENJARVIS_HTTP_RATE_LIMIT_ENABLED",
    "OPENJARVIS_HTTP_RATE_LIMIT_RPM",
    "OPENJARVIS_HTTP_RATE_LIMIT_BURST",
)


def _clear_guard_env(monkeypatch) -> None:
    for name in _RATE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _make_guard_test_app(max_body_bytes: int = 10) -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestSizeLimitMiddleware, max_body_bytes=max_body_bytes)

    @app.post("/echo")
    async def echo(request: Request):
        body = await request.body()
        return {"size": len(body), "body": body.decode("utf-8")}

    @app.post("/upload")
    async def upload(request: Request):
        form = await request.form()
        item = form.get("file")
        return {
            "filename": item.filename,
            "content": (await item.read()).decode("utf-8"),
        }

    return app


def _make_rate_limit_app(
    *, enabled: bool = True, rpm: int = 60, burst: int = 2, clock=None
) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        HttpRateLimitMiddleware,
        enabled=enabled,
        requests_per_minute=rpm,
        burst_size=burst,
        clock=clock,
    )

    @app.get("/ping")
    def ping():
        return {"ok": True}

    return app


async def _call_asgi(middleware, scope, *, receive=None):
    sent = []

    async def default_receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await middleware(scope, receive or default_receive, send)
    return sent


def _plain_app():
    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b'{"ok": true}',
                "more_body": False,
            }
        )

    return app


class TestRequestGuardSettings:
    def test_defaults(self):
        settings = load_request_guard_settings({})
        assert settings.max_request_body_bytes == DEFAULT_MAX_REQUEST_BODY_BYTES
        assert settings.rate_limit_enabled is True
        assert settings.rate_limit_rpm == DEFAULT_HTTP_RATE_LIMIT_RPM
        assert settings.rate_limit_burst == DEFAULT_HTTP_RATE_LIMIT_BURST

    def test_reads_environment_values(self):
        settings = load_request_guard_settings(
            {
                "OPENJARVIS_MAX_REQUEST_BODY_BYTES": "2048",
                "OPENJARVIS_HTTP_RATE_LIMIT_ENABLED": "false",
                "OPENJARVIS_HTTP_RATE_LIMIT_RPM": "120",
                "OPENJARVIS_HTTP_RATE_LIMIT_BURST": "7",
            }
        )
        assert settings.max_request_body_bytes == 2048
        assert settings.rate_limit_enabled is False
        assert settings.rate_limit_rpm == 120
        assert settings.rate_limit_burst == 7

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("OPENJARVIS_MAX_REQUEST_BODY_BYTES", "abc"),
            ("OPENJARVIS_MAX_REQUEST_BODY_BYTES", "0"),
            ("OPENJARVIS_HTTP_RATE_LIMIT_ENABLED", "maybe"),
            ("OPENJARVIS_HTTP_RATE_LIMIT_RPM", "-5"),
            ("OPENJARVIS_HTTP_RATE_LIMIT_BURST", "not-a-number"),
        ],
    )
    def test_invalid_environment_values_fall_back(self, name, value):
        settings = load_request_guard_settings({name: value})
        defaults = load_request_guard_settings({})
        assert settings == defaults


class TestRequestSizeLimitMiddleware:
    def test_rejects_oversized_content_length(self):
        client = TestClient(_make_guard_test_app(max_body_bytes=10))
        resp = client.post("/echo", content=b"01234567890")
        assert resp.status_code == 413
        assert resp.json() == {"detail": "Request body too large."}

    def test_replays_allowed_body_to_route(self):
        client = TestClient(_make_guard_test_app(max_body_bytes=10))
        resp = client.post("/echo", content=b"0123456789")
        assert resp.status_code == 200
        assert resp.json() == {"size": 10, "body": "0123456789"}

    def test_rejects_oversized_chunked_body(self):
        middleware = RequestSizeLimitMiddleware(_plain_app(), max_body_bytes=10)
        chunks = iter([b"12345", b"678901"])
        called = False

        async def app(scope, receive, send):
            nonlocal called
            called = True
            await _plain_app()(scope, receive, send)

        middleware.app = app

        async def receive():
            return {
                "type": "http.request",
                "body": next(chunks, b""),
                "more_body": True,
            }

        sent = asyncio.run(
            _call_asgi(
                middleware,
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/echo",
                    "headers": [],
                    "client": ("127.0.0.1", 1234),
                },
                receive=receive,
            )
        )
        assert called is False
        assert sent[0]["status"] == 413
        assert json.loads(sent[1]["body"]) == {"detail": "Request body too large."}

    def test_multipart_upload_under_limit_still_works(self):
        client = TestClient(_make_guard_test_app(max_body_bytes=10_000))
        resp = client.post(
            "/upload",
            files={"file": ("note.txt", b"hello", "text/plain")},
        )
        assert resp.status_code == 200
        assert resp.json() == {"filename": "note.txt", "content": "hello"}

    def test_websocket_scope_bypasses_body_limit(self):
        middleware = RequestSizeLimitMiddleware(_plain_app(), max_body_bytes=1)
        called = False

        async def app(scope, receive, send):
            nonlocal called
            called = True

        middleware.app = app
        sent = asyncio.run(
            _call_asgi(middleware, {"type": "websocket", "path": "/v1/chat/stream"})
        )
        assert called is True
        assert sent == []


class TestHttpRateLimitMiddleware:
    def test_returns_429_with_retry_after_and_refills(self):
        now = [100.0]
        app = _make_rate_limit_app(
            rpm=60, burst=2, clock=lambda: now[0]
        )
        client = TestClient(app)

        assert client.get("/ping").status_code == 200
        assert client.get("/ping").status_code == 200
        limited = client.get("/ping")
        assert limited.status_code == 429
        assert limited.json() == {
            "detail": "Too many requests. Please try again later."
        }
        assert limited.headers["retry-after"] == "1"

        now[0] += 1.0
        assert client.get("/ping").status_code == 200

    def test_client_buckets_are_isolated_and_ignore_forwarded_headers(self):
        middleware = HttpRateLimitMiddleware(
            _plain_app(), requests_per_minute=60, burst_size=1, clock=lambda: 0.0
        )

        def scope(host: str, forwarded: str = ""):
            headers = []
            if forwarded:
                headers.append((b"x-forwarded-for", forwarded.encode()))
            return {
                "type": "http",
                "method": "GET",
                "path": "/ping",
                "headers": headers,
                "client": (host, 1234),
            }

        first = asyncio.run(_call_asgi(middleware, scope("10.0.0.1")))
        second = asyncio.run(
            _call_asgi(middleware, scope("10.0.0.1", "203.0.113.9"))
        )
        other = asyncio.run(_call_asgi(middleware, scope("10.0.0.2")))

        assert first[0]["status"] == 200
        assert second[0]["status"] == 429
        assert other[0]["status"] == 200

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/health"),
            ("GET", "/v1/health"),
            ("GET", "/api/health"),
            ("GET", "/health/"),
            ("OPTIONS", "/ping"),
        ],
    )
    def test_health_and_options_are_exempt(self, method, path):
        middleware = HttpRateLimitMiddleware(
            _plain_app(), requests_per_minute=60, burst_size=1, clock=lambda: 0.0
        )
        sent = asyncio.run(
            _call_asgi(
                middleware,
                {
                    "type": "http",
                    "method": method,
                    "path": path,
                    "headers": [],
                    "client": ("127.0.0.1", 1234),
                },
            )
        )
        assert sent[0]["status"] == 200

    def test_disabled_middleware_does_not_limit(self):
        app = _make_rate_limit_app(enabled=False, rpm=60, burst=1)
        client = TestClient(app)
        assert all(client.get("/ping").status_code == 200 for _ in range(5))

    def test_websocket_scope_bypasses_rate_limit(self):
        middleware = HttpRateLimitMiddleware(
            _plain_app(), requests_per_minute=60, burst_size=1, clock=lambda: 0.0
        )
        called = False

        async def app(scope, receive, send):
            nonlocal called
            called = True

        middleware.app = app
        sent = asyncio.run(
            _call_asgi(middleware, {"type": "websocket", "path": "/v1/chat/stream"})
        )
        assert called is True
        assert sent == []


def _make_create_app(monkeypatch, **env):
    _clear_guard_env(monkeypatch)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    from openjarvis.core.config import JarvisConfig

    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False

    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    return app_module.create_app(engine, "test-model", config=cfg)


def test_create_app_wires_http_rate_limit_and_exempts_health(monkeypatch):
    app = _make_create_app(
        monkeypatch,
        OPENJARVIS_HTTP_RATE_LIMIT_ENABLED="true",
        OPENJARVIS_HTTP_RATE_LIMIT_RPM="60",
        OPENJARVIS_HTTP_RATE_LIMIT_BURST="1",
    )
    client = TestClient(app)
    assert client.get("/v1/models").status_code == 200
    assert client.get("/v1/models").status_code == 429
    assert client.get("/health").status_code == 200


def test_create_app_wires_body_limit_before_auth_and_inside_cors(monkeypatch):
    from openjarvis.core.config import JarvisConfig

    _clear_guard_env(monkeypatch)
    monkeypatch.setenv("OPENJARVIS_MAX_REQUEST_BODY_BYTES", "64")
    monkeypatch.setenv("OPENJARVIS_HTTP_RATE_LIMIT_ENABLED", "false")

    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.enabled = False

    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    app = app_module.create_app(
        engine,
        "test-model",
        config=cfg,
        api_key="test-key",
        cors_origins=["https://example.com"],
    )
    client = TestClient(app)
    resp = client.post(
        "/v1/chat/completions",
        content=b"x" * 100,
        headers={
            "Origin": "https://example.com",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 413
    assert resp.json() == {"detail": "Request body too large."}
    assert resp.headers.get("access-control-allow-origin") == "https://example.com"


class TestChatModelBounds:
    def test_empty_model_and_empty_messages_remain_valid(self):
        req = ChatCompletionRequest(model="", messages=[])
        assert req.model == ""
        assert req.messages == []

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"temperature": -0.01},
            {"temperature": 2.01},
            {"max_tokens": 0},
            {"max_tokens": 100_001},
            {"model": "m" * 201},
            {"messages": [{"role": "user", "content": "x"}] * 201},
            {"tools": [{}] * 129},
            {"project": "p" * 65},
            {"user_id": "u" * 257},
        ],
    )
    def test_request_bounds_reject_out_of_range_values(self, kwargs):
        payload = {
            "model": "test-model",
            "messages": [{"role": "user", "content": "hi"}],
        }
        payload.update(kwargs)
        with pytest.raises(ValidationError):
            ChatCompletionRequest(**payload)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"role": ""},
            {"role": "r" * 33},
            {"content": "c" * 200_001},
            {"name": "n" * 257},
            {"tool_calls": [{}] * 129},
            {"tool_call_id": "t" * 129},
        ],
    )
    def test_message_bounds_reject_out_of_range_values(self, kwargs):
        payload = {"role": "user", "content": "hi"}
        payload.update(kwargs)
        with pytest.raises(ValidationError):
            ChatMessage(**payload)


def test_validation_422_strips_input_ctx_url_and_secret_marker(monkeypatch):
    app = _make_create_app(
        monkeypatch,
        OPENJARVIS_HTTP_RATE_LIMIT_ENABLED="false",
    )
    client = TestClient(app)
    marker = "RAW_SECRET_INPUT_MARKER"
    resp = client.post(
        "/v1/chat/completions",
        json={
            "model": "test-model",
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": marker,
        },
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail
    for item in detail:
        assert set(item) == {"type", "loc", "msg"}
    assert marker not in resp.text
    assert "input" not in resp.text
    assert "URL" not in resp.text
