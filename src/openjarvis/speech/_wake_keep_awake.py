"""Session-scoped keep-awake for the wake-word assistant.

The display is allowed to turn off; only system sleep is requested to stay
away while a voice session is running.  This uses the Windows execution-state
API (``SetThreadExecutionState``) *and* a Windows power request
(``PowerCreateRequest`` / ``PowerSetRequest``) rather than editing any power
setting: both are tied to the running process and are released on exit (and by
Windows when the process dies).

Why both APIs
-------------
On a Modern Standby (S0 Low Power Idle) laptop, turning the display off starts
Modern Standby and the Desktop Activity Moderator suspends ordinary desktop
processes -- the wake listener stops receiving microphone frames even though
the process is still alive.  ``SetThreadExecutionState(ES_SYSTEM_REQUIRED)``
alone does not keep a user-session process running across that transition on
every host.  ``PowerRequestSystemRequired`` keeps the system out of automatic
sleep and ``PowerRequestExecutionRequired`` tells process lifetime management
that this process must keep running.  Neither requests the display, so the
display may still turn off.

On other platforms this is a no-op that explains itself.  Import-safe: no
audio library is imported and nothing runs at import time.
"""

from __future__ import annotations

import contextlib
import sys
from typing import Any, Iterator

#: Keep the system awake, allow the display to switch off.
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

#: ``POWER_REQUEST_TYPE`` values (winnt.h / winbase.h).
POWER_REQUEST_DISPLAY_REQUIRED = 0
POWER_REQUEST_SYSTEM_REQUIRED = 1
POWER_REQUEST_AWAY_MODE_REQUIRED = 2
POWER_REQUEST_EXECUTION_REQUIRED = 3

#: ``REASON_CONTEXT`` constants.
_POWER_REQUEST_CONTEXT_VERSION = 0
_POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x00000001

KEEP_AWAKE_NOTE = "system sleep prevented (display may turn off)"


def _set_execution_state(flags: int) -> bool:
    """Call the Windows API; return False when unavailable or refused."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetThreadExecutionState.restype = ctypes.c_uint
        kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint]
        return bool(kernel32.SetThreadExecutionState(flags))
    except Exception:  # noqa: BLE001 - a wake session must not die for this
        return False


class _PowerRequest:
    """One ``PowerCreateRequest`` object and its active request types."""

    def __init__(self, handle: Any, context: Any, kernel32: Any) -> None:
        self.handle = handle
        # Keep the REASON_CONTEXT and its string alive for the request lifetime.
        self._context = context
        self._kernel32 = kernel32
        self._types: list[int] = []


def _acquire_power_request() -> Any:
    """Hold SystemRequired + ExecutionRequired for this process.

    Returns an opaque object to release, or ``None`` when unavailable/refused.
    Never raises: keep-awake is best effort and must not prevent voice mode.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class _Detailed(ctypes.Structure):
            _fields_ = [
                ("LocalizedReasonModule", ctypes.c_void_p),
                ("LocalizedReasonId", ctypes.c_ulong),
                ("ReasonStringCount", ctypes.c_ulong),
                ("ReasonStrings", ctypes.POINTER(ctypes.c_wchar_p)),
            ]

        class _ReasonUnion(ctypes.Union):
            _fields_ = [
                ("Detailed", _Detailed),
                ("SimpleReasonString", ctypes.c_wchar_p),
            ]

        class _ReasonContext(ctypes.Structure):
            _anonymous_ = ("_reason",)
            _fields_ = [
                ("Version", ctypes.c_ulong),
                ("Flags", ctypes.c_ulong),
                ("_reason", _ReasonUnion),
            ]

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.PowerCreateRequest.restype = ctypes.c_void_p
        kernel32.PowerCreateRequest.argtypes = [
            ctypes.POINTER(_ReasonContext)
        ]
        kernel32.PowerSetRequest.restype = ctypes.c_int
        kernel32.PowerSetRequest.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        kernel32.PowerClearRequest.restype = ctypes.c_int
        kernel32.PowerClearRequest.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int

        reason = "OpenJarvis voice mode is listening for the wake word"
        context = _ReasonContext()
        context.Version = _POWER_REQUEST_CONTEXT_VERSION
        context.Flags = _POWER_REQUEST_CONTEXT_SIMPLE_STRING
        context.SimpleReasonString = reason

        handle = kernel32.PowerCreateRequest(ctypes.byref(context))
        if not handle:
            return None
        request = _PowerRequest(handle, context, kernel32)
        for request_type in (
            POWER_REQUEST_SYSTEM_REQUIRED,
            POWER_REQUEST_EXECUTION_REQUIRED,
        ):
            try:
                if kernel32.PowerSetRequest(handle, request_type):
                    request._types.append(request_type)
            except Exception:  # noqa: BLE001 - try the other request type
                pass
        if not request._types:
            try:
                kernel32.CloseHandle(handle)
            except Exception:  # noqa: BLE001
                pass
            return None
        return request
    except Exception:  # noqa: BLE001 - never break voice mode
        return None


def _release_power_request(request: Any) -> None:
    """Release a request returned by :func:`_acquire_power_request`."""
    if request is None:
        return
    try:
        kernel32 = getattr(request, "_kernel32", None)
        handle = getattr(request, "handle", None)
        if kernel32 is not None and handle:
            for request_type in list(getattr(request, "_types", [])):
                try:
                    kernel32.PowerClearRequest(handle, request_type)
                except Exception:  # noqa: BLE001 - release must never raise
                    pass
            try:
                kernel32.CloseHandle(handle)
            except Exception:  # noqa: BLE001
                pass
        request._types = []
        request._context = None
    except Exception:  # noqa: BLE001
        pass


def keep_system_awake(enabled: bool = True) -> contextlib.AbstractContextManager[str]:
    """Context manager that prevents system sleep while active.

    Yields a short, human-readable note for status reporting.  On exit the
    previous execution state (``ES_CONTINUOUS`` only) is restored and any
    power request is cleared, so the machine's normal sleep policy applies
    again.
    """
    return _keep_system_awake(enabled)


@contextlib.contextmanager
def _keep_system_awake(enabled: bool) -> Iterator[str]:
    if not enabled:
        yield "disabled"
        return
    if sys.platform != "win32":
        yield "not available on this platform"
        return
    ok = _set_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    request = _acquire_power_request()
    if not ok and request is None:
        yield "could not request keep-awake"
        return
    try:
        yield KEEP_AWAKE_NOTE
    finally:
        # Clear both requests: back to the normal power policy. The display was
        # never requested, so it may turn off while these are held.
        _release_power_request(request)
        _set_execution_state(ES_CONTINUOUS)


__all__ = [
    "ES_CONTINUOUS",
    "ES_DISPLAY_REQUIRED",
    "ES_SYSTEM_REQUIRED",
    "KEEP_AWAKE_NOTE",
    "POWER_REQUEST_DISPLAY_REQUIRED",
    "POWER_REQUEST_EXECUTION_REQUIRED",
    "POWER_REQUEST_SYSTEM_REQUIRED",
    "keep_system_awake",
]
