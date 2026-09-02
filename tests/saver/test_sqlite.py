import sqlite3

import pytest

from perf_benchmark.core.models import (
    MetricWindowMeasurement,
    Run,
    Session,
    Trial,
    TrialMeasurements,
    Turn,
)
from perf_benchmark.pipeline.contracts import ComputedTurnResult, MetricPoint
from perf_benchmark.pipeline.payloads import PayloadRef
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.schema import (
    ARTIFACT_SCHEMA_VERSION,
    MEASUREMENT_CONTRACT,
)


async def test_sqlite_saves_windowed_trial_and_sweep_metrics(
    tmp_path,
    stage_context,
) -> None:
    database = tmp_path / "results.db"
    run = Run(id="run", name="saver")
    run.prepare()
    run.start()
    trial = Trial(
        id="trial",
        name="concurrency-2-repetition-1",
        run_id=run.id,
        parameters={
            "concurrency": 2,
            "repetition": 1,
            "sweep_point_id": "concurrency-2",
        },
        metadata={"label": "small"},
        measurements=TrialMeasurements(metric_windows=(
            MetricWindowMeasurement(
                window="overall",
                start_ns=1,
                end_ns=2,
                duration_s=1e-9,
                availability="available",
                unavailable_reason=None,
            ),
        )),
    )
    session = Session(id="session", trial_id=trial.id, turns=[])
    turn = Turn(
        id="turn",
        session_id=session.id,
        request_payload_ref=PayloadRef(
            0, 18
        ),
        status="succeeded",
        usage={"prompt_tokens": 1},
    )
    ctx = stage_context("saver", {"path": str(database)}, run)
    sink = await SQLiteSaver().open(run, ctx)
    await sink.write_trial(trial)
    await sink.write_session(session)
    await sink.write_turn_batch((ComputedTurnResult(
        id=turn.id,
        session_id=turn.session_id,
        ordinal=turn.ordinal,
        status=turn.status,
        started_at=turn.started_at,
        finished_at=turn.finished_at,
        error=turn.error,
        estimated_input_tokens=turn.estimated_input_tokens,
        reference_output_tokens=turn.reference_output_tokens,
        usage=turn.usage,
        measurements=turn.measurements,
        metrics=turn.metrics,
        metadata=turn.metadata,
    ),))
    await sink.write_metric_points((
        MetricPoint(
            "trial", trial.id, "overall", "workload_rps", "value",
            3.0, "req/s", "test", "available", None, "client_clock"
        ),
        MetricPoint(
            "sweep-point", "concurrency-2", "overall",
            "workload_rps", "value_median", 3.0, "req/s",
            "test", "available", None, "repetition", 2, 2, 0
        ),
    ))
    reader = await sink.finalize(run)
    await sink.close()

    assert reader.summary(run.id)["turn_count"] == 1
    assert reader.metric_windows(
        run.id, scope="trial", scope_id=trial.id
    )[0]["window"] == "overall"
    metrics = reader.metric_points(
        run.id,
        scope="trial",
        scope_id=trial.id,
        window="overall",
    )
    assert metrics["workload_rps"]["statistics"]["value"] == 3.0
    assert reader.sweep_points(run.id)[0]["concurrency"] == 2
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT schema_version,measurement_contract FROM artifact_meta"
        ).fetchall() == [(
            ARTIFACT_SCHEMA_VERSION,
            MEASUREMENT_CONTRACT,
        )]
        assert connection.execute(
            "SELECT count(*) FROM sqlite_master "
            "WHERE type='table' AND name='schema_info'"
        ).fetchone() == (0,)
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(turns)")
        }
        assert not {
            "request_json", "response_json", "reference_output"
        }.intersection(columns)
    assert b'"content"' not in database.read_bytes()


def test_sqlite_reader_rejects_old_artifact_immediately(tmp_path) -> None:
    database = tmp_path / "old.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE runs(run_id TEXT PRIMARY KEY, name TEXT NOT NULL)"
        )

    with pytest.raises(RuntimeError, match="incompatible result database"):
        SQLiteResultReader(database)
