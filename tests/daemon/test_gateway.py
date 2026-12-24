from __future__ import annotations


def test_gateway_session_key_format():
    from openjarvis.daemon.gateway import GatewayDaemon

    key = GatewayDaemon.session_key(
        platform="telegram", chat_type="dm", chat_id="12345", thread_id=None
    )
    assert key == "agent:main:telegram:dm:12345:None"


def test_gateway_session_key_deterministic():
    from openjarvis.daemon.gateway import GatewayDaemon

    key1 = GatewayDaemon.session_key("discord", "group", "abc", "thread1")
    key2 = GatewayDaemon.session_key("discord", "group", "abc", "thread1")
    assert key1 == key2


def test_gateway_start_connects_channels_and_scheduler():
    from openjarvis.daemon.gateway import GatewayDaemon

    calls = []

    class FakeChannel:
        def connect(self):
            calls.append("connect")

        def disconnect(self):
            calls.append("disconnect")

        def status(self):
            return "connected"

    class FakeScheduler:
        def start(self):
            calls.append("scheduler-start")

        def stop(self):
            calls.append("scheduler-stop")

    daemon = GatewayDaemon(
        channels={"telegram": FakeChannel()},
        agent_scheduler=FakeScheduler(),
    )
    daemon.start()
    assert daemon.running is True
    assert calls == ["connect", "scheduler-start"]
    status = daemon.status()
    assert status["running"] is True
    assert status["channels"] == {"telegram": "connected"}
    daemon.stop()
    assert daemon.running is False
    assert calls == ["connect", "scheduler-start", "scheduler-stop", "disconnect"]


def test_gateway_start_isolates_channel_connect_errors():
    from openjarvis.daemon.gateway import GatewayDaemon

    class Broken:
        def connect(self):
            raise RuntimeError("boom")

        def disconnect(self):
            pass

    daemon = GatewayDaemon(channels={"broken": Broken()})
    daemon.start()
    assert daemon.running is True
    daemon.stop()


def test_gateway_cli_start_delegates_to_real_daemon(monkeypatch):
    from click.testing import CliRunner

    from openjarvis.cli import daemon_cmd, gateway_cmd

    seen = {}

    def fake_start(host, port, engine_key, model_name, agent_name):
        seen.update(
            host=host,
            port=port,
            engine_key=engine_key,
            model_name=model_name,
            agent_name=agent_name,
        )

    monkeypatch.setattr(daemon_cmd.start, "callback", fake_start)
    result = CliRunner().invoke(
        gateway_cmd.gateway,
        ["start", "--host", "127.0.0.1", "--port", "8123"],
    )
    assert result.exit_code == 0, result.output
    assert seen == {
        "host": "127.0.0.1",
        "port": 8123,
        "engine_key": None,
        "model_name": None,
        "agent_name": None,
    }


def test_gateway_cli_status_delegates_to_daemon(monkeypatch):
    from click.testing import CliRunner

    from openjarvis.cli import daemon_cmd, gateway_cmd

    seen = []

    def fake_status(json_output):
        seen.append(json_output)

    monkeypatch.setattr(daemon_cmd.status, "callback", fake_status)
    result = CliRunner().invoke(gateway_cmd.gateway, ["status", "--json"])
    assert result.exit_code == 0, result.output
    assert seen == [True]
