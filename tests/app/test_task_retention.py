from datetime import datetime, timedelta, timezone
from threading import Thread

from filelock import FileLock
import pytest

from perf_benchmark.app import task_retention
from perf_benchmark.app.task_records import read_record, write_record
from perf_benchmark.app.task_retention import (
    TaskBusyError, cleanup_tasks, delete_task, recover_inactive_tasks, task_directory, task_lease,
)
from perf_benchmark.plugins.saver.sqlite import archive


ID = "run-" + "1" * 32
FINISHED = datetime(2026, 7, 1, tzinfo=timezone.utc)


@pytest.fixture
def task(tmp_path, monkeypatch):
    coord = tmp_path / "coordination"
    coord.mkdir()
    monkeypatch.setattr(archive, "_sealing_root", lambda: coord)
    directory = task_directory(tmp_path, ID)
    directory.mkdir(parents=True)
    record = {"id": ID, "name": "Run", "scenario_name": "example", "config": "a.yaml",
              "submitted_at": FINISHED.isoformat(), "finished_at": FINISHED.isoformat(), "status": "failed"}
    write_record(directory, record)
    (directory / "task.log").write_text("launch failed")
    return directory


def test_pre_run_failure_log_uses_finished_time_and_inclusive_expiry(tmp_path, task):
    from perf_benchmark.app.results import ResultsService
    write_record(task, dict(read_record(task), exit_code=2, diagnostic_exception="ValueError",
                            diagnostic_cause="tokenizer path must be an existing local directory",
                            launch_error="SECRET_EXCEPTION_TEXT"))
    deadline = FINISHED + timedelta(days=7)
    generated = task / "generated-prefix"
    generated.mkdir()
    (generated / "data.parquet").touch()
    (generated / "manifest.yaml").touch()
    assert cleanup_tasks(tmp_path, now=deadline - timedelta(microseconds=1))[0]["state"] == "retained"
    assert (task / "task.log").exists()
    assert (generated / "data.parquet").exists()
    with task_lease(tmp_path, ID):
        assert cleanup_tasks(tmp_path, now=deadline)[0]["state"] == "reader_active"
    assert cleanup_tasks(tmp_path, now=deadline)[0]["state"] == "detail_expired"
    assert not (task / "task.log").exists()
    assert not (generated / "data.parquet").exists()
    assert (generated / "manifest.yaml").exists()
    assert read_record(task)["status"] == "failed"
    service = ResultsService(tmp_path)
    listed = service.catalog.runs({"status": "failed"})["items"][0]
    detail = service.query(ID, "run", {})["items"][0]
    assert detail["log_available"] is False
    assert "tokenizer" in listed["failure_reason"] == detail["failure_reason"]
    assert "退出码 2" in detail["failure_reason"]
    assert "SECRET" not in str([listed, detail])


def test_delete_rejects_active_task_reader_writer_or_sealer(tmp_path, task):
    source = task / "results.sqlite"
    for lease in (task_lease(tmp_path, ID), FileLock(archive._coordination(source) / "seal.lock")):
        with lease, pytest.raises(TaskBusyError):
            delete_task(tmp_path, ID)
    writer = archive.register_writer(source)
    try:
        with pytest.raises(TaskBusyError):
            delete_task(tmp_path, ID)
    finally:
        archive.finish_writer(writer, source, finalized=False)
    write_record(task, dict(read_record(task), status="running"))
    with pytest.raises(TaskBusyError, match="task_active"):
        delete_task(tmp_path, ID)
    assert task.exists()


def test_recovery_checks_lifetime_lease_even_across_threads(tmp_path, task):
    record = read_record(task)
    record.update(status="starting", finished_at=None)
    write_record(task, record)
    child = task_lease(tmp_path, ID)
    child.__enter__()
    assert recover_inactive_tasks(tmp_path)[0]["state"] == "reader_active"
    assert read_record(task)["status"] == "starting"
    thread = Thread(target=child.__exit__, args=(None, None, None))
    thread.start()
    thread.join()
    assert recover_inactive_tasks(tmp_path) == [{"id": ID, "state": "failed"}]
    from perf_benchmark.app.results import ResultsService
    reason = ResultsService(tmp_path).query(ID, "run", {})["items"][0]["failure_reason"]
    assert "进程已中断" in reason
    assert datetime.fromisoformat(read_record(task)["finished_at"]) >= FINISHED
    assert recover_inactive_tasks(tmp_path) == []


@pytest.mark.parametrize(("formal", "exception", "expected"), [
    ("running", None, "failed"),
    ("succeeded", "ResultArchiveError", "failed"),
    ("cancelled", None, "cancelled"),
    ("cancelled", "ResultArchiveError", "failed"),
])
def test_registration_preserves_formal_result_and_cancellation(formal, exception, expected):
    from perf_benchmark.app.results.service import _apply_registration
    row = {"status": formal, "failure_reason": None}
    _apply_registration(row, {"id": ID, "status": "failed", "diagnostic_exception": exception,
                              "diagnostic_cause": "SECRET", "exit_code": 1})
    assert row["status"] == expected
    if expected == "failed":
        assert row["result_status"] == formal
        assert "退出码 1" in row["failure_reason"]
        assert "SECRET" not in str(row)
    else:
        assert row["failure_reason"] is None


def test_trash_retried_after_removal_failure(tmp_path, task, monkeypatch):
    def fail(path):
        assert not task.exists() and path == tmp_path / ".trash" / ID
        raise OSError("busy")
    with monkeypatch.context() as patch:
        patch.setattr(task_retention.shutil, "rmtree", fail)
        assert delete_task(tmp_path, ID) == {"id": ID, "state": "trash_pending"}
    assert cleanup_tasks(tmp_path) == [{"id": ID, "state": "deleted"}]
    assert not (tmp_path / ".trash" / ID).exists()


def test_remove_owned_directory_only_and_handle_invalid_ids(tmp_path, task):
    outside = tmp_path / "other"
    outside.mkdir()
    kept = outside / "kept"
    kept.write_text("keep")
    (task / "pointer").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="invalid task ID"):
        delete_task(tmp_path, "../other")
    (tmp_path / ".trash").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="invalid task trash"):
        delete_task(tmp_path, ID)
    (tmp_path / ".trash").unlink()
    assert delete_task(tmp_path, ID)["state"] == "deleted"
    assert kept.read_text() == "keep"
    assert not task.exists()


def test_delete_task_removes_private_inspection_files_only_for_that_run(tmp_path, task):
    neighbor = task_directory(tmp_path, "run-" + "2" * 32)
    files = ("bodies/answer", "review/answer", "index.sqlite")
    for directory in (task, neighbor):
        for name in files:
            path = directory / "response-bodies" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(directory.name)
    assert delete_task(tmp_path, ID)["state"] == "deleted"
    assert not task.exists() and not (tmp_path / ".trash" / ID).exists()
    for name in files:
        assert (neighbor / "response-bodies" / name).read_text() == neighbor.name


def test_unsealed_partial_results_remain_protected(tmp_path, task):
    (task / "results.sqlite").touch()
    assert cleanup_tasks(tmp_path, now=FINISHED + timedelta(days=8))[0]["state"] == "archive_unavailable"
    assert (task / "results.sqlite").exists() and (task / "task.log").exists()


def test_nonblocking_reader_during_cleanup_and_independent_release(tmp_path, task):
    source = task / "results.sqlite"
    live = task_lease(tmp_path, ID)
    live.__enter__()
    with FileLock(archive._coordination(source) / "access.lock"):
        with pytest.raises(TaskBusyError, match="storage_active"), task_lease(tmp_path, ID, timeout=0):
            pass
        live.__exit__(None, None, None)
    assert delete_task(tmp_path, ID)["state"] == "deleted"


async def test_cli_report_and_compare_hold_task_lease_while_opening_reader(tmp_path, task, monkeypatch):
    from perf_benchmark.app.experiments import compare_files
    from perf_benchmark.app.report import generate
    from perf_benchmark.plugins.saver.sqlite import SQLiteSaver

    directory = task / "results.sqlite.archive"
    directory.mkdir()

    def inspect_lease(_location):
        with pytest.raises(TaskBusyError, match="reader_active"):
            delete_task(tmp_path, ID)
        raise ValueError("fixture stopped reader")

    monkeypatch.setattr(SQLiteSaver, "open_reader", staticmethod(inspect_lease))
    with pytest.raises(ValueError, match="fixture stopped reader"):
        await generate(directory, task / "report.html")
    with pytest.raises(ValueError, match="fixture stopped reader"):
        compare_files(tmp_path / "other.sqlite", directory, {})
    from perf_benchmark.corpus import compare as comparison
    monkeypatch.setattr(comparison, "SQLiteResultReader", inspect_lease)
    runs = [{"side": "real", "sqlite": "other.sqlite"},
            {"side": "generated", "sqlite": str(task / "results.sqlite")}]
    with pytest.raises(ValueError, match="fixture stopped reader"):
        comparison.compare_performance(runs, tmp_path)
    assert delete_task(tmp_path, ID)["state"] == "deleted"


def test_recovery_preserves_incomplete_sqlite_created_before_first_commit(tmp_path, task):
    write_record(task, {**read_record(task), "status": "starting", "finished_at": None})
    source = task / "results.sqlite"
    source.touch()
    assert recover_inactive_tasks(tmp_path) == [{"id": ID, "state": "failed"}]
    assert read_record(task)["recovery_error"] == "RuntimeError"
    assert source.exists()
    assert cleanup_tasks(tmp_path)[0]["state"] == "archive_unavailable"



@pytest.mark.parametrize("status", ["starting", "failed"])
def test_abandoned_preset_snapshot_cleanup_waits_for_child(tmp_path, task, status):
    write_record(task, {**read_record(task), "status": status})
    snapshot = task / ".launch.yaml"
    snapshot.write_text("private preset")
    with task_lease(tmp_path, ID):
        recover_inactive_tasks(tmp_path)
        cleanup_tasks(tmp_path)
        assert snapshot.exists()
    if status == "starting":
        assert recover_inactive_tasks(tmp_path)[0]["state"] == "failed"
    else:
        cleanup_tasks(tmp_path)
    assert not snapshot.exists()


def test_recovery_keeps_confirmed_stop_after_launcher_disappears(tmp_path):
    from uuid import uuid4
    from perf_benchmark.app import task_records, task_stop
    from perf_benchmark.app.task_retention import recover_inactive_tasks

    identifier = "run-" + uuid4().hex
    directory = tmp_path / "runs" / identifier
    directory.mkdir(parents=True)
    task_records.write_record(directory, {"id": identifier, "name": "same", "status": "starting"})
    task_stop.request(directory, owned=False)
    assert recover_inactive_tasks(tmp_path) == [{"id": identifier, "state": "cancelled"}]
    assert task_records.read_record(directory)["finished_at"]


@pytest.mark.parametrize("formal", ["running", "failed", "succeeded"])
def test_stop_during_finalization_preserves_formal_result_status(formal):
    from perf_benchmark.app.results.service import _apply_registration

    row = {"status": formal}
    _apply_registration(row, {"id": ID, "status": "cancelled"})
    assert row["status"] == "cancelled" and row["process_state"] == "exited"
    assert row["result_status"] == formal
