from __future__ import annotations

import math

from perf_benchmark.core.lifecycle import METRICS_CALCULATED
from perf_benchmark.core.models import Run, Turn
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.pipeline.streaming import duckdb_connection
from perf_benchmark.plugins.builtin.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.builtin.metrics.standard.formulas import scalar, unavailable


class StandardMetricsCollector:
    def __init__(self, ctx: StageContext) -> None:
        self.ctx = ctx
        self.db = duckdb_connection(ctx.run.config)
        self.last_chunk: dict[str, int] = {}
        self.db.execute("""
            CREATE TABLE turns(
              turn_id VARCHAR, status VARCHAR, request_ns BIGINT, first_ns BIGINT,
              completed_ns BIGINT, prompt BIGINT, completion BIGINT, cached BIGINT,
              attempts BIGINT, input_estimate BIGINT, ttft DOUBLE, tpot DOUBLE,
              e2e DOUBLE, prefill DOUBLE, decode DOUBLE
            );
            CREATE TABLE itl(turn_id VARCHAR, value DOUBLE);
            CREATE TABLE sessions(
              status VARCHAR, duration DOUBLE, turns BIGINT
            );
            CREATE TABLE occupancy(kind VARCHAR, at_ns BIGINT, value BIGINT);
        """)

    async def record(self, fact) -> None:
        if fact.kind == "stream.chunk" and fact.turn_id is not None:
            previous = self.last_chunk.get(fact.turn_id)
            if previous is not None:
                self.db.execute(
                    "INSERT INTO itl VALUES (?, ?)",
                    [fact.turn_id, (fact.at_ns - previous) / 1e6],
                )
            self.last_chunk[fact.turn_id] = fact.at_ns
        elif fact.kind == "scheduler.occupancy":
            self.db.execute(
                "INSERT INTO occupancy VALUES (?, ?, ?)",
                [fact.data["kind"], fact.at_ns, fact.data["value"]],
            )
        elif fact.kind == "session.completed":
            self.db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?)",
                [fact.data["status"], fact.data["duration_ms"], fact.data["turns"]],
            )

    async def complete_turn(self, turn: Turn) -> None:
        request = _integer(turn.measurements.get("request_started_ns"))
        first = _integer(turn.measurements.get("first_output_ns"))
        completed = _integer(turn.measurements.get("request_completed_ns"))
        prompt = _integer(turn.usage.get("prompt_tokens"))
        completion = _integer(turn.usage.get("completion_tokens"))
        cached = _integer(turn.usage.get("cached_tokens"))
        ttft = (first - request) / 1e6 if request is not None and first is not None else None
        e2e = (completed - request) / 1e6 if request is not None and completed is not None else None
        decode_ns = completed - first if completed is not None and first is not None else None
        tpot = decode_ns / 1e6 / (completion - 1) if decode_ns is not None and completion and completion > 1 else None
        prefill = prompt / (ttft / 1000) if prompt is not None and ttft and ttft > 0 else None
        decode = (completion - 1) / (decode_ns / 1e9) if completion and completion > 1 and decode_ns and decode_ns > 0 else None
        values = {
            "input_tokens": (prompt, "tokens", "server_usage"),
            "output_tokens": (completion, "tokens", "server_usage"),
            "ttft": (ttft, "ms", "client_clock"),
            "tpot": (tpot, "ms/token", "client_clock"),
            "e2e": (e2e, "ms", "client_clock"),
            "prefill_throughput": (prefill, "tokens/s", "server_usage"),
            "decode_throughput": (decode, "tokens/s", "server_usage"),
        }
        for name, (value, _unit, source) in values.items():
            turn.metrics[name] = scalar(METRIC_CATALOG[name], value, source=source)
        self.db.execute(
            "INSERT INTO turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [turn.id, turn.status, request, first, completed, prompt, completion, cached,
             int(turn.measurements.get("attempts", 0)), turn.estimated_input_tokens,
             ttft, tpot, e2e, prefill, decode],
        )
        self.last_chunk.pop(turn.id, None)

    async def finalize(self, run: Run) -> None:
        result = {name: unavailable(definition, "not_observed") for name, definition in METRIC_CATALOG.items()}
        offered, succeeded, failed, cancelled = self.db.execute(
            "SELECT count(*), count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed'), count(*) FILTER (status='cancelled') FROM turns"
        ).fetchone()
        bounds = self.db.execute(
            "SELECT min(request_ns), max(completed_ns) FROM turns "
            "WHERE request_ns IS NOT NULL AND completed_ns IS NOT NULL"
        ).fetchone()
        duration = (bounds[1] - bounds[0]) / 1e9 if bounds[0] is not None and bounds[1] > bounds[0] else None
        scalars = {
            "offered": offered, "admitted": offered, "succeeded": succeeded,
            "failed": failed, "cancelled": cancelled,
            "cancellation_rate": cancelled / offered if offered else 0.0,
            "policy_cancelled": 0, "policy_cancellation_rate": 0.0,
            "rejected": 0, "expired": 0,
            "success_rate": succeeded / offered if offered else 0.0,
            "workload_rps": succeeded / duration if duration else None,
            "attempts": self._sum("attempts"), "retries": 0,
            "total_prompt_tokens": self._sum("prompt"),
            "total_completion_tokens": self._sum("completion"),
            "mean_input_tokens": self._avg("prompt"),
            "mean_output_tokens": self._avg("completion"),
        }
        prompt = scalars["total_prompt_tokens"]
        completion = scalars["total_completion_tokens"]
        scalars.update({
            "workload_prompt": prompt / duration if duration and prompt is not None else None,
            "workload_completion": completion / duration if duration and completion is not None else None,
            "workload_total": (prompt + completion) / duration
            if duration and prompt is not None and completion is not None else None,
            "target_concurrency": self.ctx.run.trial.measurements.get("target_concurrency"),
            "target_active_sessions": self.ctx.run.trial.measurements.get("target_concurrency"),
            "successful_concurrency": self._sum_duration("e2e") / 1000 / duration if duration else None,
        })
        session_counts = self.db.execute(
            "SELECT count(*), count(*) FILTER (status='succeeded'), "
            "count(*) FILTER (status='failed') FROM sessions"
        ).fetchone()
        scalars.update({
            "sessions_started": session_counts[0], "sessions_completed": session_counts[1],
            "sessions_failed": session_counts[2],
            "session_completed_turns_total": self._sum("turns", table="sessions"),
            "session_expected_turns_total": self._sum("turns", table="sessions"),
            "session_incomplete_count": session_counts[0] - session_counts[1],
            "session_arrival_rate": session_counts[0] / duration if duration else None,
            "session_success_rate": session_counts[1] / session_counts[0] if session_counts[0] else 0.0,
            "actual_in_flight_concurrency": self._occupancy("in_flight", bounds),
            "actual_active_sessions": self._occupancy("active_sessions", bounds),
        })
        for name, value in scalars.items():
            if name in METRIC_CATALOG:
                result[name] = scalar(METRIC_CATALOG[name], value, source="measurement")
        for name, column, table, eligible, source in (
            ("input_tokens", "prompt", "turns", offered, "server_usage"),
            ("output_tokens", "completion", "turns", offered, "server_usage"),
            ("ttft", "ttft", "turns", offered, "client_clock"),
            ("tpot", "tpot", "turns", offered, "client_clock"),
            ("e2e", "e2e", "turns", offered, "client_clock"),
            ("prefill_throughput", "prefill", "turns", offered, "server_usage"),
            ("decode_throughput", "decode", "turns", offered, "server_usage"),
            ("itl", "value", "itl", offered, "sse_chunk"),
            ("session_duration", "duration", "sessions", session_counts[0], "scheduler"),
            ("session_turns", "turns", "sessions", session_counts[0], "scheduler"),
        ):
            result[name] = self._distribution(name, column, table, eligible, source)
        observable = int(self.db.execute("SELECT count(*) FROM turns WHERE cached IS NOT NULL").fetchone()[0])
        cached = self._sum("cached")
        cache_hits = int(self.db.execute("SELECT count(*) FROM turns WHERE cached > 0").fetchone()[0])
        result["token_cache_observable_requests"] = scalar(
            METRIC_CATALOG["token_cache_observable_requests"], observable, source="server_usage"
        )
        result["token_cache_observation_rate"] = scalar(
            METRIC_CATALOG["token_cache_observation_rate"], observable / offered if offered else 0.0,
            source="server_usage",
        )
        if observable:
            result["total_cached_tokens"] = scalar(METRIC_CATALOG["total_cached_tokens"], cached)
            result["total_new_prompt_tokens"] = scalar(
                METRIC_CATALOG["total_new_prompt_tokens"], prompt - cached if prompt is not None else None
            )
            result["token_cache_hit_requests"] = scalar(
                METRIC_CATALOG["token_cache_hit_requests"], cache_hits
            )
            result["token_cache_request_hit_rate"] = scalar(
                METRIC_CATALOG["token_cache_request_hit_rate"], cache_hits / observable
            )
            result["token_cache_token_hit_rate"] = scalar(
                METRIC_CATALOG["token_cache_token_hit_rate"],
                cached / prompt if prompt else 0.0,
            )
        else:
            for name in (
                "total_cached_tokens", "total_new_prompt_tokens", "token_cache_hit_requests",
                "token_cache_request_hit_rate", "token_cache_token_hit_rate",
                "workload_cached_prompt", "workload_new_prompt",
            ):
                result[name] = unavailable(METRIC_CATALOG[name], "usage_not_reported")
        for name in ("goodput_qualified", "goodput_rate", "goodput_percentage"):
            result[name] = unavailable(METRIC_CATALOG[name], "slo_not_configured")
        run.metrics = result
        run.counts.update({
            "offered": offered, "succeeded": succeeded,
            "failed": failed, "cancelled": cancelled,
        })
        await self.ctx.run.events.emit(
            METRICS_CALCULATED, stage="metrics",
            data={"metrics": len(result), "turns": offered},
        )

    def _distribution(self, name, column, table, eligible, source):
        definition = METRIC_CATALOG[name]
        row = self.db.execute(f"""
            SELECT count({column}), avg({column}), stddev_pop({column}), min({column}), max({column}),
                   quantile_cont({column}, [0.01,0.05,0.10,0.50,0.90,0.95,0.99])
            FROM {table} WHERE {column} IS NOT NULL
        """).fetchone()
        if not row[0]:
            point = unavailable(definition, "no_samples")
            point["statistics"]["n"] = 0
            point["statistics"]["eligible_n"] = eligible
            point["source"] = source
            return point
        trim = self.db.execute(f"""
            SELECT avg(value) FROM (
              SELECT {column} AS value, row_number() OVER (ORDER BY {column}) AS rn,
                     count(*) OVER () AS n FROM {table} WHERE {column} IS NOT NULL
            ) WHERE rn > floor(n * 0.1) AND rn <= n - floor(n * 0.1)
        """).fetchone()[0]
        quantiles = row[5]
        stats = {
            "n": row[0], "eligible_n": eligible, "am": row[1],
            "std": row[2] or 0.0, "tm": trim,
            "p1": quantiles[0], "p5": quantiles[1], "p10": quantiles[2],
            "p50": quantiles[3], "p90": quantiles[4], "p95": quantiles[5],
            "p99": quantiles[6], "min": row[3], "max": row[4],
        }
        if "hm" in definition.statistics:
            hm = self.db.execute(
                f"SELECT count(*) / sum(1.0 / {column}) FROM {table} WHERE {column} > 0"
            ).fetchone()[0]
            stats["hm"] = hm
        if "twm" in definition.statistics:
            stats["twm"] = None
        return {
            "unit": definition.unit, "availability": "available",
            "unavailable_reason": None, "source": source, "statistics": stats,
        }

    def _sum(self, column, table="turns"):
        value = self.db.execute(f"SELECT sum({column}) FROM {table}").fetchone()[0]
        return int(value) if isinstance(value, int) else value

    def _avg(self, column):
        return self.db.execute(f"SELECT avg({column}) FROM turns").fetchone()[0]

    def _sum_duration(self, column):
        return self.db.execute(f"SELECT coalesce(sum({column}), 0) FROM turns").fetchone()[0]

    def _occupancy(self, kind, bounds):
        if bounds[0] is None or bounds[1] is None or bounds[1] <= bounds[0]:
            return None
        row = self.db.execute("""
            SELECT sum(value * (next_ns - at_ns)) / ? FROM (
              SELECT at_ns, value, lead(at_ns, 1, ?) OVER (ORDER BY at_ns) AS next_ns
              FROM occupancy WHERE kind = ?
            )
        """, [bounds[1] - bounds[0], bounds[1], kind]).fetchone()[0]
        return float(row) if row is not None and math.isfinite(float(row)) else None

    async def close(self) -> None:
        self.db.close()


class StandardMetrics:
    async def bind(self, run: Run, ctx: StageContext) -> StandardMetricsCollector:
        del run
        return StandardMetricsCollector(ctx)


def _integer(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        "standard", "metrics", StandardMetrics, "2",
        "Online DuckDB measurement collector and exact final metrics",
    ))


__all__ = ["StandardMetrics", "StandardMetricsCollector", "register"]
