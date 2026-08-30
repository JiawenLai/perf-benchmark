from perf_benchmark.core.models import Run
from perf_benchmark.plugins.builtin.exporter.console import ConsoleExporter


class Reader:
    def count(self, scope, run_id):
        return {"trial": 1, "session": 10, "turn": 10}[scope]


async def test_console_exporter_uses_result_reader(capsys, stage_context) -> None:
    run = Run(id="run-console", name="console", status="succeeded", metrics={
        "workload_rps": {"statistics": {"value": 3.25}},
        "ttft": {"statistics": {"p50": 100.0, "p95": 150.0}},
        "tpot": {"statistics": {"p50": 20.0, "p95": 30.0}},
        "workload_completion": {"statistics": {"value": 1.0}},
    })
    await ConsoleExporter().export(
        run, Reader(), stage_context("exporter", run=run)
    )
    output = capsys.readouterr().out
    assert "sessions=10 turns=10" in output
    assert "workload_rps=3.250" in output
