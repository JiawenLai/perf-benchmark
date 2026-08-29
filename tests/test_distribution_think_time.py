from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from perf_benchmark.scheduling.specs import (
    DistributionThinkTimeConfig,
    FixedActiveSessionsConfig,
)
from perf_benchmark.engine.policies.session import DistributionThinkTime
from perf_benchmark.core.randomness import SchedulingRandomness


def _delays(policy: DistributionThinkTime, count: int = 20) -> list[int]:
    return [
        policy.delay_ns(
            SimpleNamespace(turn_id=f"current-{index}"),
            SimpleNamespace(turn_id=f"next-{index}"),
            SimpleNamespace(),
        )
        for index in range(count)
    ]


@pytest.mark.parametrize(
    "config",
    [
        {"distribution": "uniform", "min": "250ms", "max": "5s"},
        {"distribution": "exponential", "mean": "2s", "min": "250ms", "max": "5s"},
        {
            "distribution": "lognormal",
            "mean": "2s",
            "stddev": "500ms",
            "min": "250ms",
            "max": "5s",
        },
    ],
)
def test_distribution_think_time_is_seeded(config) -> None:
    options = dict(
        config=DistributionThinkTimeConfig.model_validate(
            {"kind": "distribution", **config}
        ),
        randomness=SchedulingRandomness(77, "trial"),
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
                "mean": "1500ms",
                "stddev": "250ms",
                "min": "100ms",
                "max": "4s",
            },
        }
    )

    assert isinstance(workload.think_time, DistributionThinkTimeConfig)
    assert workload.think_time.model_dump(exclude_none=True) == {
        "kind": "distribution",
        "distribution": "lognormal",
        "mean": 1_500_000_000,
        "stddev": 250_000_000,
        "min": 100_000_000,
        "max": 4_000_000_000,
    }


@pytest.mark.parametrize(
    "value",
    [
        {
            "kind": "distribution",
            "distribution": "uniform",
            "min": "2s",
            "max": "1s",
        },
        {
            "kind": "distribution",
            "distribution": "lognormal",
            "mean": "1s",
            "min": "100ms",
            "max": "2s",
        },
        {
            "kind": "distribution",
            "distribution": "exponential",
            "mean": "1s",
            "stddev": "1s",
            "min": "100ms",
            "max": "2s",
        },
        {
            "kind": "distribution",
            "distribution": "exponential",
            "mean": 1,
            "min": "100ms",
            "max": "2s",
        },
    ],
)
def test_distribution_config_rejects_ambiguous_or_invalid_parameters(value) -> None:
    with pytest.raises(ValidationError):
        DistributionThinkTimeConfig.model_validate(value)
