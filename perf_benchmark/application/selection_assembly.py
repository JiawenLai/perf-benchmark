# Disk-backed Selection Policy assembly.

from __future__ import annotations

import json
import hashlib
import logging
import sqlite3
import time
from dataclasses import dataclass, replace
from pathlib import Path

from perf_benchmark.config.models import AllSelectorPluginConfig, SelectionConfigModel
from perf_benchmark.core.models import (
    ConversationTraceRef,
    IndependentRequest,
    PreparedDataset,
    SelectionManifest,
    SelectionRef,
)
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.datasets.pipeline.selection_artifacts import (
    selection_artifact_name,
    selection_digest,
    selection_manifest_dict,
    stable_selection_hash,
)
from perf_benchmark.datasets.pipeline.selection_plugins import ORDERERS, SELECTORS
from perf_benchmark.datasets.pipeline import store as workload_store
from perf_benchmark.datasets.pipeline.serde import request_to_json
from perf_benchmark.datasets.pipeline.media import MediaLimits, PreparedMediaStore
from perf_benchmark.datasets.pipeline.prepared_workload import PreparedWorkloadArtifact
from perf_benchmark.datasets.preparation import PreparedDatasetStore, record_to_obj
from perf_benchmark.application.canonical_protocol import validate_protocol_capabilities


logger = logging.getLogger(__name__)
SELECTOR_CATEGORY = "selector"
ORDERER_CATEGORY = "orderer"
SELECTION_CATEGORY = "selection"


def _apply_global_seed(config: SelectionConfigModel, seed: int) -> SelectionConfigModel:
    selectors = tuple(
        item.model_copy(update={"seed": seed}) if hasattr(item, "seed") else item
        for item in config.selectors
    )
    orderer = config.orderer
    if hasattr(orderer, "seed"):
        orderer = orderer.model_copy(update={"seed": seed})
    elif hasattr(orderer, "keys"):
        keys = tuple(
            item.model_copy(update={"seed": seed}) if hasattr(item, "seed") else item
            for item in orderer.keys
        )
        orderer = orderer.model_copy(update={"keys": keys})
    return config.model_copy(update={"selectors": selectors, "orderer": orderer})


@dataclass(frozen=True, slots=True)
class ResolvedSelectionPlan:
    bindings: tuple[PluginBinding, ...]
    config_json: str


def configured_selection_bindings(
    config: SelectionConfigModel,
    *,
    seed: int = 2024,
) -> tuple[PluginBinding, ...]:
    """Freeze one Selection Policy binding at composition time."""

    config = _apply_global_seed(config, seed)
    selectors = config.selectors or (AllSelectorPluginConfig(),)
    selector_specs = tuple(SELECTORS.resolve(item.kind) for item in selectors)
    orderer_spec = ORDERERS.resolve(config.orderer.kind)
    components = (
        orderer_spec.binding(config=config.orderer.model_dump(mode="json", exclude={"kind"})),
        *(
            spec.binding(config=selector.model_dump(mode="json", exclude={"kind"}))
            for selector, spec in zip(selectors, selector_specs)
        ),
    )
    return (
        PluginBinding(
            SELECTION_CATEGORY,
            "selection-policy",
            "selection-policy-v1",
            config=config.model_dump(mode="json"),
            capabilities={"components": tuple(item.as_dict() for item in components)},
            factory=(orderer_spec, selector_specs),
        ),
    )


def configured_selection_assembly(
    work_dir: str | Path,
    config: SelectionConfigModel,
    *,
    required_units: int | None = None,
    minimum_turns: int = 1,
    seed: int = 2024,
) -> "SelectionAssemblyService":
    """Compose a Selection service before the bindings become runtime authority."""

    if required_units is None and isinstance(config.measured_count, int):
        required_units = config.measured_count
    return SelectionAssemblyService(
        work_dir,
        configured_selection_bindings(config, seed=seed),
        required_units=required_units,
        minimum_turns=minimum_turns,
    )


class SelectionAssemblyService:
    # Apply ordered Selector Plugins without materializing candidate IDs in Python.

    def __init__(
        self,
        work_dir: str | Path,
        bindings: tuple[PluginBinding, ...],
        *,
        required_units: int | None = None,
        minimum_turns: int = 1,
        protocol: str = "openai-chat",
        protocol_capabilities=None,
        seed: int = 2024,
    ) -> None:
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        if len(bindings) != 1 or bindings[0].category != SELECTION_CATEGORY:
            raise ValueError("frozen Selection requires one Selection Policy binding")
        effective = SelectionConfigModel.model_validate(dict(bindings[0].config))
        orderer_spec, selector_specs = bindings[0].factory
        SELECTORS.freeze()
        ORDERERS.freeze()
        self.plan = ResolvedSelectionPlan(bindings, effective.model_dump_json())
        self.orderer_spec, self.selector_specs = orderer_spec, tuple(selector_specs)
        self.required_units = required_units
        self.minimum_turns = minimum_turns
        self.protocol = protocol
        self.protocol_capabilities = protocol_capabilities or {"input_kinds": ("chat",)}
        self.seed = seed

    def apply(
        self,
        prepared: PreparedDataset,
        run_id: str,
    ) -> SelectionRef:
        config = SelectionConfigModel.model_validate_json(self.plan.config_json)
        config = _apply_global_seed(config, self.seed)
        selectors = config.selectors
        policy_binding = self.plan.bindings[0]
        started = time.perf_counter()
        selection_id = hashlib.sha256(
            json.dumps(
                {
                    "algorithm": "selection-assembly-v2",
                    "prepared": prepared.snapshot_id,
                    "bindings": tuple(item.as_dict() for item in self.plan.bindings),
                    "config": json.loads(self.plan.config_json),
                    "required_units": self.required_units,
                    "minimum_turns": self.minimum_turns,
                    "seed": self.seed,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()[:32]
        path = self.work_dir / f"selection-{selection_artifact_name(run_id)}.db"
        path.unlink(missing_ok=True)
        connection = sqlite3.connect(path)
        try:
            self._initialize(connection, prepared, self.minimum_turns)
            self._apply_orderer_to_candidates(
                connection, selection_id, self.orderer_spec.factory, config.orderer
            )
            diagnostics = []
            for order, (selector, spec) in enumerate(zip(selectors, self.selector_specs)):
                before_count, after_count = self._apply_selector(
                    connection, selector, spec.factory
                )
                diagnostics.append(
                    {
                        "plugin": spec.name,
                        "version": spec.version,
                        "order": order,
                        "config": selector.model_dump(mode="json", exclude={"kind"}),
                        "before_count": before_count,
                        "after_count": after_count,
                    }
                )
                if self.required_units is not None and after_count < self.required_units:
                    logger.warning(
                        "selection.selectors[%s] kind=%s required_units=%s after_count=%s; "
                        "continuing the Selector chain for complete diagnostics",
                        order,
                        spec.name,
                        self.required_units,
                        after_count,
                    )
            self._materialize_candidate_order(connection, selection_id)
            self._validate_orderer_set(connection, selection_id)
            selected_count, selected_hash = selection_digest(connection, selection_id)
            if (
                prepared.reference is not None
                and self.required_units is not None
                and selected_count < self.required_units
            ):
                raise ValueError(
                    "Selection allocation failed before workload materialization: "
                    f"required={self.required_units}, available={selected_count}, "
                    f"shortfall={self.required_units - selected_count}"
                )
            manifest = SelectionManifest(
                selection_id=selection_id,
                selector_name=",".join(item.kind for item in selectors),
                orderer_name=config.orderer.kind,
                config_json=config.model_dump_json(),
                seed=self.seed,
                selected_count=selected_count,
                selected_ids_hash=selected_hash,
                database_bytes=path.stat().st_size,
                build_duration_s=max(time.perf_counter() - started, 1e-12),
                selector_version=",".join(item.version for item in self.selector_specs),
                orderer_version=self.orderer_spec.version,
                plugin_bindings=(policy_binding.as_dict(),),
                selector_diagnostics=tuple(diagnostics),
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
        except BaseException:
            connection.close()
            path.unlink(missing_ok=True)
            raise
        else:
            connection.close()
        prepared_workload_path = self._materialize_selected_workload(
            prepared,
            path,
            selection_id,
        )
        return SelectionRef(
            snapshot_id=prepared.snapshot_id,
            selection_id=selection_id,
            prepared_store_uri=str(prepared_workload_path),
            selection_store_uri=str(path),
            manifest=manifest,
        )

    def _materialize_selected_workload(
        self,
        prepared: PreparedDataset,
        selection_path: Path,
        selection_id: str,
    ) -> Path:
        reference = prepared.reference
        if reference is None:
            return self._copy_selected_prepared_workload(
                prepared,
                selection_path,
                selection_id,
            )
        target = self.work_dir / f"prepared-workload-{selection_path.stem}"
        media_target = target / "media"
        media_building = self.work_dir / f".prepared-media-{selection_path.stem}"
        building_database = self.work_dir / f".prepared-workload-{selection_path.stem}.sqlite3"
        if target.exists():
            import shutil

            shutil.rmtree(target)
        media_store = PreparedMediaStore(
            media_building,
            media_target,
            MediaLimits(),
            source_root=Path(prepared.manifest.source_uri).resolve().parent,
        )
        building_database.unlink(missing_ok=True)
        connection = workload_store.connect(building_database)
        try:
            workload_store.initialize_prepared(connection, memory_budget_mb=512)
            connection.execute(
                "CREATE TABLE selection_items ("
                "selection_id TEXT NOT NULL, rank INTEGER NOT NULL, unit_id TEXT NOT NULL, "
                "PRIMARY KEY(selection_id, rank), UNIQUE(selection_id, unit_id))"
            )
            construction = PreparedDatasetStore.open_construction(reference)
            with sqlite3.connect(selection_path) as selected:
                candidate_ids = selected.execute(
                    "SELECT unit_id FROM selection_items WHERE selection_id = ? ORDER BY rank",
                    (selection_id,),
                )
                for source_rank, (candidate_id,) in enumerate(candidate_ids):
                    connection.execute(
                        "INSERT INTO selection_items VALUES (?, ?, ?)",
                        (selection_id, source_rank, candidate_id),
                    )
                    candidate = PreparedDatasetStore.open_candidate(reference, candidate_id)
                    validate_protocol_capabilities(
                        candidate.input_kind, self.protocol, self.protocol_capabilities
                    )
                    records = {
                        record.source_request_id: record
                        for record in PreparedDatasetStore.open_candidate_records(
                            reference, candidate_id
                        )
                    }
                    workload = construction.materialize((candidate,), records)
                    unit = self._localize_selected_media(media_store, workload.units[0])
                    self._insert_prepared_unit(connection, source_rank, unit, records)
            connection.commit()
            result = PreparedWorkloadArtifact.publish_sqlite(
                target,
                connection,
                selection_id=selection_id,
                construction_identity=construction.identity,
                media_facts=media_store.facts(),
                protocol=self.protocol,
                media_building=media_building,
            )
        except BaseException:
            connection.close()
            building_database.unlink(missing_ok=True)
            media_store.discard()
            if target.exists():
                import shutil

                shutil.rmtree(target)
            raise
        else:
            connection.close()
            building_database.unlink(missing_ok=True)
        return result

    def _copy_selected_prepared_workload(
        self,
        prepared: PreparedDataset,
        selection_path: Path,
        selection_id: str,
    ) -> Path:
        target = self.work_dir / f"prepared-workload-{selection_path.stem}.db"
        target.unlink(missing_ok=True)
        output = workload_store.connect(target)
        source = workload_store.connect(prepared.store_uri, read_only=True)
        selected = sqlite3.connect(selection_path)
        try:
            workload_store.initialize_prepared(output, memory_budget_mb=512)
            output.execute(
                "CREATE TABLE selection_items ("
                "selection_id TEXT NOT NULL, rank INTEGER NOT NULL, unit_id TEXT NOT NULL, "
                "PRIMARY KEY(selection_id, rank), UNIQUE(selection_id, unit_id))"
            )
            for rank, unit_id in selected.execute(
                "SELECT rank, unit_id FROM selection_items WHERE selection_id = ? ORDER BY rank",
                (selection_id,),
            ):
                unit = source.execute(
                    "SELECT * FROM workload_units WHERE unit_id = ?", (unit_id,)
                ).fetchone()
                if unit is None:
                    raise ValueError(f"Selection references missing workload unit {unit_id!r}")
                output.execute(
                    "INSERT INTO workload_units VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    tuple(unit),
                )
                output.execute(
                    "INSERT INTO selection_items VALUES (?, ?, ?)",
                    (selection_id, rank, unit_id),
                )
                turns = source.execute(
                    "SELECT * FROM workload_turns WHERE unit_id = ? ORDER BY ordinal",
                    (unit_id,),
                )
                output.executemany(
                    "INSERT INTO workload_turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (tuple(turn) for turn in turns),
                )
            output.commit()
        except BaseException:
            output.close()
            source.close()
            selected.close()
            target.unlink(missing_ok=True)
            raise
        output.close()
        source.close()
        selected.close()
        return target

    def _prepared_workload_identity(
        self,
        connection,
        *,
        selection_id: str,
        construction_identity: str,
        media_facts,
    ) -> str:
        digest = hashlib.sha256()
        digest.update(
            json.dumps(
                {
                    "contract": "prepared-workload-v1",
                    "selection_id": selection_id,
                    "construction_identity": construction_identity,
                    "media": media_facts,
                    "protocol_capabilities": self.protocol,
                    "reuse_policy": "run-scoped",
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        )
        for query in (
            "SELECT * FROM workload_units ORDER BY source_rank, unit_id",
            "SELECT * FROM workload_turns ORDER BY unit_id, ordinal",
        ):
            for row in connection.execute(query):
                digest.update(json.dumps(tuple(row), separators=(",", ":")).encode())
                digest.update(b"\0")
        return digest.hexdigest()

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
    def _insert_prepared_unit(connection, source_rank, unit, records) -> None:
        if isinstance(unit, IndependentRequest):
            record = records[unit.request.source_request_id]
            connection.execute(
                "INSERT INTO workload_units VALUES (?, ?, 'request', NULL, ?, ?, ?, ?, 1, ?, ?)",
                (
                    source_rank,
                    unit.unit_id,
                    record.user_key,
                    _datetime_ns(record.source_created_at),
                    unit.request.expected_input_tokens,
                    record.historical_usage.completion_tokens,
                    request_to_json(unit.request),
                    json.dumps(record_to_obj(record)["metadata"], separators=(",", ":")),
                ),
            )
            return
        if not isinstance(unit, ConversationTraceRef):
            raise TypeError(f"unsupported Prepared Workload unit: {type(unit)!r}")
        connection.execute(
            "INSERT INTO workload_units VALUES (?, ?, 'conversation', ?, ?, ?, NULL, NULL, ?, NULL, '{}')",
            (
                source_rank,
                unit.unit_id,
                unit.session_key,
                unit.user_key,
                _datetime_ns(unit.historical_started_at),
                unit.turn_count,
            ),
        )
        for turn in unit.turns:
            record = records[turn.request.source_request_id]
            connection.execute(
                "INSERT INTO workload_turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    unit.unit_id,
                    turn.ordinal,
                    turn.turn_id,
                    record.source_request_id,
                    _datetime_ns(record.source_created_at),
                    _datetime_ns(record.source_completed_at),
                    turn.request.expected_input_tokens,
                    record.historical_usage.completion_tokens,
                    request_to_json(turn.request),
                    json.dumps(record_to_obj(record)["metadata"], separators=(",", ":")),
                ),
            )

    @staticmethod
    def _initialize(
        connection: sqlite3.Connection, prepared: PreparedDataset, minimum_turns: int
    ) -> None:
        if prepared.reference is None:
            raise ValueError(
                "Selection requires the canonical Parquet Prepared Dataset contract"
            )
        connection.execute("PRAGMA temp_store=FILE")
        connection.execute("PRAGMA journal_mode=OFF")
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA locking_mode=EXCLUSIVE")
        connection.create_function("stable_hash", 3, stable_selection_hash, deterministic=True)
        connection.executescript(
            """
            CREATE TABLE selections (
              selection_id TEXT PRIMARY KEY,
              snapshot_id TEXT NOT NULL,
              manifest_json TEXT,
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE selection_items (
              selection_id TEXT NOT NULL,
              rank INTEGER NOT NULL,
              unit_id TEXT NOT NULL,
              sample_key INTEGER,
              PRIMARY KEY(selection_id, rank),
              UNIQUE(selection_id, unit_id)
            );
            CREATE TEMP TABLE candidates (
              unit_id TEXT PRIMARY KEY,
              selector_rank INTEGER NOT NULL,
              sample_key INTEGER
            );
            CREATE TEMP TABLE candidate_facts (
              unit_id TEXT PRIMARY KEY,
              source_rank INTEGER NOT NULL,
              group_key TEXT NOT NULL,
              user_key TEXT,
              historical_start_ns INTEGER,
              input_tokens INTEGER,
              output_tokens INTEGER,
              turn_count INTEGER NOT NULL
            );
            """
        )
        buffered = []
        for candidate in PreparedDatasetStore.open_candidates(prepared.reference):
            buffered.append(
                (
                    candidate.candidate_id,
                    candidate.source_order,
                    candidate.candidate_id,
                    candidate.user_key,
                    _datetime_ns(candidate.historical_start),
                    None,
                    None,
                    candidate.turn_count,
                )
            )
            if len(buffered) >= 512:
                connection.executemany(
                    "INSERT INTO candidate_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    buffered,
                )
                buffered.clear()
        if buffered:
            connection.executemany(
                "INSERT INTO candidate_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                buffered,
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

    @staticmethod
    def _apply_selector(connection, selector, factory) -> tuple[int, int]:
        before_count = connection.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
        connection.executescript(
            """
            ALTER TABLE candidates RENAME TO selector_input;
            CREATE TEMP VIEW eligible_units AS
            SELECT u.*, i.selector_rank AS stage_rank, i.sample_key AS stage_sample_key
            FROM candidate_facts u
            JOIN selector_input i ON i.unit_id = u.unit_id;
            CREATE TEMP TABLE candidates (
              unit_id TEXT PRIMARY KEY,
              selector_rank INTEGER NOT NULL,
              sample_key INTEGER
            );
            """
        )
        factory(connection, selector)
        after_count = connection.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
        connection.executescript(
            """
            DROP VIEW eligible_units;
            DROP TABLE selector_input;
            """
        )
        return before_count, after_count

    @staticmethod
    def _apply_orderer_to_candidates(connection, selection_id, factory, config) -> None:
        before_count = connection.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]
        stage_id = f"__order-stage-{selection_id}"
        factory(connection, stage_id, config)
        stage_count = connection.execute(
            "SELECT COUNT(*) FROM selection_items WHERE selection_id = ?",
            (stage_id,),
        ).fetchone()[0]
        if stage_count != before_count:
            raise ValueError(
                f"Orderer changed the candidate set: missing={before_count - stage_count}, added=0"
            )
        connection.execute(
            "UPDATE candidates SET selector_rank = ("
            "SELECT rank FROM selection_items WHERE selection_id = ? "
            "AND selection_items.unit_id = candidates.unit_id)",
            (stage_id,),
        )
        connection.execute(
            "DELETE FROM selection_items WHERE selection_id = ?",
            (stage_id,),
        )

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

    @staticmethod
    def _validate_orderer_set(connection: sqlite3.Connection, selection_id: str) -> None:
        missing = connection.execute(
            "SELECT COUNT(*) FROM ("
            "SELECT unit_id FROM candidates EXCEPT "
            "SELECT unit_id FROM selection_items WHERE selection_id = ?)",
            (selection_id,),
        ).fetchone()[0]
        added = connection.execute(
            "SELECT COUNT(*) FROM ("
            "SELECT unit_id FROM selection_items WHERE selection_id = ? EXCEPT "
            "SELECT unit_id FROM candidates)",
            (selection_id,),
        ).fetchone()[0]
        if missing or added:
            raise ValueError(f"Orderer changed the candidate set: missing={missing}, added={added}")


def _datetime_ns(value) -> int | None:
    return None if value is None else int(value.timestamp() * 1_000_000_000)
