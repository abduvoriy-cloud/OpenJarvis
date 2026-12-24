"""Regression tests: ReAct ``Action Input`` that is a Python dict literal.

Local models (qwen3.5:2b among them) routinely emit single-quoted dicts such
as ``{'path': 'C:\\x'}`` for the free-text ``Action Input`` field. ``json.loads``
rejects that, so every retry produced "Invalid arguments JSON" until the turn
budget was exhausted and the run ended with "Maximum turns reached".

``NativeReActAgent._parse_response`` now canonicalizes only in that case. Valid
JSON must pass through untouched — that is the property these tests protect.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from openjarvis.agents.native_react import NativeReActAgent


def _parse(text: str) -> dict:
    engine = MagicMock()
    engine.engine_id = "mock"
    return NativeReActAgent(engine, "test-model")._parse_response(text)


def _wrap(action_input: str) -> str:
    return f"Thought: need a tool.\nAction: file_read\nAction Input: {action_input}"


class TestPythonLiteralActionInput:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("{'expression': '17 + 25'}", {"expression": "17 + 25"}),
            (
                r"{'path': 'C:\\Users\\i7\\proof.txt'}",
                {"path": "C:\\Users\\i7\\proof.txt"},
            ),
            ("{'create_dirs': True}", {"create_dirs": True}),
            ("{'n': None}", {"n": None}),
            ("{'items': [1, 2]}", {"items": [1, 2]}),
        ],
    )
    def test_single_quoted_dict_becomes_valid_json(self, raw, expected):
        parsed = _parse(_wrap(raw))
        assert parsed["action"] == "file_read"
        # The repaired value must be parseable by ToolExecutor's json.loads.
        assert json.loads(parsed["action_input"]) == expected

    def test_repaired_value_round_trips_through_json(self):
        parsed = _parse(_wrap("{'inner': {'a': 'b'}}"))
        assert json.loads(parsed["action_input"]) == {"inner": {"a": "b"}}


class TestValidJsonUntouched:
    @pytest.mark.parametrize(
        "raw",
        [
            '{"path": "C:\\\\x\\\\y.txt"}',
            '{"expression": "2+2"}',
            '{"a": 1, "b": [true, null]}',
            "{}",
        ],
    )
    def test_valid_json_is_byte_identical(self, raw):
        parsed = _parse(_wrap(raw))
        assert parsed["action_input"] == raw

    def test_json_whitespace_preserved(self):
        raw = '{ "a" : 1 }'
        parsed = _parse(_wrap(raw))
        assert parsed["action_input"] == raw


class TestNonDictLeftAlone:
    @pytest.mark.parametrize(
        "raw",
        [
            "[1, 2, 3]",
            "not json at all",
            "42",
            "{'unterminated': ",
            "",
        ],
    )
    def test_non_dict_passes_through_unchanged(self, raw):
        parsed = _parse(_wrap(raw))
        # _parse_response strips surrounding whitespace (pre-existing), but the
        # value itself must not be rewritten by the canonicalizer.
        assert parsed["action_input"] == raw.strip()

    def test_invalid_input_still_fails_honestly(self):
        """A non-repairable input must not be silently turned into success."""
        parsed = _parse(_wrap("not json at all"))
        assert parsed["action_input"] == "not json at all"
        # No fabricated repair, and the parser reports no false final answer.
        assert parsed["final_answer"] == ""
