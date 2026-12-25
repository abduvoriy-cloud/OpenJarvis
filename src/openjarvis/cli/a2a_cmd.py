"""``jarvis a2a`` — run and call OpenJarvis remote nodes over the A2A protocol."""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

import click

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _devices_db_path() -> str:
    from openjarvis.core.paths import get_config_dir

    return str(get_config_dir() / "a2a_devices.db")


def _tasks_db_path() -> str:
    from openjarvis.core.paths import get_config_dir

    return str(get_config_dir() / "a2a_tasks.db")


def _client(
    base_url: str,
    token: str,
    timeout: float,
    ca_cert: Optional[str] = None,
):
    from openjarvis.a2a.client import A2AClient

    return A2AClient(
        base_url,
        timeout=timeout,
        auth_token=token or None,
        ca_cert=ca_cert or None,
    )


def _run_client_call(call: Callable[[], Any]) -> Any:
    from openjarvis.a2a.client import A2AClientError

    try:
        return call()
    except A2AClientError as exc:
        raise click.ClickException(str(exc)) from exc
    except Exception as exc:  # httpx / network errors
        raise click.ClickException(str(exc)) from exc


def _echo_handler(text: str) -> str:
    return f"echo:{text}"


def _jarvis_handler(
    engine: Optional[str], model: Optional[str]
) -> Callable[[str], str]:
    state: dict[str, Any] = {"jarvis": None}

    def handler(text: str) -> str:
        if state["jarvis"] is None:
            from openjarvis.sdk import Jarvis

            state["jarvis"] = Jarvis(engine_key=engine, model=model)
        return state["jarvis"].ask(text)

    return handler


def _print_task(task: Any, as_json: bool) -> None:
    if as_json:
        click.echo(json.dumps(task.to_dict(), ensure_ascii=False, indent=2))
    else:
        task_id = getattr(task, "task_id", "")
        state = getattr(task, "state", "")
        click.echo(f"task_id={task_id} state={state}")
        output = getattr(task, "output_text", "")
        if output:
            click.echo(output)


def _token_option(func: Callable[..., Any]) -> Callable[..., Any]:
    return click.option(
        "--token",
        envvar="OPENJARVIS_A2A_TOKEN",
        default="",
        help="Bearer token for the remote node (or OPENJARVIS_A2A_TOKEN).",
    )(func)


def _ca_option(func: Callable[..., Any]) -> Callable[..., Any]:
    return click.option(
        "--ca-cert",
        default=None,
        help="Path to a PEM CA certificate for an HTTPS remote node.",
    )(func)


def _timeout_option(func: Callable[..., Any]) -> Callable[..., Any]:
    return click.option(
        "--timeout",
        type=float,
        default=30.0,
        show_default=True,
        help="HTTP timeout in seconds.",
    )(func)


@click.group()
def a2a() -> None:
    """Run a remote-node A2A server or call another OpenJarvis node."""


@a2a.command()
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind address.")
@click.option("--port", type=int, default=8765, show_default=True, help="Bind port.")
@click.option(
    "--name",
    default="OpenJarvis Node",
    show_default=True,
    help="Agent card name.",
)
@click.option(
    "--description",
    default="OpenJarvis remote node (A2A)",
    show_default=True,
    help="Agent card description.",
)
@click.option(
    "--token",
    envvar="OPENJARVIS_A2A_TOKEN",
    default="",
    help="Master bearer token required for inbound requests "
    "(or OPENJARVIS_A2A_TOKEN).",
)
@click.option(
    "--allow-unauthenticated",
    is_flag=True,
    help="Loopback-only smoke mode: allow a node with no bearer token.",
)
@click.option(
    "--handler",
    type=click.Choice(["echo", "jarvis"]),
    default="echo",
    show_default=True,
    help="What incoming tasks run: 'echo' or a local Jarvis agent.",
)
@click.option("--engine", default=None, help="Engine key for --handler jarvis.")
@click.option("--model", default=None, help="Model name for --handler jarvis.")
@click.option("--tls-cert", default=None, help="PEM certificate file (enables HTTPS).")
@click.option("--tls-key", default=None, help="PEM private key file (enables HTTPS).")
@click.option(
    "--in-memory-tasks",
    is_flag=True,
    help="Keep task history in memory instead of the persistent task DB.",
)
@click.option(
    "--no-device-registry",
    is_flag=True,
    help="Do not accept paired-device tokens (master token only).",
)
@click.option(
    "--no-web",
    is_flag=True,
    help="Do not serve the installable mobile web client (PWA) at /.",
)
def serve(
    host: str,
    port: int,
    name: str,
    description: str,
    token: str,
    allow_unauthenticated: bool,
    handler: str,
    engine: Optional[str],
    model: Optional[str],
    tls_cert: Optional[str],
    tls_key: Optional[str],
    in_memory_tasks: bool,
    no_device_registry: bool,
    no_web: bool,
) -> None:
    """Serve an OpenJarvis node over the A2A HTTP protocol."""
    token = (token or "").strip() or None
    loopback = host in _LOOPBACK_HOSTS
    if token is None and not (loopback and allow_unauthenticated):
        raise click.ClickException(
            "Refusing to start an unauthenticated A2A node. Pass --token "
            "(or set OPENJARVIS_A2A_TOKEN); for loopback smoke tests only, "
            "pass --allow-unauthenticated with a loopback --host."
        )
    if bool(tls_cert) != bool(tls_key):
        raise click.ClickException("Pass both --tls-cert and --tls-key, or neither.")

    import uvicorn

    from openjarvis.a2a.devices import DeviceRegistry
    from openjarvis.a2a.http import create_a2a_app
    from openjarvis.a2a.protocol import AgentCard
    from openjarvis.a2a.server import A2AServer

    scheme = "https" if tls_cert else "http"
    card = AgentCard(
        name=name,
        description=description,
        url=f"{scheme}://{host}:{port}",
        capabilities=["text"],
        skills=["ask"],
    )
    task_handler = (
        _echo_handler if handler == "echo" else _jarvis_handler(engine, model)
    )
    registry = None
    if not no_device_registry:
        registry = DeviceRegistry(_devices_db_path())
    server = A2AServer(
        card,
        handler=task_handler,
        auth_token=token,
        store_path=None if in_memory_tasks else _tasks_db_path(),
        device_registry=registry,
    )
    app = create_a2a_app(server, web_enabled=not no_web)

    auth_mode = "bearer"
    if token is None:
        auth_mode = "device-registry only" if registry is not None else "none"
    elif registry is not None:
        auth_mode = "bearer+device-registry"
    click.echo(
        f"A2A node '{name}' listening on {scheme}://{host}:{port} (auth={auth_mode})"
    )
    if not no_web:
        click.echo(f"Web client (PWA): {scheme}://{host}:{port}/")
    run_kwargs: dict[str, Any] = {"host": host, "port": port, "log_level": "warning"}
    if tls_cert:
        run_kwargs["ssl_certfile"] = tls_cert
        run_kwargs["ssl_keyfile"] = tls_key
    uvicorn.run(app, **run_kwargs)


@a2a.command()
@click.option("--name", "device_name", required=True, help="Human name for the device.")
@click.option("--json", "as_json", is_flag=True, help="Print JSON.")
def pair(device_name: str, as_json: bool) -> None:
    """Pair a new device and print its one-time bearer token."""
    from openjarvis.a2a.devices import DeviceRegistry

    registry = DeviceRegistry(_devices_db_path())
    try:
        device, device_token = registry.pair(device_name)
    finally:
        registry.close()
    if as_json:
        payload = device.to_dict()
        payload["token"] = device_token
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        click.echo(f"device_id={device.device_id}")
        click.echo(f"name={device.name}")
        click.echo(f"token={device_token}")
        click.echo("Store this token now; it is not shown again.")


@a2a.command()
@click.option("--json", "as_json", is_flag=True, help="Print JSON.")
def devices(as_json: bool) -> None:
    """List paired devices."""
    from openjarvis.a2a.devices import DeviceRegistry

    registry = DeviceRegistry(_devices_db_path())
    try:
        items = [device.to_dict() for device in registry.list()]
    finally:
        registry.close()
    if as_json:
        click.echo(json.dumps(items, ensure_ascii=False, indent=2))
        return
    if not items:
        click.echo("No paired devices.")
        return
    for item in items:
        state = "revoked" if item["revoked"] else "active"
        click.echo(
            f"{item['device_id']}  {item['name']}  {state}  "
            f"last_seen={item['last_seen_at'] or '-'}"
        )


@a2a.command()
@click.argument("device_id")
def revoke(device_id: str) -> None:
    """Revoke a paired device token."""
    from openjarvis.a2a.devices import DeviceRegistry

    registry = DeviceRegistry(_devices_db_path())
    try:
        ok = registry.revoke(device_id)
    finally:
        registry.close()
    if not ok:
        raise click.ClickException(f"Device not found: {device_id}")
    click.echo(f"device_id={device_id} revoked=true")


@a2a.command()
@click.argument("url")
@_token_option
@_ca_option
@_timeout_option
@click.option("--json", "as_json", is_flag=True, help="Print the full agent card JSON.")
def card(
    url: str,
    token: str,
    ca_cert: Optional[str],
    timeout: float,
    as_json: bool,
) -> None:
    """Fetch and print a remote node's agent discovery card."""
    client = _client(url, token, timeout, ca_cert)
    discovered = _run_client_call(client.discover)
    if as_json:
        click.echo(json.dumps(discovered.to_dict(), ensure_ascii=False, indent=2))
    else:
        click.echo(f"name={discovered.name}")
        click.echo(f"url={discovered.url}")
        schemes = (discovered.authentication or {}).get("schemes", [])
        click.echo(f"auth={','.join(schemes) if schemes else 'none'}")
        click.echo(f"capabilities={','.join(discovered.capabilities)}")


@a2a.command()
@click.argument("url")
@click.argument("text")
@_token_option
@_ca_option
@_timeout_option
@click.option("--json", "as_json", is_flag=True, help="Print the full task JSON.")
def send(
    url: str,
    text: str,
    token: str,
    ca_cert: Optional[str],
    timeout: float,
    as_json: bool,
) -> None:
    """Send a task to a remote node and print the result."""
    client = _client(url, token, timeout, ca_cert)
    task = _run_client_call(lambda: client.send_task(text))
    _print_task(task, as_json)


@a2a.command()
@click.argument("url")
@click.argument("task_id")
@_token_option
@_ca_option
@_timeout_option
@click.option("--json", "as_json", is_flag=True, help="Print the full task JSON.")
def get(
    url: str,
    task_id: str,
    token: str,
    ca_cert: Optional[str],
    timeout: float,
    as_json: bool,
) -> None:
    """Fetch the status of a task on a remote node."""
    client = _client(url, token, timeout, ca_cert)
    task = _run_client_call(lambda: client.get_task(task_id))
    _print_task(task, as_json)


@a2a.command()
@click.argument("url")
@click.argument("task_id")
@_token_option
@_ca_option
@_timeout_option
@click.option("--json", "as_json", is_flag=True, help="Print the full task JSON.")
def cancel(
    url: str,
    task_id: str,
    token: str,
    ca_cert: Optional[str],
    timeout: float,
    as_json: bool,
) -> None:
    """Cancel a task on a remote node."""
    client = _client(url, token, timeout, ca_cert)
    task = _run_client_call(lambda: client.cancel_task(task_id))
    _print_task(task, as_json)
