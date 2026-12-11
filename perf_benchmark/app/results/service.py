"""Bounded formal result readers and ephemeral Run location index."""

import asyncio
from contextlib import nullcontext
from datetime import datetime, timezone
import os
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import cast

from aiohttp import web
from perf_benchmark.pipeline.contracts.saver import SaverPlugin
from perf_benchmark.plugins import create_registry
from .projections import PAGE_SIZE, TERMINAL, UNSPECIFIED_RUN_FAILURE, choice, integer, registration_failure, run_view
from .queries import query_run
from ..task_records import managed_directory
from ..task_stop import view_record as read_record
from perf_benchmark.plugins.saver.sqlite.archive import expires_at

SERVICE = web.AppKey("results", object)

class Catalog:
    """An ephemeral location index, rebuilt from live SQLite and sealed summaries after service restart."""

    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("results root must be a directory")
        self.plugin = cast(SaverPlugin, create_registry().bind("saver", "sqlite", {"path": "unused.db"}).plugin)
        self.lock = Lock()
        self.stopped_counts_lock = Lock()
        self.stopped_counts = {}
        self.refreshed = float("-inf")
        self.locations = {}
        self.rows = ()
        self.errors = ()

    def invalidate(self):
        with self.lock:
            self.refreshed = float("-inf")

    def _files(self):
        for directory, subdirs, files in os.walk(self.root):
            subdirs[:] = sorted(d for d in subdirs if not d.startswith(".") and d != "response-bodies")
            for filename in sorted(files):
                yield Path(directory) / filename

    def refresh(self, *, force=False):
        with self.lock:
            if not force and monotonic() - self.refreshed < 5:
                return
            locations, found, errors, registrations = {}, [], [], {}
            seen = set()
            for path in self._files():
                if path.name == "task.json" and managed_directory(self.root, path.parent.name) == path.parent:
                    try:
                        registrations[path.parent.name] = read_record(path.parent)
                    except (KeyError, OSError, ValueError) as exc:
                        errors.append({"file": str(path.relative_to(self.root)), "error": type(exc).__name__})
                    continue
                if path.name == "artifact_info.parquet" and path.parent.name == "summary" and path.parent.parent.name.endswith(".archive"):
                    path = path.parent.parent
                elif path.suffix not in {".db", ".sqlite", ".sqlite3"} or not path.is_file():
                    continue
                if not path.resolve().is_relative_to(self.root):
                    continue
                try:
                    managed = managed_directory(self.root, path.parent.name) == path.parent
                    if managed:
                        from ..task_retention import task_lease
                        lease = task_lease(self.root, path.parent.name, timeout=0.5)
                    else:
                        lease = nullcontext()
                    with lease:
                        reader = self.plugin.open_reader(str(path))
                        if reader.location in seen:
                            continue
                        ids = reader.run_ids()
                        if managed and tuple(ids) != (path.parent.name,):
                            raise ValueError("task directory identity mismatch")
                        seen.add(reader.location)
                        for run_id in ids:
                            locations.setdefault(run_id, []).append(reader.location)
                            found.append((run_view(reader.run_record(run_id)), reader.location))
                except (OSError, ValueError, RuntimeError) as exc:
                    errors.append({"file": str(path.relative_to(self.root)), "error": type(exc).__name__})
                except Exception as exc:
                    # A corrupt/incomplete file cannot hide other Runs. No exception text or credentials.
                    errors.append({"file": str(path.relative_to(self.root)), "error": type(exc).__name__})
            rows = []
            for row, location in found:
                record = registrations.pop(row["id"], None)
                if record:
                    _apply_registration(row, record)
                    try:
                        self.restore_stopped_counts(row, location, record.get("finished_at"),
                                                    lambda: self.plugin.open_reader(location))
                    except Exception as exc:
                        errors.append({"file": str(Path(location).relative_to(self.root)), "error": type(exc).__name__})
                rows.append(row)
            for record in registrations.values():
                try:
                    rows.append(_pending_view(record))
                except (KeyError, TypeError, ValueError) as exc:
                    errors.append({"file": f"runs/{record['id']}/task.json", "error": type(exc).__name__})
            self.locations, self.rows, self.errors = locations, tuple(rows), tuple(errors)
            with self.stopped_counts_lock:
                for run_id in self.stopped_counts.keys() - locations.keys():
                    self.stopped_counts.pop(run_id)
            self.refreshed = monotonic()

    def restore_stopped_counts(self, row, location, finished_at, open_reader):
        # A forced stop can leave committed Turns without a finalized Run.
        # The process has exited, so keep the counts until the committed source changes.
        if row["status"] not in {"cancelled", "failed"} or row.get("result_status", row["status"]) in TERMINAL:
            return
        stat = Path(location).stat()
        identity = (location, finished_at, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
        run_id = row["id"]
        with self.stopped_counts_lock:
            cached = self.stopped_counts.get(run_id)
            if cached is None or cached[0] != identity:
                counts = open_reader().run_record(run_id, include_committed_counts=True).counts
                cached = (identity, {key: counts.get(key)
                                    for key in ("succeeded_turns", "failed_turns", "cancelled_turns")})
                self.stopped_counts[run_id] = cached
        row.update(cached[1])
        row["partial_turn_counts"] = True

    def reader(self, run_id):
        self.refresh()
        paths = self.locations.get(run_id, ())
        if not paths:
            raise web.HTTPNotFound(text="Run not found")
        if len(paths) != 1:
            raise web.HTTPConflict(text="Duplicate Run ID in results root; select a root with unique Runs")
        location = Path(paths[0])
        if (location.parent == self.root / "runs" / run_id
                and managed_directory(self.root, run_id) is None):
            raise web.HTTPNotFound(text="Task not found")
        return self.plugin.open_reader(paths[0])

    def runs(self, query, *, managed_only=False):
        self.refresh()
        search = query.get("search", "").casefold()
        status = choice(query, "status")
        group = choice(query, "group")
        if group not in {None, "active", "history"}:
            raise ValueError("group must be active or history")
        page_size = integer(query, "page_size", 10 if managed_only else PAGE_SIZE, minimum=1)
        if page_size > PAGE_SIZE:
            raise ValueError(f"page_size must be at most {PAGE_SIZE}")
        visible = tuple(row for row in self.rows if row.get("managed_task")) if managed_only else self.rows
        if any(row.get("managed_task") for row in visible):
            # Another workbench process may have deleted a task within this catalog's TTL.
            names = {path.name for path in (self.root / "runs").glob("run-*")}
            visible = tuple(row for row in visible if not row.get("managed_task") or row["id"] in names)
        counts = {"active": sum(row["status"] not in TERMINAL for row in visible),
                  "history": sum(row["status"] in TERMINAL for row in visible),
                  "total": len(visible)}
        rows = sorted((row for row in visible
                       if search in (row["id"] + " " + row["name"]).casefold()
                       and (status is None or row["status"] == status)
                       and (group is None or (row["status"] in TERMINAL) == (group == "history"))),
                      key=lambda row: (row["start_ms"], row["id"]), reverse=True)
        page = integer(query, "page", 1, minimum=1)
        start = (page - 1) * page_size
        return {"items": rows[start:start + page_size], "total": len(rows), "page": page, "page_size": page_size, "counts": counts,
                "errors": self.errors, "duplicate_run_ids": [key for key, paths in self.locations.items() if len(paths) > 1]}
class ResultsService:
    def __init__(self, root):
        self.catalog = Catalog(root)
        self.slots = asyncio.Semaphore(4)
        self.pending = 0

    async def read(self, operation):
        if self.pending >= 32:
            raise web.HTTPServiceUnavailable(text="Result readers busy; retry later", headers={"Retry-After": "1"})
        self.pending += 1
        try:
            async with self.slots:
                task = asyncio.create_task(asyncio.to_thread(operation))
                try:
                    return await asyncio.shield(task)
                except asyncio.CancelledError:
                    # Do not release a read slot while its SQLite thread is still running.
                    await task
                    raise
        finally:
            self.pending -= 1

    def query(self, run_id, operation, query):
        directory = managed_directory(self.catalog.root, run_id)
        if directory is None:
            return query_run(self.catalog.reader(run_id), run_id, operation, query)
        record = read_record(directory)
        try:
            reader = self.catalog.reader(run_id)
        except web.HTTPNotFound:
            if (directory / "results.sqlite").exists() or (directory / "results.sqlite.archive").exists():
                self.catalog.refresh(force=True)
            if run_id in self.catalog.locations:
                reader = self.catalog.reader(run_id)
            elif operation == "run":
                return {"items": [{**_pending_view(record), "log_available": _available(directory / "task.log")}]}
            else:
                raise web.HTTPConflict(text="任务尚无正式结果")
        result = query_run(reader, run_id, operation, query)
        if operation == "run":
            row = result["items"][0]
            _apply_registration(row, record)
            self.catalog.restore_stopped_counts(row, reader.location, record.get("finished_at"), lambda: reader)
            expiry = expires_at(row.get("finished_at"))
            archive = directory / "results.sqlite.archive"
            expired = ((expiry and datetime.fromisoformat(expiry) <= datetime.now(timezone.utc))
                       or (archive.is_dir() and not (archive / "details").exists()))
            report = directory / "report.html"
            row.update(report_available=_available(report), log_available=_available(directory / "task.log"),
                       detail_state="expired" if expired else "available", detail_expires_at=expiry)
        return result


def _available(path):
    return not path.is_symlink() and path.is_file()


def _pending_view(record):
    from .projections import unix_ms
    reason = registration_failure(record)
    row = dict(id=record["id"], run_id=record["id"], name=record["name"], managed_task=True,
                results_ready=False, status=record["status"], created_at=record["submitted_at"],
                process_state="exited" if record["status"] in TERMINAL else "running",
                start_ms=unix_ms(record["submitted_at"]), end_ms=unix_ms(record.get("finished_at")),
                finished_at=record.get("finished_at"), failure_reason=reason, launch_error=reason)
    if "dataset" in record:
        row["dataset"] = record["dataset"]
    return row


def _apply_registration(row, record):
    row.update(run_id=record["id"], managed_task=True, results_ready=True,
               process_state="exited" if record["status"] in TERMINAL else "running")
    if "dataset" in record:
        row["dataset"] = record["dataset"]
    status = row["status"]
    post_result_failure = record["status"] == "failed" and (
        status == "succeeded" or (status == "cancelled" and record.get("diagnostic_exception") == "ResultArchiveError"))
    if record["status"] in {"cancelled", "stopping"}:
        row.update(result_status=status, status=record["status"], failure_reason=None, launch_error=None)
    elif record["status"] in TERMINAL and (status not in TERMINAL or post_result_failure):
        # A crashed child may leave committed, readable facts without a terminal Run record.
        reason = registration_failure(record, status)
        row.update(result_status=status, status=record["status"], failure_reason=reason, launch_error=reason)
    elif (status == "failed" and row.get("failure_reason") == UNSPECIFIED_RUN_FAILURE
          and (record.get("diagnostic_exception") or type(record.get("exit_code")) is int)):
        if reason := registration_failure(record, status):
            row["failure_reason"] = reason
