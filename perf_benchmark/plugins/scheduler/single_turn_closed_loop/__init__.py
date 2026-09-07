from typing import cast

from perf_benchmark.pipeline.contracts.facts import (
    ComparisonPoint,
    LoadProfile,
    RepetitionPlan,
    ResourceLimits,
)
from perf_benchmark.pipeline.contracts.scheduler import TrialPlan
from perf_benchmark.pipeline.scheduling import (
    SchedulerBase,
    StandardTurnStrategy,
    parse_common_settings,
    positive_int,
    stop_plan,
)
from perf_benchmark.plugins import register_plugin


def validate(settings):
    settings = parse_common_settings(
        settings, allowed={"max_concurrency", "repetitions"}
    )
    value = settings.get("max_concurrency")
    values = value if isinstance(value, list) else [value]
    if not values:
        raise ValueError("max_concurrency must be a positive integer or non-empty list")
    for item in values:
        positive_int(item, "max_concurrency")
    if len(set(values)) != len(values):
        raise ValueError("max_concurrency list must not contain duplicates")
    positive_int(settings.setdefault("repetitions", 1), "repetitions")
    return settings


@register_plugin(
    stage="scheduler",
    name="single-turn-closed-loop",
    description="Closed-loop single-Turn Sessions with bounded HTTP concurrency",
    settings_parser=validate,
)
class SingleTurnClosedLoopScheduler(SchedulerBase):
    expected_turns = 1

    def create_strategy(self, plan: TrialPlan, started_ns: int, *, seed: int) -> StandardTurnStrategy:
        return StandardTurnStrategy(
            self.settings, plan, started_ns, seed=seed, reuse_session_arrival=False,
        )

    def trial_plans(self):
        value = cast(int | tuple[int, ...], self.settings["max_concurrency"])
        values = value if isinstance(value, tuple) else (value,)
        repetitions = cast(int, self.settings["repetitions"])
        for maximum in values:
            point = f"max-concurrency-{maximum}"
            for repetition in range(1, repetitions + 1):
                yield TrialPlan(
                    point if repetitions == 1 else f"{point}-repetition-{repetition}",
                    stop_plan(self.settings),
                    ResourceLimits(maximum, maximum, maximum),
                    LoadProfile(
                        "single-turn-closed-loop",
                        target_concurrency=maximum,
                        max_active_sessions=maximum,
                        max_concurrency=maximum,
                    ),
                    comparison=ComparisonPoint(
                        point, "max_concurrency", maximum, "requests"
                    ),
                    repetition=RepetitionPlan(repetition, repetitions),
                )


__all__ = ["SingleTurnClosedLoopScheduler"]
