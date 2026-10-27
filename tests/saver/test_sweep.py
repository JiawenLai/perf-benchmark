
from perf_benchmark.pipeline.results.saver import SaverRuntime
from dataclasses import replace
from io import StringIO

from rich.console import Console
import pytest

from perf_benchmark.core.models import Run, freeze_snapshot
from perf_benchmark.pipeline.contracts.sweep import SweepRecord, SloRule, SloCheck, TrialValidity
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.metrics.standard.distribution_calculations import FORMULA_VERSION
from perf_benchmark.plugins.exporter.console import ConsoleExporter
from perf_benchmark.plugins.exporter.html import HtmlExporter, parse_settings


@pytest.mark.parametrize("lag,reason", [(0, None), (100, "session_scheduler_lag_ms_violated"),
                                       (None, "session_scheduler_lag_unavailable")])
async def test_search_evidence_roundtrips_through_sqlite_changes_and_report(tmp_path, stage_context, lag, reason):
    run = Run(id="run", name="sweep")
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(tmp_path / "sweep.db")}), run, stage_context("saver"))
    rule = SloRule("ttft", "am", "le", "1000ms", 1.0, "s")
    check = SloCheck(rule, "trial", 0.8, "pass", None, 1000, 1001, 1)
    definition = SweepRecord(run.id, 0, "max_concurrency", "definition", "running",
                             definition=freeze_snapshot({"slo": {"window": "overall"}}))
    status = "indeterminate" if reason else "pass"
    probe = SweepRecord(run.id, 1, "max_concurrency", "probe", status, value=8,
                        trial_ids=("trial",), checks=(check,),
                        validity=(TrialValidity("trial", "succeeded", status, (reason,) if reason else (),
                                                (("session_scheduler_lag_max", lag, "ms"),)),))
    final_status = "indeterminate" if reason else "boundary_confirmed"
    final = replace(probe, sequence=2, phase="finished", status=final_status,
                    lower=None if reason else 8, upper=None if reason else 9,
                    checks=(), trial_ids=(), reason=final_status)
    try:
        for record in (definition, probe, final):
            await sink.write_sweep(record)
        await sink.flush()
        run.finish()
        reader = await sink.finalize(run)
        assert reader.sweep_records(run.id) == (definition, probe, final)
        page = reader.read_updates()
        changes = [c.record for c in page.updates if isinstance(c.record, SweepRecord)]
        assert changes == [definition, probe, final]
        assert page.measurement_contract == FORMULA_VERSION
        output = StringIO()
        await ConsoleExporter({}, console=Console(file=output, width=200)).export(run.id, reader, stage_context("exporter"))
        text = output.getvalue()
        assert final_status in text
        assert "1000ms (1 s)" in text
        assert "0.8 s" in text
        assert "session_scheduler_lag_max" in text
        html = tmp_path / "sweep.html"
        await HtmlExporter(parse_settings({"output": str(html)})).export(run.id, reader, stage_context("exporter"))
        report = html.read_text()
        assert "session_scheduler_lag_max" in report
        if reason:
            assert reason in report
    finally:
        await sink.close()
