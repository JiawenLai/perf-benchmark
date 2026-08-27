"""Session request-rate resolution owned by the Workload Plugin."""

from __future__ import annotations

from perf_benchmark.engine.workload_resolution import (
    SessionRequestRateResolutionInput,
    controller,
)
from perf_benchmark.scheduling.models import SessionRequestRateConfig


@controller("session-request-rate", unit_kind="conversation")
def resolve_session_request_rate(
    value: SessionRequestRateConfig,
) -> SessionRequestRateResolutionInput:
    return SessionRequestRateResolutionInput(
        value.request_rate,
        value.arrival,
        value.max_active_sessions,
        value.max_in_flight_requests,
        value.session_admission.kind,
        value.ready_selection,
        value.session_reselection_probability,
        value.burstiness,
        value.skip_first_turn,
        value.max_request_turns,
        value.duration_s,
    )


__all__ = ["resolve_session_request_rate"]
