from __future__ import annotations

import os
import random
import sqlite3
import tempfile
from dataclasses import dataclass
from collections.abc import Iterable, Iterator

from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    record_from_json,
    record_to_json,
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
        path = _spool(records, input_kind)
        try:
            with sqlite3.connect(path) as connection:
                if unit_kind is WorkloadUnitKind.INDEPENDENT:
                    archetypes = tuple(
                        EmpiricalArchetype((record_from_json(row[0]),))
                        for row in connection.execute(
                            "SELECT record_json FROM records ORDER BY source_order, source_request_id LIMIT ?",
                            (sample_limit,),
                        )
                    )
                else:
                    missing = connection.execute(
                        "SELECT source_request_id FROM records WHERE conversation_key IS NULL "
                        "OR turn_ordinal IS NULL LIMIT 1"
                    ).fetchone()
                    if missing is not None:
                        raise ValueError(
                            f"Conversation Key and Turn ordinal are required for {missing[0]!r}"
                        )
                    keys = connection.execute(
                        "SELECT conversation_key FROM records GROUP BY conversation_key "
                        "ORDER BY MIN(source_order), conversation_key LIMIT ?",
                        (sample_limit,),
                    )
                    archetypes = tuple(
                        EmpiricalArchetype(
                            tuple(
                                record_from_json(row[0])
                                for row in connection.execute(
                                    "SELECT record_json FROM records WHERE conversation_key = ? "
                                    "ORDER BY turn_ordinal, source_order, source_request_id LIMIT ?",
                                    (key[0], max_turns),
                                )
                            )
                        )
                        for key in keys
                    )
        finally:
            os.unlink(path)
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


def _spool(records, input_kind: CanonicalInputKind) -> str:
    descriptor, path = tempfile.mkstemp(prefix="empirical-model-", suffix=".sqlite3")
    os.close(descriptor)
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE records (source_request_id TEXT PRIMARY KEY, source_order INTEGER NOT NULL, "
        "conversation_key TEXT, turn_ordinal INTEGER, record_json TEXT NOT NULL)"
    )
    count = 0
    try:
        for record in records:
            if record.input_kind is not input_kind:
                continue
            connection.execute(
                "INSERT INTO records VALUES (?, ?, ?, ?, ?)",
                (
                    record.source_request_id,
                    record.source_order,
                    record.conversation_key,
                    record.turn_ordinal,
                    record_to_json(record),
                ),
            )
            count += 1
        connection.commit()
    except BaseException:
        connection.close()
        os.unlink(path)
        raise
    connection.close()
    if count == 0:
        os.unlink(path)
        raise ValueError(f"empirical model has no canonical {input_kind.value} records")
    return path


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
