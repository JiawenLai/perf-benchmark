from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any, cast

import duckdb
import orjson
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
from perf_benchmark.pipeline.async_writer import (
    AsyncBatchWriter,
    BatchWriterOverloaded,
)
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import ComputedTurnResult, MetricPoint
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

FORMULA_VERSION = "standard-window-v2"
REPETITION_FORMULA_VERSION = "repetition-v1"
logger = logging.getLogger("perf_benchmark.metrics.standard")
TURN_RESULT_BATCH = 256


def _duckdb_connection(
    settings: dict,
    database: str,
) -> duckdb.DuckDBPyConnection:
    memory = str(settings.get("memory_limit", "512MB")).upper()
    if not re.fullmatch(r"[1-9][0-9]*(KB|MB|GB)", memory):
        raise ValueError("metrics memory_limit must use KB, MB or GB")
    connection = duckdb.connect(database)
    connection.execute(f"SET memory_limit = '{memory}'")
    connection.execute("SET threads = 1")
    connection.execute("SET preserve_insertion_order = true")
    temporary = settings.get("temp_directory")
    if temporary is not None:
        path = Path(str(temporary)).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        escaped = str(path).replace("'", "''")
        connection.execute(f"SET temp_directory = '{escaped}'")
    return connection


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


class _MetricsBackend:
    def __init__(self, settings: dict) -> None:
        self.settings = settings
        self.db: duckdb.DuckDBPyConnection
        self.temporary: TemporaryDirectory[str] | None = None

    def open(self) -> None:
        self.temporary = TemporaryDirectory(prefix="perf-benchmark-metrics-")
        database = str(Path(self.temporary.name) / "metrics.duckdb")
        self.db = _duckdb_connection(self.settings, database)
        self.db.execute("""
            CREATE TABLE raw_turns(
              trial_id VARCHAR, turn_id VARCHAR, session_id VARCHAR,
              ordinal BIGINT, status VARCHAR, started_at VARCHAR,
              finished_at VARCHAR, error VARCHAR,
              estimated_input_tokens BIGINT, reference_output_tokens BIGINT,
              usage_json VARCHAR, measurements_json VARCHAR,
              metadata_json VARCHAR, offered_ns BIGINT, request_ns BIGINT,
              response_mode VARCHAR, first_ns BIGINT, last_ns BIGINT,
              response_completed_ns BIGINT, output_event_count BIGINT,
              prompt BIGINT, completion BIGINT, cached BIGINT,
              attempts BIGINT, input_estimate BIGINT
            );
            CREATE TABLE response_samples(
              trial_id VARCHAR, turn_id VARCHAR, event_indexes BIGINT[],
              received_values BIGINT[], output_chars BIGINT[]
            );
            CREATE TABLE turns(
              trial_id VARCHAR, turn_id VARCHAR, session_id VARCHAR,
              ordinal BIGINT, status VARCHAR, offered_ns BIGINT,
              request_ns BIGINT, response_mode VARCHAR,
              response_completed_ns BIGINT, first_ns BIGINT, last_ns BIGINT,
              output_event_count BIGINT, prompt BIGINT, completion BIGINT,
              cached BIGINT, attempts BIGINT, input_estimate BIGINT,
              ttft DOUBLE, tpot DOUBLE, e2e DOUBLE,
              time_to_last_output DOUBLE, response_drain DOUBLE,
              prefill DOUBLE, decode DOUBLE,
              decode_tokens BIGINT, decode_ns BIGINT
            );
            CREATE TABLE itl(
              trial_id VARCHAR, turn_id VARCHAR, value DOUBLE
            );
            CREATE TABLE sessions(
              trial_id VARCHAR, status VARCHAR, started_ns BIGINT,
              finished_ns BIGINT, duration DOUBLE, turns BIGINT,
              completed_turns BIGINT
            );
            CREATE TABLE occupancy(
              trial_id VARCHAR, kind VARCHAR, at_ns BIGINT, value BIGINT
            );
            CREATE TABLE trial_meta(
              trial_id VARCHAR PRIMARY KEY, sweep_point_id VARCHAR,
              repetition BIGINT, status VARCHAR
            );
            CREATE TABLE trial_points(
              trial_id VARCHAR, window_name VARCHAR, metric VARCHAR,
              statistic VARCHAR, value DOUBLE, unit VARCHAR,
              availability VARCHAR, unavailable_reason VARCHAR,
              source VARCHAR
            );
        """)

    def write_batch(self, items: list[object]) -> None:
        self.db.begin()
        raw_turns: list[tuple] = []
        response_samples: list[tuple] = []
        sessions: list[tuple] = []
        occupancy: list[tuple] = []
        for item in items:
            kind, payload = cast(tuple[str, Any], item)
            if kind == "turn":
                raw_turns.append(_raw_turn_row(payload))
                if payload.response_samples:
                    response_samples.append((
                        payload.trial_id,
                        payload.id,
                        [int(sample[0]) for sample in payload.response_samples],
                        [int(sample[1]) for sample in payload.response_samples],
                        [int(sample[2]) for sample in payload.response_samples],
                    ))
            elif kind == "session":
                sessions.append(payload)
            elif kind == "occupancy":
                occupancy.append(payload)
        if raw_turns:
            self.db.executemany(
                "INSERT INTO raw_turns VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                raw_turns,
            )
        if response_samples:
            self.db.executemany(
                "INSERT INTO response_samples VALUES (?, ?, ?, ?, ?)",
                response_samples,
            )
        if sessions:
            self.db.executemany(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                sessions,
            )
        if occupancy:
            self.db.executemany(
                "INSERT INTO occupancy VALUES (?, ?, ?, ?)",
                occupancy,
            )
        self.db.commit()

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
        self._derive_trial(trial_id)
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
            window_rows.append({
                "window": window.name,
                "start_ns": window.start_ns,
                "end_ns": window.end_ns,
                "duration_s": window.duration_s,
                "availability": "available" if window.available else "unavailable",
                "unavailable_reason": window.unavailable_reason,
            })
            points.extend(self._window_points(trial_id, window, target))
        self.db.execute(
            "INSERT OR REPLACE INTO trial_meta VALUES (?, ?, ?, ?)",
            [
                trial_id,
                parameters.get("sweep_point_id"),
                int(parameters.get("repetition", 1)),
                status,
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
        diagnostics.update({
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
        })
        return tuple(points), window_rows, diagnostics

    def _derive_trial(self, trial_id: str) -> None:
        self.db.execute("DELETE FROM turns WHERE trial_id=?", [trial_id])
        self.db.execute("DELETE FROM itl WHERE trial_id=?", [trial_id])
        self.db.execute("""
            INSERT INTO turns
            WITH base AS (
              SELECT
                trial_id, turn_id, session_id, ordinal, status, offered_ns,
                request_ns, response_mode, response_completed_ns,
                first_ns, last_ns, output_event_count,
                prompt, completion, cached, attempts, input_estimate,
                CASE
                  WHEN response_mode='stream'
                    AND request_ns IS NOT NULL AND first_ns IS NOT NULL
                  THEN (first_ns - request_ns) / 1000000.0
                END AS ttft,
                CASE
                  WHEN request_ns IS NOT NULL
                    AND response_completed_ns IS NOT NULL
                  THEN (response_completed_ns - request_ns) / 1000000.0
                END AS e2e,
                CASE
                  WHEN response_mode='stream' AND output_event_count>=2
                    AND first_ns IS NOT NULL AND last_ns>first_ns
                  THEN last_ns - first_ns
                END AS decode_ns,
                CASE
                  WHEN response_mode='stream' AND completion>1
                  THEN completion - 1
                END AS decode_tokens
              FROM raw_turns WHERE trial_id=?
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
              decode_tokens, decode_ns
            FROM base
        """, [trial_id])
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
                FROM response_samples WHERE trial_id=?
              )
            )
            WHERE previous_ns IS NOT NULL
        """, [trial_id])

    def fetch_turn_results(
        self,
        trial_id: str,
        after_id: str | None,
        limit: int,
    ) -> tuple[ComputedTurnResult, ...]:
        condition = "" if after_id is None else "AND r.turn_id > ?"
        parameters: list[object] = [trial_id]
        if after_id is not None:
            parameters.append(after_id)
        parameters.append(limit)
        cursor = self.db.execute(
            "SELECT r.turn_id,r.session_id,r.ordinal,r.status,r.started_at,"
            "r.finished_at,r.error,r.estimated_input_tokens,"
            "r.reference_output_tokens,r.usage_json,r.measurements_json,"
            "t.prompt,t.completion,t.response_mode,t.output_event_count,"
            "t.ttft,t.tpot,t.e2e,t.time_to_last_output,t.response_drain,"
            "t.prefill,t.decode,t.first_ns,t.last_ns,"
            "r.metadata_json FROM raw_turns r JOIN turns t "
            "ON t.trial_id=r.trial_id AND t.turn_id=r.turn_id "
            f"WHERE r.trial_id=? {condition} ORDER BY r.turn_id LIMIT ?",
            parameters,
        )
        rows = cursor.fetchmany(limit)
        results: list[ComputedTurnResult] = []
        for row in rows:
            mode = str(row[13]) if row[13] is not None else None
            events = int(row[14] or 0)
            completion = int(row[12]) if row[12] is not None else None
            values = (
                ("input_tokens", row[11], "server_usage", "usage_not_reported"),
                ("output_tokens", row[12], "server_usage", "usage_not_reported"),
                ("ttft", row[15], "sse_output_event", _turn_unavailable_reason(
                    "ttft", mode, events, completion, row[22], row[23]
                )),
                ("tpot", row[16], "sse_output_event+server_usage",
                 _turn_unavailable_reason(
                     "tpot", mode, events, completion, row[22], row[23]
                 )),
                ("e2e", row[17], "client_clock", "not_observed"),
                ("time_to_last_output", row[18], (
                    "sse_output_event"
                    if mode == "stream" else "response_body_complete"
                ), "not_observed"),
                ("response_drain", row[19], "client_clock",
                 _turn_unavailable_reason(
                     "response_drain", mode, events, completion, row[22], row[23]
                 )),
                ("prefill_throughput", row[20], "server_usage",
                 _turn_unavailable_reason(
                     "prefill_throughput", mode, events, completion,
                     row[22], row[23]
                 )),
                ("decode_throughput", row[21],
                 "sse_output_event+server_usage", _turn_unavailable_reason(
                     "decode_throughput", mode, events, completion,
                     row[22], row[23]
                 )),
            )
            results.append(ComputedTurnResult(
                id=str(row[0]),
                session_id=str(row[1]) if row[1] is not None else None,
                ordinal=int(row[2]),
                status=str(row[3]),
                started_at=str(row[4]) if row[4] is not None else None,
                finished_at=str(row[5]) if row[5] is not None else None,
                error=str(row[6]) if row[6] is not None else None,
                estimated_input_tokens=(
                    int(row[7]) if row[7] is not None else None
                ),
                reference_output_tokens=(
                    int(row[8]) if row[8] is not None else None
                ),
                usage={
                    str(name): int(value)
                    for name, value in json.loads(row[9]).items()
                },
                measurements=_turn_measurements(json.loads(row[10])),
                metrics={
                    name: scalar(
                        METRIC_CATALOG[name],
                        value,
                        source=source,
                        reason=reason,
                    )
                    for name, value, source, reason in values
                },
                metadata=cast(Metadata, json.loads(row[24])),
            ))
        return tuple(results)

    def release_trial(self, trial_id: str) -> None:
        for table in (
            "response_samples",
            "raw_turns",
            "itl",
            "turns",
            "sessions",
            "occupancy",
        ):
            self.db.execute(f"DELETE FROM {table} WHERE trial_id=?", [trial_id])

    def aggregate_repetitions(
        self,
        run_id: str,
        expected: int,
    ) -> tuple[MetricPoint, ...]:
        if expected <= 1:
            return ()
        groups = [
            row[0]
            for row in self.db.execute(
                "SELECT sweep_point_id FROM trial_meta "
                "WHERE sweep_point_id IS NOT NULL GROUP BY sweep_point_id "
                "ORDER BY min(trial_id)"
            ).fetchall()
        ]
        output: list[MetricPoint] = []
        for point_id in groups:
            trials = self.db.execute(
                "SELECT trial_id,status,repetition FROM trial_meta "
                "WHERE sweep_point_id=? ORDER BY repetition",
                [point_id],
            ).fetchall()
            valid_ids = [row[0] for row in trials if row[1] == "succeeded"]
            identities = self.db.execute(
                "SELECT DISTINCT window_name,metric,statistic,unit "
                "FROM trial_points WHERE trial_id IN "
                "(SELECT trial_id FROM trial_meta WHERE sweep_point_id=?) "
                "ORDER BY window_name,metric,statistic",
                [point_id],
            ).fetchall()
            for window, metric, statistic, unit in identities:
                values: list[float] = []
                if valid_ids:
                    placeholders = ",".join("?" for _ in valid_ids)
                    values = [
                        float(row[0])
                        for row in self.db.execute(
                            "SELECT value FROM trial_points "
                            f"WHERE trial_id IN ({placeholders}) "
                            "AND window_name=? AND metric=? AND statistic=? "
                            "AND availability='available' AND value IS NOT NULL",
                            [*valid_ids, window, metric, statistic],
                        ).fetchall()
                    ]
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
                    output.append(MetricPoint(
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
                    ))
            valid_count = len(valid_ids)
            qualified = len(trials) == expected and valid_count == expected
            for metric, value, unit in (
                ("repetition_valid", valid_count, "repetitions"),
                ("repetition_expected", expected, "repetitions"),
                ("repetition_failed", expected - valid_count, "repetitions"),
                ("repetition_qualified", int(qualified), "boolean"),
            ):
                output.append(MetricPoint(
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
                ))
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
        completed_where = (
            "trial_id=? AND response_completed_ns>=? AND response_completed_ns<?"
        )
        offered = self._one(
            f"SELECT count(*) FROM turns WHERE {offered_where}", params
        )[0]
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
        session_started_where = (
            "trial_id=? AND started_ns>=? AND started_ns<?"
        )
        session_completed_where = (
            "trial_id=? AND finished_ns>=? AND finished_ns<?"
        )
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
            points.append(self._point(
                trial_id,
                window.name,
                name,
                "value",
                value if available else None,
                "available" if available else "unavailable",
                None if available else reason,
                source if available else None,
            ))

        scalar_values = {
            "offered": offered,
            "admitted": admitted,
            "succeeded": succeeded,
            "failed": failed,
            "cancelled": cancelled,
            "cancellation_rate": cancelled / admitted if admitted else 0.0,
            "policy_cancelled": 0,
            "policy_cancellation_rate": 0.0,
            "rejected": 0,
            "expired": 0,
            "success_rate": succeeded / admitted if admitted else 0.0,
            "workload_rps": completed_succeeded / duration,
            "target_concurrency": target,
            "attempts": attempts,
            "retries": 0,
            "successful_concurrency": self._successful_concurrency(
                trial_id, start, end
            ),
            "actual_in_flight_concurrency": self._time_weighted(
                trial_id, "in_flight", start, end
            ),
            "actual_active_sessions": self._time_weighted(
                trial_id, "active_sessions", start, end
            ),
            "sessions_started": sessions_started,
            "sessions_completed": sessions_completed,
            "sessions_failed": sessions_failed,
            "session_completed_turns_total": completed_turns,
            "session_expected_turns_total": expected_turns,
            "session_incomplete_count": incomplete_sessions,
            "session_arrival_rate": sessions_started / duration,
            "session_success_rate": (
                started_sessions_succeeded / sessions_started
                if sessions_started else 0.0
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
        prompt_started = self._usage_totals(
            started_where, params, "prompt", int(succeeded)
        )
        completion_started = self._usage_totals(
            started_where, params, "completion", int(succeeded)
        )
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
        points.extend(self._cache_points(
            trial_id,
            window.name,
            completed_where,
            params,
            duration,
            int(completed_succeeded),
        ))
        for name in ("goodput_qualified", "goodput_rate", "goodput_percentage"):
            points.append(self._point(
                trial_id,
                window.name,
                name,
                "value",
                None,
                "unavailable",
                "slo_not_configured",
                None,
            ))

        distributions = (
            ("input_tokens", "t.prompt", "turns t", started_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", params, succeeded, "server_usage"),
            ("output_tokens", "t.completion", "turns t", started_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", params, succeeded, "server_usage"),
            ("ttft", "t.ttft", "turns t", started_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", params, succeeded, "sse_output_event"),
            ("tpot", "t.tpot", "turns t", started_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", params, succeeded,
             "sse_output_event+server_usage"),
            ("e2e", "t.e2e", "turns t", started_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", params, succeeded, "client_clock"),
            ("time_to_last_output", "t.time_to_last_output", "turns t",
             started_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded'", params, succeeded,
             "response_output_clock"),
            ("response_drain", "t.response_drain", "turns t",
             started_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded'", params, succeeded, "client_clock"),
            ("prefill_throughput", "t.prefill", "turns t", started_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", params, succeeded, "server_usage"),
            ("decode_throughput", "t.decode", "turns t", started_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", params, succeeded, "server_usage"),
            ("itl", "i.value", "itl i JOIN turns t USING(trial_id,turn_id)",
             started_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded'", params, succeeded, "sse_output_event"),
            ("session_duration", "s.duration", "sessions s",
             session_started_where.replace("trial_id", "s.trial_id"),
             params, sessions_started, "scheduler"),
            ("session_turns", "s.turns", "sessions s",
             session_started_where.replace("trial_id", "s.trial_id"),
             params, sessions_started, "scheduler"),
            ("session_first_turn_ttft", "t.ttft", "turns t",
             started_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded' AND t.ordinal=("
             "SELECT min(t2.ordinal) FROM turns t2 WHERE "
             "t2.trial_id=t.trial_id AND t2.session_id=t.session_id)",
             params, sessions_started, "sse_output_event"),
            ("session_subsequent_turn_ttft", "t.ttft", "turns t",
             started_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded' AND t.ordinal>("
             "SELECT min(t2.ordinal) FROM turns t2 WHERE "
             "t2.trial_id=t.trial_id AND t2.session_id=t.session_id)",
             params, max(0, succeeded - sessions_started), "sse_output_event"),
        )
        for spec in distributions:
            points.extend(self._distribution_points(
                trial_id,
                window.name,
                *spec,
                empty_reason=self._metric_empty_reason(
                    spec[0], trial_id, start, end
                ),
            ))
        self._window_diagnostics[window.name] = {
            "offered": int(offered),
            "started": int(admitted),
            "completed": int(completed),
            "latency_eligible": int(succeeded),
            "latency_missing": max(0, int(succeeded) - int(self._one(
                "SELECT count(e2e) FROM turns WHERE "
                f"{started_where} AND status='succeeded'", params
            )[0])),
            "cross_window_completions": int(crossed),
        }
        return points

    def _distribution_points(
        self,
        trial_id: str,
        window: str,
        name: str,
        column: str,
        table: str,
        where: str,
        params: list,
        eligible: int,
        source: str,
        *,
        empty_reason: str = "no_samples",
    ) -> list[MetricPoint]:
        definition = METRIC_CATALOG[name]
        row = self._one(
            f"SELECT count({column}), avg({column}), stddev_samp({column}), "
            f"min({column}), max({column}), "
            f"quantile_disc({column}, [0.01,0.05,0.10,0.50,0.90,0.95,0.99]) "
            f"FROM {table} WHERE {where} AND {column} IS NOT NULL",
            params,
        )
        count = int(row[0])
        stats: dict[str, tuple[float | int | None, str | None]] = {
            "n": (count, None),
            "eligible_n": (eligible, None),
        }
        if count:
            trim = self._one(
                "SELECT avg(value) FROM ("
                f"SELECT {column} AS value, "
                f"row_number() OVER (ORDER BY {column}) AS rn, "
                f"count(*) OVER () AS n FROM {table} "
                f"WHERE {where} AND {column} IS NOT NULL"
                ") WHERE rn>floor(n*0.1) AND rn<=n-floor(n*0.1)",
                params,
            )[0]
            quantiles = row[5]
            stats.update({
                "am": (row[1], None),
                "std": (
                    row[2],
                    None if row[2] is not None else "insufficient_samples",
                ),
                "tm": (trim, None),
                "p1": (quantiles[0], None),
                "p5": (quantiles[1], None),
                "p10": (quantiles[2], None),
                "p50": (quantiles[3], None),
                "p90": (quantiles[4], None),
                "p95": (quantiles[5], None),
                "p99": (quantiles[6], None),
                "min": (row[3], None),
                "max": (row[4], None),
            })
            if "hm" in definition.statistics:
                positive, reciprocal = self._one(
                    f"SELECT count(*) FILTER ({column}>0), "
                    f"sum(CASE WHEN {column}>0 THEN 1.0/{column} END) "
                    f"FROM {table} WHERE {where} AND {column} IS NOT NULL",
                    params,
                )
                stats["hm"] = (
                    (positive / reciprocal if positive == count and reciprocal else None),
                    None if positive == count and reciprocal else "non_positive_samples",
                )
            if "twm" in definition.statistics:
                twm = self._token_weighted(name, where, params)
                stats["twm"] = (
                    twm,
                    None if twm is not None else "insufficient_weight",
                )
        else:
            for statistic in definition.statistics:
                stats.setdefault(statistic, (None, empty_reason))
        output = []
        for statistic in definition.statistics:
            value, reason = stats.get(statistic, (None, "not_observed"))
            available = value is not None and _finite(value)
            output.append(self._point(
                trial_id,
                window,
                name,
                statistic,
                value if available else None,
                "available" if available else "unavailable",
                None if available else reason,
                source,
                count,
                eligible,
                max(0, eligible - count),
            ))
        return output

    def _token_weighted(self, name: str, where: str, params: list):
        if name == "tpot":
            expression = "sum(t.decode_ns)/1000000.0/sum(t.decode_tokens)"
            condition = "t.decode_tokens>0 AND t.decode_ns IS NOT NULL"
        elif name == "prefill_throughput":
            expression = "sum(t.prefill*t.prompt)/sum(t.prompt)"
            condition = "t.prompt>0 AND t.prefill IS NOT NULL"
        elif name == "decode_throughput":
            expression = "sum(t.decode*t.decode_tokens)/sum(t.decode_tokens)"
            condition = "t.decode_tokens>0 AND t.decode IS NOT NULL"
        else:
            return None
        return self._one(
            f"SELECT {expression} FROM turns t WHERE {where} AND {condition}",
            params,
        )[0]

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
                and started_prompt_total is not None else
                0.0 if not started_succeeded else None
            ),
            "mean_output_tokens": (
                started_completion_total / started_succeeded
                if started_succeeded
                and started_completion_n == started_succeeded
                and started_completion_total is not None else
                0.0 if not started_succeeded else None
            ),
            "workload_prompt": (
                prompt_total / duration
                if prompt_n == completed_succeeded
                and prompt_total is not None else None
            ),
            "workload_completion": (
                completion_total / duration
                if completion_n == completed_succeeded
                and completion_total is not None else None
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
            points.append(self._point(
                trial_id,
                window,
                name,
                "value",
                value,
                "available" if available else "unavailable",
                None if available else "usage_not_reported",
                "server_usage" if available else None,
            ))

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
            self._point(
                trial_id, window, name, "value", value, "available", None,
                "server_usage"
            )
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
                output.append(self._point(
                    trial_id, window, name, "value", value, "available", None,
                    "server_usage"
                ))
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
                output.append(self._point(
                    trial_id, window, name, "value", None, "unavailable",
                    reason, None
                ))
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

    def _metric_empty_reason(
        self,
        name: str,
        trial_id: str,
        start: int,
        end: int,
    ) -> str:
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
        row = self._one(
            "SELECT count(*), "
            "count(*) FILTER (response_mode='stream'), "
            "count(*) FILTER (first_ns IS NOT NULL), "
            "count(*) FILTER (output_event_count>=2), "
            "count(completion), count(*) FILTER (completion>1), "
            "count(*) FILTER (last_ns>first_ns), count(prompt) "
            "FROM turns WHERE trial_id=? AND request_ns>=? AND request_ns<? "
            "AND status='succeeded'",
            [trial_id, start, end],
        )
        eligible, streaming, first, event_pairs = map(int, row[:4])
        usage, multi_token, progressing, prompt = map(int, row[4:])
        if not eligible:
            return "no_samples"
        if not streaming:
            return "non_streaming_response"
        if name in {"ttft", "prefill_throughput", "session_first_turn_ttft",
                    "session_subsequent_turn_ttft"}:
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
        rows = self.db.execute(
            "SELECT at_ns,value FROM occupancy "
            "WHERE trial_id=? AND kind=? AND at_ns<=? ORDER BY at_ns",
            [trial_id, kind, end],
        ).fetchall()
        value = 0
        previous = start
        total = 0
        for at_ns, next_value in rows:
            at_ns = int(at_ns)
            if at_ns <= start:
                value = int(next_value)
                continue
            total += value * (at_ns - previous)
            value = int(next_value)
            previous = at_ns
        total += value * (end - previous)
        return total / max(1, end - start)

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
        self.finalized = False
        self.closed = False
        self.responses: dict[str, ResponseTrace] = {}

    def attach_response(self, trace: ResponseTrace) -> None:
        if trace.turn_id in self.responses:
            raise RuntimeError(f"duplicate response trace: {trace.turn_id}")
        self.responses[trace.turn_id] = trace

    def record_turn(self, turn: Turn) -> None:
        trace = self.responses.pop(turn.id, None)
        self._submit((
            "turn",
            _snapshot_turn(
                self.trial.id,
                turn,
                trace.samples if trace is not None else (),
            ),
        ))

    def record_session(self, session: Session) -> None:
        started_ns = session.measurements.lifecycle.started_ns
        completed_ns = session.measurements.lifecycle.completed_ns
        if started_ns is None or completed_ns is None:
            raise RuntimeError("session lifecycle measurements are incomplete")
        self._submit((
            "session",
            (
                self.trial.id,
                session.status,
                started_ns,
                completed_ns,
                (completed_ns - started_ns) / 1e6,
                len(session.turns),
                sum(turn.status == "succeeded" for turn in session.turns),
            ),
        ))

    def record_occupancy(self, kind: str, at_ns: int, value: int) -> None:
        self._submit((
            "occupancy",
            (self.trial.id, kind, at_ns, value),
        ))

    def _submit(self, item: object) -> None:
        try:
            self.runtime.writer.submit(item)
        except BatchWriterOverloaded as exc:
            self.runtime.ctx.run.cancellation.cancel(str(exc))
            raise

    async def finalize(self, trial: Trial) -> tuple[MetricPoint, ...]:
        if trial.id != self.trial.id:
            raise ValueError("metrics collector finalized for another Trial")
        if self.responses:
            identifiers = ", ".join(sorted(self.responses)[:3])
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
                start_ns=(
                    int(item["start_ns"])
                    if item["start_ns"] is not None else None
                ),
                end_ns=(
                    int(item["end_ns"])
                    if item["end_ns"] is not None else None
                ),
                duration_s=(
                    float(item["duration_s"])
                    if item["duration_s"] is not None else None
                ),
                availability=str(item["availability"]),
                unavailable_reason=(
                    str(item["unavailable_reason"])
                    if item["unavailable_reason"] is not None else None
                ),
            )
            for item in windows
        )
        trial.measurements.metric_counts = {
            str(name): int(value)
            for name, value in diagnostics.pop("metric_counts").items()
        }
        diagnostics.pop("metric_windows", None)
        trial.measurements.diagnostics = diagnostics
        await self.runtime.ctx.run.events.emit(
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
            if point.window == "overall"
            and point.availability == "available"
        }
        logger.info(
            "stage=metrics event=metrics.calculated "
            "run_id=%s trial_id=%s trial=%s status=%s concurrency=%s "
            "workload_rps=%s success_rate=%s "
            "ttft_p50_ms=%s ttft_p95_ms=%s "
            "tpot_p50_ms=%s tpot_p95_ms=%s "
            "completion_tokens_s=%s",
            self.runtime.ctx.run.run_id,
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
        self.finalized = True
        return points

    async def iter_turn_results(self, trial_id: str):
        if trial_id != self.trial.id:
            raise ValueError("metrics requested for another Trial")
        if not self.finalized:
            raise RuntimeError("metrics must be finalized before reading Turns")
        after_id: str | None = None
        while True:
            batch = await self.runtime.writer.call(
                self.runtime.backend.fetch_turn_results,
                trial_id,
                after_id,
                TURN_RESULT_BATCH,
            )
            if not batch:
                return
            yield batch
            after_id = batch[-1].id

    async def release_trial(self, trial_id: str) -> None:
        if trial_id != self.trial.id:
            raise ValueError("metrics released for another Trial")
        if not self.finalized:
            raise RuntimeError("metrics must be finalized before release")
        await self.runtime.writer.call(
            self.runtime.backend.release_trial,
            trial_id,
        )

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.runtime.active_trial = None


class StandardMetricsRuntime:
    def __init__(self, ctx: StageContext) -> None:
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
        scheduler = (
            ctx.run.config.get("pipeline", {})
            .get("scheduler", {})
            .get("settings", {})
        )
        values = scheduler.get("concurrencies")
        concurrency = (
            max(values)
            if isinstance(values, list) and values
            else int(scheduler.get("concurrency", 1))
        )
        self.repetitions = int(scheduler.get("repetitions", 1))
        self.backend = _MetricsBackend(ctx.settings)
        self.writer = AsyncBatchWriter(
            self.backend,
            capacity=max(1024, 8 * concurrency),
            batch_size=100,
        )
        self.active_trial: str | None = None
        self.closed = False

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
            self.repetitions,
        )

    async def close(self) -> None:
        if not self.closed:
            await self.writer.close()
            self.closed = True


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
    )


def _raw_turn_row(turn: _TurnFactSnapshot) -> tuple[object, ...]:
    measurements = {
        "lifecycle": {
            "started_ns": turn.offered_ns,
            "completed_ns": turn.turn_completed_ns,
        },
        "request": {
            "attempts": turn.attempts,
            "response_mode": turn.response_mode,
            "started_ns": turn.request_ns,
            "first_output_ns": turn.first_ns,
            "last_output_ns": turn.last_ns,
            "response_completed_ns": turn.response_completed_ns,
            "http_status": turn.http_status,
            "output_event_count": turn.output_event_count,
            "output_chars": turn.output_chars,
        },
    }
    return (
        turn.trial_id,
        turn.id,
        turn.session_id,
        turn.ordinal,
        turn.status,
        turn.started_at,
        turn.finished_at,
        turn.error,
        turn.estimated_input_tokens,
        turn.reference_output_tokens,
        orjson.dumps(turn.usage).decode(),
        orjson.dumps(measurements).decode(),
        orjson.dumps(turn.metadata).decode(),
        _integer(turn.offered_ns),
        _integer(turn.request_ns),
        turn.response_mode,
        _integer(turn.first_ns),
        _integer(turn.last_ns),
        _integer(turn.response_completed_ns),
        turn.output_event_count,
        _integer(turn.usage.get("prompt_tokens")),
        _integer(turn.usage.get("completion_tokens")),
        _integer(turn.usage.get("cached_tokens")),
        turn.attempts,
        turn.estimated_input_tokens,
    )


def _turn_measurements(value: dict[str, Any]) -> TurnMeasurements:
    return TurnMeasurements(
        lifecycle=LifecycleMeasurements(**value["lifecycle"]),
        request=RequestMeasurements(**value["request"]),
    )


def _turn_unavailable_reason(
    name: str,
    mode: str | None,
    events: int,
    completion: int | None,
    first_ns: object,
    last_ns: object,
) -> str:
    if name in {
        "ttft",
        "tpot",
        "response_drain",
        "prefill_throughput",
        "decode_throughput",
    } and mode == "non_stream":
        return "non_streaming_response"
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
