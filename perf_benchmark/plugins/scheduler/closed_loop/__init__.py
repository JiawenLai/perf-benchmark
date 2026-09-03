from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.scheduler._closed_loop import (
    SessionScheduler,
    validate_scheduler_settings,
)


@register_plugin(
    stage="scheduler",
    name="closed-loop",
    description="One bounded fixed-concurrency Trial",
    settings_schema=validate_scheduler_settings,
)
class ClosedLoopScheduler(SessionScheduler):
    pass
