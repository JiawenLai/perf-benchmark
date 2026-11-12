"""Independent quality terminal facts retain their Attempt accounting."""
import asyncio
from dataclasses import replace

import pytest

from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.pipeline.contracts.results import AttemptResultRecord, ComputedResultBatch
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path, read_info
from perf_benchmark.plugins.saver.sqlite.parquet_reader import SummaryReader
from tests.result_records import frozen_record


@pytest.fixture(autouse=True)
def private_sealing_root(tmp_path, monkeypatch):
    from perf_benchmark.plugins.saver.sqlite import archive
    root = tmp_path / "sealing-coordination"
    root.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: root)


def quality(checker="rules", **overrides):
    from perf_benchmark.pipeline.contracts.response_quality import QualityIdentity, ResponseQualityFact
    return ResponseQualityFact(
        identity=QualityIdentity("run", "trial", "session", "turn", 1),
        checker_id=checker, checker_version="v1", config_fingerprint="a" * 64,
        status="pass", complete=True, input_chars=20, checked_chars=20,
        reason_codes=(), started_ns=10, finished_ns=30,
        **overrides,
    )


def attempt(number=1):
    return frozen_record(AttemptResultRecord, turn_id="turn", session_id="session", attempt=number,
        status="succeeded", error=None, error_origin=None, measurements={}, usage={}, metrics={},
        scenario_passed=None, trigger_ns=None, decision_ns=None, applied_ns=None, plan={})


async def prepare(tmp_path, stage_context):
    run, trial = Run(id="run", name="quality"), Trial(id="trial", run_id="run")
    path = tmp_path / "quality.db"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    await sink.write_run_measurement("response_quality", {"enabled": True, "checkers": [
        {"checker_id": name, "checker_version": "v1", "config_fingerprint": "a" * 64,
         "judge_model": None} for name in ("rules", "judge")]})
    await sink.write_trial(trial)
    await sink.write_session(Session(id="session", trial_id="trial", turns=[]))
    await sink.flush()
    reader = await asyncio.to_thread(SQLiteResultReader, path)
    return run, path, sink, reader


async def test_quality_before_attempt_then_missing_checker_is_visible(tmp_path, stage_context):
    run, path, sink, reader = await prepare(tmp_path, stage_context)
    try:
        fact = quality()
        await asyncio.wrap_future(sink.write_quality(fact))
        summaries = await asyncio.to_thread(reader.quality_summary, run.id)
        assert summaries[0].expected_count == 0
        assert summaries[0].unmatched_count == 1
        sink.write_results(ComputedResultBatch(attempts=(attempt(),)))
        await sink.flush()
        summaries = {s.checker_id: s for s in await asyncio.to_thread(reader.quality_summary, run.id)}
        rules, judge = summaries["rules"], summaries["judge"]
        assert (rules.expected_count, rules.recorded_count, rules.complete_count, rules.pass_count,
                rules.missing_count, rules.unmatched_count) == (1, 1, 1, 1, 0, 0)
        assert (judge.expected_count, judge.recorded_count, judge.missing_count) == (1, 0, 1)
        cursor = (await asyncio.to_thread(reader.read_updates)).cursor
        await asyncio.wrap_future(sink.write_quality(fact))
        assert not (await asyncio.to_thread(reader.read_updates, cursor)).updates
        page = await asyncio.to_thread(reader.quality_page, run.id, checker_id="rules", limit=1)
        assert page["total"] == 1
        assert page["items"][0]["turn_id"] == "turn"
        assert page["items"][0]["status"] == "pass"
        assert page["items"][0]["matched"] is True
        updates = await asyncio.to_thread(reader.read_updates)
        assert fact in [u.record for u in updates.updates]
    finally:
        await sink.close()


async def test_quality_retries_partial_and_archive_summary_are_independent(tmp_path, stage_context):
    run, path, sink, reader = await prepare(tmp_path, stage_context)
    try:
        sink.write_results(ComputedResultBatch(attempts=(attempt(), attempt(2))))
        first = quality()
        await asyncio.wrap_future(sink.write_quality(first))
        second = replace(first, identity=replace(first.identity, attempt_no=2), status="inconclusive",
                         complete=False, checked_chars=10, reason_codes=("partial_response",))
        await asyncio.wrap_future(sink.write_quality(second))
        failure = replace(first, checker_id="judge", status="error", complete=False,
                          checked_chars=0, reason_codes=("judge_timeout",))
        await asyncio.wrap_future(sink.write_quality(failure))
        summaries = await asyncio.to_thread(reader.quality_summary, run.id)
        rows = {s.checker_id: s for s in summaries}
        assert (rows["rules"].recorded_count, rows["rules"].complete_count, rows["rules"].inconclusive_count) == (2, 1, 1)
        assert (rows["judge"].error_count, rows["judge"].missing_count) == (1, 1)
        page = await asyncio.to_thread(reader.quality_page, run.id, status="inconclusive", limit=1)
        assert page["total"] == 1 and page["items"][0]["attempt_no"] == 2
        run.status = "succeeded"
        await sink.finalize(run)
    finally:
        await sink.close()

    def archived():
        directory = archive_path(path)
        info = read_info(directory, verify=True, verify_details=True)
        import orjson
        files = {f["path"] for f in orjson.loads(info["files_json"])}
        assert "details/response_quality.parquet" in files
        assert "summary/response_quality.parquet" not in files
        assert "summary/response_quality_totals.parquet" in files
        summary = SummaryReader(directory)
        assert summary.quality_summary(run.id) == summaries
        assert summary.quality_summary(run.id, trial_id="trial") == summaries
        with pytest.raises(ValueError, match="detail_unavailable"):
            summary.quality_page(run.id)
        path.unlink()
        assert summary.quality_summary(run.id) == summaries
    await asyncio.to_thread(archived)


async def test_conflicting_quality_terminal_is_rejected(tmp_path, stage_context):
    run, path, sink, reader = await prepare(tmp_path, stage_context)
    try:
        await asyncio.wrap_future(sink.write_quality(quality()))
        conflict = replace(quality(), status="fail", reason_codes=("repetition_suspected",))
        with pytest.raises(Exception, match="conflicting terminal result"):
            await asyncio.wrap_future(sink.write_quality(conflict))
        page = await asyncio.to_thread(reader.quality_page, run.id)
        assert page["items"][0]["status"] == "pass"
    finally:
        with pytest.raises(Exception, match="conflicting terminal result"):
            await sink.close()


@pytest.mark.parametrize("change", [
    {"status": "free form model text"}, {"reason_codes": ("the response said SECRET",)},
    {"status": "pass", "complete": False}, {"checked_chars": 21},
    {"finished_ns": 9}, {"score": float("nan")},
])
def test_quality_fact_rejects_unsafe_or_inconsistent_values(change):
    with pytest.raises((ValueError, TypeError)):
        replace(quality(), **change)
