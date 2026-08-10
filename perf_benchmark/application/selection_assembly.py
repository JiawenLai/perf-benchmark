# Disk-backed Selection Policy assembly.

from __future__ import annotations

import json
import hashlib
import logging
import shutil
import time
from dataclasses import dataclass, replace
from pathlib import Path

from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.core.models import (
    ConversationTraceRef,
    IndependentRequest,
    PreparedDataset,
    PreparedWorkload,
    SelectionManifest,
    SelectionPoolRef,
    SelectionRef,
)
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.datasets.pipeline.selection_artifacts import (
    selection_artifact_name,
    selection_digest,
    selection_manifest_dict,
)
from perf_benchmark.datasets.pipeline.media import MediaLimits, PreparedMediaStore
from perf_benchmark.datasets.pipeline.prepared_workload import (
    PreparedWorkloadArtifact,
    PreparedWorkloadStaging,
)
from perf_benchmark.datasets.pipeline.selection_artifact import SelectionArtifact
from perf_benchmark.datasets.preparation import PreparedDatasetStore, record_to_obj
from perf_benchmark.datasets.preparation.generation import extract_canonical_text
from perf_benchmark.datasets.preparation.token_index import (
    CandidateTokenIndexRef,
    CandidateTokenIndexStore,
)
from perf_benchmark.application.canonical_protocol import validate_protocol_capabilities


logger = logging.getLogger(__name__)
SELECTION_CATEGORY = "selection"
_CREATED_ORDER = "historical_start_ns, unit_id"
_SOURCE_ORDER = "source_rank, unit_id"


@dataclass(frozen=True, slots=True)
class ResolvedSelectionPlan:
    bindings: tuple[PluginBinding, ...]
    config_json: str


def configured_selection_bindings(
    config: SelectionConfigModel,
) -> tuple[PluginBinding, ...]:
    """Freeze one Selection Policy binding at composition time."""

    return (
        PluginBinding(
            SELECTION_CATEGORY,
            "selection-policy",
            "selection-policy-v1",
            config=config.model_dump(mode="json"),
            capabilities={
                "policy": (
                    "input-token-bounds",
                    "default-order",
                    "per-user-quota",
                    "demand-truncation",
                )
            },
        ),
    )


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
) -> "SelectionAssemblyService":
    """Compose a Selection service before the bindings become runtime authority."""

    return SelectionAssemblyService(
        work_dir,
        configured_selection_bindings(config),
        required_units=required_units,
        minimum_turns=minimum_turns,
        seed=seed,
        token_counter=token_counter,
        media_limits=media_limits,
        protocol_capabilities=protocol_capabilities,
    )


class SelectionAssemblyService:
    # Apply the fixed Selection Policy without materializing candidate IDs in Python.

    def __init__(
        self,
        work_dir: str | Path,
        bindings: tuple[PluginBinding, ...],
        *,
        required_units: int | None = None,
        allow_shortfall: bool = False,
        minimum_turns: int = 1,
        protocol: str = "openai-chat",
        protocol_capabilities=None,
        seed: int = 2024,
        token_counter: object | None = None,
        media_limits: MediaLimits | None = None,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        if len(bindings) != 1 or bindings[0].category != SELECTION_CATEGORY:
            raise ValueError("frozen Selection requires one Selection Policy binding")
        effective = SelectionConfigModel.model_validate(dict(bindings[0].config))
        self.plan = ResolvedSelectionPlan(bindings, effective.model_dump_json())
        self.required_units = required_units
        self.allow_shortfall = allow_shortfall
        self.minimum_turns = minimum_turns
        self.protocol = protocol
        self.protocol_capabilities = protocol_capabilities or {
            "input_kinds": ("chat",),
            "media": {"kinds": (), "placements": (), "mixed_kinds": False},
        }
        self.seed = seed
        self.token_counter = token_counter
        self.media_limits = media_limits or MediaLimits()
        self.media_capabilities = self.protocol_capabilities.get("media")

    def select(
        self,
        prepared: PreparedDataset,
        run_id: str,
    ) -> SelectionPoolRef:
        config = SelectionConfigModel.model_validate_json(self.plan.config_json)
        policy_binding = self.plan.bindings[0]
        started = time.perf_counter()
        token_index = self._candidate_token_index(prepared, config)
        selection_id = hashlib.sha256(
            json.dumps(
                {
                    "algorithm": "selection-assembly-v2",
                    "prepared": prepared.snapshot_id,
                    "bindings": tuple(item.as_dict() for item in self.plan.bindings),
                    "config": json.loads(self.plan.config_json),
                    "required_units": self.required_units,
                    "allow_shortfall": self.allow_shortfall,
                    "minimum_turns": self.minimum_turns,
                    "candidate_token_index": (
                        None if token_index is None else token_index.identity
                    ),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()[:32]
        artifact_path = self.work_dir / f"selection-{selection_artifact_name(run_id)}"
        path = self.work_dir / f".selection-{selection_artifact_name(run_id)}.duckdb"
        path.unlink(missing_ok=True)
        import duckdb

        connection = duckdb.connect(str(path))
        connection.execute("SET memory_limit='128MB'")
        connection.execute("SET threads=2")
        connection.execute("SET preserve_insertion_order=false")
        try:
            self._initialize(
                connection,
                prepared,
                self.minimum_turns,
                token_index=token_index,
            )
            self._apply_policy(connection, config)
            self._materialize_candidate_order(connection, selection_id)
            selected_count, selected_hash = selection_digest(connection, selection_id)
            shortfall = (
                prepared.reference is not None
                and self.required_units is not None
                and selected_count < self.required_units
            )
            if shortfall and not self.allow_shortfall:
                raise ValueError(
                    "Selection allocation failed before workload materialization: "
                    f"required={self.required_units}, available={selected_count}, "
                    f"shortfall={self.required_units - selected_count}"
                )
            manifest = SelectionManifest(
                selection_id=selection_id,
                selector_name="selection-policy",
                orderer_name="default",
                config_json=config.model_dump_json(),
                seed=None,
                selected_count=selected_count,
                selected_ids_hash=selected_hash,
                database_bytes=path.stat().st_size,
                build_duration_s=max(time.perf_counter() - started, 1e-12),
                selector_version="selection-policy-v1",
                orderer_version="selection-policy-v1",
                plugin_bindings=(policy_binding.as_dict(),),
                selector_diagnostics=(
                    {
                        "plugin": "allocation-pool",
                        "reason": "cycle-shortfall",
                        "before_count": self.required_units,
                        "after_count": selected_count,
                        "demand_envelope": self.required_units,
                        "actual_pool_size": selected_count,
                    },
                )
                if shortfall
                else (),
            )
            connection.execute(
                "INSERT INTO selections(selection_id, snapshot_id, manifest_json) VALUES (?, ?, ?)",
                (
                    selection_id,
                    prepared.snapshot_id,
                    json.dumps(
                        selection_manifest_dict(manifest),
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                ),
            )
            connection.commit()
            SelectionArtifact.publish(
                connection,
                selection_id,
                artifact_path,
                {
                    "selection_id": selection_id,
                    "snapshot_id": prepared.snapshot_id,
                    "manifest": selection_manifest_dict(manifest),
                },
            )
        except BaseException:
            connection.close()
            path.unlink(missing_ok=True)
            raise
        else:
            connection.close()
            path.unlink(missing_ok=True)
        return SelectionPoolRef(
            snapshot_id=prepared.snapshot_id,
            selection_id=selection_id,
            selection_store_uri=str(artifact_path),
            manifest=manifest,
            selection_artifact_identity=SelectionArtifact.identity(artifact_path),
        )

    def _candidate_token_index(
        self, prepared: PreparedDataset, config: SelectionConfigModel
    ) -> CandidateTokenIndexRef | None:
        if not config.requires_input_token_index:
            return None
        if prepared.reference is None:
            raise ValueError("Candidate Token Index requires a Prepared Dataset reference")
        index_cache_key = hashlib.sha256(prepared.snapshot_id.encode()).hexdigest()[:32]
        return CandidateTokenIndexStore.build_or_open(
            self.work_dir / f"candidate-token-index-{index_cache_key}.sqlite3",
            prepared=prepared.reference,
            tokenizer=self.token_counter,
        )

    def materialize(
        self,
        prepared: PreparedDataset,
        pool: SelectionPoolRef,
    ) -> SelectionRef:
        if pool.snapshot_id != prepared.snapshot_id:
            raise ValueError("Selection Pool does not belong to the Prepared Dataset")
        artifact_path = Path(pool.selection_store_uri)
        selection_artifact_identity = SelectionArtifact.identity(artifact_path)
        if selection_artifact_identity != pool.selection_artifact_identity:
            raise ValueError("Selection Pool artifact identity does not match selection")
        prepared_workload_path = self.work_dir / f"prepared-workload-{artifact_path.name}"
        try:
            prepared_workload_path = self._materialize_selected_workload(
                prepared,
                artifact_path,
                pool.selection_id,
                selection_artifact_identity,
            )
            metadata = PreparedWorkloadArtifact.validate(prepared_workload_path)
            prepared_workload = PreparedWorkload(
                store_uri=str(prepared_workload_path),
                artifact_identity=str(metadata["artifact_identity"]),
                snapshot_id=prepared.snapshot_id,
                selection_id=pool.selection_id,
                selection_artifact_identity=selection_artifact_identity,
            )
            return SelectionRef(
                snapshot_id=prepared.snapshot_id,
                selection_id=pool.selection_id,
                selection_store_uri=str(artifact_path),
                manifest=pool.manifest,
                selection_artifact_identity=selection_artifact_identity,
                prepared_workload=prepared_workload,
            )
        except BaseException as error:
            cleanup_errors = _release_artifact_locations(
                artifact_path, prepared_workload_path
            )
            if cleanup_errors:
                error.cleanup_failures = (
                    *getattr(error, "cleanup_failures", ()), *cleanup_errors
                )
            raise

    def _materialize_selected_workload(
        self,
        prepared: PreparedDataset,
        selection_path: Path,
        selection_id: str,
        selection_artifact_identity: str,
    ) -> Path:
        reference = prepared.reference
        if reference is None:
            raise ValueError("Selection requires a canonical Parquet Prepared Dataset")
        target = self.work_dir / f"prepared-workload-{selection_path.name}"
        media_target = target / "media"
        media_building = self.work_dir / f".prepared-media-{selection_path.name}"
        building_database = self.work_dir / f".prepared-workload-{selection_path.name}.sqlite3"
        media_store = PreparedMediaStore(
            media_building,
            media_target,
            self.media_limits,
            source_root=Path(prepared.manifest.source_uri).resolve().parent,
            capabilities=self.media_capabilities,
        )
        staging = PreparedWorkloadStaging(building_database)
        try:
            construction = PreparedDatasetStore.open_construction(reference)
            for source_rank, candidate_id in SelectionArtifact.iter_items(
                selection_path, selection_id
            ):
                candidate = PreparedDatasetStore.open_candidate(reference, candidate_id)
                validate_protocol_capabilities(
                    candidate.input_kind, self.protocol, self.protocol_capabilities
                )
                records = {}
                records_bytes = 0
                for record in PreparedDatasetStore.open_candidate_records(
                    reference, candidate_id
                ):
                    if (
                        self.token_counter is not None
                        and record.prepared_input_token_count is None
                    ):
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
                workload = construction.materialize((candidate,), records)
                unit = self._localize_selected_media(media_store, workload.units[0])
                staging.add_unit(source_rank, unit, records)
            result = staging.publish(
                target,
                snapshot_id=prepared.snapshot_id,
                selection_id=selection_id,
                selection_artifact_identity=selection_artifact_identity,
                construction_identity=construction.identity,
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
        if isinstance(unit, IndependentRequest):
            return replace(
                unit,
                request=media_store.localize_request(unit.request, unit.request.source_request_id),
            )
        if isinstance(unit, ConversationTraceRef):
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
        raise TypeError(f"unsupported Prepared Workload unit: {type(unit)!r}")

    @staticmethod
    def _initialize(
        connection,
        prepared: PreparedDataset,
        minimum_turns: int,
        *,
        token_index: CandidateTokenIndexRef | None = None,
    ) -> None:
        if prepared.reference is None:
            raise ValueError(
                "Selection requires the canonical Parquet Prepared Dataset contract"
            )
        reference = prepared.reference
        root = reference.location
        connection.execute(
            """
            CREATE TABLE selections (
              selection_id TEXT PRIMARY KEY,
              snapshot_id TEXT NOT NULL,
              manifest_json TEXT,
              created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE selection_items (
              selection_id TEXT NOT NULL,
              rank BIGINT NOT NULL,
              unit_id TEXT NOT NULL,
              sample_key BIGINT,
              PRIMARY KEY(selection_id, rank),
              UNIQUE(selection_id, unit_id)
            );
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
        connection.execute(
            """
            INSERT INTO candidate_facts
            SELECT candidates.candidate_id,
                   candidates.source_order,
                   candidates.candidate_id,
                   candidates.user_key,
                   epoch_ns(candidates.historical_start),
                   SUM(records.historical_prompt_tokens),
                   SUM(records.historical_completion_tokens),
                   candidates.turn_count
            FROM read_parquet(?) AS candidates
            LEFT JOIN read_parquet(?) AS members USING (candidate_id)
            LEFT JOIN read_parquet(?) AS records USING (source_request_id)
            GROUP BY candidates.candidate_id,
                     candidates.source_order,
                     candidates.user_key,
                     candidates.historical_start,
                     candidates.turn_count
            """,
            (
                str(root / PreparedDatasetStore.CANDIDATES_NAME),
                str(root / PreparedDatasetStore.MEMBERSHIP_NAME),
                str(root / PreparedDatasetStore.CANONICAL_NAME),
            ),
        )
        if token_index is not None:
            connection.executemany(
                "UPDATE candidate_facts SET input_tokens = ? WHERE unit_id = ?",
                (
                    (fact.input_tokens, fact.candidate_id)
                    for fact in token_index.iter_facts()
                ),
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
                raise ValueError(
                    "selection.user_quota requires a User Key on every candidate"
                )
        clauses: list[str] = []
        params: list[object] = []
        if config.minimum_input_tokens is not None:
            clauses.append("input_tokens >= ?")
            params.append(config.minimum_input_tokens)
        if config.maximum_input_tokens is not None:
            clauses.append("input_tokens <= ?")
            params.append(config.maximum_input_tokens)
        where = " AND ".join(clauses) or "TRUE"
        order = (
            _CREATED_ORDER
            if created_count == candidate_count
            else _SOURCE_ORDER
        )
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
    def _materialize_candidate_order(connection, selection_id: str) -> None:
        connection.execute(
            """
            INSERT INTO selection_items(selection_id, rank, unit_id, sample_key)
            SELECT ?, ROW_NUMBER() OVER (ORDER BY selector_rank, unit_id) - 1,
                   unit_id, sample_key
            FROM candidates
            ORDER BY selector_rank, unit_id
            """,
            (selection_id,),
        )


def release_selection_artifacts(
    *selections: SelectionPoolRef | SelectionRef,
) -> tuple[BaseException, ...]:
    return _release_artifact_locations(
        *(
            Path(location)
            for selection in selections
            for location in (
                selection.selection_store_uri,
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
            shutil.rmtree(location)
        except FileNotFoundError:
            pass
        except BaseException as error:
            errors.append(error)
    return tuple(errors)
