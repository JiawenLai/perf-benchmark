import sqlite3

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.plugins.builtin.saver.sqlite import SQLiteSaver


async def test_sqlite_sink_incrementally_saves_logical_hierarchy(
    tmp_path, stage_context,
) -> None:
    database = tmp_path / "results.db"
    run = Run(id="run", name="saver")
    run.start()
    trial = Trial(id="trial", run_id=run.id)
    session = Session(id="session", trial_id=trial.id, turns=[])
    turn = Turn(
        id="turn", session_id=session.id, request_messages=[{"role": "user", "content": "q"}],
        reference_output="a", response_messages=[{"role": "assistant", "content": "ok"}],
        status="succeeded", usage={"prompt_tokens": 1},
    )
    ctx = stage_context("saver", {"path": str(database)}, run)
    sink = await SQLiteSaver().open(run, ctx)
    await sink.write_trial(trial)
    await sink.write_session(session)
    await sink.write_turn(turn)
    reader = await sink.finalize(run)
    await sink.close()

    summary = reader.summary(run.id)
    assert summary["turn_count"] == 1
    assert reader.location == str(database)
    with sqlite3.connect(database) as connection:
        request, response = connection.execute(
            "SELECT request_json, response_json FROM turns"
        ).fetchone()
        assert '"content":"q"' in request
        assert '"content":"ok"' in response
        assert connection.execute("SELECT count(*) FROM measurements").fetchone()[0] >= 0
