from perf_benchmark.pipeline.contracts.stages import TrialSpec
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.scheduler.single_turn_closed_loop._shared import (
    SchedulerBase, _positive_int, trial_parameters, validate_common,
)


def validate(settings):
    validate_common(settings)
    active = _positive_int(settings.get("max_active_sessions"), "max_active_sessions")
    maximum = _positive_int(settings.get("max_concurrency"), "max_concurrency")
    if active < maximum:
        raise ValueError("max_active_sessions must be greater than or equal to max_concurrency")
    return settings


@register_plugin(
    stage="scheduler",
    name="multi-turn-closed-loop",
    description="Closed-loop multi-Turn Sessions with separate Session and HTTP limits",
    settings_schema=validate,
)
class MultiTurnClosedLoopScheduler(SchedulerBase):
    def trial_specs(self, ctx):
        settings = ctx.settings
        yield TrialSpec(
            "multi-turn-closed-loop",
            trial_parameters(
                settings, "multi-turn-closed-loop",
                max_active_sessions=settings["max_active_sessions"],
                max_concurrency=settings["max_concurrency"],
            ),
        )


__all__ = ["MultiTurnClosedLoopScheduler"]
