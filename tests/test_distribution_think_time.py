from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from perf_benchmark.config import (
    DistributionThinkTimeConfig,
    FixedActiveSessionsConfig,
)
from perf_benchmark.engine.session import DistributionThinkTime


def _delays(policy: DistributionThinkTime, count: int = 20) -> list[int]:
    placeholder = SimpleNamespace()
    return [
        policy.delay_ns(placeholder, placeholder, placeholder)
        for _ in range(count)
    ]


@pytest.mark.parametrize(
    ("distribution", "stddev_seconds"),
    [("uniform", 0.5), ("exponential", None), ("lognormal", 0.5)],
)
def test_distribution_think_time_is_seeded(
    distribution: str, stddev_seconds: float | None
) -> None:
    options = dict(
        distribution=distribution,
        mean_seconds=2.0,
        stddev_seconds=stddev_seconds,
        minimum_seconds=0.25,
        maximum_seconds=5.0,
        seed=77,
    )

    first = _delays(DistributionThinkTime(**options))
    second = _delays(DistributionThinkTime(**options))

    assert first == second
    assert len(set(first)) > 1
    assert all(250_000_000 <= delay <= 5_000_000_000 for delay in first)


def test_distribution_config_is_typed_and_preserved() -> None:
    workload = FixedActiveSessionsConfig.model_validate(
        {
            "active_sessions": 2,
            "max_in_flight_requests": 2,
            "think_time": {
                "kind": "distribution",
                "distribution": "lognormal",
                "mean_seconds": 1.5,
                "stddev_seconds": 0.25,
                "minimum_seconds": 0.1,
                "maximum_seconds": 4,
                "seed": 19,
            },
        }
    )

    assert isinstance(workload.think_time, DistributionThinkTimeConfig)
    assert workload.think_time.model_dump() == {
        "kind": "distribution",
        "distribution": "lognormal",
        "mean_seconds": 1.5,
        "stddev_seconds": 0.25,
        "minimum_seconds": 0.1,
        "maximum_seconds": 4.0,
        "seed": 19,
    }


@pytest.mark.parametrize(
    "value",
    [
        {
            "kind": "distribution",
            "distribution": "uniform",
            "mean_seconds": 0.5,
            "stddev_seconds": 1,
        },
        {
            "kind": "distribution",
            "distribution": "lognormal",
            "mean_seconds": 1,
        },
        {
            "kind": "distribution",
            "distribution": "exponential",
            "mean_seconds": 1,
            "stddev_seconds": 1,
        },
        {
            "kind": "distribution",
            "distribution": "exponential",
            "mean_seconds": 1,
            "minimum_seconds": 2,
            "maximum_seconds": 1,
        },
    ],
)
def test_distribution_config_rejects_ambiguous_or_invalid_parameters(value) -> None:
    with pytest.raises(ValidationError):
        DistributionThinkTimeConfig.model_validate(value)
