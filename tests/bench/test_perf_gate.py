"""Tests for the OJ-P12-M01 performance baseline and P95 regression gate."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from openjarvis.bench import perf_gate as pg
from openjarvis.cli.bench_cmd import perf


@pytest.fixture(autouse=True)
def _fast_ollama_ps(monkeypatch, request):
    """Keep tests fast: stub /api/ps except in the dedicated probe test."""
    if request.node.cls is TestProbeOllamaPs:
        return

    def fake_ps(base_url, *, timeout=3.0):
        return {
            "reachable": False,
            "url": base_url.rstrip("/") + "/api/ps",
            "error": "ConnectionError: stubbed in tests",
            "models": [],
            "loaded_count": 0,
            "all_cpu_only": None,
            "size_vram": None,
        }

    monkeypatch.setattr(pg, "probe_ollama_ps", fake_ps)


def _good_results(p95_ms: float = 100.0) -> dict[str, dict]:
    return {
        name: {
            "scenario": name,
            "samples": 5,
            "errors": 0,
            "p95_ms": p95_ms,
            "error_samples": [],
        }
        for name in pg.SCENARIOS
    }


class TestMeasureCallable:
    def test_collects_samples_warmup_and_tokens(self):
        calls = {"n": 0}

        def fn():
            calls["n"] += 1
            return {"prompt_tokens": 7, "completion_tokens": 3}

        measured = pg.measure_callable(fn, samples=3, warmup=1)
        assert calls["n"] == 4
        assert len(measured["latencies_ms"]) == 3
        assert len(measured["warmup_ms"]) == 1
        assert measured["errors"] == []
        assert measured["warmup_errors"] == []
        assert measured["prompt_tokens"] == 7
        assert measured["completion_tokens"] == 3
        assert all(value >= 0 for value in measured["latencies_ms"])

    def test_records_errors_instead_of_hiding_them(self):
        def fn():
            raise RuntimeError("boom")

        measured = pg.measure_callable(fn, samples=2, warmup=1)
        assert measured["latencies_ms"] == []
        assert measured["warmup_ms"] == []
        assert len(measured["errors"]) == 2
        assert len(measured["warmup_errors"]) == 1
        assert "boom" in measured["errors"][0]


class TestEvaluateGate:
    def test_passes_when_all_scenarios_are_within_budget(self):
        result = pg.evaluate_gate(_good_results(100.0), pg.DEFAULT_THRESHOLDS_MS)
        assert result["status"] == "PASS"
        assert result["failures"] == []

    def test_fails_on_p95_over_budget(self):
        results = _good_results(100.0)
        results["direct"]["p95_ms"] = 50000.0
        result = pg.evaluate_gate(results, pg.DEFAULT_THRESHOLDS_MS)
        assert result["status"] == "FAIL"
        reasons = {(item["scenario"], item["reason"]) for item in result["failures"]}
        assert ("direct", "p95_over_budget") in reasons

    def test_fails_on_errors_no_samples_and_missing(self):
        results = _good_results(100.0)
        results["vision"]["samples"] = 0
        results["vision"]["p95_ms"] = None
        results["browser"]["errors"] = 1
        del results["sse"]
        result = pg.evaluate_gate(results, pg.DEFAULT_THRESHOLDS_MS)
        assert result["status"] == "FAIL"
        by_scenario = {item["scenario"]: item["reason"] for item in result["failures"]}
        assert by_scenario["vision"] == "errors_or_no_samples"
        assert by_scenario["browser"] == "errors_or_no_samples"
        assert by_scenario["sse"] == "missing_scenario"


class TestRunBenchmarkSimulated:
    def test_schema_and_pass(self):
        result = pg.run_benchmark(
            mode="simulated",
            samples=2,
            warmup=1,
            ollama_base="http://127.0.0.1:9",
        )
        assert result["schema_version"] == pg.SCHEMA_VERSION
        assert result["mission"] == "OJ-P12-M01"
        assert result["mode"] == "simulated"
        assert result["scenarios_order"] == list(pg.SCENARIOS)
        assert set(result["scenarios"]) == set(pg.SCENARIOS)
        for name, item in result["scenarios"].items():
            assert item["scenario"] == name
            assert item["simulated"] is True
            assert item["samples"] == 2
            assert item["errors"] == 0
            assert item["p50_ms"] is not None
            assert item["p95_ms"] is not None
            assert item["budget_ms"] == pg.DEFAULT_THRESHOLDS_MS[name]
            assert item["baseline_m6_ms"] == pg.M6_BASELINE_MS[name]
            assert item["conditions"]["simulated"] is True
        conditions = result["conditions"]
        assert conditions["model"] == "qwen3.5:4b"
        assert "ram" in conditions and "config" in conditions and "git" in conditions
        assert conditions["ollama_ps_before"]["reachable"] is False
        assert result["gate"]["status"] == "PASS"

    def test_custom_runner_budget_failure(self):
        specs = {
            "direct": {
                "fn": lambda: {"prompt_tokens": 1, "completion_tokens": 1},
                "conditions": {"test": True},
                "close": None,
                "simulated": True,
            }
        }
        result = pg.run_benchmark(
            mode="simulated",
            scenarios=["direct"],
            samples=1,
            warmup=0,
            ollama_base="http://127.0.0.1:9",
            thresholds={"direct": 0.000001},
            runner_specs=specs,
        )
        # Subset runs evaluate only the requested scenario and are marked partial.
        assert result["gate"]["status"] == "FAIL"
        assert result["gate"]["partial"] is True
        reasons = {(f["scenario"], f["reason"]) for f in result["gate"]["failures"]}
        assert ("direct", "p95_over_budget") in reasons
        assert not any(reason == "missing_scenario" for _, reason in reasons)

    def test_vram_offload_fails_gate(self, monkeypatch):
        calls = {"n": 0}

        def fake_ps(base_url, *, timeout=3.0):
            calls["n"] += 1
            if calls["n"] == 1:
                return {
                    "reachable": True,
                    "models": [],
                    "loaded_count": 0,
                    "all_cpu_only": None,
                    "size_vram": 0,
                }
            return {
                "reachable": True,
                "models": [{"name": "qwen3.5:4b", "size_vram": 2048, "size": 4096}],
                "loaded_count": 1,
                "all_cpu_only": False,
                "size_vram": 2048,
            }

        monkeypatch.setattr(pg, "probe_ollama_ps", fake_ps)
        result = pg.run_benchmark(
            mode="simulated", samples=1, warmup=0, ollama_base="http://127.0.0.1:9"
        )
        assert result["gate"]["status"] == "FAIL"
        reasons = {f["reason"] for f in result["gate"]["failures"]}
        assert "vram_offload_detected" in reasons

    def test_invalid_arguments_raise(self):
        with pytest.raises(ValueError):
            pg.run_benchmark(mode="bogus")
        with pytest.raises(ValueError):
            pg.run_benchmark(mode="simulated", scenarios=["nope"])
        with pytest.raises(ValueError):
            pg.run_benchmark(mode="simulated", samples=0)


class TestThresholds:
    def test_loads_mapping_and_wrapped_object(self, tmp_path):
        plain = tmp_path / "plain.json"
        plain.write_text(json.dumps({"direct": 1234, "sse": 5678}), encoding="utf-8")
        assert pg.load_thresholds(plain) == {"direct": 1234.0, "sse": 5678.0}

        wrapped = tmp_path / "wrapped.json"
        wrapped.write_text(
            json.dumps({"thresholds": {"vision": 9000}, "unknown": 1}),
            encoding="utf-8",
        )
        assert pg.load_thresholds(wrapped) == {"vision": 9000.0}

    @pytest.mark.parametrize(
        "payload", [{"direct": "fast"}, {"direct": 0}, {"sse": -5}]
    )
    def test_invalid_values_raise(self, tmp_path, payload):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(ValueError):
            pg.load_thresholds(path)


class TestArtifacts:
    def test_write_json_and_markdown(self, tmp_path):
        result = pg.run_benchmark(
            mode="simulated",
            scenarios=["direct", "vision"],
            samples=1,
            warmup=0,
            ollama_base="http://127.0.0.1:9",
        )
        json_path = tmp_path / "out" / "perf.json"
        md_path = tmp_path / "out" / "perf.md"
        written = pg.write_artifacts(result, json_path=json_path, markdown_path=md_path)
        assert written == {"json": str(json_path), "markdown": str(md_path)}
        loaded = json.loads(json_path.read_text(encoding="utf-8"))
        assert loaded["mission"] == "OJ-P12-M01"
        markdown = md_path.read_text(encoding="utf-8")
        assert "OJ-P12-M01" in markdown
        assert "P50" in markdown and "P95" in markdown
        assert "`direct`" in markdown and "`vision`" in markdown
        assert "simulated" in markdown
        assert "Gate result" in markdown


class TestLiveRunnerFactories:
    def test_planner_tool_runner_executes_plan_and_calculator(self):
        run, conditions, close = pg._make_planner_tool_runner()
        payload = run()
        assert payload == {"prompt_tokens": None, "completion_tokens": None}
        assert conditions["model_invoked"] is False
        if callable(close):
            close()


class TestProbeOllamaPs:
    def test_unreachable_is_reported_honestly(self):
        snapshot = pg.probe_ollama_ps("http://127.0.0.1:9", timeout=0.5)
        assert snapshot["reachable"] is False
        assert snapshot["models"] == []
        assert snapshot["all_cpu_only"] is None
        assert snapshot["error"]


class TestCliPerf:
    def test_simulated_json_exit_zero(self, tmp_path):
        runner = CliRunner()
        out = tmp_path / "perf.json"
        md = tmp_path / "perf.md"
        result = runner.invoke(
            perf,
            [
                "--mode",
                "simulated",
                "--samples",
                "2",
                "--warmup",
                "0",
                "--scenarios",
                "direct,vision",
                "--ollama-base",
                "http://127.0.0.1:9",
                "--output",
                str(out),
                "--markdown",
                str(md),
                "--json",
            ],
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["mode"] == "simulated"
        assert list(payload["scenarios"]) == ["direct", "vision"]
        assert payload["gate"]["status"] == "PASS"
        assert out.exists() and md.exists()

    def test_threshold_failure_exits_nonzero(self, tmp_path):
        thresholds = tmp_path / "thresholds.json"
        thresholds.write_text(json.dumps({"direct": 0.000001}), encoding="utf-8")
        runner = CliRunner()
        result = runner.invoke(
            perf,
            [
                "--mode",
                "simulated",
                "--samples",
                "1",
                "--warmup",
                "0",
                "--scenarios",
                "direct",
                "--ollama-base",
                "http://127.0.0.1:9",
                "--thresholds",
                str(thresholds),
                "--json",
            ],
        )
        assert result.exit_code == 1, result.output
        payload = json.loads(result.output)
        assert payload["gate"]["status"] == "FAIL"
        assert any(
            failure["scenario"] == "direct"
            and failure["reason"] == "p95_over_budget"
            for failure in payload["gate"]["failures"]
        )

    def test_table_output_without_json(self):
        runner = CliRunner()
        result = runner.invoke(
            perf,
            [
                "--mode",
                "simulated",
                "--samples",
                "1",
                "--warmup",
                "0",
                "--scenarios",
                "direct",
                "--ollama-base",
                "http://127.0.0.1:9",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "Performance Gate" in result.output
        assert "direct" in result.output
