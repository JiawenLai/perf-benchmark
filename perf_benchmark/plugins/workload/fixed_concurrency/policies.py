"""Closed-loop fixed-concurrency resolution owned by the Workload Plugin."""

from __future__ import annotations

from perf_benchmark.engine.trial import CapacityArrival
from perf_benchmark.engine.workload_resolution import (
    IndependentResolutionInput,
    controller,
)
from perf_benchmark.scheduling.models import FixedConcurrencyConfig


@controller("fixed-concurrency", unit_kind="independent")
def resolve_fixed_concurrency(value: FixedConcurrencyConfig) -> IndependentResolutionInput:
    return IndependentResolutionInput(
        "always-admit",
        CapacityArrival(
            value.concurrency,
            None if value.duration_s is None else int(value.duration_s * 1e9),
        ),
        value.concurrency,
        value.duration_s,
        (("concurrency", value.concurrency), ("duration_s", value.duration_s)),
    )


__all__ = ["resolve_fixed_concurrency"]
