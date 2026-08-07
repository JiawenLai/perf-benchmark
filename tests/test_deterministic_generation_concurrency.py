from __future__ import annotations

import pytest

from perf_benchmark.datasets.preparation.generation import ordered_parallel_batches


def _reverse_batch(batch):
    return tuple(reversed(batch))


def _failing_batch(batch):
    if 2 in batch:
        raise RuntimeError("worker failed")
    return batch


def test_ordered_parallel_batches_merge_by_stable_ordinal_with_bounded_in_flight():
    batches = ((0, 1), (2, 3), (4, 5), (6, 7))

    assert tuple(ordered_parallel_batches(batches, _reverse_batch, workers=2, max_in_flight=2)) == (
        (1, 0),
        (3, 2),
        (5, 4),
        (7, 6),
    )


def test_ordered_parallel_batches_propagate_worker_failure():
    with pytest.raises(RuntimeError, match="worker failed"):
        tuple(
            ordered_parallel_batches(
                ((0,), (2,), (4,)),
                _failing_batch,
                workers=2,
                max_in_flight=2,
            )
        )
