"""Historical-replay resolution owned by the Workload Plugin."""

from __future__ import annotations

from perf_benchmark.engine.trial import HistoricalArrival
from perf_benchmark.engine.workload_resolution import (
    IndependentResolutionInput,
    controller,
)
from perf_benchmark.scheduling.models import HistoricalReplayConfig


@controller("historical-replay", unit_kind="independent")
def resolve_historical_replay(value: HistoricalReplayConfig) -> IndependentResolutionInput:
    identity_items = (
        ("time_scale", value.time_scale),
        ("max_in_flight_requests", value.max_in_flight_requests),
    )
    if value.duration_s is not None:
        identity_items += (("duration_s", value.duration_s),)
    return IndependentResolutionInput(
        "always-admit",
        HistoricalArrival(value.time_scale),
        value.max_in_flight_requests,
        value.duration_s,
        identity_items,
    )


__all__ = ["resolve_historical_replay"]
