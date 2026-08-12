"""Selection of lightweight Prepared Dataset candidates before workload materialization."""

from __future__ import annotations

import hashlib
import heapq
import json
import os
import pickle
import sqlite3
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Iterable, Iterator, Mapping

from perf_benchmark.datasets.preparation import PreparedDatasetRef, PreparedDatasetStore
from perf_benchmark.datasets.preparation.construction import WorkloadCandidate
from perf_benchmark.datasets.preparation.downstream import PreparedWorkload

if TYPE_CHECKING:
    from perf_benchmark.datasets.preparation.token_index import CandidateTokenIndexRef


@dataclass(frozen=True, slots=True)
class SelectionPolicy:
    """One policy seam for filtering, deterministic order, quota, and pool capping."""

    order_by: tuple[str, ...] = ("source_order", "candidate_id")
    input_kinds: frozenset[str] = frozenset()
    user_quota: int | None = None
    seed: int = 0
    candidate_pool_cap: int | None = None
    minimum_input_tokens: int | None = None
    maximum_input_tokens: int | None = None

    def __post_init__(self) -> None:
        supported = {"source_order", "candidate_id", "stable-random"}
        if not self.order_by or any(item not in supported for item in self.order_by):
            raise ValueError("Selection Policy contains an unsupported order key")
        if self.user_quota is not None and self.user_quota <= 0:
            raise ValueError("Selection Policy user quota must be positive")
        if self.candidate_pool_cap is not None and self.candidate_pool_cap <= 0:
            raise ValueError("Selection Policy candidate pool cap must be positive")
        if any(
            value is not None and value < 0
            for value in (self.minimum_input_tokens, self.maximum_input_tokens)
        ):
            raise ValueError("Selection Policy token bounds must not be negative")
        if (
            self.minimum_input_tokens is not None
            and self.maximum_input_tokens is not None
            and self.minimum_input_tokens > self.maximum_input_tokens
        ):
            raise ValueError("Selection Policy minimum token bound exceeds maximum")
        object.__setattr__(self, "order_by", tuple(self.order_by))
        object.__setattr__(self, "input_kinds", frozenset(self.input_kinds))

    @property
    def identity(self) -> str:
        return json.dumps(self.as_mapping(), sort_keys=True, separators=(",", ":"))

    def as_mapping(self) -> dict[str, object]:
        return {
            "order_by": self.order_by,
            "input_kinds": tuple(sorted(self.input_kinds)),
            "user_quota": self.user_quota,
            "seed": self.seed,
            "candidate_pool_cap": self.candidate_pool_cap,
            "minimum_input_tokens": self.minimum_input_tokens,
            "maximum_input_tokens": self.maximum_input_tokens,
        }

    @property
    def requires_candidate_token_index(self) -> bool:
        return self.minimum_input_tokens is not None or self.maximum_input_tokens is not None

    def eligible(self, candidate: WorkloadCandidate) -> bool:
        return not self.input_kinds or candidate.input_kind.value in self.input_kinds

    def sort_key(self, candidate: WorkloadCandidate) -> tuple[object, ...]:
        values: list[object] = []
        for key in self.order_by:
            if key == "source_order":
                values.append(candidate.source_order)
            elif key == "candidate_id":
                values.append(candidate.candidate_id)
            else:
                values.append(_stable_rank(self.seed, candidate.candidate_id))
        values.append(candidate.candidate_id)
        return tuple(values)


@dataclass(frozen=True, slots=True)
class SelectionDemand:
    """Demand derived from Trial and warmup requirements."""

    limit: int | None = None
    warmup_count: int = 0
    measured_count: int | None = None

    def __post_init__(self) -> None:
        if self.limit is not None and self.measured_count is not None:
            raise ValueError("Selection Demand has multiple quantity authorities")
        for name, value in (("limit", self.limit), ("measured_count", self.measured_count)):
            if value is not None and value <= 0:
                raise ValueError(f"Selection Demand {name} must be positive")
        if self.warmup_count < 0:
            raise ValueError("Selection Demand warmup count must not be negative")

    @property
    def required_count(self) -> int | None:
        ordinary = self.limit if self.limit is not None else self.measured_count
        return None if ordinary is None else ordinary + self.warmup_count

    @classmethod
    def from_trial(
        cls, *, measured_count: int, warmup_count: int = 0, concurrency_multiplier: int = 1
    ) -> "SelectionDemand":
        if concurrency_multiplier <= 0:
            raise ValueError("Selection Demand concurrency multiplier must be positive")
        return cls(
            measured_count=measured_count * concurrency_multiplier, warmup_count=warmup_count
        )


@dataclass(frozen=True, slots=True)
class SelectionEntry:
    candidate_id: str
    rank: int
    source_order: int


@dataclass(frozen=True, slots=True)
class Selection:
    selection_id: str
    prepared_dataset_identity: tuple[str, str, str]
    construction_identity: str
    policy_json: str
    demand: SelectionDemand
    entries: tuple[SelectionEntry, ...]
    selected_ids_hash: str
    provenance: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "entries", tuple(self.entries))
        object.__setattr__(self, "provenance", MappingProxyType(dict(self.provenance)))

    @property
    def candidate_ids(self) -> tuple[str, ...]:
        return tuple(item.candidate_id for item in self.entries)

    @property
    def selected_count(self) -> int:
        return len(self.entries)


@dataclass(frozen=True, slots=True)
class SelectionArtifactRef:
    location: Path
    selection_id: str
    schema_version: str = "selection-v1"

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", Path(self.location).resolve())


class SelectionStore:
    SCHEMA_VERSION = "selection-v1"

    @classmethod
    def publish(
        cls, location: str | os.PathLike[str], selection: Selection
    ) -> SelectionArtifactRef:
        target = Path(location).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, staging_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".sqlite3", dir=target.parent
        )
        os.close(descriptor)
        staging = Path(staging_name)
        connection = sqlite3.connect(staging)
        try:
            connection.executescript(
                """
                CREATE TABLE selection_metadata (
                  schema_version TEXT NOT NULL,
                  selection_id TEXT NOT NULL,
                  prepared_schema TEXT NOT NULL,
                  prepared_format TEXT NOT NULL,
                  prepared_artifact_identity TEXT NOT NULL,
                  construction_identity TEXT NOT NULL,
                  policy_json TEXT NOT NULL,
                  demand_json TEXT NOT NULL,
                  selected_ids_hash TEXT NOT NULL,
                  provenance_json TEXT NOT NULL
                );
                CREATE TABLE selection_items (
                  rank INTEGER PRIMARY KEY,
                  candidate_id TEXT NOT NULL UNIQUE,
                  source_order INTEGER NOT NULL
                );
                """
            )
            connection.execute(
                "INSERT INTO selection_metadata VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cls.SCHEMA_VERSION,
                    selection.selection_id,
                    *selection.prepared_dataset_identity,
                    selection.construction_identity,
                    selection.policy_json,
                    json.dumps(
                        {
                            "limit": selection.demand.limit,
                            "warmup_count": selection.demand.warmup_count,
                            "measured_count": selection.demand.measured_count,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                    selection.selected_ids_hash,
                    json.dumps(dict(selection.provenance), sort_keys=True, separators=(",", ":")),
                ),
            )
            connection.executemany(
                "INSERT INTO selection_items VALUES (?, ?, ?)",
                ((item.rank, item.candidate_id, item.source_order) for item in selection.entries),
            )
            connection.commit()
            connection.close()
            os.replace(staging, target)
        except BaseException:
            connection.close()
            staging.unlink(missing_ok=True)
            raise
        return SelectionArtifactRef(target, selection.selection_id)

    @classmethod
    def open(cls, reference: SelectionArtifactRef) -> Selection:
        with sqlite3.connect(reference.location) as connection:
            row = connection.execute("SELECT * FROM selection_metadata").fetchone()
            entries = tuple(
                SelectionEntry(candidate_id, rank, source_order)
                for rank, candidate_id, source_order in connection.execute(
                    "SELECT rank, candidate_id, source_order FROM selection_items ORDER BY rank"
                )
            )
        if row is None or row[0] != cls.SCHEMA_VERSION or row[1] != reference.selection_id:
            raise ValueError("Selection artifact identity mismatch")
        demand_payload = json.loads(row[7])
        selection = Selection(
            row[1],
            (row[2], row[3], row[4]),
            row[5],
            row[6],
            SelectionDemand(**demand_payload),
            entries,
            row[8],
            json.loads(row[9]),
        )
        if _ids_hash(iter(selection.candidate_ids)) != selection.selected_ids_hash:
            raise ValueError("Selection artifact candidate hash mismatch")
        return selection


class SelectionEngine:
    """Build a deterministic immutable Selection from lightweight candidates."""

    def select(
        self,
        candidates: Iterable[WorkloadCandidate],
        *,
        policy: SelectionPolicy | None = None,
        demand: SelectionDemand | None = None,
        prepared: PreparedDatasetRef | None = None,
        token_index: CandidateTokenIndexRef | None = None,
    ) -> Selection:
        policy = policy or SelectionPolicy()
        demand = demand or SelectionDemand()
        if policy.requires_candidate_token_index and token_index is None:
            raise ValueError("token-dependent Selection Policy requires a Candidate Token Index")
        eligible = (
            candidate
            for candidate in candidates
            if policy.eligible(candidate) and _matches_token_policy(candidate, policy, token_index)
        )
        required = demand.required_count
        bounded_count = policy.candidate_pool_cap or required
        if bounded_count is None:
            raise ValueError(
                "Selection requires finite Trial demand or an explicit candidate pool cap"
            )
        if policy.user_quota is not None:
            ordered = _select_with_disk_backed_quota(
                eligible,
                policy,
                stop_after=bounded_count,
            )
        else:
            ordered = heapq.nsmallest(bounded_count, eligible, key=policy.sort_key)
        if policy.candidate_pool_cap is not None:
            ordered = ordered[: policy.candidate_pool_cap]
        if required is not None and len(ordered) < required:
            raise ValueError(
                f"Selection allocation shortage: required={required}, available={len(ordered)}"
            )
        selected = ordered if required is None else ordered[:required]
        if not selected:
            raise ValueError("Selection produced no candidates")
        entries = tuple(
            SelectionEntry(item.candidate_id, rank, item.source_order)
            for rank, item in enumerate(selected)
        )
        ids_hash = _ids_hash(item.candidate_id for item in entries)
        prepared_identity = (
            (
                prepared.schema_version,
                prepared.record_format,
                prepared.artifact_identity,
            )
            if prepared is not None
            else ("", "", "")
        )
        construction_identity = selected[0].construction_identity
        if any(item.construction_identity != construction_identity for item in selected):
            raise ValueError("Selection candidates do not share one Workload Construction contract")
        policy_json = policy.identity
        demand_identity = json.dumps(
            {
                "limit": demand.limit,
                "warmup_count": demand.warmup_count,
                "measured_count": demand.measured_count,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        selection_id = hashlib.sha256(
            f"selection-algorithm-v1\0{prepared_identity}\0{construction_identity}\0"
            f"{policy_json}\0{demand_identity}\0{ids_hash}".encode()
        ).hexdigest()[:32]
        return Selection(
            selection_id,
            prepared_identity,
            construction_identity,
            policy_json,
            demand,
            entries,
            ids_hash,
            {
                "policy": json.loads(policy_json),
                "demand": {
                    "limit": demand.limit,
                    "warmup_count": demand.warmup_count,
                    "measured_count": demand.measured_count,
                },
            },
        )


def materialize_selection(
    prepared: PreparedDatasetRef,
    selection: Selection,
    *,
    construction,
    tokenizer: object | None = None,
) -> PreparedWorkload:
    """Materialize only the candidates named by a frozen Selection."""

    from perf_benchmark.datasets.preparation.downstream import _materialize_workload

    if construction.identity != selection.construction_identity:
        raise ValueError("Selection Workload Construction identity does not match Prepared Dataset")
    units = []
    selected_candidates = []
    for entry in selection.entries:
        candidate = PreparedDatasetStore.open_candidate(
            prepared, construction, entry.candidate_id
        )
        records = {}
        for record in PreparedDatasetStore.open_candidate_records(
            prepared, construction, candidate.candidate_id
        ):
            if tokenizer is not None and record.prepared_input_token_count is None:
                from perf_benchmark.datasets.preparation.generation import extract_canonical_text

                record = replace(
                    record,
                    prepared_input_token_count=len(
                        tokenizer.encode(extract_canonical_text(record), add_special_tokens=False)
                    ),
                )
            records[record.source_request_id] = record
        workload = _materialize_workload((candidate,), records, construction=construction)
        units.extend(workload.units)
        selected_candidates.append(candidate)
    return PreparedWorkload(tuple(units), tuple(selected_candidates))


def _select_with_disk_backed_quota(
    candidates: Iterable[WorkloadCandidate],
    policy: SelectionPolicy,
    *,
    stop_after: int | None,
) -> list[WorkloadCandidate]:
    """Apply global ordering and per-user quota without dataset-sized Python state."""

    descriptor, name = tempfile.mkstemp(prefix="selection-quota-", suffix=".sqlite3")
    os.close(descriptor)
    path = Path(name)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            PRAGMA temp_store=FILE;
            CREATE TABLE candidates (
              candidate_id TEXT NOT NULL,
              source_order INTEGER NOT NULL,
              stable_rank TEXT NOT NULL,
              user_identity TEXT NOT NULL,
              payload BLOB NOT NULL
            );
            CREATE TABLE quota_counts (
              user_identity TEXT PRIMARY KEY,
              selected_count INTEGER NOT NULL
            ) WITHOUT ROWID;
            """
        )
        connection.executemany(
            "INSERT INTO candidates VALUES (?, ?, ?, ?, ?)",
            (
                (
                    candidate.candidate_id,
                    candidate.source_order,
                    f"{_stable_rank(policy.seed, candidate.candidate_id):016x}",
                    json.dumps(candidate.user_key, ensure_ascii=False),
                    sqlite3.Binary(pickle.dumps(candidate, protocol=pickle.HIGHEST_PROTOCOL)),
                )
                for candidate in candidates
            ),
        )
        connection.commit()
        order_columns = {
            "source_order": "source_order",
            "candidate_id": "candidate_id COLLATE BINARY",
            "stable-random": "stable_rank",
        }
        order_by = ", ".join(order_columns[item] for item in policy.order_by)
        result: list[WorkloadCandidate] = []
        rows = connection.execute(
            f"SELECT user_identity, payload FROM candidates "
            f"ORDER BY {order_by}, candidate_id COLLATE BINARY"
        )
        for user_identity, payload in rows:
            current = connection.execute(
                "SELECT selected_count FROM quota_counts WHERE user_identity = ?",
                (user_identity,),
            ).fetchone()
            if current is not None and int(current[0]) >= policy.user_quota:
                continue
            connection.execute(
                "INSERT INTO quota_counts VALUES (?, 1) "
                "ON CONFLICT(user_identity) DO UPDATE SET selected_count=selected_count+1",
                (user_identity,),
            )
            result.append(pickle.loads(payload))
            if stop_after is not None and len(result) >= stop_after:
                break
        return result
    finally:
        connection.close()
        path.unlink(missing_ok=True)


def _matches_token_policy(candidate, policy, token_index) -> bool:
    if not policy.requires_candidate_token_index:
        return True
    token_count = token_index.token_count(candidate.candidate_id)
    return (policy.minimum_input_tokens is None or token_count >= policy.minimum_input_tokens) and (
        policy.maximum_input_tokens is None or token_count <= policy.maximum_input_tokens
    )


def _stable_rank(seed: int, candidate_id: str) -> int:
    return int.from_bytes(
        hashlib.blake2b(f"selection\0{seed}\0{candidate_id}".encode(), digest_size=8).digest(),
        "big",
        signed=False,
    )


def _ids_hash(candidate_ids: Iterator[str]) -> str:
    digest = hashlib.sha256()
    for candidate_id in candidate_ids:
        digest.update(candidate_id.encode())
        digest.update(b"\0")
    return digest.hexdigest()


__all__ = [
    "Selection",
    "SelectionArtifactRef",
    "SelectionDemand",
    "SelectionEngine",
    "SelectionEntry",
    "SelectionPolicy",
    "SelectionStore",
    "materialize_selection",
]
