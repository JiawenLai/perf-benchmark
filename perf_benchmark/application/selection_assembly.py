# Selection Policy assembly over the frozen Prepared Dataset.

from __future__ import annotations

import json
import hashlib
import logging
import secrets
import shutil
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from collections.abc import Callable, Iterator

from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.core.models import (
    ContextMode,
    ExecutionSequence,
    PreparedWorkload,
    SelectionManifest,
    SelectionPoolRef,
    SelectionRef,
    WorkloadView,
)
from perf_benchmark.application.dataset_preparation import PreparedDataset
from perf_benchmark.datasets.preparation.media import MediaLimits, PreparedMediaStore
from perf_benchmark.datasets.preparation.prepared_workload import (
    PreparedWorkloadArtifact,
    PreparedWorkloadStaging,
)
from perf_benchmark.datasets.preparation import PreparedDatasetStore, record_to_obj
from perf_benchmark.datasets.preparation.generation import extract_canonical_text
from perf_benchmark.datasets.preparation.token_index import (
    CandidateTokenIndexRef,
    CandidateTokenIndexStore,
)
from perf_benchmark.application.canonical_protocol import validate_protocol_record
from perf_benchmark.datasets.preparation.construction import WorkloadConstruction
from perf_benchmark.datasets.preparation.context import prepare_context_unit


logger = logging.getLogger(__name__)
SELECTION_POLICY_IDENTITY = "selection-policy-v1"
_CREATED_ORDER = "historical_start_ns, unit_id"
_SOURCE_ORDER = "source_rank, unit_id"


def _selection_digest(items: Iterator[tuple[int, str]]) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    for _, candidate_id in items:
        digest.update(candidate_id.encode())
        digest.update(b"\0")
        count += 1
    return count, digest.hexdigest()


@dataclass(frozen=True, slots=True)
class ResolvedSelectionPlan:
    policy_identity: str
    config_json: str


@dataclass(frozen=True, slots=True)
class SelectionRankSpace:
    selected_count: int
    path: Path = field(repr=False, compare=False)

    def iter_items(self):
        import duckdb

        with duckdb.connect() as connection:
            cursor = connection.execute(
                "SELECT rank, unit_id FROM read_parquet(?) ORDER BY rank", (str(self.path),)
            )
            while rows := cursor.fetchmany(512):
                for rank, candidate_id in rows:
                    yield int(rank), str(candidate_id)

    def rank_hash(self, start: int, count: int, *, cycle: bool = False) -> str:
        if start < 0 or count < 0:
            raise ValueError("allocation rank range must not be negative")
        if self.selected_count == 0:
            raise ValueError("cannot hash an empty Selection")
        if not cycle and start + count > self.selected_count:
            raise ValueError("allocation rank range exceeds selected count")
        digest = hashlib.sha256()
        if cycle:
            remaining = count
            position = start % self.selected_count
            while remaining:
                take = min(remaining, self.selected_count - position)
                self._update_hash(digest, position, take)
                remaining -= take
                position = 0
            return digest.hexdigest()
        self._update_hash(digest, start, count)
        return digest.hexdigest()

    def _update_hash(self, digest, start: int, count: int) -> None:
        stop = start + count
        observed = 0
        for rank, candidate_id in self.iter_items():
            if rank < start:
                continue
            if rank >= stop:
                break
            digest.update(candidate_id.encode())
            digest.update(b"\0")
            observed += 1
        if observed != count:
            raise ValueError("allocation rank range is incomplete")


@dataclass(frozen=True, slots=True)
class PreparedWorkloadRankSpace:
    path: Path
    selected_count: int

    def iter_items(self):
        import duckdb

        units = self.path / PreparedWorkloadArtifact.UNITS_NAME
        with duckdb.connect() as connection:
            cursor = connection.execute(
                "SELECT rank, unit_id FROM read_parquet(?) ORDER BY rank", (str(units),)
            )
            while rows := cursor.fetchmany(512):
                for rank, candidate_id in rows:
                    yield int(rank), str(candidate_id)

    def rank_hash(self, start: int, count: int, *, cycle: bool = False) -> str:
        return SelectionRankSpace.rank_hash(self, start, count, cycle=cycle)

    _update_hash = SelectionRankSpace._update_hash


def configured_selection_assembly(
    work_dir: str | Path,
    config: SelectionConfigModel,
    *,
    required_units: int | None = None,
    minimum_turns: int = 1,
    seed: int = 2024,
    token_counter: object | None = None,
    media_limits: MediaLimits | None = None,
    protocol_capabilities=None,
    context_mode: ContextMode = ContextMode.RECORDED_SNAPSHOT,
) -> "SelectionAssemblyService":
    """Compose the fixed Selection policy and its materialization settings."""

    return SelectionAssemblyService(
        work_dir,
        config,
        required_units=required_units,
        minimum_turns=minimum_turns,
        seed=seed,
        token_counter=token_counter,
        media_limits=media_limits,
        protocol_capabilities=protocol_capabilities,
        context_mode=context_mode,
    )


def _selection_workload_view(metadata) -> WorkloadView:
    try:
        return WorkloadView(metadata["workload_view"])
    except (KeyError, ValueError, TypeError) as error:
        raise ValueError("frozen Selection has invalid Workload View") from error


class SelectionAssemblyService:
    # Apply the fixed Selection Policy without materializing candidate IDs in Python.

    def __init__(
        self,
        work_dir: str | Path,
        config: SelectionConfigModel,
        *,
        required_units: int | None = None,
        allow_shortfall: bool = False,
        minimum_turns: int = 1,
        protocol: str = "openai-chat",
        protocol_capabilities=None,
        protocol_semantic_validator: Callable[[object], None] | None = None,
        seed: int = 2024,
        token_counter: object | None = None,
        media_limits: MediaLimits | None = None,
        context_mode: ContextMode,
        live_text_eligible: bool = False,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        effective = SelectionConfigModel.model_validate(config)
        self.plan = ResolvedSelectionPlan(SELECTION_POLICY_IDENTITY, effective.model_dump_json())
        self.required_units = required_units
        self.allow_shortfall = allow_shortfall
        self.minimum_turns = minimum_turns
        self.protocol = protocol
        self.protocol_capabilities = protocol_capabilities or {
            "input_kinds": ("chat",),
            "media": {"kinds": (), "placements": (), "mixed_kinds": False},
        }
        self.protocol_semantic_validator = protocol_semantic_validator
        self.seed = seed
        self.token_counter = token_counter
        self.media_limits = media_limits or MediaLimits()
        self.media_capabilities = self.protocol_capabilities.get("media")
        self.context_mode = ContextMode(context_mode)
        self.live_text_eligible = live_text_eligible

    def select(
        self,
        prepared: PreparedDataset,
        run_id: str,
    ) -> SelectionPoolRef:
        config = SelectionConfigModel.model_validate_json(self.plan.config_json)
        started = time.perf_counter()
        token_index = self._candidate_token_index(prepared, config)
        selection_id = hashlib.sha256(
            json.dumps(
                {
                    "algorithm": "selection-assembly-v2",
                    "prepared": prepared.snapshot_id,
                    "workload_view": prepared.workload_view.value,
                    "policy_identity": self.plan.policy_identity,
                    "config": json.loads(self.plan.config_json),
                    "required_units": self.required_units,
                    "allow_shortfall": self.allow_shortfall,
                    "minimum_turns": self.minimum_turns,
                    "candidate_token_index": (
                        None if token_index is None else token_index.identity
                    ),
                    "context_mode": self.context_mode.value,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()[:32]
        import duckdb

        connection = duckdb.connect()
        connection.execute("SET memory_limit='128MB'")
        connection.execute("SET threads=2")
        connection.execute("SET preserve_insertion_order=false")
        selection_path = self.work_dir / (
            f".selection-{selection_id}-{secrets.token_hex(8)}.parquet"
        )
        try:
            self._initialize(
                connection,
                prepared,
                self.minimum_turns,
                token_index=token_index,
            )
            eligible_count = self._eligible_count(connection, config)
            self._apply_policy(connection, config)
            selected_count, selected_hash = _selection_digest(self._iter_selected(connection))
            shortfall = self.required_units is not None and selected_count < self.required_units
            if shortfall and not self.allow_shortfall:
                raise ValueError(
                    "Selection allocation failed before workload materialization: "
                    f"required={self.required_units}, available={selected_count}, "
                    f"shortfall={self.required_units - selected_count}"
                )
            connection.execute(
                "COPY (SELECT ROW_NUMBER() OVER (ORDER BY selector_rank, unit_id) - 1 AS rank, "
                "unit_id FROM candidates ORDER BY selector_rank, unit_id) TO ? "
                "(FORMAT PARQUET, ROW_GROUP_SIZE 512)",
                (str(selection_path),),
            )
            manifest = SelectionManifest(
                selection_id=selection_id,
                config_json=config.model_dump_json(),
                selected_count=selected_count,
                selected_ids_hash=selected_hash,
                eligible_count=eligible_count,
                required_count=self.required_units,
                build_duration_s=max(time.perf_counter() - started, 1e-12),
                policy_identity=self.plan.policy_identity,
                policy_diagnostics=tuple(
                    [
                        {
                            "stage": "selection",
                            "reason": "eligible",
                            "eligible_count": eligible_count,
                        },
                        {
                            "stage": "selection",
                            "reason": "selected",
                            "selected_count": selected_count,
                        },
                    ]
                    + (
                        [
                            {
                                "stage": "allocation-pool",
                                "reason": "cycle-shortfall",
                                "before_count": self.required_units,
                                "after_count": selected_count,
                                "demand_envelope": self.required_units,
                                "actual_pool_size": selected_count,
                            }
                        ]
                        if shortfall
                        else []
                    )
                ),
                candidate_token_index_identity=(
                    None if token_index is None else token_index.identity
                ),
                candidate_token_index_count=(
                    None if token_index is None else token_index.candidate_count
                ),
                population_counts=_population_counts(prepared, eligible_count, selected_count),
            )
        except BaseException as error:
            connection.close()
            cleanup_errors = _release_artifact_locations(selection_path)
            if cleanup_errors:
                error.cleanup_failures = (*getattr(error, "cleanup_failures", ()), *cleanup_errors)
            raise
        else:
            connection.close()
        return SelectionPoolRef(
            snapshot_id=prepared.snapshot_id,
            selection_id=selection_id,
            manifest=manifest,
            rank_space=SelectionRankSpace(
                selected_count,
                selection_path,
            ),
        )

    def _candidate_token_index(
        self, prepared: PreparedDataset, config: SelectionConfigModel
    ) -> CandidateTokenIndexRef | None:
        if not config.requires_input_token_index:
            return None
        return CandidateTokenIndexStore.build_or_open(
            prepared.reference.location / "candidate-token-index",
            prepared=prepared.reference,
            construction=WorkloadConstruction(prepared.workload_view),
            tokenizer=self.token_counter,
        )

    def materialize(
        self,
        prepared: PreparedDataset,
        pool: SelectionPoolRef,
    ) -> SelectionRef:
        rank_path = (
            pool.rank_space.path if isinstance(pool.rank_space, SelectionRankSpace) else None
        )
        prepared_workload_path = self.work_dir / f"prepared-workload-{pool.selection_id}"
        owns_prepared_workload = not prepared_workload_path.exists()
        try:
            if pool.snapshot_id != prepared.snapshot_id:
                raise ValueError("Selection Pool does not belong to the Prepared Dataset")
            prepared_workload_path = self._materialize_selected_workload(
                prepared,
                pool.iter_ranked_candidates(),
                pool.selection_id,
                pool.manifest.selected_ids_hash,
                prepared.workload_view,
                pool.manifest,
            )
            metadata = PreparedWorkloadArtifact.read_metadata(prepared_workload_path)
            prepared_workload = PreparedWorkload(
                store_uri=str(prepared_workload_path),
                artifact_identity=str(metadata["artifact_identity"]),
                snapshot_id=prepared.snapshot_id,
                selection_id=pool.selection_id,
                workload_view=WorkloadView(metadata["workload_view"]),
                sequence_ids_hash=pool.manifest.selected_ids_hash,
                context_mode=ContextMode(metadata["context_mode"]),
            )
            selected = SelectionRef(
                snapshot_id=prepared.snapshot_id,
                selection_id=pool.selection_id,
                manifest=pool.manifest,
                prepared_workload=prepared_workload,
                rank_space=PreparedWorkloadRankSpace(
                    Path(prepared_workload.store_uri), pool.manifest.selected_count
                ),
            )
        except BaseException as error:
            cleanup_errors = _release_artifact_locations(
                *(
                    ((prepared_workload_path,) if owns_prepared_workload else ())
                    + ((rank_path,) if isinstance(rank_path, Path) else ())
                )
            )
            if cleanup_errors:
                error.cleanup_failures = (*getattr(error, "cleanup_failures", ()), *cleanup_errors)
            raise
        cleanup_errors = (
            _release_artifact_locations(rank_path) if isinstance(rank_path, Path) else ()
        )
        if cleanup_errors:
            raise cleanup_errors[0]
        return selected

    def publish(
        self,
        prepared: PreparedDataset,
        run_id: str,
        *,
        allocate: Callable[[SelectionPoolRef], object],
        build: Callable[[object, SelectionRef], object],
    ):
        """Select, allocate, and publish one Prepared Workload as one operation."""
        pool = self.select(prepared, run_id=run_id)
        published: SelectionPoolRef | SelectionRef = pool
        try:
            allocation = allocate(pool)
            selected = self.materialize(prepared, pool)
            published = selected
            return build(allocation, selected)
        except BaseException as error:
            _release_failed_selection(published, error)
            raise

    def _materialize_selected_workload(
        self,
        prepared: PreparedDataset,
        ranked_candidates,
        selection_id: str,
        sequence_ids_hash: str,
        workload_view: WorkloadView,
        selection_manifest: SelectionManifest,
    ) -> Path:
        reference = prepared.reference
        target = self.work_dir / f"prepared-workload-{selection_id}"
        media_target = target / "media"
        media_building = self.work_dir / f".prepared-media-{selection_id}"
        building_workload = self.work_dir / f".prepared-workload-{selection_id}"
        media_store = PreparedMediaStore(
            media_building,
            media_target,
            self.media_limits,
            source_root=Path(prepared.facts.source_uri).resolve().parent,
            capabilities=self.media_capabilities,
        )
        staging = PreparedWorkloadStaging(building_workload)
        try:
            construction = WorkloadConstruction(workload_view)
            for selection_rank, candidate_id in ranked_candidates:
                candidate = PreparedDatasetStore.open_candidate(
                    reference, construction, candidate_id
                )
                records = {}
                records_bytes = 0
                for ordinal, record in enumerate(PreparedDatasetStore.open_candidate_records(
                    reference, construction, candidate_id
                )):
                    validate_protocol_record(
                        record,
                        self.protocol,
                        self.protocol_capabilities,
                        sequence_id=candidate.candidate_id,
                        turn_ordinal=record.turn_ordinal if record.turn_ordinal is not None else ordinal,
                        semantic_validator=self.protocol_semantic_validator,
                    )
                    if self.token_counter is not None and record.prepared_input_token_count is None:
                        record = replace(
                            record,
                            prepared_input_token_count=self.token_counter.count(
                                extract_canonical_text(record)
                            ),
                        )
                    records_bytes += len(
                        json.dumps(record_to_obj(record), separators=(",", ":")).encode()
                    )
                    if records_bytes > 64 * 1024 * 1024:
                        raise MemoryError(
                            f"candidate {candidate_id!r} exceeds the 64 MiB materialization bound"
                        )
                    records[record.source_request_id] = record
                if len(records) != candidate.turn_count:
                    raise ValueError(
                        f"candidate {candidate_id!r} does not contain its complete "
                        f"Execution Sequence: expected={candidate.turn_count}, "
                        f"actual={len(records)}"
                    )
                workload = construction.materialize((candidate,), records)
                unit = self._localize_selected_media(media_store, workload.units[0])
                unit = prepare_context_unit(
                    unit,
                    context_mode=self.context_mode,
                    live_text_eligible=self.live_text_eligible,
                    recorded_answers={
                        record.source_request_id: record.historical_response
                        for record in records.values()
                    },
                )
                staging.add_unit(selection_rank, unit, records)
            result = staging.publish(
                target,
                snapshot_id=prepared.snapshot_id,
                selection_id=selection_id,
                construction_identity=construction.identity,
                workload_view=construction.workload_view.value,
                context_mode=self.context_mode,
                sequence_ids_hash=sequence_ids_hash,
                selection_metadata={
                    "policy_identity": selection_manifest.policy_identity,
                    "config": json.loads(selection_manifest.config_json),
                    "eligible_count": selection_manifest.eligible_count,
                    "selected_count": staging.unit_count,
                    "selected_ids_hash": sequence_ids_hash,
                    "required_count": selection_manifest.required_count,
                    "warmup_count": selection_manifest.warmup_count,
                    "measured_count": selection_manifest.measured_count,
                    "policy_diagnostics": [
                        dict(item) for item in selection_manifest.policy_diagnostics
                    ],
                },
                media_facts=media_store.facts(),
                protocol=self.protocol,
                media_building=media_building,
            )
        except BaseException:
            media_store.discard()
            raise
        finally:
            staging.close()
        return result

    @staticmethod
    def _localize_selected_media(media_store: PreparedMediaStore, unit):
        if not isinstance(unit, ExecutionSequence):
            raise TypeError(f"unsupported Prepared Workload unit: {type(unit)!r}")
        return replace(
            unit,
            turns=tuple(
                replace(
                    turn,
                    request=media_store.localize_request(
                        turn.request, turn.request.source_request_id
                    ),
                )
                for turn in unit.turns
            ),
        )

    @staticmethod
    def _initialize(
        connection,
        prepared: PreparedDataset,
        minimum_turns: int,
        *,
        token_index: CandidateTokenIndexRef | None = None,
    ) -> None:
        reference = prepared.reference
        root = reference.location
        connection.execute(
            """
            CREATE TEMP TABLE candidates (
              unit_id TEXT PRIMARY KEY,
              selector_rank BIGINT NOT NULL,
              sample_key BIGINT
            );
            CREATE TEMP TABLE candidate_facts (
              unit_id TEXT PRIMARY KEY,
              source_rank BIGINT NOT NULL,
              group_key TEXT NOT NULL,
              user_key TEXT,
              historical_start_ns BIGINT,
              input_tokens BIGINT,
              output_tokens BIGINT,
              turn_count BIGINT NOT NULL
            );
            CREATE TEMP MACRO selection_hash(seed, unit_id, domain) AS (
              hash(domain, seed, unit_id) & 9223372036854775807
            );
            """
        )
        canonical = str(root / PreparedDatasetStore.CANONICAL_NAME)
        construction = WorkloadConstruction(prepared.workload_view)
        if construction.workload_view is WorkloadView.REQUEST:
            if token_index is None:
                connection.execute(
                    """
                    INSERT INTO candidate_facts
                    SELECT request_projection_id, source_order, request_projection_id,
                           user_key, epoch_ns(source_created_at),
                           historical_prompt_tokens, historical_completion_tokens, 1
                    FROM read_parquet(?)
                    WHERE request_projection_id IS NOT NULL
                    """,
                    (canonical,),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO candidate_facts
                    SELECT source.request_projection_id, source.source_order,
                           source.request_projection_id, source.user_key,
                           epoch_ns(source.source_created_at), facts.input_tokens,
                           source.historical_completion_tokens, 1
                    FROM read_parquet(?) source
                    JOIN read_parquet(?) facts
                      ON facts.candidate_id = source.request_projection_id
                    WHERE source.request_projection_id IS NOT NULL
                    """,
                    (canonical, str(token_index.facts_path)),
                )
        else:
            connection.execute(
                """
                INSERT INTO candidate_facts
                SELECT session_key,
                       MIN(source_order),
                       session_key,
                       MIN(user_key),
                       epoch_ns(MIN(source_created_at)),
                       SUM(historical_prompt_tokens),
                       SUM(historical_completion_tokens),
                       COUNT(*)
                FROM read_parquet(?)
                WHERE session_key IS NOT NULL
                GROUP BY session_key
                """,
                (canonical,),
            )
        connection.execute(
            "INSERT INTO candidates(unit_id, selector_rank) "
            "SELECT unit_id, source_rank FROM candidate_facts"
        )
        if minimum_turns > 1:
            connection.execute(
                "DELETE FROM candidates WHERE unit_id IN "
                "(SELECT unit_id FROM candidate_facts WHERE turn_count < ?)",
                (minimum_turns,),
            )

    def _apply_policy(self, connection, config: SelectionConfigModel) -> None:
        """Filter, prioritize, quota, and truncate in the fixed policy order."""

        created_count, candidate_count = connection.execute(
            "SELECT COUNT(historical_start_ns), COUNT(*) FROM candidate_facts"
        ).fetchone()
        if created_count not in {0, candidate_count}:
            raise ValueError(
                "Selection candidates must either all have created timestamps or none have them"
            )
        if config.user_quota is not None:
            missing_users = connection.execute(
                "SELECT COUNT(*) FROM candidate_facts WHERE user_key IS NULL"
            ).fetchone()[0]
            if missing_users:
                raise ValueError("selection.user_quota requires a User Key on every candidate")
        clauses: list[str] = []
        params: list[object] = []
        if config.minimum_input_tokens is not None:
            clauses.append("input_tokens >= ?")
            params.append(config.minimum_input_tokens)
        if config.maximum_input_tokens is not None:
            clauses.append("input_tokens <= ?")
            params.append(config.maximum_input_tokens)
        where = " AND ".join(clauses) or "TRUE"
        order = _CREATED_ORDER if created_count == candidate_count else _SOURCE_ORDER
        connection.execute("ALTER TABLE candidates RENAME TO policy_input")
        connection.execute(
            "CREATE TEMP TABLE candidates ("
            "unit_id TEXT PRIMARY KEY, selector_rank BIGINT NOT NULL, sample_key BIGINT"
            ")"
        )
        limit_clause = ""
        limit_params: tuple[object, ...] = ()
        if self.required_units is not None:
            limit_clause = " LIMIT ?"
            limit_params = (self.required_units,)
        if config.user_quota is None:
            connection.execute(
                "INSERT INTO candidates(unit_id, selector_rank) "
                "SELECT facts.unit_id, ROW_NUMBER() OVER (ORDER BY "
                f"{order}) - 1 FROM candidate_facts facts "
                "JOIN policy_input input USING (unit_id) "
                f"WHERE {where} ORDER BY {order}{limit_clause}",
                (*params, *limit_params),
            )
        else:
            connection.execute(
                "INSERT INTO candidates(unit_id, selector_rank) "
                "SELECT unit_id, priority_rank - 1 FROM ("
                f"SELECT facts.unit_id, ROW_NUMBER() OVER (ORDER BY {order}) AS priority_rank, "
                f"ROW_NUMBER() OVER (PARTITION BY facts.user_key ORDER BY {order}) AS user_rank "
                "FROM candidate_facts facts JOIN policy_input input USING (unit_id) "
                f"WHERE {where}) WHERE user_rank <= ? ORDER BY priority_rank{limit_clause}",
                (*params, config.user_quota, *limit_params),
            )
        connection.execute("DROP TABLE policy_input")

    @staticmethod
    def _eligible_count(connection, config: SelectionConfigModel) -> int:
        clauses: list[str] = []
        params: list[object] = []
        if config.minimum_input_tokens is not None:
            clauses.append("facts.input_tokens >= ?")
            params.append(config.minimum_input_tokens)
        if config.maximum_input_tokens is not None:
            clauses.append("facts.input_tokens <= ?")
            params.append(config.maximum_input_tokens)
        where = " AND ".join(clauses) or "TRUE"
        return int(
            connection.execute(
                "SELECT COUNT(*) FROM candidates candidates "
                "JOIN candidate_facts facts USING (unit_id) WHERE " + where,
                params,
            ).fetchone()[0]
        )

    @staticmethod
    def _iter_selected(connection) -> Iterator[tuple[int, str]]:
        reader = connection.execute(
            "SELECT ROW_NUMBER() OVER (ORDER BY selector_rank, unit_id) - 1, unit_id "
            "FROM candidates ORDER BY selector_rank, unit_id"
        ).to_arrow_reader(512)
        for batch in reader:
            for rank, candidate_id in zip(
                batch.column(0), batch.column(1), strict=True
            ):
                yield int(rank.as_py()), str(candidate_id.as_py())

    def _selected_items(
        self,
        prepared: PreparedDataset,
        config: SelectionConfigModel,
        token_index: CandidateTokenIndexRef | None,
    ) -> Iterator[tuple[int, str]]:
        import duckdb

        with duckdb.connect() as connection:
            connection.execute("SET memory_limit='128MB'")
            connection.execute("SET threads=2")
            connection.execute("SET preserve_insertion_order=false")
            self._initialize(
                connection, prepared, self.minimum_turns, token_index=token_index
            )
            self._apply_policy(connection, config)
            yield from self._iter_selected(connection)


def _population_counts(
    prepared: PreparedDataset, eligible_count: int, selected_count: int
) -> dict[str, int]:
    counts = PreparedDatasetStore.open_ledger(prepared.reference).counts
    return {
        "source_rows": int(counts.get("source_rows", 0)),
        "accepted_canonical_records": int(counts.get("accepted_canonical_records", 0)),
        "rejected_records": int(counts.get("rejected_records", 0)),
        "request_projection_candidates": int(counts.get("request_projection_candidates", 0)),
        "source_session_population": int(counts.get("source_session_population", 0)),
        "executable_session_population": int(counts.get("executable_session_population", 0)),
        "eligible_sequences": eligible_count,
        "selected_sequences": selected_count,
    }


def _release_failed_selection(
    selection: SelectionPoolRef | SelectionRef, error: BaseException
) -> None:
    cleanup_errors = release_prepared_workloads(selection)
    if cleanup_errors:
        error.cleanup_failures = (
            *getattr(error, "cleanup_failures", ()), *cleanup_errors
        )


def release_prepared_workloads(
    *selections: SelectionPoolRef | SelectionRef,
) -> tuple[BaseException, ...]:
    return _release_artifact_locations(
        *(
            Path(location)
            for selection in selections
            for location in (
                *(
                    (selection.rank_space.path,)
                    if isinstance(selection.rank_space, SelectionRankSpace)
                    else ()
                ),
                *(
                    (selection.prepared_workload.store_uri,)
                    if isinstance(selection, SelectionRef)
                    else ()
                ),
            )
        )
    )


def _release_artifact_locations(*locations: Path) -> tuple[BaseException, ...]:
    errors = []
    for location in locations:
        try:
            if location.is_dir():
                shutil.rmtree(location)
            else:
                location.unlink()
        except FileNotFoundError:
            pass
        except BaseException as error:
            errors.append(error)
    return tuple(errors)
