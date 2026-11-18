from io import StringIO
from threading import current_thread, main_thread

import pytest
from rich.console import Console

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.contracts.results import RunSummary, TrialRecord, MetricWindowRecord, MetricRecord, ComparisonRecord
from perf_benchmark.plugins.exporter.console import ConsoleExporter, parse_settings


def _point(unit, statistics, *, availability="available", reason=None, metadata=None) -> MetricRecord:
    return {
        "unit": unit,
        "formula_version": "test",
        "availability": availability,
        "unavailable_reason": reason,
        "source": "test",
        "statistics": statistics,
        "statistic_metadata": metadata or {},
    }


def test_console_exporter_rejects_settings():
    with pytest.raises(ValueError, match="unknown console exporter setting"):
        parse_settings({"color": True})


class Reader:
    location = "/tmp/results.db"

    def run_record(self, run_id):
        raise AssertionError("unexpected full Run read")

    def measurements(self, run_id, *, scope, scope_id):
        return {}

    def request_page(self, run_id, **kwargs):
        raise AssertionError("unexpected request read")

    def grouped_metrics(self, run_id, trial_id):
        raise AssertionError("unexpected grouped metric read")

    def metric_series(self, run_id, **kwargs):
        raise AssertionError("unexpected time series read")

    def run_ids(self):
        return ("run-console",)

    def iter_turn_records(self, run_id):
        raise AssertionError("console must read aggregate views")

    def iter_attempt_records(self, run_id):
        raise AssertionError("console must read aggregate views")

    def read_updates(self, cursor=None, limit=500):
        raise AssertionError("console must read aggregate views")

    def summary(self, run_id) -> RunSummary:
        return {
            "run_id": run_id,
            "name": "table-test",
            "status": "succeeded",
            "error": None,
            "trial_count": 1,
            "session_count": 10,
            "turn_count": 10,
            "metric_count": 100,
        }

    def trials(self, run_id) -> tuple[TrialRecord, ...]:
        return (
            {
                "trial_id": "trial-1",
                "name": "batch-128-repetition-1",
                "ordinal": 0,
                "status": "succeeded",
                "started_at": None,
                "finished_at": None,
                "error": None,
                "parameters": {"plugin_private": True},
                "metadata": {},
                "session_count": 10,
                "turn_count": 10,
                "load_profile": {
                    "mode": "closed-loop",
                    "target_concurrency": 2,
                    "target_session_rate": None,
                    "target_request_rate": None,
                },
                "resource_limits": {
                    "ready_capacity": 2,
                    "max_active_sessions": 2,
                    "max_concurrency": 2,
                    "max_pending_sessions": 2,
                    "max_pending_requests": 2,
                },
                "comparison": {
                    "group_id": "batch-128",
                    "axis_name": "batch_size",
                    "axis_value": 128,
                    "axis_unit": "requests",
                },
                "repetition": {"index": 1, "expected": 3},
                "scheduling": {},
            },
        )

    def metric_windows(self, run_id, *, scope, scope_id) -> tuple[MetricWindowRecord, ...]:
        return tuple(
            {
                "window": window,
                "start_ns": 0 if window == "overall" else None,
                "end_ns": 1_000_000_000 if window == "overall" else None,
                "duration_s": 1.0 if window == "overall" else None,
                "availability": "available" if window == "overall" else "unavailable",
                "unavailable_reason": None if window == "overall" else "target_not_reached",
            }
            for window in (
                "overall",
                "last30s",
                "drop_first_20pct",
                "steady_occupancy",
                "steady_strip_10pct",
            )
        )

    def metric_points(self, run_id, *, scope, scope_id, window, names=None):
        if scope == "comparison":
            return {
                "workload_rps": _point(
                    "req/s",
                    {"value_median": 3.1},
                    metadata={
                        "value_median": {
                            "availability": "available",
                            "valid_sample_count": 3,
                            "expected_sample_count": 3,
                        }
                    },
                ),
                "ttft": _point("s", {"p50_median": 0.1}),
                "tpot": _point("ms", {"p50_median": 5.0}),
                "workload_completion": _point("tok/s", {"value_median": 40.0}),
            }
        if window != "overall":
            return {
                "ttft": _point("s", {}, availability="unavailable", reason="target_not_reached")
            }
        points = {
            "succeeded": _point("requests", {"value": 10.0}),
            "workload_rps": _point("req/s", {"value": 3.25}),
            "workload_completion": _point("tok/s", {"value": 42.0}),
            "ttft": _point(
                "s",
                {"n": 10.0, "eligible_n": 10.0, "am": 0.11, "p50": 0.1, "p95": 0.15},
            ),
            "tpot": _point("ms", {"p50": 5.0}),
            "target_concurrency": _point("requests", {"value": 2.0}),
        }
        return points if names is None else {name: points[name] for name in names if name in points}

    def sweep_records(self, run_id):
        return ()

    def comparison_points(self, run_id) -> tuple[ComparisonRecord, ...]:
        return (
            {
                "group_id": "batch-128",
                "axis_name": "batch_size",
                "axis_value": 128,
                "axis_unit": "requests",
            },
        )


async def test_console_renders_trial_window_and_sweep_tables(stage_context) -> None:
    output = StringIO()
    console = Console(file=output, width=180, force_terminal=False, color_system=None)
    run = Run(id="run-console", name="console")

    result = await ConsoleExporter({}, console=console).export(
        run.id,
        Reader(),
        stage_context("exporter", run=run),
    )

    text = output.getvalue()
    assert "Full vs steady" in text
    assert "prefer at least 10 started requests" in text
    assert "Benchmark Summary" in text
    assert "Trial Comparison" in text
    assert "Load Overview" in text
    assert "Latency & Throughput Statistics" in text
    assert "Request, Session, Cache & Concurrency" in text
    assert "Window Availability" in text
    assert "Comparison Robust Summary" in text
    assert "Arrival rps" in text
    assert "Completed rps median" in text
    assert "n/a (no_arrival_target)" in text
    assert "constant@x" in text
    assert "Batch size" in text
    assert "128 requests" in text
    assert "TTFT" in text
    assert "0.100" in text
    assert "target_not_reached" in text
    assert "/tmp/results.db" in text
    assert "Request goodput" not in text
    assert result.outputs[0].location == "stdout"


async def test_console_renders_cache_warmup_counts_and_scope(stage_context):
    class WarmupReader(Reader):
        def trials(self, run_id):
            trial, = super().trials(run_id)
            trial["metadata"] = {"preparation": {"cache_warmup": {
                "source": "first_turns", "status": "completed", "target_scope": "initial_cycle_0",
                "selected_sessions": 3, "planned_requests": 3, "attempted_requests": 3,
                "succeeded_requests": 3, "backend_verification": "unverified",
            }}}
            return (trial,)

    output = StringIO()
    console = Console(file=output, width=180, force_terminal=False, color_system=None)
    await ConsoleExporter({}, console=console).export("run-console", WarmupReader(), stage_context("exporter"))
    assert "缓存预热" in output.getvalue()
    assert "first_turns" in output.getvalue() and "completed" in output.getvalue()
    assert "initial_cycle_0" in output.getvalue() and "后端未验证" in output.getvalue()
    assert "成功 3 / 尝试 3 / 计划 3" in output.getvalue()


async def test_console_prints_goodput_only_when_recorded(stage_context) -> None:
    class GoodputReader(Reader):
        def metric_points(self, run_id, *, scope, scope_id, window, names=None):
            points = super().metric_points(run_id, scope=scope, scope_id=scope_id, window=window, names=None)
            if scope == "trial" and window == "overall":
                points = {
                    **points,
                    "request_goodput": _point("req/s", {"value": 0.25}),
                    "output_token_goodput": _point("tok/s", {"value": 1.5}),
                    "slo_attainment": _point("ratio", {"value": 0.25}),
                    "slo_conforming": _point("requests", {"value": 1}),
                    "slo_determined": _point("requests", {"value": 4}),
                    "slo_attainment_ttft": _point("ratio", {"value": 0.5}),
                    "slo_conforming_ttft": _point("requests", {"value": 2}),
                    "slo_determined_ttft": _point("requests", {"value": 4}),
                    "slo_attainment_tpot": _point("ratio", {"value": 0.25}),
                    "slo_attainment_e2el": _point("ratio", {"value": 0.5}),
                    "goodput_slo_ttft_ms": _point("ms", {"value": 2000}),
                    "goodput_slo_tpot_ms": _point("ms", {"value": 75}),
                    "goodput_slo_e2el_ms": _point("ms", {"value": 20000}),
                }
            return points if names is None else {name: points[name] for name in names if name in points}

    output = StringIO()
    await ConsoleExporter({}, console=Console(file=output, width=180, force_terminal=False)).export(
        "run-console",
        GoodputReader(),
        stage_context("exporter"),
    )
    text = output.getvalue()
    assert "Goodput" in text
    assert "ttft:2000 tpot:75 e2el:20000" in text
    assert "0.25" in text
    assert "25.00%" in text
    assert "50.00%" in text
    goodput = text.split("Goodput", 1)[1].split("Load Overview", 1)[0]
    assert "Output token goodput" in goodput
    assert "1.50" in goodput
    assert "Combined conforming" in goodput
    assert "TTFT conforming" in goodput
    assert "TTFT determined" in goodput
    assert "Request goodput" not in text.split("Load Overview", 1)[-1].split("Latency", 1)[0]


async def test_console_reads_and_renders_plugin_metrics_off_event_loop(stage_context) -> None:
    threads = []

    class PluginReader(Reader):
        def summary(self, run_id) -> RunSummary:
            threads.append(current_thread())
            return super().summary(run_id)

        def metric_windows(self, run_id, *, scope, scope_id) -> tuple[MetricWindowRecord, ...]:
            return (
                {
                    "window": "custom_window", "start_ns": 0, "end_ns": 1_000_000_000,
                    "duration_s": 1.0,
                    "availability": "available",
                    "unavailable_reason": None,
                },
            )

        def metric_points(self, run_id, *, scope, scope_id, window, names=None):
            return {"custom_score": _point("points", {"value": 123.0})}

        def comparison_points(self, run_id) -> tuple[ComparisonRecord, ...]:
            return ()

    output = StringIO()
    await ConsoleExporter({}, console=Console(file=output, width=180)).export(
        "run",
        PluginReader(),
        stage_context("exporter"),
    )
    assert threads and all(thread is not main_thread() for thread in threads)
    assert "Custom score" in output.getvalue()
    assert "custom_window" in output.getvalue()
    assert "123" in output.getvalue()


async def test_console_preserves_aisbench_display_precision_and_unavailable_stage(stage_context):
    class ParityReader(Reader):
        def metric_windows(self, run_id, *, scope, scope_id):
            return (*super().metric_windows(run_id, scope=scope, scope_id=scope_id),
                    {"window": "aisbench_total", "availability": "available", "unavailable_reason": None,
                     "start_ns": 1, "end_ns": 10, "duration_s": 9e-9},
                    {"window": "aisbench_stable", "availability": "unavailable",
                     "unavailable_reason": "stable_stage_not_found",
                     "start_ns": None, "end_ns": None, "duration_s": None})

        def metric_points(self, run_id, *, scope, scope_id, window, names=None):
            if window == "aisbench_total":
                return {"Concurrency": _point("requests", {"value": 1.2345}),
                        "InputTokens": _point("tokens", {"P75": 7.75, "N": 4})}
            if window == "aisbench_stable":
                return {}
            return super().metric_points(run_id, scope=scope, scope_id=scope_id, window=window, names=names)

    output = StringIO()
    await ConsoleExporter({}, console=Console(file=output, width=180)).export(
        "run", ParityReader(), stage_context("exporter"),
    )
    text = output.getvalue()
    for expected in ("AISBench", "InputTokens", "1.2345", "7.75", "stable_stage_not_found"):
        assert expected in text


def _capacity_trial(trial_id, rate, completed):
    return {
        "trial_id": trial_id,
        "name": trial_id,
        "ordinal": 0,
        "status": "succeeded",
        "started_at": None,
        "finished_at": None,
        "error": None,
        "parameters": {},
        "metadata": {},
        "session_count": 1,
        "turn_count": 1,
        "load_profile": {
            "mode": "open-loop",
            "target_concurrency": None,
            "target_session_rate": None,
            "target_request_rate": rate,
            "arrival_distribution": "constant",
        },
        "resource_limits": {},
        "comparison": {
            "group_id": f"rate-{rate}",
            "axis_name": "request_rate",
            "axis_value": rate,
            "axis_unit": "req/s",
        },
        "repetition": {"index": 1, "expected": 1},
        "scheduling": {},
    }


async def test_console_prints_peak_and_compliance_on_separate_rows(stage_context) -> None:
    from perf_benchmark.pipeline.contracts.sweep import SweepRecord, TrialValidity

    def measured(sequence, status, value, trial_id, lower, upper=None):
        return SweepRecord(
            "run-console", sequence, "request_rate", "probe", status, value=value,
            trial_ids=(trial_id,), lower=lower, upper=upper,
            validity=(TrialValidity(trial_id, "succeeded", "pass"),),
        )

    class CapacityReader(Reader):
        def trials(self, run_id):
            return (
                _capacity_trial("compliance", 3.5, 3.2),
                _capacity_trial("peak", 16, 13),
            )

        def sweep_records(self, run_id):
            return (
                measured(1, "pass", 3.5, "compliance", 3.5),
                measured(2, "fail", 16, "peak", 3.5, 16),
                SweepRecord(
                    "run-console", 3, "request_rate", "finished", "boundary_confirmed",
                    lower=3.5, upper=16, reason="boundary_confirmed",
                ),
            )

        def comparison_points(self, run_id):
            return tuple(trial["comparison"] for trial in self.trials(run_id))

        def metric_points(self, run_id, *, scope, scope_id, window, names=None):
            completed = {"compliance": 3.2, "rate-3.5": 3.2, "peak": 13.0, "rate-16": 13.0}
            value = completed.get(scope_id)
            if value is None or window != "overall":
                return {}
            statistic = "value_median" if scope == "comparison" else "value"
            return {"workload_rps": _point(
                "req/s",
                {statistic: value},
                metadata={statistic: {
                    "availability": "available",
                    "valid_sample_count": 1,
                    "expected_sample_count": 1,
                }},
            )}

    output = StringIO()
    await ConsoleExporter({}, console=Console(file=output, width=200, force_terminal=False)).export(
        "run-console", CapacityReader(), stage_context("exporter"),
    )
    text = output.getvalue()
    assert "Peak throughput vs SLO compliance" in text
    assert "Peak throughput" in text
    assert "SLO compliance" in text
    assert "constant@3.5" in text
    assert "constant@16" in text
    assert "3.2 req/s" in text
    assert "13 req/s" in text
    assert "Completed rps median" in text
    rows = [line for line in text.splitlines() if "constant@" in line]
    assert any("constant@3.5" in line and "3.2 req/s" in line and "13 req/s" not in line for line in rows)
    assert any("constant@16" in line and "13 req/s" in line and "constant@3.5" not in line for line in rows)
