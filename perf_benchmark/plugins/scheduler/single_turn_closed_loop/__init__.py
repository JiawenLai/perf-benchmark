from perf_benchmark.plugins import register_plugin
from ._shared import SchedulerBase, _positive_int, sweep_specs, validate_common


def validate(settings):
    validate_common(settings)
    value = settings.get("max_concurrency")
    values = value if isinstance(value, list) else [value]
    if not values:
        raise ValueError("max_concurrency must be a positive integer or non-empty list")
    for item in values:
        _positive_int(item, "max_concurrency")
    if len(set(values)) != len(values):
        raise ValueError("max_concurrency list must not contain duplicates")
    _positive_int(settings.get("repetitions", 1), "repetitions")
    return settings


@register_plugin(
    stage="scheduler",
    name="single-turn-closed-loop",
    description="Closed-loop single-Turn Sessions with bounded HTTP concurrency",
    settings_schema=validate,
)
class SingleTurnClosedLoopScheduler(SchedulerBase):
    def trial_specs(self, ctx):
        value = ctx.settings["max_concurrency"]
        yield from sweep_specs(
            ctx.settings, "single-turn-closed-loop", value if isinstance(value, list) else [value]
        )


__all__ = ["SingleTurnClosedLoopScheduler"]
