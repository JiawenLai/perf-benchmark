from perf_benchmark.pipeline.contracts.stages import TrialSpec
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.scheduler.single_turn_closed_loop._shared import (
    SchedulerBase, _positive_int, _positive_number, trial_parameters, validate_open,
)


def validate(settings):
    validate_open(settings)
    _positive_number(settings.get("request_rate"), "request_rate")
    _positive_int(settings.get("max_pending_requests"), "max_pending_requests")
    if settings.get("max_concurrency") is not None:
        _positive_int(settings["max_concurrency"], "max_concurrency")
    return settings


@register_plugin(
    stage="scheduler",
    name="single-turn-open-loop",
    description="Rate-driven single-Turn Sessions with an optional concurrency cap",
    settings_schema=validate,
)
class SingleTurnOpenLoopScheduler(SchedulerBase):
    def trial_specs(self, ctx):
        settings = ctx.settings
        maximum = settings.get("max_concurrency")
        yield TrialSpec(
            "request-rate",
            trial_parameters(
                settings, "single-turn-open-loop",
                request_rate=float(settings["request_rate"]),
                max_concurrency=maximum,
                max_active_sessions=maximum,
                max_pending_requests=settings["max_pending_requests"],
            ),
        )


__all__ = ["SingleTurnOpenLoopScheduler"]
