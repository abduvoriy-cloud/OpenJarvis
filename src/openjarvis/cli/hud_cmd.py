"""``jarvis hud`` -- open the full-screen JARVIS HUD in a browser window.

The HUD is served by the API server at ``/hud``. This command only opens a
window; it does not start or stop the server. ``jarvis wake assist`` calls
:func:`open_hud_on_wake` when the wake word is heard so the interface appears
the moment the user says "Jarvis".
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import urllib.request
import webbrowser
from typing import Optional

import click

logger = logging.getLogger(__name__)

_LOOPBACK_WILDCARDS = {"0.0.0.0", "::", "[::]", ""}

# Browsers that support the Chromium ``--app=`` window used for a chrome-less
# HUD. Order matters: Edge ships with Windows, Chrome is a common alternative.
_APP_BROWSER_CANDIDATES = (
    ("msedge", ("msedge.exe",)),
    ("chrome", ("chrome.exe",)),
)

_WINDOWS_BROWSER_PATHS = (
    r"Microsoft\Edge\Application\msedge.exe",
    r"Google\Chrome\Application\chrome.exe",
)

_wake_launch_lock = threading.Lock()
_wake_launched = False
_wake_thread: Optional[threading.Thread] = None


def _server_base() -> str:
    host, port = "127.0.0.1", 8000
    try:
        from openjarvis.core.config import load_config

        server = load_config().server
        configured_host = str(getattr(server, "host", "") or "").strip()
        configured_port = int(getattr(server, "port", 0) or 0)
        if configured_host and configured_host not in _LOOPBACK_WILDCARDS:
            host = configured_host
        if configured_port > 0:
            port = configured_port
    except Exception:  # noqa: BLE001 - fall back to the default local server
        pass
    return f"http://{host}:{port}"


def hud_url(*, wake: bool = False, view: Optional[str] = None) -> str:
    """Return the HUD URL derived from the configured server bind address."""
    url = _server_base() + "/hud"
    if str(view or "").strip().lower() == "full":
        url += "/full"
    if wake:
        url += "?wake=1"
    return url


def hackless_url() -> str:
    """Return the HACKLESS workspace URL on the configured local server."""
    return _server_base() + "/hackless"


def notify_hud_mode(mode: str, *, timeout: float = 1.5) -> bool:
    """Tell a running server/HUD to switch between ``wake`` and ``full``."""
    try:
        body = json.dumps({"mode": str(mode).strip().lower()}).encode("utf-8")
        request = urllib.request.Request(
            _server_base() + "/v1/hud/mode",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return 200 <= int(response.status) < 300
    except Exception:  # noqa: BLE001 - server may not be running yet
        return False


def _hud_profile_dir() -> str:
    """Dedicated browser profile for HUD app windows.

    Reusing the user's main Edge/Chrome profile either opens the HUD as a tab
    in an existing window or inherits extensions that can break rendering. A
    separate profile keeps the HUD an independent app window with a clean page.
    """
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "OpenJarvis", "hud-browser")
    os.makedirs(path, exist_ok=True)
    return path


def _app_browser_command(url: str) -> Optional[list[str]]:
    """Return an ``--app`` browser command line if a Chromium browser exists."""
    if os.name != "nt":
        return None
    bases = (
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("ProgramFiles", ""),
        os.environ.get("LOCALAPPDATA", ""),
    )
    for executable, names in _APP_BROWSER_CANDIDATES:
        found = shutil.which(executable)
        if not found:
            for base in bases:
                if not base:
                    continue
                for relative in _WINDOWS_BROWSER_PATHS:
                    candidate = os.path.join(base, relative)
                    if candidate.lower().endswith(names[0]) and os.path.isfile(candidate):
                        found = candidate
                        break
                if found:
                    break
        if found:
            return [
                found,
                f"--user-data-dir={_hud_profile_dir()}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-sync",
                "--disable-background-networking",
                f"--app={url}",
            ]
    return None


def launch_hud(url: Optional[str] = None, *, wake: bool = False) -> str:
    """Open the HUD in an app-style window, falling back to the default browser.

    Returns the URL that was opened. Launch failures are logged rather than
    raised so a missing browser never breaks ``jarvis wake assist``.
    """
    target = url or hud_url(wake=wake)
    try:
        command = _app_browser_command(target)
        if command is not None:
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
        else:
            webbrowser.open(target)
    except Exception as exc:  # noqa: BLE001 - opening a window is best effort
        logger.warning("Could not open HUD at %s: %s", target, exc)
    return target


def open_hud_on_wake() -> None:
    """Open the HUD once per process when the wake word is detected.

    The launch runs on a daemon thread so slow browser startup never delays
    the voice loop. Repeated wake events in the same session reuse the window
    instead of spawning a browser per turn.
    """
    global _wake_launched, _wake_thread
    # Opt-out for users (and automated tests) that do not want a window to
    # appear on every wake detection: ``OPENJARVIS_HUD_ON_WAKE=0``.
    if os.environ.get("OPENJARVIS_HUD_ON_WAKE", "1").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return
    with _wake_launch_lock:
        if _wake_launched:
            return
        _wake_launched = True
        _wake_thread = threading.Thread(
            target=launch_hud,
            kwargs={"wake": True},
            name="hud-wake-launch",
            daemon=True,
        )
        _wake_thread.start()


def _reset_wake_launch_guard() -> None:
    """Test helper: allow the next wake to open the HUD again.
    """
    global _wake_launched, _wake_thread
    with _wake_launch_lock:
        _wake_launched = False
        _wake_thread = None


def open_hackless() -> None:
    """Open the HACKLESS workspace in an app-style window (best effort).

    Called when the spoken command "run hackless" is heard. The launch runs on
    a daemon thread so browser startup never blocks the voice loop.
    """
    target = hackless_url()
    threading.Thread(
        target=launch_hud,
        args=(target,),
        name="hackless-launch",
        daemon=True,
    ).start()


@click.command("hud")
@click.option("--url", "url_override", default=None, help="HUD URL to open.")
@click.option(
    "--full",
    is_flag=True,
    default=False,
    help="Open the full-system control HUD directly.",
)
@click.option(
    "--no-open",
    is_flag=True,
    default=False,
    help="Print the HUD URL without opening a browser window.",
)
def hud(url_override: Optional[str], full: bool, no_open: bool) -> None:
    """Open the full-screen JARVIS HUD served by the local API server."""
    if full and not url_override:
        notify_hud_mode("full")
    target = url_override or hud_url(view="full" if full else None)
    if no_open:
        click.echo(target)
        return
    opened = launch_hud(target)
    click.echo(f"JARVIS HUD: {opened}")
