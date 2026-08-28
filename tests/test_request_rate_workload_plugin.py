"""request-rate Workload Plugin owns open-loop resolution (TDD seam)."""

from __future__ import annotations

from perf_benchmark.core.models import ArrivalKind
from perf_benchmark.engine.policies.arrival import RequestRateArrival
from perf_benchmark.scheduling.specs import RequestRateConfig


def test_request_rate_plugin_resolves_poisson_arrival_literals() -> None:
    from perf_benchmark.engine.resolution.workload import resolve_request_rate

    resolved = resolve_request_rate(
        RequestRateConfig(
            request_rate=12.0,
            arrival=ArrivalKind.POISSON,
            burstiness=1.0,
            max_in_flight_requests=8,
            duration_s=2.0,
        )
    )
    assert resolved.admission_name == "always-admit"
    assert resolved.max_in_flight == 8
    assert resolved.duration_s == 2.0
    assert isinstance(resolved.arrival, RequestRateArrival)
    assert resolved.arrival.request_rate == 12.0
    assert resolved.identity_items == (
        ("request_rate", 12.0),
        ("arrival", "poisson"),
        ("burstiness", 1.0),
        ("max_in_flight_requests", 8),
        ("duration_s", 2.0),
    )
