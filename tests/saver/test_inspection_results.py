from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

from aiohttp.test_utils import TestClient, TestServer
import pytest

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import Run, Session, Trial
from perf_benchmark.core.observation import TraceContext
from perf_benchmark.pipeline.contracts.results import AttemptResultRecord, ComputedResultBatch
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path
from perf_benchmark.plugins.saver.sqlite.schema import INSPECTION_SCHEMA, ResultDatabase, validate_result_database


@pytest.mark.usefixtures("private_sealing_root")
async def test_first_trace_only_verdict_finds_late_attempt_with_bounded_work(tmp_path, stage_context):
    run = Run(id="run", name="inspection")
    path = tmp_path / "bench.sqlite"
    saver = SQLiteSaver({"path": str(path), "body_store": {"enabled": True}})
    sink = await SaverRuntime.create(saver, run, stage_context("saver", run=run))
    trace = TraceContext.create("run", "last", 1, 0, seed=1, session_ordinal=0, turn_ordinal=1024)
    attempt = AttemptResultRecord("last", "session", 1, "succeeded", None, None, {}, {}, {},
                                  None, None, None, None, {})
    row = dict(id="sample", run_id="run", source_request_id="gw", traceparent=trace.traceparent,
               modelid="judge", config_id="cfg", inspector_version="1", status="pass",
               threshold=.8, has_issue=False, confidence=.95)
    try:
        await sink.write_run_measurement("response_inspector", {"enabled": True})
        await sink.write_trial(Trial(run_id="run", id="trial"))
        await sink.write_session(Session(id="session", trial_id="trial", turns=[]))
        earlier = tuple(replace(attempt, turn_id=f"early-{i}") for i in range(1024))
        sink.write_results(ComputedResultBatch(attempts=earlier + (replace(attempt, measurements={
            "trace_context": asdict(trace)}),)))
        await sink.flush()
        indexed = await sink.writer.call(lambda: sink.backend.connection.execute(
            "SELECT traceparent FROM inspection_trace_attempts").fetchall())
        assert indexed == [(trace.traceparent,)]

        # Count SQLite VM steps so a table scan fails independently of machine speed.
        hundreds_of_steps = 0

        def progress():
            nonlocal hundreds_of_steps
            hundreds_of_steps += 1
            return 0

        await sink.writer.call(sink.backend.connection.set_progress_handler, progress, 100)
        try:
            assert await sink.commit_inspections("run", [row]) == ["sample"]
        finally:
            await sink.writer.call(sink.backend.connection.set_progress_handler, None, 0)
        assert hundreds_of_steps < 20
        for other in (replace(trace, sampled=True), replace(trace, span_id=trace.parent_span_id)):
            assert await sink.commit_inspections("run", [{**row, "traceparent": other.traceparent}]) == []
        assert await sink.commit_inspections("run", [row]) == ["sample"]

        delayed = TraceContext.create("run", "delayed", 1, 1, seed=1, session_ordinal=0, turn_ordinal=1025)
        later = {**row, "id": "later", "traceparent": delayed.traceparent}
        assert await sink.commit_inspections("run", [later]) == []
        sink.write_results(ComputedResultBatch(attempts=(replace(
            attempt, turn_id="delayed", measurements={"trace_context": asdict(delayed)}),)))
        await sink.flush()
        assert await sink.commit_inspections("run", [later]) == ["later"]
    finally:
        await sink.close()


@pytest.mark.usefixtures("private_sealing_root")
async def test_default_saver_has_no_inspection_trace_index(tmp_path, stage_context):
    run = Run(id="run", name="default")
    path = tmp_path / "bench.sqlite"
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path)}), run, stage_context("saver", run=run))
    try:
        traces = await sink.writer.call(lambda: sink.backend.connection.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'inspection_trace%'").fetchall())
        assert traces == []
    finally:
        await sink.close()


@pytest.mark.parametrize("missing", ["TABLE inspection_trace_attempts", "TRIGGER inspection_trace_after_attempt"])
def test_incomplete_inspection_trace_index_is_rejected(tmp_path, missing):
    path = tmp_path / "bench.sqlite"
    with closing(ResultDatabase(path).connect()) as db:
        db.executescript(INSPECTION_SCHEMA)
        db.execute(f"DROP {missing}")
    with pytest.raises(RuntimeError, match="incompatible result database structure"):
        validate_result_database(path)


@pytest.mark.usefixtures("private_sealing_root")
async def test_inspection_receipts_live_http_and_sealed_summary(tmp_path, stage_context, monkeypatch):
    path = tmp_path / "bench.sqlite"
    run = Run(id="run", name="inspection")
    run.prepare()
    run.start()
    sink = await SaverRuntime.create(SQLiteSaver({"path": str(path), "body_store": {"enabled": True}}), run, stage_context("saver", run=run))
    client = TestClient(TestServer(create_app(tmp_path)))
    async def summary(trial=".*"):
        response = await client.get("/api/runs/run/inspection-summary", params={"trial": trial})
        assert response.status == 200
        return (await response.json())["items"][0]
    row = dict(id="sample", source_request_id="gateway-1", run_id="run", trial_id="trial",
               turn_id="turn", attempt_no=1, modelid="deepseek", threshold=.8, status="pass",
               has_issue=False, confidence=.95, config_id="config", inspector_version="v1")
    second = {**row, "id": "s2", "body_sha256": "a" * 64, "source_request_id": "gateway-1", "attempt_no": 2,
              "has_issue": True, "status": "issue"}
    trace = TraceContext.create("run", "turn", 2, 1, seed=1, session_ordinal=0, turn_ordinal=0)
    second.update(traceparent=trace.traceparent, trial_id=None, turn_id=None, attempt_no=None)
    review = {**row, "id": "s3", "source_request_id": "gateway-3", "turn_id": "other",
              "trial_id": "othertrial", "status": "review", "has_issue": True, "confidence": .8}
    try:
        await client.start_server()
        assert (await summary())["availability"] == "disabled"
        assert (await client.get("/api/runs/run/inspection-summary?trial=other-run-trial")).status == 404
        await sink.write_run_measurement("response_inspector", {"enabled": True})
        await sink.flush()
        assert (await summary())["availability"] == "waiting"
        assert await sink.commit_inspections(run.id, [row]) == []
        for trial_id, session_id in [("trial", "session"), ("othertrial", "other-session")]:
            await sink.write_trial(Trial(run_id="run", id=trial_id))
            await sink.write_session(Session(id=session_id, trial_id=trial_id, turns=[]))
        attempt = AttemptResultRecord("turn", "session", 1, "succeeded", None, None, {}, {}, {},
                                      None, None, None, None, {})
        sink.write_results(ComputedResultBatch(attempts=(attempt, replace(attempt, attempt=2,
            measurements={"trace_context": asdict(trace)}), replace(attempt, session_id="other-session", turn_id="other"))))
        await sink.flush()
        assert await sink.commit_inspections("run", [row]) == ["sample"]
        assert (await summary())["issue_count"] == 0
        assert await sink.commit_inspections("run", [row, second, review]) == ["sample", "s2", "s3"]
        assert await sink.commit_inspections("run", [{**second, "attempt_no": 1}, {**row, "confidence": .91}]) == []
        assert await sink.commit_inspections("run", [{**second, "confidence": .9, "inspected_at": "later"}]) == ["s2"]
        assert await sink.commit_inspections("run", [{**second, "body_sha256": "b" * 64}]) == []
        assert await sink.commit_inspections("run", [{**row, "status": "issue", "confidence": .8}]) == []
        orphan = {**row, "id": "orphan", "turn_id": "unknown-turn", "source_request_id": "unknown"}
        assert await sink.commit_inspections("run", [orphan]) == []
        values = await summary()
        assert (values["issue_count"], values["auto_count"], values["review_count"]) == (1, 2, 1)
        assert values["issue_rate"] == .5
        assert (await summary("othertrial"))["availability"] == "waiting"
        details = await client.get("/api/runs/run/inspections", params={"trial": "trial", "limit": 1})
        data = await details.json()
        assert data["total"] == 2 and len(data["items"]) == 1
        await sink.write_run_measurement("response_inspector_state", {
            "status": "drain_timeout", "coverage": {"unmatched": 1, "saved": 6, "uncommitted": 2}})
        await sink.flush()
        no_auto = await summary("othertrial")
        assert no_auto["availability"] == "unavailable" and no_auto["worker_state"] == "drain_timeout"
        assert no_auto["issue_stat"] == -3 and no_auto["review_stat"] == 1
        run.finish()
        await sink.finalize(run)
        await sink.close()
        archived = SQLiteSaver.open_reader(str(archive_path(path)))
        sealed = archived.inspection_summary("run")
        assert sealed["recorded_attempts"] == 3
        assert sealed["unmatched_count"] == 2 and sealed["source_coverage"]["saved"] == 6
        assert sealed["expected_attempts"] is None and sealed["coverage"] is None
        for key in ("issue_count", "review_count", "auto_count", "issue_rate", "conflict_count"):
            assert sealed[key] == values[key]
        assert archived.inspection_page("run", trial_id="othertrial")["items"][0]["confidence"] == .8
        from perf_benchmark.plugins.saver.sqlite import archive
        monkeypatch.setattr(archive, "utc_now", lambda: datetime.now(timezone.utc) + timedelta(days=8))
        with pytest.raises(ValueError, match="detail_expired"):
            archived.inspection_page("run")
        assert archived.inspection_summary("run") == sealed
    finally:
        await sink.close()
        await client.close()
