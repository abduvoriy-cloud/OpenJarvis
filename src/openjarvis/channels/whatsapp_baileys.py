"""WhatsAppBaileysChannel -- bidirectional WhatsApp messaging via Baileys protocol.

Spawns a Node.js subprocess that runs the Baileys bridge (JSON-line protocol
on stdio).  The bridge handles QR-code authentication, message sending, and
incoming-message forwarding.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.channels._stubs import (
    BaseChannel,
    ChannelHandler,
    ChannelMessage,
    ChannelStatus,
)
from openjarvis.core.events import EventBus, EventType
from openjarvis.core.paths import get_config_dir
from openjarvis.core.registry import ChannelRegistry

logger = logging.getLogger(__name__)

# Path to the bundled bridge shipped inside the package.
# In editable installs this lives next to this file; in wheel installs
# it is placed under _node_modules/ to avoid namespace package conflicts.
_BRIDGE_SRC = Path(__file__).resolve().parent / "whatsapp_baileys_bridge"
if not _BRIDGE_SRC.exists():
    _BRIDGE_SRC = (
        Path(__file__).resolve().parents[2]
        / "_node_modules"
        / "whatsapp_baileys_bridge"
    )

# Default runtime directory (npm install + auth state).
_DEFAULT_RUNTIME_DIR = get_config_dir() / "whatsapp_baileys_bridge"


def _newest_mtime(path: Path) -> float:
    """Return the newest file modification time under ``path`` (0.0 if empty).

    Used to decide whether a copied tree is already current. Allowing an
    ``OSError`` per entry keeps an unreadable file from turning a staleness
    check into a crash.
    """
    newest = 0.0
    for child in path.rglob("*"):
        try:
            if child.is_file():
                newest = max(newest, child.stat().st_mtime)
        except OSError:
            continue
    return newest


@ChannelRegistry.register("whatsapp_baileys")
class WhatsAppBaileysChannel(BaseChannel):
    """Bidirectional WhatsApp channel using the Baileys protocol.

    Communicates with a Node.js bridge subprocess over JSON-line stdio.

    Parameters
    ----------
    auth_dir:
        Directory for Baileys auth state persistence.  Defaults to
        ``~/.openjarvis/whatsapp_baileys_bridge/auth``.
    assistant_name:
        Display name used by the assistant in conversations.
    assistant_has_own_number:
        If ``True`` the assistant has a dedicated WhatsApp number and will
        not filter out its own messages.
    bus:
        Optional event bus for publishing channel events.
    """

    channel_id = "whatsapp_baileys"

    def __init__(
        self,
        *,
        auth_dir: str = "",
        assistant_name: str = "Jarvis",
        assistant_has_own_number: bool = False,
        bus: Optional[EventBus] = None,
    ) -> None:
        self._auth_dir = auth_dir
        self._assistant_name = assistant_name
        self._assistant_has_own_number = assistant_has_own_number
        self._bus = bus
        self._handlers: List[ChannelHandler] = []
        self._status = ChannelStatus.DISCONNECTED
        self._process: Optional[subprocess.Popen] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._runtime_dir = _DEFAULT_RUNTIME_DIR
        self._last_qr: str = ""

    # -- bridge lifecycle -------------------------------------------------------

    def _npm_executable(self) -> List[str]:
        """Return the argv prefix that runs npm on this host.

        On Windows npm is the ``npm.cmd`` shim, and ``CreateProcess`` does not
        resolve ``.cmd`` from a bare name: ``subprocess.run(["npm", ...])``
        raises ``FileNotFoundError`` even when Node.js is installed and on
        ``PATH``. That produced the false advice *"npm was not found on PATH,
        install Node.js 22+"* on machines that already had it. Resolving the
        real path first makes the install step work, and makes the message
        true when npm genuinely is missing.
        """
        from openjarvis.core.npm import find_npm

        found = find_npm()
        if found:
            return [found]
        raise RuntimeError(
            "npm was not found on PATH, so the WhatsApp bridge dependencies "
            "cannot be installed. Install Node.js 22+ (which provides npm), "
            "then retry."
        )

    def _run_npm(
        self,
        runtime: Path,
        args: List[str],
        *,
        purpose: str,
        timeout: int = 600,
    ) -> None:
        """Run npm in the bridge directory, reporting failures honestly.

        Every failure mode becomes one ``RuntimeError`` naming the command and
        the directory, because ``connect()`` must report through ``status()``
        and its reason -- never raise a traceback at a caller.
        """
        argv = self._npm_executable() + args
        joined = "npm " + " ".join(args)
        logger.info("Running `%s` (%s) in %s", joined, purpose, runtime)
        try:
            subprocess.run(
                argv,
                cwd=str(runtime),
                check=True,
                capture_output=True,
                # Bounded: connect() must not hang indefinitely on a stalled
                # registry or an interactive npm prompt.
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "npm was not found on PATH, so the WhatsApp bridge could not "
                f"{purpose}. Install Node.js 22+ (which provides npm), then "
                f"run `{joined}` in {runtime}."
            ) from exc
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr or b""
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            stdout = exc.stdout or b""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", "replace")
            tail = (stderr.strip() or stdout.strip())[-400:]
            raise RuntimeError(
                f"`{joined}` failed while trying to {purpose} in {runtime} "
                f"({exc.returncode}): {tail or 'no output'}"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"`{joined}` timed out after {timeout} s while trying to "
                f"{purpose}. Run it manually in {runtime} and retry."
            ) from exc
        except OSError as exc:
            # Permission errors, a locked directory, a missing shim: still a
            # setup failure, never a traceback out of connect().
            raise RuntimeError(
                f"Could not run `{joined}` to {purpose} in {runtime}: {exc}"
            ) from exc

    def _ensure_bridge(self) -> Path:
        """Materialise the bridge and compile it when the bundle has no ``dist``.

        Returns the path to ``dist/bridge.js``.

        ``dist/`` is gitignored, so a fresh checkout -- and the wheel built
        from it -- ships TypeScript sources with no compiled JavaScript. The
        old code copied only ``dist/`` and then failed with *"Ensure the
        bridge TypeScript has been compiled"*, which was true but useless: the
        sources it would have needed were never copied, and no command was
        named. Now the runtime directory also receives ``src/`` and
        ``tsconfig.json``, and a missing entry point is compiled with
        ``npm run build``.

        Raises
        ------
        RuntimeError
            If Node.js or npm is missing, an npm step fails, or no entry point
            can be produced. The message names the command to run.
        OSError
            If the runtime directory cannot be written (permissions, a file
            where a directory belongs, a full disk). ``connect()`` turns this
            into an ``ERROR`` status rather than a traceback.
        """
        if shutil.which("node") is None:
            raise RuntimeError(
                "Node.js is required for WhatsAppBaileysChannel but 'node' "
                "was not found on PATH.  Install Node.js 22+ and try again."
            )

        runtime = self._runtime_dir
        runtime.mkdir(parents=True, exist_ok=True)

        # Copy the manifest and the TypeScript config first, then the trees.
        for name in ("package.json", "tsconfig.json"):
            src_file = _BRIDGE_SRC / name
            dst_file = runtime / name
            if src_file.exists() and (
                not dst_file.exists()
                or src_file.stat().st_mtime > dst_file.stat().st_mtime
            ):
                shutil.copy2(src_file, dst_file)

        # ``dist`` is output, ``src`` is input. Without ``src`` a runtime
        # directory that lacks ``dist`` cannot be repaired at all.
        for name in ("dist", "src"):
            src_dir = _BRIDGE_SRC / name
            dst_dir = runtime / name
            if not src_dir.exists():
                continue
            if dst_dir.exists() and _newest_mtime(dst_dir) >= _newest_mtime(src_dir):
                continue
            if dst_dir.exists():
                shutil.rmtree(dst_dir)
            shutil.copytree(src_dir, dst_dir)

        bridge_js = runtime / "dist" / "bridge.js"
        node_modules = runtime / "node_modules"
        source_entry = runtime / "src" / "bridge.ts"

        if not bridge_js.exists() and not source_entry.exists():
            raise RuntimeError(
                f"No bridge entry point: neither {bridge_js} nor the "
                f"TypeScript source {source_entry} exists, so nothing can be "
                "run or compiled. Reinstall OpenJarvis, or copy the bundled "
                f"whatsapp_baileys_bridge directory into {runtime}."
            )

        if bridge_js.exists():
            if not node_modules.exists():
                self._run_npm(
                    runtime,
                    ["install", "--production"],
                    purpose="install the bridge runtime dependencies",
                )
            return bridge_js

        # No compiled output. Install everything (TypeScript is a
        # devDependency, so ``--production`` would leave nothing to build
        # with), then compile.
        typescript = node_modules / "typescript"
        if not node_modules.exists() or not typescript.exists():
            self._run_npm(
                runtime,
                ["install"],
                purpose="install the bridge dependencies, including TypeScript",
            )
        self._run_npm(runtime, ["run", "build"], purpose="compile the bridge")

        if not bridge_js.exists():
            raise RuntimeError(
                f"`npm run build` completed but {bridge_js} is still missing. "
                f"Check the TypeScript output in {runtime / 'dist'} and run "
                f"`npm run build` there to see the compiler error."
            )
        return bridge_js

    # -- BaseChannel interface ---------------------------------------------------

    def connect(self) -> None:
        """Spawn the Node.js bridge subprocess and start the reader thread."""
        if self._status == ChannelStatus.CONNECTED:
            return

        self._status = ChannelStatus.CONNECTING
        self._status_reason = ""

        try:
            bridge_js = self._ensure_bridge()
        except (RuntimeError, OSError) as exc:
            # ``OSError`` matters as much as ``RuntimeError``: a permission
            # error copying the bridge, a full disk or a missing node shim are
            # all setup failures. Only ``RuntimeError`` was caught, so those
            # escaped connect() as tracebacks.
            logger.error("Bridge setup failed: %s", exc)
            self._status = ChannelStatus.ERROR
            if isinstance(exc, RuntimeError):
                self._status_reason = str(exc)
            else:
                self._status_reason = (
                    "the WhatsApp bridge files could not be prepared in "
                    f"{self._runtime_dir}: {exc}"
                )
            return

        auth = self._auth_dir or str(self._runtime_dir / "auth")

        try:
            self._stop_event.clear()
            self._process = subprocess.Popen(
                ["node", str(bridge_js), "--auth-dir", auth],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self._reader_thread = threading.Thread(
                target=self._reader_loop,
                daemon=True,
            )
            self._reader_thread.start()
            logger.info(
                "WhatsApp Baileys bridge started (pid=%s)",
                self._process.pid,
            )
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            logger.exception("Failed to start bridge subprocess")
            self._status = ChannelStatus.ERROR
            self._status_reason = f"the Node.js bridge could not be started: {exc}"

    def disconnect(self) -> None:
        """Send disconnect command to the bridge and terminate the subprocess."""
        self._stop_event.set()

        if self._process is not None and self._process.stdin is not None:
            try:
                self._write_command({"type": "disconnect"})
            except Exception:
                logger.debug("Could not send disconnect command", exc_info=True)

        if self._process is not None:
            try:
                self._process.terminate()
                self._process.wait(timeout=5.0)
            except Exception:
                logger.debug("Bridge process termination error", exc_info=True)
            self._process = None

        if self._reader_thread is not None:
            self._reader_thread.join(timeout=5.0)
            self._reader_thread = None

        self._status = ChannelStatus.DISCONNECTED
        self._status_reason = ""

    def send(
        self,
        channel: str,
        content: str,
        *,
        conversation_id: str = "",
        metadata: Dict[str, Any] | None = None,
    ) -> bool:
        """Send a message to a WhatsApp JID via the bridge subprocess."""
        if self._process is None or self._status != ChannelStatus.CONNECTED:
            logger.warning("Cannot send: bridge not connected")
            return False

        try:
            self._write_command(
                {
                    "type": "send",
                    "jid": channel,
                    "text": content,
                }
            )
            self._publish_sent(channel, content, conversation_id)
            return True
        except Exception:
            logger.debug("WhatsApp Baileys send failed", exc_info=True)
            return False

    def status(self) -> ChannelStatus:
        """Return the current connection status."""
        return self._status

    def list_channels(self) -> List[str]:
        """Return available channel identifiers."""
        return ["whatsapp_baileys"]

    def on_message(self, handler: ChannelHandler) -> None:
        """Register a callback for incoming messages."""
        self._handlers.append(handler)

    # -- internal helpers -------------------------------------------------------

    def _write_command(self, cmd: Dict[str, Any]) -> None:
        """Write a JSON-line command to the bridge's stdin."""
        if self._process is None or self._process.stdin is None:
            raise RuntimeError("Bridge process not running")
        line = json.dumps(cmd, separators=(",", ":")) + "\n"
        self._process.stdin.write(line)
        self._process.stdin.flush()

    def _reader_loop(self) -> None:
        """Background thread: read JSON lines from bridge stdout."""
        proc = self._process
        if proc is None or proc.stdout is None:
            return

        try:
            for raw_line in proc.stdout:
                if self._stop_event.is_set():
                    break

                line = raw_line.strip()
                if not line:
                    continue

                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("Non-JSON line from bridge: %s", line)
                    continue

                self._handle_bridge_event(event)
        except Exception:
            if not self._stop_event.is_set():
                logger.debug("Reader loop error", exc_info=True)
                self._status = ChannelStatus.ERROR
                self._status_reason = "the WhatsApp bridge reader failed"
        finally:
            # stdout closing means the Node process is gone. Leaving the
            # adapter at CONNECTED would claim a live path that no longer
            # exists. A deliberate disconnect() sets the stop event first.
            if not self._stop_event.is_set() and self._status in (
                ChannelStatus.CONNECTED,
                ChannelStatus.DEGRADED,
                ChannelStatus.CONNECTING,
            ):
                self._status = ChannelStatus.DISCONNECTED
                self._status_reason = (
                    "the WhatsApp bridge process exited unexpectedly; restart "
                    "the channel to reconnect"
                )

    def _handle_bridge_event(self, event: Dict[str, Any]) -> None:
        """Dispatch a single JSON event from the bridge."""
        event_type = event.get("type", "")

        if event_type == "status":
            new_status = event.get("status", "")
            if new_status == "connected":
                self._status = ChannelStatus.CONNECTED
                self._status_reason = ""
                logger.info("WhatsApp Baileys bridge connected")
            elif new_status == "disconnected":
                # The bridge socket dropped. The Node process is still running
                # and reconnecting, so this is DEGRADED, not DISCONNECTED:
                # outbound and inbound may return without operator action.
                self._status = ChannelStatus.DEGRADED
                self._status_reason = (
                    "the bridge lost its WhatsApp connection and is "
                    "reconnecting; if this persists, rescan the QR code"
                )

        elif event_type == "qr":
            self._last_qr = event.get("data", "")
            # The process is healthy but authentication is not done, so no
            # message can be received yet. That is exactly DEGRADED.
            self._status = ChannelStatus.DEGRADED
            self._status_reason = (
                "the bridge is running but WhatsApp is not authenticated yet; "
                "scan the QR code to finish connecting"
            )
            logger.info("WhatsApp QR code received -- scan to authenticate")

        elif event_type == "message":
            cm = ChannelMessage(
                channel="whatsapp_baileys",
                sender=event.get("sender", ""),
                content=event.get("text", ""),
                message_id=event.get("message_id", ""),
                conversation_id=event.get("jid", ""),
            )
            for handler in self._handlers:
                try:
                    handler(cm)
                except Exception:
                    logger.exception("WhatsApp Baileys handler error")
            if self._bus is not None:
                self._bus.publish(
                    EventType.CHANNEL_MESSAGE_RECEIVED,
                    {
                        "channel": cm.channel,
                        "sender": cm.sender,
                        "content": cm.content,
                        "message_id": cm.message_id,
                    },
                )

        elif event_type == "error":
            message = event.get("message", "unknown")
            logger.error("Bridge error: %s", message)
            self._status = ChannelStatus.ERROR
            self._status_reason = f"the WhatsApp bridge reported an error: {message}"

    def _publish_sent(self, channel: str, content: str, conversation_id: str) -> None:
        """Publish a CHANNEL_MESSAGE_SENT event on the bus."""
        if self._bus is not None:
            self._bus.publish(
                EventType.CHANNEL_MESSAGE_SENT,
                {
                    "channel": channel,
                    "content": content,
                    "conversation_id": conversation_id,
                },
            )


__all__ = ["WhatsAppBaileysChannel"]
