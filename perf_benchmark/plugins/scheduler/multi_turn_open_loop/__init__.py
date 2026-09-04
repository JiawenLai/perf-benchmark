from perf_benchmark.pipeline.contracts.stages import TrialSpec
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.scheduler.single_turn_closed_loop._shared import (
    SchedulerBase, _positive_int, _positive_number, trial_parameters, validate_open,
)


def validate(settings):
    validate_open(settings)
    for name in ("session_rate", "request_rate"):
        _positive_number(settings.get(name), name)
    for name in ("max_pending_sessions", "max_pending_requests"):
        _positive_int(settings.get(name), name)
    for name in ("max_active_sessions", "max_concurrency"):
        if settings.get(name) is not None:
            _positive_int(settings[name], name)
    return settings


@register_plugin(
    stage="scheduler",
    name="multi-turn-open-loop",
    description="Independent Session and Request arrival clocks for multi-Turn Sessions",
    settings_schema=validate,
)
class MultiTurnOpenLoopScheduler(SchedulerBase):
    def trial_specs(self, ctx):
        settings = ctx.settings
        yield TrialSpec(
            "multi-turn-open-loop",
            trial_parameters(
                settings, "multi-turn-open-loop",
                session_rate=float(settings["session_rate"]),
                request_rate=float(settings["request_rate"]),
                max_active_sessions=settings.get("max_active_sessions"),
                max_concurrency=settings.get("max_concurrency"),
                max_pending_sessions=settings["max_pending_sessions"],
                max_pending_requests=settings["max_pending_requests"],
            ),
        )


__all__ = ["MultiTurnOpenLoopScheduler"]
