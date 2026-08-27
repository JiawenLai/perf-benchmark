"""Fixed-active-sessions resolution owned by the Workload Plugin."""

from __future__ import annotations

from perf_benchmark.engine.workload_resolution import (
    FixedActiveSessionsResolutionInput,
    controller,
)
from perf_benchmark.scheduling.models import FixedActiveSessionsConfig


@controller("fixed-active-sessions", unit_kind="conversation")
def resolve_fixed_active_sessions(
    value: FixedActiveSessionsConfig,
) -> FixedActiveSessionsResolutionInput:
    return FixedActiveSessionsResolutionInput(
        value.active_sessions,
        value.max_in_flight_requests,
        value.skip_first_turn,
        value.max_request_turns,
        value.ready_selection,
        value.session_reselection_probability,
        value.duration_s,
    )


__all__ = ["resolve_fixed_active_sessions"]
