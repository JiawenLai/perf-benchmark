import sqlite3

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.pipeline.contracts import MetricPoint
from perf_benchmark.plugins.builtin.saver.sqlite import SQLiteSaver


async def test_sqlite_saves_windowed_trial_and_sweep_metrics(
    tmp_path,
    stage_context,
) -> None:
    database = tmp_path / "results.db"
    run = Run(id="run", name="saver")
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
        measurements={
            "metric_windows": [{
                "window": "overall",
                "start_ns": 1,
                "end_ns": 2,
                "duration_s": 1e-9,
                "availability": "available",
                "unavailable_reason": None,
            }],
        },
    )
    session = Session(id="session", trial_id=trial.id, turns=[])
    turn = Turn(
        id="turn",
        session_id=session.id,
        request_messages=[{"role": "user", "content": "q"}],
        reference_output="a",
        response_messages=[{"role": "assistant", "content": "ok"}],
        status="succeeded",
        usage={"prompt_tokens": 1},
    )
    ctx = stage_context("saver", {"path": str(database)}, run)
    sink = await SQLiteSaver().open(run, ctx)
    await sink.write_trial(trial)
    await sink.write_session(session)
    await sink.write_turn(turn)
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
            "SELECT count(*) FROM sqlite_master "
            "WHERE type='table' AND name='schema_info'"
        ).fetchone() == (0,)
        request, response = connection.execute(
            "SELECT request_json,response_json FROM turns"
        ).fetchone()
        assert '"content":"q"' in request
        assert '"content":"ok"' in response
