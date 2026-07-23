from __future__ import annotations
import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from perf_benchmark.core.models import (
    PreparedDataset,
    SamplingGroupField,
    SamplingOrderer,
    SamplingSelector,
    SelectionManifest,
    SelectionRef,
)
from perf_benchmark.datasets.pipeline.store import connect


_PAIR_HINT_LIMIT = 12


@dataclass(frozen=True, slots=True)
class SamplingConfig:
    selector: SamplingSelector = SamplingSelector.ALL
    orderer: SamplingOrderer = SamplingOrderer.PRESERVE
    count: int | None = None
    seed: int | None = None
    per_group_count: int | None = None
    group_field: SamplingGroupField | None = None
    input_tokens_min: int | None = None
    input_tokens_max: int | None = None
    output_tokens_min: int | None = None
    output_tokens_max: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "selector", SamplingSelector(self.selector))
        object.__setattr__(self, "orderer", SamplingOrderer(self.orderer))
        if self.group_field is not None:
            object.__setattr__(self, "group_field", SamplingGroupField(self.group_field))
        if self.selector in {SamplingSelector.FIRST, SamplingSelector.RANDOM}:
            if self.count is None or self.count <= 0:
                raise ValueError(f"selector {self.selector} requires a positive count")
        if (
            self.selector is SamplingSelector.RANDOM or self.orderer is SamplingOrderer.RANDOM
        ) and self.seed is None:
            raise ValueError("random selection/order requires a seed")
        if self.selector is SamplingSelector.PER_GROUP:
            if self.per_group_count is None or self.per_group_count <= 0:
                raise ValueError("per-group-quota requires a positive per_group_count")
            if self.group_field is None:
                raise ValueError("group_field must be user_key or group_key")
            if self.seed is None:
                raise ValueError("per-group-quota requires a seed")


def validate_length_pair_dataset(
    *,
    prepared_store_uri: str,
    sweep,
    sampling_selector: SamplingSelector,
    sampling_count: int | None,
) -> None:
    """Validate exact token-pair availability before any trial sends requests."""
    if sweep is None or not sweep.length_pairs:
        return
    trial_required, selector_required = sweep.required_selection_units, (
        sampling_count
        if sampling_selector in {SamplingSelector.FIRST, SamplingSelector.RANDOM}
        else None
    )
    exact_match_required = max(trial_required, selector_required or 0)
    connection = connect(prepared_store_uri, read_only=True)
    try:
        total, with_input, with_output, with_both = connection.execute(
            """SELECT COUNT(*), COUNT(input_tokens), COUNT(output_tokens),
                      COUNT(CASE WHEN input_tokens IS NOT NULL AND output_tokens IS NOT NULL
                                 THEN 1 END)
               FROM workload_units"""
        ).fetchone()
        counts = {
            pair: connection.execute(
                "SELECT COUNT(*) FROM workload_units WHERE input_tokens = ? AND output_tokens = ?",
                pair,
            ).fetchone()[0]
            for pair in sweep.length_pairs
        }
        deficits = {pair: count for pair, count in counts.items() if count < exact_match_required}
        if not deficits:
            return
        available_pairs = connection.execute(
            """SELECT input_tokens, output_tokens, COUNT(*) AS unit_count FROM workload_units
               WHERE input_tokens IS NOT NULL AND output_tokens IS NOT NULL
               GROUP BY input_tokens, output_tokens
               ORDER BY unit_count DESC, input_tokens, output_tokens LIMIT ?""",
            (_PAIR_HINT_LIMIT,),
        ).fetchall()
    finally:
        connection.close()
    selector_note = (
        ""
        if selector_required is None
        else (
            f" sampling.selector={sampling_selector.value!r} also requires each pair to contain "
            f"sampling.count={selector_required} units."
        )
    )
    deficit_lines = "; ".join(
        f"[{pair[0]}, {pair[1]}]: found {count}, need at least {exact_match_required}"
        for pair, count in deficits.items()
    )
    pair_hint = ", ".join(
        f"[{row[0]}, {row[1]}] x {row[2]}" for row in available_pairs
    ) or "none"
    raise ValueError(
        "length_pairs dataset preflight failed before any trial started. "
        "Each pair is an exact [expected input tokens, requested/expected output tokens] match; "
        "it does not resize requests. "
        f"Required by this sweep: {trial_required} unit(s) per pair.{selector_note} "
        f"Insufficient pairs: {deficit_lines}. "
        f"Token metadata coverage: total={total}, input={with_input}, output={with_output}, "
        f"both={with_both}. Available exact pairs (top {_PAIR_HINT_LIMIT} by count): {pair_hint}. "
        "Provide token metadata in the source dataset, configure a local/auto tokenizer for a "
        "recipe dataset, use dataset.fixed_output_tokens for the requested output length, or "
        "generate enough exact-length synthetic/source records; otherwise remove length_pairs "
        "or reduce sweep.units_per_trial."
    )


class SamplingService:
    def __init__(self, work_dir: str | Path) -> None:
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)

    def apply(
        self,
        prepared: PreparedDataset,
        config: SamplingConfig,
        run_id: str,
    ) -> SelectionRef:
        started = time.perf_counter()
        selection_id = uuid.uuid4().hex
        path = self.work_dir / f"selection-{_safe_name(run_id)}.db"
        path.unlink(missing_ok=True)
        connection = sqlite3.connect(path)
        try:
            connection.execute("PRAGMA temp_store=FILE")
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.create_function("stable_hash", 3, _stable_hash, deterministic=True)
            connection.execute("ATTACH DATABASE ? AS prepared", (prepared.store_uri,))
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
                """
            )
            where, where_params = _length_filter(config)
            connection.execute(
                f"CREATE TEMP TABLE eligible_units AS SELECT * FROM prepared.workload_units WHERE {where}",
                where_params,
            )
            total = connection.execute("SELECT COUNT(*) FROM eligible_units").fetchone()[0]
            if config.count is not None and config.count > total:
                raise ValueError(
                    f"requested {config.count} units but dataset has only {total} workload units"
                )
            self._select(connection, config)
            self._order(connection, selection_id, config)
            selected_count, selected_hash = _selection_digest(connection, selection_id)
            connection.commit()
            manifest = SelectionManifest(
                selection_id=selection_id,
                selector_name=config.selector,
                orderer_name=config.orderer,
                config_json=json.dumps(asdict(config), sort_keys=True, separators=(",", ":")),
                seed=config.seed,
                selected_count=selected_count,
                selected_ids_hash=selected_hash,
                database_bytes=path.stat().st_size,
                build_duration_s=max(time.perf_counter() - started, 1e-12),
            )
            connection.execute(
                "INSERT INTO selections(selection_id, snapshot_id, manifest_json) VALUES (?, ?, ?)",
                (
                    selection_id,
                    prepared.snapshot_id,
                    json.dumps(asdict(manifest), sort_keys=True, separators=(",", ":")),
                ),
            )
            connection.commit()
        except BaseException:
            connection.close()
            path.unlink(missing_ok=True)
            raise
        else:
            connection.close()
        return SelectionRef(
            snapshot_id=prepared.snapshot_id,
            selection_id=selection_id,
            prepared_store_uri=prepared.store_uri,
            selection_store_uri=str(path),
            manifest=manifest,
        )

    @staticmethod
    def _select(connection: sqlite3.Connection, config: SamplingConfig) -> None:
        if config.selector is SamplingSelector.ALL:
            connection.execute(
                "INSERT INTO candidates(unit_id, selector_rank) "
                "SELECT unit_id, source_rank FROM eligible_units"
            )
        elif config.selector is SamplingSelector.FIRST:
            connection.execute(
                "INSERT INTO candidates(unit_id, selector_rank) "
                "SELECT unit_id, source_rank FROM eligible_units "
                "ORDER BY source_rank LIMIT ?",
                (config.count,),
            )
        elif config.selector is SamplingSelector.RANDOM:
            connection.execute(
                """
                INSERT INTO candidates(unit_id, selector_rank, sample_key)
                SELECT unit_id,
                       ROW_NUMBER() OVER (
                         ORDER BY stable_hash(?, unit_id, 'select'), unit_id
                       ) - 1,
                       stable_hash(?, unit_id, 'select')
                FROM eligible_units
                ORDER BY stable_hash(?, unit_id, 'select'), unit_id
                LIMIT ?
                """,
                (config.seed, config.seed, config.seed, config.count),
            )
        else:
            group_column = (
                "user_key" if config.group_field is SamplingGroupField.USER else "group_key"
            )
            connection.execute(
                f"""
                INSERT INTO candidates(unit_id, selector_rank, sample_key)
                SELECT unit_id, source_rank, sample_key
                FROM (
                  SELECT unit_id, source_rank,
                         stable_hash(?, unit_id, 'group-select') AS sample_key,
                         ROW_NUMBER() OVER (
                           PARTITION BY {group_column}
                           ORDER BY stable_hash(?, unit_id, 'group-select'), unit_id
                         ) AS group_rank
                  FROM eligible_units
                  WHERE {group_column} IS NOT NULL
                )
                WHERE group_rank <= ?
                """,
                (config.seed, config.seed, config.per_group_count),
            )

    @staticmethod
    def _order(
        connection: sqlite3.Connection,
        selection_id: str,
        config: SamplingConfig,
    ) -> None:
        if config.orderer is SamplingOrderer.PRESERVE:
            order = "c.selector_rank, c.unit_id"
            params: tuple = (selection_id,)
        elif config.orderer is SamplingOrderer.HISTORICAL:
            order = (
                "u.historical_start_ns IS NULL, u.historical_start_ns, c.selector_rank, c.unit_id"
            )
            params = (selection_id,)
        else:
            order = "stable_hash(?, c.unit_id, 'order'), c.unit_id"
            params = (selection_id, config.seed)
        connection.execute(
            f"""
            INSERT INTO selection_items(selection_id, rank, unit_id, sample_key)
            SELECT ?, ROW_NUMBER() OVER (ORDER BY {order}) - 1,
                   c.unit_id, c.sample_key
            FROM candidates c
            JOIN prepared.workload_units u ON u.unit_id = c.unit_id
            ORDER BY {order}
            """,
            params + (() if config.orderer is not SamplingOrderer.RANDOM else (config.seed,)),
        )


def _stable_hash(seed: int, unit_id: str, domain: str) -> int:
    digest = hashlib.blake2b(f"{domain}\0{seed}\0{unit_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


def _length_filter(config: SamplingConfig) -> tuple[str, tuple[int, ...]]:
    clauses, params = [], []
    for column in ("input_tokens", "output_tokens"):
        for op, suffix in ((">=", "_min"), ("<=", "_max")):
            value = getattr(config, column + suffix)
            if value is not None:
                clauses.append(f"{column} {op} ?")
                params.append(value)
    return " AND ".join(clauses) or "1", tuple(params)


def _selection_digest(connection: sqlite3.Connection, selection_id: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    rows = connection.execute(
        "SELECT unit_id FROM selection_items WHERE selection_id = ? ORDER BY rank",
        (selection_id,),
    )
    for (unit_id,) in rows:
        digest.update(unit_id.encode())
        digest.update(b"\0")
        count += 1
    return count, digest.hexdigest()


def _safe_name(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:20]
