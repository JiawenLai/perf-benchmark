from __future__ import annotations

import pytest

from perf_benchmark.application.preparation.trial_allocation import (
    SelectionAllocator,
    TrialDescriptor,
    WarmupDemand,
)


def test_default_disjoint_reserves_warmup_before_measured() -> None:
    result = SelectionAllocator(measured_count=4).allocate(
        [TrialDescriptor("t1", 1), TrialDescriptor("t2", 2)],
        [WarmupDemand("t1", 1), WarmupDemand("t2", 1)],
        eligible_count=10,
    )

    assert result.warmup_reserved == 2
    assert result.measured_reserved == 8
    assert [(item.warmup.start, item.warmup.count, item.measured.start, item.measured.count)
            for item in result.allocations] == [(0, 1, 2, 4), (1, 1, 6, 4)]


def test_reuse_measured_ranges_share_the_ordered_pool() -> None:
    result = SelectionAllocator(
        measured_count_multiplier=10,
        measured_allocation="reuse",
    ).allocate(
        [TrialDescriptor("t1", 1), TrialDescriptor("t2", 8)],
        [WarmupDemand("t1", 1), WarmupDemand("t2", 1)],
        eligible_count=100,
    )

    assert result.measured_reserved == 80
    assert [(item.measured.start, item.measured.count) for item in result.allocations] == [
        (2, 10),
        (2, 80),
    ]


def test_multiplier_calculates_adaptive_trial_without_interpolation() -> None:
    allocator = SelectionAllocator(measured_count_multiplier=10)
    assert allocator.measured_units(TrialDescriptor("adaptive", 13), 1000) == 130


def test_explicit_measured_count_is_exact_and_rejects_fixed_concurrency_shortfall() -> None:
    allocator = SelectionAllocator(measured_count=1)
    trial = TrialDescriptor("fixed", 8, minimum_measured=8)

    assert allocator.measured_units(trial, eligible_count=100) == 1
    with pytest.raises(ValueError, match="measured_candidates_count=1 is exact.*requires at least 8"):
        allocator.allocate([trial], [], eligible_count=100)


def test_all_disjoint_is_rejected_for_multiple_trials() -> None:
    with pytest.raises(ValueError, match="unbounded measured demand.*disjoint"):
        SelectionAllocator(measured_count="all").allocate(
            [TrialDescriptor("t1", 1), TrialDescriptor("t2", 2)],
            [],
            eligible_count=10,
        )


def test_all_uses_units_remaining_after_run_warmup_reservation() -> None:
    result = SelectionAllocator(measured_count="all").allocate(
        [TrialDescriptor("t1", 1)],
        [WarmupDemand("t1", 1)],
        eligible_count=10,
    )

    assert result.warmup_reserved == 1
    assert result.measured_reserved == 9
    assert (result.allocations[0].measured.start, result.allocations[0].measured.count) == (
        1,
        9,
    )


def test_request_ratio_uses_decimal_value_without_binary_float_overreserve() -> None:
    demand = WarmupDemand("t1", None, ratio=0.07)
    result = SelectionAllocator(measured_count="all").allocate(
        [TrialDescriptor("t1", 1)],
        [demand],
        eligible_count=107,
    )

    assert demand.count_for(100) == 7
    assert result.warmup_reserved == 7
    assert result.measured_reserved == 100


def test_all_reuse_shares_every_unit_remaining_after_all_trial_warmups() -> None:
    result = SelectionAllocator(
        measured_count="all", measured_allocation="reuse"
    ).allocate(
        [TrialDescriptor("t1", 1), TrialDescriptor("t2", 2)],
        [WarmupDemand("t1", 1), WarmupDemand("t2", 1)],
        eligible_count=10,
    )

    assert result.warmup_reserved == 2
    assert result.measured_reserved == 8
    assert [(item.measured.start, item.measured.count) for item in result.allocations] == [
        (2, 8),
        (2, 8),
    ]


def test_insufficient_selection_reports_exact_budget() -> None:
    with pytest.raises(ValueError, match="eligible_count=5.*required=6.*shortfall=1"):
        SelectionAllocator(measured_count=2).allocate(
            [TrialDescriptor("t1", 1), TrialDescriptor("t2", 2)],
            [WarmupDemand("t1", 1), WarmupDemand("t2", 1)],
            eligible_count=5,
        )


def test_all_still_enforces_fixed_workload_minimum() -> None:
    with pytest.raises(ValueError, match="eligible_count=1.*measured_reserved=2.*required=2"):
        SelectionAllocator(measured_count="all").allocate(
            [TrialDescriptor("t1", 2, minimum_measured=2)], [], eligible_count=1
        )


def test_repetition_group_reuses_measured_range_but_not_warmup() -> None:
    result = SelectionAllocator(measured_count=3).allocate(
        [
            TrialDescriptor("p1-r1", reuse_group="point-1"),
            TrialDescriptor("p1-r2", reuse_group="point-1"),
            TrialDescriptor("p2-r1", reuse_group="point-2"),
            TrialDescriptor("p2-r2", reuse_group="point-2"),
        ],
        [WarmupDemand(trial, 1) for trial in ("p1-r1", "p1-r2", "p2-r1", "p2-r2")],
        eligible_count=10,
    )

    assert result.warmup_reserved == 4
    assert result.measured_reserved == 6
    assert [(item.measured.start, item.measured.count) for item in result.allocations] == [
        (4, 3), (4, 3), (7, 3), (7, 3),
    ]


def test_reuse_between_points_keeps_disjoint_repetitions_apart() -> None:
    result = SelectionAllocator(measured_count=3, measured_allocation="reuse").allocate(
        [
            TrialDescriptor("p1-r1", allocation_group="point-1"),
            TrialDescriptor("p1-r2", allocation_group="point-1"),
            TrialDescriptor("p2-r1", allocation_group="point-2"),
            TrialDescriptor("p2-r2", allocation_group="point-2"),
        ],
        [],
        eligible_count=6,
    )

    assert result.measured_reserved == 6
    assert [(item.measured.start, item.measured.count) for item in result.allocations] == [
        (0, 3), (3, 3), (0, 3), (3, 3),
    ]
