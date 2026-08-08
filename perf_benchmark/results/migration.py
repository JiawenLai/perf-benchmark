"""Copy-on-write migration for canonical persisted fact stores."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION, ResultDatabase, initialize_schema


_FACT_TABLES = tuple(
    "runs trials logical_requests request_results arrival_facts session_results "
    "metric_samples metric_points".split()
)

_SUPPORTED_SCHEMA_IDENTITIES = {
    version: f"perf-benchmark-results-v{version}"
    for version in range(1, CURRENT_SCHEMA_VERSION + 1)
}


@dataclass(frozen=True, slots=True)
class ResultMigrationRef:
    source: Path
    target: Path
    target_schema_version: int
    facts_hash: str


class ResultStoreMigrator:
    def migrate(
        self, source: str | os.PathLike[str], target: str | os.PathLike[str]
    ) -> ResultMigrationRef:
        source = Path(source).resolve()
        target = Path(target).resolve()
        if not source.is_file() or not source.stat().st_size:
            raise ValueError("migration source is not a nonempty canonical result store")
        if target.exists():
            raise ValueError("copy-on-write migration destination already exists")
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, staging_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".sqlite3", dir=target.parent
        )
        os.close(descriptor)
        staging = Path(staging_name)
        try:
            with (
                _open_read_only(source) as source_connection,
                sqlite3.connect(staging) as target_connection,
            ):
                _verify_supported_source(source_connection)
                initialize_schema(target_connection)
                common_columns = _copy_facts(source_connection, target_connection)
                source_facts = _fact_signature(source_connection, common_columns)
                target_facts = _fact_signature(target_connection, common_columns)
            ResultDatabase(staging)
            if target_facts != source_facts:
                raise RuntimeError("migrated result facts failed row-count/content verification")
            os.replace(staging, target)
        except BaseException:
            staging.unlink(missing_ok=True)
            raise
        return ResultMigrationRef(
            source,
            target,
            CURRENT_SCHEMA_VERSION,
            source_facts[1],
        )


def _open_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)


def _verify_supported_source(connection: sqlite3.Connection) -> int:
    try:
        rows = connection.execute("SELECT version, schema_id FROM schema_info").fetchall()
    except sqlite3.DatabaseError as error:
        raise RuntimeError(f"incompatible result database: {error}") from error
    if len(rows) != 1:
        raise RuntimeError(f"incompatible result database: unknown schema identity {rows!r}")
    version, schema_id = rows[0]
    expected = _SUPPORTED_SCHEMA_IDENTITIES.get(version)
    if expected is None or schema_id != expected:
        raise RuntimeError(
            f"incompatible result database: unsupported canonical schema {(version, schema_id)!r}"
        )
    actual = _table_structure(connection)
    expected_structure = _historical_structure(int(version))
    if actual.keys() != expected_structure.keys():
        raise RuntimeError(
            f"incompatible result database: canonical table set does not match schema v{version}"
        )
    for table, expected_columns in expected_structure.items():
        if actual[table] != expected_columns:
            raise RuntimeError(
                "incompatible result database: table "
                f"{table!r} does not match canonical schema v{version}"
            )
    return int(version)


def _table_structure(
    connection: sqlite3.Connection,
) -> dict[str, tuple[tuple[str, str, int, int], ...]]:
    tables = tuple(
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    )
    return {
        table: tuple(
            (str(row[1]), str(row[2]).upper(), int(row[3]), int(row[5]))
            for row in connection.execute(f"PRAGMA table_info({table})")
        )
        for table in tables
    }


def _historical_structure(
    version: int,
) -> dict[str, tuple[tuple[str, str, int, int], ...]]:
    with sqlite3.connect(":memory:") as canonical:
        initialize_schema(canonical)
        structure = _table_structure(canonical)

    def without(table: str, names: set[str]) -> None:
        structure[table] = tuple(column for column in structure[table] if column[0] not in names)

    if version < 5:
        without("trials", {"measured_start_ns", "measured_end_ns"})
        without(
            "metric_points",
            {
                "availability",
                "unavailable_reason",
                "valid_sample_count",
                "expected_sample_count",
                "missing_sample_count",
            },
        )
        structure["metric_points"] = tuple(
            (name, kind, 1 if name == "value" else required, primary_key)
            for name, kind, required, primary_key in structure["metric_points"]
        )
    if version < 4:
        without(
            "trials",
            {
                "projection_policy_json",
                "projection_contract_version",
                "projection_formula_version",
                "steady_duration_ns",
            },
        )
    if version < 3:
        without("session_results", {"phase"})
    if version < 2:
        structure.pop("arrival_facts")
    return structure


def _copy_facts(
    source: sqlite3.Connection, target: sqlite3.Connection
) -> dict[str, tuple[str, ...]]:
    columns_by_table: dict[str, tuple[str, ...]] = {}
    for table in _FACT_TABLES:
        source_columns = tuple(row[1] for row in source.execute(f"PRAGMA table_info({table})"))
        target_columns = tuple(row[1] for row in target.execute(f"PRAGMA table_info({table})"))
        columns = tuple(column for column in target_columns if column in source_columns)
        columns_by_table[table] = columns
        if not source_columns:
            continue
        column_sql = ", ".join(f'"{column}"' for column in columns)
        rows = source.execute(f"SELECT {column_sql} FROM {table} ORDER BY rowid")
        placeholders = ", ".join("?" for _ in columns)
        while batch := rows.fetchmany(1_000):
            target.executemany(
                f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})",
                batch,
            )
    target.commit()
    return columns_by_table


def _fact_signature(
    connection: sqlite3.Connection, columns_by_table: dict[str, tuple[str, ...]]
) -> tuple[tuple[tuple[str, int], ...], str]:
    digest = hashlib.sha256()
    counts = []
    for table in _FACT_TABLES:
        columns = columns_by_table[table]
        if not columns:
            counts.append((table, 0))
            continue
        count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        counts.append((table, int(count)))
        column_sql = ", ".join(f'"{column}"' for column in columns)
        for row in connection.execute(f"SELECT {column_sql} FROM {table} ORDER BY rowid"):
            digest.update(json.dumps(tuple(row), default=str, separators=(",", ":")).encode())
            digest.update(b"\0")
    return tuple(counts), digest.hexdigest()


__all__ = ["ResultMigrationRef", "ResultStoreMigrator"]
