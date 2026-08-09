from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

import orjson
import pyarrow as pa

if TYPE_CHECKING:
    from perf_benchmark.datasets.preparation.profiles import ProfileCapabilities

from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    MediaLocator,
    NormalizationRejection,
)
from perf_benchmark.core.models import (
    AudioInput,
    ChatInput,
    CompletionInput,
    EmbeddingInput,
    MediaReference,
    RerankInput,
)
from perf_benchmark.datasets.preparation.canonical_arrow import (
    CANONICAL_SCHEMA,
    canonical_record_batch,
    canonical_records,
)


PROFILE_CONTRACT_VERSION = "dataset-profile-arrow-v1"


@dataclass(frozen=True, slots=True)
class ProfileBatchLimits:
    max_rows: int
    max_bytes: int
    max_memory_bytes: int

    def __post_init__(self) -> None:
        if min(self.max_rows, self.max_bytes, self.max_memory_bytes) <= 0:
            raise ValueError("Profile batch limits must be positive")


@dataclass(frozen=True, slots=True)
class ProfileBatchContext:
    source_references: tuple[str, ...]
    source_orders: tuple[int, ...]
    source_bytes: int
    limits: ProfileBatchLimits
    contract_version: str = PROFILE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_references", tuple(self.source_references))
        object.__setattr__(self, "source_orders", tuple(self.source_orders))
        if self.contract_version != PROFILE_CONTRACT_VERSION:
            raise ValueError("unsupported Profile Arrow contract version")
        if not self.source_references or any(not value for value in self.source_references):
            raise ValueError("Profile source references must not be empty")
        if len(set(self.source_references)) != len(self.source_references):
            raise ValueError("Profile source references must be unique")
        if len(self.source_references) != len(self.source_orders):
            raise ValueError("Profile source facts must be row-aligned")
        if any(value < 0 for value in self.source_orders):
            raise ValueError("Profile source order must not be negative")
        if any(
            right <= left
            for left, right in zip(self.source_orders, self.source_orders[1:], strict=False)
        ):
            raise ValueError("Profile source order must be deterministic")
        if self.source_bytes < 0 or self.source_bytes > self.limits.max_bytes:
            raise ValueError("Profile source batch exceeds its byte limit")
        if len(self.source_orders) > self.limits.max_rows:
            raise ValueError("Profile source batch exceeds its row limit")


@dataclass(frozen=True, slots=True)
class ProfileInputBatch:
    records: pa.RecordBatch
    context: ProfileBatchContext

    def __post_init__(self) -> None:
        if not isinstance(self.records, pa.RecordBatch):
            raise TypeError("Profile input records must be an Arrow RecordBatch")
        if self.records.num_rows != len(self.context.source_references):
            raise ValueError("Profile input records and source facts must be row-aligned")
        if self.records.nbytes > self.context.limits.max_bytes:
            raise ValueError("Profile input batch exceeds its byte limit")
        if self.records.nbytes > self.context.limits.max_memory_bytes:
            raise ValueError("Profile input batch exceeds its memory limit")


@dataclass(frozen=True, slots=True)
class ProfileNormalizationResult:
    batches: Iterator[pa.RecordBatch]
    accepted_source_counts: Mapping[str, int]
    rejections: tuple[NormalizationRejection, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "accepted_source_counts", dict(self.accepted_source_counts))
        object.__setattr__(self, "rejections", tuple(self.rejections))


class ProfileNormalizer(Protocol):
    def normalize(self, batch: ProfileInputBatch) -> ProfileNormalizationResult: ...


def source_value(batch: ProfileInputBatch, index: int, name: str, default: Any = None) -> Any:
    """Read one source field from the host-owned Arrow batch."""
    column_index = batch.records.schema.get_field_index(name)
    if column_index < 0:
        return default
    field = batch.records.schema.field(column_index)
    value = batch.records.column(column_index)[index].as_py()
    if value is None:
        return default
    if getattr(field.type, "extension_name", None) == "arrow.json":
        return orjson.loads(value)
    return value


def source_values(batch: ProfileInputBatch, index: int) -> dict[str, Any]:
    """Build one transient source mapping for existing semantic Profile code."""
    return {
        name: source_value(batch, index, name)
        for name in batch.records.schema.names
    }


def source_record_batch(rows: Sequence[Mapping[str, Any]]) -> pa.RecordBatch:
    """Encode a bounded source window as a typed Arrow RecordBatch."""
    names: list[str] = []
    for row in rows:
        for name in row:
            if name not in names:
                names.append(name)
    arrays = []
    for name in names:
        values = [row.get(name) for row in rows]
        try:
            arrays.append(pa.array(values))
        except (pa.ArrowException, TypeError, ValueError):
            arrays.append(
                pa.array(
                    [None if value is None else orjson.dumps(value).decode() for value in values],
                    type=pa.json_(),
                )
            )
    return pa.RecordBatch.from_arrays(arrays, names=names)


def canonical_result(
    source: ProfileInputBatch,
    records: Iterable[CanonicalWorkloadRecord],
    *,
    accepted_source_counts: Mapping[str, int],
    rejections: Iterable[NormalizationRejection] = (),
) -> ProfileNormalizationResult:
    return ProfileNormalizationResult(
        _canonical_batches(records, source.context.limits),
        accepted_source_counts,
        tuple(rejections),
    )


def _canonical_batches(
    records: Iterable[CanonicalWorkloadRecord], limits: ProfileBatchLimits
) -> Iterator[pa.RecordBatch]:
    buffered: list[CanonicalWorkloadRecord] = []
    buffered_batch: pa.RecordBatch | None = None
    for record in records:
        candidate = [*buffered, record]
        candidate_batch = canonical_record_batch(candidate)
        if len(candidate) <= limits.max_rows and _within_limits(candidate_batch, limits):
            buffered = candidate
            buffered_batch = candidate_batch
            continue
        if not buffered:
            raise ValueError("canonical Profile row exceeds the output batch limits")
        assert buffered_batch is not None
        yield buffered_batch
        buffered = [record]
        buffered_batch = canonical_record_batch(buffered)
        if not _within_limits(buffered_batch, limits):
            raise ValueError("canonical Profile row exceeds the output batch limits")
    if buffered_batch is not None:
        yield buffered_batch


def _within_limits(batch: pa.RecordBatch, limits: ProfileBatchLimits) -> bool:
    return (
        batch.nbytes <= limits.max_bytes
        and batch.nbytes <= limits.max_memory_bytes
    )


def normalize_profile_batch(
    normalizer: ProfileNormalizer,
    batch: ProfileInputBatch,
    profile_identity: str,
    *,
    capabilities: ProfileCapabilities,
    unit_kind: str,
) -> ProfileNormalizationResult:
    if not isinstance(batch, ProfileInputBatch):
        raise TypeError("Profile normalizers accept only ProfileInputBatch")
    result = normalizer.normalize(batch)
    if not isinstance(result, ProfileNormalizationResult):
        raise TypeError("Profile normalizer must return ProfileNormalizationResult")
    if not isinstance(result.batches, Iterator):
        raise TypeError("Profile output batches must be a streaming iterator")
    accepted = result.accepted_source_counts
    for rejection in result.rejections:
        if not isinstance(rejection, NormalizationRejection):
            raise TypeError("Profile rejections must be NormalizationRejection values")
        if rejection.profile_identity != profile_identity:
            raise ValueError("Profile rejection identity does not match the resolved Profile")
    if unit_kind not in capabilities.unit_kinds:
        raise ValueError(f"Profile does not support workload unit kind {unit_kind!r}")
    if result.rejections and not capabilities.allows_rejections:
        raise ValueError("Profile does not declare normalization rejections")
    rejected = tuple(item.source_ref for item in result.rejections)
    source_refs = tuple(batch.context.source_references)
    if len(set(rejected)) != len(rejected):
        raise ValueError("Profile source coverage must not contain duplicate references")
    if (
        set(accepted).intersection(rejected)
        or set(accepted).union(rejected) != set(source_refs)
    ):
        raise ValueError("Profile result must cover every input source reference")
    if any(
        isinstance(count, bool) or not isinstance(count, int) or count <= 0
        for count in accepted.values()
    ):
        raise ValueError("Profile accepted source counts must be positive integers")
    return ProfileNormalizationResult(
        _validated_batches(
            result.batches,
            batch.context.limits,
            expected_output_rows=sum(accepted.values()),
            capabilities=capabilities,
        ),
        accepted,
        result.rejections,
    )


def _validated_batches(
    batches: Iterator[pa.RecordBatch],
    limits: ProfileBatchLimits,
    *,
    expected_output_rows: int,
    capabilities: ProfileCapabilities,
) -> Iterator[pa.RecordBatch]:
    previous_order = -1
    output_rows = 0
    for batch in batches:
        if not isinstance(batch, pa.RecordBatch):
            raise TypeError("Profile output batches must be Arrow RecordBatches")
        if not batch.schema.equals(CANONICAL_SCHEMA, check_metadata=True):
            raise ValueError("Profile output does not match the canonical Arrow schema")
        if batch.num_rows > limits.max_rows:
            raise ValueError("Profile output batch exceeds its row limit")
        if batch.nbytes > limits.max_bytes:
            raise ValueError("Profile output batch exceeds its byte limit")
        if batch.nbytes > limits.max_memory_bytes:
            raise ValueError("Profile output batch exceeds its memory limit")
        output_rows += batch.num_rows
        for value in batch.column("source_order"):
            source_order = value.as_py()
            if source_order < previous_order:
                raise ValueError("Profile output source order must be deterministic")
            previous_order = source_order
        for record in canonical_records(batch):
            _validate_capabilities(record, capabilities)
        yield batch
    if output_rows != expected_output_rows:
        raise ValueError("Profile output rows do not match accepted source coverage")


def _validate_capabilities(
    record: CanonicalWorkloadRecord,
    capabilities: ProfileCapabilities,
) -> None:
    model_input_kind = _model_input_kind(record.model_input)
    if record.input_kind is not model_input_kind:
        raise ValueError("Profile output input kind does not match its model input")
    if record.input_kind not in capabilities.input_kinds:
        raise ValueError(
            f"Profile output input kind {record.input_kind.value!r} is not declared"
        )
    media_kinds = _record_media_kinds(record)
    unsupported = media_kinds.difference(capabilities.media_kinds)
    if unsupported:
        raise ValueError(
            f"Profile output media kind {sorted(unsupported)!r} is not declared"
        )


def _record_media_kinds(record: CanonicalWorkloadRecord) -> set[str]:
    model_input = record.model_input
    if isinstance(model_input, AudioInput):
        return {model_input.media.kind}
    if not isinstance(model_input, ChatInput):
        return set()
    return {
        part.kind
        for message in model_input.messages
        if not isinstance(message.content, str)
        for part in message.content
        if isinstance(part, (MediaLocator, MediaReference))
    }


def _model_input_kind(model_input: object) -> CanonicalInputKind:
    for model_type, input_kind in (
        (ChatInput, CanonicalInputKind.CHAT),
        (CompletionInput, CanonicalInputKind.COMPLETION),
        (EmbeddingInput, CanonicalInputKind.EMBEDDING),
        (RerankInput, CanonicalInputKind.RERANK),
        (AudioInput, CanonicalInputKind.AUDIO),
    ):
        if isinstance(model_input, model_type):
            return input_kind
    raise TypeError("Profile output model input is not canonical")


__all__ = [
    "PROFILE_CONTRACT_VERSION",
    "ProfileBatchContext",
    "ProfileBatchLimits",
    "ProfileInputBatch",
    "ProfileNormalizationResult",
    "ProfileNormalizer",
    "canonical_records",
    "canonical_result",
    "normalize_profile_batch",
    "source_record_batch",
    "source_value",
    "source_values",
]
