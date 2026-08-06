from __future__ import annotations

import pytest
from pydantic import ValidationError

from perf_benchmark.application.trial_assembly import (
    SingleTrialPlannerPlugin,
    SweepTrialPlannerPlugin,
)
from perf_benchmark.config import (
    FixedConcurrencyConfig,
    SingleTrialPlannerPluginConfig,
    SweepTrialPlannerPluginConfig,
)


def test_single_trial_owns_request_output_token_override() -> None:
    planner = SingleTrialPlannerPlugin(
        SingleTrialPlannerPluginConfig(output_tokens=96)
    )

    (trial,) = planner.plan("run", FixedConcurrencyConfig(concurrency=1))

    assert trial.output_tokens == 96


def test_single_trial_output_token_override_is_optional() -> None:
    planner = SingleTrialPlannerPlugin(SingleTrialPlannerPluginConfig())

    (trial,) = planner.plan("run", FixedConcurrencyConfig(concurrency=1))

    assert trial.output_tokens is None


def test_sweep_owns_request_output_token_override() -> None:
    planner = SweepTrialPlannerPlugin(
        SweepTrialPlannerPluginConfig(
            concurrencies=(1, 2),
            output_tokens=64,
            repetitions=1,
            min_valid_repetitions=1,
        )
    )

    trials = planner.plan("run", FixedConcurrencyConfig(concurrency=1))

    assert [trial.output_tokens for trial in trials] == [64, 64]


def test_sweep_rejects_ambiguous_output_token_sources() -> None:
    with pytest.raises(ValidationError, match="cannot be combined"):
        SweepTrialPlannerPluginConfig(
            concurrencies=(1,),
            output_tokens=64,
            length_pairs=((128, 32),),
        )
