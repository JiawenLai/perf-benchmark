"""Exact occupancy boundaries and bounded finalization reads."""

import json
from dataclasses import replace
from pathlib import Path
import random
import sqlite3

import pytest

from perf_benchmark.core.models import Trial
from perf_benchmark.pipeline.results.measurement import OccupancyFact
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from perf_benchmark.plugins.metrics.standard.windows import measurement_windows
from tests.metrics.test_groups import fact
from tests.metrics.test_standard import _fact


class _MeasuredOccupancyQuery:
    """Measure actual DuckDB work, rather than matching LIMIT/predicate text."""

    def __init__(self, connection):
        self.connection = connection
        self.scanned = []

    def execute(self, query, params=None):
        if "lead(at_ns" in query:
            profile = json.loads(self.connection.execute(
                "EXPLAIN (ANALYZE, FORMAT JSON) " + query, params or []
            ).fetchone()[1])

            def scanned(node):
                return node.get("operator_rows_scanned", 0) + sum(
                    scanned(child) for child in node.get("children", ())
                )

            self.scanned.append(scanned(profile))
        self.connection.execute(query, params or [])
        return self

    def fetchone(self):
        return self.connection.fetchone()

    def __getattr__(self, name):
        return getattr(self.connection, name)


def test_time_weighted_uses_last_prior_state_and_row_order_at_equal_timestamps():
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        backend.consume(tuple(
            OccupancyFact("trial", "in_flight", timestamp, value)
            for timestamp, value in (
                (1, 1), (2, 3), (2, 2), (5, 4), (5, 1), (9, 0), (11, 7)
            )
        ))
        backend._flush_pending(force=True)
        backend.db = _MeasuredOccupancyQuery(backend.db)
        assert backend._time_weighted("trial", "in_flight", 3, 8) == pytest.approx(1.4)
        assert backend._time_weighted("trial", "in_flight", 6, 8) == 1
        assert backend._time_weighted("trial", "in_flight", 12, 14) == 7
        assert backend._time_weighted("other", "in_flight", 3, 8) == 0
    finally:
        backend.close()


def test_finalize_trial_streams_occupancy_instead_of_fetching_complete_history(monkeypatch):
    class Cursor:
        def __init__(self, cursor):
            self.cursor = cursor

        def fetchall(self):
            raise AssertionError("finalize materialized complete occupancy history")

        def fetchmany(self, count):
            assert count <= 4096
            rows = self.cursor.fetchmany(count)
            sizes.append(len(rows))
            return rows

        def __getattr__(self, name):
            return getattr(self.cursor, name)

    class Connection:
        def execute(self, *args):
            return Cursor(connection.execute(*args))

        def __getattr__(self, name):
            return getattr(connection, name)

    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    sizes = []
    try:
        backend.consume((replace(fact("one"), offered_ns=0, request_ns=0, response_completed_ns=10_000),))
        for offset in range(0, 9001, 100):
            backend.consume(tuple(OccupancyFact("trial", "in_flight", i, i % 2)
                                  for i in range(offset, min(offset + 100, 9001))))
        backend._flush_pending(force=True)
        connection = backend.occupancy.db
        backend.occupancy.db = Connection()
        report = backend.finalize_trial(_fact(Trial(id="trial", status="succeeded")))
        assert sizes[:4] == [4096, 4096, 809, 0]
        assert any(window.window == "steady_occupancy" for window in report.windows)
    finally:
        backend.close()


@pytest.mark.parametrize(
    ("events", "target", "minimum", "expected", "reason", "maximum", "underfill"),
    [
        ([(0, 0), (1, 2), (2, 0), (3, 2), (5, 0), (7, 2), (8, 0)],
         2, 1, (3, 5), None, 2, 6.0),
        ([(0, 0), (2, 1), (10, 0)],
         2, 1, None, "target_not_reached", 1, 10.0),
        ([(0, 1), (1, 2), (2, 1)],
         2, 1, (1, 2), None, 2, 9.0),
        ([(0, 0), (1, 2), (1, 1), (2, 2), (3, 0)],
         2, 1, (2, 3), None, 2, 9.0),
        ([(0, 0), (3, 2), (5, 0)],
         2, 3, None, "steady_too_short", 2, 8.0),
    ],
)
def test_streamed_steady_windows_preserve_fragments_and_threshold_boundaries(
    events, target, minimum, expected, reason, maximum, underfill
):
    second = 1_000_000_000
    rows = ((timestamp * second, value) for timestamp, value in events)
    windows, diagnostics = measurement_windows(
        (0, 10 * second), rows, target, min_ratio=1, min_duration_s=minimum
    )
    steady = next(window for window in windows if window.name == "steady_occupancy")
    assert (steady.start_ns, steady.end_ns) == (
        (expected[0] * second, expected[1] * second) if expected is not None else (None, None)
    )
    assert steady.unavailable_reason == reason
    assert diagnostics["max_observed_occupancy"] == maximum
    assert diagnostics["underfill_duration_s"] == underfill


@pytest.mark.parametrize("history_size", [2_000, 40_000, 200_000])
def test_short_occupancy_window_does_not_scan_unrelated_history(history_size, monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        # Interleave timestamps to defeat incidental append-order zonemap pruning.
        stamps = list(range(0, history_size, 2)) + list(range(1, history_size, 2))
        for offset in range(0, history_size, 100):
            backend.consume(tuple(OccupancyFact("trial", "in_flight", t, 3)
                                  for t in stamps[offset:offset + 100]))
        backend._flush_pending(force=True)
        backend.db = _MeasuredOccupancyQuery(backend.db)
        steps, selects = [], []
        index = backend.occupancy.db
        index.set_progress_handler(lambda: steps.append(1) or 0, 1)
        index.set_trace_callback(selects.append)
        assert backend._time_weighted("trial", "in_flight", history_size - 10, history_size) == 3
        index.set_progress_handler(None, 0)
        index.set_trace_callback(None)
        assert backend.db.scanned and max(backend.db.scanned) < 1000
        assert len(steps) < 1000
        plans = [row[3] for sql in selects for row in index.execute("EXPLAIN QUERY PLAN " + sql)]
        assert len(plans) == 2 and all("SEARCH occupancy USING PRIMARY KEY" in p for p in plans)
    finally:
        backend.close()


def test_late_occupancy_replaces_closed_buckets_without_rewinding_coverage(monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    second = 1_000_000_000
    try:
        backend.consume((OccupancyFact("trial", "in_flight", second, 1),
                         OccupancyFact("trial", "in_flight", 31 * second, 0)))
        backend.timeline.emit(backend, force=True)
        backend.consume((OccupancyFact("trial", "in_flight", 12 * second, 3),))
        updated = {s.window.start_ns: next(p for p in s.points
                   if p.metric == "actual_in_flight_concurrency")
                   for s in backend.timeline.emit(backend, force=True)}
        assert updated[10 * second].value == pytest.approx(2.6)
        assert updated[20 * second].value == 3
        assert updated[30 * second].unavailable_reason == "bucket_in_progress"
    finally:
        backend.close()


def test_occupancy_matches_full_history_duckdb_oracle_after_late_equal_and_boundary_events(monkeypatch):
    import duckdb

    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    oracle = duckdb.connect()
    oracle.execute("CREATE TABLE occupancy(trial_id VARCHAR,kind VARCHAR,at_ns BIGINT,value BIGINT)")
    randomizer = random.Random(481)
    waves = [
        [("trial", "in_flight", t, v) for t, v in [(0, 2), (4, 5), (4, 1), (20, 0), (31, 7)]],
        [("trial", "in_flight", 4, 6), ("trial", "in_flight", 3, 3),
         ("trial", "in_flight", 15, 9), ("other", "in_flight", 6, 777),
         ("trial", "sessions", 6, 888)],
        [("trial", "in_flight", randomizer.randrange(40), randomizer.randrange(10)) for _ in range(150)],
    ]
    windows = [(0, 4), (4, 5), (5, 15), (15, 20), (21, 30), (40, 50), (-10, 0), (-5, 50), (4, 4)]
    try:
        for wave in waves:
            backend.consume(tuple(OccupancyFact(*row) for row in wave))
            backend._flush_pending(force=True)
            oracle.executemany("INSERT INTO occupancy VALUES(?,?,?,?)", wave)
            for trial, kind in [("trial", "in_flight"), ("trial", "sessions"), ("missing", "in_flight")]:
                for start, end in windows:
                    expected = oracle.execute("""
                        WITH segments AS (
                            SELECT at_ns,value,lead(at_ns,1,?) OVER (ORDER BY at_ns,rowid) next_ns
                            FROM occupancy WHERE trial_id=? AND kind=? AND at_ns<?
                        )
                        SELECT coalesce(sum(value::HUGEINT * greatest(
                            0, least(next_ns,?)-greatest(at_ns,?)
                        )),0) / greatest(1,?-?) FROM segments
                    """, [end, trial, kind, end, end, start, end, start]).fetchone()[0]
                    assert backend._time_weighted(trial, kind, start, end) == expected
    finally:
        oracle.close()
        backend.close()


def test_occupancy_disk_full_propagates_and_rolls_back_only_uncommitted_batch(monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    directory = Path(backend.temporary.name)
    connection = backend.occupancy.db
    try:
        backend.consume((OccupancyFact("trial", "in_flight", 0, 2),))
        backend._flush_pending(force=True)
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        connection.execute(f"PRAGMA max_page_count={pages}")
        backend.consume((fact("uncommitted"),))
        with pytest.raises(sqlite3.OperationalError, match="database or disk is full"):
            backend.consume(tuple(OccupancyFact("trial", "in_flight", i, 5) for i in range(1, 4001)))
        assert connection.execute("SELECT count(*) FROM occupancy").fetchone()[0] == 1
        assert backend.db.execute("SELECT count(*) FROM turns").fetchone()[0] == 0
        assert backend._pending["occupancy"] and backend._pending["turns"]
        assert backend._time_weighted("trial", "in_flight", 0, 10) == 2
    finally:
        backend.close()
    assert not directory.exists()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_release_trial_removes_occupancy_without_losing_other_trials(monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    try:
        backend.consume((OccupancyFact("first", "in_flight", 0, 3),
                         OccupancyFact("second", "in_flight", 0, 7)))
        backend._flush_pending(force=True)
        backend.release_trial("first")
        assert backend._time_weighted("first", "in_flight", 5, 10) == 0
        assert backend._time_weighted("second", "in_flight", 5, 10) == 7
        assert backend.occupancy.db.execute("SELECT DISTINCT trial_id FROM occupancy").fetchall() == [("second",)]
    finally:
        backend.close()


def test_private_occupancy_storage_obeys_configured_temporary_directory(tmp_path):
    directory = tmp_path / "metrics-disk"
    backend = StandardMetricsBackend({"temp_directory": str(directory)}, seed=0)
    backend.open()
    try:
        database = Path(backend.occupancy.db.execute("PRAGMA database_list").fetchone()[2])
        assert database.is_relative_to(directory)
    finally:
        backend.close()
    assert not database.exists()


def test_duckdb_spill_disk_limit_propagates_and_releases_window_and_storage(monkeypatch):
    import duckdb

    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    directory = Path(backend.temporary.name)
    try:
        for offset in range(0, 100_000, 100):
            backend.consume(tuple(OccupancyFact("trial", "in_flight", i, i % 17)
                                  for i in range(offset, offset + 100)))
        backend._flush_pending(force=True)
        backend.db.execute("SET memory_limit='3MB'")
        backend.db.execute("SET max_temp_directory_size='0B'")
        with pytest.raises(duckdb.Error, match="failed to offload data block"):
            backend._time_weighted("trial", "in_flight", 0, 100_000)
        assert backend.db.execute("SELECT table_name FROM duckdb_tables() WHERE table_name='occupancy_window'").fetchall() == []
        assert backend.occupancy.db.execute("SELECT count(*) FROM occupancy").fetchone()[0] == 100_000
    finally:
        backend.close()
    assert not directory.exists()


@pytest.mark.asyncio
async def test_metrics_writer_disk_failure_signals_cancellation_and_closes_private_store(monkeypatch):
    import asyncio

    from perf_benchmark.pipeline.context import MetricsContext
    from perf_benchmark.pipeline.results.metrics import MetricsRuntime
    from perf_benchmark.runtime.cancellation import CancellationToken

    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)

    class LimitedBackend(StandardMetricsBackend):
        def open(self):
            super().open()
            self.directory = Path(self.temporary.name)
            pages = self.occupancy.db.execute("PRAGMA page_count").fetchone()[0]
            self.occupancy.db.execute(f"PRAGMA max_page_count={pages}")

    backend = LimitedBackend({}, seed=0)

    class Plugin:
        def create_backend(self, *, seed):
            return backend

    async def publish(_):
        pass

    cancellation = CancellationToken()
    runtime = await MetricsRuntime.create(
        Plugin(), MetricsContext(cancellation, 0), publish_results=publish,
        wait_for_results=lambda: asyncio.sleep(0),
    )
    collector = await runtime.open_trial(Trial(id="trial"))
    try:
        for timestamp in range(4000):
            collector.record_occupancy("in_flight", timestamp, 3)
        with pytest.raises(sqlite3.OperationalError, match="database or disk is full"):
            await runtime.writer.flush()
        assert cancellation.is_cancelled()
    finally:
        with pytest.raises(sqlite3.OperationalError, match="database or disk is full"):
            await runtime.close()
    assert not backend.directory.exists()
    assert backend.occupancy is None and backend.db is None


@pytest.mark.parametrize("days", [1, 7, 30])
@pytest.mark.parametrize("flush_before_late", [False, True])
def test_late_occupancy_stops_at_immediate_successor_despite_long_history(days, flush_before_late, monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    horizon = days * 86_400 * 1_000_000_000
    try:
        backend.consume(tuple(OccupancyFact("trial", "in_flight", at, value)
                              for at, value in [(0, 1), (2, 2), (horizon, 0)]))
        if flush_before_late:
            backend._flush_pending(force=True)
        # Previously published history, irrespective of elapsed duration.
        backend.timeline.dirty.clear()
        backend.consume((OccupancyFact("trial", "in_flight", 1, 7),))
        backend.timeline.next_publish = 0
        updated = backend.timeline.emit(backend)
        assert [series.window.start_ns for series in updated] == [0]
        point = next(p for p in updated[0].points if p.metric == "actual_in_flight_concurrency")
        assert point.value == 2.0000000004
        assert backend.timeline.emit(backend, force=True) == ()
        assert backend.timeline.last_occupancy["trial"] == (horizon, 0)
    finally:
        backend.close()


def test_equal_time_late_updates_stop_at_half_open_successor_boundary(monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    bucket = 10_000_000_000
    try:
        backend.consume(tuple(OccupancyFact("trial", "in_flight", at, value)
                              for at, value in [(0, 1), (bucket, 2), (100 * bucket, 0)]))
        backend._flush_pending(force=True)
        backend.timeline.dirty.clear()
        backend.consume((OccupancyFact("trial", "in_flight", 0, 7),
                         OccupancyFact("trial", "in_flight", 0, 9)))
        backend.timeline.next_publish = 0
        updated = backend.timeline.emit(backend)
        assert [series.window.start_ns for series in updated] == [0]
        point = next(p for p in updated[0].points if p.metric == "actual_in_flight_concurrency")
        assert point.value == 9
        assert backend.timeline.emit(backend, force=True) == ()
    finally:
        backend.close()


def test_genuinely_long_occupancy_interval_uses_compact_pending_work_and_bounded_publications(monkeypatch):
    import tracemalloc

    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    horizon = 30 * 86_400 * 1_000_000_000
    try:
        tracemalloc.start()
        backend.consume((OccupancyFact("trial", "in_flight", 0, 2),
                         OccupancyFact("trial", "in_flight", horizon, 0)))
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert peak < 2 * 1024 * 1024
        bucket = 10_000_000_000
        for offset, latest in ((0, horizon), (3, horizon - bucket)):
            backend.timeline.next_publish = 0
            published = backend.timeline.emit(backend)
            assert [series.window.start_ns for series in published] == [
                offset * bucket, (offset + 1) * bucket, (offset + 2) * bucket, latest,
            ]
            concurrency = [next(p.value for p in series.points if p.metric == "actual_in_flight_concurrency")
                           for series in published]
            assert concurrency == [2, 2, 2, None if latest == horizon else 2]
        backend.release_trial("trial")
        assert backend.timeline.emit(backend, force=True) == ()
    finally:
        if tracemalloc.is_tracing():
            tracemalloc.stop()
        backend.close()


def test_disjoint_late_occupancy_ranges_do_not_fill_unaffected_bucket_gaps(monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    bucket = 10_000_000_000
    try:
        backend.consume(tuple(OccupancyFact("trial", "in_flight", at, value) for at, value in [
            (0, 1), (2, 2), (20 * bucket + 2, 3), (100 * bucket, 0),
        ]))
        backend._flush_pending(force=True)
        backend.timeline.dirty.clear()
        backend.consume((OccupancyFact("trial", "in_flight", 20 * bucket + 1, 9),
                         OccupancyFact("trial", "in_flight", 1, 7)))
        backend.timeline.next_publish = 0
        updated = backend.timeline.emit(backend)
        assert [series.window.start_ns for series in updated] == [0, 20 * bucket]
        assert [next(p for p in series.points if p.metric == "actual_in_flight_concurrency").value
                for series in updated] == [2.0000000004, 3.0000000005]
        assert backend.timeline.emit(backend, force=True) == ()
    finally:
        backend.close()


def test_pending_successor_precedes_later_committed_state_for_late_occupancy(monkeypatch):
    monkeypatch.setattr("perf_benchmark.plugins.metrics.standard.timeline.monotonic", lambda: 0.)
    backend = StandardMetricsBackend({}, seed=0)
    backend.open()
    bucket = 10_000_000_000
    try:
        backend.consume((OccupancyFact("trial", "in_flight", 0, 1),
                         OccupancyFact("trial", "in_flight", 10 * bucket, 3)))
        backend._flush_pending(force=True)
        backend.consume((OccupancyFact("trial", "in_flight", 2, 2),))
        backend.timeline.dirty.clear()
        backend.consume((OccupancyFact("trial", "in_flight", 1, 7),))
        backend.timeline.next_publish = 0
        updated = backend.timeline.emit(backend)
        assert [series.window.start_ns for series in updated] == [0]
        assert next(p for p in updated[0].points if p.metric == "actual_in_flight_concurrency").value == 2.0000000004
        assert backend.timeline.emit(backend, force=True) == ()
    finally:
        backend.close()
