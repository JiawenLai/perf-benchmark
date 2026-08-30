from __future__ import annotations

import logging
from typing import Any

from perf_benchmark.core.lifecycle import METRICS_CALCULATED, METRICS_UNAVAILABLE
from perf_benchmark.core.models import Run, Session, Turn
from perf_benchmark.pipeline.context import StageContext
from perf_benchmark.pipeline.registry import PluginSpec, StageRegistry
from perf_benchmark.plugins.builtin.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.builtin.metrics.standard.formulas import (
    distribution,
    scalar,
    time_weighted,
    unavailable,
)

logger = logging.getLogger("perf_benchmark.metrics.standard")


class StandardMetrics:
    async def calculate(self, run: Run, ctx: StageContext) -> Run:
        for turn in run.turns:
            turn.metrics = self._turn_metrics(turn)
        for session in run.sessions:
            session.metrics = self._session_metrics(session)
        for trial in run.trials:
            trial.metrics = self._aggregate(trial.turns, trial.sessions, [trial])
        run.metrics = self._aggregate(run.turns, run.sessions, run.trials)
        unavailable_names = tuple(
            name for name, point in run.metrics.items()
            if point.get("availability") != "available"
        )
        if unavailable_names:
            await ctx.run.events.emit(
                METRICS_UNAVAILABLE,
                stage="metrics",
                data={"count": len(unavailable_names), "metrics": unavailable_names},
            )
        await ctx.run.events.emit(
            METRICS_CALCULATED,
            stage="metrics",
            data={"catalog": len(run.metrics), "unavailable": len(unavailable_names)},
        )
        logger.info(
            "metrics calculated run_id=%s catalog=%d available=%d",
            run.id,
            len(run.metrics),
            sum(item["availability"] == "available" for item in run.metrics.values()),
        )
        return run

    def _turn_metrics(self, turn: Turn) -> dict[str, dict]:
        measurements = turn.measurements
        started = self._integer(measurements.get("request_sent_ns")) or self._integer(
            measurements.get("started_ns")
        )
        first = self._integer(measurements.get("first_output_ns"))
        completed = self._integer(measurements.get("completed_ns"))
        prompt = self._integer(measurements.get("prompt_tokens"))
        prompt_source = "server_usage"
        if prompt is None:
            prompt = self._integer(turn.metadata.get("input_tokens"))
            prompt_source = "selector_tokenizer"
        completion = self._integer(measurements.get("completion_tokens"))
        result: dict[str, dict] = {}
        if prompt is not None:
            result["input_tokens"] = scalar(
                METRIC_CATALOG["input_tokens"], prompt, source=prompt_source
            )
        if completion is not None:
            result["output_tokens"] = scalar(
                METRIC_CATALOG["output_tokens"], completion, source="server_usage"
            )
        if started is not None and completed is not None and completed >= started:
            result["e2e"] = scalar(
                METRIC_CATALOG["e2e"], (completed - started) / 1e6, source="client_clock"
            )
        if started is not None and first is not None and first >= started:
            ttft_ms = (first - started) / 1e6
            result["ttft"] = scalar(
                METRIC_CATALOG["ttft"], ttft_ms, source="sse_first_chunk"
            )
            if prompt is not None and ttft_ms > 0:
                result["prefill_throughput"] = scalar(
                    METRIC_CATALOG["prefill_throughput"],
                    prompt / (ttft_ms / 1000),
                    source="client_clock",
                )
        if first is not None and completed is not None and completion is not None:
            decode_ms = (completed - first) / 1e6
            if completion > 1 and decode_ms >= 0:
                result["tpot"] = scalar(
                    METRIC_CATALOG["tpot"],
                    decode_ms / (completion - 1),
                    source="client_clock",
                )
            if completion > 1 and decode_ms > 0:
                result["decode_throughput"] = scalar(
                    METRIC_CATALOG["decode_throughput"],
                    (completion - 1) / (decode_ms / 1000),
                    source="client_clock",
                )
        offsets = [int(value) for value in measurements.get("output_chunk_offsets_ns", [])]
        intervals = [(current - previous) / 1e6 for previous, current in zip(offsets, offsets[1:])]
        if intervals:
            result["itl"] = distribution(
                METRIC_CATALOG["itl"],
                intervals,
                eligible_n=max(0, len(offsets) - 1),
                source="sse_chunk",
            )
        return result

    def _session_metrics(self, session: Session) -> dict[str, dict]:
        result: dict[str, dict] = {}
        started = self._integer(session.measurements.get("started_ns"))
        completed = self._integer(session.measurements.get("completed_ns"))
        if started is not None and completed is not None and completed >= started:
            result["session_duration"] = scalar(
                METRIC_CATALOG["session_duration"],
                (completed - started) / 1e6,
                source="client_clock",
            )
        completed_turns = sum(turn.status == "succeeded" for turn in session.turns)
        result["session_turns"] = scalar(
            METRIC_CATALOG["session_turns"], completed_turns, source="scheduler"
        )
        successful = [turn for turn in session.turns if turn.status == "succeeded"]
        if successful:
            first_ttft = self._metric_value(successful[0], "ttft")
            if first_ttft is not None:
                result["session_first_turn_ttft"] = scalar(
                    METRIC_CATALOG["session_first_turn_ttft"],
                    first_ttft,
                    source="sse_first_chunk",
                )
            subsequent = [
                value
                for turn in successful[1:]
                if (value := self._metric_value(turn, "ttft")) is not None
            ]
            if subsequent:
                result["session_subsequent_turn_ttft"] = distribution(
                    METRIC_CATALOG["session_subsequent_turn_ttft"],
                    subsequent,
                    eligible_n=len(successful) - 1,
                    source="sse_first_chunk",
                )
        return result

    def _aggregate(self, turns: list[Turn], sessions: list[Session], trials: list) -> dict:
        result = {name: unavailable(definition, "not_observed") for name, definition in METRIC_CATALOG.items()}
        for name in ("goodput_qualified", "goodput_rate", "goodput_percentage"):
            result[name] = unavailable(METRIC_CATALOG[name], "slo_not_configured")
        offered = len(turns)
        admitted = sum(self._integer(turn.measurements.get("started_ns")) is not None for turn in turns)
        succeeded_turns = [turn for turn in turns if turn.status == "succeeded"]
        succeeded = len(succeeded_turns)
        failed = sum(turn.status in {"failed", "skipped"} for turn in turns)
        cancelled = sum(turn.status == "cancelled" for turn in turns)
        attempts = sum(int(turn.measurements.get("attempts", 0)) for turn in turns)
        duration_ns = self._duration_ns(trials, turns)
        duration_s = duration_ns / 1e9 if duration_ns and duration_ns > 0 else None
        values = {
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
            "workload_rps": succeeded / duration_s if duration_s else None,
            "attempts": attempts,
            "retries": 0,
        }
        for name, value in values.items():
            result[name] = scalar(METRIC_CATALOG[name], value, source="scheduler")

        prompt = self._metric_values(succeeded_turns, "input_tokens")
        completion = self._metric_values(succeeded_turns, "output_tokens")
        self._token_scalars(result, prompt, completion, succeeded, duration_s)
        self._distributions(result, succeeded_turns, sessions, succeeded)
        self._cache_metrics(result, succeeded_turns, duration_s)
        self._scheduler_metrics(result, succeeded_turns, sessions, trials, duration_ns)
        return result

    def _token_scalars(
        self,
        result: dict[str, dict],
        prompt: list[float],
        completion: list[float],
        succeeded: int,
        duration_s: float | None,
    ) -> None:
        if succeeded and len(prompt) == succeeded:
            total_prompt = sum(prompt)
            result["total_prompt_tokens"] = scalar(
                METRIC_CATALOG["total_prompt_tokens"], total_prompt, source="usage_or_tokenizer"
            )
            result["mean_input_tokens"] = scalar(
                METRIC_CATALOG["mean_input_tokens"], total_prompt / succeeded
            )
            result["workload_prompt"] = scalar(
                METRIC_CATALOG["workload_prompt"],
                total_prompt / duration_s if duration_s else None,
            )
        if succeeded and len(completion) == succeeded:
            total_completion = sum(completion)
            result["total_completion_tokens"] = scalar(
                METRIC_CATALOG["total_completion_tokens"],
                total_completion,
                source="server_usage",
            )
            result["mean_output_tokens"] = scalar(
                METRIC_CATALOG["mean_output_tokens"], total_completion / succeeded
            )
            result["workload_completion"] = scalar(
                METRIC_CATALOG["workload_completion"],
                total_completion / duration_s if duration_s else None,
            )
        if succeeded and len(prompt) == succeeded and len(completion) == succeeded:
            result["workload_total"] = scalar(
                METRIC_CATALOG["workload_total"],
                (sum(prompt) + sum(completion)) / duration_s if duration_s else None,
            )

    def _distributions(
        self,
        result: dict[str, dict],
        turns: list[Turn],
        sessions: list[Session],
        eligible: int,
    ) -> None:
        for name, source in (
            ("input_tokens", "usage_or_tokenizer"),
            ("output_tokens", "server_usage"),
            ("ttft", "sse_first_chunk"),
            ("e2e", "client_clock"),
        ):
            result[name] = distribution(
                METRIC_CATALOG[name],
                self._metric_values(turns, name),
                eligible_n=eligible,
                source=source,
            )
        completion_weights = [
            max(0, int(turn.measurements.get("completion_tokens", 0)) - 1)
            for turn in turns
            if self._metric_value(turn, "tpot") is not None
        ]
        result["tpot"] = distribution(
            METRIC_CATALOG["tpot"],
            self._metric_values(turns, "tpot"),
            eligible_n=eligible,
            weights=completion_weights,
            source="client_clock",
        )
        for name, weight_key in (
            ("prefill_throughput", "prompt_tokens"),
            ("decode_throughput", "completion_tokens"),
        ):
            metric_turns = [turn for turn in turns if self._metric_value(turn, name) is not None]
            weights = [max(1, int(turn.measurements.get(weight_key, 1))) for turn in metric_turns]
            result[name] = distribution(
                METRIC_CATALOG[name],
                self._metric_values(metric_turns, name),
                eligible_n=eligible,
                weights=weights,
                source="client_clock",
            )
        intervals: list[float] = []
        for turn in turns:
            offsets = [int(value) for value in turn.measurements.get("output_chunk_offsets_ns", [])]
            intervals.extend((current - previous) / 1e6 for previous, current in zip(offsets, offsets[1:]))
        result["itl"] = distribution(
            METRIC_CATALOG["itl"], intervals, eligible_n=eligible, source="sse_chunk"
        )
        session_durations = self._entity_metric_values(sessions, "session_duration")
        session_turns = self._entity_metric_values(sessions, "session_turns")
        first_ttft = self._entity_metric_values(sessions, "session_first_turn_ttft")
        subsequent = self._entity_metric_values(sessions, "session_subsequent_turn_ttft")
        for name, values, source in (
            ("session_duration", session_durations, "client_clock"),
            ("session_turns", session_turns, "scheduler"),
            ("session_first_turn_ttft", first_ttft, "sse_first_chunk"),
            ("session_subsequent_turn_ttft", subsequent, "sse_first_chunk"),
        ):
            result[name] = distribution(
                METRIC_CATALOG[name], values, eligible_n=len(sessions), source=source
            )

    def _cache_metrics(
        self,
        result: dict[str, dict],
        turns: list[Turn],
        duration_s: float | None,
    ) -> None:
        observable = [turn for turn in turns if self._integer(turn.measurements.get("cached_tokens")) is not None]
        result["token_cache_observable_requests"] = scalar(
            METRIC_CATALOG["token_cache_observable_requests"], len(observable), source="server_usage"
        )
        result["token_cache_observation_rate"] = scalar(
            METRIC_CATALOG["token_cache_observation_rate"],
            len(observable) / len(turns) if turns else 0.0,
            source="server_usage",
        )
        if not observable:
            for name in (
                "total_new_prompt_tokens", "total_cached_tokens", "workload_new_prompt",
                "workload_cached_prompt", "token_cache_hit_requests",
                "token_cache_request_hit_rate", "token_cache_token_hit_rate",
            ):
                result[name] = unavailable(METRIC_CATALOG[name], "usage_not_reported")
            return
        cached = [int(turn.measurements["cached_tokens"]) for turn in observable]
        prompt = [self._integer(turn.measurements.get("prompt_tokens")) for turn in observable]
        hits = sum(value > 0 for value in cached)
        result["token_cache_hit_requests"] = scalar(METRIC_CATALOG["token_cache_hit_requests"], hits)
        result["token_cache_request_hit_rate"] = scalar(
            METRIC_CATALOG["token_cache_request_hit_rate"], hits / len(observable)
        )
        if all(value is not None for value in prompt):
            total_prompt = sum(int(value) for value in prompt if value is not None)
            total_cached = sum(cached)
            total_new = total_prompt - total_cached
            result["token_cache_token_hit_rate"] = scalar(
                METRIC_CATALOG["token_cache_token_hit_rate"],
                total_cached / total_prompt if total_prompt else 0.0,
            )
            if len(observable) == len(turns):
                result["total_cached_tokens"] = scalar(METRIC_CATALOG["total_cached_tokens"], total_cached)
                result["total_new_prompt_tokens"] = scalar(METRIC_CATALOG["total_new_prompt_tokens"], total_new)
                result["workload_cached_prompt"] = scalar(
                    METRIC_CATALOG["workload_cached_prompt"],
                    total_cached / duration_s if duration_s else None,
                )
                result["workload_new_prompt"] = scalar(
                    METRIC_CATALOG["workload_new_prompt"],
                    total_new / duration_s if duration_s else None,
                )

    def _scheduler_metrics(
        self,
        result: dict[str, dict],
        turns: list[Turn],
        sessions: list[Session],
        trials: list,
        duration_ns: int | None,
    ) -> None:
        durations = [
            int(trial.measurements["completed_ns"]) - int(trial.measurements["started_ns"])
            for trial in trials
            if self._integer(trial.measurements.get("started_ns")) is not None
            and self._integer(trial.measurements.get("completed_ns")) is not None
        ]
        targets = [int(trial.measurements.get("target_concurrency", 0)) for trial in trials]
        total_duration = sum(durations)
        target = (
            sum(value * duration for value, duration in zip(targets, durations)) / total_duration
            if total_duration and len(targets) == len(durations)
            else None
        )
        actual = self._weighted_occupancy(trials, "in_flight_timeline")
        active = self._weighted_occupancy(trials, "active_sessions_timeline")
        e2e_ns = sum(
            (value := self._metric_value(turn, "e2e")) * 1e6
            for turn in turns
            if (value := self._metric_value(turn, "e2e")) is not None
        )
        successful_concurrency = e2e_ns / duration_ns if duration_ns else None
        session_started = sum(self._integer(session.measurements.get("started_ns")) is not None for session in sessions)
        session_completed = sum(session.status == "succeeded" for session in sessions)
        session_failed = sum(session.status == "failed" for session in sessions)
        completed_turns = sum(turn.status == "succeeded" for session in sessions for turn in session.turns)
        expected_turns = sum(len(session.turns) for session in sessions)
        duration_s = duration_ns / 1e9 if duration_ns else None
        values = {
            "target_concurrency": target,
            "target_active_sessions": target,
            "actual_in_flight_concurrency": actual,
            "actual_active_sessions": active,
            "successful_concurrency": successful_concurrency,
            "sessions_started": session_started,
            "sessions_completed": session_completed,
            "sessions_failed": session_failed,
            "session_completed_turns_total": completed_turns,
            "session_expected_turns_total": expected_turns,
            "session_incomplete_count": len(sessions) - session_completed,
            "session_arrival_rate": session_started / duration_s if duration_s else None,
            "session_success_rate": session_completed / len(sessions) if sessions else 0.0,
        }
        for name, value in values.items():
            result[name] = scalar(METRIC_CATALOG[name], value, source="scheduler")

    @staticmethod
    def _integer(value: Any) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @staticmethod
    def _metric_value(entity: Any, name: str) -> float | None:
        metric = entity.metrics.get(name)
        if not isinstance(metric, dict) or metric.get("availability") != "available":
            return None
        value = metric.get("statistics", {}).get("value")
        return float(value) if isinstance(value, (int, float)) else None

    def _metric_values(self, entities: list, name: str) -> list[float]:
        return [value for entity in entities if (value := self._metric_value(entity, name)) is not None]

    @staticmethod
    def _entity_metric_values(entities: list, name: str) -> list[float]:
        values: list[float] = []
        for entity in entities:
            metric = entity.metrics.get(name, {})
            statistics = metric.get("statistics", {}) if isinstance(metric, dict) else {}
            value = statistics.get("value")
            if isinstance(value, (int, float)):
                values.append(float(value))
            elif isinstance(statistics.get("am"), (int, float)):
                values.append(float(statistics["am"]))
        return values

    def _duration_ns(self, trials: list, turns: list[Turn]) -> int | None:
        starts = [
            value
            for trial in trials
            if (value := self._integer(trial.measurements.get("started_ns"))) is not None
        ]
        ends = [
            value
            for trial in trials
            if (value := self._integer(trial.measurements.get("completed_ns"))) is not None
        ]
        if not starts or not ends:
            starts = [
                value for turn in turns
                if (value := self._integer(turn.measurements.get("started_ns"))) is not None
            ]
            ends = [
                value for turn in turns
                if (value := self._integer(turn.measurements.get("completed_ns"))) is not None
            ]
        return max(ends) - min(starts) if starts and ends and max(ends) >= min(starts) else None

    def _weighted_occupancy(self, trials: list, key: str) -> float | None:
        area = 0.0
        duration = 0
        for trial in trials:
            start = self._integer(trial.measurements.get("started_ns"))
            end = self._integer(trial.measurements.get("completed_ns"))
            timeline = trial.measurements.get(key, [])
            if start is None or end is None or not isinstance(timeline, list):
                continue
            value = time_weighted(timeline, start, end)
            if value is not None:
                area += value * (end - start)
                duration += end - start
        return area / duration if duration else None


def register(registry: StageRegistry) -> None:
    registry.register(PluginSpec(
        name="standard",
        stage="metrics",
        entrypoint=StandardMetrics,
        version="1",
        description="Calculate the complete compact OpenQA metric catalog",
    ))


__all__ = ["StandardMetrics", "register"]
