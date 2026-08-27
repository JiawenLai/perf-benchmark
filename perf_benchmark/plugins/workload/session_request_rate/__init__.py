"""Session request-rate Workload Plugin for the independent Plugin catalog."""

from __future__ import annotations

from pydantic import PositiveFloat, PositiveInt

from perf_benchmark.config.models import (
    SessionRequestRateTrialsConfig,
    TrialPlannerPluginConfig,
)
from perf_benchmark.core.models import ArrivalKind
from perf_benchmark.plugins.catalog import IndependentPluginCatalog, PluginDescriptor
from perf_benchmark.plugins.contracts import DefinitionCompileContext, WorkloadCompilation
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


class SessionRequestRatePluginFactory:
    """Compile one Session request-rate capability for the canonical LoadEngine."""

    def __call__(
        self, config: SessionRequestRatePluginConfig, _context: DefinitionCompileContext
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


DESCRIPTOR = PluginDescriptor(
    plugin="session-request-rate",
    version="1",
    scope="run",
    config_schema=SessionRequestRatePluginConfig,
    provides=("workload",),
    factory=SessionRequestRatePluginFactory(),
    source=__name__,
)


def register(catalog: IndependentPluginCatalog) -> None:
    catalog.register(DESCRIPTOR)


from perf_benchmark.plugins.workload.session_request_rate import policies as policies  # noqa: E402

__all__ = [
    "DESCRIPTOR",
    "SessionRequestRatePluginConfig",
    "SessionRequestRatePluginFactory",
    "policies",
    "register",
]
