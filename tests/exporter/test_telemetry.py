import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from threading import current_thread, main_thread

import pytest

from perf_benchmark.app.config import load_config
from perf_benchmark.plugins import create_registry
from perf_benchmark.plugins.exporter.telemetry import (
    TelemetryExporter,
    TelemetrySettings,
    parse_settings,
)
from perf_benchmark.plugins.exporter.telemetry.export import MOUNT, WINDOW

ROOT = Path(__file__).resolve().parents[2]
SECRET = "PRIVATE_BODY"


def _statistic(unit, availability, reason, source, valid, expected, missing):
    return {
        "unit": unit,
        "availability": availability,
        "unavailable_reason": reason,
        "source": source,
        "valid_sample_count": valid,
        "expected_sample_count": expected,
        "missing_sample_count": missing,
    }


class SummaryReader:
    location = "/tmp/results.db"

    def summary(self, run_id):
        assert current_thread() is not main_thread()
        return {
            "run_id": run_id,
            "name": "telemetry-demo",
            "status": "succeeded",
            "error": SECRET,
            "trial_count": 2,
            "session_count": 3,
            "turn_count": 4,
            "metric_count": 9,
        }

    def trials(self, run_id):
        return (
            {
                "trial_id": "trial-1",
                "name": "closed-loop",
                "ordinal": 0,
                "status": "succeeded",
                "error": SECRET,
                "parameters": {"api_key": SECRET},
                "metadata": {"prompt": SECRET},
                "comparison": {
                    "group_id": "concurrency-1",
                    "axis_name": "max_concurrency",
                    "axis_value": 1,
                    "axis_unit": "requests",
                    "secret": SECRET,
                },
            },
            {
                "trial_id": "trial-2",
                "name": "baseline",
                "ordinal": 1,
                "status": "failed",
                "error": SECRET,
                "parameters": {},
                "metadata": {},
                "comparison": None,
            },
        )

    def metric_points(self, run_id, *, scope, scope_id, window, names=None):
        assert current_thread() is not main_thread()
        assert scope == "trial" and window == WINDOW and names is None
        if scope_id == "trial-1":
            return {
                "ttft": {
                    "unit": "s",
                    "formula_version": "standard-window-v8",
                    "availability": "unavailable",
                    "unavailable_reason": "non_streaming_response",
                    "source": None,
                    "statistics": {"p50": None},
                    "statistic_metadata": {
                        "p50": _statistic("s", "unavailable", "non_streaming_response", None, 0, 2, 2),
                    },
                },
                "workload_rps": {
                    "unit": "req/s",
                    "formula_version": "standard-window-v8",
                    "availability": "available",
                    "unavailable_reason": None,
                    "source": "client",
                    "statistics": {"value": 1.5},
                    "statistic_metadata": {
                        "value": _statistic("req/s", "available", None, "client", 2, 2, 0),
                    },
                },
            }
        assert scope_id == "trial-2"
        return {}

    def request_page(self, *args, **kwargs):
        raise AssertionError("telemetry export must not read requests")

    def iter_turn_records(self, *args, **kwargs):
        raise AssertionError("telemetry export must not read turns")

    def iter_attempt_records(self, *args, **kwargs):
        raise AssertionError("telemetry export must not read attempts")

    def read_updates(self, *args, **kwargs):
        raise AssertionError("telemetry export must not scan request changes")

    def measurements(self, *args, **kwargs):
        raise AssertionError("telemetry export must not read measurements")


def test_parse_rejects_unknown_fields():
    with pytest.raises(ValueError, match="unknown telemetry exporter settings: endpoint"):
        parse_settings({"output": "out.json", "endpoint": "http://127.0.0.1:9"})


@pytest.mark.parametrize("output", ["", "  ", 1, None])
def test_parse_rejects_blank_output(output):
    with pytest.raises(ValueError, match="nonempty path"):
        parse_settings({"output": output})


def test_registry_passes_frozen_settings():
    binding = create_registry().bind("exporter", "telemetry", {})
    assert isinstance(binding.settings, TelemetrySettings)
    assert binding.settings.output == "telemetry.json"
    assert isinstance(binding.plugin, TelemetryExporter)
    with pytest.raises(FrozenInstanceError):
        binding.settings.output = "other.json"
    with pytest.raises(TypeError, match="parsed settings"):
        TelemetryExporter({"output": "other.json"})


async def test_export_mounts_overall_metrics_without_request_facts(tmp_path, stage_context):
    result = await TelemetryExporter(parse_settings({"output": "snap.json"})).export(
        "run-1", SummaryReader(), stage_context("exporter")
    )
    path = tmp_path / "snap.json"
    assert result.outputs[0].kind == "telemetry"
    assert result.outputs[0].format == "json"
    assert result.outputs[0].location == str(path)
    document = json.loads(path.read_text())
    assert document == {
        "mount": MOUNT,
        "run": {
            "run_id": "run-1",
            "name": "telemetry-demo",
            "status": "succeeded",
            "trial_count": 2,
            "session_count": 3,
            "turn_count": 4,
        },
        "trials": [
            {
                "trial_id": "trial-1",
                "name": "closed-loop",
                "ordinal": 0,
                "status": "succeeded",
                "comparison": {
                    "group_id": "concurrency-1",
                    "axis_name": "max_concurrency",
                    "axis_value": 1,
                    "axis_unit": "requests",
                },
                "window": WINDOW,
                "metrics": {
                    "ttft": {
                        "unit": "s",
                        "formula_version": "standard-window-v8",
                        "availability": "unavailable",
                        "unavailable_reason": "non_streaming_response",
                        "source": None,
                        "statistics": {"p50": None},
                        "statistic_metadata": {
                            "p50": _statistic(
                                "s", "unavailable", "non_streaming_response", None, 0, 2, 2
                            ),
                        },
                    },
                    "workload_rps": {
                        "unit": "req/s",
                        "formula_version": "standard-window-v8",
                        "availability": "available",
                        "unavailable_reason": None,
                        "source": "client",
                        "statistics": {"value": 1.5},
                        "statistic_metadata": {
                            "value": _statistic("req/s", "available", None, "client", 2, 2, 0),
                        },
                    },
                },
            },
            {
                "trial_id": "trial-2",
                "name": "baseline",
                "ordinal": 1,
                "status": "failed",
                "comparison": None,
                "window": WINDOW,
                "metrics": {},
            },
        ],
    }
    assert SECRET not in path.read_text()
    assert not list(path.parent.glob(".telemetry-*"))


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm"])
async def test_export_preserves_database_and_sidecars(tmp_path, stage_context, suffix):
    database = tmp_path / "results.db"
    target = tmp_path / ("results.db" + suffix)
    target.write_bytes(b"existing-result-file")
    reader = SummaryReader()
    reader.location = str(database)
    exporter = TelemetryExporter(parse_settings({"output": str(target)}))
    with pytest.raises(ValueError, match="must not replace"):
        await exporter.export("run-1", reader, stage_context("exporter"))
    assert target.read_bytes() == b"existing-result-file"


async def test_reader_failure_keeps_existing_snapshot(tmp_path, stage_context):
    class Broken(SummaryReader):
        def metric_points(self, *args, **kwargs):
            raise RuntimeError("summary unavailable")

    target = tmp_path / "snap.json"
    target.write_text("keep\n")
    exporter = TelemetryExporter(parse_settings({"output": "snap.json"}))
    with pytest.raises(RuntimeError, match="summary unavailable"):
        await exporter.export("run-1", Broken(), stage_context("exporter"))
    assert target.read_text() == "keep\n"
    assert not list(tmp_path.glob(".telemetry-*"))


def test_example_wires_telemetry_after_console():
    config, _base = load_config(ROOT / "examples/telemetry/export.yaml")
    bindings = create_registry().bind_pipeline(config["pipeline"])
    names = tuple(binding.name for binding in bindings["exporter"].bindings)
    assert names == ("console", "telemetry")
    telemetry = bindings["exporter"].bindings[1]
    assert isinstance(telemetry.settings, TelemetrySettings)
    assert telemetry.settings.output == "results/telemetry-export.json"
    assert config["pipeline"]["saver"]["settings"]["path"] == "results/telemetry-export.sqlite"
