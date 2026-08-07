"""Immutable, versioned Result Projection artifacts over persisted facts."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from perf_benchmark.results.schema import ResultDatabase


PROJECTION_SCHEMA_VERSION = "result-projection-v1"


@dataclass(frozen=True, slots=True)
class PersistedRunFactsRef:
    database: Path
    run_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "database", Path(self.database).resolve())
        if not self.run_id:
            raise ValueError("Persisted Run Facts identity must not be empty")


@dataclass(frozen=True, slots=True)
class ProjectionContract:
    contract_version: str
    formula_identity: str
    scope: str = "run"
    diagnostic: bool = False

    def __post_init__(self) -> None:
        if not self.contract_version or not self.formula_identity:
            raise ValueError("Projection contract and formula identities must not be empty")
        if self.scope not in {"run", "trial"}:
            raise ValueError("Projection scope must be run or trial")


@dataclass(frozen=True, slots=True)
class ResultProjectionRef:
    location: Path
    projection_id: str
    facts_identity: str
    contract_version: str
    formula_identity: str
    scope_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "location", Path(self.location).resolve())


class ResultProjector:
    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.executions = self.root / "projection-executions.sqlite3"
        with sqlite3.connect(self.executions) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS projection_executions ("
                "execution_id TEXT PRIMARY KEY, facts_identity TEXT NOT NULL, "
                "contract_version TEXT NOT NULL, formula_identity TEXT NOT NULL, "
                "scope_id TEXT NOT NULL, status TEXT NOT NULL, projection_id TEXT, "
                "diagnostic TEXT, started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "completed_at TEXT)"
            )

    def project(
        self,
        facts: PersistedRunFactsRef,
        contract: ProjectionContract,
        *,
        trial_id: str | None = None,
    ) -> ResultProjectionRef:
        if not isinstance(facts, PersistedRunFactsRef):
            raise TypeError("formal projection requires a Persisted Run Facts reference")
        scope_id = facts.run_id if contract.scope == "run" else (trial_id or "")
        if not scope_id:
            raise ValueError("Trial Result Projection requires a Trial identity")
        execution_id = uuid.uuid4().hex
        facts_identity, complete = _facts_identity(facts, contract.scope, scope_id)
        with sqlite3.connect(self.executions) as connection:
            connection.execute(
                "INSERT INTO projection_executions VALUES (?, ?, ?, ?, ?, 'running', NULL, "
                "NULL, CURRENT_TIMESTAMP, NULL)",
                (
                    execution_id,
                    facts_identity,
                    contract.contract_version,
                    contract.formula_identity,
                    scope_id,
                ),
            )
        try:
            if not complete and not contract.diagnostic:
                raise RuntimeError("formal Result Projection requires complete persisted facts")
            projection_id = hashlib.sha256(
                f"{PROJECTION_SCHEMA_VERSION}\0{facts_identity}\0{contract.contract_version}\0"
                f"{contract.formula_identity}\0{contract.scope}\0{scope_id}\0"
                f"diagnostic={contract.diagnostic}".encode()
            ).hexdigest()
            target = self.root / f"projection-{projection_id}.sqlite3"
            if not target.is_file():
                _publish_projection(
                    target,
                    facts,
                    projection_id,
                    facts_identity,
                    contract,
                    scope_id,
                    complete,
                )
            reference = ResultProjectionRef(
                target,
                projection_id,
                facts_identity,
                contract.contract_version,
                contract.formula_identity,
                scope_id,
            )
        except BaseException as error:
            _finish_execution(self.executions, execution_id, "failed", None, type(error).__name__)
            raise
        _finish_execution(self.executions, execution_id, "succeeded", projection_id, None)
        return reference


def _facts_identity(
    facts: PersistedRunFactsRef, scope: str, scope_id: str
) -> tuple[str, bool]:
    digest = hashlib.sha256()
    with ResultDatabase(facts.database).connect() as connection:
        run = connection.execute(
            "SELECT status FROM runs WHERE run_id = ?", (facts.run_id,)
        ).fetchone()
        if run is None:
            raise KeyError(f"unknown Run facts: {facts.run_id!r}")
        if scope == "run":
            trials = tuple(
                row[0]
                for row in connection.execute(
                    "SELECT trial_id FROM trials WHERE run_id = ? ORDER BY trial_id",
                    (facts.run_id,),
                )
            )
            complete = run[0] == "completed" and all(
                connection.execute(
                    "SELECT status = 'completed' FROM trials WHERE trial_id = ?", (trial,)
                ).fetchone()[0]
                for trial in trials
            )
        else:
            trial = connection.execute(
                "SELECT status FROM trials WHERE run_id = ? AND trial_id = ?",
                (facts.run_id, scope_id),
            ).fetchone()
            if trial is None:
                raise KeyError(f"unknown Trial facts: {scope_id!r}")
            trials = (scope_id,)
            complete = trial[0] == "completed"
        for trial_id in trials:
            digest.update(trial_id.encode())
            for row in connection.execute(
                "SELECT scope, scope_id, window, metric, statistic, value, unit, "
                "formula_version, availability FROM metric_points WHERE trial_id = ? "
                "ORDER BY scope, scope_id, window, metric, statistic, formula_version",
                (trial_id,),
            ):
                digest.update(json.dumps(tuple(row), separators=(",", ":")).encode())
                digest.update(b"\0")
    return digest.hexdigest(), complete


def _publish_projection(
    target: Path,
    facts: PersistedRunFactsRef,
    projection_id: str,
    facts_identity: str,
    contract: ProjectionContract,
    scope_id: str,
    complete: bool,
) -> None:
    descriptor, staging_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".sqlite3", dir=target.parent
    )
    os.close(descriptor)
    staging = Path(staging_name)
    output = sqlite3.connect(staging)
    source = ResultDatabase(facts.database).connect()
    try:
        output.executescript(
            """
            CREATE TABLE projection_metadata (
              schema_version TEXT NOT NULL, projection_id TEXT NOT NULL,
              facts_identity TEXT NOT NULL, contract_version TEXT NOT NULL,
              formula_identity TEXT NOT NULL, scope TEXT NOT NULL,
              scope_id TEXT NOT NULL, complete INTEGER NOT NULL
            );
            CREATE TABLE projected_metric_points (
              trial_id TEXT NOT NULL, scope TEXT NOT NULL, scope_id TEXT NOT NULL,
              window TEXT NOT NULL, metric TEXT NOT NULL, statistic TEXT NOT NULL,
              value REAL, unit TEXT NOT NULL, formula_version TEXT NOT NULL,
              availability TEXT NOT NULL
            );
            """
        )
        output.execute(
            "INSERT INTO projection_metadata VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                PROJECTION_SCHEMA_VERSION,
                projection_id,
                facts_identity,
                contract.contract_version,
                contract.formula_identity,
                contract.scope,
                scope_id,
                int(complete),
            ),
        )
        if contract.scope == "run":
            trial_ids = source.execute(
                "SELECT trial_id FROM trials WHERE run_id = ? ORDER BY trial_id",
                (facts.run_id,),
            )
        else:
            trial_ids = ((scope_id,),)
        for (trial_id,) in trial_ids:
            rows = source.execute(
                "SELECT trial_id, scope, scope_id, window, metric, statistic, value, unit, "
                "formula_version, availability FROM metric_points WHERE trial_id = ?",
                (trial_id,),
            )
            output.executemany(
                "INSERT INTO projected_metric_points VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        output.commit()
        output.close()
        source.close()
        os.replace(staging, target)
    except BaseException:
        output.close()
        source.close()
        staging.unlink(missing_ok=True)
        raise


def _finish_execution(path, execution_id, status, projection_id, diagnostic) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE projection_executions SET status = ?, projection_id = ?, diagnostic = ?, "
            "completed_at = CURRENT_TIMESTAMP WHERE execution_id = ? AND status = 'running'",
            (status, projection_id, diagnostic, execution_id),
        )


__all__ = [
    "PROJECTION_SCHEMA_VERSION",
    "PersistedRunFactsRef",
    "ProjectionContract",
    "ResultProjectionRef",
    "ResultProjector",
]
