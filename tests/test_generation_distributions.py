from __future__ import annotations

import random

import pytest
from pydantic import ValidationError

from perf_benchmark.scheduling.distributions import (
    DurationDistributionConfig,
    IntegerDistributionConfig,
    compile_distribution,
)


@pytest.mark.parametrize(
    ("config", "minimum", "maximum"),
    [
        ({"distribution": "constant", "value": 7}, 7, 7),
        ({"distribution": "uniform", "min": 2, "max": 9}, 2, 9),
        ({"distribution": "normal", "mean": 20, "stddev": 4, "min": 8, "max": 32}, 8, 32),
        ({"distribution": "lognormal", "mean": 8, "stddev": 2, "min": 1, "max": 30}, 1, 30),
        ({"distribution": "exponential", "mean": 8, "min": 1, "max": 30}, 1, 30),
        ({"distribution": "poisson", "rate": 12, "min": 1, "max": 30}, 1, 30),
        ({"distribution": "zipf", "alpha": 1.2, "min": 1, "max": 20}, 1, 20),
        (
            {
                "distribution": "weighted",
                "min": 3,
                "max": 11,
                "values": [{"value": 3, "weight": 1}, {"value": 11, "weight": 2}],
            },
            3,
            11,
        ),
        (
            {
                "distribution": "mixture",
                "min": 4,
                "max": 15,
                "components": [
                    {
                        "weight": 1,
                        "distribution": {"distribution": "constant", "value": 4},
                    },
                    {
                        "weight": 3,
                        "distribution": {"distribution": "uniform", "min": 10, "max": 15},
                    },
                ],
            },
            4,
            15,
        ),
    ],
)
def test_canonical_integer_distributions_are_seeded_and_bounded(config, minimum, maximum) -> None:
    distribution = compile_distribution(IntegerDistributionConfig.model_validate(config), integer=True)

    first = [distribution.sample(random.Random(index), minimum=1) for index in range(200)]
    second = [distribution.sample(random.Random(index), minimum=1) for index in range(200)]

    assert first == second
    assert all(minimum <= value <= maximum for value in first)


def test_continuous_integer_values_use_half_up_conversion() -> None:
    distribution = compile_distribution(
        IntegerDistributionConfig.model_validate({"distribution": "constant", "value": 2.5}),
        integer=True,
    )

    assert distribution.sample(random.Random(0), minimum=1) == 3


def test_duration_parameters_require_units_and_normalize_to_nanoseconds() -> None:
    config = DurationDistributionConfig.model_validate(
        {
            "distribution": "lognormal",
            "mean": "2s",
            "stddev": "250ms",
            "min": "100ms",
            "max": "3s",
        }
    )

    assert config.mean == 2_000_000_000
    assert config.stddev == 250_000_000
    assert config.min == 100_000_000
    assert config.max == 3_000_000_000
    samples = [compile_distribution(config).sample(random.Random(index)) for index in range(100)]
    assert all(config.min <= value <= config.max for value in samples)


def test_duration_distribution_rejects_bare_numbers() -> None:
    with pytest.raises(ValidationError, match="explicit unit"):
        DurationDistributionConfig.model_validate(
            {"distribution": "uniform", "min": 1, "max": 2}
        )


def test_mixture_constant_component_must_stay_within_outer_bounds() -> None:
    with pytest.raises(ValidationError, match="within min and max"):
        IntegerDistributionConfig.model_validate(
            {
                "distribution": "mixture",
                "min": 4,
                "max": 15,
                "components": [
                    {
                        "weight": 1,
                        "distribution": {"distribution": "constant", "value": 99},
                    }
                ],
            }
        )


@pytest.mark.parametrize(
    "config",
    [
        {"distribution": "uniform", "min": 5, "max": 2},
        {"distribution": "normal", "mean": 2, "stddev": 0, "min": 1, "max": 4},
        {"distribution": "mixture", "min": 1, "max": 4, "components": []},
        {
            "distribution": "weighted",
            "min": 1,
            "max": 4,
            "values": [{"value": 2, "weight": 0}],
        },
        {"distribution": "poisson", "rate": 3, "min": 1.5, "max": 4},
        {"kind": "uniform", "minimum": 1, "maximum": 4},
    ],
)
def test_invalid_or_legacy_distribution_shapes_fail_early(config) -> None:
    with pytest.raises(ValidationError):
        IntegerDistributionConfig.model_validate(config)
