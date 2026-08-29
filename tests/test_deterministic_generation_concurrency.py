from __future__ import annotations

import pytest
from support import compile_preparation_dataset

from perf_benchmark.datasets.preparation import PreparedDatasetStore
from perf_benchmark.datasets.preparation.configuration import (
    DatasetPreparationConfig,
    derive_preparation_intent,
)
from perf_benchmark.datasets.preparation.generation import ordered_parallel_batches
from perf_benchmark.corpus.engine import CorpusEngine
from perf_benchmark.datasets.preparation.routes import resolve_preparation_route


class _Tokenizer:
    vocab_size = 64
    all_special_ids = (0, 1)

    def decode(self, token_ids):
        return " ".join(f"t{value}" for value in token_ids)

    def encode(self, text, *, add_special_tokens=False):
        return [int(value[1:]) for value in text.split()] if text else []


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


def test_random_route_output_is_identical_for_one_and_multiple_workers(monkeypatch, tmp_path):
    config = DatasetPreparationConfig(
        work_dir=tmp_path / "work",
        tokenizer=tmp_path / "tokenizer",
        unit_kind="independent",
        generation={
            "kind": "tokenizer-random",
            "input_kind": "completion",
            "count": 40,
            "input_tokens": {"distribution": "uniform", "min": 2, "max": 8},
            "requested_output_tokens": {"distribution": "constant", "value": 3},
        },
    )
    instance = compile_preparation_dataset("generated-dataset", config)
    route = resolve_preparation_route(
        derive_preparation_intent(config), dataset_provider=instance.provider
    )
    preparer = CorpusEngine(config.work_dir)

    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.generation.os.cpu_count", lambda: 1
    )
    one = preparer.prepare_tokenizer_random(
        route,
        tokenizer=_Tokenizer(),
        global_seed=19,
        destination=tmp_path / "one",
        dataset_identity=instance.plugin,
    )
    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.generation.os.cpu_count", lambda: 4
    )
    many = preparer.prepare_tokenizer_random(
        route,
        tokenizer=_Tokenizer(),
        global_seed=19,
        destination=tmp_path / "many",
        dataset_identity=instance.plugin,
    )

    assert tuple(PreparedDatasetStore.open_records(one)) == tuple(
        PreparedDatasetStore.open_records(many)
    )
