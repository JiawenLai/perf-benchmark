from __future__ import annotations

import json
import traceback

import pytest
from pydantic import BaseModel, ConfigDict

from perf_benchmark.core.errors import ProfilePreparationError
from perf_benchmark.core.models import ChatInput, Message
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    MediaLocator,
    NormalizationRejection,
)
from perf_benchmark.datasets.preparation.executions import PreparationExecutionStore
from perf_benchmark.datasets.preparation.preparer import DatasetPreparer
from perf_benchmark.datasets.preparation.profile_contract import (
    ProfileBatchContext,
    ProfileBatchLimits,
    ProfileInputBatch,
    ProfileNormalizationResult,
    canonical_result,
    normalize_profile_batch,
    source_record_batch,
)
from perf_benchmark.datasets.preparation.profiles import (
    ProfileCapabilities,
    ProfileCatalog,
    ProfileDefinition,
)
from perf_benchmark.datasets.preparation.routes import resolve_source_route


class _StrictSettings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _LooseSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _StrictButPermissiveSettings(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


def _definition(**kwargs) -> ProfileDefinition:
    values = dict(
        name="external",
        version="1",
        capabilities=ProfileCapabilities(
            input_kinds=(CanonicalInputKind.CHAT,),
            unit_kinds=("independent",),
        ),
        factory=lambda _settings: object(),
        settings_model=_StrictSettings,
        origin="test",
    )
    values.update(kwargs)
    return ProfileDefinition(**values)


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"name": ""}, "identity"),
        ({"name": "invalid profile"}, "identity"),
        ({"version": ""}, "identity"),
        ({"factory": object()}, "factory"),
        ({"settings_model": _LooseSettings}, "strict"),
        ({"settings_model": _StrictButPermissiveSettings}, "forbid"),
    ],
)
def test_profile_definition_rejects_invalid_external_contract(kwargs, message):
    with pytest.raises((TypeError, ValueError), match=message):
        _definition(**kwargs)


def test_profile_catalog_rejects_duplicate_identity_and_invalid_entry_point(monkeypatch):
    with pytest.raises(ValueError, match="duplicate"):
        ProfileCatalog((_definition(), _definition()))

    class Point:
        name = "broken"

        def load(self):
            return object()

    monkeypatch.setattr(
        "perf_benchmark.datasets.preparation.profiles.entry_points",
        lambda: {"perf_benchmark.dataset_profiles": (Point(),)},
    )
    with pytest.raises(ProfilePreparationError) as caught:
        ProfileCatalog.discover()
    assert caught.value.code == "profile_discovery_failed"
    assert caught.value.stage == "profile_discovery"
    assert caught.value.context["profile_identity"] == "broken"


def test_profile_definition_rejects_invalid_capability_input_kind():
    with pytest.raises(TypeError, match="input kind"):
        ProfileCapabilities(input_kinds=("chat",), unit_kinds=("independent",))


def test_profile_definition_rejects_ambiguous_capability_declarations():
    with pytest.raises(ValueError, match="duplicate"):
        ProfileCapabilities(
            input_kinds=(CanonicalInputKind.CHAT, CanonicalInputKind.CHAT),
            unit_kinds=("independent",),
        )
    with pytest.raises(TypeError, match="boolean"):
        ProfileCapabilities(
            input_kinds=(CanonicalInputKind.CHAT,),
            unit_kinds=("independent",),
            allows_rejections="yes",
        )


def _batch() -> ProfileInputBatch:
    records = source_record_batch([{"id": "source-1"}])
    return ProfileInputBatch(
        records,
        ProfileBatchContext(
            ("source.jsonl:1",), (0,), 1, ProfileBatchLimits(8, 1024 * 1024, 1024 * 1024)
        ),
    )


def _canonical(batch: ProfileInputBatch, *, input_kind=CanonicalInputKind.CHAT):
    return canonical_result(
        batch,
        (
            CanonicalWorkloadRecord(
                source_request_id="request-1",
                model_input=ChatInput((Message("user", "hello"),)),
                input_kind=input_kind,
                source_order=0,
            ),
        ),
        accepted_source_counts={batch.context.source_references[0]: 1},
    )


def test_profile_outputs_must_match_declared_capabilities():
    class Normalizer:
        def normalize(self, batch):
            return _canonical(batch, input_kind=CanonicalInputKind.COMPLETION)

    capabilities = ProfileCapabilities(
        input_kinds=(CanonicalInputKind.CHAT,), unit_kinds=("independent",)
    )
    with pytest.raises(ValueError, match="input kind"):
        tuple(
            normalize_profile_batch(
                Normalizer(),
                _batch(),
                "external@1",
                capabilities=capabilities,
                unit_kind="independent",
            ).batches
        )


def test_profile_output_input_kind_must_match_model_input():
    class Normalizer:
        def normalize(self, batch):
            return _canonical(batch, input_kind=CanonicalInputKind.COMPLETION)

    capabilities = ProfileCapabilities(
        input_kinds=(CanonicalInputKind.COMPLETION,), unit_kinds=("independent",)
    )
    with pytest.raises(ValueError, match="model input"):
        tuple(
            normalize_profile_batch(
                Normalizer(),
                _batch(),
                "external@1",
                capabilities=capabilities,
                unit_kind="independent",
            ).batches
        )


def test_profile_outputs_must_match_declared_media_and_unit_capabilities():
    class MediaNormalizer:
        def normalize(self, batch):
            return canonical_result(
                batch,
                (
                    CanonicalWorkloadRecord(
                        source_request_id="request-1",
                        model_input=ChatInput(
                            (Message("user", (MediaLocator("image", "image.png"),)),)
                        ),
                        input_kind=CanonicalInputKind.CHAT,
                        source_order=0,
                    ),
                ),
                accepted_source_counts={batch.context.source_references[0]: 1},
            )

    capabilities = ProfileCapabilities(
        input_kinds=(CanonicalInputKind.CHAT,), unit_kinds=("independent",)
    )
    with pytest.raises(ValueError, match="media kind"):
        tuple(
            normalize_profile_batch(
                MediaNormalizer(),
                _batch(),
                "external@1",
                capabilities=capabilities,
                unit_kind="independent",
            ).batches
        )
    with pytest.raises(ValueError, match="unit kind"):
        normalize_profile_batch(
            MediaNormalizer(),
            _batch(),
            "external@1",
            capabilities=capabilities,
            unit_kind="session",
        )


def test_profile_rejections_require_declared_capability():
    class Normalizer:
        def normalize(self, batch):
            return ProfileNormalizationResult(
                iter(()),
                {},
                (
                    NormalizationRejection(
                        "source.jsonl:1", "filtered", "excluded", "external@1"
                    ),
                ),
            )

    with pytest.raises(ValueError, match="rejections"):
        normalize_profile_batch(
            Normalizer(),
            _batch(),
            "external@1",
            capabilities=ProfileCapabilities(
                input_kinds=(CanonicalInputKind.CHAT,),
                unit_kinds=("independent",),
                allows_rejections=False,
            ),
            unit_kind="independent",
        )


def _source_route(definition: ProfileDefinition):
    return resolve_source_route(
        profile=definition.name,
        profile_catalog=ProfileCatalog((definition,)),
    )


def test_normalizer_factory_is_validated_before_source_io(tmp_path):
    closed = []

    class InvalidNormalizer:
        def close(self):
            closed.append(True)

    with pytest.raises(ProfilePreparationError) as caught:
        DatasetPreparer(tmp_path / "work").prepare_source(
            tmp_path / "missing-source.jsonl",
            _source_route(_definition(factory=lambda _settings: InvalidNormalizer())),
        )

    assert caught.value.code == "profile_construction_failed"
    assert caught.value.context["summary"] == "TypeError (details redacted)"
    assert closed == [True]


def test_invalid_profile_settings_retain_profile_failure_facts(tmp_path):
    with pytest.raises(ProfilePreparationError) as caught:
        resolve_source_route(
            profile="external",
            profile_settings={"unexpected": True},
            profile_catalog=ProfileCatalog((_definition(),)),
        )

    store = PreparationExecutionStore(tmp_path / "executions")
    running = store.begin()
    store.fail(running.execution_id, caught.value)
    failed = store.get(running.execution_id)
    assert failed.error_code == "profile_settings_invalid"
    assert failed.error_stage == "profile_settings"
    assert failed.profile_identity == "external@1"
    assert failed.error_summary == "ValidationError (details redacted)"


def test_preparation_creates_one_normalizer_and_closes_it_after_success(tmp_path):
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

    def factory(_settings):
        instance = Normalizer()
        instances.append(instance)
        return instance

    DatasetPreparer(tmp_path / "work").prepare_source(
        source,
        _source_route(_definition(factory=factory)),
    )

    assert len(instances) == 1
    assert instances[0].closed is True


def test_cleanup_failure_does_not_replace_profile_primary_failure(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps({"id": "source-1"}) + "\n", encoding="utf-8")
    cleanup_calls = []

    class Normalizer:
        def normalize(self, _batch):
            raise ValueError("prompt=private-source-payload")

        def close(self):
            cleanup_calls.append("normalizer")
            raise RuntimeError("credential=private-cleanup")

    with pytest.raises(ProfilePreparationError) as caught:
        DatasetPreparer(tmp_path / "work").prepare_source(
            source,
            _source_route(_definition(factory=lambda _settings: Normalizer())),
        )

    error = caught.value
    assert cleanup_calls == ["normalizer"]
    assert error.code == "profile_normalization_failed"
    assert error.stage == "profile_normalization"
    assert error.context == {
        "profile_identity": "external@1",
        "summary": "ValueError (details redacted)",
    }
    rendered = "".join(traceback.format_exception(error))
    assert "private-source-payload" not in str(error)
    assert "private-source-payload" not in rendered
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    assert any("cleanup failed" in note for note in error.__notes__)


def test_standalone_profile_cleanup_failure_retains_profile_diagnostics(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_text(json.dumps({"id": "source-1"}) + "\n", encoding="utf-8")

    class Normalizer:
        def normalize(self, batch):
            return _canonical(batch)

        def close(self):
            raise RuntimeError("credential=private-cleanup")

    with pytest.raises(ProfilePreparationError) as caught:
        DatasetPreparer(tmp_path / "work").prepare_source(
            source,
            _source_route(_definition(factory=lambda _settings: Normalizer())),
        )

    store = PreparationExecutionStore(tmp_path / "executions")
    running = store.begin()
    store.fail(running.execution_id, caught.value)
    failed = store.get(running.execution_id)
    assert failed.error_code == "profile_cleanup_failed"
    assert failed.error_stage == "profile_cleanup"
    assert failed.profile_identity == "external@1"
    assert failed.cleanup_errors == (
        {
            "error_type": "RuntimeError",
            "summary": "RuntimeError (details redacted)",
        },
    )


def test_preparation_execution_persists_sanitized_profile_failure_facts(tmp_path):
    store = PreparationExecutionStore(tmp_path / "executions")
    running = store.begin()
    error = ProfilePreparationError(
        "external@1",
        ValueError("prompt=private-source-payload"),
        code="profile_normalization_failed",
        stage="profile_normalization",
    )
    error.cleanup_failures = (RuntimeError("secret=one"), OSError("prompt=two"))

    store.fail(running.execution_id, error)

    failed = store.get(running.execution_id)
    assert failed.error_code == "profile_normalization_failed"
    assert failed.error_stage == "profile_normalization"
    assert failed.profile_identity == "external@1"
    assert failed.error_summary == "ValueError (details redacted)"
    assert failed.cleanup_errors == (
        {
            "error_type": "RuntimeError",
            "summary": "RuntimeError (details redacted)",
        },
        {"error_type": "OSError", "summary": "OSError (details redacted)"},
    )
    assert all(
        b"private-source-payload" not in path.read_bytes()
        for path in store.path.glob("*.json")
    )
