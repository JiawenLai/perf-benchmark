from __future__ import annotations

import json
from dataclasses import fields

import pyarrow as pa
import pytest

from perf_benchmark.datasets.preparation import CanonicalInputKind, NormalizationRejection
from perf_benchmark.datasets.preparation.loaders import DatasetLoader
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileBatchContext,
    ProfileBatchLimits,
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_records,
    normalize_profile_batch,
    source_record_batch,
    source_value,
)
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCapabilities,
    built_in_profile_definitions,
)


_TEST_CAPABILITIES = ProfileCapabilities(
    input_kinds=tuple(CanonicalInputKind),
    unit_kinds=("independent", "session"),
    media_kinds=("image", "audio", "video"),
    allows_rejections=True,
)


def _input_batch(
    rows,
    *,
    source_orders=None,
    max_rows=8,
    max_bytes=1024 * 1024,
    max_memory_bytes=8 * 1024 * 1024,
):
    orders = tuple(source_orders or range(len(rows)))
    records = source_record_batch(rows)
    return ProfileInputBatch(
        records,
        ProfileBatchContext(
            tuple(f"fixture.jsonl:row-{index + 1}" for index in range(len(rows))),
            orders,
            len(json.dumps(rows).encode()),
            ProfileBatchLimits(max_rows, max_bytes, max_memory_bytes),
        ),
    )


def _definition(name):
    return next(item for item in built_in_profile_definitions() if item.name == name)


def _normalize(normalizer, source, identity="external-profile@1"):
    return normalize_profile_batch(
        normalizer,
        source,
        identity,
        capabilities=_TEST_CAPABILITIES,
        unit_kind="independent",
    )


def test_loader_supplies_bounded_arrow_batches_with_aligned_source_facts(tmp_path):
    source = tmp_path / "rows.jsonl"
    source.write_text(
        "".join(json.dumps({"id": f"request-{index}"}) + "\n" for index in range(5)),
        encoding="utf-8",
    )
    batches = tuple(
        DatasetLoader(
            batch_rows=2,
            batch_bytes=128,
            memory_bytes=128 * 1024 * 1024,
        ).load(source)
    )

    assert all(isinstance(batch, ProfileInputBatch) for batch in batches)
    assert [batch.records.num_rows for batch in batches] == [2, 2, 1]
    assert tuple(
        order for batch in batches for order in batch.context.source_orders
    ) == (0, 1, 2, 3, 4)
    assert all(
        len(batch.context.source_references) == batch.records.num_rows
        and len(batch.context.source_orders) == batch.records.num_rows
        and batch.context.source_bytes <= batch.context.limits.max_bytes
        and batch.records.nbytes <= batch.context.limits.max_bytes
        and batch.records.nbytes <= batch.context.limits.max_memory_bytes
        for batch in batches
    )


def test_profile_input_exposes_only_host_owned_arrow_and_source_facts():
    assert tuple(field.name for field in fields(ProfileInputBatch)) == (
        "records",
        "context",
    )


def test_loader_source_order_is_stable_across_multiple_files(tmp_path):
    source = tmp_path / "rows"
    source.mkdir()
    (source / "b.jsonl").write_text('{"id":"b"}\n', encoding="utf-8")
    (source / "a.jsonl").write_text('{"id":"a"}\n', encoding="utf-8")

    def loaded():
        return tuple(
            (batch.context.source_orders[index], source_value(batch, index, "id"))
            for batch in DatasetLoader().load(source)
            for index in range(batch.records.num_rows)
        )

    assert loaded() == loaded() == ((0, "a"), (1, "b"))
    assert tuple(field.name for field in fields(ProfileBatchContext)) == (
        "source_references",
        "source_orders",
        "source_bytes",
        "limits",
        "contract_version",
    )


def test_profile_contract_returns_deterministic_canonical_arrow_expansion():
    source = _input_batch(
        [
            {
                "id": "conversation-1",
                "conversations": [
                    {"from": "human", "value": "question 1"},
                    {"from": "gpt", "value": "answer 1"},
                    {"from": "human", "value": "question 2"},
                    {"from": "gpt", "value": "answer 2"},
                ],
            }
        ],
        source_orders=(3,),
        max_rows=1,
    )
    definition = _definition("sharegpt-multi")

    first_batches = tuple(
        _normalize(definition.create({}), source, "sharegpt-multi@1").batches
    )
    second_batches = tuple(
        _normalize(definition.create({}), source, "sharegpt-multi@1").batches
    )
    first_records = tuple(
        record for batch in first_batches for record in canonical_records(batch)
    )

    assert [record.source_request_id for record in first_records] == [
        "conversation-1:0",
        "conversation-1:1",
    ]
    assert [record.source_order for record in first_records] == [3_000_000, 3_000_001]
    assert [batch.num_rows for batch in first_batches] == [1, 1]
    assert [batch.to_pydict() for batch in first_batches] == [
        batch.to_pydict() for batch in second_batches
    ]


def test_profile_contract_accepts_rejected_empty_output():
    source = _input_batch([{"id": "filtered"}])

    class RejectingNormalizer:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter(()),
                {},
                (
                    NormalizationRejection(
                        batch.context.source_references[0],
                        "intentional-filter",
                        "record excluded by Profile policy",
                        "external-profile@1",
                    ),
                ),
            )

    normalized = _normalize(RejectingNormalizer(), source)

    assert tuple(normalized.batches) == ()
    assert normalized.rejections[0].code == "intentional-filter"


def test_profile_contract_requires_complete_source_coverage():
    source = _input_batch([{"id": "unaccounted"}])

    class EmptyNormalizer:
        def normalize(self, batch):
            return ProfileNormalizationResult(iter(()), {})

    with pytest.raises(ValueError, match="cover every input source reference"):
        _normalize(EmptyNormalizer(), source)


def test_profile_contract_rejects_missing_accepted_output_rows():
    source = _input_batch([{"id": "first"}, {"id": "second"}])

    class DroppingNormalizer:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter(()),
                {ref: 1 for ref in batch.context.source_references},
            )

    with pytest.raises(ValueError, match="do not match accepted source coverage"):
        tuple(_normalize(DroppingNormalizer(), source).batches)


def test_profile_contract_rejects_malformed_results_at_the_host_boundary():
    source = _input_batch([{"id": "request-1"}])
    source_ref = source.context.source_references[0]

    class WrongReturnType:
        def normalize(self, batch):
            return batch.records

    class NonStreamingBatches:
        def normalize(self, batch):
            return ProfileNormalizationResult((), {source_ref: 1})

    class WrongSchema:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter((pa.RecordBatch.from_pylist([{"id": "request-1"}]),)),
                {source_ref: 1},
            )

    with pytest.raises(TypeError, match="ProfileNormalizationResult"):
        _normalize(WrongReturnType(), source)
    with pytest.raises(TypeError, match="streaming iterator"):
        _normalize(NonStreamingBatches(), source)
    with pytest.raises(ValueError, match="canonical Arrow schema"):
        tuple(_normalize(WrongSchema(), source).batches)


def test_profile_contract_rejects_unknown_sources_and_wrong_profile_identity():
    source = _input_batch([{"id": "request-1"}])

    class UnknownRejectionSource:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter(()),
                {},
                (NormalizationRejection("other:row-1", "filtered", "excluded", "external-profile@1"),),
            )

    class WrongProfileIdentity:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter(()),
                {},
                (
                    NormalizationRejection(
                        batch.context.source_references[0],
                        "filtered",
                        "excluded",
                        "another-profile@1",
                    ),
                ),
            )

    with pytest.raises(ValueError, match="cover every input source reference"):
        _normalize(UnknownRejectionSource(), source)
    with pytest.raises(ValueError, match="identity"):
        _normalize(WrongProfileIdentity(), source)


def test_profile_contract_rejects_nondeterministic_output_order():
    source = _input_batch(
        [
            {
                "id": "conversation-1",
                "conversations": [
                    {"from": "human", "value": "question 1"},
                    {"from": "gpt", "value": "answer 1"},
                    {"from": "human", "value": "question 2"},
                    {"from": "gpt", "value": "answer 2"},
                ],
            }
        ]
    )
    definition = _definition("sharegpt-multi")
    canonical = tuple(
        _normalize(definition.create({}), source, "sharegpt-multi@1").batches
    )[0]

    class ReversingNormalizer:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter((canonical.take(pa.array([1, 0])),)),
                {batch.context.source_references[0]: 2},
            )

    with pytest.raises(ValueError, match="source order must be deterministic"):
        tuple(_normalize(ReversingNormalizer(), source).batches)


def test_profile_contract_rejects_input_and_output_over_batch_limits():
    conversation = {
        "id": "conversation-1",
        "conversations": [
            {"from": "human", "value": "question"},
            {"from": "gpt", "value": "answer"},
        ],
    }
    source = _input_batch([conversation])
    definition = _definition("sharegpt-multi")
    canonical = tuple(
        _normalize(definition.create({}), source, "sharegpt-multi@1").batches
    )[0]

    class OversizedNormalizer:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter((canonical,)), {batch.context.source_references[0]: 1}
            )

    source_bytes = len(json.dumps([{"id": "x"}]).encode())
    byte_limited = _input_batch([{"id": "x"}], max_bytes=source_bytes)
    memory_limited = _input_batch(
        [{"id": "x"}], max_memory_bytes=_input_batch([{"id": "x"}]).records.nbytes
    )

    with pytest.raises(ValueError, match="output batch exceeds its byte limit"):
        tuple(_normalize(OversizedNormalizer(), byte_limited).batches)
    with pytest.raises(ValueError, match="output batch exceeds its memory limit"):
        tuple(_normalize(OversizedNormalizer(), memory_limited).batches)

    records = source_record_batch([{"payload": "too large"}])
    with pytest.raises(ValueError, match="input batch exceeds its byte limit"):
        ProfileInputBatch(
            records,
            ProfileBatchContext(
                ("fixture:row-1",),
                (0,),
                1,
                ProfileBatchLimits(1, records.nbytes - 1, records.nbytes * 2),
            ),
        )
