from perf_benchmark.core.models import Run
from perf_benchmark.plugins.builtin.exporter.console import ConsoleExporter


async def test_console_exporter_prints_summary_without_artifact(
    capsys,
    stage_context,
) -> None:
    run = Run(
        id="run-console",
        name="console",
        status="succeeded",
        metrics={
            "workload_rps": {"statistics": {"value": 3.25}},
            "ttft": {"statistics": {"p50": 100.0, "p95": 150.0}},
            "tpot": {"statistics": {"p50": 20.0, "p95": 30.0}},
            "workload_completion": {"statistics": {"value": 1.0}},
        },
    )

    result = await ConsoleExporter().export(
        run,
        stage_context("exporter", run=run),
    )

    output = capsys.readouterr().out
    assert result is run
    assert "run=run-console status=succeeded" in output
    assert "workload_rps=3.250" in output
    assert "ttft=100.000" in output
    assert "database=unavailable" in output
    assert run.artifacts == {}
