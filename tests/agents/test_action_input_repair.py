"""ReAct action-input repair: valid JSON, python literals, one object + prose."""

from __future__ import annotations

import json

import pytest

from openjarvis.agents.native_react import _canonicalize_action_input


@pytest.mark.parametrize(
    "text",
    [
        '{"expression": "4821 * 37"}',
        '{"path": "C:\\\\x"}',
        "{}",
    ],
)
def test_valid_json_is_byte_for_byte_unchanged(text):
    assert _canonicalize_action_input(text) == text


def test_python_dict_literal_is_reserialized():
    repaired = _canonicalize_action_input("{'path': 'C:\\\\x'}")
    assert json.loads(repaired) == {"path": "C:\\x"}


def test_single_object_followed_by_prose_is_repaired():
    repaired = _canonicalize_action_input('{"expression": "4821*37"} and then report it')
    assert json.loads(repaired) == {"expression": "4821*37"}


def test_multiple_objects_are_not_guessed():
    text = '{"a": 1} {"b": 2}'
    assert _canonicalize_action_input(text) == text


def test_array_or_scalar_is_not_treated_as_arguments():
    for text in ('["a", "b"] trailing', "42 trailing", '"x" trailing'):
        assert _canonicalize_action_input(text) == text


def test_garbage_passes_through_unchanged():
    text = "not json at all"
    assert _canonicalize_action_input(text) == text


def test_empty_input_is_returned_unchanged():
    assert _canonicalize_action_input("") == ""
    assert _canonicalize_action_input("   ") == "   "
