from perf_benchmark.core.validation import positive_int
from typing import cast

from perf_benchmark.pipeline.contracts.facts import LoadProfile, ResourceLimits
from perf_benchmark.pipeline.contracts.scheduler import TrialPlan
from perf_benchmark.pipeline.scheduling.mechanics import (
    SchedulerBase,
    StandardTurnStrategy,
    parse_common_settings,
    stop_plan,
    load_plan,
)
from perf_benchmark.plugins import register_plugin
from perf_benchmark.pipeline.scheduling.sweep import parse_sweep


def validate(settings):
    return parse_sweep(settings, _validate, ['max_active_sessions', 'max_concurrency'])


def _validate(settings):
    settings = parse_common_settings(
        settings, allowed={"max_active_sessions", "max_concurrency"}
    )
    active = positive_int(settings.get("max_active_sessions"), "max_active_sessions")
    maximum = positive_int(settings.get("max_concurrency"), "max_concurrency")
    if active < maximum:
        raise ValueError("max_active_sessions must be greater than or equal to max_concurrency")
    return settings


@register_plugin(
    stage="scheduler",
    name="session-closed-loop",
    description="Closed-loop Sessions with sequential Turns and separate Session and HTTP limits",
    settings_parser=validate,
)
class SessionClosedLoopScheduler(SchedulerBase):
    expected_turns = None

    def create_strategy(self, plan: TrialPlan, started_ns: int, *, seed: int) -> StandardTurnStrategy:
        return StandardTurnStrategy(
            self.settings, plan, started_ns, seed=seed, reuse_session_arrival=False,
        )

    def trial_plan(self, settings):
        active = cast(int, settings["max_active_sessions"])
        maximum = cast(int, settings["max_concurrency"])
        return TrialPlan(
            "session-closed-loop",
            stop_plan(settings),
            ResourceLimits(maximum, active, active),
            LoadProfile(
                "session-closed-loop",
                target_concurrency=maximum,
                load=load_plan(settings),
                max_active_sessions=active,
                max_concurrency=maximum,
            ),
        )


__all__ = ["SessionClosedLoopScheduler"]
