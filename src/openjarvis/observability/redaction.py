"""Structured redaction and JSON-safe conversion for diagnostics.

Observability must never turn diagnostics into a leak of credentials, API keys,
private memory content or sensitive file content.  This module keeps a
conservative allow/redact policy:

* sensitive dictionary keys are replaced wholesale (never partially shown);
* free text has credential patterns removed before truncation;
* arbitrary objects/bytes are represented only by their type/size, never by
  ``repr`` content;
* nested containers and strings are bounded so diagnostics cannot grow without
  limit or fail JSON serialization.

This is deliberately independent of execution: it never logs, writes or sends
anything.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from openjarvis.security.credential_stripper import CredentialStripper

REDACTED = "[REDACTED]"
DEFAULT_MAX_STRING = 500
DEFAULT_MAX_ITEMS = 50
DEFAULT_MAX_DEPTH = 6

# Key names whose values are secrets or private runtime content.  Token counts
# such as prompt_tokens/total_tokens are deliberately not matched: only the
# standalone word "token" (optionally separated) is treated as a credential.
_SECRET_KEY_RE = re.compile(
    r"(?:^|[_\-.])(?:password|passwd|pwd|secret|token|client[_-]?secret|"
    r"api[_-]?key|apikey|access[_-]?key|private[_-]?key|authorization|auth|"
    r"credential|credentials|cookie|session[_-]?cookie|bearer)(?:$|[_\-.]|s$)",
    re.IGNORECASE,
)
# Token-count/metric keys are telemetry numbers, not credentials.
_TOKEN_METRIC_KEYS = frozenset(
    {
        "prompt_tokens",
        "prompt_tokens_evaluated",
        "completion_tokens",
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "eval_tokens",
        "token_count",
    }
)
_TOKEN_METRIC_PREFIXES = ("tokens_per_",)

_PRIVATE_CONTENT_KEYS = frozenset(
    {
        "content",
        "contents",
        "text",
        "body",
        "payload",
        "transcript",
        "prompt",
        "reply",
        "answer",
        "messages",
        "message_text",
        "audio",
        "audio_bytes",
        "wav",
        "document",
        "documents",
        "memory",
        "memory_content",
        "file_content",
        "file_contents",
        "command",
        "arguments",
        "args",
        "description",
    }
)

_INLINE_SECRET_RES = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
    ),
    (
        "assignment",
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|"
            r"authorization|credential)\b\s*[:=]\s*['\"]?[^\s'\",;}{]+['\"]?"
        ),
    ),
    (
        "key_value",
        re.compile(r"(?i)\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{12,}\b"),
    ),
)

_STRIPPER = CredentialStripper()


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.strip().lower()
    if lowered.endswith("_tokens_evaluated"):
        return False
    if lowered in _TOKEN_METRIC_KEYS or lowered.startswith(_TOKEN_METRIC_PREFIXES):
        return False
    return lowered in _PRIVATE_CONTENT_KEYS or bool(_SECRET_KEY_RE.search(lowered))


def redact_text(value: Any, *, max_length: int = DEFAULT_MAX_STRING) -> str:
    """Return a single-line, credential-redacted, bounded string.

    Non-string values are converted safely without exposing object reprs.
    """
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    elif isinstance(value, (bytes, bytearray, memoryview)):
        text = f"<bytes:{len(bytes(value))}>"
    elif isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            text = "<non-finite>"
        else:
            text = str(value)
    else:
        text = f"<{type(value).__name__}>"

    text = _STRIPPER.strip(text)
    for label, pattern in _INLINE_SECRET_RES:
        if label == "assignment":
            text = pattern.sub(lambda m: f"{m.group(1)}=[REDACTED]", text)
        else:
            text = pattern.sub(f"[REDACTED:{label}]", text)
    text = text.replace("\r", " ").replace("\n", " ").strip()
    if max_length > 0 and len(text) > max_length:
        text = text[: max(0, max_length - 12)] + "...[truncated]"
    return text


def _safe_scalar(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else "<non-finite>"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<bytes:{len(bytes(value))}>"
    if isinstance(value, Path):
        return redact_text(str(value), max_length=300)
    if hasattr(value, "value") and isinstance(getattr(value, "value"), (str, int)):
        # Enums are represented by their scalar value, not arbitrary reprs.
        return redact_text(getattr(value, "value"))
    return f"<{type(value).__name__}>"


def redact_value(
    value: Any,
    *,
    key: str | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_items: int = DEFAULT_MAX_ITEMS,
    max_string: int = DEFAULT_MAX_STRING,
    _depth: int = 0,
) -> Any:
    """Recursively return a JSON-safe, redacted copy of *value*.

    Sensitive keys are redacted even when their value is a nested structure.
    """
    if key is not None and _is_sensitive_key(key):
        return REDACTED
    if _depth > max_depth:
        return "<max-depth>"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for index, (raw_key, raw_value) in enumerate(value.items()):
            if index >= max_items:
                out["[truncated]"] = f"<{max_items} items max>"
                break
            safe_key = redact_text(raw_key, max_length=120) or "<key>"
            if _is_sensitive_key(raw_key):
                out[safe_key] = REDACTED
            else:
                out[safe_key] = redact_value(
                    raw_value,
                    key=raw_key if isinstance(raw_key, str) else None,
                    max_depth=max_depth,
                    max_items=max_items,
                    max_string=max_string,
                    _depth=_depth + 1,
                )
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        bounded = items[:max_items]
        out_list = [
            redact_value(
                item,
                max_depth=max_depth,
                max_items=max_items,
                max_string=max_string,
                _depth=_depth + 1,
            )
            for item in bounded
        ]
        if len(items) > max_items:
            out_list.append(f"<truncated:{len(items) - max_items}>")
        return out_list
    if isinstance(value, str):
        return redact_text(value, max_length=max_string)
    return _safe_scalar(value)


def json_safe(value: Any) -> Any:
    """Alias used by ``DiagnosticEvent.to_dict`` and serializers."""
    return redact_value(value)


__all__ = [
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_ITEMS",
    "DEFAULT_MAX_STRING",
    "REDACTED",
    "json_safe",
    "redact_text",
    "redact_value",
]
