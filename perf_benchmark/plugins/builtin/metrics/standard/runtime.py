from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
import logging
import math
from typing import Any, cast

import duckdb
from perf_benchmark.core.lifecycle import METRICS_CALCULATED
from perf_benchmark.core.models import Run, Trial, Turn
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.contracts import MetricPoint
from perf_benchmark.pipeline.streaming import duckdb_connection
from perf_benchmark.plugins.builtin.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.builtin.metrics.standard.distributions import (
    REPETITION_STATISTICS,
    repetition_statistics,
)
from perf_benchmark.plugins.builtin.metrics.standard.formulas import scalar
from perf_benchmark.plugins.builtin.metrics.standard.windows import (
    MeasurementWindow,
    measurement_windows,
)

FORMULA_VERSION = "standard-window-v1"
REPETITION_FORMULA_VERSION = "repetition-v1"
logger = logging.getLogger("perf_benchmark.metrics.standard")


class _MetricsBackend:
    def __init__(self, config: dict) -> None:
        self.config = config
        self.db: duckdb.DuckDBPyConnection

    def open(self) -> None:
        self.db = duckdb_connection(self.config)
        self.db.execute("""
            CREATE TABLE turns(
              trial_id VARCHAR, turn_id VARCHAR, session_id VARCHAR,
              ordinal BIGINT, status VARCHAR, offered_ns BIGINT,
              request_ns BIGINT, finished_ns BIGINT, first_ns BIGINT,
              prompt BIGINT, completion BIGINT, cached BIGINT,
              attempts BIGINT, input_estimate BIGINT, ttft DOUBLE,
              tpot DOUBLE, e2e DOUBLE, prefill DOUBLE, decode DOUBLE,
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
        for item in items:
            kind, payload = cast(tuple[str, Any], item)
            if kind == "turn":
                row, intervals = payload
                self.db.execute(
                    "INSERT INTO turns VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    row,
                )
                if intervals:
                    self.db.executemany(
                        "INSERT INTO itl VALUES (?, ?, ?)",
                        [(row[0], row[1], value) for value in intervals],
                    )
            elif kind == "session":
                self.db.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                    payload,
                )
            elif kind == "occupancy":
                self.db.execute(
                    "INSERT INTO occupancy VALUES (?, ?, ?, ?)",
                    payload,
                )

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
            "SELECT min(request_ns), max(finished_ns) FROM turns "
            "WHERE trial_id=? AND request_ns IS NOT NULL "
            "AND finished_ns IS NOT NULL",
            [trial_id],
        )
        bounds = (
            int(raw_bounds[0]) if raw_bounds[0] is not None else None,
            int(raw_bounds[1]) if raw_bounds[1] is not None else None,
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
        request_where = (
            "trial_id=? AND request_ns>=? AND finished_ns<=?"
        )
        request_params = [trial_id, start, end]
        offered, admitted, succeeded, failed, cancelled, attempts = self._one(
            "SELECT count(*), count(*) FILTER (request_ns IS NOT NULL), "
            "count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed'), "
            "count(*) FILTER (status='cancelled'), coalesce(sum(attempts),0) "
            f"FROM turns WHERE {request_where}",
            request_params,
        )
        session_where = (
            "trial_id=? AND started_ns>=? AND finished_ns<=?"
        )
        session_params = [trial_id, start, end]
        session_row = self._one(
            "SELECT count(*), count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed'), coalesce(sum(turns),0), "
            "coalesce(sum(completed_turns),0), "
            "count(*) FILTER (completed_turns < turns) "
            f"FROM sessions WHERE {session_where}",
            session_params,
        )
        sessions_started, sessions_completed, sessions_failed = session_row[:3]
        expected_turns, completed_turns, incomplete_sessions = session_row[3:]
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
            "cancellation_rate": cancelled / offered if offered else 0.0,
            "policy_cancelled": 0,
            "policy_cancellation_rate": 0.0,
            "rejected": 0,
            "expired": 0,
            "success_rate": succeeded / offered if offered else 0.0,
            "workload_rps": succeeded / duration,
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
                sessions_completed / sessions_started if sessions_started else 0.0
            ),
        }
        for name, value in scalar_values.items():
            add_scalar(name, value)
        add_scalar("target_active_sessions", None, reason="signal_not_applicable")

        prompt = self._usage_totals(
            trial_id, start, end, "prompt", int(succeeded)
        )
        completion = self._usage_totals(
            trial_id, start, end, "completion", int(succeeded)
        )
        self._add_token_scalars(
            points,
            trial_id,
            window.name,
            duration,
            prompt,
            completion,
            int(succeeded),
        )
        points.extend(self._cache_points(
            trial_id, window.name, start, end, duration, int(succeeded)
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
            ("input_tokens", "t.prompt", "turns t", request_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", request_params, offered, "server_usage"),
            ("output_tokens", "t.completion", "turns t", request_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", request_params, offered, "server_usage"),
            ("ttft", "t.ttft", "turns t", request_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", request_params, offered, "client_clock"),
            ("tpot", "t.tpot", "turns t", request_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", request_params, offered, "client_clock"),
            ("e2e", "t.e2e", "turns t", request_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", request_params, offered, "client_clock"),
            ("prefill_throughput", "t.prefill", "turns t", request_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", request_params, offered, "server_usage"),
            ("decode_throughput", "t.decode", "turns t", request_where.replace(
                "trial_id", "t.trial_id"
            ) + " AND t.status='succeeded'", request_params, offered, "server_usage"),
            ("itl", "i.value", "itl i JOIN turns t USING(trial_id,turn_id)",
             request_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded'", request_params, offered, "transport_chunk"),
            ("session_duration", "s.duration", "sessions s",
             session_where.replace("trial_id", "s.trial_id"),
             session_params, sessions_started, "scheduler"),
            ("session_turns", "s.turns", "sessions s",
             session_where.replace("trial_id", "s.trial_id"),
             session_params, sessions_started, "scheduler"),
            ("session_first_turn_ttft", "t.ttft", "turns t",
             request_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded' AND t.ordinal=("
             "SELECT min(t2.ordinal) FROM turns t2 WHERE "
             "t2.trial_id=t.trial_id AND t2.session_id=t.session_id)",
             request_params, sessions_started, "client_clock"),
            ("session_subsequent_turn_ttft", "t.ttft", "turns t",
             request_where.replace("trial_id", "t.trial_id")
             + " AND t.status='succeeded' AND t.ordinal>("
             "SELECT min(t2.ordinal) FROM turns t2 WHERE "
             "t2.trial_id=t.trial_id AND t2.session_id=t.session_id)",
             request_params, max(0, offered - sessions_started), "client_clock"),
        )
        for spec in distributions:
            points.extend(self._distribution_points(
                trial_id, window.name, *spec
            ))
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
                stats.setdefault(statistic, (None, "no_samples"))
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
        trial_id: str,
        start: int,
        end: int,
        column: str,
        succeeded: int,
    ) -> tuple[int | None, int]:
        total, observed = self._one(
            f"SELECT sum({column}), count({column}) FROM turns "
            "WHERE trial_id=? AND request_ns>=? AND finished_ns<=? "
            "AND status='succeeded'",
            [trial_id, start, end],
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
        succeeded: int,
    ) -> None:
        prompt_total, prompt_n = prompt
        completion_total, completion_n = completion
        values = {
            "total_prompt_tokens": prompt_total,
            "total_completion_tokens": completion_total,
            "mean_input_tokens": (
                prompt_total / succeeded
                if succeeded and prompt_n == succeeded and prompt_total is not None else
                0.0 if not succeeded else None
            ),
            "mean_output_tokens": (
                completion_total / succeeded
                if succeeded
                and completion_n == succeeded
                and completion_total is not None else
                0.0 if not succeeded else None
            ),
            "workload_prompt": (
                prompt_total / duration
                if prompt_n == succeeded and prompt_total is not None else None
            ),
            "workload_completion": (
                completion_total / duration
                if completion_n == succeeded and completion_total is not None else None
            ),
            "workload_total": (
                (prompt_total + completion_total) / duration
                if prompt_n == succeeded
                and completion_n == succeeded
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
        start: int,
        end: int,
        duration: float,
        succeeded: int,
    ) -> list[MetricPoint]:
        observable, hits, cached, prompt = self._one(
            "SELECT count(cached), count(*) FILTER (cached>0), "
            "sum(cached), sum(prompt) FILTER (cached IS NOT NULL) "
            "FROM turns WHERE trial_id=? AND request_ns>=? AND finished_ns<=? "
            "AND status='succeeded'",
            [trial_id, start, end],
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
            "SELECT coalesce(sum(finished_ns-request_ns),0) FROM turns "
            "WHERE trial_id=? AND status='succeeded' "
            "AND request_ns>=? AND finished_ns<=?",
            [trial_id, start, end],
        )[0]
        return float(total) / max(1, end - start)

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


class StandardMetricsCollector:
    def __init__(
        self,
        runtime: StandardMetricsRuntime,
        trial: Trial,
    ) -> None:
        self.runtime = runtime
        self.trial = trial
        self.chunks: dict[str, list[int]] = {}
        self.closed = False

    async def record(self, fact) -> None:
        if fact.kind == "stream.chunk" and fact.turn_id is not None:
            self.chunks.setdefault(fact.turn_id, []).append(fact.at_ns)
        elif fact.kind == "scheduler.occupancy":
            await self.runtime.writer.submit((
                "occupancy",
                (
                    self.trial.id,
                    fact.data["kind"],
                    fact.at_ns,
                    fact.data["value"],
                ),
            ))
        elif fact.kind == "session.completed":
            duration_ms = float(fact.data["duration_ms"])
            await self.runtime.writer.submit((
                "session",
                (
                    self.trial.id,
                    fact.data["status"],
                    fact.at_ns - int(duration_ms * 1e6),
                    fact.at_ns,
                    duration_ms,
                    fact.data["turns"],
                    fact.data.get("completed_turns", fact.data["turns"]),
                ),
            ))

    async def complete_turn(self, turn: Turn) -> None:
        request = _integer(turn.measurements.get("request_started_ns"))
        first = _integer(turn.measurements.get("first_output_ns"))
        finished = _integer(turn.measurements.get("request_finished_ns"))
        offered = _integer(turn.measurements.get("started_ns"))
        prompt = _integer(turn.usage.get("prompt_tokens"))
        completion = _integer(turn.usage.get("completion_tokens"))
        cached = _integer(turn.usage.get("cached_tokens"))
        ttft = (
            (first - request) / 1e6
            if request is not None and first is not None else None
        )
        e2e = (
            (finished - request) / 1e6
            if request is not None and finished is not None else None
        )
        decode_ns = (
            finished - first
            if finished is not None and first is not None else None
        )
        decode_tokens = (
            completion - 1
            if completion is not None and completion > 1 else None
        )
        tpot = (
            decode_ns / 1e6 / decode_tokens
            if decode_ns is not None and decode_tokens else None
        )
        prefill = (
            prompt / (ttft / 1000)
            if prompt is not None and ttft is not None and ttft > 0 else None
        )
        decode = (
            decode_tokens / (decode_ns / 1e9)
            if decode_tokens and decode_ns and decode_ns > 0 else None
        )
        for name, value, source in (
            ("input_tokens", prompt, "server_usage"),
            ("output_tokens", completion, "server_usage"),
            ("ttft", ttft, "client_clock"),
            ("tpot", tpot, "client_clock"),
            ("e2e", e2e, "client_clock"),
            ("prefill_throughput", prefill, "server_usage"),
            ("decode_throughput", decode, "server_usage"),
        ):
            turn.metrics[name] = scalar(
                METRIC_CATALOG[name], value, source=source
            )
        chunks = self.chunks.pop(turn.id, [])
        intervals = [
            (current - previous) / 1e6
            for previous, current in zip(chunks, chunks[1:])
        ]
        await self.runtime.writer.submit((
            "turn",
            ((
                self.trial.id,
                turn.id,
                turn.session_id,
                turn.ordinal,
                turn.status,
                offered,
                request,
                finished,
                first,
                prompt,
                completion,
                cached,
                int(turn.measurements.get("attempts", 0)),
                turn.estimated_input_tokens,
                ttft,
                tpot,
                e2e,
                prefill,
                decode,
                decode_tokens,
                decode_ns,
            ), intervals),
        ))

    async def finalize(self, trial: Trial) -> tuple[MetricPoint, ...]:
        if trial.id != self.trial.id:
            raise ValueError("metrics collector finalized for another Trial")
        points, windows, diagnostics = await self.runtime.writer.call(
            self.runtime.backend.aggregate_trial,
            trial.id,
            trial.status,
            dict(trial.parameters),
            self.runtime.min_ratio,
            self.runtime.min_duration_s,
        )
        trial.measurements["metric_windows"] = windows
        trial.measurements["metric_counts"] = diagnostics.pop("metric_counts")
        trial.measurements.update(diagnostics)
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
        return points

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
        self.backend = _MetricsBackend(ctx.run.config)
        self.writer = AsyncBatchWriter(
            self.backend,
            capacity=max(100, 4 * concurrency),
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
