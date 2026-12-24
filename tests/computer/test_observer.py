"""Mission 15 observer/grounding tests against the deterministic fixture."""

from __future__ import annotations

import copy
import json

import pytest

from openjarvis.computer.models import ComputerAccessDisabled
from openjarvis.computer.observer import (
    DesktopObserver,
    WindowNotFoundError,
    receipt_summary,
)
from tests.computer._helpers import desktop_config
from tests.tools.desktop_fixtures import FixtureDesktopBackend


def _observer(backend=None, **kwargs):
    return DesktopObserver(backend=backend or FixtureDesktopBackend(), **kwargs)


def test_observe_separates_observed_facts_from_inferences():
    payload = _observer().observe(include_ocr=True)
    assert payload["schema"] == "openjarvis.computer.observation.v1"
    assert payload["simulated"] is True
    assert payload["observed_at"] > 0
    assert payload["observation_sha256"]
    assert "untrusted" in payload["source_policy"].lower()

    observed = payload["observed"]
    assert len(observed["windows"]) == 3
    for window in observed["windows"]:
        assert window["source"] == "uia"
        assert window["confidence"] == 1.0
        assert window["observed"] is True
        for element in window["elements"]:
            assert element["source"] == "uia"
            assert element["observed"] is True
    assert observed["focused"]["observed"] is True
    assert observed["ocr"]["available"] is True
    assert len(observed["ocr"]["lines"]) == 3
    for line in observed["ocr"]["lines"]:
        assert line["source"] == "ocr"
        assert line["untrusted"] is True
        assert line["confidence"] == 0.7

    inferred = payload["inferred"]
    classification = inferred["application_classification"]
    assert classification["source"] == "inferred"
    assert classification["category"] == "settings"
    assert classification["confidence"] == 0.7
    assert classification["uncertain"] is True
    assert inferred["dialogs"]
    assert inferred["error_lines"]
    assert inferred["active_application"]["window_id"] == "hwnd:101"


def test_observe_without_ocr_or_inference():
    payload = _observer().observe(include_ocr=False, include_inference=False)
    assert payload["observed"]["ocr"]["available"] is False
    assert payload["observed"]["ocr"]["lines"] == []
    assert payload["inferred"]["application_classification"]["category"] == "unverified"
    assert payload["inferred"]["application_classification"]["confidence"] == 0.0


def test_windows_returns_summary_without_elements():
    payload = _observer().windows()
    observed = payload["observed"]
    assert observed["count"] == 3
    assert len(observed["windows"]) == 3
    for window in observed["windows"]:
        assert "elements" not in window
        assert "element_count" in window
        assert window["observed"] is True
    titles = [window["title"] for window in observed["windows"]]
    assert "Calculator" in titles
    assert "Settings \u2014 Jarvis Fixture" in titles


def test_inspect_by_window_id_and_exact_title():
    observer = _observer()
    by_id = observer.inspect(window_id="hwnd:101")
    window = by_id["observed"]["window"]
    assert window["title"] == "Settings \u2014 Jarvis Fixture"
    assert len(by_id["observed"]["controls"]) == 3
    assert len(by_id["observed"]["fields"]) == 2
    assert all(field["typeable"] is True for field in by_id["observed"]["fields"])
    assert all(control["click_center"] for control in by_id["observed"]["controls"])

    by_title = observer.inspect(target="Calculator")
    assert by_title["observed"]["window"]["window_id"] == "hwnd:202"


def test_inspect_missing_or_ambiguous_window_raises():
    observer = _observer()
    with pytest.raises(WindowNotFoundError):
        observer.inspect(target="No Such Window")
    with pytest.raises(WindowNotFoundError):
        observer.inspect(target="o")


def test_ground_element_exact_unique_and_element_id():
    observer = _observer()
    raw, _ = observer.observe_raw(include_ocr=True)
    result = observer.ground_element(raw, target="Save")
    assert result["ok"] is True
    assert result["source"] == "uia"
    assert result["match_count"] == 1
    assert result["window_id"] == "hwnd:101"
    assert result["element_id"] == "hwnd:101:e1"
    assert result["point"] == {"x": 140, "y": 115}
    assert result["confidence"] == 1.0

    by_id = observer.ground_element(raw, element_id="hwnd:101:e2")
    assert by_id["ok"] is True
    assert by_id["name"] == "Cancel"


def test_ground_element_is_never_fuzzy_and_reports_ambiguity():
    observer = _observer()
    raw, _ = observer.observe_raw(include_ocr=True)
    ambiguous = observer.ground_element(raw, target="Cancel")
    assert ambiguous["ok"] is False
    assert ambiguous["code"] == "ambiguous_target"
    assert ambiguous["match_count"] == 2

    narrowed = observer.ground_element(raw, target="Cancel", window_id="hwnd:101")
    assert narrowed["ok"] is True
    assert narrowed["element_id"] == "hwnd:101:e2"

    missing = observer.ground_element(raw, target="Save As")
    assert missing["ok"] is False
    assert missing["code"] == "not_found"

    fuzzy = observer.ground_element(raw, target="Sav")
    assert fuzzy["ok"] is False
    assert fuzzy["code"] == "not_found"


def test_ground_element_typeable_only_and_password_flag():
    observer = _observer()
    raw, _ = observer.observe_raw(include_ocr=True)
    not_typeable = observer.ground_element(raw, target="Save", typeable_only=True)
    assert not_typeable["ok"] is False
    assert not_typeable["code"] == "not_typeable"

    password = observer.ground_element(raw, target="Password", typeable_only=True)
    assert password["ok"] is True
    assert password["is_password"] is True


def test_ground_element_ocr_fallback_requires_flag_and_marks_source():
    observer = _observer()
    raw, _ = observer.observe_raw(include_ocr=True)
    denied = observer.ground_element(raw, target="Welcome to the fixture desktop")
    assert denied["ok"] is False
    assert denied["code"] == "not_found"

    ocr = observer.ground_element(
        raw,
        target="Welcome to the fixture desktop",
        allow_ocr_fallback=True,
    )
    assert ocr["ok"] is True
    assert ocr["source"] == "ocr"
    assert ocr["confidence"] == 0.7
    assert ocr["observed"] is True
    assert ocr["element_id"] == ""
    assert ocr["point"]


def test_wait_for_change_detects_change_times_out_and_cancels():
    backend = FixtureDesktopBackend()
    observer = _observer(backend)
    raw, _ = observer.observe_raw(include_ocr=False)
    from openjarvis.tools.desktop import _observation_digest

    baseline = _observation_digest(raw)

    timeout = observer.wait_for_change(
        baseline, timeout_seconds=0.12, poll_interval_seconds=0.05
    )
    assert timeout["changed"] is False
    assert timeout["timed_out"] is True
    assert timeout["attempts"] >= 1

    backend.state["windows"][0]["title"] = "Changed Window"
    changed = observer.wait_for_change(
        baseline, timeout_seconds=0.5, poll_interval_seconds=0.05
    )
    assert changed["changed"] is True
    assert changed["timed_out"] is False
    assert changed["observation_sha256"] != baseline

    fresh, _ = observer.observe_raw(include_ocr=False)
    fresh_digest = _observation_digest(fresh)
    cancelled = observer.wait_for_change(
        fresh_digest,
        timeout_seconds=1.0,
        poll_interval_seconds=0.05,
        cancel_check=lambda: True,
    )
    assert cancelled["cancelled"] is True
    assert cancelled["changed"] is False


def test_receipt_summary_is_audit_safe():
    observer = _observer()
    raw, _ = observer.observe_raw(include_ocr=True)
    assert "Welcome to the fixture desktop" in json.dumps(raw)
    summary = receipt_summary(raw, digest_value="abc123")
    dumped = json.dumps(summary)
    assert "Welcome to the fixture desktop" not in dumped
    assert "Error: the file could not be found." not in dumped
    assert "elements" not in dumped
    assert "png" not in dumped
    assert summary["observation_sha256"] == "abc123"
    assert summary["window_count"] == 3
    assert summary["foreground_title"] == "Settings \u2014 Jarvis Fixture"


def test_disabled_config_blocks_observation_and_grounding():
    observer = _observer(config=desktop_config(enabled=False))
    with pytest.raises(ComputerAccessDisabled):
        observer.observe()
    with pytest.raises(ComputerAccessDisabled):
        observer.windows()
    with pytest.raises(ComputerAccessDisabled):
        observer.inspect(window_id="hwnd:101")
    with pytest.raises(ComputerAccessDisabled):
        observer.observe_raw()


def test_enabled_config_allows_observation():
    observer = _observer(config=desktop_config(enabled=True))
    payload = observer.observe()
    assert len(payload["observed"]["windows"]) == 3


def test_ground_element_stale_id_is_distinct_from_missing_target():
    observer = _observer()
    fresh, _ = observer.observe_raw(include_ocr=False)
    stale = copy.deepcopy(fresh)
    # Simulate a stale observation where hwnd:101:e2 now points at a different
    # control and the expected target is absent from the narrowed window.
    window = stale["windows"][0]
    window["elements"] = [
        element for element in window["elements"] if element["name"] != "Cancel"
    ]
    mismatched = observer.ground_element(
        stale,
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
    )
    assert mismatched["ok"] is False
    assert mismatched["code"] == "stale_element_id"
    assert mismatched["stale_element_id"] is True
    assert mismatched["target"] == "Cancel"

    absent = observer.ground_element(stale, element_id="hwnd:101:e99")
    assert absent["ok"] is False
    assert absent["code"] == "stale_element_id"

    # Existing target-only missing semantics stay not_found.
    missing = observer.ground_element(
        fresh, target="Cancel", window_id="hwnd:101"
    )
    assert missing["ok"] is True
    missing_other = observer.ground_element(fresh, target="Missing Control")
    assert missing_other["ok"] is False
    assert missing_other["code"] == "not_found"


def test_ground_element_never_acts_on_reindexed_wrong_identity():
    observer = _observer()
    fresh, _ = observer.observe_raw(include_ocr=False)
    reindexed = copy.deepcopy(fresh)
    window = reindexed["windows"][0]
    for element in window["elements"]:
        if element["element_id"] == "hwnd:101:e2":
            element["name"] = "Placeholder"
            element["automation_id"] = "placeholder"
        elif element["element_id"] == "hwnd:101:e1":
            element["name"] = "Cancel"
            element["automation_id"] = "cancelButton"
    recovered = observer.ground_element(
        reindexed,
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
    )
    assert recovered["ok"] is True
    assert recovered["element_id"] == "hwnd:101:e1"
    assert recovered["matched_by"] == "exact_target_recovered_from_stale_id"
    assert recovered["recovered_from_element_id"] == "hwnd:101:e2"
    assert recovered["stale_element_id"] is True

    # With no unique exact target there is no guess: stale_element_id only.
    ambiguous = copy.deepcopy(fresh)
    for window_item in ambiguous["windows"]:
        for element in window_item["elements"]:
            if element["element_id"] == "hwnd:101:e2":
                element["name"] = "Placeholder"
                element["automation_id"] = "placeholder"
    ambiguous["windows"][2]["elements"][1]["name"] = "Cancel"
    no_unique = observer.ground_element(
        ambiguous,
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
    )
    assert no_unique["ok"] is False
    assert no_unique["code"] == "stale_element_id"


def test_ground_element_with_retry_recovers_and_is_bounded():
    observer = _observer()
    fresh, _ = observer.observe_raw(include_ocr=False)
    stale = copy.deepcopy(fresh)
    stale["windows"][0]["elements"] = [
        element
        for element in stale["windows"][0]["elements"]
        if element["name"] != "Cancel"
    ]
    calls = {"refresh": 0}

    def refresh_fresh():
        calls["refresh"] += 1
        observer.invalidate_observation_cache()
        return copy.deepcopy(fresh)

    recovered = observer.ground_element_with_retry(
        stale,
        refresh=refresh_fresh,
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
    )
    assert recovered["ok"] is True
    assert recovered["element_id"] == "hwnd:101:e2"
    assert recovered["attempts"] == 2
    assert recovered["retries"] == 1
    assert recovered["max_attempts"] == 3
    assert recovered["retry_policy"] == "bounded_reobserve"
    assert recovered["reobserved"] is True
    assert recovered["retry_reasons"][0]["code"] == "stale_element_id"
    assert recovered["retry_reasons"][0]["attempt"] == 1
    assert calls["refresh"] == 1

    always_calls = {"refresh": 0, "epochs": []}

    def refresh_stale():
        always_calls["refresh"] += 1
        always_calls["epochs"].append(observer.cache_epoch)
        observer.invalidate_observation_cache()
        return copy.deepcopy(stale)

    exhausted = observer.ground_element_with_retry(
        stale,
        refresh=refresh_stale,
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
        max_attempts=3,
    )
    assert exhausted["ok"] is False
    assert exhausted["code"] == "stale_element_id"
    assert exhausted["attempts"] == 3
    assert exhausted["retries"] == 2
    assert len(exhausted["retry_reasons"]) == 2
    assert always_calls["refresh"] == 2
    assert exhausted["cache_epoch"] > always_calls["epochs"][0]

    single_calls = {"refresh": 0}

    def refresh_disabled():
        single_calls["refresh"] += 1
        return copy.deepcopy(fresh)

    single = observer.ground_element_with_retry(
        stale,
        refresh=refresh_disabled,
        element_id="hwnd:101:e2",
        target="Cancel",
        window_id="hwnd:101",
        retry_enabled=False,
    )
    assert single["ok"] is False
    assert single["code"] == "stale_element_id"
    assert single["attempts"] == 1
    assert single["retries"] == 0
    assert single["retry_enabled"] is False
    assert single["retry_reasons"] == []
    assert single_calls["refresh"] == 0
