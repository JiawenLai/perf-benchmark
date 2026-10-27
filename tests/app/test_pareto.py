"""Pareto uses persisted trial metrics and survives one failed sweep.values point."""

from pathlib import Path

from perf_benchmark.app.config import load_config
from perf_benchmark.app.evidence import apply_gpu_count
from perf_benchmark.app.pareto import Y_METRIC, pareto_chart
from perf_benchmark.plugins import create_registry
from perf_benchmark.pipeline.contracts.sweep import SweepRecord, TrialValidity
from perf_benchmark.plugins.exporter.html import HtmlExporter, parse_settings
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION


def _metric(statistic, value):
    return {
        "unit": "tok/s",
        "formula_version": FORMULA_VERSION,
        "availability": "available",
        "unavailable_reason": None,
        "source": "test",
        "statistics": {statistic: value, "value": 999.0} if statistic != "value" else {statistic: value},
        "statistic_metadata": {statistic: {"availability": "available"}},
    }


def _point_metrics(per_user, total, per_gpu=None):
    metrics = {
        "decode_throughput": _metric("am", per_user),
        Y_METRIC: _metric("value", total),
        "effective_decode_throughput": _metric("value", 999.0),
    }
    if per_gpu is not None:
        metrics["workload_completion_per_gpu"] = _metric("value", per_gpu)
    return metrics


def _records(failed_validity="indeterminate", finished="completed"):
    def probe(sequence, value, status, trial, validity, execution):
        reasons = () if validity == "pass" else ("execution_failed",)
        return SweepRecord(
            "run", sequence, "max_concurrency", "probe", status, value=value, trial_ids=(trial,),
            validity=(TrialValidity(trial, execution, validity, reasons),),
        )

    return (
        SweepRecord("run", 0, "max_concurrency", "definition", "running", definition={
            "axis": "max_concurrency", "values": (1, 2, 4), "repetitions": 1,
            "slo": {"window": "overall"}, "acceptance_rate": 0.5, "nextn": 3,
        }),
        probe(1, 1, "pass", "t1", "pass", "succeeded"),
        probe(2, 2, "indeterminate", "t2", failed_validity, "failed"),
        probe(3, 4, "pass", "t4", "pass", "succeeded"),
        SweepRecord("run", 4, "max_concurrency", "finished", finished),
    )


class _Reader:
    location = "/tmp/pareto.db"

    def __init__(self, records, metrics):
        self._records = records
        self._metrics = metrics

    def sweep_records(self, run_id):
        return self._records

    def metric_points(self, run_id, *, scope, scope_id, window, names=None):
        assert scope == "trial" and window == "overall"
        found = self._metrics.get(scope_id, {})
        if names is None:
            return found
        return {name: found[name] for name in names if name in found}

    def summary(self, run_id):
        return {"name": "pareto", "status": "succeeded"}

    def measurements(self, run_id, **kwargs):
        return {}

    def trials(self, run_id):
        return ()

    def iter_summary_records(self, run_id):
        return iter(())


def _chart(metrics, **kwargs):
    return pareto_chart(_Reader(_records(**kwargs), metrics), "run")


def test_one_failed_point_still_plots_pass_points_on_workload_completion():
    chart = _chart({
        "t1": _point_metrics(80, 40, 20),
        "t2": _point_metrics(50, 55, 27.5),
        "t4": _point_metrics(20, 90, 45),
    })
    assert chart is not None and chart.plotted
    assert chart.y_metric == "workload_completion" and chart.y_statistic == "value"
    assert chart.x_metric == "decode_throughput" and chart.x_statistic == "am"
    assert chart.unit == "tok/s"
    assert chart.dimensions == (("nextn", 3), ("acceptance_rate", 0.5))
    solid = [point for point in chart.points if point.included]
    assert [(point.axis_value, point.per_user_tok_s, point.total_tok_s, point.per_gpu_tok_s) for point in solid] == [
        (1, 80.0, 40.0, 20.0), (4, 20.0, 90.0, 45.0),
    ]
    assert all(point.total_tok_s != 999.0 for point in chart.points)
    failed = next(point for point in chart.points if point.axis_value == 2)
    assert not failed.included and failed.total_tok_s == 55.0
    assert "<polyline" in chart.svg and "stroke-dasharray" in chart.svg
    assert "workload_completion" in chart.note and "effective_decode_throughput" in chart.note


def test_failed_point_without_metrics_does_not_drop_the_chart():
    chart = _chart({"t1": _point_metrics(80, 40), "t4": _point_metrics(20, 90)})
    assert chart is not None and chart.plotted and not chart.show_per_gpu
    assert "<polyline" in chart.svg and "stroke-dasharray" not in chart.svg
    assert [point.axis_value for point in chart.points if point.included] == [1, 4]
    failed = next(point for point in chart.points if point.axis_value == 2)
    assert failed.total_tok_s is None


def test_chart_is_omitted_unless_sweep_values_completed():
    search = SweepRecord("run", 0, "max_concurrency", "definition", "running", definition={
        "axis": "max_concurrency", "search": {"min": 1, "max": 4},
    })
    done = SweepRecord("run", 1, "max_concurrency", "finished", "boundary_confirmed", lower=1, upper=4)
    assert pareto_chart(_Reader((search, done), {}), "run") is None
    assert _chart({}, finished="cancelled") is None
    chart = _chart({})
    assert chart is not None and not chart.plotted and chart.svg == ""


async def test_html_report_embeds_pareto_section(tmp_path, stage_context):
    reader = _Reader(_records(), {
        "t1": _point_metrics(80, 40, 20),
        "t2": _point_metrics(50, 55),
        "t4": _point_metrics(20, 90, 45),
    })
    path = tmp_path / "report.html"
    result = await HtmlExporter(parse_settings({"output": str(path)})).export("run", reader, stage_context("exporter"))
    output = path.read_text()
    assert result.outputs[0].location == str(path)
    assert 'id="pareto"' in output
    assert "<svg" in output and "<polyline" in output and "stroke-dasharray" in output
    assert "workload_completion" in output and "decode_throughput" in output
    assert "workload_completion_per_gpu" in output
    assert "effective_decode_throughput" in output
    assert "40.0" in output and "90.0" in output
    assert "跨 Run 合并 Pareto 不在本报告实现" in output


def test_sweep_values_example_declares_pareto_dimensions():
    path = Path(__file__).resolve().parents[2] / "examples/scenarios/12-sweep-values-pareto.yaml"
    config, _ = load_config(path)
    sweep = config["pipeline"]["scheduler"]["settings"]["sweep"]
    assert sweep["axis"] == "max_concurrency" and sweep["values"] == [1, 2, 4]
    assert sweep["nextn"] == 1 and sweep["acceptance_rate"] == 1
    assert config["application"]["conditions"]["gpu_count"] == 2
    assert config["pipeline"]["exporter"]["plugins"][0]["settings"]["output"].endswith("12-sweep-values-pareto.html")
    apply_gpu_count(config)
    bound = create_registry().bind_pipeline(config["pipeline"])
    assert bound["metrics"].settings["gpu_count"] == 2
    assert bound["scheduler"].settings["sweep"]["nextn"] == 1
    assert bound["scheduler"].settings["sweep"]["acceptance_rate"] == 1
