"""Fixed-active-sessions Workload Plugin for the independent Plugin catalog."""

from __future__ import annotations

from pydantic import PositiveInt

from perf_benchmark.config.models import (
    FixedActiveSessionsTrialsConfig,
    TrialPlannerPluginConfig,
)
from perf_benchmark.plugins.contracts import DefinitionCompileContext, WorkloadCompilation
from perf_benchmark.plugins.workload.base import WorkloadPlugin
from perf_benchmark.plugins.workload.session import (
    SessionWorkloadPluginConfig,
    compile_session_workload,
    session_trial_fields,
)


class FixedActiveSessionsPluginConfig(SessionWorkloadPluginConfig):
    active_sessions: PositiveInt


class FixedActiveSessionsWorkloadPlugin(WorkloadPlugin):
    plugin = "fixed-active-sessions"
    config_schema = FixedActiveSessionsPluginConfig

    def create(
        self,
        config: FixedActiveSessionsPluginConfig,
        _context: DefinitionCompileContext,
    ) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = FixedActiveSessionsTrialsConfig(
            active_sessions=config.active_sessions,
            **session_trial_fields(config),
        )
        return compile_session_workload(config, trials)


PLUGIN = FixedActiveSessionsWorkloadPlugin()
DESCRIPTOR = PLUGIN.descriptor()
FixedActiveSessionsPluginFactory = FixedActiveSessionsWorkloadPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)


from perf_benchmark.plugins.workload.fixed_active_sessions import policies as policies  # noqa: E402

__all__ = [
    "DESCRIPTOR",
    "FixedActiveSessionsPluginConfig",
    "FixedActiveSessionsPluginFactory",
    "FixedActiveSessionsWorkloadPlugin",
    "PLUGIN",
    "policies",
    "register",
]
