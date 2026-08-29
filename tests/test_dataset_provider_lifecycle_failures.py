from __future__ import annotations

import json
import traceback
from pathlib import Path

import pytest

from perf_benchmark.config.models import DatasetConfig
from perf_benchmark.core.errors import DatasetProviderError
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.corpus import InputKind, MediaLocator, NormalizationRejection, Sample
from perf_benchmark.corpus.engine import CorpusEngine
from perf_benchmark.corpus.normalization import (
    BatchContext,
    BatchLimits,
    InputBatch,
    NormalizationResult,
    canonical_result,
    normalize_batch,
    source_record_batch,
)
from perf_benchmark.datasets.preparation.routes import resolve_source_route
from perf_benchmark.plugins.host.contracts import DatasetCapabilities, DatasetProvider


_CAPABILITIES = DatasetCapabilities(
    input_kinds=(InputKind.CHAT,),
    unit_kinds=("independent",),
)
_IDENTITY = "external-dataset@1"


def _batch() -> InputBatch:
    records = source_record_batch([{"id": "source-1"}])
    return InputBatch(
        records,
        BatchContext(("source.jsonl:1",), (0,), 1, BatchLimits(8, 1024**2, 1024**2)),
    )


def _canonical(batch: InputBatch, *, input_kind=InputKind.CHAT):
    return canonical_result(
        batch,
        (
            Sample(
                source_request_id="request-1",
                model_input=ChatInput((Message("user", "hello"),)),
                input_kind=input_kind,
                source_order=0,
            ),
        ),
        accepted_source_counts={batch.context.source_references[0]: 1},
    )


def _route(factory, *, capabilities=_CAPABILITIES):
    provider = DatasetProvider(
        config=DatasetConfig(path=Path("unused.jsonl"), work_dir=Path("prepared")),
        capabilities=capabilities,
        create_normalizer=factory,
    )
    return resolve_source_route(dataset=provider)


def test_dataset_capabilities_reject_invalid_and_duplicate_input_kinds():
    with pytest.raises(ValueError, match="input kind"):
        DatasetCapabilities(input_kinds=("chat",), unit_kinds=("independent",))
    with pytest.raises(ValueError, match="duplicate"):
        DatasetCapabilities(
            input_kinds=(InputKind.CHAT, InputKind.CHAT),
            unit_kinds=("independent",),
        )


def test_provider_outputs_must_match_declared_input_kind():
    class Normalizer:
        def normalize(self, batch):
            return _canonical(batch, input_kind=InputKind.COMPLETION)

    with pytest.raises(ValueError, match="input kind"):
        tuple(
            normalize_batch(
                Normalizer(),
                _batch(),
                _IDENTITY,
                capabilities=_CAPABILITIES,
                unit_kind="independent",
            ).batches
        )


def test_provider_outputs_must_match_media_and_unit_capabilities():
    class Normalizer:
        def normalize(self, batch):
            return canonical_result(
                batch,
                (
                    Sample(
                        source_request_id="request-1",
                        model_input=ChatInput(
                            (Message("user", (MediaLocator("image", "image.png"),)),)
                        ),
                        input_kind=InputKind.CHAT,
                        source_order=0,
                    ),
                ),
                accepted_source_counts={batch.context.source_references[0]: 1},
            )

    with pytest.raises(ValueError, match="media kind"):
        tuple(
            normalize_batch(
                Normalizer(),
                _batch(),
                _IDENTITY,
                capabilities=_CAPABILITIES,
                unit_kind="independent",
            ).batches
        )
    with pytest.raises(ValueError, match="unit kind"):
        normalize_batch(
            Normalizer(),
            _batch(),
            _IDENTITY,
            capabilities=_CAPABILITIES,
            unit_kind="session",
        )


def test_provider_rejections_require_declared_capability():
    class Normalizer:
        def normalize(self, batch):
            return NormalizationResult(
                iter(()),
                {},
                (NormalizationRejection("source.jsonl:1", "filtered", "excluded", _IDENTITY),),
            )

    with pytest.raises(ValueError, match="rejections"):
        normalize_batch(
            Normalizer(),
            _batch(),
            _IDENTITY,
            capabilities=_CAPABILITIES,
            unit_kind="independent",
        )


def test_normalizer_factory_is_validated_before_source_io(tmp_path):
    closed = []

    class InvalidNormalizer:
        def close(self):
            closed.append(True)

    with pytest.raises(DatasetProviderError) as caught:
        CorpusEngine(tmp_path / "work").prepare_source(
            tmp_path / "missing-source.jsonl",
            _route(InvalidNormalizer),
            dataset_identity=_IDENTITY,
        )

    assert caught.value.code == "dataset_normalizer_construction_failed"
    assert closed == [True]


def test_preparation_creates_one_normalizer_and_closes_it(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps({"id": "source-1"}) + "\n", encoding="utf-8")
    instances = []

    class Normalizer:
        def __init__(self):
            self.closed = False

        def normalize(self, batch):
            return _canonical(batch)

        def close(self):
            self.closed = True

    def factory():
        instance = Normalizer()
        instances.append(instance)
        return instance

    CorpusEngine(tmp_path / "work").prepare_source(
        source,
        _route(factory),
        dataset_identity=_IDENTITY,
    )

    assert len(instances) == 1
    assert instances[0].closed is True


def test_cleanup_failure_does_not_replace_provider_primary_failure(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps({"id": "source-1"}) + "\n", encoding="utf-8")

    class Normalizer:
        def normalize(self, _batch):
            raise ValueError("prompt=private-source-payload")

        def close(self):
            raise RuntimeError("credential=private-cleanup")

    with pytest.raises(DatasetProviderError) as caught:
        CorpusEngine(tmp_path / "work").prepare_source(
            source,
            _route(Normalizer),
            dataset_identity=_IDENTITY,
        )

    error = caught.value
    assert error.code == "dataset_normalization_failed"
    assert error.context["dataset_identity"] == _IDENTITY
    rendered = "".join(traceback.format_exception(error))
    assert "private-source-payload" not in rendered
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    assert any("cleanup failed" in note for note in error.__notes__)
