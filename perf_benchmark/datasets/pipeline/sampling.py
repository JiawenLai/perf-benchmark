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
    SelectionManifest,
    SelectionRef,
)
from perf_benchmark.datasets.pipeline.selection_plugins import (
    ORDERERS,
    SELECTORS,
)
from perf_benchmark.datasets.pipeline.store import connect


_PAIR_HINT_LIMIT = 12


@dataclass(frozen=True, slots=True)
class SamplingConfig:
    selector: str = "all"
    orderer: str = "preserve"
    count: int | None = None
    seed: int | None = None
    per_group_count: int | None = None
    group_field: SamplingGroupField | None = None
    input_tokens_min: int | None = None
    input_tokens_max: int | None = None
    output_tokens_min: int | None = None
    output_tokens_max: int | None = None

    def __post_init__(self) -> None:
        if not self.selector or not self.orderer:
            raise ValueError("sampling selector and orderer must not be empty")
        if self.group_field is not None:
            object.__setattr__(self, "group_field", SamplingGroupField(self.group_field))
        if self.selector in {"first", "historical-earliest", "random-without-replacement"}:
            if self.count is None or self.count <= 0:
                raise ValueError(f"selector {self.selector} requires a positive count")
        if (
            self.selector == "random-without-replacement" or self.orderer == "random"
        ) and self.seed is None:
            raise ValueError("random selection/order requires a seed")
        if self.selector == "per-group-quota":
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
    sampling_selector: str,
    sampling_count: int | None,
) -> None:
    """Validate exact token-pair availability before any trial sends requests."""
    if sweep is None or not sweep.length_pairs:
        return
    trial_required, selector_required = (
        sweep.required_selection_units,
        (
            sampling_count
            if sampling_selector
            in {"first", "historical-earliest", "random-without-replacement"}
            else None
        ),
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
            f" sampling.selector={sampling_selector!r} also requires each pair to contain "
            f"sampling.count={selector_required} units."
        )
    )
    deficit_lines = "; ".join(
        f"[{pair[0]}, {pair[1]}]: found {count}, need at least {exact_match_required}"
        for pair, count in deficits.items()
    )
    pair_hint = ", ".join(f"[{row[0]}, {row[1]}] x {row[2]}" for row in available_pairs) or "none"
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
    def __init__(self, work_dir: str | Path, selector=None, orderer=None) -> None:
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.selector, self.orderer = selector, orderer

    def apply(
        self,
        prepared: PreparedDataset,
        config: SamplingConfig,
        run_id: str,
    ) -> SelectionRef:
        selector_spec = self.selector or SELECTORS.resolve(config.selector)
        orderer_spec = self.orderer or ORDERERS.resolve(config.orderer)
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
            total = connection.execute(
                "SELECT COUNT(*) FROM eligible_units"
                + (
                    " WHERE historical_start_ns IS NOT NULL"
                    if config.selector == "historical-earliest"
                    else ""
                )
            ).fetchone()[0]
            if config.count is not None and config.count > total:
                raise ValueError(
                    f"requested {config.count} units but only {total} eligible workload units exist"
                )
            selector_spec.factory(connection, config)
            orderer_spec.factory(connection, selection_id, config)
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
                selector_version=selector_spec.version,
                orderer_version=orderer_spec.version,
                plugin_bindings=(
                    _binding_dict(selector_spec, config, 0),
                    _binding_dict(orderer_spec, config, 1),
                ),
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
        return SelectionRef(
            snapshot_id=prepared.snapshot_id,
            selection_id=selection_id,
            prepared_store_uri=prepared.store_uri,
            selection_store_uri=str(path),
            manifest=manifest,
        )


def _binding_dict(plugin, config, order):
    value = plugin.as_dict() if hasattr(plugin, "as_dict") else plugin.binding().as_dict()
    value.update(config=asdict(config), order=order)
    return value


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


def selection_manifest_dict(manifest: SelectionManifest) -> dict[str, object]:
    return {
        "selection_id": manifest.selection_id,
        "selector_name": manifest.selector_name,
        "orderer_name": manifest.orderer_name,
        "config_json": manifest.config_json,
        "seed": manifest.seed,
        "selected_count": manifest.selected_count,
        "selected_ids_hash": manifest.selected_ids_hash,
        "database_bytes": manifest.database_bytes,
        "build_duration_s": manifest.build_duration_s,
        "selector_version": manifest.selector_version,
        "orderer_version": manifest.orderer_version,
        "plugin_bindings": [dict(item) for item in manifest.plugin_bindings],
    }
