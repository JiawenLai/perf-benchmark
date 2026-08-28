"""fixed-concurrency Workload Plugin owns closed-loop resolution (TDD seam)."""

from __future__ import annotations

from perf_benchmark.engine.kernel.trial import CapacityArrival
from perf_benchmark.scheduling.specs import FixedConcurrencyConfig


def test_fixed_concurrency_plugin_resolves_capacity_arrival_literals() -> None:
    from perf_benchmark.engine.resolution.workload import resolve_fixed_concurrency

    resolved = resolve_fixed_concurrency(
        FixedConcurrencyConfig(concurrency=4, duration_s=1.5)
    )
    assert resolved.admission_name == "always-admit"
    assert resolved.max_in_flight == 4
    assert resolved.duration_s == 1.5
    assert isinstance(resolved.arrival, CapacityArrival)
    assert resolved.arrival.limit == 4
    assert resolved.arrival.duration_ns == int(1.5 * 1e9)
    assert resolved.identity_items == (("concurrency", 4), ("duration_s", 1.5))
