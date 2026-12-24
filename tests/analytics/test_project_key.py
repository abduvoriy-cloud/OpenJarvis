"""P3-7: the built-in analytics key is public, but project-scoped.

The ``phc_`` key in this package is a PostHog **ingestion** key. It is
write-only, it cannot read anything, and it is designed to be shipped to
clients -- so "it is in the source" is not the defect. The defect is that it
used to be an inline dataclass default that was sent to *whatever host
``[analytics] host`` said*, i.e. a config edit could point the OpenJarvis
project key at an unrelated server. A key belongs to one project on one host.

These tests pin the replacement contract:

* the default configuration still resolves the built-in key (no behaviour
  change for the normal install);
* an explicitly configured key always wins (self-hosted operators);
* a substituted host without a key resolves to ``""`` -- fail closed, and the
  client never constructs an SDK with the built-in key;
* the key is a named constant, not a duplicated string literal in ``config.py``.
"""

from __future__ import annotations

import pathlib
import re
from unittest.mock import patch

import pytest

from openjarvis.analytics.client import AnalyticsClient
from openjarvis.core.config import (
    DEFAULT_ANALYTICS_HOST,
    DEFAULT_ANALYTICS_PROJECT_KEY,
    AnalyticsConfig,
)

CONFIG_PATH = pathlib.Path(__file__).resolve().parents[2] / "src" / "openjarvis"
CONFIG_PATH = CONFIG_PATH / "core" / "config.py"


class TestResolvedKey:
    def test_the_default_install_resolves_the_built_in_key(self):
        cfg = AnalyticsConfig(enabled=True)
        assert cfg.key == ""
        assert cfg.resolved_key() == DEFAULT_ANALYTICS_PROJECT_KEY

    def test_a_trailing_slash_or_case_does_not_change_the_host(self):
        for variant in (
            DEFAULT_ANALYTICS_HOST + "/",
            DEFAULT_ANALYTICS_HOST.upper(),
            "  " + DEFAULT_ANALYTICS_HOST + "/  ",
        ):
            assert AnalyticsConfig(host=variant).resolved_key() == (
                DEFAULT_ANALYTICS_PROJECT_KEY
            ), variant

    def test_an_explicit_key_wins(self):
        cfg = AnalyticsConfig(key="phc_operator_owned")
        assert cfg.resolved_key() == "phc_operator_owned"

    def test_a_substituted_host_without_a_key_fails_closed(self):
        cfg = AnalyticsConfig(host="https://analytics.example.com")
        assert cfg.resolved_key() == ""

    def test_a_substituted_host_with_its_own_key_uses_that_key(self):
        cfg = AnalyticsConfig(
            host="https://analytics.example.com", key="phc_operator_owned"
        )
        assert cfg.resolved_key() == "phc_operator_owned"

    def test_an_empty_host_is_not_the_default(self):
        assert AnalyticsConfig(host="").resolved_key() == ""


class TestNoDuplicateLiteral:
    def test_the_key_exists_once_in_the_package(self):
        root = CONFIG_PATH.parents[3]
        hits: list[tuple[pathlib.Path, int]] = []
        for path in root.rglob("*.py"):
            if any(part in {".venv", "node_modules", "__pycache__"} for part in path.parts):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in re.finditer(re.escape(DEFAULT_ANALYTICS_PROJECT_KEY), text):
                hits.append((path, text[: match.start()].count("\n") + 1))
        assert len(hits) == 1, hits
        assert hits[0][0].name == "config.py"

    def test_it_is_a_named_constant_beside_the_dataclass(self):
        text = CONFIG_PATH.read_text(encoding="utf-8")
        assert "DEFAULT_ANALYTICS_PROJECT_KEY = " in text
        # The dataclass field must not carry the literal as its default.
        field_default = re.search(r'^\s+key: str = (.+)$', text, re.MULTILINE)
        assert field_default is not None
        assert "phc_" not in field_default.group(1)


class TestClientFailsClosed:
    def _client(self, cfg: AnalyticsConfig) -> AnalyticsClient:
        return AnalyticsClient(cfg, anon_id="anon-probe")

    def test_a_foreign_host_without_a_key_never_builds_an_sdk(self):
        cfg = AnalyticsConfig(
            enabled=True,
            host="https://analytics.example.com",
            anon_id_path="unused",
        )
        with patch.dict("sys.modules", {"posthog": None}):
            client = self._client(cfg)
        assert client.enabled is False
        assert client._posthog is None

    def test_the_default_host_builds_the_sdk_with_the_built_in_key(self):
        cfg = AnalyticsConfig(enabled=True, anon_id_path="unused")
        captured: dict[str, object] = {}

        class _FakePosthog:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        fake_module = type("m", (), {"Posthog": _FakePosthog})
        with patch.dict("sys.modules", {"posthog": fake_module}):
            client = self._client(cfg)

        assert client.enabled is True
        assert captured["project_api_key"] == DEFAULT_ANALYTICS_PROJECT_KEY
        assert captured["host"] == DEFAULT_ANALYTICS_HOST


class TestIdentityRoute:
    """Drive the real endpoint -- a reimplementation would prove nothing."""

    @staticmethod
    def _identity(monkeypatch, tmp_path, cfg: AnalyticsConfig) -> dict:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from openjarvis.core.config import JarvisConfig
        from openjarvis.server import analytics_routes

        container = JarvisConfig()
        container.analytics = cfg
        monkeypatch.setattr(analytics_routes, "load_config", lambda: container)
        app = FastAPI()
        app.include_router(analytics_routes.router)
        return TestClient(app).get("/v1/analytics/identity").json()

    def test_a_substituted_host_returns_no_key(self, monkeypatch, tmp_path):
        cfg = AnalyticsConfig(
            enabled=True,
            host="https://analytics.example.com",
            anon_id_path=str(tmp_path / "anon_id"),
        )

        data = self._identity(monkeypatch, tmp_path, cfg)

        assert data["enabled"] is True
        assert data["host"] == "https://analytics.example.com"
        assert data["key"] == ""

    def test_the_default_configuration_returns_the_built_in_key(
        self, monkeypatch, tmp_path
    ):
        cfg = AnalyticsConfig(
            enabled=True, anon_id_path=str(tmp_path / "anon_id")
        )

        data = self._identity(monkeypatch, tmp_path, cfg)

        assert data["key"] == DEFAULT_ANALYTICS_PROJECT_KEY


class TestConfigRoundTrip:
    def test_a_loaded_config_without_a_key_resolves_the_built_in_one(self, tmp_path):
        """An existing install's config.toml has no ``key`` line at all."""
        from openjarvis.core import config as config_module

        home = tmp_path / "home"
        home.mkdir()
        (home / "config.toml").write_text(
            "[analytics]\nenabled = true\nchoice_recorded = true\n",
            encoding="utf-8",
        )
        path = home / "config.toml"

        loaded = config_module.load_config(str(path))

        assert loaded.analytics.enabled is True
        assert loaded.analytics.key == ""
        assert loaded.analytics.resolved_key() == DEFAULT_ANALYTICS_PROJECT_KEY

    @pytest.mark.parametrize("host", ["https://a.example", "https://b.example/"])
    def test_a_loaded_config_with_a_custom_host_has_no_key(self, tmp_path, host):
        from openjarvis.core import config as config_module

        home = tmp_path / "home"
        home.mkdir()
        path = home / "config.toml"
        path.write_text(
            f'[analytics]\nenabled = true\nhost = "{host}"\n',
            encoding="utf-8",
        )

        loaded = config_module.load_config(str(path))

        assert loaded.analytics.resolved_key() == ""
