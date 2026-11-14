"""Tests must not coordinate result sealing through the user's live cache."""
from filelock import FileLock

from perf_benchmark.core.models import Run
from perf_benchmark.pipeline.results.saver import SaverRuntime
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver, archive


async def test_result_test_seals_without_touching_an_unrelated_user_writer(
    tmp_path, monkeypatch, stage_context,
):
    user_cache = tmp_path / "user-cache"
    shared = user_cache / "result-sealing"
    shared.mkdir(parents=True)
    monkeypatch.setattr(archive, "user_cache_path", lambda _app: user_cache)
    unrelated = shared / "unrelated.writer"
    with FileLock(unrelated):
        before = {path.name: path.read_bytes() for path in shared.iterdir()}
        run = Run(id="isolated", name="Test result")
        run.prepare()
        run.start()
        database = tmp_path / "run.sqlite"
        sink = await SaverRuntime.create(
            SQLiteSaver({"path": str(database)}), run, stage_context("saver", run=run))
        try:
            run.finish()
            await sink.finalize(run)
        finally:
            await sink.close()
        assert (archive.archive_path(database) / "summary" / "runs.parquet").is_file()
        assert {path.name: path.read_bytes() for path in shared.iterdir()} == before
