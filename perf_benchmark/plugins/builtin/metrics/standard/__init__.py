from __future__ import annotations

import math

from perf_benchmark.core.lifecycle import METRICS_CALCULATED
from perf_benchmark.core.models import Run, Turn
from perf_benchmark.pipeline.async_writer import AsyncBatchWriter
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import duckdb_connection
from perf_benchmark.plugins.builtin.metrics.standard.catalog import (
    METRIC_CATALOG,
)
from perf_benchmark.plugins.builtin.metrics.standard.formulas import (
    scalar,
    unavailable,
)


class _MetricsBackend:
    def __init__(self, config: dict) -> None:
        self.config = config
        self.db = None

    def open(self) -> None:
        self.db = duckdb_connection(self.config)
        self.db.execute("""
            CREATE TABLE turns(
              turn_id VARCHAR, session_id VARCHAR, ordinal BIGINT,
              status VARCHAR, request_ns BIGINT, finished_ns BIGINT,
              first_ns BIGINT, prompt BIGINT, completion BIGINT,
              cached BIGINT, attempts BIGINT, input_estimate BIGINT,
              ttft DOUBLE, tpot DOUBLE, e2e DOUBLE,
              prefill DOUBLE, decode DOUBLE
            );
            CREATE TABLE itl(turn_id VARCHAR, value DOUBLE);
            CREATE TABLE sessions(
              status VARCHAR, duration DOUBLE, turns BIGINT
            );
            CREATE TABLE occupancy(
              kind VARCHAR, at_ns BIGINT, value BIGINT
            );
        """)

    def write_batch(self, items: list[object]) -> None:
        for kind, payload in items:
            if kind == "turn":
                row, intervals = payload
                self.db.execute(
                    "INSERT INTO turns VALUES "
                    "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    row,
                )
                if intervals:
                    self.db.executemany(
                        "INSERT INTO itl VALUES (?, ?)",
                        [(row[0], value) for value in intervals],
                    )
            elif kind == "session":
                self.db.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?)", payload
                )
            elif kind == "occupancy":
                self.db.execute(
                    "INSERT INTO occupancy VALUES (?, ?, ?)", payload
                )

    def aggregate(
        self,
        target_concurrency: int | None,
    ) -> tuple[dict, dict[str, int]]:
        result = {
            name: unavailable(definition, "not_observed")
            for name, definition in METRIC_CATALOG.items()
        }
        counts = self.db.execute(
            "SELECT count(*), "
            "count(*) FILTER (request_ns IS NOT NULL), "
            "count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed'), "
            "count(*) FILTER (status='cancelled') FROM turns"
        ).fetchone()
        offered, admitted, succeeded, failed, cancelled = counts
        bounds = self.db.execute(
            "SELECT min(request_ns), max(finished_ns) FROM turns "
            "WHERE request_ns IS NOT NULL AND finished_ns IS NOT NULL"
        ).fetchone()
        duration = (
            (bounds[1] - bounds[0]) / 1e9
            if bounds[0] is not None and bounds[1] > bounds[0]
            else None
        )
        prompt = self._sum("prompt", "status='succeeded'")
        completion = self._sum("completion", "status='succeeded'")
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
            "workload_rps": succeeded / duration if duration else None,
            "attempts": self._sum("attempts"),
            "retries": 0,
            "total_prompt_tokens": prompt,
            "total_completion_tokens": completion,
            "mean_input_tokens": self._avg(
                "prompt", "status='succeeded'"
            ),
            "mean_output_tokens": self._avg(
                "completion", "status='succeeded'"
            ),
            "workload_prompt": (
                prompt / duration
                if duration and prompt is not None
                else None
            ),
            "workload_completion": (
                completion / duration
                if duration and completion is not None
                else None
            ),
            "workload_total": (
                (prompt + completion) / duration
                if duration
                and prompt is not None
                and completion is not None
                else None
            ),
            "target_concurrency": target_concurrency,
            "target_active_sessions": target_concurrency,
            "successful_concurrency": (
                self._sum("e2e", "status='succeeded'")
                / 1000
                / duration
                if duration
                else None
            ),
            "actual_in_flight_concurrency": self._occupancy(
                "in_flight", bounds
            ),
            "actual_active_sessions": self._occupancy(
                "active_sessions", bounds
            ),
        }
        session_counts = self.db.execute(
            "SELECT count(*), "
            "count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed') FROM sessions"
        ).fetchone()
        scalar_values.update({
            "sessions_started": session_counts[0],
            "sessions_completed": session_counts[1],
            "sessions_failed": session_counts[2],
            "session_completed_turns_total": self._sum(
                "turns", table="sessions"
            ),
            "session_expected_turns_total": self._sum(
                "turns", table="sessions"
            ),
            "session_incomplete_count": (
                session_counts[0] - session_counts[1]
            ),
            "session_arrival_rate": (
                session_counts[0] / duration if duration else None
            ),
            "session_success_rate": (
                session_counts[1] / session_counts[0]
                if session_counts[0]
                else 0.0
            ),
        })
        for name, value in scalar_values.items():
            if name in METRIC_CATALOG:
                result[name] = scalar(
                    METRIC_CATALOG[name],
                    value,
                    source="measurement",
                )

        distributions = (
            ("input_tokens", "prompt", "turns", offered, "server_usage", ""),
            ("output_tokens", "completion", "turns", offered, "server_usage", ""),
            ("ttft", "ttft", "turns", offered, "client_clock", ""),
            ("tpot", "tpot", "turns", offered, "client_clock", ""),
            ("e2e", "e2e", "turns", offered, "client_clock", ""),
            (
                "prefill_throughput",
                "prefill",
                "turns",
                offered,
                "server_usage",
                "",
            ),
            (
                "decode_throughput",
                "decode",
                "turns",
                offered,
                "server_usage",
                "",
            ),
            (
                "itl",
                "value",
                "itl JOIN turns USING(turn_id)",
                offered,
                "transport_chunk",
                "",
            ),
            (
                "session_duration",
                "duration",
                "sessions",
                session_counts[0],
                "scheduler",
                "",
            ),
            (
                "session_turns",
                "turns",
                "sessions",
                session_counts[0],
                "scheduler",
                "",
            ),
            (
                "session_first_turn_ttft",
                "ttft",
                "turns",
                session_counts[0],
                "client_clock",
                "AND ordinal = (SELECT min(t2.ordinal) FROM turns t2 "
                "WHERE t2.session_id=turns.session_id)",
            ),
            (
                "session_subsequent_turn_ttft",
                "ttft",
                "turns",
                max(0, offered - session_counts[0]),
                "client_clock",
                "AND ordinal > (SELECT min(t2.ordinal) FROM turns t2 "
                "WHERE t2.session_id=turns.session_id)",
            ),
        )
        for name, column, table, eligible, source, extra in distributions:
            result[name] = self._distribution(
                name, column, table, eligible, source, extra
            )

        observable = int(self.db.execute(
            "SELECT count(*) FROM turns "
            "WHERE status='succeeded' AND cached IS NOT NULL"
        ).fetchone()[0])
        result["token_cache_observable_requests"] = scalar(
            METRIC_CATALOG["token_cache_observable_requests"],
            observable,
            source="server_usage",
        )
        result["token_cache_observation_rate"] = scalar(
            METRIC_CATALOG["token_cache_observation_rate"],
            observable / succeeded if succeeded else 0.0,
            source="server_usage",
        )
        if succeeded and observable == succeeded:
            cached = self._sum(
                "cached", "status='succeeded' AND cached IS NOT NULL"
            )
            prompt_observed = self._sum(
                "prompt", "status='succeeded' AND cached IS NOT NULL"
            )
            cache_hits = int(self.db.execute(
                "SELECT count(*) FROM turns "
                "WHERE status='succeeded' AND cached > 0"
            ).fetchone()[0])
            new_prompt = (
                prompt_observed - cached
                if prompt_observed is not None and cached is not None
                else None
            )
            cache_values = {
                "total_cached_tokens": cached,
                "total_new_prompt_tokens": new_prompt,
                "token_cache_hit_requests": cache_hits,
                "token_cache_request_hit_rate": cache_hits / observable,
                "token_cache_token_hit_rate": (
                    cached / prompt_observed if prompt_observed else 0.0
                ),
                "workload_cached_prompt": (
                    cached / duration if duration else None
                ),
                "workload_new_prompt": (
                    new_prompt / duration
                    if duration and new_prompt is not None
                    else None
                ),
            }
            for name, value in cache_values.items():
                result[name] = scalar(
                    METRIC_CATALOG[name],
                    value,
                    source="server_usage",
                )
        else:
            reason = (
                "usage_not_reported" if not observable
                else "partial_usage"
            )
            for name in (
                "total_cached_tokens",
                "total_new_prompt_tokens",
                "token_cache_hit_requests",
                "token_cache_request_hit_rate",
                "token_cache_token_hit_rate",
                "workload_cached_prompt",
                "workload_new_prompt",
            ):
                result[name] = unavailable(METRIC_CATALOG[name], reason)
        for name in (
            "goodput_qualified",
            "goodput_rate",
            "goodput_percentage",
        ):
            result[name] = unavailable(
                METRIC_CATALOG[name], "slo_not_configured"
            )
        return result, {
            "offered": offered,
            "admitted": admitted,
            "succeeded": succeeded,
            "failed": failed,
            "cancelled": cancelled,
        }

    def _distribution(
        self,
        name,
        column,
        table,
        eligible,
        source,
        extra,
    ):
        definition = METRIC_CATALOG[name]
        status = (
            "AND turns.status='succeeded'"
            if "turns" in table
            else ""
        )
        row = self.db.execute(f"""
            SELECT count({column}), avg({column}), stddev_pop({column}),
                   min({column}), max({column}),
                   quantile_cont(
                     {column},
                     [0.01,0.05,0.10,0.50,0.90,0.95,0.99]
                   )
            FROM {table}
            WHERE {column} IS NOT NULL {status} {extra}
        """).fetchone()
        if not row[0]:
            point = unavailable(definition, "no_samples")
            point["statistics"]["n"] = 0
            point["statistics"]["eligible_n"] = eligible
            point["source"] = source
            return point
        trim = self.db.execute(f"""
            SELECT avg(value) FROM (
              SELECT {column} AS value,
                     row_number() OVER (ORDER BY {column}) AS rn,
                     count(*) OVER () AS n
              FROM {table}
              WHERE {column} IS NOT NULL {status} {extra}
            )
            WHERE rn > floor(n * 0.1)
              AND rn <= n - floor(n * 0.1)
        """).fetchone()[0]
        quantiles = row[5]
        stats = {
            "n": row[0],
            "eligible_n": eligible,
            "am": row[1],
            "std": row[2] or 0.0,
            "tm": trim,
            "p1": quantiles[0],
            "p5": quantiles[1],
            "p10": quantiles[2],
            "p50": quantiles[3],
            "p90": quantiles[4],
            "p95": quantiles[5],
            "p99": quantiles[6],
            "min": row[3],
            "max": row[4],
        }
        if "hm" in definition.statistics:
            stats["hm"] = self.db.execute(f"""
                SELECT count(*) / sum(1.0 / {column})
                FROM {table}
                WHERE {column} > 0 {status} {extra}
            """).fetchone()[0]
        if "twm" in definition.statistics:
            stats["twm"] = self._token_weighted(name)
        return {
            "unit": definition.unit,
            "availability": "available",
            "unavailable_reason": None,
            "source": source,
            "statistics": stats,
        }

    def _token_weighted(self, name: str) -> float | None:
        if name == "tpot":
            query = """
                SELECT sum(finished_ns-first_ns)/1000000.0
                       / sum(completion-1)
                FROM turns
                WHERE status='succeeded'
                  AND first_ns IS NOT NULL
                  AND finished_ns >= first_ns
                  AND completion > 1
            """
        elif name == "decode_throughput":
            query = """
                SELECT sum((completion-1)*decode) / sum(completion-1)
                FROM turns
                WHERE status='succeeded'
                  AND decode IS NOT NULL
                  AND completion > 1
            """
        elif name == "prefill_throughput":
            query = """
                SELECT sum(prompt*prefill) / sum(prompt)
                FROM turns
                WHERE status='succeeded'
                  AND prefill IS NOT NULL
                  AND prompt > 0
            """
        else:
            return None
        value = self.db.execute(query).fetchone()[0]
        return float(value) if value is not None else None

    def _occupancy(self, kind: str, bounds) -> float | None:
        start, end = bounds
        if start is None or end is None or end <= start:
            return None
        rows = self.db.execute(
            "SELECT at_ns, value FROM occupancy "
            "WHERE kind=? AND at_ns<=? ORDER BY at_ns",
            [kind, end],
        ).fetchall()
        value = 0
        cursor = start
        area = 0
        for at_ns, next_value in rows:
            if at_ns <= start:
                value = next_value
                continue
            if at_ns >= end:
                break
            area += value * (at_ns - cursor)
            cursor = at_ns
            value = next_value
        area += value * (end - cursor)
        return area / (end - start)

    def _sum(
        self,
        column,
        where: str = "",
        *,
        table: str = "turns",
    ):
        clause = f" WHERE {where}" if where else ""
        value = self.db.execute(
            f"SELECT sum({column}) FROM {table}{clause}"
        ).fetchone()[0]
        return int(value) if isinstance(value, int) else value

    def _avg(self, column, where: str = ""):
        clause = f" WHERE {where}" if where else ""
        return self.db.execute(
            f"SELECT avg({column}) FROM turns{clause}"
        ).fetchone()[0]

    def close(self) -> None:
        if self.db is not None:
            self.db.close()


class StandardMetricsCollector:
    def __init__(self, ctx: StageContext) -> None:
        self.ctx = ctx
        self.backend = _MetricsBackend(ctx.run.config)
        scheduler = ctx.run.config.get("pipeline", {}).get(
            "scheduler", {}
        )
        concurrency = int(
            scheduler.get("settings", {}).get("concurrency", 1)
        )
        self.writer = AsyncBatchWriter(
            self.backend,
            capacity=max(100, 4 * concurrency),
            batch_size=100,
        )
        self.chunks: dict[str, list[int]] = {}
        self.closed = False

    async def start(self) -> None:
        await self.writer.start()

    async def record(self, fact) -> None:
        if fact.kind == "stream.chunk" and fact.turn_id is not None:
            self.chunks.setdefault(fact.turn_id, []).append(fact.at_ns)
        elif fact.kind == "scheduler.occupancy":
            await self.writer.submit((
                "occupancy",
                (
                    fact.data["kind"],
                    fact.at_ns,
                    fact.data["value"],
                ),
            ))
        elif fact.kind == "session.completed":
            await self.writer.submit((
                "session",
                (
                    fact.data["status"],
                    fact.data["duration_ms"],
                    fact.data["turns"],
                ),
            ))

    async def complete_turn(self, turn: Turn) -> None:
        request = _integer(
            turn.measurements.get("request_started_ns")
        )
        first = _integer(turn.measurements.get("first_output_ns"))
        finished = _integer(
            turn.measurements.get("request_finished_ns")
        )
        prompt = _integer(turn.usage.get("prompt_tokens"))
        completion = _integer(turn.usage.get("completion_tokens"))
        cached = _integer(turn.usage.get("cached_tokens"))
        ttft = (
            (first - request) / 1e6
            if request is not None and first is not None
            else None
        )
        e2e = (
            (finished - request) / 1e6
            if request is not None and finished is not None
            else None
        )
        decode_ns = (
            finished - first
            if finished is not None and first is not None
            else None
        )
        tpot = (
            decode_ns / 1e6 / (completion - 1)
            if decode_ns is not None
            and completion is not None
            and completion > 1
            else None
        )
        prefill = (
            prompt / (ttft / 1000)
            if prompt is not None and ttft is not None and ttft > 0
            else None
        )
        decode = (
            (completion - 1) / (decode_ns / 1e9)
            if completion is not None
            and completion > 1
            and decode_ns is not None
            and decode_ns > 0
            else None
        )
        values = {
            "input_tokens": (prompt, "server_usage"),
            "output_tokens": (completion, "server_usage"),
            "ttft": (ttft, "client_clock"),
            "tpot": (tpot, "client_clock"),
            "e2e": (e2e, "client_clock"),
            "prefill_throughput": (prefill, "server_usage"),
            "decode_throughput": (decode, "server_usage"),
        }
        for name, (value, source) in values.items():
            turn.metrics[name] = scalar(
                METRIC_CATALOG[name], value, source=source
            )
        chunks = self.chunks.pop(turn.id, [])
        intervals = [
            (current - previous) / 1e6
            for previous, current in zip(chunks, chunks[1:])
        ]
        row = (
            turn.id,
            turn.session_id,
            turn.ordinal,
            turn.status,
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
        )
        await self.writer.submit(("turn", (row, intervals)))

    async def finalize(self, run: Run) -> None:
        result, counts = await self.writer.call(
            self.backend.aggregate,
            self.ctx.run.trial.measurements.get(
                "target_concurrency"
            ),
        )
        run.metrics = result
        run.counts.update(counts)
        await self.ctx.run.events.emit(
            METRICS_CALCULATED,
            stage="metrics",
            data={
                "metrics": len(result),
                "turns": counts["offered"],
            },
        )

    async def close(self) -> None:
        if not self.closed:
            await self.writer.close()
            self.closed = True


class StandardMetrics:
    async def bind(
        self,
        run: Run,
        ctx: StageContext,
    ) -> StandardMetricsCollector:
        del run
        collector = StandardMetricsCollector(ctx)
        await collector.start()
        return collector


def _integer(value):
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool)
        else None
    )


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "standard",
        "metrics",
        StandardMetrics,
        "3",
        "Non-blocking online facts and exact DuckDB aggregates",
    ))


__all__ = [
    "StandardMetrics",
    "StandardMetricsCollector",
    "register",
]
