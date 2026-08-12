from __future__ import annotations

import random
import shutil
import tempfile
from dataclasses import dataclass
from collections.abc import Iterable, Iterator
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
)
from perf_benchmark.datasets.preparation.canonical_arrow import (
    CANONICAL_SCHEMA,
    canonical_record,
    canonical_record_batch,
)
from perf_benchmark.datasets.preparation.construction import (
    WorkloadUnitKind,
)
from perf_benchmark.datasets.preparation.generation import (
    derive_generation_seed,
    extract_canonical_text,
)


@dataclass(frozen=True, slots=True)
class EmpiricalArchetype:
    records: tuple[CanonicalWorkloadRecord, ...]

    @property
    def input_kind(self) -> CanonicalInputKind:
        return self.records[0].input_kind


@dataclass(frozen=True, slots=True)
class EmpiricalStructureFeatures:
    """Bounded structural facts retained alongside one joint archetype."""

    roles: tuple[tuple[str, ...], ...]
    segment_lengths: tuple[tuple[int, ...], ...]
    current_token_counts: tuple[int, ...]
    tool_counts: tuple[int, ...]
    turn_count: int
    inter_turn_gaps_seconds: tuple[float, ...] = ()

    def as_mapping(self) -> dict[str, object]:
        return {
            "roles": self.roles,
            "segment_lengths": self.segment_lengths,
            "current_token_counts": self.current_token_counts,
            "tool_counts": self.tool_counts,
            "turn_count": self.turn_count,
            "inter_turn_gaps_seconds": self.inter_turn_gaps_seconds,
        }


@dataclass(frozen=True, slots=True)
class EmpiricalWorkloadModel:
    version: str
    input_kind: CanonicalInputKind
    unit_kind: WorkloadUnitKind
    archetypes: tuple[EmpiricalArchetype, ...]
    sample_limit: int
    structure_features: tuple[EmpiricalStructureFeatures, ...] = ()

    @classmethod
    def build(
        cls,
        records: Iterable[CanonicalWorkloadRecord],
        *,
        input_kind: CanonicalInputKind,
        unit_kind: WorkloadUnitKind,
        sample_limit: int,
        max_turns: int,
        tokenizer: object | None = None,
    ) -> "EmpiricalWorkloadModel":
        temporary, path = _spool(records, input_kind)
        try:
            with duckdb.connect() as connection:
                if unit_kind is WorkloadUnitKind.INDEPENDENT:
                    archetypes = tuple(
                        EmpiricalArchetype((record,))
                        for record in _query_records(
                            connection,
                            "SELECT * FROM read_parquet(?) "
                            "ORDER BY source_order, source_request_id LIMIT ?",
                            (str(path), sample_limit),
                        )
                    )
                else:
                    missing = connection.execute(
                        "SELECT source_request_id FROM read_parquet(?) WHERE conversation_key IS NULL "
                        "OR turn_ordinal IS NULL LIMIT 1"
                        , (str(path),)
                    ).fetchone()
                    if missing is not None:
                        raise ValueError(
                            f"Conversation Key and Turn ordinal are required for {missing[0]!r}"
                        )
                    keys = connection.execute(
                        "SELECT conversation_key FROM read_parquet(?) GROUP BY conversation_key "
                        "ORDER BY MIN(source_order), conversation_key LIMIT ?",
                        (str(path), sample_limit),
                    ).fetchall()
                    archetypes = tuple(
                        EmpiricalArchetype(
                            tuple(
                                _query_records(
                                    connection,
                                    "SELECT * FROM read_parquet(?) WHERE conversation_key = ? "
                                    "ORDER BY turn_ordinal, source_order, source_request_id LIMIT ?",
                                    (str(path), key[0], max_turns),
                                )
                            )
                        )
                        for key in keys
                    )
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
        if not archetypes:
            raise ValueError("empirical model has no bounded workload archetypes")
        if input_kind in {CanonicalInputKind.CHAT, CanonicalInputKind.COMPLETION}:
            missing = [
                record.source_request_id
                for archetype in archetypes
                for record in archetype.records
                if record.historical_usage.completion_tokens is None
            ]
            if missing:
                raise ValueError(
                    "empirical generative output requires Historical Completion Tokens; "
                    f"missing for {missing[0]!r}"
                )
        features = tuple(
            _features(archetype, tokenizer=tokenizer) for archetype in archetypes
        )
        return cls("empirical-workload-v2", input_kind, unit_kind, archetypes, sample_limit, features)

    def summary(self) -> dict[str, object]:
        return {
            "archetype_count": len(self.archetypes),
            "sample_limit": self.sample_limit,
            "structure_features": len(self.structure_features),
            "joint_turn_counts": tuple(feature.turn_count for feature in self.structure_features),
        }

    def generate(
        self, *, count: int, global_seed: int, tokenizer
    ) -> Iterator[CanonicalWorkloadRecord]:
        yield from self.generate_ordinals(
            range(count), global_seed=global_seed, tokenizer=tokenizer
        )

    def generate_ordinals(
        self, ordinals, *, global_seed: int, tokenizer
    ) -> Iterator[CanonicalWorkloadRecord]:
        for unit_ordinal in ordinals:
            rng = random.Random(
                derive_generation_seed(
                    global_seed, "empirical-random", unit_ordinal, "archetype"
                )
            )
            feature_index = rng.randrange(len(self.archetypes))
            archetype = self.archetypes[feature_index]
            session = self.unit_kind is WorkloadUnitKind.SESSION
            for turn_ordinal, source in enumerate(archetype.records):
                sequence_id = f"generated-session-{unit_ordinal}"
                request_id = (
                    f"{sequence_id}:{turn_ordinal}"
                    if session
                    else f"generated-{unit_ordinal}"
                )
                output_limit = (
                    source.historical_usage.completion_tokens
                    if self.input_kind in {CanonicalInputKind.CHAT, CanonicalInputKind.COMPLETION}
                    else None
                )
                text = extract_canonical_text(source)
                prepared_count = len(tokenizer.encode(text, add_special_tokens=False)) if text else 0
                yield CanonicalWorkloadRecord(
                    source_request_id=request_id,
                    request_projection_id=None if session else request_id,
                    model_input=source.model_input,
                    input_kind=self.input_kind,
                    source_order=unit_ordinal * 1_000_000 + turn_ordinal,
                    user_key=source.user_key,
                    conversation_key=(
                        sequence_id if session else None
                    ),
                    session_key=sequence_id if session else None,
                    turn_ordinal=turn_ordinal if session else None,
                    historical_usage=HistoricalTokenUsage(),
                    prepared_input_token_count=prepared_count,
                    requested_output_limit=output_limit,
                    generated_session=session,
                    metadata={
                        "generation_mode": "empirical-random",
                        "model_version": self.version,
                    },
                )


def _spool(records, input_kind: CanonicalInputKind) -> tuple[Path, Path]:
    temporary = Path(tempfile.mkdtemp(prefix="empirical-model-"))
    path = temporary / "canonical_records.parquet"
    writer = pq.ParquetWriter(path, CANONICAL_SCHEMA)
    batch: list[CanonicalWorkloadRecord] = []
    count = 0
    try:
        for record in records:
            if record.input_kind is not input_kind:
                continue
            batch.append(record)
            count += 1
            if len(batch) >= 512:
                writer.write_batch(canonical_record_batch(batch))
                batch.clear()
        if batch:
            writer.write_batch(canonical_record_batch(batch))
    except BaseException:
        writer.close()
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    writer.close()
    if count == 0:
        shutil.rmtree(temporary, ignore_errors=True)
        raise ValueError(f"empirical model has no canonical {input_kind.value} records")
    return temporary, path


def _query_records(connection, query: str, parameters: tuple[object, ...]):
    reader = connection.execute(query, parameters).to_arrow_reader(512)
    for batch in reader:
        for index in range(batch.num_rows):
            yield canonical_record(batch, index)


def _features(archetype: EmpiricalArchetype, *, tokenizer: object | None) -> EmpiricalStructureFeatures:
    roles: list[tuple[str, ...]] = []
    segment_lengths: list[tuple[int, ...]] = []
    current_token_counts: list[int] = []
    tool_counts: list[int] = []
    gaps: list[float] = []
    previous_created = None
    for record in archetype.records:
        model_input = record.model_input
        if hasattr(model_input, "messages"):
            messages = model_input.messages
            roles.append(tuple(message.role for message in messages))
            segment_lengths.append(
                tuple(
                    len(message.content)
                    if isinstance(message.content, str)
                    else sum(len(part.text) for part in message.content if hasattr(part, "text"))
                    for message in messages
                )
            )
            tool_counts.append(len(getattr(model_input, "tools", ())))
        else:
            text = extract_canonical_text(record)
            roles.append(())
            segment_lengths.append((len(text),) if text else ())
            tool_counts.append(0)
        text = extract_canonical_text(record)
        current_token_counts.append(
            len(tokenizer.encode(text, add_special_tokens=False))
            if tokenizer is not None and text
            else (record.prepared_input_token_count or 0)
        )
        if previous_created is not None and record.source_created_at is not None:
            gaps.append((record.source_created_at - previous_created).total_seconds())
        previous_created = record.source_created_at
    return EmpiricalStructureFeatures(
        tuple(roles), tuple(segment_lengths), tuple(current_token_counts),
        tuple(tool_counts), len(archetype.records), tuple(gaps)
    )


__all__ = ["EmpiricalArchetype", "EmpiricalStructureFeatures", "EmpiricalWorkloadModel"]
