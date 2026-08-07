from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from collections.abc import Iterable, Iterator

from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
)
from perf_benchmark.datasets.preparation.construction import (
    ConversationKeyPartition,
    WorkloadConstructor,
    WorkloadUnitKind,
)
from perf_benchmark.datasets.preparation.generation import extract_canonical_text


@dataclass(frozen=True, slots=True)
class EmpiricalArchetype:
    records: tuple[CanonicalWorkloadRecord, ...]

    @property
    def input_kind(self) -> CanonicalInputKind:
        return self.records[0].input_kind


@dataclass(frozen=True, slots=True)
class EmpiricalWorkloadModel:
    version: str
    input_kind: CanonicalInputKind
    unit_kind: WorkloadUnitKind
    archetypes: tuple[EmpiricalArchetype, ...]
    sample_limit: int

    @classmethod
    def build(
        cls,
        records: Iterable[CanonicalWorkloadRecord],
        *,
        input_kind: CanonicalInputKind,
        unit_kind: WorkloadUnitKind,
        sample_limit: int,
        max_turns: int,
    ) -> "EmpiricalWorkloadModel":
        values = tuple(record for record in records if record.input_kind is input_kind)
        if not values:
            raise ValueError(f"empirical model has no canonical {input_kind.value} records")
        if unit_kind is WorkloadUnitKind.INDEPENDENT:
            archetypes = tuple(EmpiricalArchetype((record,)) for record in values[:sample_limit])
        else:
            by_id = {record.source_request_id: record for record in values}
            candidates = WorkloadConstructor().construct(
                values,
                unit_kind=WorkloadUnitKind.SESSION,
                partition=ConversationKeyPartition(),
            )
            archetypes = tuple(
                EmpiricalArchetype(tuple(by_id[request_id] for request_id in candidate.record_ids)[:max_turns])
                for candidate in candidates[:sample_limit]
            )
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
        return cls("empirical-workload-v1", input_kind, unit_kind, archetypes, sample_limit)

    def generate(self, *, count: int, seed: int, tokenizer) -> Iterator[CanonicalWorkloadRecord]:
        for unit_ordinal in range(count):
            rng = random.Random(_stable_seed(seed, unit_ordinal))
            archetype = self.archetypes[rng.randrange(len(self.archetypes))]
            session = self.unit_kind is WorkloadUnitKind.SESSION
            for turn_ordinal, source in enumerate(archetype.records):
                output_limit = (
                    source.historical_usage.completion_tokens
                    if self.input_kind in {CanonicalInputKind.CHAT, CanonicalInputKind.COMPLETION}
                    else None
                )
                text = extract_canonical_text(source)
                prepared_count = len(tokenizer.encode(text, add_special_tokens=False)) if text else 0
                yield CanonicalWorkloadRecord(
                    source_request_id=(
                        f"generated-session-{unit_ordinal}:{turn_ordinal}"
                        if session else f"generated-{unit_ordinal}"
                    ),
                    model_input=source.model_input,
                    input_kind=self.input_kind,
                    source_order=unit_ordinal * 1_000_000 + turn_ordinal,
                    user_key=source.user_key,
                    conversation_key=(
                        f"generated-session-{unit_ordinal}" if session else None
                    ),
                    turn_ordinal=turn_ordinal if session else None,
                    historical_usage=HistoricalTokenUsage(),
                    prepared_input_token_count=prepared_count,
                    requested_output_limit=output_limit,
                    generated_session=session,
                    metadata={"generation_mode": "empirical-random", "model_version": self.version},
                )


def _stable_seed(seed: int, ordinal: int) -> int:
    return int.from_bytes(
        hashlib.blake2b(f"{seed}:{ordinal}".encode("ascii"), digest_size=16).digest(),
        "big",
    )


__all__ = ["EmpiricalArchetype", "EmpiricalWorkloadModel"]
