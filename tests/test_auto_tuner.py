from __future__ import annotations

import pytest

from perf_benchmark.planning.tuner import ConcurrencyAutoTuner


def test_auto_tuner_prunes_larger_points_and_bisects_capacity_boundary() -> None:
    tuner = ConcurrencyAutoTuner((1, 4, 8, 16))

    assert tuner.next_concurrency() == 1
    tuner.record(1, passed=True)
    assert tuner.next_concurrency() == 4
    tuner.record(4, passed=True)
    assert tuner.next_concurrency() == 8
    tuner.record(8, passed=False)
    assert tuner.next_concurrency() == 6
    tuner.record(6, passed=False)
    assert tuner.next_concurrency() == 5
    tuner.record(5, passed=True)

    assert tuner.next_concurrency() is None
    assert tuner.best_concurrency == 5
    assert tuner.tested == {1: True, 4: True, 5: True, 6: False, 8: False}


def test_auto_tuner_requires_ordered_unique_positive_seed_points() -> None:
    with pytest.raises(ValueError, match="increasing"):
        ConcurrencyAutoTuner((1, 4, 4))
    with pytest.raises(ValueError, match="positive"):
        ConcurrencyAutoTuner((0, 2))
