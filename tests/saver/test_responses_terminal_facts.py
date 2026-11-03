"""Terminal semantics survive MetricsRuntime, committed SQLite and sealed Parquet."""
import asyncio
import json

import pyarrow.parquet as pq
import pytest

from perf_benchmark.core.models import (
    LifecycleMeasurements, RequestMeasurements, Run, Session,
    Trial, Turn, TurnMeasurements,
)
from perf_benchmark.pipeline.contracts.executor import AttemptResult
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.preparation.payloads import PayloadRef
from perf_benchmark.pipeline.results.measurement import ResponseTrace
from perf_benchmark.pipeline.results.metrics import MetricsRuntime
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.metrics.standard import StandardMetrics
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import archive_path


@pytest.mark.usefixtures("private_sealing_root")
@pytest.mark.parametrize("status,finish,reason,reported,code,error", [
    ("succeeded", "incomplete", "max_output_tokens", False, None, None),
    ("failed", "incomplete", "content_filter", False, None, "ResponseIncomplete"),
    ("failed", "failed", None, True, "server_error", "ResponseFailed"),
    ("succeeded", "completed", None, None, None, None),
])
async def test_semantic_terminal_facts_round_trip_without_text_token_metrics(
    tmp_path, stage_context, status, finish, reason, reported, code, error,
):
    run = Run(id="run", name="Responses terminal facts")
    run.prepare()
    run.start()
    trial = Trial(id="trial", run_id=run.id)
    trial.start()
    request = RequestMeasurements(
        attempts=1, response_mode="stream", offered_ns=1_000_000_000,
        admitted_ns=1_000_000_000, started_ns=1_000_000_000,
        first_output_ns=1_010_000_000, last_output_ns=1_020_000_000,
        response_completed_ns=1_030_000_000, output_event_count=2,
        http_status=200, output_kind="non_text", finish_reason=finish,
        incomplete_reason=reason, response_error=reported, response_error_code=code,
    )
    usage = {"prompt_tokens": 75, "completion_tokens": 30,
             "total_tokens": 105, "cached_tokens": 0}
    turn = Turn(
        PayloadRef(0, 1), id="turn", session_id="session", status=status,
        error=error, usage=usage,
        measurements=TurnMeasurements(
            lifecycle=LifecycleMeasurements(started_ns=1_000_000_000, completed_ns=1_030_000_000),
            request=request,
        ),
    )
    session = Session(id="session", trial_id=trial.id, turns=[turn])
    session.start()
    database = tmp_path / "run.sqlite"
    sink = await SaverRuntime.create(
        SQLiteSaver({"path": str(database)}), run, stage_context("saver", run=run))
    runtime = await MetricsRuntime.create(
        StandardMetrics({}), stage_context("metrics", run=run),
        publish_results=sink.write_results, wait_for_results=sink.wait_for_headroom)
    collector = await runtime.open_trial(trial)
    try:
        await sink.write_trial(trial)
        await sink.write_session(session)
        trace = ResponseTrace(turn.id, ((1_010_000_000, 4, 2), (1_020_000_000, 3, 2)))
        collector.record_attempt(turn, AttemptResult(
            turn.id, 1, status=status, request=request, usage=usage, trace=trace,
            error=error, error_origin="service" if error else None))
        collector.record_turn(turn, trace)
        collector.record_occupancy("in_flight", 1_000_000_000, 1)
        collector.record_occupancy("in_flight", 1_030_000_000, 0)
        session.finish()
        collector.record_session(session)
        trial.finish(failure_reason=error)
        report = await collector.finalize(trial, TrialFact(
            trial.id, trial.status, LoadProfile("test", target_concurrency=1, max_concurrency=1),
            ResourceLimits(1, 1, 1), None, RepetitionPlan(), TrialSchedulingFact()))
        await collector.close()
        run.finish()
        run.status = status
        await runtime.finalize(run)
        await sink.finalize(run)
    finally:
        await collector.close()
        await runtime.close()
        await sink.close()

    reader = await asyncio.to_thread(SQLiteResultReader, database)
    attempt = tuple(reader.iter_attempt_records(run.id))[0]
    stored = tuple(reader.iter_turn_records(run.id))[0]
    expected = {"finish_reason": finish, "incomplete_reason": reason,
                "response_error": reported, "response_error_code": code}
    for facts in (attempt["measurements"], stored["measurements"]["request"]):
        assert {key: facts[key] for key in expected} == expected
        assert facts["first_output_ns"] == 1_010_000_000
        assert facts["response_completed_ns"] == 1_030_000_000
    assert attempt["usage"] == stored["usage"] == usage
    assert attempt["status"] == stored["status"] == status
    assert stored["metrics"]["tpot"]["availability"] == "unavailable"
    assert stored["metrics"]["tpot"]["unavailable_reason"] == "non_text_output"
    overall = {p.metric: p.value for p in report.points
               if p.window == "overall" and p.statistic == "value"}
    assert overall["succeeded"] == (status == "succeeded")
    assert overall["failed"] == (status == "failed")
    if status == "succeeded":
        assert overall["mean_output_tokens"] == 30
    else:
        assert overall["mean_output_tokens"] is None
    extensions = pq.read_table(archive_path(database) / "details" / "request_facts.parquet",
                               columns=["extension_json"]).column("extension_json").to_pylist()
    assert extensions
    assert all({key: json.loads(value)[key] for key in expected if key != "finish_reason"}
               == {key: value for key, value in expected.items() if key != "finish_reason"}
               for value in extensions)
