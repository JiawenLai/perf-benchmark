from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
import logging
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import pyarrow as pa
from perf_benchmark.core.lifecycle import METRICS_CALCULATED
from perf_benchmark.core.models import (
    LifecycleMeasurements,
    Metadata,
    MetricWindowMeasurement,
    RequestMeasurements,
    Run,
    Session,
    Trial,
    Turn,
    TurnMeasurements,
)
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import (
    ComputedResultBatch,
    ComputedAttemptResult,
    ComputedSessionResult,
    ComputedTurnResult,
    MetricPoint,
    ResultPublisher,
)
from perf_benchmark.pipeline.measurement import OutputEventSample, ResponseTrace
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.distributions import (
    REPETITION_STATISTICS,
    repetition_statistics,
)
from perf_benchmark.plugins.metrics.standard.formulas import scalar
from perf_benchmark.plugins.metrics.standard.windows import (
    MeasurementWindow,
    measurement_windows,
)

FORMULA_VERSION = "standard-window-v3"
REPETITION_FORMULA_VERSION = "repetition-v1"
logger = logging.getLogger("perf_benchmark.metrics.standard")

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
    "session_duration": "scheduler",
    "session_turns": "scheduler",
    "session_first_turn_ttft": "protocol_output_event",
    "session_subsequent_turn_ttft": "protocol_output_event",
}

_SESSION_SCHEMA = pa.schema(
    [
        ("trial_id", pa.string()),
        ("status", pa.string()),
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


def _duckdb_connection(settings: dict, temporary: str) -> duckdb.DuckDBPyConnection:
    memory = str(settings.get("memory_limit", "512MB")).upper()
    if not re.fullmatch(r"[1-9][0-9]*(KB|MB|GB)", memory):
        raise ValueError("metrics memory_limit must use KB, MB or GB")
    path = Path(str(settings.get("temp_directory", temporary))).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    # Aggregation state is disposable; only SQLite needs durable transactions.
    # DuckDB temporary tables spill to temp_directory under memory pressure.
    return duckdb.connect(
        config={
            "memory_limit": memory,
            "threads": 1,
            "preserve_insertion_order": True,
            "temp_directory": str(path),
        }
    )


@dataclass(frozen=True, slots=True)
class _TurnFactSnapshot:
    trial_id: str
    id: str
    session_id: str | None
    ordinal: int
    status: str
    started_at: str | None
    finished_at: str | None
    error: str | None
    estimated_input_tokens: int | None
    reference_output_tokens: int | None
    requested_output_tokens: int | None
    usage: dict[str, int]
    metadata: Metadata
    response_samples: tuple[OutputEventSample, ...]
    offered_ns: int | None
    turn_completed_ns: int | None
    attempts: int
    response_mode: str | None
    request_ns: int | None
    first_ns: int | None
    last_ns: int | None
    response_completed_ns: int | None
    http_status: int | None
    output_event_count: int
    output_chars: int
    finish_reason: str | None
    scenario_passed: bool | None = None
    total_started_ns: int | None = None
    output_kind: str = "text"


class _MetricsBackend:
    def __init__(self, settings: dict) -> None:
        self.settings = settings
        self.db: duckdb.DuckDBPyConnection | None = None
        self.temporary: TemporaryDirectory[str] | None = None

    def open(self) -> None:
        self.temporary = TemporaryDirectory(prefix="perf-benchmark-metrics-")
        self.db = _duckdb_connection(self.settings, self.temporary.name)
        self.db.execute("""
            CREATE TEMP TABLE turns(
              trial_id VARCHAR, turn_id VARCHAR, session_id VARCHAR,
              ordinal BIGINT, status VARCHAR, offered_ns BIGINT,
              request_ns BIGINT, response_mode VARCHAR,
              response_completed_ns BIGINT, first_ns BIGINT, last_ns BIGINT,
              output_event_count BIGINT, prompt BIGINT, completion BIGINT,
              cached BIGINT, attempts BIGINT, input_estimate BIGINT,
              ttft DOUBLE, tpot DOUBLE, e2e DOUBLE,
              time_to_last_output DOUBLE, response_drain DOUBLE,
              prefill DOUBLE, decode DOUBLE,
              decode_tokens BIGINT, decode_ns BIGINT, turn_total_duration DOUBLE, output_kind VARCHAR
            );
            CREATE TEMP TABLE attempts(
              trial_id VARCHAR, turn_id VARCHAR, attempt BIGINT, status VARCHAR,
              origin VARCHAR, started_ns BIGINT
            );
            CREATE TEMP TABLE itl(
              trial_id VARCHAR, turn_id VARCHAR, value DOUBLE
            );
            CREATE TEMP TABLE sessions(
              trial_id VARCHAR, status VARCHAR, started_ns BIGINT,
              finished_ns BIGINT, duration DOUBLE, turns BIGINT,
              completed_turns BIGINT
            );
            CREATE TEMP TABLE occupancy(
              trial_id VARCHAR, kind VARCHAR, at_ns BIGINT, value BIGINT
            );
            CREATE TEMP TABLE trial_meta(
              trial_id VARCHAR PRIMARY KEY, sweep_point_id VARCHAR,
              repetition BIGINT, status VARCHAR, expected BIGINT
            );
            CREATE TEMP TABLE trial_points(
              trial_id VARCHAR, window_name VARCHAR, metric VARCHAR,
              statistic VARCHAR, value DOUBLE, unit VARCHAR,
              availability VARCHAR, unavailable_reason VARCHAR,
              source VARCHAR
            );
        """)

    def write_batch(self, items: list[object]) -> ComputedResultBatch | None:
        facts, sessions, occupancy, attempts = [], [], [], []
        groups = {"turn": facts, "session": sessions, "occupancy": occupancy, "attempt": attempts}
        for kind, payload in items:
            groups[kind].append(payload)
        results = []
        session_results = []
        self.db.begin()
        try:
            if facts:
                derived = self._derive_facts(facts, persist=True)
                results = [
                    _computed_turn(fact, derived[(fact.trial_id, fact.id)]) for fact in facts
                ]
            final_metrics = {
                (fact.id, fact.attempts): result.metrics for fact, result in zip(facts, results)
            }
            pending = [
                (fact, record)
                for fact, record in attempts
                if (record.turn_id, record.attempt) not in final_metrics
            ]
            attempt_metrics = {}
            if pending:
                derived = self._derive_facts([fact for fact, _ in pending], persist=False)
                attempt_metrics = {
                    (record.turn_id, record.attempt): _computed_turn(
                        fact, derived[(fact.trial_id, fact.id)]
                    ).metrics
                    for fact, record in pending
                }
            attempt_results = [
                replace(
                    record,
                    metrics=final_metrics.get(
                        (record.turn_id, record.attempt),
                        attempt_metrics.get((record.turn_id, record.attempt), {}),
                    ),
                )
                for _, record in attempts
            ]
            attempt_results = [
                replace(
                    result,
                    metrics={
                        name: metric
                        for name, metric in result.metrics.items()
                        if name != "turn_total_duration"
                    },
                )
                for result in attempt_results
            ]
            if attempts:
                self._append(
                    "attempts",
                    [
                        (
                            fact.trial_id,
                            record.turn_id,
                            record.attempt,
                            record.status,
                            record.error_origin,
                            record.measurements.started_ns,
                        )
                        for fact, record in attempts
                    ],
                    pa.schema(
                        [
                            ("trial_id", pa.string()),
                            ("turn_id", pa.string()),
                            ("attempt", pa.int64()),
                            ("status", pa.string()),
                            ("origin", pa.string()),
                            ("started_ns", pa.int64()),
                        ]
                    ),
                )
            if sessions:
                self._append(
                    "sessions",
                    [
                        (
                            snapshot.trial_id,
                            snapshot.status,
                            start,
                            end,
                            (end - start) / 1e6,
                            snapshot.turn_count,
                            succeeded,
                        )
                        for snapshot, start, end, succeeded in sessions
                    ],
                    _SESSION_SCHEMA,
                )
                session_results = [
                    replace(
                        snapshot,
                        metrics={
                            "session_duration": scalar(
                                METRIC_CATALOG["session_duration"],
                                (end - start) / 1e6,
                                source="scheduler",
                            ),
                            "session_turns": scalar(
                                METRIC_CATALOG["session_turns"],
                                snapshot.turn_count,
                                source="scheduler",
                            ),
                        },
                    )
                    for snapshot, start, end, _ in sessions
                ]
            if occupancy:
                self._append("occupancy", occupancy, _OCCUPANCY_SCHEMA)
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        return (
            ComputedResultBatch(tuple(results), tuple(session_results), tuple(attempt_results))
            if facts or sessions or attempts
            else None
        )

    def _derive_facts(self, facts, *, persist):
        samples = [
            (
                fact.trial_id,
                fact.id,
                [i for i, _, _ in fact.response_samples],
                [at for _, at, _ in fact.response_samples],
            )
            for fact in facts
        ]
        self.db.register("batch_turns", _arrow_table(map(_raw_turn_row, facts), _TURN_SCHEMA))
        self.db.register("batch_samples", _arrow_table(samples, _SAMPLE_SCHEMA))
        try:
            return self._derive_batch(persist=persist)
        finally:
            self.db.unregister("batch_turns")
            self.db.unregister("batch_samples")

    def _append(self, table, rows, schema):
        self.db.register("batch_facts", _arrow_table(rows, schema))
        try:
            self.db.execute(f"INSERT INTO {table} SELECT * FROM batch_facts")
        finally:
            self.db.unregister("batch_facts")

    def aggregate_trial(
        self,
        trial_id: str,
        status: str,
        parameters: dict,
        min_ratio: float,
        min_duration_s: float,
    ) -> tuple[
        tuple[MetricPoint, ...],
        list[dict[str, object]],
        dict[str, object],
    ]:
        target = int(parameters["concurrency"])
        raw_bounds = self._one(
            "SELECT min(coalesce(offered_ns,request_ns,response_completed_ns)), "
            "max(coalesce(response_completed_ns,request_ns,offered_ns)) "
            "FROM turns WHERE trial_id=?",
            [trial_id],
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
            min_ratio=min_ratio,
            min_duration_s=min_duration_s,
        )
        points: list[MetricPoint] = []
        window_rows: list[dict[str, object]] = []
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
            points.extend(self._window_points(trial_id, window, target))
        self.db.execute(
            "INSERT OR REPLACE INTO trial_meta VALUES (?, ?, ?, ?, ?)",
            [
                trial_id,
                parameters.get("sweep_point_id"),
                int(parameters.get("repetition", 1)),
                status,
                int(parameters.get("expected_repetitions", 1)),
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
        diagnostics: dict[str, object] = dict(window_diagnostics)
        diagnostics.update(
            {
                "itl_contract": "output_event_interval",
                "window_cohorts": self._window_diagnostics,
                "metric_windows": window_rows,
                "metric_counts": {
                    "offered": int(offered),
                    "admitted": int(admitted),
                    "succeeded": int(succeeded),
                    "failed": int(failed),
                    "cancelled": int(cancelled),
                },
            }
        )
        return tuple(points), window_rows, diagnostics

    def _derive_batch(self, *, persist=True) -> dict[tuple[str, str], tuple]:
        query = """
            WITH base AS (
              SELECT
                trial_id, turn_id, session_id, ordinal, status, offered_ns,
                request_ns, response_mode, response_completed_ns,
                first_ns, last_ns, output_event_count,
                prompt, completion, cached, attempts, input_estimate,
                CASE
                  WHEN response_mode='stream' AND output_kind='text'
                    AND request_ns IS NOT NULL AND first_ns IS NOT NULL
                  THEN (first_ns - request_ns) / 1000000.0
                END AS ttft,
                CASE
                  WHEN request_ns IS NOT NULL
                    AND response_completed_ns IS NOT NULL
                  THEN (response_completed_ns - request_ns) / 1000000.0
                END AS e2e,
                CASE
                  WHEN response_mode='stream' AND output_kind='text' AND output_event_count>=2
                    AND first_ns IS NOT NULL AND last_ns>first_ns
                  THEN last_ns - first_ns
                END AS decode_ns,
                CASE
                  WHEN response_mode='stream' AND output_kind='text' AND completion>1
                  THEN completion - 1
                END AS decode_tokens
                , total_started_ns, turn_completed_ns, output_kind
              FROM batch_turns
            )
            SELECT
              trial_id, turn_id, session_id, ordinal, status, offered_ns,
              request_ns, response_mode, response_completed_ns,
              first_ns, last_ns, output_event_count,
              prompt, completion, cached, attempts, input_estimate, ttft,
              CASE
                WHEN decode_ns IS NOT NULL AND decode_tokens IS NOT NULL
                THEN decode_ns / 1000000.0 / decode_tokens
              END AS tpot,
              e2e,
              CASE
                WHEN response_mode='stream' AND request_ns IS NOT NULL
                  AND last_ns IS NOT NULL
                THEN (last_ns-request_ns)/1000000.0
                WHEN response_mode='non_stream' AND request_ns IS NOT NULL
                  AND response_completed_ns IS NOT NULL
                THEN (response_completed_ns-request_ns)/1000000.0
              END AS time_to_last_output,
              CASE
                WHEN response_mode='stream' AND last_ns IS NOT NULL
                  AND response_completed_ns>=last_ns
                THEN (response_completed_ns-last_ns)/1000000.0
              END AS response_drain,
              CASE
                WHEN response_mode='stream' AND prompt IS NOT NULL AND ttft>0
                THEN prompt / (ttft / 1000.0)
              END AS prefill,
              CASE
                WHEN decode_tokens IS NOT NULL AND decode_ns > 0
                THEN decode_tokens / (decode_ns / 1000000000.0)
              END AS decode,
              decode_tokens, decode_ns,
              (turn_completed_ns-total_started_ns)/1000000.0 AS turn_total_duration, output_kind
            FROM base
        """
        columns = "trial_id, turn_id, ttft, tpot, e2e, time_to_last_output, response_drain, prefill, decode, turn_total_duration"
        query = (
            f"INSERT INTO turns {query} RETURNING {columns}"
            if persist
            else f"SELECT {columns} FROM ({query})"
        )
        derived = self.db.execute(query).fetchall()
        if not persist:
            return {(row[0], row[1]): row[2:] for row in derived}
        self.db.execute("""
            INSERT INTO itl
            SELECT trial_id, turn_id,
                   (received_ns - previous_ns) / 1000000.0
            FROM (
              SELECT trial_id, turn_id, event_index, received_ns,
                     lag(received_ns) OVER (
                       PARTITION BY trial_id, turn_id ORDER BY event_index
                     ) AS previous_ns
              FROM (
                SELECT trial_id, turn_id,
                       unnest(event_indexes) AS event_index,
                       unnest(received_values) AS received_ns
                FROM batch_samples WHERE turn_id IN (
                  SELECT turn_id FROM batch_turns WHERE output_kind='text' AND response_mode='stream'
                )
              )
            )
            WHERE previous_ns IS NOT NULL
        """)
        return {(row[0], row[1]): row[2:] for row in derived}

    def release_trial(self, trial_id: str) -> None:
        for table in (
            "itl",
            "attempts",
            "turns",
            "sessions",
            "occupancy",
        ):
            self.db.execute(f"DELETE FROM {table} WHERE trial_id=?", [trial_id])

    def aggregate_repetitions(
        self,
        run_id: str,
    ) -> tuple[MetricPoint, ...]:
        groups = self.db.execute("""
            SELECT sweep_point_id, max(expected), count(*),
                   count(*) FILTER (WHERE status='succeeded')
            FROM trial_meta WHERE sweep_point_id IS NOT NULL
            GROUP BY sweep_point_id ORDER BY min(trial_id)
        """).fetchall()
        output: list[MetricPoint] = []
        for point_id, expected, trial_count, valid_count in groups:
            if expected <= 1:
                continue
            identities = self.db.execute(
                """
                SELECT p.window_name, p.metric, p.statistic, p.unit,
                       list(p.value ORDER BY p.rowid) FILTER (
                           WHERE m.status='succeeded' AND p.availability='available'
                             AND p.value IS NOT NULL
                       )
                FROM trial_points p JOIN trial_meta m USING(trial_id)
                WHERE m.sweep_point_id=?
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
                        f"{run_id}:{point_id}:{window}:{metric}:{statistic}:2024",
                    )
                    if available
                    else {name: None for name in REPETITION_STATISTICS}
                )
                for name in REPETITION_STATISTICS:
                    output.append(
                        MetricPoint(
                            "sweep-point",
                            str(point_id),
                            str(window),
                            str(metric),
                            f"{statistic}_{name}",
                            summaries[name],
                            str(unit),
                            REPETITION_FORMULA_VERSION,
                            "available" if available else "unavailable",
                            None if available else "insufficient_metric_samples",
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
                        "sweep-point",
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
        target: int,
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
                )
            )

        attempt_count, failed_attempts, cancelled_attempts, policy_cancelled = self._one(
            "SELECT count(*), count(*) FILTER (status='failed'), "
            "count(*) FILTER (status='cancelled'), "
            "count(*) FILTER (status='cancelled' AND origin='scenario') "
            "FROM attempts WHERE trial_id=? AND started_ns>=? AND started_ns<?",
            params,
        )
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
            "sessions_started": sessions_started,
            "sessions_completed": sessions_completed,
            "sessions_failed": sessions_failed,
            "session_completed_turns_total": completed_turns,
            "session_expected_turns_total": expected_turns,
            "session_incomplete_count": incomplete_sessions,
            "session_arrival_rate": sessions_started / duration,
            "session_success_rate": (
                started_sessions_succeeded / sessions_started if sessions_started else 0.0
            ),
        }
        for name, value in scalar_values.items():
            add_scalar(name, value)
        add_scalar("target_active_sessions", None, reason="signal_not_applicable")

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
        self._window_diagnostics[window.name] = {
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
        return points

    def _distribution_points(self, trial_id, window, start, end, succeeded, sessions_started):
        # One ranked aggregate over the latency/usage/session families. Cohorts stay
        # separate: request start for Turn statistics, Session start for Session stats.
        rows = self.db.execute(
            """
            WITH trial AS (
                SELECT *, min(ordinal) OVER (PARTITION BY session_id) AS first_ordinal
                FROM turns WHERE trial_id=?
            ), cohort AS (
                SELECT * FROM trial WHERE request_ns>=? AND request_ns<? AND status='succeeded'
            ), samples AS (
                SELECT unnest(['input_tokens','output_tokens','ttft','tpot','e2e',
                               'time_to_last_output','response_drain',
                               'prefill_throughput','decode_throughput','turn_total_duration']) AS metric,
                       unnest([prompt,completion,ttft,tpot,e2e,time_to_last_output,
                               response_drain,prefill,decode,turn_total_duration]) AS value FROM cohort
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
            [trial_id, start, end, trial_id, start, end],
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
            stats = {"n": (count, None), "eligible_n": (eligible, None)}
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
        params: list[object],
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
        params: list[object],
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
            float(value) if value is not None else None,
            METRIC_CATALOG[metric].unit,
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


class StandardMetricsCollector:
    def __init__(
        self,
        runtime: StandardMetricsRuntime,
        trial: Trial,
    ) -> None:
        self.runtime = runtime
        self.trial = trial
        self.responses: dict[tuple[str, int], ResponseTrace] = {}

    def attach_response(self, trace: ResponseTrace) -> None:
        if (trace.turn_id, trace.attempt) in self.responses:
            raise RuntimeError(f"duplicate response trace: {trace.turn_id}")
        self.responses[(trace.turn_id, trace.attempt)] = trace

    def record_turn(self, turn: Turn) -> None:
        trace = self.responses.pop((turn.id, turn.measurements.request.attempts or 1), None)
        self._submit(
            (
                "turn",
                _snapshot_turn(
                    self.trial.id,
                    turn,
                    trace.samples if trace is not None else (),
                ),
            )
        )

    def record_attempt(self, turn, result):
        record = ComputedAttemptResult(
            turn.id,
            turn.session_id,
            result.attempt,
            result.status,
            result.error,
            result.error_origin,
            replace(result.request),
            dict(result.usage),
            {},
            result.scenario_passed,
            result.trigger_ns,
            result.decision_ns,
            result.applied_ns,
            asdict(result.plan) if result.plan else {},
        )
        fact = replace(
            _snapshot_turn(self.trial.id, turn, result.trace.samples if result.trace else ()),
            id=f"{turn.id}:attempt-{result.attempt}",
            status=result.status,
            error=result.error,
            turn_completed_ns=result.request.response_completed_ns,
        )
        self._submit(("attempt", (fact, record)))

    def record_session(self, session: Session) -> None:
        started_ns = session.measurements.lifecycle.started_ns
        completed_ns = session.measurements.lifecycle.completed_ns
        if started_ns is None or completed_ns is None:
            raise RuntimeError("session lifecycle measurements are incomplete")
        self._submit(
            (
                "session",
                (
                    ComputedSessionResult.snapshot(session),
                    started_ns,
                    completed_ns,
                    sum(turn.status == "succeeded" for turn in session.turns),
                ),
            )
        )

    def record_occupancy(self, kind: str, at_ns: int, value: int) -> None:
        self._submit(
            (
                "occupancy",
                (self.trial.id, kind, at_ns, value),
            )
        )

    def _submit(self, item: object) -> None:
        self.runtime.writer.submit(item)

    async def finalize(self, trial: Trial) -> tuple[MetricPoint, ...]:
        if trial.id != self.trial.id:
            raise ValueError("metrics collector finalized for another Trial")
        if self.responses:
            identifiers = ", ".join(str(key) for key in sorted(self.responses)[:3])
            raise RuntimeError(f"orphan response traces: {identifiers}")
        points, windows, diagnostics = await self.runtime.writer.call(
            self.runtime.backend.aggregate_trial,
            trial.id,
            trial.status,
            dict(trial.parameters),
            self.runtime.min_ratio,
            self.runtime.min_duration_s,
        )
        trial.measurements.metric_windows = tuple(
            MetricWindowMeasurement(
                window=str(item["window"]),
                start_ns=(int(item["start_ns"]) if item["start_ns"] is not None else None),
                end_ns=(int(item["end_ns"]) if item["end_ns"] is not None else None),
                duration_s=(float(item["duration_s"]) if item["duration_s"] is not None else None),
                availability=str(item["availability"]),
                unavailable_reason=(
                    str(item["unavailable_reason"])
                    if item["unavailable_reason"] is not None
                    else None
                ),
            )
            for item in windows
        )
        trial.measurements.metric_counts = {
            str(name): int(value) for name, value in diagnostics.pop("metric_counts").items()
        }
        diagnostics.pop("metric_windows", None)
        trial.measurements.diagnostics = diagnostics
        await self.runtime.ctx.events.emit(
            METRICS_CALCULATED,
            stage="metrics",
            trial_id=trial.id,
            data={
                "metrics": len(METRIC_CATALOG),
                "windows": len(windows),
                "points": len(points),
            },
        )
        overall = {
            (point.metric, point.statistic): point.value
            for point in points
            if point.window == "overall" and point.availability == "available"
        }
        logger.info(
            "stage=metrics event=metrics.calculated "
            "run_id=%s trial_id=%s trial=%s status=%s concurrency=%s "
            "workload_rps=%s success_rate=%s "
            "ttft_p50_ms=%s ttft_p95_ms=%s "
            "tpot_p50_ms=%s tpot_p95_ms=%s "
            "completion_tokens_s=%s",
            self.runtime.ctx.run_id,
            trial.id,
            trial.name,
            trial.status,
            trial.parameters.get("concurrency"),
            overall.get(("workload_rps", "value")),
            overall.get(("success_rate", "value")),
            overall.get(("ttft", "p50")),
            overall.get(("ttft", "p95")),
            overall.get(("tpot", "p50")),
            overall.get(("tpot", "p95")),
            overall.get(("workload_completion", "value")),
        )
        await self.runtime.writer.call(self.runtime.backend.release_trial, trial.id)
        return points

    async def close(self) -> None:
        self.responses.clear()
        self.runtime.active_trial = None


class StandardMetricsRuntime:
    def __init__(self, ctx: StageContext, publish_results: ResultPublisher) -> None:
        self.ctx = ctx
        steady = ctx.settings.get("steady", {})
        if not isinstance(steady, dict):
            raise ValueError("metrics steady settings must be an object")
        self.min_ratio = float(steady.get("min_ratio", 0.9))
        self.min_duration_s = float(steady.get("min_duration_s", 1.0))
        if not 0 < self.min_ratio <= 1:
            raise ValueError("steady.min_ratio must be in (0, 1]")
        if self.min_duration_s <= 0:
            raise ValueError("steady.min_duration_s must be positive")
        self.backend = _MetricsBackend(ctx.settings)
        self.writer = AsyncBatchWriter(
            self.backend,
            publish=publish_results,
            on_error=ctx.cancellation.cancel,
        )
        self.active_trial: str | None = None

    async def start(self) -> None:
        await self.writer.start()

    async def open_trial(self, trial: Trial) -> StandardMetricsCollector:
        if self.active_trial is not None:
            raise RuntimeError("only one metrics Trial may be active")
        self.active_trial = trial.id
        return StandardMetricsCollector(self, trial)

    async def finalize(self, run: Run) -> tuple[MetricPoint, ...]:
        if self.active_trial is not None:
            raise RuntimeError("cannot finalize metrics with an active Trial")
        return await self.writer.call(
            self.backend.aggregate_repetitions,
            run.id,
        )

    async def close(self) -> None:
        await self.writer.close()


def _arrow_table(rows, schema):
    return pa.Table.from_arrays(
        [pa.array(column, type=field.type) for column, field in zip(zip(*rows), schema)],
        schema=schema,
    )


def _integer(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _snapshot_turn(
    trial_id: str,
    turn: Turn,
    response_samples: tuple[OutputEventSample, ...],
) -> _TurnFactSnapshot:
    lifecycle = turn.measurements.lifecycle
    request = turn.measurements.request
    return _TurnFactSnapshot(
        trial_id,
        turn.id,
        turn.session_id,
        turn.ordinal,
        turn.status,
        turn.started_at,
        turn.finished_at,
        turn.error,
        turn.estimated_input_tokens,
        turn.reference_output_tokens,
        turn.requested_output_tokens,
        dict(turn.usage),
        dict(turn.metadata),
        response_samples,
        lifecycle.started_ns,
        lifecycle.completed_ns,
        request.attempts,
        request.response_mode,
        request.started_ns,
        request.first_output_ns,
        request.last_output_ns,
        request.response_completed_ns,
        request.http_status,
        request.output_event_count,
        request.output_chars,
        request.finish_reason,
        turn.scenario_passed,
        turn.measurements.total_started_ns,
        request.output_kind,
    )


_TURN_SCHEMA = pa.schema(
    [
        (
            name,
            pa.string()
            if name
            in {"trial_id", "turn_id", "session_id", "status", "response_mode", "output_kind"}
            else pa.int64(),
        )
        for name in (
            "trial_id",
            "turn_id",
            "session_id",
            "ordinal",
            "status",
            "offered_ns",
            "request_ns",
            "response_mode",
            "first_ns",
            "last_ns",
            "response_completed_ns",
            "output_event_count",
            "prompt",
            "completion",
            "cached",
            "attempts",
            "input_estimate",
            "total_started_ns",
            "turn_completed_ns",
            "output_kind",
        )
    ]
)
_SAMPLE_SCHEMA = pa.schema(
    [
        ("trial_id", pa.string()),
        ("turn_id", pa.string()),
        ("event_indexes", pa.list_(pa.int64())),
        ("received_values", pa.list_(pa.int64())),
    ]
)


def _raw_turn_row(turn: _TurnFactSnapshot) -> tuple:
    return (
        turn.trial_id,
        turn.id,
        turn.session_id,
        turn.ordinal,
        turn.status,
        turn.offered_ns,
        turn.request_ns,
        turn.response_mode,
        turn.first_ns,
        turn.last_ns,
        turn.response_completed_ns,
        turn.output_event_count,
        _integer(turn.usage.get("prompt_tokens")),
        _integer(turn.usage.get("completion_tokens")),
        _integer(turn.usage.get("cached_tokens")),
        turn.attempts,
        turn.estimated_input_tokens,
        turn.total_started_ns,
        turn.turn_completed_ns,
        turn.output_kind,
    )


def _computed_turn(turn: _TurnFactSnapshot, derived: tuple) -> ComputedTurnResult:
    values = (
        ("input_tokens", _integer(turn.usage.get("prompt_tokens")), "server_usage"),
        ("output_tokens", _integer(turn.usage.get("completion_tokens")), "server_usage"),
        ("ttft", derived[0], "protocol_output_event"),
        ("tpot", derived[1], "protocol_output_event+server_usage"),
        ("e2e", derived[2], "client_clock"),
        ("turn_total_duration", derived[7], "client_clock"),
        (
            "time_to_last_output",
            derived[3],
            "protocol_output_event" if turn.response_mode == "stream" else "response_body_complete",
        ),
        ("response_drain", derived[4], "client_clock"),
        ("prefill_throughput", derived[5], "server_usage"),
        ("decode_throughput", derived[6], "protocol_output_event+server_usage"),
    )
    measurements = TurnMeasurements(
        LifecycleMeasurements(turn.offered_ns, turn.turn_completed_ns),
        RequestMeasurements(
            attempts=turn.attempts,
            response_mode=turn.response_mode,
            started_ns=turn.request_ns,
            first_output_ns=turn.first_ns,
            last_output_ns=turn.last_ns,
            response_completed_ns=turn.response_completed_ns,
            http_status=turn.http_status,
            output_event_count=turn.output_event_count,
            output_chars=turn.output_chars,
            finish_reason=turn.finish_reason,
            output_kind=turn.output_kind,
        ),
        turn.total_started_ns,
    )
    metrics = {
        name: scalar(
            METRIC_CATALOG[name],
            value,
            source=source,
            reason=(
                "usage_not_reported"
                if name in {"input_tokens", "output_tokens"}
                else _turn_unavailable_reason(
                    name,
                    turn.response_mode,
                    turn.output_kind,
                    turn.output_event_count,
                    _integer(turn.usage.get("completion_tokens")),
                    turn.first_ns,
                    turn.last_ns,
                )
            ),
        )
        for name, value, source in values
    }
    return ComputedTurnResult(
        turn.id,
        turn.session_id,
        turn.ordinal,
        turn.status,
        turn.started_at,
        turn.finished_at,
        turn.error,
        turn.estimated_input_tokens,
        turn.reference_output_tokens,
        turn.requested_output_tokens,
        turn.usage,
        measurements,
        metrics,
        turn.metadata,
        turn.scenario_passed,
    )


def _turn_unavailable_reason(
    name: str,
    mode: str | None,
    output_kind: str,
    events: int,
    completion: int | None,
    first_ns: object,
    last_ns: object,
) -> str:
    if (
        name
        in {
            "ttft",
            "tpot",
            "response_drain",
            "prefill_throughput",
            "decode_throughput",
        }
        and mode == "non_stream"
    ):
        return "non_streaming_response"
    if output_kind != "text" and name in {
        "ttft",
        "tpot",
        "prefill_throughput",
        "decode_throughput",
    }:
        return "non_text_output"
    if name in {"ttft", "response_drain", "prefill_throughput"}:
        return "no_output_events" if not events else "usage_not_reported"
    if name in {"tpot", "decode_throughput"}:
        if events < 2:
            return "insufficient_output_events"
        if completion is None:
            return "usage_not_reported"
        if completion <= 1:
            return "insufficient_output_tokens"
        if not isinstance(first_ns, int) or not isinstance(last_ns, int):
            return "decode_interval_not_observable"
        if last_ns <= first_ns:
            return "decode_interval_not_observable"
    return "not_observed"


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


__all__ = [
    "FORMULA_VERSION",
    "REPETITION_FORMULA_VERSION",
    "StandardMetricsCollector",
    "StandardMetricsRuntime",
]
