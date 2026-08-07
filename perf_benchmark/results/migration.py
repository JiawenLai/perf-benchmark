"""Copy-on-write migration for canonical persisted fact stores."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.results.schema import CURRENT_SCHEMA_VERSION, ResultDatabase


_FACT_TABLES = (
    "runs",
    "trials",
    "logical_requests",
    "request_results",
    "arrival_facts",
    "session_results",
    "metric_samples",
    "metric_points",
)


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
        source_database = ResultDatabase(source)
        source_facts = _fact_signature(source_database)
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, staging_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".sqlite3", dir=target.parent
        )
        os.close(descriptor)
        staging = Path(staging_name)
        try:
            with source_database.connect() as source_connection, sqlite3.connect(
                staging
            ) as target_connection:
                source_connection.backup(target_connection)
            migrated = ResultDatabase(staging)
            if _fact_signature(migrated) != source_facts:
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


def _fact_signature(database: ResultDatabase) -> tuple[tuple[tuple[str, int], ...], str]:
    digest = hashlib.sha256()
    counts = []
    with database.connect() as connection:
        for table in _FACT_TABLES:
            count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            counts.append((table, int(count)))
            for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                digest.update(
                    json.dumps(tuple(row), default=str, separators=(",", ":")).encode()
                )
                digest.update(b"\0")
    return tuple(counts), digest.hexdigest()


__all__ = ["ResultMigrationRef", "ResultStoreMigrator"]
