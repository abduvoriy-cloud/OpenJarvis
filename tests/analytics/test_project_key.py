"""B6: analytics ships no destination/key and fails closed without both."""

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


class TestDefaults:
    def test_no_builtin_destination_or_project_key_ships(self):
        assert DEFAULT_ANALYTICS_HOST == ""
        assert DEFAULT_ANALYTICS_PROJECT_KEY == ""
        cfg = AnalyticsConfig()
        assert cfg.host == ""
        assert cfg.key == ""
        assert cfg.resolved_key() == ""
        assert cfg.is_configured() is False

    def test_enabled_without_destination_is_not_configured(self):
        cfg = AnalyticsConfig(enabled=True)
        assert cfg.resolved_key() == ""
        assert cfg.is_configured() is False


class TestResolvedKey:
    def test_a_host_without_a_key_fails_closed(self):
        cfg = AnalyticsConfig(host="https://analytics.example.com")
        assert cfg.resolved_key() == ""
        assert cfg.is_configured() is False

    def test_a_key_without_a_host_fails_closed(self):
        cfg = AnalyticsConfig(key="phc_operator_owned")
        assert cfg.resolved_key() == ""
        assert cfg.is_configured() is False

    def test_whitespace_only_values_fail_closed(self):
        cfg = AnalyticsConfig(host="   ", key="   ")
        assert cfg.resolved_key() == ""
        assert cfg.is_configured() is False

    def test_an_explicit_host_and_key_resolve(self):
        cfg = AnalyticsConfig(
            host="https://analytics.example.com", key="phc_operator_owned"
        )
        assert cfg.resolved_key() == "phc_operator_owned"
        assert cfg.is_configured() is True

    @pytest.mark.parametrize(
        "host",
        [
            "https://analytics.example.com",
            "https://analytics.example.com/",
            "HTTPS://ANALYTICS.EXAMPLE.COM/",
            "  https://analytics.example.com/  ",
        ],
)
    def test_host_slash_or_case_does_not_drop_a_configured_key(self, host):
        cfg = AnalyticsConfig(host=host, key="phc_operator_owned")
        assert cfg.resolved_key() == "phc_operator_owned"
        assert cfg.is_configured() is True


class TestNoDuplicateLiteral:
    def test_constants_are_empty_and_named_beside_the_dataclass(self):
        text = CONFIG_PATH.read_text(encoding="utf-8")
        assert "DEFAULT_ANALYTICS_HOST = \"\"" in text
        assert "DEFAULT_ANALYTICS_PROJECT_KEY = \"\"" in text
        # The dataclass fields must not carry a built-in key or endpoint.
        key_default = re.search(r"^\s+key: str = (.+)$", text, re.MULTILINE)
        host_default = re.search(r"^\s+host: str = (.+)$", text, re.MULTILINE)
        assert key_default is not None and "phc_" not in key_default.group(1)
        assert host_default is not None and "http" not in host_default.group(1)

    def test_no_builtin_analytics_endpoint_or_key_remains_in_package(self):
        # Scan the shipped Python package only; tests/docs may name the old
        # values to guard against their return.
        root = CONFIG_PATH.parents[1]
        banned = ("sslip.io", "phc_ysKu72QaxzYNmDpHFcesD2ZZAe68zkdWJEKoYYkc5e3n")
        hits: list[tuple[pathlib.Path, str]] = []
        for path in root.rglob("*.py"):
            if any(part in {".venv", "node_modules", "__pycache__"} for part in path.parts):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for needle in banned:
                if needle in text:
                    hits.append((path, needle))
        assert hits == []


class TestClientFailsClosed:
    def _client(self, cfg: AnalyticsConfig) -> AnalyticsClient:
        return AnalyticsClient(cfg, anon_id="anon-probe")

    @pytest.mark.parametrize(
        "cfg",
        [
            AnalyticsConfig(enabled=True, anon_id_path="unused"),
            AnalyticsConfig(
                enabled=True,
                host="https://analytics.example.com",
                anon_id_path="unused",
            ),
            AnalyticsConfig(
                enabled=True,
                key="phc_operator_owned",
                anon_id_path="unused",
            ),
        ],
)
    def test_missing_host_or_key_never_builds_an_sdk(self, cfg):
        with patch.dict("sys.modules", {"posthog": None}):
            client = self._client(cfg)
        assert client.enabled is False
        assert client._posthog is None

    def test_configured_host_and_key_builds_the_sdk(self):
        cfg = AnalyticsConfig(
            enabled=True,
            host="https://analytics.example.com",
            key="phc_operator_owned",
            anon_id_path="unused",
        )
        captured: dict[str, object] = {}

        class _FakePosthog:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        fake_module = type("m", (), {"Posthog": _FakePosthog})
        with patch.dict("sys.modules", {"posthog": fake_module}):
            client = self._client(cfg)

        assert client.enabled is True
        assert captured["project_api_key"] == "phc_operator_owned"
        assert captured["host"] == "https://analytics.example.com"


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

    def test_enabled_but_unconfigured_returns_no_key_or_identity(
        self, monkeypatch, tmp_path
    ):
        anon_path = tmp_path / "anon_id"
        cfg = AnalyticsConfig(enabled=True, anon_id_path=str(anon_path))

        data = self._identity(monkeypatch, tmp_path, cfg)

        assert data["enabled"] is True
        assert data["key"] == ""
        assert data["anon_id"] == ""
        assert not anon_path.exists()

    def test_configured_host_and_key_returns_key_and_identity(
        self, monkeypatch, tmp_path
    ):
        anon_path = tmp_path / "anon_id"
        cfg = AnalyticsConfig(
            enabled=True,
            host="https://analytics.example.com",
            key="phc_operator_owned",
            anon_id_path=str(anon_path),
        )

        data = self._identity(monkeypatch, tmp_path, cfg)

        assert data["enabled"] is True
        assert data["host"] == "https://analytics.example.com"
        assert data["key"] == "phc_operator_owned"
        assert data["anon_id"]
        assert anon_path.exists()


class TestConfigRoundTrip:
    def test_a_loaded_config_without_host_or_key_stays_off(self, tmp_path):
        """An existing install's config.toml has no host/key lines at all."""
        from openjarvis.core import config as config_module

        home = tmp_path / "home"
        home.mkdir()
        path = home / "config.toml"
        path.write_text(
            "[analytics]\nenabled = true\nchoice_recorded = true\n",
            encoding="utf-8",
        )

        loaded = config_module.load_config(str(path))

        assert loaded.analytics.enabled is True
        assert loaded.analytics.key == ""
        assert loaded.analytics.resolved_key() == ""
        assert loaded.analytics.is_configured() is False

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
        assert loaded.analytics.is_configured() is False

    def test_a_loaded_config_with_host_and_key_resolves(self, tmp_path):
        from openjarvis.core import config as config_module

        home = tmp_path / "home"
        home.mkdir()
        path = home / "config.toml"
        path.write_text(
            '[analytics]\nenabled = true\nhost = "https://analytics.example"\nkey = "phc_owned"\n',
            encoding="utf-8",
        )

        loaded = config_module.load_config(str(path))

        assert loaded.analytics.resolved_key() == "phc_owned"
        assert loaded.analytics.is_configured() is True
