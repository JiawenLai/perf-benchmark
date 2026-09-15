from __future__ import annotations

from collections.abc import Mapping, Sequence
import logging
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import pyarrow as pa
from perf_benchmark.core.models import Metadata, MetricWindowMeasurement
from perf_benchmark.pipeline.contracts.facts import TrialFact
from perf_benchmark.pipeline.contracts.metrics import MetricUpdate, TrialMetricReport
from perf_benchmark.pipeline.contracts.results import MetricPoint, MetricWindowRecord
from perf_benchmark.pipeline.measurement import AttemptFact, SessionFact, OccupancyFact
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG, public_value
from perf_benchmark.plugins.metrics.standard.distributions import (
    REPETITION_STATISTICS,
    repetition_statistics,
)
from perf_benchmark.plugins.metrics.standard.formulas import (
    scalar,
    request_values,
    request_metrics,
    integer,
    itl_values,
)
from perf_benchmark.plugins.metrics.standard.windows import MeasurementWindow, measurement_windows
from perf_benchmark.plugins.metrics.standard.groups import grouped_metrics
from perf_benchmark.plugins.metrics.standard.timeline import Timeline
from perf_benchmark.plugins.metrics.standard.validity import assess

FORMULA_VERSION = "standard-window-v8"
REPETITION_FORMULA_VERSION = "repetition-v2"

_GOODPUT_COLUMNS = {
    "ttft": "ttft / 1000.0",
    "tpot": "tpot",
    "e2e": "e2e / 1000.0",
}
logger = logging.getLogger("perf_benchmark.metrics.standard")

_TURN_COLUMNS = (
    "trial_id",
    "turn_id",
    "session_id",
    "ordinal",
    "status",
    "offered_ns",
    "target_ns",
    "admitted_ns",
    "request_ns",
    "response_mode",
    "response_completed_ns",
    "first_ns",
    "last_ns",
    "output_event_count",
    "prompt",
    "completion",
    "cached",
    "attempts",
    "input_estimate",
    "ttft",
    "tpot",
    "e2e",
    "time_to_last_output",
    "response_drain",
    "prefill",
    "decode",
    "decode_tokens",
    "decode_ns",
    "turn_total_duration",
    "output_kind",
    "system_tokens",
    "ttft_reason",
    "tpot_reason",
    "e2e_reason",
    "event_yield",
    "acceptance_proxy",
    "event_yield_reason",
)
TURN_SCHEMA = pa.schema(
    [
        (
            name,
            pa.string()
            if name
            in {"trial_id", "turn_id", "session_id", "status", "response_mode", "output_kind",
                "ttft_reason", "tpot_reason", "e2e_reason", "event_yield_reason"}
            else pa.float64()
            if name
            in {
                "ttft",
                "tpot",
                "e2e",
                "time_to_last_output",
                "response_drain",
                "prefill",
                "decode",
                "turn_total_duration",
                "event_yield",
                "acceptance_proxy",
            }
            else pa.int64(),
        )
        for name in _TURN_COLUMNS
    ]
)
ITL_SCHEMA = pa.schema(
    [("trial_id", pa.string()), ("turn_id", pa.string()), ("value", pa.float64())]
)
ATTEMPT_SCHEMA = pa.schema(
    [
        ("trial_id", pa.string()),
        ("turn_id", pa.string()),
        ("attempt", pa.int64()),
        ("status", pa.string()),
        ("origin", pa.string()),
        ("target_ns", pa.int64()),
        ("offered_ns", pa.int64()),
        ("admitted_ns", pa.int64()),
        ("started_ns", pa.int64()),
    ]
)


def turn_row(fact, values, metrics):
    return (
        fact.trial_id,
        fact.id,
        fact.session_id,
        fact.ordinal,
        fact.status,
        fact.offered_ns,
        fact.target_ns,
        fact.admitted_ns,
        fact.request_ns,
        fact.response_mode,
        fact.response_completed_ns,
        fact.first_ns,
        fact.last_ns,
        fact.output_event_count,
        integer(fact.usage.get("prompt_tokens")),
        integer(fact.usage.get("completion_tokens")),
        integer(fact.usage.get("cached_tokens")),
        fact.attempts,
        fact.estimated_input_tokens,
        values["ttft"],
        values["tpot"],
        values["e2e"],
        values["time_to_last_output"],
        values["response_drain"],
        values["prefill_throughput"],
        values["decode_throughput"],
        values["decode_tokens"],
        values["decode_ns"],
        values["turn_total_duration"],
        fact.output_kind,
        fact.profile.system_tokens_estimate if fact.profile else None,
        *(metrics[name].unavailable_reason for name in ("ttft", "tpot", "e2e")),
        values["output_tokens_per_event_estimate"],
        values["speculative_acceptance_proxy"],
        metrics["output_tokens_per_event_estimate"].unavailable_reason,
    )


_DISTRIBUTION_SOURCES = {
    "input_tokens": "server_usage",
    "output_tokens": "server_usage",
    "ttft": "protocol_output_event",
    "tpot": "protocol_output_event+server_usage",
    "e2e": "client_clock",
    "turn_total_duration": "client_clock",
    "time_to_last_output": "response_output_clock",
    "response_drain": "client_clock",
    "prefill_throughput": "server_usage",
    "decode_throughput": "server_usage",
    "itl": "protocol_output_event",
    "output_tokens_per_event_estimate": "estimated_protocol_events",
    "speculative_acceptance_proxy": "estimated_protocol_events",
    "session_duration": "scheduler",
    "session_turns": "scheduler",
    "session_first_turn_ttft": "protocol_output_event",
    "session_subsequent_turn_ttft": "protocol_output_event",
}

_SESSION_SCHEMA = pa.schema(
    [
        ("trial_id", pa.string()),
        ("status", pa.string()),
        ("target_ns", pa.int64()),
        ("offered_ns", pa.int64()),
        ("admitted_ns", pa.int64()),
        ("started_ns", pa.int64()),
        ("finished_ns", pa.int64()),
        ("duration", pa.float64()),
        ("turns", pa.int64()),
        ("completed_turns", pa.int64()),
    ]
)
_OCCUPANCY_SCHEMA = pa.schema(
    [
        ("trial_id", pa.string()),
        ("kind", pa.string()),
        ("at_ns", pa.int64()),
        ("value", pa.int64()),
    ]
)


def _duckdb_connection(settings: Mapping, temporary: str) -> duckdb.DuckDBPyConnection:
    memory = str(settings.get("memory_limit", "512MB")).upper()
    if not re.fullmatch(r"[1-9][0-9]*(KB|MB|GB)", memory):
        raise ValueError("metrics memory_limit must use KB, MB or GB")
    path = Path(str(settings.get("temp_directory", temporary))).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    # Aggregation state is disposable; only SQLite needs durable transactions.
    # DuckDB temporary tables spill to temp_directory under memory pressure.
    connection = duckdb.connect(
        config={
            "memory_limit": memory,
            "threads": 1,
            "preserve_insertion_order": True,
            "temp_directory": str(path),
        }
    )
    connection.execute("SET enable_progress_bar = false")
    return connection


class StandardMetricsBackend:
    def __init__(self, settings: Mapping, *, seed: int) -> None:
        self.settings = settings
        self.seed = seed
        self.timeline = Timeline()
        steady = settings.get("steady", {})
        if not isinstance(steady, Mapping):
            raise ValueError("metrics steady settings must be an object")
        self.min_ratio = float(steady.get("min_ratio", 0.9))
        self.min_duration_s = float(steady.get("min_duration_s", 1.0))
        if not 0 < self.min_ratio <= 1:
            raise ValueError("steady.min_ratio must be in (0, 1]")
        if self.min_duration_s <= 0:
            raise ValueError("steady.min_duration_s must be positive")
        goodput = settings.get("goodput")
        self.goodput_rules = (
            tuple(goodput["rules"])
            if isinstance(goodput, Mapping)
            else ()
        )
        self.db: duckdb.DuckDBPyConnection | None = None
        self.temporary: TemporaryDirectory[str] | None = None
        self._pending = {
            "turns": [],
            "itl": [],
            "attempts": [],
            "sessions": [],
            "occupancy": [],
        }

    def open(self) -> None:
        self.temporary = TemporaryDirectory(prefix="perf-benchmark-metrics-")
        self.db = _duckdb_connection(self.settings, self.temporary.name)
        self.db.execute("""
            CREATE TEMP TABLE turns(
              trial_id VARCHAR, turn_id VARCHAR, session_id VARCHAR,
              ordinal BIGINT, status VARCHAR, offered_ns BIGINT,
              target_ns BIGINT, admitted_ns BIGINT,
              request_ns BIGINT, response_mode VARCHAR,
              response_completed_ns BIGINT, first_ns BIGINT, last_ns BIGINT,
              output_event_count BIGINT, prompt BIGINT, completion BIGINT,
              cached BIGINT, attempts BIGINT, input_estimate BIGINT,
              ttft DOUBLE, tpot DOUBLE, e2e DOUBLE,
              time_to_last_output DOUBLE, response_drain DOUBLE,
              prefill DOUBLE, decode DOUBLE,
              decode_tokens BIGINT, decode_ns BIGINT, turn_total_duration DOUBLE, output_kind VARCHAR,
              system_tokens BIGINT, ttft_reason VARCHAR, tpot_reason VARCHAR, e2e_reason VARCHAR,
              event_yield DOUBLE, acceptance_proxy DOUBLE, event_yield_reason VARCHAR
            );
            CREATE TEMP TABLE attempts(
              trial_id VARCHAR, turn_id VARCHAR, attempt BIGINT, status VARCHAR,
              origin VARCHAR, target_ns BIGINT, offered_ns BIGINT,
              admitted_ns BIGINT, started_ns BIGINT
            );
            CREATE TEMP TABLE itl(
              trial_id VARCHAR, turn_id VARCHAR, value DOUBLE
            );
            CREATE TEMP TABLE sessions(
              trial_id VARCHAR, status VARCHAR, target_ns BIGINT, offered_ns BIGINT,
              admitted_ns BIGINT, started_ns BIGINT,
              finished_ns BIGINT, duration DOUBLE, turns BIGINT,
              completed_turns BIGINT
            );
            CREATE TEMP TABLE occupancy(
              trial_id VARCHAR, kind VARCHAR, at_ns BIGINT, value BIGINT
            );
            CREATE TEMP TABLE trial_meta(
              trial_id VARCHAR PRIMARY KEY, comparison_id VARCHAR,
              repetition BIGINT, status VARCHAR, expected BIGINT, validity VARCHAR
            );
            CREATE TEMP TABLE trial_points(
              trial_id VARCHAR, window_name VARCHAR, metric VARCHAR,
              statistic VARCHAR, value DOUBLE, unit VARCHAR,
              availability VARCHAR, unavailable_reason VARCHAR,
              source VARCHAR
            );
        """)

    def consume(self, facts):
        turns, attempts, sessions, occupancy, intervals, output = [], [], [], [], [], []
        for fact in facts:
            if isinstance(fact, OccupancyFact):
                occupancy.append((fact.trial_id, fact.kind, fact.at_ns, fact.value))
            elif isinstance(fact, SessionFact):
                duration = (fact.completed_ns - fact.started_ns) / 1e6
                sessions.append(
                    (
                        fact.trial_id,
                        fact.status,
                        fact.target_ns,
                        fact.offered_ns,
                        fact.admitted_ns,
                        fact.started_ns,
                        fact.completed_ns,
                        duration,
                        fact.turn_count,
                        fact.succeeded_turns,
                    )
                )
                output.append(
                    MetricUpdate(
                        "session",
                        fact.id,
                        {
                            "session_duration": scalar(
                                METRIC_CATALOG["session_duration"], duration, source="scheduler"
                            ),
                            "session_turns": scalar(
                                METRIC_CATALOG["session_turns"],
                                fact.turn_count,
                                source="scheduler",
                            ),
                        },
                    )
                )
            else:
                values = request_values(fact)
                metrics = request_metrics(fact, values)
                if isinstance(fact, AttemptFact):
                    metrics.pop("turn_total_duration")
                    attempts.append(
                        (
                            fact.trial_id,
                            fact.id,
                            fact.attempts,
                            fact.status,
                            fact.error_origin,
                            fact.target_ns,
                            fact.offered_ns,
                            fact.admitted_ns,
                            fact.request_ns,
                        )
                    )
                    output.append(MetricUpdate("attempt", fact.id, metrics, fact.attempts))
                else:
                    turns.append(turn_row(fact, values, metrics))
                    intervals.extend(
                        (fact.trial_id, fact.id, value) for value in itl_values(fact)
                    )
                    output.append(MetricUpdate("turn", fact.id, metrics))
        for table, rows in (
            ("turns", turns),
            ("itl", intervals),
            ("attempts", attempts),
            ("sessions", sessions),
            ("occupancy", occupancy),
        ):
            self._pending[table].extend(rows)
        self._flush_pending()
        self.timeline.observe(facts)
        return (*output, *self.timeline.emit(self))

    def _flush_pending(self, *, force=False):
        assert self.db is not None
        schemas = {
            "turns": (TURN_SCHEMA, 1000),
            "itl": (ITL_SCHEMA, 10000),
            "attempts": (ATTEMPT_SCHEMA, 1000),
            "sessions": (_SESSION_SCHEMA, 1000),
            "occupancy": (_OCCUPANCY_SCHEMA, 4000),
        }
        ready = [
            (table, rows, schema)
            for table, rows in self._pending.items()
            for schema, threshold in (schemas[table],)
            if rows and (force or len(rows) >= threshold)
        ]
        if not ready:
            return
        self.db.begin()
        try:
            for table, rows, schema in ready:
                self._append(table, rows, schema)
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        for _, rows, _ in ready:
            rows.clear()

    def _append(self, table, rows, schema):
        assert self.db is not None
        self.db.register("batch_facts", _arrow_table(rows, schema))
        try:
            self.db.execute(f"INSERT INTO {table} SELECT * FROM batch_facts")
        finally:
            self.db.unregister("batch_facts")

    def finalize_trial(self, fact: TrialFact) -> TrialMetricReport:
        assert self.db is not None
        self._flush_pending(force=True)
        trial_id = fact.trial_id
        target = fact.load_profile.target_concurrency
        raw_bounds = self._one(
            "SELECT min(start_ns), max(end_ns) FROM ("
            "SELECT coalesce(offered_ns,request_ns,response_completed_ns) start_ns, "
            "coalesce(response_completed_ns,request_ns,offered_ns) end_ns "
            "FROM turns WHERE trial_id=? UNION ALL "
            "SELECT coalesce(target_ns,offered_ns,admitted_ns,started_ns), "
            "coalesce(finished_ns,started_ns,admitted_ns,offered_ns) "
            "FROM sessions WHERE trial_id=? UNION ALL "
            "SELECT coalesce(target_ns,offered_ns,admitted_ns,started_ns), "
            "coalesce(started_ns,admitted_ns,offered_ns,target_ns) "
            "FROM attempts WHERE trial_id=?)",
            [trial_id, trial_id, trial_id],
        )
        bounds = (
            int(raw_bounds[0]) if raw_bounds[0] is not None else None,
            int(raw_bounds[1]) + 1 if raw_bounds[1] is not None else None,
        )
        occupancy = [
            (int(row[0]), int(row[1]))
            for row in self.db.execute(
                "SELECT at_ns,value FROM occupancy "
                "WHERE trial_id=? AND kind='in_flight' ORDER BY at_ns",
                [trial_id],
            ).fetchall()
        ]
        windows, window_diagnostics = measurement_windows(
            bounds,
            occupancy,
            target,
            min_ratio=self.min_ratio,
            min_duration_s=self.min_duration_s,
        )
        points: list[MetricPoint] = []
        window_rows: list[MetricWindowRecord] = []
        self._window_diagnostics: dict[str, dict[str, int]] = {}
        for window in windows:
            window_rows.append(
                {
                    "window": window.name,
                    "start_ns": window.start_ns,
                    "end_ns": window.end_ns,
                    "duration_s": window.duration_s,
                    "availability": "available" if window.available else "unavailable",
                    "unavailable_reason": window.unavailable_reason,
                }
            )
            points.extend(self._window_points(trial_id, window, target, fact))
        validity = assess(self, fact, points, windows)
        self.db.execute(
            "INSERT OR REPLACE INTO trial_meta VALUES (?, ?, ?, ?, ?, ?)",
            [
                trial_id,
                fact.comparison.group_id if fact.comparison is not None else None,
                fact.repetition.index,
                validity.execution_status,
                fact.repetition.expected,
                validity.status,
            ],
        )
        self.db.execute("DELETE FROM trial_points WHERE trial_id=?", [trial_id])
        self.db.executemany(
            "INSERT INTO trial_points VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    point.scope_id,
                    point.window,
                    point.metric,
                    point.statistic,
                    point.value,
                    point.unit,
                    point.availability,
                    point.unavailable_reason,
                    point.source,
                )
                for point in points
            ],
        )
        offered, admitted, succeeded, failed, cancelled = self._one(
            "SELECT count(*), count(*) FILTER (request_ns IS NOT NULL), "
            "count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed'), "
            "count(*) FILTER (status='cancelled') "
            "FROM turns WHERE trial_id=?",
            [trial_id],
        )
        diagnostics: Metadata = {
            **window_diagnostics,
            "itl_contract": "output_event_interval",
            "window_cohorts": {name: {**values} for name, values in self._window_diagnostics.items()},
        }
        counts = {
            "offered": int(offered), "admitted": int(admitted),
            "succeeded": int(succeeded), "failed": int(failed), "cancelled": int(cancelled),
        }
        overall = {
            (p.metric, p.statistic): p.value
            for p in points
            if p.window == "overall" and p.availability == "available"
        }
        logger.info(
            "trial_id=%s workload_rps=%s ttft_p95_s=%s tpot_p95_ms=%s",
            trial_id,
            overall.get(("workload_rps", "value")),
            overall.get(("ttft", "p95")),
            overall.get(("tpot", "p95")),
        )
        series = self.timeline.emit(self, force=True, final_trial=fact.trial_id)
        return TrialMetricReport(
            (*points, *(point for bucket in series for point in bucket.points)),
            (*tuple(MetricWindowMeasurement(**row) for row in window_rows), *(bucket.window for bucket in series)),
            counts,
            diagnostics,
            grouped_metrics(self.db, trial_id, windows, FORMULA_VERSION),
            validity,
        )

    def release_trial(self, trial_id: str) -> None:
        self.timeline.release(trial_id)
        assert self.db is not None
        for rows in self._pending.values():
            rows[:] = (row for row in rows if row[0] != trial_id)
        for table in (
            "itl",
            "attempts",
            "turns",
            "sessions",
            "occupancy",
        ):
            self.db.execute(f"DELETE FROM {table} WHERE trial_id=?", [trial_id])

    def finalize_run(
        self,
        run_id: str,
    ) -> tuple[MetricPoint, ...]:
        assert self.db is not None
        groups = self.db.execute("""
            SELECT comparison_id, max(expected), count(*),
                   count(*) FILTER (WHERE status='succeeded' AND validity='pass')
            FROM trial_meta WHERE comparison_id IS NOT NULL
            GROUP BY comparison_id ORDER BY min(trial_id)
        """).fetchall()
        output: list[MetricPoint] = []
        for point_id, expected, trial_count, valid_count in groups:
            if expected <= 1:
                continue
            identities = self.db.execute(
                """
                SELECT p.window_name, p.metric, p.statistic, p.unit,
                       list(p.value ORDER BY p.rowid) FILTER (
                           WHERE m.status='succeeded' AND m.validity='pass' AND p.availability='available'
                             AND p.value IS NOT NULL
                       )
                FROM trial_points p JOIN trial_meta m USING(trial_id)
                WHERE m.comparison_id=?
                GROUP BY p.window_name, p.metric, p.statistic, p.unit
                ORDER BY p.window_name, p.metric, p.statistic
            """,
                [point_id],
            ).fetchall()
            for window, metric, statistic, unit, samples in identities:
                values = samples or []
                available = len(values) == expected
                summaries = (
                    repetition_statistics(
                        values,
                        f"{point_id}:{window}:{metric}:{statistic}",
                        seed=self.seed,
                    )
                    if available
                    else {name: None for name in REPETITION_STATISTICS}
                )
                for name in REPETITION_STATISTICS:
                    output.append(
                        MetricPoint(
                            "comparison",
                            str(point_id),
                            str(window),
                            str(metric),
                            f"{statistic}_{name}",
                            summaries[name],
                            "ratio" if name == "cv" else str(unit),
                            REPETITION_FORMULA_VERSION,
                            "available" if available and summaries[name] is not None else "unavailable",
                            None if available and summaries[name] is not None else "insufficient_repetitions" if expected < 2 else "insufficient_metric_samples",
                            "repetition",
                            len(values),
                            expected,
                            expected - len(values),
                        )
                    )
            qualified = trial_count == expected and valid_count == expected
            for metric, value, unit in (
                ("repetition_valid", valid_count, "repetitions"),
                ("repetition_expected", expected, "repetitions"),
                ("repetition_failed", expected - valid_count, "repetitions"),
                ("repetition_qualified", int(qualified), "boolean"),
            ):
                output.append(
                    MetricPoint(
                        "comparison",
                        str(point_id),
                        "overall",
                        metric,
                        "value",
                        float(value),
                        unit,
                        REPETITION_FORMULA_VERSION,
                        "available",
                        None,
                        "repetition",
                        valid_count,
                        expected,
                        expected - valid_count,
                    )
                )
        return tuple(output)

    def _window_points(
        self,
        trial_id: str,
        window: MeasurementWindow,
        target: int | None,
        fact: TrialFact,
    ) -> list[MetricPoint]:
        if not window.available:
            return [
                self._point(
                    trial_id,
                    window.name,
                    metric,
                    statistic,
                    None,
                    "unavailable",
                    window.unavailable_reason,
                    None,
                )
                for metric, definition in METRIC_CATALOG.items()
                for statistic in definition.statistics
            ]
        start, end = window.start_ns, window.end_ns
        if start is None or end is None:
            raise RuntimeError("available metric window has no bounds")
        duration = (end - start) / 1e9
        params = [trial_id, start, end]
        offered_where = "trial_id=? AND offered_ns>=? AND offered_ns<?"
        started_where = "trial_id=? AND request_ns>=? AND request_ns<?"
        completed_where = "trial_id=? AND response_completed_ns>=? AND response_completed_ns<?"
        offered = self._one(f"SELECT count(*) FROM turns WHERE {offered_where}", params)[0]
        admitted, succeeded, failed, cancelled, attempts, crossed = self._one(
            "SELECT count(*), count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed'), "
            "count(*) FILTER (status='cancelled'), coalesce(sum(attempts),0), "
            "count(*) FILTER (response_completed_ns IS NOT NULL AND "
            "(response_completed_ns<? OR response_completed_ns>=?)) "
            f"FROM turns WHERE {started_where}",
            [start, end, *params],
        )
        completed, completed_succeeded = self._one(
            "SELECT count(*), count(*) FILTER (status='succeeded') "
            "FROM turns WHERE "
            f"{completed_where}",
            params,
        )
        session_started_where = "trial_id=? AND started_ns>=? AND started_ns<?"
        session_completed_where = "trial_id=? AND finished_ns>=? AND finished_ns<?"
        session_started = self._one(
            "SELECT count(*), count(*) FILTER (status='succeeded'), "
            "coalesce(sum(turns),0), coalesce(sum(completed_turns),0), "
            "count(*) FILTER (completed_turns < turns) FROM sessions WHERE "
            f"{session_started_where}",
            params,
        )
        sessions_started, started_sessions_succeeded = session_started[:2]
        expected_turns, completed_turns, incomplete_sessions = session_started[2:]
        sessions_completed, sessions_failed = self._one(
            "SELECT count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed') FROM sessions WHERE "
            f"{session_completed_where}",
            params,
        )
        points: list[MetricPoint] = []

        def add_scalar(
            name: str,
            value,
            source: str = "measurement",
            reason: str = "not_observed",
        ) -> None:
            available = value is not None and _finite(value)
            points.append(
                self._point(
                    trial_id,
                    window.name,
                    name,
                    "value",
                    value if available else None,
                    "available" if available else "unavailable",
                    None if available else reason,
                    source if available else None,
                    valid=(admitted if name in {"success_rate", "cancellation_rate", "goodput_qualified", "goodput_rate", "goodput_percentage"}
                           else completed_succeeded if name == "workload_rps"
                           else sessions_started if name == "session_success_rate" else None),
                    expected=(admitted if name in {"success_rate", "cancellation_rate", "goodput_qualified", "goodput_rate", "goodput_percentage"}
                              else completed_succeeded if name == "workload_rps"
                              else sessions_started if name == "session_success_rate" else None),
                    missing=(0 if name in {"success_rate", "cancellation_rate", "goodput_qualified", "goodput_rate", "goodput_percentage", "workload_rps", "session_success_rate"} else None),
                )
            )

        attempt_count, failed_attempts, cancelled_attempts, policy_cancelled = self._one(
            "SELECT count(*), count(*) FILTER (status='failed'), "
            "count(*) FILTER (status='cancelled'), "
            "count(*) FILTER (status='cancelled' AND origin='scenario') "
            "FROM attempts WHERE trial_id=? AND started_ns>=? AND started_ns<?",
            params,
        )
        request_rate, scheduler_lag, scheduler_lag_max, request_queue_delay = self._one(
            "SELECT CASE WHEN count(*)>1 AND max(admitted_ns)>min(admitted_ns) "
            "THEN (count(*)-1)*1000000000.0/(max(admitted_ns)-min(admitted_ns)) END, "
            "avg(offered_ns-target_ns)/1000000.0, "
            "max(offered_ns-target_ns)/1000000.0, "
            "avg(admitted_ns-offered_ns)/1000000.0 FROM attempts "
            "WHERE trial_id=? AND admitted_ns>=? AND admitted_ns<?",
            params,
        )
        session_queue_delay = self._one(
            "SELECT avg(admitted_ns-offered_ns)/1000000.0 FROM sessions "
            "WHERE trial_id=? AND admitted_ns>=? AND admitted_ns<?",
            params,
        )[0]
        session_rate = self._one(
            "SELECT CASE WHEN count(*)>1 AND max(offered_ns)>min(offered_ns) "
            "THEN (count(*)-1)*1000000000.0/(max(offered_ns)-min(offered_ns)) END "
            "FROM sessions "
            "WHERE trial_id=? AND offered_ns>=? AND offered_ns<?",
            params,
        )[0]
        scalar_values = {
            "offered": offered,
            "admitted": admitted,
            "succeeded": succeeded,
            "failed": failed,
            "cancelled": cancelled,
            "cancellation_rate": cancelled / admitted if admitted else 0.0,
            "policy_cancelled": policy_cancelled,
            "policy_cancellation_rate": policy_cancelled / attempt_count if attempt_count else 0.0,
            "rejected": 0,
            "expired": 0,
            "success_rate": succeeded / admitted if admitted else 0.0,
            "workload_rps": completed_succeeded / duration,
            "target_concurrency": target,
            "attempts": attempts,
            "retries": max(0, attempts - admitted),
            "failed_attempts": failed_attempts,
            "cancelled_attempts": cancelled_attempts,
            "successful_concurrency": self._successful_concurrency(trial_id, start, end),
            "actual_in_flight_concurrency": self._time_weighted(trial_id, "in_flight", start, end),
            "actual_active_sessions": self._time_weighted(trial_id, "active_sessions", start, end),
            "reserved_sessions": self._time_weighted(trial_id, "reserved_sessions", start, end),
            "sessions_started": sessions_started,
            "sessions_completed": sessions_completed,
            "sessions_failed": sessions_failed,
            "session_completed_turns_total": completed_turns,
            "session_expected_turns_total": expected_turns,
            "session_incomplete_count": incomplete_sessions,
            "target_session_rate": fact.load_profile.target_session_rate,
            "actual_session_rate": session_rate,
            "target_request_rate": fact.load_profile.target_request_rate,
            "actual_request_rate": request_rate,
            "scheduler_lag": scheduler_lag,
            "scheduler_lag_max": scheduler_lag_max,
            "window_duration": duration,
            "session_queue_delay": session_queue_delay,
            "request_queue_delay": request_queue_delay,
            "session_pending_depth": self._time_weighted(
                trial_id, "session_pending", start, end
            ),
            "request_pending_depth": self._time_weighted(
                trial_id, "request_pending", start, end
            ),
            "drain_duration": fact.scheduling.drain_duration_ms,
            "partial_sessions": incomplete_sessions,
            "demand_limited": int(fact.scheduling.demand_limited),
            "session_success_rate": (
                started_sessions_succeeded / sessions_started if sessions_started else 0.0
            ),
        }
        for name, value in scalar_values.items():
            add_scalar(
                name,
                value,
                reason=(
                    "unbounded_by_scheduler"
                    if name == "target_concurrency" and target is None
                    else "closed_loop"
                    if name in {"target_session_rate", "target_request_rate"} and value is None
                    else "insufficient_arrivals"
                    if name in {"actual_session_rate", "actual_request_rate"} and value is None
                    else "not_observed"
                ),
            )
        active_target = fact.load_profile.max_active_sessions
        add_scalar(
            "target_active_sessions",
            active_target,
            reason="unbounded_by_scheduler" if active_target is None else "not_observed",
        )

        prompt_completed = self._usage_totals(
            completed_where, params, "prompt", int(completed_succeeded)
        )
        completion_completed = self._usage_totals(
            completed_where, params, "completion", int(completed_succeeded)
        )
        prompt_started = self._usage_totals(started_where, params, "prompt", int(succeeded))
        completion_started = self._usage_totals(started_where, params, "completion", int(succeeded))
        self._add_token_scalars(
            points,
            trial_id,
            window.name,
            duration,
            prompt_completed,
            completion_completed,
            int(completed_succeeded),
            prompt_started,
            completion_started,
            int(succeeded),
        )
        points.extend(
            self._cache_points(
                trial_id,
                window.name,
                completed_where,
                params,
                duration,
                int(completed_succeeded),
            )
        )
        goodput_qualified = goodput_missing = None
        if self.goodput_rules:
            predicates = []
            thresholds = []
            missing = []
            for rule in self.goodput_rules:
                column = _GOODPUT_COLUMNS[str(rule["metric"])]
                predicates.append(
                    f"({column}) {'<=' if rule['op'] == 'le' else '>='} ?"
                )
                thresholds.append(float(rule["threshold"]))
                missing.append(f"({column}) IS NULL")
            goodput_qualified = int(
                self._one(
                    "SELECT count(*) FROM turns WHERE "
                    f"{started_where} AND status='succeeded' AND "
                    + " AND ".join(predicates),
                    [*params, *thresholds],
                )[0]
            )
            goodput_missing = int(
                self._one(
                    "SELECT count(*) FROM turns WHERE "
                    f"{started_where} AND status='succeeded' AND ("
                    + " OR ".join(missing)
                    + ")",
                    params,
                )[0]
            )
            add_scalar("goodput_qualified", goodput_qualified, "goodput_slo")
            add_scalar("goodput_rate", goodput_qualified / duration, "goodput_slo")
            add_scalar(
                "goodput_percentage",
                goodput_qualified / admitted if admitted else 0.0,
                "goodput_slo",
            )
        else:
            for name in ("goodput_qualified", "goodput_rate", "goodput_percentage"):
                points.append(
                    self._point(
                        trial_id,
                        window.name,
                        name,
                        "value",
                        None,
                        "unavailable",
                        "slo_not_configured",
                        None,
                    )
                )

        points.extend(
            self._distribution_points(
                trial_id,
                window.name,
                start,
                end,
                succeeded,
                sessions_started,
            )
        )
        diagnostics = {
            "offered": int(offered),
            "started": int(admitted),
            "completed": int(completed),
            "latency_eligible": int(succeeded),
            "latency_missing": max(
                0,
                int(succeeded)
                - int(
                    self._one(
                        "SELECT count(e2e) FROM turns WHERE "
                        f"{started_where} AND status='succeeded'",
                        params,
                    )[0]
                ),
            ),
            "cross_window_completions": int(crossed),
        }
        if self.goodput_rules:
            assert goodput_qualified is not None and goodput_missing is not None
            diagnostics.update(
                goodput_denominator=int(admitted),
                goodput_qualified=goodput_qualified,
                goodput_missing_required_metric=goodput_missing,
            )
        self._window_diagnostics[window.name] = diagnostics
        return points

    def _distribution_points(self, trial_id, window, start, end, succeeded, sessions_started, *, request_only=False):
        # One ranked aggregate over the latency/usage/session families. Cohorts stay
        # separate: request start for Turn statistics, Session start for Session stats.
        assert self.db is not None
        source = ("SELECT *, ordinal AS first_ordinal FROM turns WHERE trial_id=? "
                  "AND request_ns>=? AND request_ns<?" if request_only else
                  "SELECT *, min(ordinal) OVER (PARTITION BY session_id) AS first_ordinal "
                  "FROM turns WHERE trial_id=?")
        parameters = [trial_id, start, end] if request_only else [trial_id]
        rows = self.db.execute(
            f"""
            WITH trial AS (
                {source}
            ), cohort AS (
                SELECT * FROM trial WHERE request_ns>=? AND request_ns<? AND status='succeeded'
            ), samples AS (
                SELECT unnest(['input_tokens','output_tokens','ttft','tpot','e2e',
                               'time_to_last_output','response_drain',
                               'prefill_throughput','decode_throughput','turn_total_duration',
                               'output_tokens_per_event_estimate','speculative_acceptance_proxy']) AS metric,
                       unnest([prompt,completion,ttft,tpot,e2e,time_to_last_output,
                               response_drain,prefill,decode,turn_total_duration,event_yield,acceptance_proxy]) AS value FROM cohort
                UNION ALL
                SELECT 'itl', i.value FROM itl i JOIN cohort t USING(trial_id,turn_id)
                UNION ALL
                SELECT unnest(['session_duration','session_turns']), unnest([duration,turns])
                FROM sessions WHERE trial_id=? AND started_ns>=? AND started_ns<?
                UNION ALL
                SELECT CASE WHEN ordinal=first_ordinal THEN 'session_first_turn_ttft'
                            ELSE 'session_subsequent_turn_ttft' END, ttft
                FROM cohort WHERE session_id IS NOT NULL
            ), ranked AS (
                SELECT *, row_number() OVER (PARTITION BY metric ORDER BY value) AS rn,
                          count(*) OVER (PARTITION BY metric) AS n
                FROM samples WHERE value IS NOT NULL
            )
            SELECT metric, count(*), avg(value), stddev_samp(value), min(value), max(value),
                   quantile_disc(value, [0.01,0.05,0.10,0.50,0.90,0.95,0.99]),
                   avg(value) FILTER (WHERE rn>floor(n*0.1) AND rn<=n-floor(n*0.1)),
                   count(*) FILTER (WHERE value>0), sum(1.0/value) FILTER (WHERE value>0)
            FROM ranked GROUP BY metric
        """,
            [*parameters, start, end, trial_id, start, end],
        ).fetchall()
        by_name = {row[0]: row[1:] for row in rows}
        facts = self._one(
            """
            SELECT count(*), count(*) FILTER (response_mode='stream'),
                   count(first_ns), count(*) FILTER (output_event_count>=2),
                   count(completion), count(*) FILTER (completion>1),
                   count(*) FILTER (last_ns>first_ns), count(prompt),
                   sum(decode_ns) FILTER (decode_tokens>0 AND decode_ns IS NOT NULL)
                     /1000000.0/sum(decode_tokens) FILTER (decode_tokens>0 AND decode_ns IS NOT NULL),
                   sum(prefill*prompt) FILTER (prompt>0 AND prefill IS NOT NULL)
                     /sum(prompt) FILTER (prompt>0 AND prefill IS NOT NULL),
                   sum(decode*decode_tokens) FILTER (decode_tokens>0 AND decode IS NOT NULL)
                     /sum(decode_tokens) FILTER (decode_tokens>0 AND decode IS NOT NULL),
                   count(*) FILTER (output_kind='text')
            FROM turns WHERE trial_id=? AND request_ns>=? AND request_ns<? AND status='succeeded'
        """,
            [trial_id, start, end],
        )
        weighted = dict(zip(("tpot", "prefill_throughput", "decode_throughput"), facts[8:11]))
        output = []
        for name, source in _DISTRIBUTION_SOURCES.items():
            eligible = (
                sessions_started
                if name in {"session_duration", "session_turns", "session_first_turn_ttft"}
                else max(0, succeeded - sessions_started)
                if name == "session_subsequent_turn_ttft"
                else succeeded
            )
            row = by_name.get(name)
            count = row[0] if row else 0
            definition = METRIC_CATALOG[name]
            stats: dict[str, tuple[float | None, str | None]] = {"n": (count, None), "eligible_n": (eligible, None)}
            if row:
                stats.update(
                    {
                        "am": (row[1], None),
                        "std": (row[2], "insufficient_samples"),
                        "min": (row[3], None),
                        "max": (row[4], None),
                        "tm": (row[6], None),
                        **{
                            key: (value, None)
                            for key, value in zip(
                                ("p1", "p5", "p10", "p50", "p90", "p95", "p99"), row[5]
                            )
                        },
                    }
                )
                if "hm" in definition.statistics:
                    positive, reciprocal = row[7:9]
                    stats["hm"] = (
                        positive / reciprocal if positive == count and reciprocal else None,
                        "non_positive_samples",
                    )
                if "twm" in definition.statistics:
                    stats["twm"] = (weighted[name], "insufficient_weight")
            reason = self._metric_empty_reason(name, facts[:8])
            if not row and name in {"output_tokens_per_event_estimate", "speculative_acceptance_proxy"}:
                reason = self._one(
                    "SELECT CASE WHEN count(DISTINCT event_yield_reason)=1 THEN min(event_yield_reason) "
                    "ELSE 'no_eligible_samples' END FROM turns WHERE trial_id=? AND request_ns>=? "
                    "AND request_ns<? AND status='succeeded'", [trial_id, start, end],
                )[0] if succeeded else "no_samples"
            if (
                facts[0]
                and not facts[11]
                and name
                in {
                    "ttft",
                    "tpot",
                    "itl",
                    "prefill_throughput",
                    "decode_throughput",
                    "session_first_turn_ttft",
                    "session_subsequent_turn_ttft",
                }
            ):
                reason = "non_text_output"
            for statistic in definition.statistics:
                value, unavailable = stats.get(statistic, (None, reason))
                available = value is not None and _finite(value)
                output.append(
                    self._point(
                        trial_id,
                        window,
                        name,
                        statistic,
                        value if available else None,
                        "available" if available else "unavailable",
                        None if available else unavailable,
                        source,
                        count,
                        eligible,
                        max(0, eligible - count),
                    )
                )
        return output

    def _usage_totals(
        self,
        where: str,
        params: Sequence[object],
        column: str,
        succeeded: int,
    ) -> tuple[int | None, int]:
        total, observed = self._one(
            f"SELECT sum({column}), count({column}) FROM turns "
            f"WHERE {where} AND status='succeeded'",
            params,
        )
        if succeeded == 0:
            return 0, 0
        return (int(total) if total is not None else None, int(observed))

    def _add_token_scalars(
        self,
        points: list[MetricPoint],
        trial_id: str,
        window: str,
        duration: float,
        prompt: tuple[int | None, int],
        completion: tuple[int | None, int],
        completed_succeeded: int,
        started_prompt: tuple[int | None, int],
        started_completion: tuple[int | None, int],
        started_succeeded: int,
    ) -> None:
        prompt_total, prompt_n = prompt
        completion_total, completion_n = completion
        started_prompt_total, started_prompt_n = started_prompt
        started_completion_total, started_completion_n = started_completion
        values = {
            "total_prompt_tokens": prompt_total,
            "total_completion_tokens": completion_total,
            "mean_input_tokens": (
                started_prompt_total / started_succeeded
                if started_succeeded
                and started_prompt_n == started_succeeded
                and started_prompt_total is not None
                else 0.0
                if not started_succeeded
                else None
            ),
            "mean_output_tokens": (
                started_completion_total / started_succeeded
                if started_succeeded
                and started_completion_n == started_succeeded
                and started_completion_total is not None
                else 0.0
                if not started_succeeded
                else None
            ),
            "workload_prompt": (
                prompt_total / duration
                if prompt_n == completed_succeeded and prompt_total is not None
                else None
            ),
            "workload_completion": (
                completion_total / duration
                if completion_n == completed_succeeded and completion_total is not None
                else None
            ),
            "workload_total": (
                (prompt_total + completion_total) / duration
                if prompt_n == completed_succeeded
                and completion_n == completed_succeeded
                and prompt_total is not None
                and completion_total is not None
                else None
            ),
        }
        for name, value in values.items():
            available = value is not None
            points.append(
                self._point(
                    trial_id,
                    window,
                    name,
                    "value",
                    value,
                    "available" if available else "unavailable",
                    None if available else "usage_not_reported",
                    "server_usage" if available else None,
                )
            )

    def _cache_points(
        self,
        trial_id: str,
        window: str,
        where: str,
        params: Sequence[object],
        duration: float,
        succeeded: int,
    ) -> list[MetricPoint]:
        observable, hits, cached, prompt = self._one(
            "SELECT count(cached), count(*) FILTER (cached>0), "
            "sum(cached), sum(prompt) FILTER (cached IS NOT NULL) "
            f"FROM turns WHERE {where} AND status='succeeded'",
            params,
        )
        observation_rate = observable / succeeded if succeeded else 0.0
        values = {
            "token_cache_observable_requests": observable,
            "token_cache_observation_rate": observation_rate,
        }
        output = [
            self._point(trial_id, window, name, "value", value, "available", None, "server_usage")
            for name, value in values.items()
        ]
        fully_observed = succeeded == 0 or observable == succeeded
        if fully_observed:
            cached = int(cached or 0)
            prompt = int(prompt or 0)
            new_prompt = max(prompt - cached, 0)
            cache_values = {
                "total_cached_tokens": cached,
                "total_new_prompt_tokens": new_prompt,
                "token_cache_hit_requests": int(hits),
                "token_cache_request_hit_rate": hits / observable if observable else 0.0,
                "token_cache_token_hit_rate": cached / prompt if prompt else 0.0,
                "workload_cached_prompt": cached / duration,
                "workload_new_prompt": new_prompt / duration,
            }
            for name, value in cache_values.items():
                output.append(
                    self._point(
                        trial_id, window, name, "value", value, "available", None, "server_usage"
                    )
                )
        else:
            reason = "usage_not_reported" if not observable else "partial_usage"
            for name in (
                "total_cached_tokens",
                "total_new_prompt_tokens",
                "token_cache_hit_requests",
                "token_cache_request_hit_rate",
                "token_cache_token_hit_rate",
                "workload_cached_prompt",
                "workload_new_prompt",
            ):
                output.append(
                    self._point(trial_id, window, name, "value", None, "unavailable", reason, None)
                )
        return output

    def _successful_concurrency(
        self,
        trial_id: str,
        start: int,
        end: int,
    ) -> float:
        total = self._one(
            "SELECT coalesce(sum(greatest(0, "
            "least(response_completed_ns,?)-greatest(request_ns,?))),0) "
            "FROM turns "
            "WHERE trial_id=? AND status='succeeded' "
            "AND request_ns<? AND response_completed_ns>?",
            [end, start, trial_id, end, start],
        )[0]
        return float(total) / max(1, end - start)

    @staticmethod
    def _metric_empty_reason(name: str, row: Sequence[int]) -> str:
        if name not in {
            "ttft",
            "tpot",
            "itl",
            "response_drain",
            "prefill_throughput",
            "decode_throughput",
            "session_first_turn_ttft",
            "session_subsequent_turn_ttft",
        }:
            return "no_samples"
        eligible, streaming, first, event_pairs = map(int, row[:4])
        usage, multi_token, progressing, prompt = map(int, row[4:])
        if not eligible:
            return "no_samples"
        if not streaming:
            return "non_streaming_response"
        if name in {
            "ttft",
            "prefill_throughput",
            "session_first_turn_ttft",
            "session_subsequent_turn_ttft",
        }:
            if not first:
                return "no_output_events"
            if name == "prefill_throughput" and not prompt:
                return "usage_not_reported"
            return "no_samples"
        if name == "response_drain":
            return "no_output_events" if not first else "no_samples"
        if not event_pairs:
            return "insufficient_output_events"
        if name == "itl":
            return "no_samples"
        if not usage:
            return "usage_not_reported"
        if not multi_token:
            return "insufficient_output_tokens"
        if not progressing:
            return "decode_interval_not_observable"
        return "no_samples"

    def _time_weighted(
        self,
        trial_id: str,
        kind: str,
        start: int,
        end: int,
    ) -> float:
        return self._one(
            """
            SELECT coalesce(sum(value::HUGEINT * greatest(
                0, least(next_ns, ?)-greatest(at_ns, ?)
            )), 0) / greatest(1, ?-?)
            FROM (
                SELECT at_ns, value, lead(at_ns, 1, ?) OVER (ORDER BY at_ns, rowid) AS next_ns
                FROM occupancy WHERE trial_id=? AND kind=? AND at_ns<=?
            )
        """,
            [end, start, end, start, end, trial_id, kind, end],
        )[0]

    def _one(
        self,
        query: str,
        params: Sequence[object] = (),
    ) -> tuple[Any, ...]:
        assert self.db is not None
        row = self.db.execute(query, params).fetchone()
        if row is None:
            raise RuntimeError("metrics aggregate query returned no row")
        return row

    @staticmethod
    def _point(
        scope_id: str,
        window: str,
        metric: str,
        statistic: str,
        value,
        availability: str,
        reason: str | None,
        source: str | None,
        valid: int | None = None,
        expected: int | None = None,
        missing: int | None = None,
    ) -> MetricPoint:
        return MetricPoint(
            "trial",
            scope_id,
            window,
            metric,
            statistic,
            public_value(METRIC_CATALOG[metric], statistic, float(value)) if value is not None else None,
            "samples" if statistic in {"n", "eligible_n"} else METRIC_CATALOG[metric].unit,
            FORMULA_VERSION,
            availability,
            reason,
            source,
            valid,
            expected,
            missing,
        )

    def close(self) -> None:
        if self.db is not None:
            self.db.close()
        if self.temporary is not None:
            self.temporary.cleanup()
            self.temporary = None


def _arrow_table(rows, schema):
    return pa.Table.from_arrays(
        [pa.array(column, type=field.type) for column, field in zip(zip(*rows), schema)],
        schema=schema,
    )


def _finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False
