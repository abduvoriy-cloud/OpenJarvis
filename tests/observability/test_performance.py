"""Bounded performance telemetry summary tests."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from openjarvis.observability.performance import build_performance_summary


class _FakeRegistry:
    def __init__(self, models):
        self._models = models

    def snapshot(self):
        return {"cooldown_seconds": 120.0, "models": list(self._models)}


def _make_telemetry_db(path: Path, rows: list[dict]) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            model_id TEXT NOT NULL DEFAULT 'm',
            latency_seconds REAL NOT NULL DEFAULT 0.0,
            ttft REAL NOT NULL DEFAULT 0.0,
            is_warmup INTEGER NOT NULL DEFAULT 0,
            is_streaming INTEGER NOT NULL DEFAULT 0,
            gpu_utilization_pct REAL NOT NULL DEFAULT 0.0,
            gpu_memory_used_gb REAL NOT NULL DEFAULT 0.0,
            gpu_temperature_c REAL NOT NULL DEFAULT 0.0,
            metadata TEXT NOT NULL DEFAULT '{}'
        );
        """
    )
    for row in rows:
        conn.execute(
            """
            INSERT INTO telemetry (
                timestamp, model_id, latency_seconds, ttft, is_warmup,
                is_streaming, gpu_utilization_pct, gpu_memory_used_gb,
                gpu_temperature_c, metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row.get("timestamp", 1000.0),
                row.get("model_id", "m"),
                row.get("latency_seconds", 0.0),
                row.get("ttft", 0.0),
                row.get("is_warmup", 0),
                row.get("is_streaming", 0),
                row.get("gpu_utilization_pct", 0.0),
                row.get("gpu_memory_used_gb", 0.0),
                row.get("gpu_temperature_c", 0.0),
                json.dumps(row.get("metadata", {})),
            ),
        )
    conn.commit()
    conn.close()


def test_missing_telemetry_is_reported_unknown_without_creating_file(tmp_path):
    db = tmp_path / "telemetry.db"
    summary = build_performance_summary(db)
    assert summary.source_status == "not_present"
    assert summary.samples == 0
    assert summary.request_latency_ms is None
    assert summary.model_availability == "unknown"
    assert summary.resource_pressure["status"] == "unknown"
    assert not db.exists()


def test_performance_metrics_from_existing_schema_and_optional_metadata(tmp_path):
    db = tmp_path / "telemetry.db"
    now = 2000.0
    rows = [
        {
            "timestamp": now - 1,
            "latency_seconds": 1.0,
            "ttft": 0.2,
            "is_streaming": 1,
            "gpu_utilization_pct": 95.0,
            "gpu_memory_used_gb": 4.0,
            "gpu_temperature_c": 70.0,
            "metadata": {
                "execution_duration_seconds": 0.5,
                "verification_duration_ms": 250,
                "recovery_duration_ms": 100,
                "queue_wait_seconds": 0.05,
                "api_key": "sk-should-never-appear",
            },
        },
        {
            "timestamp": now - 2,
            "latency_seconds": 2.0,
            "ttft": 0.4,
            "is_streaming": 0,
            "gpu_utilization_pct": 50.0,
            "gpu_temperature_c": 60.0,
            "metadata": {
                "execution_ms": 1500,
                "verification_ms": 750,
                "recovery_ms": 300,
                "queue_wait_ms": 150,
            },
        },
        {
            "timestamp": now - 3,
            "latency_seconds": 99.0,
            "is_warmup": 1,
        },
        {
            "timestamp": now - 10_000,
            "latency_seconds": 50.0,
        },
    ]
    _make_telemetry_db(db, rows)

    summary = build_performance_summary(
        db,
        sample_limit=200,
        window_seconds=3600,
        model_health_registry=_FakeRegistry(
            [
                {
                    "model": "a",
                    "engine": "ollama",
                    "available": True,
                    "successes": 2,
                    "failures": 0,
                },
                {
                    "model": "b",
                    "engine": "ollama",
                    "available": False,
                    "successes": 0,
                    "failures": 1,
                },
            ]
        ),
        now=now,
    )
    assert summary.source_status == "ok"
    assert summary.samples == 2
    assert summary.streaming_samples == 1
    latency = summary.request_latency_ms
    assert latency is not None
    assert latency["samples"] == 2
    assert latency["avg"] == 1500.0
    assert latency["max"] == 2000.0
    assert summary.time_to_first_response_ms["avg"] == 300.0
    assert summary.execution_duration_ms["samples"] == 2
    assert summary.execution_duration_ms["avg"] == 1000.0
    assert summary.verification_duration_ms["avg"] == 500.0
    assert summary.recovery_duration_ms["avg"] == 200.0
    assert summary.queue_wait_ms["avg"] == 100.0
    assert summary.model_availability == "degraded"
    assert summary.resource_pressure["status"] == "high"
    assert summary.resource_pressure["gpu_utilization_pct"] == 95.0

    payload = json.dumps(summary.to_dict(), allow_nan=False)
    assert "sk-should-never-appear" not in payload
    assert summary.to_dict()["request_latency_ms"]["samples"] == 2


def test_performance_summary_excludes_warmup_and_caps_sample_limit(tmp_path):
    db = tmp_path / "telemetry.db"
    rows = [
        {"timestamp": 1000.0 - index, "latency_seconds": 1.0, "ttft": 0.1}
        for index in range(60)
    ]
    # Warmup row is older than the bounded top-10 window.
    rows.append({"timestamp": 100.0, "latency_seconds": 300.0, "is_warmup": 1})
    _make_telemetry_db(db, rows)
    summary = build_performance_summary(db, sample_limit=10, now=1000.0)
    assert summary.samples == 10
    assert summary.request_latency_ms["samples"] == 10
    assert summary.request_latency_ms["max"] == 1000.0
    # With enough room, the warmup sample is still excluded.
    full = build_performance_summary(db, sample_limit=200, now=1000.0)
    assert full.samples == 60
    assert full.request_latency_ms["max"] == 1000.0


def test_resource_probe_overrides_and_errors_are_unknown(tmp_path):
    summary = build_performance_summary(
        tmp_path / "missing.db",
        resource_probe=lambda: {"status": "moderate", "detail": "custom probe"},
    )
    assert summary.resource_pressure["status"] == "moderate"

    def broken():
        raise RuntimeError("gpu probe failed with secret=abc")

    summary = build_performance_summary(tmp_path / "missing.db", resource_probe=broken)
    assert summary.resource_pressure["status"] == "unknown"
    assert "abc" not in json.dumps(summary.to_dict())


def test_performance_read_is_time_bounded(tmp_path):
    db = tmp_path / "telemetry.db"
    now = time.time()
    rows = [
        {"timestamp": now - index, "latency_seconds": 0.5, "ttft": 0.1}
        for index in range(300)
    ]
    _make_telemetry_db(db, rows)
    start = time.perf_counter()
    for _ in range(10):
        summary = build_performance_summary(db, sample_limit=50, now=now)
        assert summary.samples <= 50
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0
