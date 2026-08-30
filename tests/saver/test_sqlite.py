import sqlite3

from perf_benchmark.core.models import Run, Session, Trial, Turn
from perf_benchmark.plugins.builtin.saver.sqlite import SQLiteSaver


def _run_with_metrics(run_id: str) -> Run:
    turn = Turn(
        id=f"{run_id}-turn",
        request={},
        status="succeeded",
        measurements={"http_status": 200},
        metrics={
            "e2e": {
                "statistics": {"value": 300.0},
                "unit": "ms",
                "availability": "available",
                "source": "client_clock",
            }
        },
    )
    session = Session(
        id=f"{run_id}-session",
        turns=[turn],
        status="succeeded",
    )
    trial = Trial(
        id=f"{run_id}-trial",
        sessions=[session],
        status="succeeded",
    )
    run = Run(
        id=run_id,
        name="saver",
        trials=[trial],
        status="succeeded",
        metrics={
            "ttft": {
                "statistics": {"p50": 100.0},
                "unit": "ms",
                "availability": "available",
                "source": "sse_chunk",
            }
        },
    )
    run.link()
    return run


async def test_sqlite_saver_appends_runs_without_bodies(tmp_path, stage_context) -> None:
    database = tmp_path / "results.db"
    for run_id in ("run-one", "run-two"):
        run = _run_with_metrics(run_id)
        result = await SQLiteSaver().save(
            run,
            stage_context("saver", {"path": str(database)}, run),
        )
        assert result is run
        assert run.artifacts["database"] == str(database)

    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 2
        assert connection.execute(
            "SELECT value FROM metric_points WHERE run_id='run-one' "
            "AND scope='run' AND metric='ttft' AND statistic='p50'"
        ).fetchone()[0] == 100.0
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(turns)")
        }
        assert "request" not in columns
        assert "response" not in columns
