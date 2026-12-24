"""Contract tests for :class:`OllamaEmbedder`'s failure surface.

No network: a fake ``httpx`` module is injected so the error paths can be
exercised deterministically. The defect this guards is not "the request fails"
-- an absent model *should* fail -- but that it used to fail as a bare
``httpx.HTTPStatusError: Client error '404 Not Found'``, which named neither
the model nor the command that fixes it.
"""

from __future__ import annotations

import types

import pytest

from openjarvis.tools.storage.embeddings import OllamaEmbedder


class _Response:
    def __init__(self, status_code: int, payload: object = None) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise AssertionError("raise_for_status should not be reached on 404")

    def json(self) -> object:
        return self._payload


class _FakeHttpx(types.ModuleType):
    def __init__(self, *, post: _Response, get: _Response) -> None:
        super().__init__("httpx")
        self.posted: list[tuple[str, dict]] = []
        self._post_response = post
        self._get_response = get

    def post(self, url, json=None, timeout=None):  # noqa: A002 - mirrors httpx
        self.posted.append((url, json or {}))
        return self._post_response

    def get(self, url, timeout=None):
        return self._get_response


def _embedder_with(httpx_module: _FakeHttpx) -> OllamaEmbedder:
    embedder = OllamaEmbedder()
    embedder._httpx = httpx_module  # noqa: SLF001 - injection point for the test
    return embedder


def test_missing_model_names_the_model_and_the_fix():
    fake = _FakeHttpx(post=_Response(404), get=_Response(200, {"models": []}))
    embedder = _embedder_with(fake)

    with pytest.raises(RuntimeError) as excinfo:
        embedder.embed(["hello"])

    message = str(excinfo.value)
    assert "nomic-embed-text" in message
    assert "ollama pull nomic-embed-text" in message
    # It must not look like a generic HTTP failure the user has to decode.
    assert "404" not in message


def test_is_available_false_when_model_absent():
    fake = _FakeHttpx(
        post=_Response(200),
        get=_Response(200, {"models": [{"name": "qwen3.5:2b"}]}),
    )
    assert _embedder_with(fake).is_available() is False


def test_is_available_true_when_model_present():
    fake = _FakeHttpx(
        post=_Response(200),
        get=_Response(200, {"models": [{"name": "nomic-embed-text:latest"}]}),
    )
    assert _embedder_with(fake).is_available() is True


def test_is_available_false_when_daemon_is_down():
    class _Dead(_FakeHttpx):
        def get(self, url, timeout=None):
            raise ConnectionError("connection refused")

    fake = _Dead(post=_Response(200), get=_Response(200))
    # The probe must answer False, never raise out of a startup path.
    assert _embedder_with(fake).is_available() is False


def test_successful_embed_returns_vectors():
    fake = _FakeHttpx(
        post=_Response(200, {"embeddings": [[0.1, 0.2, 0.3]]}),
        get=_Response(200, {"models": [{"name": "nomic-embed-text"}]}),
    )
    vectors = _embedder_with(fake).embed(["hello"])
    assert vectors.shape == (1, 3)
    assert fake.posted[0][1]["model"] == "nomic-embed-text"
