"""request-rate Workload Plugin owns open-loop resolution (TDD seam)."""

from __future__ import annotations

import inspect

from perf_benchmark.core.models import ArrivalKind
from perf_benchmark.engine.arrival import RequestRateArrival
from perf_benchmark.scheduling.models import RequestRateConfig


def test_request_rate_resolver_lives_in_workload_plugin_package() -> None:
    from perf_benchmark.plugins.workload.request_rate import policies

    module = inspect.getmodule(policies.resolve_request_rate)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.workload.request_rate"
    )


def test_request_rate_plugin_resolves_poisson_arrival_literals() -> None:
    from perf_benchmark.plugins.workload.request_rate.policies import resolve_request_rate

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
