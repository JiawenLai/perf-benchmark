from perf_benchmark.core.models import Run
from perf_benchmark.plugins.builtin.exporter.console import (
    ConsoleExporter,
)


class Reader:
    location = "/tmp/results.db"

    def summary(self, run_id):
        return {
            "status": "succeeded",
            "trial_count": 1,
            "session_count": 10,
            "turn_count": 10,
        }

    def metric_points(self, run_id, names=None):
        return {
            "workload_rps": {"statistics": {"value": 3.25}},
            "ttft": {
                "statistics": {"p50": 100.0, "p95": 150.0}
            },
            "tpot": {
                "statistics": {"p50": 20.0, "p95": 30.0}
            },
            "workload_completion": {
                "statistics": {"value": 1.0}
            },
        }


async def test_console_exporter_uses_only_result_reader(
    capsys,
    stage_context,
) -> None:
    run = Run(id="run-console", name="console")
    await ConsoleExporter().export(
        run.id,
        Reader(),
        stage_context("exporter", run=run),
    )
    output = capsys.readouterr().out
    assert "sessions=10 turns=10" in output
    assert "workload_rps=3.250" in output
    assert "database=/tmp/results.db" in output
