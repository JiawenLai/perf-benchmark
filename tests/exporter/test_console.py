from perf_benchmark.core.models import Run
from perf_benchmark.plugins.builtin.exporter.console import ConsoleExporter


class Reader:
    location = "/tmp/results.db"

    def summary(self, run_id):
        return {
            "status": "succeeded",
            "trial_count": 1,
            "session_count": 10,
            "turn_count": 10,
        }

    def trials(self, run_id):
        return ({
            "trial_id": "trial-1",
            "name": "concurrency-2-repetition-1",
            "status": "succeeded",
            "parameters": {"concurrency": 2},
        },)

    def metric_points(
        self,
        run_id,
        *,
        scope,
        scope_id,
        window,
        names=None,
    ):
        if window != "overall":
            return {}
        return {
            "workload_rps": {
                "unit": "req/s",
                "availability": "available",
                "statistics": {"value": 3.25},
            },
            "ttft": {
                "unit": "ms",
                "availability": "available",
                "statistics": {"p50": 100.0, "p95": 150.0},
            },
        }

    def sweep_points(self, run_id):
        return ()


async def test_console_labels_window_metric_and_statistics(
    caplog,
    stage_context,
) -> None:
    run = Run(id="run-console", name="console")
    with caplog.at_level(
        "INFO",
        logger="perf_benchmark.exporter.console",
    ):
        await ConsoleExporter().export(
            run.id,
            Reader(),
            stage_context("exporter", run=run),
        )
    output = caplog.text
    assert "sessions=10 turns=10" in output
    assert (
        "trial=concurrency-2-repetition-1 concurrency=2 "
        "window=overall metric=workload_rps"
    ) in output
    assert "value=3.250" in output
    assert "window=overall metric=ttft" in output
    assert "p50=100.000" in output
    assert "database=/tmp/results.db" in output
