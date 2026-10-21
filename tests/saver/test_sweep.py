
from perf_benchmark.pipeline.results.saver import SaverRuntime
from dataclasses import replace
from io import StringIO

from rich.console import Console

from perf_benchmark.core.models import Run, freeze_snapshot
from perf_benchmark.pipeline.contracts.sweep import SweepRecord, SloRule, SloCheck, TrialValidity
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.exporter.console import ConsoleExporter


async def test_search_evidence_roundtrips_through_sqlite_changes_and_report(tmp_path, stage_context):
    run = Run(id="run", name="sweep")
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(tmp_path / "sweep.db")}), run, stage_context("saver"))
    rule = SloRule("ttft", "am", "le", "1000ms", 1.0, "s")
    check = SloCheck(rule, "trial", 0.8, "pass", None, 1000, 1001, 1)
    definition = SweepRecord(run.id, 0, "max_concurrency", "definition", "running",
                             definition=freeze_snapshot({"slo": {"window": "overall"}}))
    probe = SweepRecord(run.id, 1, "max_concurrency", "probe", "pass", value=8,
                        trial_ids=("trial",), checks=(check,),
                        validity=(TrialValidity("trial", "succeeded", "pass"),))
    final = replace(probe, sequence=2, phase="finished", status="boundary_confirmed", lower=8, upper=9,
                    checks=(), trial_ids=(), reason="boundary_confirmed")
    try:
        for record in (definition, probe, final):
            await sink.write_sweep(record)
        await sink.flush()
        reader = await sink.finalize(run)
        assert reader.sweep_records(run.id) == (definition, probe, final)
        page = reader.read_updates()
        changes = [c.record for c in page.updates if isinstance(c.record, SweepRecord)]
        assert changes == [definition, probe, final]
        assert page.measurement_contract == "standard-window-v10"
        output = StringIO()
        await ConsoleExporter({}, console=Console(file=output, width=200)).export(run.id, reader, stage_context("exporter"))
        text = output.getvalue()
        assert "boundary_confirmed" in text
        assert "1000ms (1 s)" in text
        assert "0.8 s" in text
    finally:
        await sink.close()
