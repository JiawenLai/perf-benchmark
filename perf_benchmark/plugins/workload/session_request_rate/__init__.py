"""Session request-rate Workload Plugin for the independent Plugin catalog."""

from __future__ import annotations

from pydantic import PositiveFloat, PositiveInt

from perf_benchmark.config.models import (
    SessionRequestRateTrialsConfig,
    TrialPlannerPluginConfig,
)
from perf_benchmark.core.models import ArrivalKind
from perf_benchmark.plugins.contracts import DefinitionCompileContext, WorkloadCompilation
from perf_benchmark.plugins.workload.base import WorkloadPlugin
from perf_benchmark.plugins.workload.session import (
    SessionWorkloadPluginConfig,
    compile_session_workload,
    session_trial_fields,
)
from perf_benchmark.scheduling.models import SessionAdmissionConfig


class SessionRequestRatePluginConfig(SessionWorkloadPluginConfig):
    request_rate: PositiveFloat
    arrival: ArrivalKind = ArrivalKind.POISSON
    burstiness: PositiveFloat = 1.0
    max_active_sessions: PositiveInt
    session_admission: SessionAdmissionConfig


class SessionRequestRateWorkloadPlugin(WorkloadPlugin):
    plugin = "session-request-rate"
    config_schema = SessionRequestRatePluginConfig

    def create(
        self,
        config: SessionRequestRatePluginConfig,
        _context: DefinitionCompileContext,
    ) -> WorkloadCompilation:
        trials: TrialPlannerPluginConfig = SessionRequestRateTrialsConfig(
            request_rate=config.request_rate,
            arrival=config.arrival,
            burstiness=config.burstiness,
            max_active_sessions=config.max_active_sessions,
            session_admission=config.session_admission,
            **session_trial_fields(config),
        )
        return compile_session_workload(config, trials)


PLUGIN = SessionRequestRateWorkloadPlugin()
DESCRIPTOR = PLUGIN.descriptor()
SessionRequestRatePluginFactory = SessionRequestRateWorkloadPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)


from perf_benchmark.plugins.workload.session_request_rate import policies as policies  # noqa: E402

__all__ = [
    "DESCRIPTOR",
    "PLUGIN",
    "SessionRequestRatePluginConfig",
    "SessionRequestRatePluginFactory",
    "SessionRequestRateWorkloadPlugin",
    "policies",
    "register",
]
