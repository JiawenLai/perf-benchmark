from __future__ import annotations

import pytest
from pydantic import ValidationError

from perf_benchmark.config import (
    DatasetConfig,
    EffectiveConfig,
    FixedConcurrencyConfig,
    ResultsConfig,
    QualityConfig,
    SelectionConfigModel,
    SweepTrialPlannerPluginConfig,
    TargetConfig,
)


def test_selection_defaults_to_all_and_disjoint() -> None:
    config = SelectionConfigModel()
    assert config.effective_measured_count == "all"
    assert config.measured_allocation == "disjoint"


def test_selection_accepts_concurrency_multiplier() -> None:
    config = SelectionConfigModel(measured_count_multiplier=10)
    assert config.measured_count_multiplier == 10
    assert config.effective_measured_count == "all"


def test_selection_rejects_two_quantity_sources() -> None:
    with pytest.raises(ValidationError, match="measured_count.*measured_count_multiplier"):
        SelectionConfigModel(measured_count=100, measured_count_multiplier=10)


def test_selection_accepts_ordered_selector_plugins_and_one_orderer() -> None:
    config = SelectionConfigModel.model_validate(
        {
            "measured_count": 100,
            "selectors": [
                {"kind": "input-token-range", "minimum": 512, "maximum": 2048},
                {"kind": "first", "limit": 500},
                {"kind": "stable-random", "seed": 2024},
            ],
            "orderer": {"kind": "historical-start-time"},
        }
    )

    assert [selector.kind for selector in config.selectors] == [
        "input-token-range",
        "first",
        "stable-random",
    ]
    assert config.orderer.kind == "historical-start-time"


def test_selection_rejects_invalid_or_insufficient_selector_limit() -> None:
    with pytest.raises(ValidationError, match="greater_than"):
        SelectionConfigModel.model_validate(
            {"selectors": [{"kind": "first", "limit": 0}]}
        )

def test_selection_accepts_composite_orderer_keys() -> None:
    config = SelectionConfigModel.model_validate(
        {
            "orderer": {
                "kind": "composite",
                "keys": [
                    {"kind": "historical-start-time", "direction": "descending"},
                    {"kind": "stable-random", "seed": 2024},
                ],
            }
        }
    )

    assert [key.kind for key in config.orderer.keys] == [
        "historical-start-time",
        "stable-random",
    ]


def _effective(tmp_path, *, selection, trials=None, warmup=None, quality=None):
    return EffectiveConfig(
        target=TargetConfig(base_url="http://localhost", model="m"),
        dataset=DatasetConfig(
            path=tmp_path / "data.jsonl",
            adapter={"kind": "openai-messages"},
            work_dir=tmp_path / "work",
        ),
        selection=selection,
        workload=FixedConcurrencyConfig(concurrency=2),
        trials=trials or {"kind": "single"},
        warmup=warmup,
        quality=quality or QualityConfig(),
        results=ResultsConfig(database=tmp_path / "results.db"),
    )


def test_effective_config_rejects_single_trial_multiplier_with_paths(tmp_path) -> None:
    with pytest.raises(
        ValidationError,
        match=r"selection\.measured_count_multiplier.*trials\.kind='single'",
    ):
        _effective(
            tmp_path,
            selection=SelectionConfigModel(measured_count_multiplier=10),
        )


def test_effective_config_rejects_multi_trial_all_disjoint_with_paths(tmp_path) -> None:
    with pytest.raises(
        ValidationError,
        match=r"selection\.measured_count='all'.*selection\.measured_allocation='disjoint'",
    ):
        _effective(
            tmp_path,
            selection=SelectionConfigModel(),
            trials=SweepTrialPlannerPluginConfig(concurrencies=(1, 2)),
        )


def test_effective_config_selector_limit_includes_warmup_and_all_trials(tmp_path) -> None:
    with pytest.raises(
        ValidationError,
        match=r"selection\.selectors\[0\]\.limit=20.*required_units=22.*warmup=2.*measured=20",
    ):
        _effective(
            tmp_path,
            selection=SelectionConfigModel.model_validate(
                {
                    "measured_count_multiplier": 5,
                    "selectors": [{"kind": "first", "limit": 20}],
                }
            ),
            trials=SweepTrialPlannerPluginConfig(concurrencies=(1, 3)),
        )


def test_effective_config_uses_exact_decimal_warmup_ratio_budget(tmp_path) -> None:
    config = _effective(
        tmp_path,
        selection=SelectionConfigModel.model_validate(
            {
                "measured_count": 100,
                "selectors": [{"kind": "first", "limit": 107}],
            }
        ),
        warmup={"kind": "request-ratio", "ratio": 0.07},
    )

    assert config.warmup.ratio == 0.07


def test_effective_config_selector_limit_covers_adaptive_worst_case_path(tmp_path) -> None:
    with pytest.raises(
        ValidationError,
        match=(
            r"selection\.selectors\[0\]\.limit=200.*required_units=265"
            r".*warmup=5.*measured=260"
        ),
    ):
        _effective(
            tmp_path,
            selection=SelectionConfigModel.model_validate(
                {
                    "measured_count_multiplier": 10,
                    "selectors": [{"kind": "first", "limit": 200}],
                }
            ),
            trials=SweepTrialPlannerPluginConfig(
                mode="adaptive",
                concurrencies=(1, 4, 8),
                search_method="binary",
                concurrency_tolerance=1,
            ),
            quality=QualityConfig(
                capacity=(
                    {"metric": "ttft_mean", "operator": "<=", "threshold": 100},
                )
            ),
        )


def test_effective_config_interpolated_ratio_limit_includes_warmup(tmp_path) -> None:
    with pytest.raises(
        ValidationError,
        match=(
            r"selection\.selectors\[0\]\.limit=360.*required_units=396"
            r".*warmup=36.*measured=360"
        ),
    ):
        _effective(
            tmp_path,
            selection=SelectionConfigModel.model_validate(
                {
                    "measured_count_multiplier": 10,
                    "selectors": [{"kind": "first", "limit": 360}],
                }
            ),
            trials=SweepTrialPlannerPluginConfig(
                mode="adaptive",
                concurrencies=(1, 4, 8),
                search_method="interpolated",
            ),
            warmup={"kind": "request-ratio", "ratio": 0.1},
            quality=QualityConfig(
                capacity=(
                    {"metric": "ttft_mean", "operator": "<=", "threshold": 100},
                )
            ),
        )
