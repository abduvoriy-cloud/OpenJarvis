"""Structured redaction and JSON-safe conversion tests."""

from __future__ import annotations

import json

from openjarvis.observability.redaction import (
    REDACTED,
    json_safe,
    redact_text,
    redact_value,
)


def test_sensitive_keys_are_redacted_wholesale():
    payload = {
        "api_key": "sk-live-1234567890abcdefghijklmnop",
        "password": "hunter2",
        "Authorization": "Bearer abcdefghijklmnopqrstuvwxyz123456",
        "nested": {"client_secret": {"value": "super-secret"}},
        "content": "private memory content",
        "text": "private transcription",
        "transcript": "spoken words",
        "prompt": "user prompt",
        "reply": "assistant reply",
        "audio": b"RIFF....",
        "command": "cat ~/.ssh/id_rsa",
        "arguments": "--token abc",
    }
    safe = redact_value(payload)
    assert safe["api_key"] == REDACTED
    assert safe["password"] == REDACTED
    assert safe["Authorization"] == REDACTED
    assert safe["nested"]["client_secret"] == REDACTED
    for key in (
        "content",
        "text",
        "transcript",
        "prompt",
        "reply",
        "audio",
        "command",
        "arguments",
    ):
        assert safe[key] == REDACTED
    dumped = json.dumps(safe)
    assert "hunter2" not in dumped
    assert "private memory content" not in dumped
    assert "spoken words" not in dumped
    assert "id_rsa" not in dumped
    assert "super-secret" not in dumped


def test_token_count_keys_are_not_mistaken_for_secrets():
    safe = redact_value(
        {
            "prompt_tokens": 123,
            "completion_tokens": 45,
            "total_tokens": 168,
            "tokens_per_joule": 9.5,
        }
    )
    assert safe == {
        "prompt_tokens": 123,
        "completion_tokens": 45,
        "total_tokens": 168,
        "tokens_per_joule": 9.5,
    }


def test_inline_credentials_are_redacted_and_strings_bounded():
    text = (
        "failed with sk-abcdefghijklmnopqrstuvwxyz and "
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789 "
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456 "
        "password=hunter2"
    )
    redacted = redact_text(text, max_length=500)
    for secret in (
        "sk-abcdefghijklmnopqrstuvwxyz",
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "Bearer abcdefghijklmnopqrstuvwxyz123456",
        "hunter2",
    ):
        assert secret not in redacted
    assert "[REDACTED" in redacted
    assert len(redact_text("x" * 1000)) < 1000
    assert redact_text("x" * 1000).endswith("...[truncated]")


def test_json_safe_handles_arbitrary_objects_cycles_and_nonfinite():
    class Weird:
        def __repr__(self) -> str:
            return "SECRET_REPR_CONTENT"

    value: dict[str, object] = {
        "object": Weird(),
        "bytes": b"secret-bytes",
        "nan": float("nan"),
        "inf": float("inf"),
        "path": "C:/Users/example/private.txt",
    }
    safe = json_safe(value)
    dumped = json.dumps(safe, allow_nan=False)
    assert "SECRET_REPR_CONTENT" not in dumped
    assert "secret-bytes" not in dumped
    assert safe["object"] == "<Weird>"
    assert safe["bytes"] == "<bytes:12>"

    cycle: list[object] = []
    cycle.append(cycle)
    safe_cycle = json_safe(cycle)
    json.dumps(safe_cycle, allow_nan=False)


def test_nested_containers_are_bounded():
    deep: dict[str, object] = {"leaf": "value"}
    for _ in range(10):
        deep = {"next": deep}
    safe = json_safe(deep)
    assert "<max-depth>" in json.dumps(safe)

    many = list(range(100))
    safe_many = json_safe(many)
    assert len(safe_many) <= 51
    assert str(safe_many[-1]).startswith("<truncated:")
