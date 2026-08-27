"""Fixed-active-sessions Workload Plugin for the independent Plugin catalog."""

from __future__ import annotations

from pydantic import PositiveInt

from perf_benchmark.config.models import (
    FixedActiveSessionsTrialsConfig,
    TrialPlannerPluginConfig,
)
from perf_benchmark.plugins.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext, WorkloadCompilation
from perf_benchmark.plugins.workload.session import (
    SessionWorkloadPluginConfig,
    compile_session_workload,
    session_trial_fields,
)


class FixedActiveSessionsPluginConfig(SessionWorkloadPluginConfig):
    active_sessions: PositiveInt


class FixedActiveSessionsPluginFactory:
    """Compile a Session-capacity capability into the canonical planner."""

    def __call__(
        self, config: FixedActiveSessionsPluginConfig, _context: DefinitionCompileContext
    ) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = FixedActiveSessionsTrialsConfig(
            active_sessions=config.active_sessions,
            **session_trial_fields(config),
        )
        return compile_session_workload(config, trials)


DESCRIPTOR = PluginDescriptor(
    plugin="fixed-active-sessions",
    version="1",
    scope="run",
    config_schema=FixedActiveSessionsPluginConfig,
    provides=("workload",),
    factory=FixedActiveSessionsPluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


from perf_benchmark.plugins.workload.fixed_active_sessions import policies as policies  # noqa: E402

__all__ = [
    "DESCRIPTOR",
    "FixedActiveSessionsPluginConfig",
    "FixedActiveSessionsPluginFactory",
    "policies",
    "register",
]
