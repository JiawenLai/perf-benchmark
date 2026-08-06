from __future__ import annotations

import random

import pytest

from perf_benchmark.generation.distributions import integer_distribution


@pytest.mark.parametrize(
    ("config", "minimum", "maximum"),
    [
        ({"distribution": "constant", "value": 7}, 7, 7),
        ({"distribution": "uniform", "min": 2, "max": 9}, 2, 9),
        (
            {
                "distribution": "custom",
                "values": [{"value": 3, "weight": 1}, {"value": 11, "weight": 2}],
            },
            3,
            11,
        ),
        ({"distribution": "normal", "mean": 20, "stddev": 4, "min": 8, "max": 32}, 8, 32),
        (
            {"distribution": "lognormal", "mean": 2, "sigma": 0.5, "min": 1, "max": 30},
            1,
            30,
        ),
        ({"distribution": "poisson", "lambda": 12, "min": 1, "max": 30}, 1, 30),
        ({"distribution": "zipf", "alpha": 1.2, "min": 1, "max": 20}, 1, 20),
        (
            {
                "distribution": "mixture",
                "components": [
                    {"weight": 1, "distribution": "constant", "value": 4},
                    {
                        "weight": 3,
                        "value": {"distribution": "uniform", "min": 10, "max": 15},
                    },
                ],
            },
            4,
            15,
        ),
    ],
)
def test_integer_distributions_are_seeded_and_bounded(config, minimum, maximum) -> None:
    distribution = integer_distribution(config, "tokens")
    first_rng = random.Random(2024)
    second_rng = random.Random(2024)

    first = [distribution.sample(first_rng) for _ in range(200)]
    second = [distribution.sample(second_rng) for _ in range(200)]

    assert first == second
    assert all(minimum <= value <= maximum for value in first)
    assert distribution.minimum == minimum
    assert distribution.maximum == maximum


def test_distribution_can_explicitly_allow_zero() -> None:
    distribution = integer_distribution(
        {"distribution": "constant", "value": 0},
        "system_prompt_tokens",
        minimum_allowed=0,
    )

    assert distribution.sample(random.Random()) == 0


@pytest.mark.parametrize(
    "config",
    [
        {"distribution": "unknown"},
        {"distribution": "uniform", "min": 5, "max": 2},
        {"distribution": "normal", "mean": 2, "stddev": 0, "min": 1, "max": 4},
        {"distribution": "mixture", "components": []},
        {
            "distribution": "custom",
            "values": [{"value": 2, "weight": 0}],
        },
    ],
)
def test_invalid_integer_distributions_fail_early(config) -> None:
    with pytest.raises(ValueError):
        integer_distribution(config, "tokens")


def test_empirical_distribution_is_not_part_of_explicit_synthetic_generation() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        integer_distribution(
            {
                "distribution": "empirical",
                "values": [{"value": 4, "weight": 1}],
            },
            "tokens",
        )
