"""Retention and explicit deletion of registered workbench tasks."""
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import shutil
import sqlite3

from perf_benchmark.plugins.saver.sqlite import SQLiteSaver, archive
from perf_benchmark.plugins.saver.sqlite.archive import ResultBusyError as TaskBusyError

from .launch_record import LAUNCH_FILE
from .task_records import read_record, stop_requested, valid_task_id, write_record


_TERMINAL = {"succeeded", "failed", "cancelled"}


def task_directory(root, task_id):
    if not valid_task_id(task_id):
        raise ValueError("invalid task ID")
    runs = Path(root).resolve() / "runs"
    directory = runs / task_id
    if runs.is_symlink() or directory.is_symlink():
        raise ValueError("invalid task directory")
    return directory


@contextmanager
def task_lease(root, task_id, *, timeout=30):
    directory = task_directory(root, task_id)
    source = directory / "results.sqlite"
    if source.is_symlink():
        raise ValueError("invalid task database")
    with archive.result_lease(source, timeout=timeout):
        if not directory.is_dir():
            raise FileNotFoundError(task_id)
        yield


def _task_files(directory):
    source = directory / "results.sqlite"
    sealed = directory / "results.sqlite.archive"
    log = directory / "task.log"
    for path in (source, sealed, sealed / "summary", sealed / "details", log,
                 directory / "results.sqlite-wal", directory / "results.sqlite-shm"):
        if path.is_symlink():
            raise ValueError("unexpected symlink in task storage")
    return source, sealed, log


def _trash_directory(root):
    path = Path(root).resolve() / ".trash"
    if path.is_symlink():
        raise ValueError("invalid task trash directory")
    return path


def _reclaim(directory):
    if directory.is_symlink():
        raise ValueError("invalid task trash entry")
    if not directory.exists():
        return "deleted"
    if not directory.is_dir():
        raise ValueError("invalid task trash entry")
    try:
        shutil.rmtree(directory)
    except FileNotFoundError:
        if directory.exists():
            return "trash_pending"
    except OSError:
        return "trash_pending"
    return "deleted"


def delete_task(root, task_id):
    directory = task_directory(root, task_id)
    trash = _trash_directory(root)
    removed = trash / task_id
    source = directory / "results.sqlite"
    if source.is_symlink():
        raise ValueError("invalid task database")
    with archive.exclusive_result(source, deleting=True):
        if directory.exists():
            record = read_record(directory)
            if record["status"] not in _TERMINAL:
                raise TaskBusyError("task_active")
            trash.mkdir(mode=0o700, exist_ok=True)
            if removed.exists() or removed.is_symlink():
                raise ValueError("task trash identity collision")
            directory.rename(removed)
        elif not removed.is_dir():
            raise FileNotFoundError(task_id)
    return {"id": task_id, "state": _reclaim(removed)}


def _clean_task(root, task_id, now):
    directory = task_directory(root, task_id)
    source, sealed, log = _task_files(directory)
    with archive.exclusive_result(source):
        record = read_record(directory)
        # A crashed launcher can leave its private effective preset on disk.
        # A live launcher or child owns a result lease through its final use.
        (directory / ".launch.yaml").unlink(missing_ok=True)
        if record["status"] not in _TERMINAL:
            return "task_active"
        task_expiry = archive.expires_at(record.get("finished_at"))
        if task_expiry and now >= datetime.fromisoformat(task_expiry):
            (directory / LAUNCH_FILE).unlink(missing_ok=True)
        if sealed.is_dir():
            info = archive.read_info(sealed)
            if info["run_id"] != task_id or info["source_name"] != source.name:
                raise ValueError("archive task identity mismatch")
            expiry = info["detail_expires_at"]
            if not expiry:
                return "expiry_unknown"
            if now < datetime.fromisoformat(expiry):
                return "retained"
            if any(path.exists() for path in (source, sealed / "details", log,
                                               directory / "results.sqlite-wal", directory / "results.sqlite-shm")):
                state = archive.cleanup_locked(source, sealed, now=now, expected_run_id=task_id)["state"]
                if state != "detail_expired":
                    return state
        else:
            if any(directory.glob("results.sqlite*")) or record["status"] == "succeeded":
                return "archive_unavailable"
            expiry = archive.expires_at(record.get("finished_at"))
            if not expiry:
                return "expiry_unknown"
            if now < datetime.fromisoformat(expiry):
                return "retained"
        log.unlink(missing_ok=True)
        generated = directory / "generated-prefix"
        if generated.is_dir() and not generated.is_symlink():
            (generated / "data.parquet").unlink(missing_ok=True)
        return "detail_expired"


def recover_task(root, task_id):
    directory = task_directory(root, task_id)
    record = read_record(directory)
    if record["status"] in _TERMINAL:
        return None
    source, sealed, _ = _task_files(directory)
    with archive.exclusive_result(source):
        record = read_record(directory)
        (directory / ".launch.yaml").unlink(missing_ok=True)
        if record["status"] in _TERMINAL:
            return None
        if stop_requested(directory):
            record.update(status="cancelled", finished_at=archive.utc_now().isoformat())
            write_record(directory, record)
            return "cancelled"
        status, finished = "failed", archive.utc_now().isoformat()
        interrupted = True
        if sealed.exists() or source.exists():
            # A process can die while SQLite is still creating its schema or
            # before the first Run commit. Preserve the file for inspection.
            try:
                reader = SQLiteSaver.open_reader(str(source))
                ids = reader.run_ids()
            except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
                record["recovery_error"] = type(exc).__name__
            else:
                if ids and ids != (task_id,):
                    raise ValueError("formal task identity mismatch")
                if ids:
                    run = reader.run_record(task_id)
                    if run.status in _TERMINAL:
                        interrupted = False
                        status = run.status
                        finished = run.finished_at or finished
        record.update(status=status, finished_at=finished)
        if interrupted:
            record["interrupted"] = True
        write_record(directory, record)
        return status


def _visit(directory, operation):
    if directory.is_symlink():
        raise ValueError("invalid task storage root")
    outcomes = []
    if directory.is_dir():
        for entry in sorted(directory.iterdir()):
            if not valid_task_id(entry.name):
                continue
            try:
                state = operation(entry)
            except TaskBusyError as exc:
                state = str(exc)
            except Exception as exc:
                # One malformed or unreadable archive must not starve other
                # tasks of recovery. The CLI reports a bounded error class.
                outcomes.append({"id": entry.name, "state": "protected", "error": type(exc).__name__})
                continue
            if state is not None:
                outcomes.append({"id": entry.name, "state": state})
    return outcomes


def recover_inactive_tasks(root):
    """Finish abandoned admissions only after writer, child and launcher leases have gone."""
    return _visit(Path(root) / "runs", lambda path: recover_task(root, path.name))


def has_active_tasks(root):
    """Read managed admissions and workers without the result-list cache."""
    runs = Path(root) / "runs"
    if runs.is_symlink():
        raise ValueError("invalid task storage root")
    for record in runs.glob("run-*/task.json"):
        if not valid_task_id(record.parent.name):
            continue
        try:
            if read_record(record.parent)["status"] not in _TERMINAL:
                return True
        except FileNotFoundError:
            continue
    return False


def cleanup_tasks(root, *, now=None):
    """Reclaim trash and expire seven-day details for registered tasks."""
    now = now or archive.utc_now()
    outcomes = _visit(_trash_directory(root), _reclaim)
    outcomes.extend(_visit(Path(root) / "runs", lambda path: _clean_task(root, path.name, now)))
    return outcomes
