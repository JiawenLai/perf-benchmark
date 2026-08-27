"""Open-loop request-rate resolution owned by the Workload Plugin."""

from __future__ import annotations

from perf_benchmark.engine.arrival import RequestRateArrival
from perf_benchmark.engine.workload_resolution import (
    IndependentResolutionInput,
    controller,
)
from perf_benchmark.scheduling.models import RequestRateConfig


@controller("request-rate", unit_kind="independent")
def resolve_request_rate(value: RequestRateConfig) -> IndependentResolutionInput:
    return IndependentResolutionInput(
        "always-admit",
        RequestRateArrival(value.request_rate, value.arrival, value.burstiness),
        value.max_in_flight_requests,
        value.duration_s,
        (
            ("request_rate", value.request_rate),
            ("arrival", value.arrival.value),
            ("burstiness", value.burstiness),
            ("max_in_flight_requests", value.max_in_flight_requests),
            ("duration_s", value.duration_s),
        ),
    )


__all__ = ["resolve_request_rate"]
