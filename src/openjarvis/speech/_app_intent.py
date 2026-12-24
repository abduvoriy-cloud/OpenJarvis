"""Deterministic "open <app>" fast path for voice mode.

The voice loop answers with one local engine call and no tool loop, so a
request like "open Telegram" previously reached the language model, which
claimed success without launching anything.  This module recognises that
single explicit command shape, resolves it to an installed Windows shortcut,
a PATH executable, or a known website, and launches it directly.  The spoken
confirmation is therefore tied to a real launch attempt instead of a model
guess.

Scope is deliberately narrow: only an explicit open/launch command at the
start of the utterance is handled (optionally after a leaked wake phrase or a
polite prefix).  Questions and ordinary conversation return ``None`` and are
answered by the model exactly as before.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

_TRAILING = " \t\r\n.,;:!?\"'`"
_LEADING_WAKE_RE = re.compile(
    r"^(?:hey|ok|okay)?\s*jarvis\b[\s,;:.\-]*", re.IGNORECASE
)
_POLITE_PREFIX_RE = re.compile(
    r"^(?:"
    r"please\s+|kindly\s+|can you\s+|could you\s+|would you\s+|will you\s+|"
    r"i want you to\s+|i'd like you to\s+|go ahead and\s+|just\s+"
    r")+",
    re.IGNORECASE,
)
_OPEN_RE = re.compile(
    r"^(?P<verb>open|launch|start)\s+(?:up\s+)?(?:the\s+)?"
    r"(?P<target>.+?)\s*$",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\s+(?:app|application|program|for me|please|now)$", re.IGNORECASE
)

#: Web-only services commonly requested by voice.  An installed shortcut
#: always wins, so "open telegram" uses the desktop app when it exists.
_WEB_ALIASES: dict[str, Tuple[str, str]] = {
    "instagram": ("Instagram", "https://www.instagram.com/"),
    "facebook": ("Facebook", "https://www.facebook.com/"),
    "gmail": ("Gmail", "https://mail.google.com/"),
    "twitter": ("X", "https://x.com/"),
    "x": ("X", "https://x.com/"),
    "whatsapp": ("WhatsApp", "https://web.whatsapp.com/"),
    "youtube": ("YouTube", "https://www.youtube.com/"),
}

#: Names that must never be launched by a spoken command.  This mirrors the
#: terminal/security blocklist used by the computer tools without importing
#: their heavier dependency graph into the speech package.
_BLOCKED_APPS = frozenset(
    {
        "cmd",
        "cmd exe",
        "command prompt",
        "powershell",
        "powershell exe",
        "pwsh",
        "pwsh exe",
        "wt",
        "wt exe",
        "terminal",
        "windows terminal",
        "regedit",
        "regedit exe",
        "wscript",
        "wscript exe",
        "cscript",
        "cscript exe",
        "mshta",
        "mshta exe",
        "bash",
        "wsl",
        "taskmgr",
        "taskmgr exe",
        "mmc",
        "credwiz",
        "cmdkey",
    }
)

_SHORTCUT_SUFFIXES = frozenset({".lnk", ".url", ".appref-ms"})
_SKIP_NAME_TOKENS = (
    "uninstall",
    "unins",
    "remove",
    "readme",
    "help",
    "website",
    "documentation",
    "release notes",
    "license",
    "eula",
    "safe mode",
    # Localised uninstaller shortcut names (e.g. Russian Windows).
    "деинстал",
    "удалить",
    "удаление",
    "удаления",
)
_DOMAIN_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class LaunchTarget:
    """One resolved thing to launch."""

    kind: str  # "shortcut", "url", or "executable"
    target: str
    display_name: str


def _normalise(value: str) -> str:
    """Case-fold and collapse punctuation/whitespace for name matching.

    ``\\W`` is Unicode-aware, so non-English shortcut names (for example
    "Деинсталлировать Telegram") keep their words instead of collapsing to
    just "telegram" and colliding with the real app shortcut.
    """
    return " ".join(re.sub(r"[\W_]+", " ", value.casefold()).split())


def parse_open_request(text: str) -> Optional[str]:
    """Return the app/website name for an explicit open command, else ``None``."""
    if not isinstance(text, str):
        return None
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    cleaned = _LEADING_WAKE_RE.sub("", cleaned).strip(_TRAILING)
    cleaned = _POLITE_PREFIX_RE.sub("", cleaned).strip(_TRAILING)
    if not cleaned:
        return None

    match = _OPEN_RE.match(cleaned)
    if not match:
        return None
    if match.group("verb").casefold() == "start":
        # "start a timer" is a request for an action, not an application name.
        if re.match(r"^(?:a|an)\b", cleaned[match.start("target"):], re.I):
            return None

    target = match.group("target").strip(_TRAILING)
    while True:
        trimmed = _TRAILING_NOISE_RE.sub("", target).strip(_TRAILING)
        if trimmed == target:
            break
        target = trimmed
    if not target:
        return None
    if "?" in target or len(target) > 60 or len(target.split()) > 5:
        return None
    if re.search(r"\b(?:and|then)\b", target, re.IGNORECASE):
        # A compound sentence is not a single app name; leave it to the model.
        return None
    if re.match(r"^(?:a|an)\s+", target, re.IGNORECASE):
        return None
    if _normalise(target) in _BLOCKED_APPS:
        return target  # recognised, but resolution below refuses it
    return target


def _shortcut_dirs() -> list[Path]:
    """Return the per-user and all-users Start Menu Programs directories."""
    if sys.platform != "win32":
        return []
    dirs: list[Path] = []
    for env_name in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(env_name)
        if not base:
            continue
        path = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if path.is_dir():
            dirs.append(path)
    return dirs


def _match_score(target_norm: str, stem_norm: str) -> int:
    if not target_norm or not stem_norm:
        return 0
    if stem_norm == target_norm:
        return 100
    if stem_norm.startswith(target_norm + " ") or stem_norm.endswith(
        " " + target_norm
    ):
        return 80
    target_tokens = target_norm.split()
    stem_tokens = stem_norm.split()
    if all(token in stem_tokens for token in target_tokens):
        return 70
    return 0


def _resolve_shortcut(
    target: str, search_dirs: Iterable[Path]
) -> Optional[LaunchTarget]:
    target_norm = _normalise(target)
    if not target_norm:
        return None
    candidates: list[tuple[int, int, str, Path]] = []
    for directory in search_dirs:
        try:
            entries = directory.rglob("*")
            for path in entries:
                if not path.is_file():
                    continue
                if path.suffix.casefold() not in _SHORTCUT_SUFFIXES:
                    continue
                stem = path.stem
                stem_norm = _normalise(stem)
                if any(token in stem_norm for token in _SKIP_NAME_TOKENS):
                    continue
                score = _match_score(target_norm, stem_norm)
                if score:
                    candidates.append((score, len(stem_norm), str(path), path))
        except OSError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1], item[2].casefold()))
    best = candidates[0]
    chosen = best[3]
    return LaunchTarget("shortcut", str(chosen), chosen.stem)


def resolve_open_target(
    target: str, *, search_dirs: Optional[Iterable[Path]] = None
) -> Optional[LaunchTarget]:
    """Resolve *target* to an installed shortcut, PATH executable or website."""
    raw = (target or "").strip(_TRAILING)
    if not raw:
        return None
    normalised = _normalise(raw)
    if normalised in _BLOCKED_APPS:
        return None

    dirs = list(search_dirs) if search_dirs is not None else _shortcut_dirs()
    shortcut = _resolve_shortcut(raw, dirs)
    if shortcut is not None:
        return shortcut

    web = _WEB_ALIASES.get(normalised)
    if web is not None:
        return LaunchTarget("url", web[1], web[0])

    if _DOMAIN_RE.match(raw):
        url = raw if re.match(r"^https?://", raw, re.I) else "https://" + raw
        host = re.sub(r"^https?://(?:www\.)?", "", url, flags=re.I).split("/")[0]
        return LaunchTarget("url", url, host)

    for candidate in (raw, f"{raw}.exe"):
        found = shutil.which(candidate)
        if found:
            display = Path(found).stem
            return LaunchTarget("executable", found, display)
    return None


def _default_launcher(resolved: LaunchTarget) -> None:
    if resolved.kind == "url":
        if sys.platform == "win32":
            starter = getattr(os, "startfile", None)
            if starter is None:
                raise RuntimeError("os.startfile is unavailable")
            starter(resolved.target)
        else:
            webbrowser.open(resolved.target)
        return
    if sys.platform == "win32":
        starter = getattr(os, "startfile", None)
        if starter is None:
            raise RuntimeError("os.startfile is unavailable")
        starter(resolved.target)
        return
    subprocess.Popen(
        [resolved.target],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def launch_open_request(
    text: str,
    *,
    launcher: Optional[Callable[[LaunchTarget], Any]] = None,
    search_dirs: Optional[Iterable[Path]] = None,
) -> Optional[Tuple[bool, str]]:
    """Handle an explicit open command.

    Returns ``None`` when *text* is not an explicit open command.  Otherwise
    returns ``(ok, spoken_message)``; the caller can speak the message without
    asking the language model to guess what happened.
    """
    target = parse_open_request(text)
    if target is None:
        return None
    if _normalise(target) in _BLOCKED_APPS:
        return False, "I can't open that application."
    resolved = resolve_open_target(target, search_dirs=search_dirs)
    if resolved is None:
        safe_name = target if len(target) <= 40 else "that application"
        return False, f"I couldn't find an app called {safe_name}."
    run = launcher or _default_launcher
    try:
        run(resolved)
    except Exception as exc:  # noqa: BLE001 - a launch failure must not strand voice
        logger.warning("app launch fast path failed: %s", type(exc).__name__)
        return False, f"I couldn't open {resolved.display_name}."
    return True, f"Opening {resolved.display_name}."


__all__ = [
    "LaunchTarget",
    "launch_open_request",
    "parse_open_request",
    "resolve_open_target",
]
