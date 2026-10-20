from collections.abc import Mapping
from time import perf_counter_ns
from typing import cast

from perf_benchmark.core.validation import positive_int, positive_number
from perf_benchmark.pipeline.contracts.facts import LoadProfile, ResourceLimits
from perf_benchmark.pipeline.contracts.scheduler import TrialPlan
from perf_benchmark.pipeline.scheduling.mechanics import (
    SchedulerBase,
    StandardTurnStrategy,
    parse_common_settings,
    run_workload,
    stop_plan,
)
from perf_benchmark.pipeline.scheduling.sweep import parse_sweep
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.scheduler.turn_open_loop.guidellm import (
    GuidellmBaselineStrategy,
    apply_prefetch,
    open_sessions,
    parse_guidellm_settings,
    run_guidellm_sweep,
)


def validate(settings):
    sweep = settings.get("sweep") if isinstance(settings, Mapping) else None
    if isinstance(sweep, Mapping) and sweep.get("kind") == "guidellm":
        return parse_guidellm_settings(settings, _validate)
    parsed = parse_sweep(settings, _validate, ['max_concurrency', 'request_rate'])
    sweep = parsed.get("sweep")
    if sweep and sweep["axis"] == "request_rate" and "search" in sweep:
        missing = [key for key in ("min_duration_s", "max_scheduler_lag_ms", "load_tolerance_ratio")
                   if key not in sweep["validity"]]
        if missing:
            raise ValueError(
                "turn-open-loop request_rate search requires sweep.validity fields: " + ", ".join(missing)
            )
    return parsed


def _validate(settings):
    settings = parse_common_settings(
        settings,
        allowed={"request_rate", "max_pending_requests", "max_concurrency", "prefetch"},
        open_loop=True,
    )
    positive_number(settings.get("request_rate"), "request_rate")
    positive_int(settings.get("max_pending_requests"), "max_pending_requests")
    if cast(int | None, settings.get("max_concurrency")) is not None:
        positive_int(settings["max_concurrency"], "max_concurrency")
    return apply_prefetch(settings)


@register_plugin(
    stage="scheduler",
    name="turn-open-loop",
    description="Rate-driven independent Turns in one-Turn Sessions with an optional concurrency cap",
    settings_parser=validate,
)
class TurnOpenLoopScheduler(SchedulerBase):
    expected_turns = 1

    def validate_metrics(self, metrics) -> None:
        super().validate_metrics(metrics)
        sweep = self.settings.get("sweep")
        if isinstance(sweep, Mapping) and sweep.get("kind") == "guidellm":
            capabilities = metrics.describe()
            if "overall" not in capabilities.windows or not any(
                item.name == "workload_rps" and item.unit == "req/s" and "value" in item.statistics
                for item in capabilities.metrics
            ):
                raise ValueError("GuideLLM sweep requires overall workload_rps.value in req/s")

    def create_strategy(self, plan: TrialPlan, started_ns: int, *, seed: int) -> StandardTurnStrategy:
        if plan.metadata.get("guidellm_strategy") in {"synchronous", "throughput"}:
            return GuidellmBaselineStrategy(self.settings, plan, started_ns, seed=seed)
        return StandardTurnStrategy(
            self.settings, plan, started_ns, seed=seed, reuse_session_arrival=True,
        )

    async def execute_plan(self, plan, trials, ctx):
        strategy = self.create_strategy(plan, perf_counter_ns(), seed=ctx.seed)
        async with trials.open(plan, strategy) as execution:
            execution.sessions = await open_sessions(execution.sessions, self.settings, plan)
            await run_workload(execution, strategy, plan, ctx, expected_turns=self.expected_turns)
        return execution

    async def schedule(self, trials, ctx):
        sweep = self.settings.get("sweep")
        if isinstance(sweep, Mapping) and sweep.get("kind") == "guidellm":
            await run_guidellm_sweep(self, trials, ctx)
            return
        await super().schedule(trials, ctx)

    def trial_plan(self, settings):
        maximum = cast(int | None, settings.get("max_concurrency"))
        pending = cast(int, settings["max_pending_requests"])
        return TrialPlan(
            "request-rate",
            stop_plan(settings),
            ResourceLimits(
                maximum or pending,
                pending,
                pending,
            ),
            LoadProfile(
                "turn-open-loop",
                arrival_distribution=settings["arrival_distribution"],
                gamma_shape=settings.get("gamma_shape"),
                ramp_duration_s=settings.get("arrival_ramp", {}).get("duration_s"),
                ramp_end_multiplier=settings.get("arrival_ramp", {}).get("end_multiplier"),
                target_session_rate=float(cast(int | float, settings["request_rate"])),
                target_request_rate=float(cast(int | float, settings["request_rate"])),
                max_active_sessions=maximum,
                max_concurrency=maximum,
            ),
        )


__all__ = ["TurnOpenLoopScheduler"]
